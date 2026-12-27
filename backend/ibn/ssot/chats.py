import json
import sqlite3
import time

from .db import db

MAX_SESSIONS = 200


def _message(r):
    """Dòng chat_messages -> tin nhắn gửi về trình duyệt"""
    cid = r["client_id"]
    return {**json.loads(r["body"]), "id": r["id"], "role": r["role"], "time": r["time"], **({"client_id": cid.partition(":")[2]} if cid else {})}


def sessions(uid, network):
    """Các phiên trò chuyện của một tài khoản trên một mạng, mới dùng gần nhất đứng đầu"""
    with db() as c:
        return [dict(r) for r in c.execute(
            "SELECT id, network, title, started_at, updated_at FROM chat_sessions WHERE user_id = ? AND network = ? "
            "ORDER BY updated_at DESC, id DESC LIMIT ?", (uid, network, MAX_SESSIONS)).fetchall()]


def session(uid, sid):
    """Một phiên của đúng tài khoản này; phiên của người khác coi như không có"""
    with db() as c:
        r = c.execute("SELECT id, network, title, started_at, updated_at FROM chat_sessions WHERE id = ? AND user_id = ?", (sid, uid)).fetchone()
    return dict(r) if r else None


def post(uid, network, sid, title, body, client_id=None):
    """Ghi tin nhắn người dùng (chưa có phiên thì mở phiên trong cùng giao dịch) -> (mã phiên, tin nhắn); tin đã gửi rồi -> None"""
    now = time.time()
    try:
        with db() as c:
            if sid is None:
                sid = c.execute("INSERT INTO chat_sessions(user_id, network, title, started_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                                (uid, network, title, now, now)).lastrowid
            else:
                c.execute("UPDATE chat_sessions SET updated_at = ? WHERE id = ?", (now, sid))
            mid = c.execute("INSERT INTO chat_messages(session_id, time, role, client_id, body) VALUES (?, ?, 'user', ?, ?)",
                            (sid, now, f"{uid}:{client_id}" if client_id else None, json.dumps(body, ensure_ascii=False, default=str))).lastrowid
    except sqlite3.IntegrityError:
        return None
    return sid, message(sid, mid)


def sent(uid, client_id):
    """Tin nhắn trình duyệt đã gửi với mã này -> (mã phiên, tin nhắn), chưa có thì None"""
    with db() as c:
        r = c.execute("SELECT m.* FROM chat_messages m JOIN chat_sessions s ON s.id = m.session_id WHERE m.client_id = ? AND s.user_id = ?",
                      (f"{uid}:{client_id}", uid)).fetchone()
    return (r["session_id"], _message(r)) if r else None


def rename(uid, sid, title):
    """Đổi tên một phiên của tài khoản này"""
    with db() as c:
        c.execute("UPDATE chat_sessions SET title = ? WHERE id = ? AND user_id = ?", (title, sid, uid))


def delete(uid, sid):
    """Xóa một phiên cùng mọi tin nhắn của nó -> có xóa được không"""
    with db() as c:
        n = c.execute("DELETE FROM chat_sessions WHERE id = ? AND user_id = ?", (sid, uid)).rowcount
        if n:
            c.execute("DELETE FROM chat_messages WHERE session_id = ?", (sid,))
    return bool(n)


def purge(c, uid):
    """Xóa mọi phiên của một tài khoản (gọi trong giao dịch xóa tài khoản)"""
    c.execute("DELETE FROM chat_messages WHERE session_id IN (SELECT id FROM chat_sessions WHERE user_id = ?)", (uid,))
    c.execute("DELETE FROM chat_sessions WHERE user_id = ?", (uid,))


def messages(sid):
    """Mọi tin nhắn của một phiên theo thứ tự thời gian"""
    with db() as c:
        return [_message(r) for r in c.execute("SELECT * FROM chat_messages WHERE session_id = ? ORDER BY id", (sid,)).fetchall()]


def message(sid, mid):
    """Một tin nhắn của phiên"""
    with db() as c:
        r = c.execute("SELECT * FROM chat_messages WHERE id = ? AND session_id = ?", (mid, sid)).fetchone()
    return _message(r) if r else None


def add(sid, role, body):
    """Ghi thêm một tin nhắn -> tin nhắn vừa ghi; phiên đã bị xóa giữa chừng thì bỏ qua"""
    now = time.time()
    with db() as c:
        if not c.execute("UPDATE chat_sessions SET updated_at = ? WHERE id = ?", (now, sid)).rowcount:
            return None
        mid = c.execute("INSERT INTO chat_messages(session_id, time, role, body) VALUES (?, ?, ?, ?)",
                        (sid, now, role, json.dumps(body, ensure_ascii=False, default=str))).lastrowid
    return message(sid, mid)


def drop(sid, mid):
    """Bỏ một tin nhắn (câu báo lỗi, khi người dùng bấm gửi lại)"""
    with db() as c:
        c.execute("DELETE FROM chat_messages WHERE id = ? AND session_id = ?", (mid, sid))


def replace(sid, mid, body):
    """Thay nội dung một câu trả lời bằng bản xem trước mới"""
    with db() as c:
        c.execute("UPDATE chat_messages SET body = ? WHERE id = ? AND session_id = ?", (json.dumps(body, ensure_ascii=False, default=str), mid, sid))


def set_state(sid, mid, **changes):
    """Cập nhật trạng thái của một tin nhắn (đã áp dụng, đã hủy, lỗi, tiến độ từng bước)"""
    with db() as c:
        r = c.execute("SELECT body FROM chat_messages WHERE id = ? AND session_id = ?", (mid, sid)).fetchone()
        if not r:
            return
        body = json.loads(r["body"])
        body["state"] = {**(body.get("state") or {}), **changes}
        c.execute("UPDATE chat_messages SET body = ? WHERE id = ?", (json.dumps(body, ensure_ascii=False, default=str), mid))
