import json
import threading
import time

from .db import db

KEEP = 5000
STATUSES = ("new", "approved", "rejected", "testset")
STATUS_LABELS = {"new": "Chưa xem", "approved": "Đã duyệt (dùng để học)", "rejected": "Bỏ", "testset": "Đã vào tập kiểm tra"}
SOURCES = ("typed", "form", "fix", "choose", "linked", "decompose", "voice", "suggestion", "edit", "chat")

_lock = threading.Lock()
_index = {"key": None, "idx": None, "rows": []}


def _row(r):
    """Dòng bảng nlu_feedback -> dict"""
    d = dict(r)
    for k in ("origin_params", "final_params"):
        d[k] = json.loads(d[k]) if d.get(k) else None
    d["status_label"] = STATUS_LABELS.get(d["status"], d["status"])
    return d


def add(network, username, text, final_text, final_type, final_params, origin=None, source="typed"):
    """Ghi một cặp câu gốc -> intent cuối cùng."""
    origin = origin or {}
    text = (text or final_text or "").strip()[:300]
    if not text or not final_type:
        return None
    same = origin.get("type") == final_type and origin.get("params") == final_params if origin.get("type") else \
        text == (final_text or "").strip()
    with db() as c:
        rid = c.execute(
            "INSERT INTO nlu_feedback(time, network, username, text, origin_type, origin_params, final_text, final_type, "
            "final_params, accepted, source, parser, confidence) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (time.time(), network, username, text, origin.get("type"),
             json.dumps(origin.get("params"), ensure_ascii=False) if origin.get("params") is not None else None,
             (final_text or "")[:300], final_type, json.dumps(final_params, ensure_ascii=False), 1 if same else 0,
             source if source in SOURCES else "typed", origin.get("parser"), origin.get("confidence")),
        ).lastrowid
        c.execute("DELETE FROM nlu_feedback WHERE id <= (SELECT MAX(id) FROM nlu_feedback) - ?", (KEEP,))
    return rid


def get(fid):
    """Một phản hồi bộ hiểu câu theo id"""
    with db() as c:
        r = c.execute("SELECT * FROM nlu_feedback WHERE id = ?", (fid,)).fetchone()
    return _row(r) if r else None


def list_items(status=None, limit=200):
    """Học chủ động: câu chưa xem trước; trong đó câu hệ thống hiểu sai lần đầu (accepted 0)"""
    sql, args = "SELECT * FROM nlu_feedback", []
    if status:
        sql, args = sql + " WHERE status = ?", [status]
    sql += (" ORDER BY CASE status WHEN 'new' THEN 0 ELSE 1 END, accepted, COALESCE(confidence, 0.5), id DESC "
            "LIMIT ?")
    args.append(min(max(int(limit), 1), 1000))
    with db() as c:
        return [_row(r) for r in c.execute(sql, args).fetchall()]


def set_status(fid, status, note=None):
    """Đổi trạng thái phản hồi bộ hiểu câu"""
    if status not in STATUSES:
        raise ValueError("Trạng thái không hợp lệ")
    with db() as c:
        n = c.execute("UPDATE nlu_feedback SET status = ?, note = COALESCE(?, note) WHERE id = ?", (status, note, fid)).rowcount
    if not n:
        raise KeyError(fid)
    return get(fid)


def stats():
    """Thống kê phản hồi bộ hiểu câu (nhận nguyên / có sửa, theo trạng thái)"""
    with db() as c:
        rows = c.execute("SELECT status, accepted, COUNT(*) AS n FROM nlu_feedback GROUP BY status, accepted").fetchall()
    out = {"total": 0, "accepted": 0, "edited": 0, "by_status": {s: 0 for s in STATUSES}}
    for r in rows:
        out["total"] += r["n"]
        out["by_status"][r["status"]] = out["by_status"].get(r["status"], 0) + r["n"]
        out["accepted" if r["accepted"] else "edited"] += r["n"]
    out["accept_rate"] = round(out["accepted"] / out["total"], 3) if out["total"] else None
    return out


def training_data():
    """Câu đã duyệt để học lại bộ phân loại: [(câu, loại intent)] (không gồm câu đã vào tập kiểm tra)."""
    with db() as c:
        rows = c.execute("SELECT text, final_type FROM nlu_feedback WHERE status = 'approved'").fetchall()
    return [(r["text"], r["final_type"]) for r in rows]


def signature():
    """Dấu của dữ liệu đã duyệt (số câu + id lớn nhất) — đổi thì mô hình học máy học lại."""
    with db() as c:
        r = c.execute("SELECT COUNT(*) AS n, MAX(id) AS m FROM nlu_feedback WHERE status = 'approved'").fetchone()
    return f"{r['n']}:{r['m']}"


def _flat(type_, params):
    """Làm phẳng loại và tham số intent để so sánh"""
    out = {"type": type_}
    for k, v in (params or {}).items():
        if k == "sla" and isinstance(v, dict):
            out.update({kk: vv for kk, vv in v.items() if vv is not None})
        elif v not in (None, "", [], 0, False):
            out[k] = v
    return out


def examples(text, k=3):
    """Few-shot động: k câu đã được người dùng xác nhận"""
    from ..ai.text import TfidfIndex
    with db() as c:
        key = c.execute("SELECT COUNT(*) AS n, MAX(id) AS m FROM nlu_feedback WHERE status IN ('new', 'approved')").fetchone()
        key = f"{key['n']}:{key['m']}"
        with _lock:
            fresh = _index["key"] != key
        if fresh:
            rows = [dict(r) for r in c.execute(
                "SELECT text, final_type, final_params FROM nlu_feedback WHERE status IN ('new', 'approved') "
                "ORDER BY id DESC LIMIT 1000").fetchall()]
    if fresh:
        idx = TfidfIndex([r["text"] for r in rows]) if rows else None
        with _lock:
            _index.update(key=key, idx=idx, rows=rows)
    with _lock:
        idx, rows = _index["idx"], _index["rows"]
    if not idx or not rows:
        return []
    out, seen = [], set()
    for i, sim in idx.query(text, k * 3):
        r = rows[i]
        if sim < 0.35 or r["text"] in seen:
            continue
        seen.add(r["text"])
        out.append({"text": r["text"], "json": _flat(r["final_type"], json.loads(r["final_params"])), "sim": round(sim, 3)})
        if len(out) >= k:
            break
    return out
