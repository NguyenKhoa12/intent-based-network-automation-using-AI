import json
import time

from .db import db

KEEP = 5000


def add(network, username, shown, chosen):
    """Ghi lựa chọn cách khắc phục của người dùng (giữ KEEP bản ghi)"""
    with db() as c:
        c.execute("INSERT INTO fix_choices(time, network, username, shown, chosen) VALUES (?, ?, ?, ?, ?)",
                  (time.time(), network, username, json.dumps(shown, ensure_ascii=False), chosen))
        c.execute("DELETE FROM fix_choices WHERE id <= (SELECT MAX(id) FROM fix_choices) - ?", (KEEP,))


def history(limit=KEEP):
    """Các lần chọn, mới nhất trước: [{time, network, username, shown, chosen}]."""
    with db() as c:
        rows = c.execute("SELECT * FROM fix_choices ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [{"time": r["time"], "network": r["network"], "username": r["username"], "shown": json.loads(r["shown"]),
             "chosen": r["chosen"]} for r in rows]


def count():
    """Số lựa chọn cách khắc phục đã ghi"""
    with db() as c:
        return c.execute("SELECT COUNT(*) FROM fix_choices").fetchone()[0]
