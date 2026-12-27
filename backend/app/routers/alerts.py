import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ibn import approval
from ibn.nms import notify
from ibn.nms import alert_rules
from ibn.ssot import alerts, maintenance, sites, users
from ibn.ssot.audit import audit
from ibn.ssot.network_model import check_key, network_label

from ..security import get_current_user, require_perm

router = APIRouter(prefix="/api/alerts", tags=["alerts"])
logged_in = Depends(get_current_user)
can_handle = Depends(require_perm("alert.handle"))
can_system = Depends(require_perm("settings.system"))


def _bad(e):
    """Lỗi dữ liệu đầu vào -> HTTP 400"""
    return HTTPException(400, str(e))


def _view(a):
    """Gắn tên mạng và tên chi nhánh vào một cảnh báo để hiển thị"""
    if a and a.get("network"):
        a["network_label"] = network_label(a["network"])
        a["site_label"] = sites.label(a["network"], a.get("site"))
    return a


def _scope(user):
    """Phạm vi chi nhánh của tài khoản (None = toàn doanh nghiệp) — lọc cảnh báo được thấy."""
    return sites.scope_of(user)


@router.get("")
def list_alerts(network: str | None = None, status: str | None = None, severity: str | None = None, source: str | None = None,
                assignee: str | None = None, q: str | None = None, hours: float = 168, limit: int = 500,
                site: str | None = None, user: dict = logged_in):
    """Danh sách cảnh báo theo bộ lọc (trạng thái, mức độ, nguồn, người xử lý, chi nhánh...), kèm thống kê"""
    key = check_key(network) if network else None
    try:
        alerts.fill_sites(key or sites.primary_key())
    except Exception as e:
        print(f"[alerts] gắn chi nhánh: {e}", flush=True)
    since = time.time() - min(max(hours, 1), 24 * 60) * 3600
    scope = _scope(user)
    items = [_view(a) for a in alerts.query(key, since, limit=limit, status=status or None, severity=severity or None,
                                            source=source or None, q=(q or "").strip()[:100] or None, assignee=assignee or None,
                                            site=site or None, sites=scope)]
    return {"items": items, "stats": alerts.stats(key, since, site=site or None, sites=scope),
            "summary": alerts.summary(key, site=site or None, sites=scope),
            "kinds": alerts.KIND_LABELS, "sources": sorted({a["source"] for a in items})}


@router.get("/summary")
def summary(network: str | None = None, site: str | None = None, user: dict = logged_in):
    """Tóm tắt cho thanh trên cùng: cảnh báo chưa xử lý, lịch bảo trì đang chạy, yêu cầu đang chờ tài khoản này duyệt"""
    key = check_key(network) if network else None
    out = alerts.summary(key, site=site or None, sites=_scope(user))
    w = maintenance.active(key) if key else None
    out["maintenance"] = w or next((m for m in maintenance.list_windows(None, 1) if m["state"] == "active"), None)
    out["approvals"] = approval.waiting(user)
    return out


class NoteBody(BaseModel):
    note: str | None = None


class AssignBody(BaseModel):
    assignee: str | None = None


def _act(fn, *args):
    """Chạy một thao tác trên cảnh báo, lỗi dữ liệu -> HTTP 400"""
    try:
        return _view(fn(*args))
    except ValueError as e:
        raise _bad(e)


def _in_scope(user, aid, what):
    """Xử lý cảnh báo của chi nhánh ngoài phạm vi"""
    a = alerts.get(aid)
    if a is None:
        raise HTTPException(404, f"Không có cảnh báo #{aid}")
    sites.check_sites(user, {a.get("site")}, f"{what} cảnh báo #{aid}")


@router.post("/{aid}/ack")
def ack(aid: int, body: NoteBody, user: dict = can_handle):
    """Xác nhận đã nhận xử lý một cảnh báo"""
    _in_scope(user, aid, "xác nhận")
    a = _act(alerts.ack, aid, user["username"], (body.note or "").strip() or None)
    audit(user, "alert", "Xác nhận cảnh báo", f"#{aid} {a['message'][:200]}")
    return a


@router.post("/{aid}/assign")
def assign(aid: int, body: AssignBody, user: dict = can_handle):
    """Giao cảnh báo cho một tài khoản đang hoạt động (bỏ trống là bỏ giao)"""
    _in_scope(user, aid, "giao xử lý")
    who = (body.assignee or "").strip() or None
    if who:
        u = users.find(who)
        if not u or u["status"] != "active":
            raise HTTPException(400, f"Không có tài khoản đang hoạt động tên {who}.")
        who = u["username"]
    a = _act(alerts.assign, aid, who, user["username"])
    audit(user, "alert", "Giao xử lý cảnh báo", f"#{aid} → {who or '(bỏ giao)'}: {a['message'][:200]}")
    return a


