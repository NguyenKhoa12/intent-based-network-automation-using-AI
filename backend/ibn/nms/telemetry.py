import time

from .. import config
from ..adapters import agent
from ..errors import IBNError
from ..ssot import sites, wan
from ..ssot.db import db
from ..ssot.network_model import check_key, network_title, read_live_state, running_network

CACHE_SECONDS = 10
SUMMARY_SECONDS = 30
_cache = {}
SOURCES = (
    ("wan", "Đo SLA đường WAN", "wan_samples", lambda: config.SDWAN_INTERVAL, lambda: wan.KEEP_SECONDS / 3600),
    ("traffic", "Lưu lượng liên kết", "traffic_samples", lambda: config.TRAFFIC_INTERVAL, lambda: config.TRAFFIC_KEEP_HOURS),
    ("health", "Sức khỏe mạng", "health_samples", lambda: config.HEALTH_INTERVAL, lambda: config.HEALTH_KEEP_HOURS),
)


def _running(key):
    """Mạng key phải đang chạy -> trạng thái netlab-agent"""
    st, run_key, why = running_network()
    if key != run_key:
        raise IBNError(400, why if run_key is None and why else
                       f"{network_title(key, True)} chưa chạy: số liệu switch chỉ đọc được khi mạng đang chạy.")
    return st


def switch_stats(key, user, fresh=False):
    """Hạ tầng › Thiết bị: số flow OpenFlow, byte nhận / gửi cộng dồn, cổng đang lên của từng switch (chỉ switch tài khoản được xem)."""
    key = check_key(key)
    st = _running(key)
    if "switch_stats" not in (st.get("ops") or []):
        raise IBNError(503, "Dịch vụ netlab-agent đang chạy code cũ (chưa có lệnh switch_stats): chạy "
                            "sudo systemctl restart netlab-agent trong máy ảo.")
    ck, now = ("switch", st.get("run_id")), time.time()
    hit = _cache.get(ck)
    if not (hit and not fresh and now - hit[0] < CACHE_SECONDS):
        hit = (now, agent.call_agent({"op": "switch_stats"}, timeout=60))
        _cache[ck] = hit
    data = hit[1]
    live = sites.filter_graph(read_live_state() or {}, key, user) or {}
    seen = {n["id"] for n in live.get("nodes", []) if n.get("type") == "switch"}
    rows = {k: v for k, v in (data.get("switches") or {}).items() if k in seen}
    return {"network": key, "time": data.get("time"), "switches": rows}


def _source(c, network, table, interval):
    """Số bản ghi, lần lấy mẫu gần nhất và trạng thái thu của một bảng mẫu"""
    n = c.execute(f"SELECT COUNT(*) FROM {table} WHERE network = ?", (network,)).fetchone()[0]
    row = c.execute(f"SELECT time FROM {table} WHERE network = ? ORDER BY rowid DESC LIMIT 1", (network,)).fetchone()
    last = row[0] if row else None
    live = bool(last and time.time() - last <= max(3 * interval, 90))
    return {"count": n, "last": last, "interval": interval, "live": live}


def summary(key):
    """Số bản ghi telemetry đã thu của mạng (đo WAN, lưu lượng, sức khỏe) và nguồn nào đang thu / tạm dừng."""
    key = check_key(key)
    ck, now = ("summary", key), time.time()
    hit = _cache.get(ck)
    if hit and now - hit[0] < SUMMARY_SECONDS:
        return hit[1]
    with db() as c:
        items = [{"key": k, "label": label, "keep_hours": keep(), **_source(c, key, table, iv())}
                 for k, label, table, iv, keep in SOURCES]
    out = {"network": key, "total": sum(i["count"] for i in items), "live": any(i["live"] for i in items), "sources": items}
    _cache[ck] = (now, out)
    return out
