import json
import math

from .db import db

KEEP_SECONDS = 7 * 24 * 3600
KEEP_SCENARIO, KEEP_PAD = "sw01_", 120


def add_samples(conn, network, run_id, t, results):
    """Ghi số đo một lượt của các đường WAN"""
    conn.executemany(
        "INSERT INTO wan_samples(time, network, run_id, site, wan, up, latency, jitter, loss, sent, shaping) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(t, network, run_id, r["site"], r["wan"], 1 if r["up"] else 0, r.get("latency"), r.get("jitter"), r["loss"],
          r.get("sent"), json.dumps(r.get("shaping") or {})) for r in results],
    )


def prune(conn, now):
    """Xóa mẫu đo WAN quá hạn, trừ số đo lúc chạy kịch bản SW01 có nhãn (giữ để mô hình học lại và tự chấm)"""
    conn.execute(
        "DELETE FROM wan_samples WHERE time < ? AND NOT EXISTS (SELECT 1 FROM fault_labels f WHERE substr(f.scenario, 1, ?) = ? "
        "AND wan_samples.time BETWEEN f.start - ? AND COALESCE(f.end, f.start + 600) + ?)",
        (now - KEEP_SECONDS, len(KEEP_SCENARIO), KEEP_SCENARIO, KEEP_PAD, KEEP_PAD),
    )


def _sample(r):
    """Dòng bảng wan_samples -> dict"""
    return {"time": r["time"], "up": bool(r["up"]), "latency": r["latency"], "jitter": r["jitter"], "loss": r["loss"],
            "sent": r["sent"], "shaping": json.loads(r["shaping"] or "{}")}


def recent(network, run_id, per_link=20):
    """Các lần đo gần nhất của lần chạy mạng: {(site, wan): [lần đo, mới nhất trước]}, tối đa per_link mỗi đường."""
    with db() as c:
        rows = c.execute(
            "SELECT * FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY site, wan ORDER BY time DESC) AS k "
            "FROM wan_samples WHERE network = ? AND run_id = ?) WHERE k <= ? ORDER BY time DESC",
            (network, run_id, per_link),
        ).fetchall()
    out = {}
    for r in rows:
        out.setdefault((r["site"], r["wan"]), []).append(_sample(r))
    return out


def link_samples(network, site, wan, since, max_rows=4000, window=3, max_scan=30000):
    """Số đo của một đường từ since (cũ trước) để thống kê, gợi ý ngưỡng SLA (translation/suggest.py)"""
    args = (network, site, wan)
    with db() as c:
        cut = c.execute("SELECT time FROM wan_samples WHERE network = ? AND site = ? AND wan = ? ORDER BY time DESC "
                        "LIMIT 1 OFFSET ?", (*args, max_scan)).fetchone()
        if cut:
            since = max(since, cut["time"])
        n = c.execute("SELECT COUNT(*) FROM wan_samples WHERE network = ? AND site = ? AND wan = ? AND time >= ?",
                      (*args, since)).fetchone()[0]
        step = max(1, math.ceil(n / max(1, max_rows)))
        rows = c.execute(
            "SELECT w.time, w.up, w.latency, w.jitter, w.loss, w.sent, w.shaping, "
            "(SELECT AVG(loss) FROM (SELECT x.loss FROM wan_samples x WHERE x.network = w.network AND x.site = w.site "
            "AND x.wan = w.wan AND x.time <= w.time ORDER BY x.time DESC LIMIT ?)) AS wloss "
            "FROM wan_samples w WHERE w.rowid IN (SELECT rid FROM (SELECT rowid AS rid, ROW_NUMBER() OVER (ORDER BY time) "
            "AS k FROM wan_samples WHERE network = ? AND site = ? AND wan = ? AND time >= ?) WHERE (k - 1) % ? = 0) "
            "ORDER BY w.time",
            (max(1, int(window)), *args, since, step),
        ).fetchall()
    return [{"time": r["time"], "up": bool(r["up"]), "latency": r["latency"], "jitter": r["jitter"], "loss": r["loss"],
             "wloss": r["wloss"], "sent": r["sent"], "shaping": r["shaping"] or "{}"} for r in rows]


def series(network, site, wan, since, limit=2000):
    """Tối đa limit số đo MỚI NHẤT của một đường từ thời điểm since (cũ trước) — vẽ biểu đồ, xuất số liệu."""
    with db() as c:
        rows = c.execute(
            "SELECT * FROM wan_samples WHERE network = ? AND site = ? AND wan = ? AND time >= ? ORDER BY time DESC LIMIT ?",
            (network, site, wan, since, limit),
        ).fetchall()
    return [_sample(r) for r in reversed(rows)]


def paths(network, run_id):
    """{(id intent, chi nhánh): {wan, reason, since}} của lần chạy mạng run_id (dòng của lần chạy cũ bỏ qua)."""
    with db() as c:
        rows = c.execute("SELECT * FROM sdwan_paths WHERE network = ? AND run_id = ?", (network, run_id)).fetchall()
    return {(r["intent_id"], r["site"]): {"wan": r["wan"], "reason": r["reason"], "since": r["since"]} for r in rows}


def set_path(conn, network, run_id, intent_id, site, wan, reason, since):
    """Ghi đường WAN đang dùng của intent SD-WAN tại một site"""
    conn.execute(
        "INSERT OR REPLACE INTO sdwan_paths(network, intent_id, site, run_id, wan, reason, since) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (network, intent_id, site, run_id, wan, reason, since),
    )


def add_event(conn, **e):
    """Ghi một lần chuyển đường SD-WAN"""
    cols = ("time", "network", "run_id", "intent_id", "app", "site", "from_wan", "to_wan", "reason", "detected_at",
            "apply_ms", "result", "detail", "chooser")
    conn.execute(f"INSERT INTO wan_events({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                 tuple(e.get(k) for k in cols))


def switch_times(network, run_id, since):
    """{(id intent, cặp site): [giờ các lần chuyển đường từ lúc since của lần chạy mạng run_id]}"""
    with db() as c:
        rows = c.execute("SELECT intent_id, site, time FROM wan_events WHERE network = ? AND run_id = ? AND time >= ?", (network, run_id, since)).fetchall()
    out = {}
    for r in rows:
        out.setdefault((r["intent_id"], r["site"]), []).append(r["time"])
    return out


def events(network=None, limit=200):
    """Các lần chuyển đường, mới nhất trước."""
    sql, args = "SELECT * FROM wan_events", []
    if network:
        sql, args = sql + " WHERE network = ?", [network]
    with db() as c:
        rows = c.execute(sql + " ORDER BY time DESC LIMIT ?", (*args, limit)).fetchall()
    return [{**dict(r), "outage_s": round(r["time"] - r["detected_at"], 1) if r["detected_at"] else None} for r in rows]
