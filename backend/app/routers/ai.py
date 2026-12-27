import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ibn import errkb
from ibn.ai import settings as ai
from ibn.ai import status as ai_status
from ibn.errors import IBNError
from ibn.ssot import alerts, faults, nlu_feedback, users
from ibn.ssot.audit import audit
from ibn.ssot.network_model import check_key, running_network

from ..security import as_http, get_current_user, require_perm

router = APIRouter(prefix="/api/ai", tags=["ai"])
can_control = Depends(require_perm("network.control"))
can_system = Depends(require_perm("settings.system"))
logged_in = Depends(get_current_user)


@router.get("/features", dependencies=[logged_in])
def features():
    """Trạng thái bật / tắt và mô tả của các chức năng AI"""
    return ai_status.overview()


@router.put("/features")
def save_features(body: dict, user: dict = can_system):
    """Lưu cài đặt bật / tắt chức năng AI, ghi nhật ký; cho hệ thống tự duyệt thay đổi thì chỉ Super Admin"""
    if isinstance(body.get("KT01"), dict) and body["KT01"].get("auto_approve_low"):
        try:
            users.require_super(user, "cho hệ thống tự duyệt thay đổi rủi ro thấp")
        except users.UserError as e:
            raise as_http(e)
    try:
        ai.save(body)
    except ValueError as e:
        raise HTTPException(400, str(e))
    audit(user, "config", "Đổi cài đặt chức năng AI", "; ".join(f"{c}: {v}" for c, v in body.items())[:1000])
    return ai_status.overview()


class FeedbackBody(BaseModel):
    status: str
    note: str | None = None


@router.get("/feedback", dependencies=[logged_in])
def feedback(status: str | None = None, limit: int = 200):
    """Danh sách phản hồi người dùng về bộ hiểu câu, kèm thống kê"""
    return {"items": nlu_feedback.list_items(status, limit), "stats": nlu_feedback.stats(),
            "labels": nlu_feedback.STATUS_LABELS}


@router.put("/feedback/{fid}")
def feedback_status(fid: int, body: FeedbackBody, user: dict = can_system):
    """Duyệt / từ chối một phản hồi bộ hiểu câu; duyệt thì huấn luyện lại mô hình ở nền"""
    try:
        item = nlu_feedback.set_status(fid, body.status, body.note)
    except (ValueError, KeyError) as e:
        raise HTTPException(400 if isinstance(e, ValueError) else 404, str(e))
    if body.status == "approved":
        from ibn.fulfillment.ingestion.nlu import model
        model.retrain_async()
    audit(user, "config", "Duyệt phản hồi bộ hiểu câu", f"#{fid} \"{item['text']}\" -> {item['status_label']}")
    return item


@router.post("/feedback/{fid}/testset")
def feedback_to_testset(fid: int, user: dict = can_system):
    """Đưa câu phản hồi vào tập câu kiểm tra do người viết (đáp án = intent người dùng đã lưu)"""
    from ibn.fulfillment.ingestion.nlu import testset
    item = nlu_feedback.get(fid)
    if not item:
        raise HTTPException(404, "Không có câu này.")
    try:
        it = testset.add(item["text"], item["final_type"], item["final_params"], user["username"])
    except ValueError as e:
        raise HTTPException(400, str(e))
    nlu_feedback.set_status(fid, "testset")
    audit(user, "config", "Thêm câu kiểm tra bộ hiểu câu", f"từ phản hồi #{fid}: \"{it['text']}\"")
    return it


@router.get("/alerts")
def list_alerts(network: str | None = None, view: str = "incidents", hours: float = 168, open_only: bool = False,
                user: dict = logged_in):
    """Cảnh báo của mạng trong khoảng giờ (chỉ chi nhánh tài khoản quản lý): gom thành sự cố (view=incidents) hoặc danh sách thô"""
    from ibn.ssot import sites
    key = check_key(network) if network else None
    since = time.time() - min(max(hours, 1), 24 * 60) * 3600
    scope = sites.scope_of(user)
    if scope is not None:
        try:
            alerts.fill_sites(key or sites.primary_key())
        except Exception as e:
            print(f"[ai] gắn chi nhánh cho cảnh báo: {e}", flush=True)
    if view == "incidents":
        from ibn.nms import incidents
        return incidents.correlate(key, since, sites=scope)
    return {"items": alerts.query(key, since, open_only=open_only, sites=scope), "stats": alerts.stats(key, since, sites=scope)}


@router.get("/sdwan/eval", dependencies=[logged_in])
def sdwan_eval(since: float, until: float, train_until: float | None = None, site: str | None = None,
               wan: str | None = None):
    """SW01: học trên số đo WAN trước train_until rồi chấm từng lần vi phạm SLA trong [since, until] (đo thực nghiệm, chỉ đọc)"""
    from ibn.fulfillment.translation import sdwan_ml
    if until <= since:
        raise HTTPException(400, "until phải lớn hơn since")
    _, key, _ = running_network()
    try:
        return sdwan_ml.evaluate_window(since, until, train_until, key, site or None, wan or None)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except ImportError:
        raise HTTPException(400, "Máy chủ chưa cài numpy / scikit-learn.")


@router.get("/errkb/unknown", dependencies=[logged_in])
def errkb_unknown():
    """Các thông báo lỗi chưa có trong cơ sở tri thức lỗi"""
    return {"items": errkb.unknown(), "entries": len(errkb.load())}


@router.get("/drift", dependencies=[logged_in])
def drift_history(network: str):
    """Lịch sử lệch cấu hình gần đây và nguyên nhân đoán được"""
    from ibn.assurance import drift_cause
    return {"items": drift_cause.recent(check_key(network), 30)}


@router.post("/unmanaged/scan")
def unmanaged_scan(user: dict = can_control):
    """Quét thiết bị lạ / chưa quản lý trên mạng đang chạy"""
    from ibn.assurance import unmanaged
    from ibn.ssot.network_model import live_topo
    st, key, why = running_network()
    if why:
        raise HTTPException(400, why)
    try:
        return unmanaged.scan(st, key, live_topo(), force=True)
    except IBNError as e:
        raise HTTPException(e.status_code, e.detail)


class FaultBody(BaseModel):
    network: str | None = None
    fault: str
    component: str | None = None
    start: float | None = None
    end: float | None = None
    params: dict | None = None
    scenario: str | None = None


class FaultEnd(BaseModel):
    end: float | None = None


@router.post("/faults")
def add_fault(body: FaultBody, user: dict = can_control):
    """DT02: script kịch bản sự cố ghi nhãn (loại, thành phần, thời gian)."""
    try:
        fid = faults.add(check_key(body.network) if body.network else None, body.fault, body.component, body.start, body.end,
                         body.params, body.scenario)
    except ValueError as e:
        raise HTTPException(400, str(e))
    audit(user, "network", "Kịch bản sự cố (DT02)", f"{body.fault} tại {body.component or '?'} ({body.scenario or ''})")
    return {"id": fid}


@router.put("/faults/{fid}")
def end_fault(fid: int, body: FaultEnd, user: dict = can_control):
    """Đánh dấu kết thúc một sự cố có nhãn (dữ liệu huấn luyện)"""
    return {"ok": bool(faults.close(fid, body.end))}


@router.get("/faults", dependencies=[logged_in])
def list_faults(network: str | None = None, hours: float = 168):
    """Danh sách sự cố có nhãn trong khoảng giờ"""
    return {"items": faults.query(check_key(network) if network else None, time.time() - hours * 3600)}
