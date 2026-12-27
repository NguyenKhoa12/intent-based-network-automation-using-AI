import hashlib
import json
import threading
import time

from ..errors import IBNError
from ..intent import summarize
from . import policies
from .audit import SYSTEM, audit
from .db import connect, db
from .network_model import network_label

ACTION_LABELS = {
    "init": "Khởi tạo",
    "create": "Tạo intent",
    "update": "Sửa intent",
    "enable": "Bật intent",
    "disable": "Tắt intent",
    "delete": "Xóa intent",
    "rollback": "Quay lại phiên bản",
    "import": "Nhập intent từ file",
    "goal": "Kế hoạch mục tiêu",
}

_change_lock = threading.Lock()


def snapshot(rev):
    """Danh sách intent lưu trong một phiên bản."""
    return json.loads(rev["snapshot"])["intents"]


def _current(conn, network):
    """Phiên bản cấu hình mới nhất của mạng"""
    return conn.execute("SELECT * FROM revisions WHERE network = ? ORDER BY id DESC LIMIT 1", (network,)).fetchone()


def current_intents(network):
    """(danh sách intent của phiên bản hiện tại của mạng, id phiên bản — None nếu mạng chưa có cấu hình)"""
    with db() as c:
        row = _current(c, network)
    return (snapshot(row), row["id"]) if row else ([], None)


def current_ids():
    """mạng -> id phiên bản hiện tại (mọi mạng đã có cấu hình)."""
    with db() as c:
        rows = c.execute("SELECT network, MAX(id) AS id FROM revisions GROUP BY network ORDER BY network").fetchall()
    return {r["network"]: r["id"] for r in rows}


def network_summaries():
    """mạng -> {revision, intents} của phiên bản hiện tại."""
    out = {}
    with db() as c:
        for net, rid in current_ids().items():
            row = c.execute("SELECT snapshot FROM revisions WHERE id = ?", (rid,)).fetchone()
            out[net] = {"revision": rid, "intents": snapshot(row)}
    return out


def get_revision(rid):
    """Một phiên bản cấu hình theo id"""
    with db() as c:
        row = c.execute("SELECT * FROM revisions WHERE id = ?", (rid,)).fetchone()
    return dict(row) if row else None


def list_revisions(network=None, limit=200):
    """Danh sách phiên bản cấu hình"""
    with db() as c:
        if network:
            rows = c.execute("SELECT * FROM revisions WHERE network = ? ORDER BY id DESC LIMIT ?", (network, limit)).fetchall()
        else:
            rows = c.execute("SELECT * FROM revisions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(r) for r in rows]


def new_intent_id(conn):
    """Số id intent tăng dần (chung mọi mạng), không dùng lại kể cả sau khi quay lại phiên bản cũ."""
    row = conn.execute("SELECT value FROM meta WHERE key = 'next_intent_id'").fetchone()
    if row:
        nid = int(row["value"])
    else:
        nid = 1 + max([i["id"] for r in conn.execute("SELECT snapshot FROM revisions").fetchall()
                       for i in snapshot(r)] or [0])
    conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES ('next_intent_id', ?)", (str(nid + 1),))
    return nid


def keep_ids(conn, intents):
    """Giữ số hiệu của các intent lấy từ nơi khác: số cấp sau này luôn lớn hơn, không trùng"""
    top, row = max([i["id"] for i in intents] or [0]), conn.execute("SELECT value FROM meta WHERE key = 'next_intent_id'").fetchone()
    if row and int(row["value"]) <= top:
        conn.execute("UPDATE meta SET value = ? WHERE key = 'next_intent_id'", (str(top + 1),))


def change(user, network, action, mutate, translate=None, approved_by=None, request_id=None):
    """Tạo phiên bản mới cho cấu hình của mạng network."""
    with _change_lock, db() as c:
        cur = _current(c, network)
        out = mutate(snapshot(cur) if cur else [], c)
        intents, summary = out[0], out[1]
        action = out[2] if len(out) > 2 else action
        doc = translate(intents) if translate else None
        rid = c.execute(
            "INSERT INTO revisions(time, username, sid, network, action, summary, based_on, snapshot, approved_by, request_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                time.time(),
                (user or {}).get("username") or SYSTEM,
                (user or {}).get("sid"),
                network,
                action,
                summary,
                cur["id"] if cur else None,
                json.dumps({"intents": intents}, ensure_ascii=False),
                approved_by,
                request_id,
            ),
        ).lastrowid
        if doc:
            policies.save(c, rid, network, doc)
        by = f", duyệt bởi {approved_by}" + (f" (yêu cầu #{request_id})" if request_id else "") if approved_by else ""
        audit(user, "config", ACTION_LABELS.get(action, action), f"[{network}] phiên bản #{rid}: {summary}{by}", revision_id=rid, conn=c)
    return rid, summary


