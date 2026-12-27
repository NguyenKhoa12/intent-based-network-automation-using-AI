import json
import re
import time

from .. import config
from ..adapters import agent, mininet, vlans
from ..errors import IBNError

LEGACY = "legacy"
NETWORK_RE = re.compile(r"^(legacy|builtin:(single|linear|tree)(,\d{1,2}){1,2}|[A-Za-z0-9_\-]{1,64}:[A-Za-z0-9_\-]{1,32})$")


def check_key(key):
    """Kiểm tra mã mạng hợp lệ"""
    if not key or not NETWORK_RE.match(key):
        raise IBNError(400, "Chưa chọn mạng hoặc tên mạng không hợp lệ.")
    return key


def network_label(key):
    """Tên hiển thị của mạng: mạng doanh nghiệp mang tên doanh nghiệp, mạng khác theo file topo"""
    if key == config.ENTERPRISE_NETWORK:
        from .sites import org
        return org()["name"]
    return network_file(key)


def network_title(key, start=False):
    """Tên mạng đặt trong câu (start: đứng đầu câu), không lặp chữ khi tên doanh nghiệp đã bắt đầu bằng "Mạng"."""
    name = network_label(key)
    return name if name.lower().startswith("mạng") else f"{'Mạng' if start else 'mạng'} {name}"


def network_file(key):
    """Tên mạng theo file topo"""
    if key == LEGACY:
        return "Cấu hình cũ (chưa gán mạng)"
    if key.startswith("builtin:"):
        return f"{key[8:]} (mạng có sẵn)"
    stem, _, topo = key.partition(":")
    return f"{topo} ({stem}.py)"


def file_gone(key):
    """Mạng từ file topo mà file đã bị xóa khỏi thư mục topo"""
    if key == LEGACY or key.startswith("builtin:"):
        return False
    return not (config.TOPO_DIR / f"{key.partition(':')[0]}.py").is_file()


def running_key(st):
    """Khóa của mạng netlab-agent đang giữ (None nếu mạng chưa chạy)."""
    if not (st.get("available") and st.get("running")):
        return None
    if st.get("network_id"):
        return st["network_id"]
    src, name = st.get("source") or "", st.get("name") or ""
    if src.startswith("file "):
        return f"{src[5:].rsplit('.', 1)[0]}:{name}"
    return f"builtin:{name}"


def running_network():
    """(trạng thái netlab-agent, khóa mạng đang chạy, lý do nếu mạng chưa chạy)."""
    st = agent.status()
    if not st.get("available"):
        return st, None, st.get("reason")
    key = running_key(st)
    if not key:
        return st, None, ("Mạng chưa chạy (netlab-agent đang dựng mạng hoặc dựng lỗi, xem Hệ thống › Mạng mô phỏng): "
                          "cấu hình đã lưu và sẽ tự áp dụng khi mạng chạy.")
    return st, key, None


def read_live_state():
    """Trạng thái mạng đang chạy do runner.py ghi mỗi giây; None nếu không có file hoặc file đã cũ (runner đã dừng)."""
    try:
        state = json.loads(config.LIVE_STATE_FILE.read_text())
    except (OSError, ValueError):
        return None
    if time.time() - state.get("updated_at", 0) > config.LIVE_STALE_SECONDS:
        return None
    return state


def joined(state):
    """Các thiết bị còn nối được tới nhau qua dây đang bật -> {thiết bị: tập thiết bị cùng cụm}"""
    near = {n["id"]: set() for n in (state or {}).get("nodes", [])}
    for l in (state or {}).get("links", []):
        if l.get("kind") != "control" and l.get("up") is not False and l["source"] in near and l["target"] in near:
            near[l["source"]].add(l["target"])
            near[l["target"]].add(l["source"])
    out = {}
    for first in near:
        if first in out:
            continue
        group, todo = {first}, [first]
        while todo:
            fresh = near[todo.pop()] - group
            group |= fresh
            todo += fresh
        out.update(dict.fromkeys(group, group))
    return out


def live_topo():
    """Cấu trúc mạng đang chạy (có tên cổng thật)."""
    state = read_live_state()
    if not state or not state.get("running"):
        return None
    return mininet.topo_from_live(state)


def inventory():
    """Mọi mạng trong thư mục topo: mô tả, số switch, host, liên kết, câu intent gợi ý; các file bị bỏ qua và lý do."""
    networks, skipped = mininet.scan_topo_dir(config.TOPO_DIR)
    return {
        "directory": str(config.TOPO_DIR),
        "networks": [
            {"id": n["id"], "name": n["name"], "file": n["file"], "error": n["error"],
             "description": n["description"], "examples": n["examples"],
             **(mininet.topo_summary(n["topo"]) if n["topo"] else {})}
            for n in networks
        ],
        "skipped": skipped,
    }


