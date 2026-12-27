import json
import time

from .db import db

KEEP = 5000


def add(network, username, goal, shown, chosen):
    """Ghi phương án người dùng chọn cho một câu nêu mục tiêu (giữ KEEP bản ghi)"""
    with db() as c:
        c.execute("INSERT INTO goal_choices(time, network, username, goal, shown, chosen) VALUES (?, ?, ?, ?, ?, ?)",
                  (time.time(), network, username, json.dumps(goal, ensure_ascii=False), json.dumps(shown, ensure_ascii=False), chosen))
        c.execute("DELETE FROM goal_choices WHERE id <= (SELECT MAX(id) FROM goal_choices) - ?", (KEEP,))


def count():
    """Số lượt chọn phương án đã ghi"""
    with db() as c:
        return c.execute("SELECT COUNT(*) FROM goal_choices").fetchone()[0]
