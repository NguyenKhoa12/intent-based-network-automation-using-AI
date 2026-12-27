from functools import partial

from .. import lifecycle
from ..adapters import agent
from ..errors import IBNError
from ..ssot import requests, sites
from ..ssot.audit import audit
from ..ssot.network_model import network_label

REVOKE, RESTORE = "ipsec_revoke", "ipsec_restore"
OPS = {REVOKE: {"title": "Thu hồi chứng thư", "action": "revoke", "result": "blocked", "effect": "chặn {} cặp đường hầm"},
       RESTORE: {"title": "Khôi phục chứng thư", "action": "restore", "result": "restored", "effect": "mã hóa lại {} cặp đường hầm"}}
LABELS = {op: f"{o['title']} router" for op, o in OPS.items()}
SUPER_ADMIN_NOTE = "Super Admin: làm thẳng, không cần bước phê duyệt"


def _what(op, router):
    """Mô tả thao tác để báo quyền: "thu hồi chứng thư của r3" """
    title = OPS[op]["title"]
    return f"{title[0].lower()}{title[1:]} của {router}"


def _tunnels(op, router):
    """Các cặp đường hầm sẽ bị chặn (thu hồi) hoặc mã hóa lại (khôi phục); chứng thư không ở đúng trạng thái thì báo lỗi"""
    view = agent.call_agent({"op": "ipsec_view"}, timeout=60)
    cert = next((c for c in view.get("certs") or [] if c.get("router") == router), None)
    if not cert:
        raise IBNError(404, f"{router} không có chứng thư overlay.")
    if bool(cert.get("revoked")) == (op == REVOKE):
        raise IBNError(409, f"Chứng thư của {router} " + ("đã bị thu hồi từ trước." if op == REVOKE else "đang còn hiệu lực, không cần khôi phục."))
    mine = [p for p in view.get("pairs") or [] if router in (p["a"], p["b"])]
    hit = [p for p in mine if (p.get("encrypted") if op == REVOKE else set(p.get("blocked_by") or ()) == {router})]
    return [f"{p['a']}↔{p['b']} ({p['wan']})" for p in hit]


def waiting(key):
    """{(thao tác, router): số yêu cầu} các yêu cầu thu hồi / khôi phục đang chờ duyệt"""
    return {(r["op"], r["args"]["router"]): r["id"] for r in requests.query(key, "pending", 1000) if r["op"] in OPS}


def _run(user, op, router, extra=""):
    """Gọi agent thu hồi / khôi phục chứng thư và ghi nhật ký, kể cả khi lỗi"""
    o = OPS[op]
    try:
        resp = agent.call_agent({"op": op, "router": router}, timeout=90)
    except IBNError as e:
        audit(user, "network", o["title"], f"{router}{extra} — lỗi: {e.detail}", result="error")
        raise
    audit(user, "network", o["title"], f"{router}: {o['effect'].format(len(resp.get(o['result']) or []))}{extra}")
    return resp


def submit(user, op, router):
    """Thu hồi / khôi phục chứng thư của router: qua bước phê duyệt; Super Admin hoặc khi tắt phê duyệt thì làm ngay"""
    sites.check_nodes(user, [router], _what(op, router))
    tunnels = _tunnels(op, router)
    if not lifecycle.approval_required():
        return _run(user, op, router)
    key, o = sites.primary_key(), OPS[op]
    old = waiting(key).get((op, router))
    if old and not lifecycle.bypasses_approval(user):
        raise IBNError(409, f"Yêu cầu #{old} {_what(op, router)} đang chờ duyệt.")
    summary = f"{o['title']} của {router}: {o['effect'].format(len(tunnels))} SD-WAN"
    code = sites.site_map(key)["nodes"].get(router) or sites.ALL
    rid = requests.add(user, key, op, o["action"], {"router": router, "apply": True}, summary, None, f"{op}:{router}",
                       {"sites": [code], "router": router, "tunnels": tunnels})
    if not lifecycle.bypasses_approval(user):
        audit(user, "network", "Gửi yêu cầu phê duyệt", f"[{network_label(key)}] yêu cầu #{rid}: {summary}")
        return {"pending": True, "router": router, "request": requests.get(rid)}
    try:
        resp = _run(user, op, router, f" (yêu cầu #{rid}, Super Admin không qua duyệt)")
    except IBNError as e:
        requests.close(rid, "failed", user["username"], e.detail)
        raise
    requests.close(rid, "approved", user["username"], SUPER_ADMIN_NOTE)
    return resp


def _approved(op, requester, args, approval):
    """Người có quyền đã duyệt: kiểm tra lại phạm vi của người gửi, người duyệt và chứng thư rồi mới gọi agent"""
    router = args["router"]
    for who in (requester, approval["user"]):
        sites.check_nodes(who, [router], _what(op, router))
    _tunnels(op, router)
    return {"revision": None, "device": True, **_run(requester, op, router, f" (yêu cầu #{approval['request']}, {approval['by']} duyệt)")}


APPROVED = {op: partial(_approved, op) for op in OPS}
