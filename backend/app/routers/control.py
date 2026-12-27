import re

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ibn.adapters import agent
from ibn.assurance import sdwan
from ibn.errors import IBNError
from ibn.ssot import sites
from ibn.ssot.audit import audit

from ..security import get_current_user, require_perm

router = APIRouter(prefix="/api/control", tags=["control"])
can_control = Depends(require_perm("network.control"))

NAME = re.compile(r"^[A-Za-z0-9_\-]{1,32}$")


def _name(v: str) -> str:
    """Kiểm tra tên thiết bị hợp lệ, sai -> HTTP 400"""
    if not NAME.match(v or ""):
        raise HTTPException(400, f"Tên không hợp lệ: {v}")
    return v


def _run(user, action, detail, payload, timeout=90):
    """Gọi dịch vụ điều khiển và ghi nhật ký cả khi thành công lẫn thất bại."""
    try:
        resp = agent.call_agent(payload, timeout=timeout)
    except IBNError as e:
        audit(user, "network", action, f"{detail} — lỗi: {e.detail}", result="error")
        raise
    return resp


def _need_op(op):
    """Dịch vụ netlab-agent còn chạy code cũ thì chưa có lệnh mới"""
    st = agent.status()
    if st.get("available") and op not in st.get("ops", []):
        raise HTTPException(503, f"Dịch vụ netlab-agent đang chạy code cũ (chưa có lệnh {op}). "
                                 "Khởi động lại: sudo systemctl restart netlab-agent")


class PairBody(BaseModel):
    src: str
    dst: str


class ServiceBody(BaseModel):
    src: str
    kind: str
    name: str | None = None
    server: str | None = None
    port: int | None = None


class LinkBody(BaseModel):
    a: str
    b: str
    up: bool


class MeasureBody(BaseModel):
    count: int = 10


class ImpairBody(BaseModel):
    site: str
    wan: str
    delay: float | None = None
    jitter: float | None = None
    loss: float | None = None
    reset: bool = False


@router.get("/status", dependencies=[Depends(get_current_user)])
def status():
    """available=false: dịch vụ netlab-agent chưa chạy; running=false kèm booting: agent đang dựng mạng hoặc dựng lỗi."""
    return agent.status()


@router.get("/sdn", dependencies=[Depends(get_current_user)])
def sdn_view():
    """Hạ tầng › SDN Controller: switch, liên kết, host và flow mà ONOS đang giữ cho mạng đang chạy"""
    _need_op("sdn_view")
    return agent.call_agent({"op": "sdn_view"}, timeout=30)


@router.post("/pingall")
def pingall(user: dict = can_control):
    """Ping mọi cặp máy trong mạng"""
    sites.require_enterprise(user, "pingall (ping mọi cặp máy)")
    resp = _run(user, "pingall", "", {"op": "pingall"}, timeout=180)
    audit(user, "network", "pingall", f"Mất gói {resp.get('loss')}%")
    return resp


@router.post("/ping")
def ping(body: PairBody, user: dict = can_control):
    """Ping giữa hai máy"""
    detail = f"{_name(body.src)} → {_name(body.dst)}"
    sites.check_nodes(user, [body.src], f"ping từ {body.src}")
    resp = _run(user, "ping", detail, {"op": "ping", "src": body.src, "dst": body.dst})
    audit(user, "network", "ping", f"{detail}: mất gói {resp.get('loss')}%")
    return resp


@router.post("/iperf")
def iperf(body: PairBody, user: dict = can_control):
    """Đo băng thông giữa hai máy bằng iperf"""
    detail = f"{_name(body.src)} → {_name(body.dst)}"
    sites.check_nodes(user, [body.src], f"đo băng thông từ {body.src}")
    resp = _run(user, "iperf", detail, {"op": "iperf", "src": body.src, "dst": body.dst})
    audit(user, "network", "iperf", f"{detail}: {resp.get('mbps')} Mbit/s")
    return resp


SERVICE_KINDS = {"dns": "DNS", "dhcp": "DHCP", "web": "Web HTTPS", "mail": "Mail", "ntp": "NTP", "syslog": "Syslog", "tcp": "Cổng TCP"}
NEW_KINDS = ("web", "mail", "ntp", "syslog", "tcp")


@router.post("/service-check")
def service_check(body: ServiceBody, user: dict = can_control):
    """Thử dịch vụ từ một host của mạng đang chạy: DNS, DHCP (xin IP thử, không nhận cấp), web HTTPS, mail, NTP, Syslog, cổng TCP"""
    if body.kind not in SERVICE_KINDS:
        raise HTTPException(400, f"Loại phép thử phải là một trong: {', '.join(SERVICE_KINDS)}")
    _need_op("svc_check")
    if body.kind in NEW_KINDS and "lab" not in agent.status().get("features", []):
        raise HTTPException(503, "Dịch vụ netlab-agent đang chạy code cũ (chưa có máy chủ ứng dụng). "
                                 "Khởi động lại: sudo systemctl restart netlab-agent")
    target = body.name if body.kind in ("dns", "web") else (f"{body.server}:{body.port}" if body.kind == "tcp" else body.server)
    detail = f"{SERVICE_KINDS[body.kind]} từ {_name(body.src)}" + (f": {target}" if target else "")
    sites.check_nodes(user, [body.src], f"thử {SERVICE_KINDS[body.kind]} từ {body.src}")
    resp = _run(user, "Thử dịch vụ mạng", detail, {"op": "svc_check", "src": body.src, "kind": body.kind, "name": body.name,
                                                    "server": body.server, "port": body.port})
    audit(user, "network", "Thử dịch vụ mạng", f"{detail} — {resp.get('error') or 'có trả lời'}")
    return resp


@router.post("/link")
def link(body: LinkBody, user: dict = can_control):
    """Bật / tắt một liên kết giữa hai thiết bị"""
    detail = f"{_name(body.a)} ↔ {_name(body.b)} {'up' if body.up else 'down'}"
    sites.check_nodes(user, [body.a, body.b], f"bật / tắt liên kết {body.a} ↔ {body.b}")
    resp = _run(user, "Bật/tắt liên kết", detail, {"op": "link", "a": body.a, "b": body.b, "up": body.up})
    audit(user, "network", "Bật/tắt liên kết", detail)
    return resp


@router.post("/wan/measure")
def wan_measure(body: MeasureBody, user: dict = can_control):
    """Đo độ trễ / jitter / mất gói thật của từng đường WAN (ping từ router chi nhánh tới hub)"""
    return sdwan.measure(user, body.count)


@router.post("/wan/impair")
def wan_impair(body: ImpairBody, user: dict = can_control):
    """Giả lập đường WAN kém (hoặc trả về như cũ) để thử chuyển đường theo SLA."""
    sites.check_sites(user, {body.site}, f"giả lập đường {body.wan} của {body.site}")
    _need_op("wan_impair")
    if body.reset:
        detail = f"{_name(body.site)} {body.wan}: trả về thông số ban đầu"
    else:
        parts = [f"{k} {v:g}{u}" for k, v, u in (("trễ", body.delay, "ms"), ("jitter", body.jitter, "ms"), ("mất gói", body.loss, "%")) if v is not None]
        detail = f"{_name(body.site)} {body.wan}: {', '.join(parts) or 'không đổi'}"
    payload = {"op": "wan_impair", **body.model_dump()}
    resp = _run(user, "Giả lập đường WAN", detail, payload)
    audit(user, "sdwan", "Giả lập đường WAN", detail)
    return resp
