import json
import time

from .db import db

REQUIRED_KEY = "approval_required"
MAX_REASON = 1000
STATUS_LABELS = {"pending": "Chờ duyệt", "approved": "Đã duyệt", "rejected": "Từ chối", "failed": "Không duyệt được"}


def required(default):
    """Có bắt buộc phê duyệt không (cài đặt lưu trong bảng meta; chưa đặt thì default)."""
    with db() as c:
        row = c.execute("SELECT value FROM meta WHERE key = ?", (REQUIRED_KEY,)).fetchone()
    return (row["value"] if row else ("1" if default else "0")) == "1"


def set_required(on):
    """Bật / tắt bắt buộc phê duyệt"""
    with db() as c:
        c.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (REQUIRED_KEY, "1" if on else "0"))


def _row(r):
    """Dòng bảng change_requests -> dict"""
    d = dict(r)
    d["args"] = json.loads(d["args"])
    d["proposal"] = json.loads(d["proposal"])
    d["status_label"] = STATUS_LABELS.get(d["status"], d["status"])
    return d


def clean_reason(text):
    """Lý do người gửi trình bày: bỏ khoảng trắng thừa ở hai đầu, tối đa MAX_REASON ký tự; rỗng thì None"""
    return str(text or "").strip()[:MAX_REASON] or None


def set_reason(rid, username, text):
    """Ghi hoặc sửa lý do của một yêu cầu đang chờ, chỉ người gửi"""
    with db() as c:
        return c.execute("UPDATE change_requests SET reason = ? WHERE id = ? AND username = ? AND status = 'pending'",
                         (clean_reason(text), rid, username)).rowcount == 1


def add(user, network, op, action, args, summary, based_on, signature, proposal, reason=None):
    """Lưu một yêu cầu chờ duyệt kèm lý do người gửi trình bày, trả về id."""
    u = user or {}
    with db() as c:
        return c.execute(
            "INSERT INTO change_requests(time, network, username, role, sid, ip, op, action, args, summary, based_on, "
            "signature, proposal, reason) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (time.time(), network, u.get("username"), u.get("role"), u.get("sid"), u.get("ip"), op, action,
             json.dumps(args, ensure_ascii=False), summary, based_on, signature, json.dumps(proposal, ensure_ascii=False),
             clean_reason(reason)),
        ).lastrowid


def get(rid):
    """Một yêu cầu thay đổi theo id"""
    with db() as c:
        row = c.execute("SELECT * FROM change_requests WHERE id = ?", (rid,)).fetchone()
    return _row(row) if row else None


def query(network=None, status=None, limit=200):
    """Yêu cầu mới nhất trước, lọc theo mạng / trạng thái."""
    where, args = [], []
    for col, val in (("network", network), ("status", status)):
        if val:
            where.append(f"{col} = ?")
            args.append(val)
    sql = "SELECT * FROM change_requests" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id DESC LIMIT ?"
    args.append(min(max(limit, 1), 1000))
    with db() as c:
        return [_row(r) for r in c.execute(sql, args).fetchall()]


def count_pending(network=None):
    """Số yêu cầu đang chờ duyệt"""
    with db() as c:
        if network:
            return c.execute("SELECT COUNT(*) AS n FROM change_requests WHERE status = 'pending' AND network = ?", (network,)).fetchone()["n"]
        return c.execute("SELECT COUNT(*) AS n FROM change_requests WHERE status = 'pending'").fetchone()["n"]


def schedule(rid, at, username):
    """Hẹn giờ triển khai yêu cầu đang chờ (at = None: bỏ hẹn)."""
    with db() as c:
        n = c.execute("UPDATE change_requests SET scheduled_at = ?, scheduled_by = ? WHERE id = ? AND status = 'pending'",
                      (at, username if at else None, rid)).rowcount
    return n == 1


def due(now):
    """Yêu cầu đang chờ đã tới giờ hẹn (cũ trước)."""
    with db() as c:
        rows = c.execute("SELECT * FROM change_requests WHERE status = 'pending' AND scheduled_at IS NOT NULL AND scheduled_at <= ? "
                         "ORDER BY scheduled_at, id", (now,)).fetchall()
    return [_row(r) for r in rows]


def close(rid, status, reviewer, note=None, revision_id=None):
    """Kết thúc yêu cầu (chỉ khi còn chờ duyệt)."""
    with db() as c:
        n = c.execute(
            "UPDATE change_requests SET status = ?, reviewer = ?, reviewed_at = ?, note = ?, revision_id = ? "
            "WHERE id = ? AND status = 'pending'",
            (status, reviewer, time.time(), note, revision_id, rid),
        ).rowcount
    return n == 1
