import threading
import time

from . import config, lifecycle
from .ai import settings as ai
from .errors import IBNError
from .nms import certs
from .ssot import requests, sites, store, users
from .ssot.audit import audit
from .ssot.network_model import check_key, network_label

ACTION_APPROVE = "Duyệt yêu cầu"
ACTION_REJECT = "Từ chối yêu cầu"
OP_LABELS = {"create": "Tạo / sửa theo câu intent", "update": "Sửa / bật / tắt intent", "delete": "Xóa intent",
             "copy": "Sao chép cấu hình", "restore": "Hoàn tác phiên", "rollback": "Quay lại phiên bản",
             "import": "Nhập intent từ file", "goal": "Kế hoạch mục tiêu", **certs.LABELS}
_lock = threading.Lock()

_OPS = {
    "create": lambda u, a, ap: lifecycle.create(u, a["network"], a["text"], a["apply"], approval=ap, parsed=a.get("parsed")),
    "update": lambda u, a, ap: lifecycle.update(u, a["network"], a["id"], a.get("text"), a.get("enabled"), a["apply"], approval=ap,
                                                parsed=a.get("parsed")),
    "delete": lambda u, a, ap: lifecycle.delete(u, a["network"], a["id"], a["apply"], approval=ap),
    "copy": lambda u, a, ap: lifecycle.copy(u, a["source"], a["target"], a["move"], approval=ap),
    "restore": lambda u, a, ap: lifecycle.restore(u, a["network"], a["snapshot"], a["summary"], a["apply"], approval=ap),
    "rollback": lambda u, a, ap: lifecycle.rollback(u, a["rid"], a["apply"], approval=ap),
    "import": lambda u, a, ap: lifecycle.file_import(u, a["network"], a["items"], a["mode"], a["apply"], a.get("filename"), approval=ap),
    "goal": lambda u, a, ap: lifecycle.goal_apply(u, a["network"], a["sentence"], a["items"], a["apply"], approval=ap),
    **certs.APPROVED,
}


def settings():
    """Cài đặt phê duyệt: bắt buộc duyệt, tự duyệt, chấm rủi ro"""
    return {"required": lifecycle.approval_required(), "allow_self": config.APPROVAL_ALLOW_SELF, "super_admin_bypass": True,
            "risk": {"on": ai.on("KT01"), "auto_approve_low": ai.get("KT01", "auto_approve_low", False),
                     "high_needs_other": ai.get("KT01", "high_needs_other", False)}}


def set_required(user, on):
    """Bật/tắt bước phê duyệt."""
    requests.set_required(on)
    audit(user, "config", "Bật bước phê duyệt" if on else "Tắt bước phê duyệt",
          "Thay đổi intent, thu hồi và khôi phục chứng thư phải được duyệt rồi mới triển khai" if on
          else "Lưu xong là triển khai ngay, không ai duyệt")
    return settings()


def waiting(user):
    """Yêu cầu đang chờ mà tài khoản này duyệt được (đúng quyền, đúng phạm vi chi nhánh, không phải của mình): số lượng và yêu cầu mới nhất"""
    out = []
    for r in requests.query(status="pending") if users.has(user, "config.approve") else []:
        try:
            if _own(user, r):
                continue
            _check_scope(user, r, "duyệt")
        except IBNError:
            continue
        out.append(r)
    return {"count": len(out), "last": {k: out[0][k] for k in ("id", "username", "summary", "reason")} if out else None}


def _reviewable(user, r):
    """Tài khoản này có quyền duyệt và quản lý mọi nơi yêu cầu chạm tới không"""
    if not users.has(user, "config.approve"):
        return False
    try:
        _check_scope(user, r, "duyệt")
    except IBNError:
        return False
    return True


def _view(r, current, user=None):
    """Yêu cầu kèm nhãn, cờ "cấu hình đã đổi sau khi gửi" (lúc duyệt sẽ kiểm tra lại) và cờ người đang xem duyệt được."""
    cur = current.get(r["network"])
    plan = r["proposal"].get("plan") or {}
    tunnels = r["proposal"].get("tunnels") or []
    return {
        **{k: v for k, v in r.items() if k not in ("args", "signature")},
        "network_label": network_label(r["network"]),
        "op_label": OP_LABELS.get(r["op"], r["op"]),
        "apply": (r["args"] or {}).get("apply", True),
        "target": (r["args"] or {}).get("id"),
        "stale": r["status"] == "pending" and r["op"] not in certs.OPS and cur != r["based_on"],
        "current_revision": cur,
        "plan_counts": {"add": len(plan.get("add", [])) + (len(tunnels) if r["op"] == certs.RESTORE else 0),
                        "remove": len(plan.get("remove", [])) + (len(tunnels) if r["op"] == certs.REVOKE else 0)},
        "sites": r["proposal"].get("sites"),
        "outside": r["proposal"].get("outside") or [],
        **({"reviewable": _reviewable(user, r)} if user else {}),
    }