def file_examples(key):
    """Câu intent gợi ý khai báo trong file topo của mạng (biến intents); không có thì []."""
    try:
        networks, _ = mininet.scan_topo_dir(config.TOPO_DIR)
    except IBNError:
        return []
    return next((n["examples"] for n in networks if n["id"] == key), [])


def file_sites(key):
    """Hồ sơ chi nhánh mặc định khai báo trong file topo của mạng (biến sites, xem ibn/ssot/sites.py)"""
    try:
        networks, _ = mininet.scan_topo_dir(config.TOPO_DIR)
    except IBNError:
        return {}
    return next((n.get("sites") or {} for n in networks if n["id"] == key), {})


def file_network_ids():
    """Khóa các mạng đọc được từ thư mục topo; máy chưa cài Mininet thì không có."""
    try:
        return [n["id"] for n in mininet.scan_topo_dir(config.TOPO_DIR)[0] if not n["error"]]
    except IBNError:
        return []


def topology(network_id):
    """Sơ đồ (nút, liên kết) của một mạng đọc từ file topo."""
    networks, _ = mininet.scan_topo_dir(config.TOPO_DIR)
    net = next((n for n in networks if n["id"] == network_id), None)
    if net is None or net["topo"] is None:
        raise IBNError(404, "Không tìm thấy mạng này")
    return mininet.topo_graph(net["topo"])


def topology_ai(network_id):
    """Như topology() + CD03: vai trò switch suy ra từ cấu trúc đồ thị (role_guess, role_conf) và vùng mạng (zone)."""
    data = topology(network_id)
    try:
        from ..ai import settings as ai
        if ai.on("CD03"):
            from . import roles
            roles.annotate(data, ai.get("CD03", "min_conf", 0.7))
    except Exception as e:
        print(f"[ai] CD03: {e}", flush=True)
    return data


def file_topology(network_id):
    """Như topology() nhưng trả None nếu không đọc được."""
    try:
        return topology(network_id)
    except IBNError:
        return None


def network_topo(key, st=None):
    """Cấu trúc mạng để kiểm tra khả thi và xem trước, kèm tên và thành phố của các chi nhánh (places)"""
    out = _topo_of(key, st)
    if out and out.get("sdwan"):
        from .sites import places
        out["places"] = places(key, out["sdwan"])
    return out


def _topo_of(key, st):
    """Cấu trúc mạng: mạng đang chạy -> trạng thái thật (có tên cổng), không thì đọc file topo"""
    st = st if st is not None else agent.status()
    if key == running_key(st):
        return live_topo()
    if key == LEGACY or key.startswith("builtin:"):
        return None
    data = file_topology(key)
    if not data:
        return None
    types = {n["id"]: n["type"] for n in data["nodes"]}
    hosts = {n["id"]: {"ip": (n.get("ip") or "").split("/")[0] or None, "switch": None, "port": None,
                       **({"vlan": n["vlan"]} if type(n.get("vlan")) is int else {}),
                       **{k: n[k] for k in ("services", "dot1x") if n.get(k)}}
             for n in data["nodes"] if n["type"] == "host"}
    for l in data["links"]:
        for h, sw in ((l["source"], l["target"]), (l["target"], l["source"])):
            if types.get(h) == "host" and types.get(sw) == "switch" and not hosts[h]["switch"]:
                hosts[h]["switch"] = sw
    out = {"switches": [n["id"] for n in data["nodes"] if n["type"] == "switch"], "hosts": hosts,
           "labels": {n["id"]: n["label"] for n in data["nodes"] if n.get("label") and n["label"] != n["id"]}}
    out["l2"] = mininet.l2_domains(data)
    out["l2_routers"] = mininet.l2_routers(data, out["l2"])
    out["trunked"] = mininet.trunked_switches(data)
    day0 = vlans.terminals(hosts, {n["id"]: n.get("zones") or () for n in data["nodes"] if n.get("type") == "router"})
    if day0:
        out["day0"] = {v: sorted(t) for v, t in sorted(day0.items())}
    wan = mininet.sdwan_from_graph(data["nodes"], data["links"])
    if wan:
        out["sdwan"] = wan
    if mininet.has_fabric(data["nodes"]):
        out["fabric"] = True
    return out
