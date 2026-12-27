import json

from .. import config
from .db import db

MAX_POINTS = 240


def add(network, run_id, t, score, metrics, detail):
    """Lưu một mẫu sức khỏe, xóa mẫu quá hạn"""
    with db() as c:
        c.execute("INSERT INTO health_samples(time, network, run_id, score, metrics, detail) VALUES (?, ?, ?, ?, ?, ?)",
                  (t, network, run_id, score, json.dumps(metrics), json.dumps(detail)))
        c.execute("DELETE FROM health_samples WHERE time < ?", (t - config.HEALTH_KEEP_HOURS * 3600,))


def latest(network, run_id):
    """Lần đo gần nhất của lần chạy mạng run_id (dict đầy đủ) hoặc None."""
    with db() as c:
        r = c.execute("SELECT detail FROM health_samples WHERE network = ? AND run_id IS ? ORDER BY time DESC LIMIT 1",
                      (network, run_id)).fetchone()
    return json.loads(r["detail"]) if r and r["detail"] else None


def _avg(vals):
    """Trung bình (bỏ None)"""
    vals = [v for v in vals if v is not None]
    return round(sum(vals) / len(vals), 3) if vals else None


def series(network, since, until):
    """Điểm chung và từng tiêu chí từ since tới until (cũ trước), gộp còn tối đa MAX_POINTS điểm"""
    with db() as c:
        rows = c.execute("SELECT time, score, metrics FROM health_samples WHERE network = ? AND time >= ? AND time <= ? "
                         "ORDER BY time", (network, since, until)).fetchall()
    width = max((until - since) / MAX_POINTS, 1e-9)
    buckets = {}
    for r in rows:
        buckets.setdefault(int((r["time"] - since) // width), []).append(r)
    out = []
    for _, group in sorted(buckets.items()):
        ms = [json.loads(r["metrics"]) for r in group]
        keys = {k for m in ms for k in m}
        out.append({
            "time": _avg([r["time"] for r in group]),
            "score": _avg([r["score"] for r in group]),
            "values": {k: _avg([m[k][0] for m in ms if k in m]) for k in keys},
            "scores": {k: _avg([m[k][1] for m in ms if k in m]) for k in keys},
            "samples": len(group),
        })
    return out
