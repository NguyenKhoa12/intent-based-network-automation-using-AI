import secrets
import time

from .db import db
from .network_model import network_label

SYSTEM = "hệ thống"
_touched = {}


def audit(user, category, action, detail="", result="ok", revision_id=None, username=None, ip=None, conn=None):
    """Ghi một dòng nhật ký."""
    u = user or {}
    row = (
        time.time(),
        username or u.get("username") or SYSTEM,
        u.get("role"),
        u.get("sid"),
        ip or u.get("ip"),
        category,
        action,
        str(detail or "")[:4000],
        result,
        revision_id,
    )
    sql = (
        "INSERT INTO audit(time, username, role, sid, ip, category, action, detail, result, revision_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
    )
    if conn is not None:
        conn.execute(sql, row)
    else:
        with db() as c:
            c.execute(sql, row)


def query(category=None, username=None, sid=None, result=None, q=None, before=None, limit=200, since=None, until=None):
    """Nhật ký mới nhất trước, lọc theo nhóm/người/phiên/kết quả/từ khóa/khoảng thời gian (giây)."""
    where, args = [], []
    for col, val in (("category", category), ("username", username), ("sid", sid), ("result", result)):
        if val:
            where.append(f"{col} = ?")
            args.append(val)
    if q:
        where.append("(action LIKE ? OR detail LIKE ?)")
        args += [f"%{q}%", f"%{q}%"]
    if before:
        where.append("id < ?")
        args.append(before)
    if since is not None:
        where.append("time >= ?")
        args.append(since)
    if until is not None:
        where.append("time <= ?")
        args.append(until)
    sql = "SELECT * FROM audit" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id DESC LIMIT ?"
    args.append(min(max(limit, 1), 1000))
    with db() as c:
        rows = [dict(r) for r in c.execute(sql, args).fetchall()]
        users = [r["username"] for r in c.execute("SELECT DISTINCT username FROM audit ORDER BY username").fetchall()]
    return {"items": rows, "users": users}


def open_session(user, ip, user_agent):
    """Mở phiên đăng nhập -> mã phiên"""
    sid = secrets.token_hex(8)
    now = time.time()
    with db() as c:
        c.execute(
            "INSERT INTO sessions(sid, username, role, ip, user_agent, started_at, last_seen) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (sid, user["username"], user["role"], ip, (user_agent or "")[:300], now, now),
        )
    return sid


def session_active(sid):
    """Phiên còn hiệu lực không"""
    with db() as c:
        row = c.execute("SELECT ended_at FROM sessions WHERE sid = ?", (sid,)).fetchone()
    return row is not None and row["ended_at"] is None


def touch(sid):
    """Cập nhật lần thấy cuối của phiên (tối đa 30 giây một lần)"""
    now = time.time()
    if now - _touched.get(sid, 0) < 30:
        return
    _touched[sid] = now
    with db() as c:
        c.execute("UPDATE sessions SET last_seen = ? WHERE sid = ?", (now, sid))


def close_session(sid, reason):
    """Đóng phiên kèm lý do"""
    with db() as c:
        c.execute(
            "UPDATE sessions SET ended_at = ?, end_reason = ? WHERE sid = ? AND ended_at IS NULL",
            (time.time(), reason, sid),
        )


def close_user_sessions(username, reason, keep_sid=None):
    """Đóng mọi phiên đang mở của một tài khoản (khóa / xóa tài khoản, đổi hay đặt lại mật khẩu) -> số phiên đã đóng."""
    with db() as c:
        return c.execute(
            "UPDATE sessions SET ended_at = ?, end_reason = ? WHERE username = ? COLLATE NOCASE AND ended_at IS NULL "
            "AND sid IS NOT ?", (time.time(), reason, username, keep_sid)).rowcount


def session_changes(c, sid):
    """Các mạng mà phiên đã sửa cấu hình: phiên bản đầu/cuối của phiên và phiên bản ngay trước phiên."""
    rows = c.execute(
        """SELECT network, MIN(id) AS first, MAX(id) AS last, COUNT(*) AS n,
                  (SELECT based_on FROM revisions r2 WHERE r2.sid = r.sid AND r2.network = r.network ORDER BY id LIMIT 1) AS before
           FROM revisions r WHERE sid = ? GROUP BY network ORDER BY MIN(id)""",
        (sid,),
    ).fetchall()
    return [dict(r) for r in rows]


def list_sessions(limit=100):
    """Phiên đăng nhập: ai, từ đâu, bao lâu, làm bao nhiêu thao tác, đã sửa cấu hình của những mạng nào."""
    sql = """
        SELECT s.*, (SELECT COUNT(*) FROM audit a WHERE a.sid = s.sid) AS actions
        FROM sessions s ORDER BY s.started_at DESC LIMIT ?
    """
    with db() as c:
        rows = [dict(r) for r in c.execute(sql, (min(max(limit, 1), 500),)).fetchall()]
        for r in rows:
            r.pop("user_agent", None)
            r["changes"] = [{**ch, "label": network_label(ch["network"])} for ch in session_changes(c, r["sid"])]
            r["revisions"] = sum(ch["n"] for ch in r["changes"])
    return {"items": rows}
