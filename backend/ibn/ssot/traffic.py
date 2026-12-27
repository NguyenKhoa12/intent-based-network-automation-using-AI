import json
import time

from .. import config
from .db import db

_last_prune = [0.0]
_counters = {}


def link_key(a, b):
    """Khóa liên kết không phụ thuộc chiều"""
    return "|".join(sorted((a, b)))


def averaged(network, run_id, state, t=None):
    """Trạng thái mạng với tốc độ mỗi liên kết là trung bình từ lần gọi trước; lần đầu thì giữ tốc độ tức thời"""
    t = state.get("updated_at") or t or time.time()
    key = (network, run_id)
    prev = _counters.get(key) or {}
    cur, links = {}, []
    for l in state.get("links", []):
        rb, tb, name = l.get("rx_bytes"), l.get("tx_bytes"), l.get("iface") or l.get("node_iface")
        if rb is None or tb is None or not name:
            links.append(l)
            continue
        cur[name] = (t, rb, tb)
        p = prev.get(name)
        if p and t > p[0] and rb >= p[1] and tb >= p[2]:
            dt = t - p[0]
            rx, tx = round((rb - p[1]) * 8 / 1e6 / dt, 3), round((tb - p[2]) * 8 / 1e6 / dt, 3)
            l = {**l, "rx_mbps": rx, "tx_mbps": tx, "mbps": round(rx + tx, 3), "avg_s": round(dt, 1)}
        links.append(l)
    _counters.clear()
    _counters[key] = cur
    return {**state, "links": links}


def snapshot(state):
    """Trạng thái mạng (dạng /api/live) -> dữ liệu một lần lấy mẫu."""
    types = {n["id"]: n["type"] for n in state.get("nodes", [])}
    hosts, links = {}, {}
    for l in state.get("links", []):
        if l.get("kind") == "control":
            continue
        a, b = l["source"], l["target"]
        rx, tx = l.get("rx_mbps"), l.get("tx_mbps")
        if rx is None and tx is None:
            rx = tx = (l.get("mbps") or 0) / 2
        host = a if types.get(a) == "host" else b if types.get(b) == "host" else None
        if host:
            hosts[host] = [round(rx or 0, 3), round(tx or 0, 3)]
            continue
        cap = l.get("capacity") or config.HEALTH_LINK_MBPS
        busy = max(rx or 0, tx or 0)
        links[link_key(a, b)] = [round(busy, 3), round(100 * busy / cap, 1) if cap else None]
    return {"h": hosts, "l": links}


def add(network, run_id, state, t=None):
    """Lưu một mẫu lưu lượng, định kỳ xóa mẫu quá hạn"""
    t = t or time.time()
    data = snapshot(state)
    with db() as c:
        c.execute("INSERT INTO traffic_samples(time, network, run_id, data) VALUES (?, ?, ?, ?)",
                  (t, network, run_id, json.dumps(data, separators=(",", ":"))))
        if t - _last_prune[0] > 600:
            _last_prune[0] = t
            c.execute("DELETE FROM traffic_samples WHERE time < ?", (t - config.TRAFFIC_KEEP_HOURS * 3600,))
    return data


def rows(network, since, until=None, limit=20000):
    """[(time, data)] cũ trước."""
    with db() as c:
        rs = c.execute("SELECT time, data FROM traffic_samples WHERE network = ? AND time >= ? AND time <= ? ORDER BY time LIMIT ?",
                       (network, since, until or time.time(), limit)).fetchall()
    return [(r["time"], json.loads(r["data"])) for r in rs]


def host_series(network, since, until=None):
    """{host: [(time, gửi đi, nhận về)]}"""
    out = {}
    for t, d in rows(network, since, until):
        for h, (up, down) in d.get("h", {}).items():
            out.setdefault(h, []).append((t, up, down))
    return out


def link_series(network, since, until=None):
    """{"a|b": [(time, Mbps, % dùng)]}"""
    out = {}
    for t, d in rows(network, since, until):
        for k, (mbps, util) in d.get("l", {}).items():
            out.setdefault(k, []).append((t, mbps, util))
    return out


def count(network=None):
    """Số mẫu lưu lượng đã lưu"""
    with db() as c:
        if network:
            return c.execute("SELECT COUNT(*) FROM traffic_samples WHERE network = ?", (network,)).fetchone()[0]
        return c.execute("SELECT COUNT(*) FROM traffic_samples").fetchone()[0]
