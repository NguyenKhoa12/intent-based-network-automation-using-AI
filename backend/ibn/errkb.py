import json
import re
import threading
import time
from pathlib import Path

from .ai import settings as ai
from .ai.text import TfidfIndex, mask, plain

KB_FILE = Path(__file__).with_name("errkb.jsonl")
MIN_SIM = 0.45
_lock = threading.Lock()
_kb = {"mtime": None, "items": [], "index": None, "owner": [], "rx": []}
_memo = {}


def load():
    """Đọc kho tri thức lỗi, chỉ đọc lại khi file đổi"""
    with _lock:
        try:
            mtime = KB_FILE.stat().st_mtime
        except OSError:
            return []
        if _kb["mtime"] == mtime:
            return _kb["items"]
        items = [json.loads(line) for line in KB_FILE.read_text(encoding="utf-8").splitlines() if line.strip()]
        docs, owner = [], []
        for k, it in enumerate(items):
            for ex in it.get("examples", []) + [it["cause"]]:
                docs.append(ex)
                owner.append(k)
        _kb.update(mtime=mtime, items=items, index=TfidfIndex(docs, prep=mask), owner=owner,
                   rx=[[re.compile(p) for p in it.get("patterns", [])] for it in items])
        _memo.clear()
        return items


def _record_unknown(text, context):
    """Ghi lại thông báo lỗi chưa có trong kho tri thức (đã che IP, tên máy)"""
    try:
        from .ssot.db import db
        m = mask(text)[:300]
        now = time.time()
        with db() as c:
            n = c.execute("UPDATE errkb_unknown SET count = count + 1, last_time = ? WHERE masked = ?", (now, m)).rowcount
            if not n:
                c.execute("INSERT INTO errkb_unknown(masked, text, context, count, first_time, last_time) VALUES (?, ?, ?, 1, ?, ?)",
                          (m, str(text)[:1000], context, now, now))
    except Exception:
        pass


def hint(text, context=None, record=True):
    """Thông báo lỗi -> {id, cause, fix, confidence, how, source} hoặc None."""
    if not text or not ai.on("BL02"):
        return None
    key = mask(text)[:300]
    if key in _memo:
        return _memo[key]
    items = load()
    if not items:
        return None
    p = plain(text)
    out = None
    for k, rxs in enumerate(_kb["rx"]):
        if any(rx.search(p) for rx in rxs):
            out = {**_view(items[k]), "confidence": 0.95, "how": "khớp mẫu"}
            break
    if out is None and _kb["index"] is not None:
        best = _kb["index"].query(text, 1)
        if best and best[0][1] >= MIN_SIM:
            out = {**_view(items[_kb["owner"][best[0][0]]]), "confidence": round(best[0][1], 3), "how": "giống lỗi đã biết"}
    if out is None and record:
        _record_unknown(text, context)
    if len(_memo) > 2000:
        _memo.clear()
    _memo[key] = out
    return out


def _view(it):
    """Mục tri thức lỗi để trả về"""
    return {"id": it["id"], "cause": it["cause"], "fix": it["fix"], "source": it.get("source")}


def unknown(limit=50):
    """Lỗi chưa có trong kho (nhiều lần nhất trước) — để người bổ sung kho."""
    from .ssot.db import db
    with db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM errkb_unknown ORDER BY count DESC, last_time DESC LIMIT ?",
                                           (limit,)).fetchall()]


def evaluate(labelled):
    """Đo độ chính xác top-1 trên tập lỗi có nhãn [(thông báo, id đúng)] -> {n, top1, wrong: [...]}"""
    ok, wrong = 0, []
    for text, gold in labelled:
        _memo.pop(mask(text)[:300], None)
        h = hint(text, record=False)
        if h and h["id"] == gold:
            ok += 1
        else:
            wrong.append({"text": text, "gold": gold, "got": h and h["id"]})
    return {"n": len(labelled), "top1": round(ok / len(labelled), 3) if labelled else None, "wrong": wrong}