def _check_scope(user, r, what):
    """Duyệt / từ chối / hẹn giờ một yêu cầu: tài khoản giới hạn chi nhánh phải quản lý mọi chi nhánh yêu cầu chạm tới"""
    need = (r.get("proposal") or {}).get("sites") or [sites.ALL]
    sites.check_sites(user, {None if c == sites.ALL else c for c in need}, f"{what} yêu cầu #{r['id']}")


def list_requests(network=None, status=None, limit=200, user=None):
    """Yêu cầu (mới nhất trước) kèm cài đặt và số yêu cầu đang chờ."""
    key = check_key(network) if network else None
    current = store.current_ids()
    return {"requests": [_view(r, current, user) for r in requests.query(key, status, limit)],
            "pending": requests.count_pending(key), **settings()}


def get(rid, user=None):
    """Chi tiết một yêu cầu thay đổi, không có thì 404"""
    r = requests.get(rid)
    if not r:
        raise IBNError(404, f"Không có yêu cầu #{rid}")
    return _view(r, store.current_ids(), user)


def _pending(rid):
    """Yêu cầu đang chờ duyệt, không có / đã xử lý thì báo lỗi"""
    r = requests.get(rid)
    if not r:
        raise IBNError(404, f"Không có yêu cầu #{rid}")
    if r["status"] != "pending":
        raise IBNError(409, f"Yêu cầu #{rid} đã được xử lý ({r['status_label'].lower()}"
                            + (f" bởi {r['reviewer']}" if r["reviewer"] else "") + ").")
    return r


def _own(user, r):
    """Người duyệt chính là người gửi mà không được phép tự duyệt (Super Admin vốn không cần duyệt)"""
    return not config.APPROVAL_ALLOW_SELF and r["username"] == user["username"] and not lifecycle.bypasses_approval(user)


def approve(user, rid):
    """Duyệt yêu cầu rid (xem đầu file): kiểm tra lại, lưu phiên bản, triển khai nếu mạng đang chạy."""
    with _lock:
        r = _pending(rid)
        if _own(user, r):
            raise IBNError(403, "Không được tự duyệt yêu cầu của mình: cần một tài khoản khác có quyền duyệt.")
        _check_scope(user, r, "duyệt")
        rk = (r.get("proposal") or {}).get("risk") or {}
        high = rk.get("score") is not None and rk["score"] >= ai.get("KT01", "high", 0.6)
        if high and ai.get("KT01", "high_needs_other", False) and r["username"] == user["username"]:
            raise IBNError(403, f"Yêu cầu có điểm rủi ro Cao ({rk.get('score')}: {'; '.join(rk.get('reasons') or [])}) — theo cài "
                                "đặt KT01, thay đổi rủi ro cao phải do một tài khoản KHÁC duyệt (người vẫn quyết định, AI chỉ phân cấp).")
        label = network_label(r["network"])
        requester = {"username": r["username"], "role": r["role"], "sid": r["sid"], "ip": r["ip"]}
        ap = {"by": user["username"], "request": rid, "signature": r["signature"], "user": user}
        try:
            result = _OPS[r["op"]](requester, r["args"], ap)
        except IBNError as e:
            requests.close(rid, "failed", user["username"], e.detail)
            audit(user, "intent", ACTION_APPROVE, f"[{label}] yêu cầu #{rid} của {r['username']} ({r['summary']}) "
                                                  f"không duyệt được: {e.detail}", result="error")
            raise IBNError(e.status_code, f"Không duyệt được yêu cầu #{rid}: {e.detail}")
        rev = result.get("revision")
        requests.close(rid, "approved", user["username"], revision_id=rev)
        audit(user, "intent", ACTION_APPROVE, f"[{label}] yêu cầu #{rid} của {r['username']}: {r['summary']}"
                                              + (f" → phiên bản #{rev}" if rev else ""), revision_id=rev)
    return {**result, "request": get(rid)}


def set_reason(user, rid, text):
    """Người gửi ghi hoặc sửa lý do trình bày của yêu cầu mình gửi, khi yêu cầu còn chờ duyệt"""
    r = _pending(rid)
    if r["username"] != user["username"]:
        raise IBNError(403, "Chỉ người gửi mới ghi được lý do của yêu cầu này.")
    if not requests.set_reason(rid, user["username"], text):
        raise IBNError(409, f"Yêu cầu #{rid} vừa được người khác xử lý.")
    audit(user, "intent", "Ghi lý do yêu cầu", f"[{network_label(r['network'])}] yêu cầu #{rid}: {requests.clean_reason(text) or '(bỏ trống)'}")
    return {"request": get(rid, user)}