@router.post("/{aid}/note")
def note(aid: int, body: NoteBody, user: dict = can_handle):
    """Thêm ghi chú vào cảnh báo"""
    _in_scope(user, aid, "ghi chú")
    a = _act(alerts.add_note, aid, user["username"], body.note)
    audit(user, "alert", "Ghi chú cảnh báo", f"#{aid}: {(body.note or '')[:200]}")
    return a


@router.post("/{aid}/resolve")
def resolve(aid: int, body: NoteBody, user: dict = can_handle):
    """Đóng cảnh báo bằng tay, kèm ghi chú"""
    _in_scope(user, aid, "đóng")
    a = _act(alerts.close, aid, user["username"], (body.note or "").strip() or None)
    audit(user, "alert", "Đóng cảnh báo", f"#{aid} {a['message'][:200]}" + (f" — {body.note[:200]}" if body.note else ""))
    return a


@router.get("/rules", dependencies=[logged_in])
def get_rules():
    """Các ngưỡng cảnh báo hiện tại"""
    return {"rules": alert_rules.describe()}


@router.put("/rules")
def put_rules(body: dict, user: dict = can_system):
    """Lưu ngưỡng cảnh báo, ghi nhật ký"""
    try:
        out = alert_rules.save(body)
    except ValueError as e:
        raise _bad(e)
    audit(user, "system", "Đổi ngưỡng cảnh báo", ", ".join(f"{alert_rules.RULES[k]['label']} {v}" for k, v in body.items())[:500])
    return {"rules": out}


@router.get("/channels", dependencies=[logged_in])
def get_channels():
    """Các kênh thông báo đã cấu hình và loại kênh hỗ trợ"""
    return {"channels": notify.channels(), "types": notify.TYPES, "kinds": alerts.KIND_LABELS}


@router.put("/channels")
def put_channels(body: dict, user: dict = can_system):
    """Lưu kênh thông báo rồi khởi động lại vòng gửi thông báo"""
    try:
        out = notify.save_channels(body.get("channels"))
    except ValueError as e:
        raise _bad(e)
    audit(user, "system", "Đổi kênh thông báo", ", ".join(f"{c['name']} ({c['type_label']}{'' if c['enabled'] else ', tắt'})"
                                                         for c in out) or "không còn kênh nào")
    notify.start_loop()
    return {"channels": out, "types": notify.TYPES, "kinds": alerts.KIND_LABELS}


@router.post("/channels/test")
def test_channel(body: dict, user: dict = can_system):
    """Gửi thử một thông báo qua kênh đang nhập"""
    try:
        r = notify.send_test(body)
    except ValueError as e:
        raise _bad(e)
    audit(user, "system", "Gửi thử thông báo", f"{body.get('name') or body.get('type')}: {r['detail']}",
          result="ok" if r["ok"] else "error")
    return r


@router.get("/notify-log", dependencies=[logged_in])
def notify_log(limit: int = 100):
    """Lịch sử gửi thông báo"""
    return {"items": notify.history(limit)}


class MaintBody(BaseModel):
    network: str | None = None
    start: float | None = None
    end: float | None = None
    minutes: int | None = None
    reason: str
    mute: bool = True
    pause_fix: bool = True


@router.get("/maintenance", dependencies=[logged_in])
def list_maintenance(network: str | None = None, days: int = 30):
    """Danh sách lịch bảo trì trong số ngày gần đây"""
    key = check_key(network) if network else None
    items = maintenance.list_windows(key, min(max(days, 1), 365))
    for w in items:
        w["network_label"] = network_label(w["network"]) if w["network"] else "Mọi mạng"
    return {"items": items}


@router.post("/maintenance")
def add_maintenance(body: MaintBody, user: dict = can_system):
    """Tạo lịch bảo trì (tắt thông báo / tạm dừng tự khắc phục trong khoảng thời gian)"""
    key = check_key(body.network) if body.network else None
    start = body.start or time.time()
    end = body.end or (start + (body.minutes or 0) * 60)
    try:
        w = maintenance.add(user, key, start, end, body.reason, body.mute, body.pause_fix)
    except ValueError as e:
        raise _bad(e)
    what = ", ".join(x for x, on in (("không gửi thông báo", w["mute"]), ("tạm dừng tự khắc phục", w["pause_fix"])) if on)
    audit(user, "system", "Lịch bảo trì", f"#{w['id']} {network_label(key) if key else 'mọi mạng'}: "
                                          f"{time.strftime('%H:%M %d/%m', time.localtime(w['start']))} – "
                                          f"{time.strftime('%H:%M %d/%m', time.localtime(w['end']))} — {w['reason']} ({what or 'chỉ ghi chú'})")
    return w


@router.delete("/maintenance/{mid}")
def cancel_maintenance(mid: int, user: dict = can_system):
    """Hủy hoặc kết thúc sớm một lịch bảo trì"""
    try:
        w = maintenance.cancel(user, mid)
    except ValueError as e:
        raise _bad(e)
    audit(user, "system", "Kết thúc lịch bảo trì" if w["state"] == "done" else "Hủy lịch bảo trì", f"#{mid} {w['reason']}")
    return w
