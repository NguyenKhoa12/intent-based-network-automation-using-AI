import json
import re
import threading
import time
from collections import Counter, defaultdict

from ...ai.text import plain
from ..translation.normalize import reserved_vlans
from .parser import SHOWN_EXAMPLES, IntentError, parse

TYPES = ("lan", "vlan", "route", "acl", "block", "qos", "sdwan", "allow")
ALLOW_HINTS = (("guest", "print", "mặc định Khách chỉ ra Internet nên chưa in được"),
               ("it", "dmz", "IT chưa quản trị được máy chủ DMZ (mặc định chỉ mở web, mail)"))
START = "<bat_dau>"
_lock = threading.Lock()
_cache = {"key": None, "trans": None}


def _type_of(text):
    """Loại intent của câu (bỏ qua nếu không hiểu)"""
    try:
        t, _ = parse(text)
    except IntentError:
        return None
    return {"lan_add": "lan", "lan_delete": None}.get(t, t)


def _sequences():
    """Chuỗi loại intent theo thứ tự tạo: mỗi mạng một chuỗi (lịch sử phiên bản) + mỗi file topo một chuỗi (câu mẫu)."""
    from ...ssot.db import db
    seqs = []
    with db() as c:
        rows = c.execute("SELECT network, snapshot FROM revisions ORDER BY id").fetchall()
    per = defaultdict(dict)
    for r in rows:
        for it in json.loads(r["snapshot"])["intents"]:
            per[r["network"]][it["id"]] = it["type"]
    for net, items in per.items():
        seqs.append([items[k] for k in sorted(items)])
    try:
        from ...ssot.network_model import file_examples, file_network_ids
        for key in file_network_ids():
            seq = [t for t in (_type_of(x) for x in file_examples(key)) if t]
            if seq:
                seqs.append(seq)
    except Exception:
        pass
    seqs.append([t for t in (_type_of(x) for x in SHOWN_EXAMPLES) if t])
    return seqs


def transitions():
    """{loại trước: {loại sau: xác suất}} (Laplace), có cache theo id phiên bản lớn nhất."""
    from ...ssot.db import db
    with db() as c:
        key = c.execute("SELECT MAX(id) FROM revisions").fetchone()[0]
    with _lock:
        if _cache["key"] == key and _cache["trans"] is not None:
            return _cache["trans"]
    counts = defaultdict(Counter)
    for seq in _sequences():
        prev = START
        for t in seq:
            if t in TYPES:
                counts[prev][t] += 1
                prev = t
    trans = {}
    for prev in [START, *TYPES]:
        c = counts.get(prev, Counter())
        tot = sum(c.values()) + len(TYPES)
        trans[prev] = {t: round((c.get(t, 0) + 1) / tot, 4) for t in TYPES}
    with _lock:
        _cache.update(key=key, trans=trans)
    return trans


def _free_vlan(intents, topo=None):
    """VLAN chưa dùng đầu tiên (bước 10), bỏ qua VLAN dựng sẵn của sơ đồ"""
    used = {i["params"].get("vlan_id") for i in intents if i["type"] in ("vlan", "lan")} | reserved_vlans(topo)
    return next(v for v in range(10, 4095, 10) if v not in used)


def _lans(intents):
    """Tên các LAN đang bật"""
    return [i["params"]["name"] for i in intents if i["type"] == "lan" and i.get("enabled", True)]


def _routed(intents):
    """Các cặp LAN đã có định tuyến"""
    pairs = set()
    for i in intents:
        if i["type"] == "route" and i.get("enabled", True):
            names = i["params"].get("lans") or []
            pairs |= {frozenset((a.casefold(), b.casefold())) for a in names for b in names if a != b}
    return pairs