def schedule(user, rid, at):
    """Hẹn giờ duyệt + triển khai yêu cầu rid lúc at (giây, epoch); at None = bỏ hẹn."""
    r = _pending(rid)
    _check_scope(user, r, "hẹn giờ triển khai")
    label = network_label(r["network"])
    if at is not None:
        now = time.time()
        if not isinstance(at, (int, float)) or at < now - 60:
            raise IBNError(400, "Giờ hẹn đã qua — chọn một thời điểm trong tương lai.")
        if at > now + 30 * 86400:
            raise IBNError(400, "Chỉ hẹn trong vòng 30 ngày.")
        if _own(user, r):
            raise IBNError(403, "Không được tự duyệt yêu cầu của mình, kể cả hẹn giờ.")
        at = max(at, now)
    if not requests.schedule(rid, at, user["username"]):
        raise IBNError(409, f"Yêu cầu #{rid} vừa được người khác xử lý.")
    when = time.strftime("%H:%M %d/%m/%Y", time.localtime(at)) if at else None
    audit(user, "intent", "Hẹn giờ triển khai" if at else "Bỏ hẹn giờ triển khai",
          f"[{label}] yêu cầu #{rid} của {r['username']}: {r['summary']}" + (f" — duyệt + triển khai lúc {when}" if when else ""))
    return {"request": get(rid)}


def run_due(now=None):
    """Vòng nền: duyệt (thay người đã hẹn) các yêu cầu tới giờ hẹn -> [{id, ok, revision?, error?}]."""
    from .ssot import alerts
    now = now or time.time()
    out = []
    for r in requests.due(now):
        who = users.find(r["scheduled_by"]) if r.get("scheduled_by") else None
        actor = {**(who or {"username": r["scheduled_by"] or "hệ thống", "role": None}), "sid": None, "ip": None}
        label = network_label(r["network"])
        if not who or who["status"] != "active" or not users.has(who, "config.approve"):
            requests.close(r["id"], "failed", actor["username"], "Người hẹn giờ không còn quyền duyệt lúc tới giờ.")
            audit(actor, "intent", ACTION_APPROVE, f"[{label}] yêu cầu #{r['id']} hẹn giờ không chạy: người hẹn không còn quyền duyệt",
                  result="error")
            alerts.raise_alert(r["network"], "change", "change", f"Triển khai theo lịch yêu cầu #{r['id']} ({r['summary']}) không "
                               "chạy: người hẹn không còn quyền duyệt", "warning", f"change:{r['id']}")
            out.append({"id": r["id"], "ok": False, "error": "người hẹn không còn quyền"})
            continue
        try:
            res = approve(actor, r["id"])
            out.append({"id": r["id"], "ok": True, "revision": res.get("revision"),
                        "applied": (res.get("apply") or {}).get("applied")})
            rb = res.get("rollback") or res.get("auto_rollback")
            if rb:
                alerts.raise_alert(r["network"], "change", "change", f"Triển khai theo lịch yêu cầu #{r['id']} ({r['summary']}) "
                                   "không đạt kiểm chứng, hệ thống đã tự quay lại phiên bản trước", "warning", f"change:{r['id']}")
        except IBNError as e:
            if requests.get(r["id"])["status"] == "pending":
                requests.close(r["id"], "failed", actor["username"], e.detail)
            alerts.raise_alert(r["network"], "change", "change", f"Triển khai theo lịch yêu cầu #{r['id']} ({r['summary']}) không "
                               f"duyệt được: {e.detail}", "warning", f"change:{r['id']}")
            out.append({"id": r["id"], "ok": False, "error": e.detail})
    return out


def reject(user, rid, note=None):
    """Từ chối (hoặc người gửi tự rút lại) yêu cầu rid."""
    r = _pending(rid)
    if r["username"] != user["username"]:
        if not (users.has(user, "config.write") or users.has(user, "config.approve")):
            raise IBNError(403, "Chỉ rút lại được yêu cầu do chính bạn gửi.")
        _check_scope(user, r, "từ chối")
    note = (note or "").strip()[:500] or None
    if not requests.close(rid, "rejected", user["username"], note):
        raise IBNError(409, f"Yêu cầu #{rid} vừa được người khác xử lý.")
    verb = "Rút lại" if r["username"] == user["username"] else "Từ chối"
    audit(user, "intent", ACTION_REJECT, f"[{network_label(r['network'])}] {verb.lower()} yêu cầu #{rid} của {r['username']}: "
                                         f"{r['summary']}" + (f" — lý do: {note}" if note else ""))
    return {"request": get(rid)}
