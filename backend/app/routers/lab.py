import re

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from ibn.adapters import agent
from ibn.errors import IBNError
from ibn.nms import certs, lab_servers
from ibn.ssot import sites
from ibn.ssot.audit import audit
from ibn.ssot.network_model import read_live_state

from ..security import get_current_user, require_perm

router = APIRouter(prefix="/api/lab", tags=["lab"])
can_control = Depends(require_perm("network.control"))

NAME = re.compile(r"^[A-Za-z0-9_\-]{1,32}$")
L2_KINDS = {"arp": "ARP giả (DAI)", "ip": "IP nguồn giả (IP Source Guard)", "dhcp": "máy chủ DHCP giả (DHCP Snooping)",
            "bpdu": "BPDU của switch lạ (BPDU Guard)", "storm": "bão broadcast (Storm Control)",
            "guest": "gói tới máy khách khác (cách ly VLAN khách)"}
PORT_RE = re.compile(r"^[A-Za-z0-9_.-]{1,32}$")
DOT1X_ACTIONS = {"logoff": "đăng xuất 802.1X", "logon": "đăng nhập 802.1X", "reauthenticate": "xác thực lại 802.1X"}


class RouterBody(BaseModel):
    router: str


class L2TestBody(BaseModel):
    host: str
    kind: str


class ReopenBody(BaseModel):
    port: str
    host: str


class Dot1xBody(BaseModel):
    host: str
    action: str


class SnmpBody(BaseModel):
    router: str
    src: str | None = None


class SshBody(BaseModel):
    router: str
    src: str


def _name(v):
    """Kiểm tra tên thiết bị hợp lệ, sai -> HTTP 400"""
    if not NAME.match(v or ""):
        raise HTTPException(400, f"Tên không hợp lệ: {v}")
    return v


def _need_op(op):
    """Dịch vụ netlab-agent còn chạy code cũ thì chưa có lệnh mới"""
    st = agent.status()
    if not st.get("available"):
        raise HTTPException(503, "Dịch vụ netlab-agent chưa chạy")
    if op not in st.get("ops", []):
        raise HTTPException(503, f"Dịch vụ netlab-agent đang chạy code cũ (chưa có lệnh {op}). "
                                 "Khởi động lại: sudo systemctl restart netlab-agent")


def _ask(op, timeout=60, **payload):
    """Gọi một lệnh xem / thử của agent"""
    _need_op(op)
    return agent.call_agent({"op": op, **payload}, timeout=timeout)


def _act(user, op, title, detail, timeout=90, **payload):
    """Gọi một thao tác của agent và ghi nhật ký kiểm toán cả khi lỗi"""
    _need_op(op)
    try:
        resp = agent.call_agent({"op": op, **payload}, timeout=timeout)
    except IBNError as e:
        audit(user, "network", title, f"{detail} — lỗi: {e.detail}", result="error")
        raise
    return resp


def _scope(user):
    """Hàm lọc thiết bị theo phạm vi xem của tài khoản: None = xem cả doanh nghiệp"""
    codes = sites.view_scope(user)
    if codes is None:
        return None
    nodes = sites.site_map(sites.primary_key())["nodes"]
    return lambda name: nodes.get(name) in codes


@router.get("/summary")
def summary(user: dict = Depends(get_current_user)):
    """Tóm tắt phần tái hiện mạng doanh nghiệp: định tuyến động, đồng bộ phiên, máy chủ ứng dụng, nhật ký, IPsec, QoS WAN, quản trị, an ninh lớp 2, 802.1X"""
    out = _ask("lab_view")
    out["servers"] = lab_servers.merge(out.get("servers"), read_live_state(), agent.status().get("services"))
    ok = _scope(user)
    if ok:
        out["servers"] = [s for s in out.get("servers", []) if ok(s["node"])]
    return out


@router.get("/routing")
def routing(user: dict = Depends(get_current_user)):
    """Phiên BFD, BGP, OSPF và tuyến BIRD của từng router"""
    out = _ask("routing_view")
    ok = _scope(user)
    if ok:
        out["nodes"] = [n for n in out.get("nodes", []) if ok(n.get("node"))]
    return out


