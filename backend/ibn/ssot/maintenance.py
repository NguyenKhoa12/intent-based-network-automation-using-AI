import time

from .db import db

MAX_HOURS = 72


def _row(r):
    """Dòng bảng maintenance -> dict kèm trạng thái"""
    d = dict(r)
    now = time.time()
    d["state"] = ("cancelled" if d["cancelled_at"] else "active" if d["start"] <= now < d["end"] else
                  "upcoming" if now < d["start"] else "done")
    d["mute"], d["pause_fix"] = bool(d["mute"]), bool(d["pause_fix"])
    return d


def add(user, network, start, end, reason, mute=True, pause_fix=True):
    """Tạo lịch bảo trì sau khi kiểm tra lý do và khung giờ"""
    reason = (reason or "").strip()[:300]
    now = time.time()
    if not reason:
        raise ValueError("Ghi lý do bảo trì (vd. thay switch tầng 2, nâng cấp đường MPLS).")
    if not isinstance(start, (int, float)) or not isinstance(end, (int, float)) or end <= start:
        raise ValueError("Giờ kết thúc phải sau giờ bắt đầu.")
    if end <= now:
        raise ValueError("Khung giờ bảo trì đã qua.")
    if end - start > MAX_HOURS * 3600:
        raise ValueError(f"Một lần bảo trì tối đa {MAX_HOURS} giờ.")
    if start < now - 60:
        start = now
    with db() as c:
        mid = c.execute("INSERT INTO maintenance(network, start, end, reason, mute, pause_fix, created_by, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (network, start, end, reason, 1 if mute else 0, 1 if pause_fix else 0,
                         (user or {}).get("username"), now)).lastrowid
    return get(mid)


def get(mid):
    """Một lịch bảo trì theo id"""
    with db() as c:
        r = c.execute("SELECT * FROM maintenance WHERE id = ?", (mid,)).fetchone()
    return _row(r) if r else None


def cancel(user, mid):
    """Kết thúc sớm (đang diễn ra) hoặc hủy (chưa tới) khung giờ bảo trì."""
    w = get(mid)
    if not w:
        raise ValueError(f"Không có lịch bảo trì #{mid}")
    if w["state"] in ("cancelled", "done"):
        raise ValueError(f"Lịch bảo trì #{mid} đã kết thúc.")
    now = time.time()
    with db() as c:
        if w["state"] == "active":
            c.execute("UPDATE maintenance SET end = ?, cancelled_by = ? WHERE id = ?", (now, (user or {}).get("username"), mid))
        else:
            c.execute("UPDATE maintenance SET cancelled_at = ?, cancelled_by = ? WHERE id = ?",
                      (now, (user or {}).get("username"), mid))
    return get(mid)


def list_windows(network=None, days=30):
    """Các lịch bảo trì trong số ngày gần đây"""
    since = time.time() - days * 86400
    sql = "SELECT * FROM maintenance WHERE end >= ?"
    args = [since]
    if network:
        sql += " AND (network = ? OR network IS NULL)"
        args.append(network)
    with db() as c:
        return [_row(r) for r in c.execute(sql + " ORDER BY start DESC LIMIT 200", args).fetchall()]


def active(network, t=None):
    """Khung giờ bảo trì đang hiệu lực của mạng (hoặc của mọi mạng) lúc t; None nếu không có."""
    t = t or time.time()
    with db() as c:
        r = c.execute("SELECT * FROM maintenance WHERE cancelled_at IS NULL AND start <= ? AND end > ? "
                      "AND (network IS NULL OR network = ?) ORDER BY end DESC LIMIT 1", (t, t, network)).fetchone()
    return _row(r) if r else None


def muted(network, t=None):
    """Có đang tắt thông báo do bảo trì không -> (có / không, lịch)"""
    w = active(network, t)
    return bool(w and w["mute"]), w


def fix_paused(network, t=None):
    """Có đang tạm dừng tự khắc phục do bảo trì không -> (có / không, lịch)"""
    w = active(network, t)
    return bool(w and w["pause_fix"]), w
