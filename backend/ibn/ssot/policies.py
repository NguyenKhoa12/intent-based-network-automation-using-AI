import json
import time


def save(conn, rid, network, doc, backfilled=False):
    """Lưu tài liệu chính sách của một phiên bản"""
    conn.execute(
        "INSERT OR IGNORE INTO policies(revision_id, network, time, version, digest, policy, plan, backfilled) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (rid, network, time.time(), doc["version"], doc["digest"],
         json.dumps(doc["policy"], ensure_ascii=False), json.dumps(doc["plan"], ensure_ascii=False), 1 if backfilled else 0),
    )


def get(conn, rid):
    """Tài liệu đã lưu của phiên bản rid (None nếu chưa có)."""
    row = conn.execute("SELECT * FROM policies WHERE revision_id = ?", (rid,)).fetchone()
    if not row:
        return None
    return {"version": row["version"], "digest": row["digest"], "policy": json.loads(row["policy"]),
            "plan": json.loads(row["plan"]), "time": row["time"], "backfilled": bool(row["backfilled"])}