@router.get("/ipsec")
def ipsec(user: dict = Depends(get_current_user)):
    """Mã hóa overlay: chứng thư router, SA, bộ đếm gói từng cặp đường hầm"""
    out = _ask("ipsec_view")
    ok = _scope(user)
    if ok:
        out["pairs"] = [p for p in out.get("pairs", []) if ok(p.get("a")) or ok(p.get("b"))]
        out["certs"] = [c for c in out.get("certs", []) if ok(c.get("router"))]
    wait = certs.waiting(sites.primary_key())
    out["certs"] = [{**c, "request": wait.get((certs.RESTORE if c.get("revoked") else certs.REVOKE, c.get("router")))} for c in out.get("certs", [])]
    return out


@router.post("/ipsec/revoke")
def ipsec_revoke(body: RouterBody, user: dict = can_control):
    """Thu hồi chứng thư của một router (qua bước phê duyệt): mọi đường hầm tới router đó bị chặn đến khi khôi phục"""
    name = _name(body.router)
    _need_op("ipsec_revoke")
    return certs.submit(user, certs.REVOKE, name)


@router.post("/ipsec/restore")
def ipsec_restore(body: RouterBody, user: dict = can_control):
    """Cấp lại chứng thư đã thu hồi (qua bước phê duyệt) và cài khóa mới cho các đường hầm của router"""
    name = _name(body.router)
    _need_op("ipsec_restore")
    return certs.submit(user, certs.RESTORE, name)


@router.post("/ipsec/rekey")
def ipsec_rekey(user: dict = can_control):
    """Đổi khóa ngay mọi đường hầm"""
    sites.require_enterprise(user, "đổi khóa mọi đường hầm IPsec")
    resp = _act(user, "ipsec_rekey", "Đổi khóa IPsec", "mọi cặp đường hầm")
    audit(user, "network", "Đổi khóa IPsec", f"đổi khóa {resp.get('rekeyed', 0)} cặp đường hầm")
    return resp


@router.get("/syslog")
def syslog(query: str | None = Query(None, max_length=100), src: str | None = Query(None, max_length=40),
           min_sev: int | None = Query(None, ge=0, le=7), limit: int = Query(200, ge=1, le=1000),
           user: dict = Depends(get_current_user)):
    """Nhật ký tập trung trên máy chủ Syslog: lọc theo chữ, máy gửi, mức nghiêm trọng"""
    out = _ask("syslog_tail", query=query, src=src, min_sev=min_sev, limit=limit)
    ok = _scope(user)
    if ok:
        out["rows"] = [r for r in out.get("rows", []) if r.get("host") and ok(r["host"])]
    return out


@router.get("/l2sec")
def l2sec(user: dict = Depends(get_current_user)):
    """Bảng gắn kết DHCP Snooping / DAI / IP Source Guard và số gói giả mạo bị chặn trên từng cổng"""
    out = _ask("l2sec_view")
    ok = _scope(user)
    if ok:
        out["bindings"] = [b for b in out.get("bindings", []) if ok(b.get("host"))]
        g = out.get("guard") or {}
        for part, field in (("bpdu", "disabled"), ("storm", "active")):
            if isinstance(g.get(part), dict):
                g[part][field] = [d for d in g[part].get(field) or [] if ok(d.get("host"))]
        if "events" in g:
            g["events"] = [e for e in g["events"] or [] if ok(e.get("host"))]
    return out


@router.post("/l2sec/test")
def l2sec_test(body: L2TestBody, user: dict = can_control):
    """Gửi gói giả mạo từ một máy và xem switch có chặn không"""
    if body.kind not in L2_KINDS:
        raise HTTPException(400, "Loại thử phải là arp, ip, dhcp, bpdu, storm hoặc guest")
    host = _name(body.host)
    sites.check_nodes(user, [host], f"thử gửi {L2_KINDS[body.kind]} từ {host}")
    detail = f"{L2_KINDS[body.kind]} từ {host}"
    resp = _act(user, "l2sec_test", "Thử an ninh lớp 2", detail, timeout=120, host=host, kind=body.kind)
    audit(user, "network", "Thử an ninh lớp 2", f"{detail}: {'bị chặn' if resp.get('blocked') else 'chưa thấy chặn'}")
    return resp


