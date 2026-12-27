import time

from ..adapters import agent
from ..errors import IBNError
from ..ssot import sites, traffic
from ..ssot.network_model import check_key, network_label, running_network

MAX_MINUTES = 24 * 60
MAX_POINTS = 240


def _window(minutes):
    """Khoảng thời gian xem (phút), giữ trong 5 phút tới 24 giờ"""
    return max(5, min(MAX_MINUTES, int(minutes)))


def _seen(user, key):
    """Hàm lọc thiết bị theo chi nhánh tài khoản được xem"""
    codes = sites.view_scope(user)
    return lambda name: sites.device_visible(user, key, name, codes)


def _mean(xs):
    """Trung bình làm tròn 3 số lẻ"""
    return round(sum(xs) / len(xs), 3)


def overview(network, user, minutes=60):
    """Trung bình và mức cao nhất của từng máy (gửi, nhận) và từng liên kết trong khoảng thời gian, tính trên mẫu đã lưu"""
    key, minutes = check_key(network), _window(minutes)
    ok, rows = _seen(user, key), traffic.rows(key, time.time() - minutes * 60)
    hosts, links = {}, {}
    for _, d in rows:
        for h, (up, down) in d.get("h", {}).items():
            a = hosts.setdefault(h, ([], []))
            a[0].append(up)
            a[1].append(down)
        for k, (mbps, _) in d.get("l", {}).items():
            links.setdefault(k, []).append(mbps)
    return {"network_key": key, "minutes": minutes, "samples": len(rows), "last": rows[-1][0] if rows else None,
            "hosts": {h: {"up": _mean(u), "down": _mean(d), "peak_up": max(u), "peak_down": max(d)} for h, (u, d) in hosts.items() if ok(h)},
            "links": {k: {"avg": _mean(v), "peak": max(v)} for k, v in links.items() if all(ok(x) for x in k.split("|"))}}


def host(network, user, name, minutes=60):
    """Tốc độ gửi / nhận của một máy theo thời gian; nhiều mẫu thì gộp trung bình thành tối đa MAX_POINTS điểm"""
    key, minutes = check_key(network), _window(minutes)
    sites.check_device_view(user, key, name)
    until = time.time()
    since = until - minutes * 60
    pts = traffic.host_series(key, since, until).get(name, [])
    step = max(1, -(-len(pts) // MAX_POINTS))
    out = [[round(g[-1][0], 1), _mean([p[1] for p in g]), _mean([p[2] for p in g])] for g in (pts[i:i + step] for i in range(0, len(pts), step))]
    return {"network_key": key, "host": name, "minutes": minutes, "from": since, "to": until, "merged": step, "points": out}


def queues(network, user):
    """Hàng đợi ưu tiên trên cổng đường lên của switch: byte đã gửi, gói bị bỏ, mức ưu tiên và intent của từng hàng đợi"""
    key = check_key(network)
    if running_network()[1] != key:
        raise IBNError(400, f"Mạng {network_label(key)} chưa chạy nên chưa có hàng đợi nào để đọc.")
    st = agent.status()
    if "uplink_queues" not in st.get("ops", []):
        raise IBNError(503, "Dịch vụ netlab-agent đang chạy mã cũ, chưa đọc được hàng đợi. Khởi động lại: sudo systemctl restart netlab-agent")
    out, ok = agent.call_agent({"op": "uplink_queues"}, timeout=30), _seen(user, key)
    return {"network_key": key, "time": out["time"], "max_mbps": out["max_mbps"], "ports": [p for p in out["ports"] if ok(p["switch"])]}
