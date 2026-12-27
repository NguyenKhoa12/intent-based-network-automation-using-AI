import time

from ..adapters import agent, services
from ..errors import IBNError
from ..ssot.network_model import check_key, network_label, network_title, read_live_state, running_network

CACHE_SECONDS = 5
_cache = {}


def _owners(live):
    """{IP: (thiết bị, tên hiển thị)} của host / router trong trạng thái mạng đang chạy."""
    out = {}
    for n in (live or {}).get("nodes", []):
        if n.get("ip") and n.get("type") in ("host", "router"):
            out[n["ip"]] = (n["id"], n.get("label") if n.get("label") not in (None, n["id"]) else None)
        if n.get("lan"):
            out.setdefault(n["lan"].split("/")[0], (n["id"], n.get("label")))
        for z in n.get("zones") or ():
            if z.get("routed"):
                continue
            if z.get("gw"):
                out.setdefault(z["gw"], (n["id"], n.get("label")))
            if z.get("vip"):
                out.setdefault(z["vip"], (n["id"], f"Gateway ảo VRRP · {z.get('label') or z.get('zone')}"))
    return out


def enrich(data, live):
    """Thêm tên thiết bị hai đầu, ứng dụng (theo cổng), tên lớp DSCP cho từng luồng; tổng theo ứng dụng tính trên mọi luồng (agent cũ: trên các luồng nhận được)."""
    owners = _owners(live)
    for f in data.get("flows") or ():
        src, dst = owners.get(f["src"]), owners.get(f["dst"])
        app = services.app_of(f["proto"], f["sport"], f["dport"])
        f.update(src_node=src[0] if src else None, src_label=src[1] if src else None, dst_node=dst[0] if dst else None,
                 dst_label=dst[1] if dst else None, proto_name=services.PROTO_NAMES.get(f["proto"], str(f["proto"])),
                 app=app, app_label=services.APP_LABELS.get(app) if app else None,
                 dscp_name=services.DSCP_NAMES.get(f["dscp"], str(f["dscp"])))
    if data.get("apps") is None:
        data["apps"] = services.by_app(data.get("flows") or ())
    return data


def view(key, limit=100, fresh=False):
    """Giám sát › Luồng lưu lượng: luồng NetFlow v5 mà các switch Open vSwitch gửi về bộ thu trong netlab-agent."""
    key = check_key(key)
    st, run_key, why = running_network()
    if key != run_key:
        raise IBNError(400, why if run_key is None and why else
                       f"{network_title(key, True)} chưa chạy: luồng NetFlow chỉ có khi mạng đang chạy.")
    if "netflow" not in (st.get("ops") or []):
        raise IBNError(503, "Dịch vụ netlab-agent đang chạy code cũ (chưa có lệnh netflow): chạy "
                            "sudo systemctl restart netlab-agent trong máy ảo.")
    ck, now = (st.get("run_id"), int(limit)), time.time()
    hit = _cache.get(ck)
    if hit and not fresh and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    data = enrich(agent.call_agent({"op": "netflow", "limit": int(limit)}, timeout=15), read_live_state())
    data.update(network=key, network_label=network_label(key), info=st.get("netflow"))
    if len(_cache) > 16:
        _cache.clear()
    _cache[ck] = (now, data)
    return data