@router.post("/l2sec/reopen")
def l2sec_reopen(body: ReopenBody, user: dict = can_control):
    """Mở lại cổng access mà BPDU Guard đã khóa"""
    if not PORT_RE.match(body.port):
        raise HTTPException(400, "Tên cổng không hợp lệ")
    host = _name(body.host)
    sites.check_nodes(user, [host], f"mở lại cổng {body.port} nối {host}")
    detail = f"cổng {body.port} nối {host}"
    resp = _act(user, "l2guard_reopen", "Mở lại cổng BPDU Guard", detail, port=body.port)
    audit(user, "network", "Mở lại cổng BPDU Guard", detail)
    return resp


@router.get("/dot1x")
def dot1x(user: dict = Depends(get_current_user)):
    """Trạng thái xác thực 802.1X từng cổng"""
    out = _ask("dot1x_view")
    ok = _scope(user)
    if ok:
        out["ports"] = [p for p in out.get("ports", []) if ok(p.get("host"))]
        out["events"] = [e for e in out.get("events", []) if ok(e.get("host"))]
    return out


@router.post("/dot1x/action")
def dot1x_action(body: Dot1xBody, user: dict = can_control):
    """Đăng xuất / đăng nhập lại 802.1X trên một máy để xem cổng đóng / mở"""
    if body.action not in DOT1X_ACTIONS:
        raise HTTPException(400, "Thao tác phải là logoff, logon hoặc reauthenticate")
    host = _name(body.host)
    sites.check_nodes(user, [host], f"{DOT1X_ACTIONS[body.action]} trên {host}")
    detail = f"{DOT1X_ACTIONS[body.action]} trên {host}"
    resp = _act(user, "dot1x_action", "802.1X", detail, host=host, action=body.action)
    state = f"cổng {'đóng' if resp.get('blocked') else 'mở'}"
    if resp.get("success"):
        audit(user, "network", "802.1X", f"{detail}: {state}")
    else:
        audit(user, "network", "802.1X", f"{detail} — máy không nhận lệnh, {state}", result="error")
    return resp


@router.post("/snmp")
def snmp(body: SnmpBody, user: dict = can_control):
    """Máy quản trị đọc SNMPv3 (authPriv) của một router: thông tin hệ thống và bảng cổng"""
    name = _name(body.router)
    src = _name(body.src) if body.src else None
    sites.check_nodes(user, [name] + ([src] if src else []), f"hỏi SNMP router {name}")
    resp = _act(user, "snmp_poll", "Hỏi SNMP", name, timeout=60, router=name, src=src)
    audit(user, "network", "Hỏi SNMP", f"{resp.get('src')} → {name}: {'đọc được' if resp.get('success') else 'không trả lời'}")
    return resp


@router.post("/ssh")
def ssh(body: SshBody, user: dict = can_control):
    """Thử SSH vào router từ một máy (máy quản trị được vào, máy thường bị CoPP chặn)"""
    name, src = _name(body.router), _name(body.src)
    sites.check_nodes(user, [name, src], f"thử SSH từ {src} vào {name}")
    resp = _act(user, "ssh_check", "Thử SSH quản trị", f"{src} → {name}", timeout=30, router=name, src=src)
    audit(user, "network", "Thử SSH quản trị", f"{src} → {name}: {'vào được' if resp.get('success') else 'không vào được'}")
    return resp


@router.get("/qos")
def qos(user: dict = Depends(get_current_user)):
    """Hàng đợi ưu tiên theo DSCP trên đường hầm WAN: số gói, byte, gói bị bỏ của từng lớp"""
    out = _ask("qos_view")
    ok = _scope(user)
    if ok:
        out["tunnels"] = [t for t in out.get("tunnels", []) if ok(t.get("router"))]
    return out