def _sentence(t, intents, topo):
    """Câu gợi ý cho loại t dựa trên cấu hình đang có -> (câu, đầy đủ?, lý do) hoặc None."""
    lans = _lans(intents)
    if t == "route":
        routed = _routed(intents)
        for a in lans:
            for b in lans:
                if a < b and frozenset((a.casefold(), b.casefold())) not in routed:
                    return f"Định tuyến giữa LAN {a} và LAN {b}", True, f"LAN {a} và {b} chưa liên lạc được với nhau"
        return None
    if t == "acl":
        for i in intents:
            if i["type"] == "route" and len(i["params"].get("lans") or []) >= 2:
                a, b = i["params"]["lans"][:2]
                return f"Chặn LAN {a} truy cập ", False, f"đã định tuyến {a} ↔ {b}: thường cần ACL giới hạn chiều / dịch vụ"
        return None
    if t == "lan":
        return "Tạo LAN ", False, "tạo phân đoạn có dải IP riêng (gõ tên, dải IP, máy)"
    if t == "vlan":
        free = _free_vlan(intents, topo)
        return f"Tạo VLAN {free} cho ", False, f"VLAN {free} đang trống (sửa được)"
    if t == "qos":
        return "Giới hạn băng thông ", False, "đặt QoS cho máy (gõ máy và mức Mbps)"
    if t == "block":
        return "Chặn ", False, "chặn truy cập giữa hai máy"
    if t == "allow":
        from ...adapters.firewall import zone_label
        have = {(i["params"]["src"], i["params"]["dst"]) for i in intents if i["type"] == "allow"}
        zones = {z["zone"] for s in (((topo or {}).get("sdwan") or {}).get("sites") or {}).values() for z in s.get("zones") or ()}
        for src, dst, why in ALLOW_HINTS:
            if {src, dst} <= zones and (src, dst) not in have:
                return f"Cho phép {zone_label(src)} truy cập {zone_label(dst)}", True, why
        return None
    if t == "sdwan":
        sites = sorted(s for s, v in ((topo or {}).get("sdwan") or {}).get("sites", {}).items() if not v.get("hub"))
        if not sites:
            return None
        have = {i["params"].get("site") for i in intents if i["type"] == "sdwan" and not i["params"].get("peer")}
        free = [s for s in sites if s not in have]
        if not free:
            return None
        return f"Thoại tại {free[0]} đi MPLS, dự phòng ", False, f"{free[0]} chưa có chính sách SD-WAN cho thoại"
    return None


def next_intents(intents, topo, k=3):
    """3 gợi ý intent tiếp theo: [{text, full, type, prob, why}]."""
    trans = transitions()
    ordered = sorted([i for i in intents if i.get("enabled", True)], key=lambda i: i["id"])
    last = next((i["type"] for i in reversed(ordered) if i["type"] in TYPES), START)
    probs = trans.get(last, trans[START])
    out = []
    for t, p in sorted(probs.items(), key=lambda x: -x[1]):
        s = _sentence(t, intents, topo)
        if s:
            out.append({"text": s[0], "full": s[1], "type": t, "prob": p, "why": s[2], "after": last})
        if len(out) >= k:
            break
    return out


def _corpus(intents, topo):
    """Kho câu mẫu để gợi ý hoàn thành câu, sinh theo LAN / VLAN / chi nhánh đang có"""
    texts = list(SHOWN_EXAMPLES) + [i.get("text") or "" for i in intents]
    lans, vlans = _lans(intents), [i["params"]["vlan_id"] for i in intents if i["type"] == "vlan"]
    sites = sorted(((topo or {}).get("sdwan") or {}).get("sites", {}))
    for a in lans:
        texts += [f"Định tuyến giữa LAN {a} và LAN {b}" for b in lans if b != a]
        texts += [f"Chặn LAN {a} truy cập web của LAN {b}" for b in lans if b != a]
        texts += [f"Xóa LAN {a}", f"Đưa  vào LAN {a}"]
    for v in vlans:
        texts += [f"Định tuyến giữa VLAN {v} và VLAN {w}" for w in vlans if w != v]
    for s in sites:
        texts += [f"Thoại tại {s} đi MPLS, dự phòng LTE", f"Web tại {s} đi Internet, dự phòng LTE",
                  f"Họp video tại {s} đi MPLS, dự phòng Internet"]
    texts += ["Giới hạn băng thông ", "Bảo đảm tối thiểu  Mbps cho ", "Tạo VLAN  tên  cho ", "Tạo LAN  192.168.  .0/24 cho "]
    return [t for t in texts if t]


def complete(prefix, intents, topo, k=3):
    """Câu hoàn chỉnh bắt đầu giống phần đang gõ: [{text, score}]."""
    p = plain(prefix).strip()
    if len(p) < 2:
        return []
    freq = Counter(_corpus(intents, topo))
    out = []
    for text, n in freq.items():
        q = plain(text)
        if q.startswith(p) and q.strip() != p:
            out.append({"text": text, "score": n + (1.0 if text in [i.get("text") for i in intents] else 0)})
    if not out:
        words = re.findall(r"[a-z0-9]+", p)
        for text, n in freq.items():
            q = plain(text)
            if words and all(w in q for w in words):
                out.append({"text": text, "score": n * 0.5})
    out.sort(key=lambda x: (-x["score"], len(x["text"])))
    return out[:k]


def suggest(intents, topo, q=""):
    """Gợi ý intent tiếp theo hoặc hoàn thành câu đang gõ"""
    t0 = time.perf_counter()
    res = {"next": next_intents(intents, topo) if not q.strip() else [], "complete": complete(q, intents, topo) if q.strip() else []}
    res["ms"] = round((time.perf_counter() - t0) * 1000, 1)
    return res