def trial(network, mutate):
    """Chạy thử mutate trên cấu hình hiện tại mà KHÔNG lưu gì (giao dịch luôn bị hủy, kể cả số id intent đã cấp)"""
    with _change_lock:
        c = connect()
        try:
            cur = _current(c, network)
            before = snapshot(cur) if cur else []
            out = mutate(snapshot(cur) if cur else [], c)
            return before, out[0], out[1], (out[2] if len(out) > 2 else None), (cur["id"] if cur else None)
        finally:
            c.rollback()
            c.close()


def change_signature(before, after):
    """Băm nội dung thay đổi giữa hai danh sách intent, kể cả nội dung cũ của intent bị sửa / xóa (không tính id cấp mới, người tạo, thời gian)"""
    d = diff(before, after)
    body = lambda i: [i["type"], i["params"], bool(i["enabled"]), i["text"]]
    sig = {
        "added": sorted(json.dumps(body(i), sort_keys=True, ensure_ascii=False) for i in d["added"]),
        "removed": sorted(json.dumps([i["id"], body(i)], sort_keys=True, ensure_ascii=False) for i in d["removed"]),
        "changed": sorted(json.dumps([ch["after"]["id"], body(ch["before"]), body(ch["after"])], sort_keys=True, ensure_ascii=False) for ch in d["changed"]),
    }
    return hashlib.sha256(json.dumps(sig, sort_keys=True).encode()).hexdigest()


def policy_of(rid, translate):
    """Chính sách đã dịch của phiên bản rid."""
    if not rid:
        return translate([])
    with db() as c:
        doc = policies.get(c, rid)
        if doc is None:
            row = c.execute("SELECT network, snapshot FROM revisions WHERE id = ?", (rid,)).fetchone()
            if not row:
                return None
            doc = translate(snapshot(row))
            policies.save(c, rid, row["network"], doc, backfilled=True)
            doc = {**doc, "backfilled": True}
    return doc


def diff(before, after):
    """So sánh hai danh sách intent theo id: thêm, bớt, thay đổi (và các trường thay đổi)."""
    a = {i["id"]: i for i in before}
    b = {i["id"]: i for i in after}
    changed = []
    for k in sorted(a.keys() & b.keys()):
        fields = [f for f in ("text", "params", "enabled") if a[k].get(f) != b[k].get(f)]
        if fields:
            changed.append({"before": a[k], "after": b[k], "fields": fields})
    return {
        "added": [b[k] for k in sorted(b.keys() - a.keys())],
        "removed": [a[k] for k in sorted(a.keys() - b.keys())],
        "changed": changed,
    }


def _revision_view(r, prev_snapshot=None):
    """Phiên bản cấu hình để hiển thị, kèm so sánh với bản trước"""
    snap = snapshot(r)
    d = diff(prev_snapshot or [], snap) if prev_snapshot is not None else None
    return {
        "id": r["id"],
        "network": r["network"],
        "network_label": network_label(r["network"]),
        "time": r["time"],
        "username": r["username"],
        "sid": r["sid"],
        "action": r["action"],
        "action_label": ACTION_LABELS.get(r["action"], r["action"]),
        "summary": r["summary"],
        "based_on": r["based_on"],
        "approved_by": r["approved_by"],
        "request_id": r["request_id"],
        "intents": len(snap),
        "enabled": sum(1 for i in snap if i["enabled"]),
        "changes": {k: len(v) for k, v in d.items()} if d else None,
    }


def revision_list(network=None, limit=300):
    """Các phiên bản (mới nhất trước) kèm số intent thêm/bớt/đổi so với bản trước, đánh dấu bản hiện tại."""
    rows = list_revisions(network, min(max(limit, 1), 1000))
    snaps = {r["id"]: snapshot(r) for r in rows}
    current = current_ids()
    out = []
    for r in rows:
        prev = snaps.get(r["based_on"])
        if prev is None and r["based_on"]:
            p = get_revision(r["based_on"])
            prev = snapshot(p) if p else []
        out.append({**_revision_view(r, prev if r["based_on"] else []), "current": current.get(r["network"]) == r["id"]})
    return {"revisions": out, "networks": [{"key": k, "label": network_label(k)} for k in current]}


def revision_detail(rid, translate=None):
    """Một phiên bản: toàn bộ intent, thay đổi so với bản trước và chính sách đã dịch"""
    r = get_revision(rid)
    if not r:
        raise IBNError(404, f"Không có phiên bản #{rid}")
    prev = get_revision(r["based_on"]) if r["based_on"] else None
    before = snapshot(prev) if prev else []
    after = snapshot(r)
    for i in after + before:
        i["summary"] = summarize(i["type"], i["params"])
    doc = policy_of(rid, translate) if translate else None
    return {**_revision_view(r, before), "snapshot": after, "diff": diff(before, after), "policy": doc}
