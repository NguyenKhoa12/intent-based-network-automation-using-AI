import json
import time

from .db import db


def runtime_all():
    """Trạng thái áp dụng của mọi intent"""
    with db() as c:
        rows = c.execute("SELECT * FROM intent_runtime").fetchall()
    out = {}
    for r in rows:
        d = dict(r)
        d["commands"] = json.loads(d["commands"] or "[]")
        d["verify"] = json.loads(d["verify"]) if d["verify"] else None
        out[d["intent_id"]] = d
    return out


def set_runtime(conn, intent_id, run_id, status, message, commands, moved=None):
    """Ghi trạng thái áp dụng của intent; moved: các intent vừa đổi đường, intent không đổi thì giữ kết quả kiểm chứng cũ"""
    text = json.dumps(commands, ensure_ascii=False)
    old = conn.execute("SELECT * FROM intent_runtime WHERE intent_id = ?", (intent_id,)).fetchone()
    keep = old is not None and old["run_id"] == run_id and old["status"] == status == "applied" and old["verify"] is not None
    if keep and moved is not None:
        keep = intent_id not in moved
    elif keep:
        last = json.loads(old["verify"])
        keep = old["commands"] == text and last["passed"] == last["total"]
    conn.execute(
        "INSERT OR REPLACE INTO intent_runtime(intent_id, run_id, status, message, commands, applied_at, verify) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (intent_id, run_id, status, message, text, time.time(), old["verify"] if keep else None),
    )


def set_verify(conn, intent_id, verify):
    """Ghi kết quả kiểm chứng của intent"""
    conn.execute(
        "UPDATE intent_runtime SET verify = ? WHERE intent_id = ?",
        (json.dumps(verify, ensure_ascii=False), intent_id),
    )


def network_state(network):
    """Trạng thái Assurance đã lưu của mạng (None nếu chưa từng triển khai lên mạng này)."""
    with db() as c:
        row = c.execute("SELECT * FROM assurance WHERE network = ?", (network,)).fetchone()
    if not row:
        return None
    d = dict(row)
    d["drift"] = json.loads(d["drift"]) if d["drift"] is not None else None
    d["fixes"] = json.loads(d["fixes"] or "[]")
    return d


def set_deployed(conn, network, run_id, rid, drift, error, manual):
    """Ghi phiên bản vừa triển khai lên lần chạy run_id và phần còn lệch đọc lại ngay sau đó (None = không đọc được)."""
    old = conn.execute("SELECT * FROM assurance WHERE network = ?", (network,)).fetchone()
    same = old is not None and old["run_id"] == run_id
    keep = same and not (manual and drift == [])
    conn.execute(
        "INSERT OR REPLACE INTO assurance(network, run_id, deployed, checked_at, drift, error, streak, fixes, alert, alert_at, "
        "verified_at, verify_streak, verify_alert, verify_alert_at, clean_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            network, run_id, rid,
            time.time() if drift is not None else None,
            json.dumps(drift, ensure_ascii=False) if drift is not None else None,
            error,
            1 if drift else 0,
            old["fixes"] if keep else "[]",
            old["alert"] if keep else None,
            old["alert_at"] if keep else None,
            old["verified_at"] if same else None,
            old["verify_streak"] if same else 0,
            old["verify_alert"] if same else None,
            old["verify_alert_at"] if same else None,
            time.time() if drift == [] else old["clean_at"] if same else None,
        ),
    )


def save_check(conn, network, drift, error=None):
    """Ghi kết quả một lần đối chiếu cấu hình thật."""
    if drift is None:
        conn.execute("UPDATE assurance SET error = ? WHERE network = ?", (error, network))
        row = conn.execute("SELECT streak FROM assurance WHERE network = ?", (network,)).fetchone()
        return row["streak"] if row else 0
    conn.execute(
        "UPDATE assurance SET checked_at = ?, drift = ?, error = NULL, clean_at = COALESCE(?, clean_at), "
        "streak = CASE WHEN ? THEN streak + 1 ELSE 0 END WHERE network = ?",
        (time.time(), json.dumps(drift, ensure_ascii=False), None if drift else time.time(), 1 if drift else 0, network),
    )
    row = conn.execute("SELECT streak FROM assurance WHERE network = ?", (network,)).fetchone()
    return row["streak"] if row else 0


def note_fix(conn, network, at, window):
    """Ghi một lần tự khắc phục; chỉ giữ các lần còn trong cửa sổ chống flapping (window giây)."""
    row = conn.execute("SELECT fixes FROM assurance WHERE network = ?", (network,)).fetchone()
    fixes = [t for t in json.loads((row["fixes"] if row else None) or "[]") if at - t < window] + [at]
    conn.execute("UPDATE assurance SET fixes = ? WHERE network = ?", (json.dumps(fixes), network))


def set_alert(conn, network, message):
    """Mở (message) hoặc đóng (None) cảnh báo cần người quản trị của mạng."""
    conn.execute(
        "UPDATE assurance SET alert = ?, alert_at = ? WHERE network = ?",
        (message, time.time() if message else None, network),
    )


def save_periodic(conn, network, ok):
    """Ghi một lần kiểm chứng định kỳ (ok: mọi phép thử đạt)."""
    conn.execute(
        "UPDATE assurance SET verified_at = ?, verify_streak = CASE WHEN ? THEN 0 ELSE verify_streak + 1 END WHERE network = ?",
        (time.time(), 1 if ok else 0, network),
    )
    row = conn.execute("SELECT verify_streak FROM assurance WHERE network = ?", (network,)).fetchone()
    return row["verify_streak"] if row else 0


def set_verify_alert(conn, network, message):
    """Mở (message) hoặc đóng (None) cảnh báo của kiểm chứng định kỳ."""
    conn.execute(
        "UPDATE assurance SET verify_alert = ?, verify_alert_at = ? WHERE network = ?",
        (message, time.time() if message else None, network),
    )


def add_verify_run(conn, network, run_id, rid, trigger, intents, passed, total, duration_ms, failed):
    """Ghi một lần kiểm chứng"""
    conn.execute(
        "INSERT INTO verify_runs(time, network, run_id, revision_id, trigger, intents, passed, total, duration_ms, failed) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (time.time(), network, run_id, rid, trigger, intents, passed, total, duration_ms,
         json.dumps(failed[:20], ensure_ascii=False)),
    )


def verify_runs(network=None, trigger=None, limit=100):
    """Các lần kiểm chứng, mới nhất trước (lọc theo mạng / nguồn kích hoạt)."""
    where, args = [], []
    for col, val in (("network", network), ("trigger", trigger)):
        if val:
            where.append(f"{col} = ?")
            args.append(val)
    sql = "SELECT * FROM verify_runs" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY id DESC LIMIT ?"
    args.append(min(max(limit, 1), 1000))
    with db() as c:
        rows = [dict(r) for r in c.execute(sql, args).fetchall()]
    for r in rows:
        r["failed"] = json.loads(r["failed"] or "[]")
    return rows


def setting(key, default):
    """Giá trị cài đặt lưu trong bảng meta (chuỗi); chưa có thì default."""
    with db() as c:
        row = c.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key, value):
    """Lưu một cài đặt vào bảng meta"""
    with db() as c:
        c.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (key, value))
