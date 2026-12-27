import random
import re

from ...ai import models
from ...ai.text import ngram_sim, plain
from .nlu import dataset
from .parser import (APP_WORDS, BALANCE_WORDS, FALLBACK_WORDS, HOST_RE, ROUTE_STRONG, SITE_RE, SUBNET_RE, WAN_WORDS,
                     port_service, positions, qos_rates)

NAME = "backcheck"
_SOURCES = ("fulfillment/ingestion/backcheck.py", "fulfillment/ingestion/nlu/dataset.py")
KIND_TEXT = {"negation": "phủ định", "reversed": "đảo chiều", "field": "sai trường", "missing": "thiếu ý",
             "type": "khác loại"}
CONFIRM_KINDS = ("negation", "reversed")

_NEGATORS = r"(?:khong|dung|(?<!tam )(?<!dong )(?<!kip )(?<!tuc )(?<!nhat )(?<!hien )(?<!lam )thoi|bo|mo|huy|go|ngung|chua|not|don'?t|do not|stop|remove|lift|un)"
_VERBS = {
    "block": r"(?:chan|cam|ngan|block|deny)", "acl": r"(?:chan|cam|ngan|block|deny|acl)",
    "qos": r"(?:gioi han|han che|khong che|limit|uu tien|bao dam|dam bao|prioriti[sz]e|guarantee)",
    "vlan": r"(?:tao|lap|thiet lap|create|gan|dua)", "lan": r"(?:tao|lap|thiet lap|create)",
    "route": r"(?:dinh tuyen|route|noi thong|ket noi)", "sdwan": r"(?:di|dung|chuyen|route)",
}
_TYPE_HINTS = {
    "route": ROUTE_STRONG,
    "qos": ["bang thong", "bandwidth", "mbps", "gioi han", "bao dam", "toi thieu", "uu tien", "qos"],
    "sdwan": [w for ws in WAN_WORDS.values() for w in ws],
}


def _part(x):
    """Giá trị kèm một dấu cách phía trước để ghép vào câu; thiếu (None / rỗng) thì trả chuỗi rỗng, không in None."""
    return f" {x}" if x not in (None, "") else ""


def canonical(type_, p):
    """Câu chuẩn của (type, params) — chịu được tham số thiếu (dùng cho cả dữ liệu sinh lẫn kết quả LLM)."""
    p = p or {}
    if type_ == "remove":
        from . import removal
        return removal.canonical(p)
    hosts = ", ".join(p.get("hosts") or [])
    if type_ == "vlan":
        return f"Tạo VLAN{_part(p.get('vlan_id'))}" + (f" tên {p['name']}" if p.get("name") else "") + (f" cho {hosts}" if hosts else "")
    if type_ == "block":
        return f"Chặn{_part(p.get('src'))} truy cập{_part(p.get('dst'))}"
    if type_ == "lan":
        s = f"Tạo LAN{_part(p.get('name'))}{_part(p.get('subnet'))}" + (f" VLAN {p['vlan_id']}" if p.get("vlan_id") else "")
        s += f" cho {hosts}" if hosts else ""
        s += f" gồm {p['new_hosts']} host mới" if p.get("new_hosts") else ""
        s += (", switch mới" if p.get("new_switch") else "") + (f" nối vào {p['switch']}" if p.get("switch") else "")
        return s
    if type_ == "lan_add":
        what = ", ".join([*(p.get("hosts") or []), *([f"{p['new_hosts']} host mới"] if p.get("new_hosts") else [])])
        return f"Thêm{_part(what)} vào LAN{_part(p.get('name'))}"
    if type_ == "lan_delete":
        return f"Xóa LAN{_part(p.get('name'))}"
    if type_ == "sdwan":
        from ..translation.sdwan import app_label, members, scope_sentence, wan_label
        group = members(p) if p.get("preferred") else []
        how = (f"chia tải {' và '.join(wan_label(w) for w in group)}" if len(group) > 1
               else f"đi {wan_label(p['preferred'])}" if p.get("preferred") else "")
        s = " ".join(x for x in (app_label(p["app"]) if p.get("app") else "SD-WAN", scope_sentence(p), how) if x)
        if p.get("fallback"):
            s += f", dự phòng {wan_label(p['fallback'])}"
        sla = p.get("sla") or {}
        parts = [f"trễ {sla['latency']:g} ms" if sla.get("latency") else "", f"jitter {sla['jitter']:g} ms" if sla.get("jitter") else "",
                 f"mất gói {sla['loss']:g}%" if sla.get("loss") is not None and sla.get("loss") != "" else ""]
        return s + "".join(f", {x}" for x in parts if x)
    if type_ == "qos":
        parts = [f"tối đa {p['rate']:g} Mbps" if p.get("rate") else "", f"bảo đảm {p['min']:g} Mbps" if p.get("min") else "",
                 {"high": "ưu tiên cao", "low": "ưu tiên thấp"}.get(p.get("priority"), "")]
        what = ", ".join(x for x in parts if x)
        return "QoS" + (f" cho {hosts}" if hosts else "") + (f": {what}" if what else "")
    if type_ == "route":
        sides = [f"LAN {n}" for n in p.get("lans") or []] + [f"VLAN {v}" for v in p.get("vlans") or []]
        return "Định tuyến" + (f" giữa {' và '.join(sides)}" if sides else "")
    if type_ == "allow":
        from ...intent import allow_side, allow_verb
        svc = p.get("service")
        s = f"{allow_verb(p)}{_part(allow_side(p['src']) if p.get('src') else None)} truy cập"
        return s + (f" {svc} của" if svc else "") + _part(allow_side(p["dst"]) if p.get("dst") else None) + \
            (f" tại {p['site']}" if p.get("site") else "")
    if type_ == "acl":
        def side(k):
            """Chuỗi mô tả một phía (LAN / VLAN / dải IP) của intent"""
            return f"LAN {p[k]}" if p.get(k) else f"VLAN {p[k + '_vlan']}" if p.get(k + "_vlan") not in (None, "") else ""
        svc, dst = p.get("service"), side("dst")
        target = f"{svc} của {dst}" if svc and dst else svc or dst
        return f"Chặn{_part(side('src'))} truy cập{_part(target)}"
    return str(type_)


def _masked(s):
    """Che IP, tên máy, số trong câu để so sánh"""
    t = plain(s)
    t = re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}(?:\s*/\s*\d{1,2})?", " <ip> ", t)
    t = re.sub(r"\bh\d+\b", " <host> ", t)
    t = re.sub(r"\b\d+(?:[.,]\d+)?\b", " <so> ", t)
    return re.sub(r"\s+", " ", t).strip()


def _negated(t, type_):
    """Câu có phủ định động từ của loại intent không (ví dụ "không chặn")"""
    verb = _VERBS.get(type_)
    if not verb:
        return False
    rx = rf"(?<![a-z]){_NEGATORS}\s+(?:can\s+|nen\s+|phai\s+)?{verb}(?![a-z])"
    hits = [m for m in re.finditer(rx, t)]
    if type_ in ("block", "acl"):
        hits = [m for m in hits if not re.match(r"khong\s+(?:duoc|cho|the)", t[m.start():])]
    return bool(hits) or bool(re.search(r"\bunblock|\bbo\s+chan|\bmo\s+chan|\bgo\s+chan|\bhuy\s+chan", t)) and type_ in ("block", "acl")


def _side_pos(t, p, k):
    """Vị trí đầu tiên câu (đã bỏ dấu) nhắc tới một phía của ACL; None nếu không thấy."""
    if p.get(k):
        name = plain(p[k])
        m = re.search(rf"lan\s+{re.escape(name)}(?![a-z0-9])", t)
        if m:
            return m.start()
        i = t.find(name)
        return i if i >= 0 else None
    v = p.get(k + "_vlan")
    if v is None:
        return None
    m = re.search(rf"vlan\s*(?:so\s*|id\s*)?{v}(?!\d)", t)
    return m.start() if m else None


def _reversed(t, p):
    """Câu có đảo chiều nguồn / đích so với intent không"""
    a, b = _side_pos(t, p, "src"), _side_pos(t, p, "dst")
    if a is None or b is None or a == b:
        return False
    frm = [m.end() for m in re.finditer(r"(?<![a-z])(?:tu|from)\s+(?=(?:lan|vlan|phong)\b)", t)]
    if frm:
        src_after = min(frm, key=lambda x: min(abs(x - a), abs(x - b)))
        return abs(src_after - b) < abs(src_after - a)
    return b < a


def _field(t, p):
    """Câu nói tối đa / bảo đảm nhưng intent ghi ngược"""
    rate, low = qos_rates(t)
    bad = []
    if rate is not None and p.get("rate") != rate and p.get("min") == rate:
        bad.append(f"câu nói tối đa {rate:g} Mbps nhưng intent ghi là bảo đảm")
    if low is not None and p.get("min") != low and p.get("rate") == low:
        bad.append(f"câu nói bảo đảm {low:g} Mbps nhưng intent ghi là tối đa")
    return bad


def _missing(t, type_, p):
    """Máy, VLAN, LAN nhắc trong câu nhưng intent không có"""
    out = []
    used = {str(x).lower() for x in _values(p)}
    if type_ in ("vlan", "qos", "lan", "lan_add"):
        ranged = {int(x) for a, b in re.findall(r"\bh(\d+)\s*(?:-|–|den|toi|to)\s*h?(\d+)", t)
                  for x in range(int(a), int(b) + 1)} if re.search(r"\bh\d+\s*(?:-|–|den|toi|to)\s*h?\d+", t) else set()
        for h in dict.fromkeys(f"h{n}" for n in HOST_RE.findall(t)):
            if h not in used and int(h[1:]) not in ranged:
                out.append(f"câu nhắc {h} nhưng intent không có")
    if type_ == "sdwan" and positions(t, FALLBACK_WORDS) and not p.get("fallback"):
        out.append("câu nói đường dự phòng nhưng intent để dự phòng tự chọn")
    if type_ == "sdwan" and positions(t, BALANCE_WORDS) and not p.get("balance"):
        out.append("câu nói chia tải nhưng intent chỉ đi một đường")
    if type_ == "sdwan" and len(set(SITE_RE.findall(t))) >= 2 and not p.get("peer"):
        out.append("câu nhắc hai chi nhánh nhưng intent chỉ áp cho một chi nhánh với trụ sở")
    t2 = SUBNET_RE.sub(" ", t)
    t2 = re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", " ", t2)
    t2 = re.sub(r"\bh\d+\b|(?:cn|chi nhanh|branch)\s*-?\s*\d+|#\d+|\b\d+\s*(?:-|–|den|toi)\s*h?\d+", " ", t2)
    nums = {float(x.replace(",", ".")) for x in re.findall(r"(?<![a-z0-9.])(\d+(?:[.,]\d+)?)", t2)}
    vals = {n for n, k in port_service(t) if k and k == p.get("service")}
    for x in _values(p):
        try:
            vals.add(float(x))
        except (TypeError, ValueError):
            pass
    for n in sorted(nums):
        if n in vals or n * 1000 in vals or n == 0 or (type_ in ("lan", "lan_add") and n == p.get("new_hosts")):
            continue
        out.append(f"câu có con số {n:g} nhưng intent không dùng")
    return out


def _values(p):
    """Mọi giá trị trong tham số intent (làm phẳng)"""
    out = []
    for v in (p or {}).values():
        if isinstance(v, dict):
            out += [x for x in v.values() if x is not None]
        elif isinstance(v, list):
            out += v
        elif v not in (None, ""):
            out.append(v)
    return out


def _type_mismatch(t, type_):
    """Từ khóa trong câu không khớp loại intent"""
    if type_ == "acl" and positions(t, _TYPE_HINTS["route"]):
        return "câu có từ \"định tuyến\" nhưng intent là ACL (chặn)"
    if type_ in ("vlan", "block", "acl", "route") and positions(t, _TYPE_HINTS["qos"]):
        return "câu nói về băng thông / ưu tiên nhưng intent không phải QoS"
    if type_ in ("vlan", "block", "qos", "route") and positions(t, _TYPE_HINTS["sdwan"]) and any(
            positions(t, ws) for ws in APP_WORDS.values()):
        return "câu nói về đường WAN của ứng dụng nhưng intent không phải SD-WAN"
    return None


def features_of(text, type_, params):
    """-> (vectơ đặc trưng, danh sách vấn đề [(loại, câu)])."""
    t = plain(text)
    canon = canonical(type_, params)
    sim = ngram_sim(_masked(text), _masked(canon), 3)
    issues = []
    if _negated(t, type_):
        issues.append(("negation", "câu có từ phủ định (không / bỏ / gỡ / đừng ...) nhưng intent vẫn là "
                                   + {"block": "chặn", "acl": "chặn (ACL)", "qos": "QoS"}.get(type_, "tạo / áp dụng")))
    if type_ == "acl" and _reversed(t, params):
        issues.append(("reversed", "chiều của ACL có thể bị đảo: câu nhắc phía đích trước phía nguồn"))
    if type_ == "qos":
        issues += [("field", x) for x in _field(t, params)]
    issues += [("missing", x) for x in _missing(t, type_, params)[:3]]
    tm = _type_mismatch(t, type_)
    if tm:
        issues.append(("type", tm))
    kinds = [k for k, _ in issues]
    x = [sim, float("negation" in kinds), float("reversed" in kinds), float("field" in kinds),
         float(kinds.count("missing")), float("type" in kinds)]
    return x, issues


def _pairs(seed=5, n=3000):
    """Cặp (câu, intent đúng / bị làm sai) để huấn luyện bộ kiểm tra ngược"""
    r = random.Random(seed)
    data = [d for d in dataset.generate(seed) if d["type"] not in ("khac",)]
    r.shuffle(data)
    out = []
    for d in data[:n]:
        text, t, p = d["text"], d["type"], d["params"]
        out.append((text, t, p, 1))
        q = {k: (dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v) for k, v in p.items()}
        if t == "acl" and (p.get("src") or p.get("src_vlan") is not None):
            q.update(src=p.get("dst"), dst=p.get("src"), src_vlan=p.get("dst_vlan"), dst_vlan=p.get("src_vlan"))
            out.append((text, t, q, 0))
        elif t == "qos" and (p.get("rate") or p.get("min")):
            q.update(rate=p.get("min"), min=p.get("rate"))
            out.append((text, t, q, 0))
        elif t in ("vlan", "qos", "lan") and len(p.get("hosts") or []) > 1:
            q["hosts"] = p["hosts"][:-1]
            out.append((text, t, q, 0))
        elif t == "vlan" and p.get("vlan_id"):
            q["vlan_id"] = p["vlan_id"] + 10
            out.append((text, t, q, 0))
        if t in ("block", "acl", "qos") and r.random() < 0.5:
            neg = r.choice(["Không ", "Bỏ ", "Đừng ", "Gỡ "])
            low = text[:1].lower() + text[1:]
            out.append((neg + low, t, p, 0))
    return out


def _build():
    """Huấn luyện hồi quy logistic chấm độ khớp câu với intent"""
    from sklearn.linear_model import LogisticRegression
    pairs = _pairs()
    X = [features_of(text, t, p)[0] for text, t, p, _ in pairs]
    y = [lab for *_, lab in pairs]
    cut = int(len(X) * 0.85)
    clf = LogisticRegression(C=1.0, max_iter=2000, class_weight="balanced").fit(X[:cut], y[:cut])
    acc = sum(int(a == b) for a, b in zip(clf.predict(X[cut:]), y[cut:])) / max(len(X) - cut, 1)
    final = LogisticRegression(C=1.0, max_iter=2000, class_weight="balanced").fit(X, y)
    meta = {"pairs": len(pairs), "positive": sum(y), "holdout_accuracy": round(acc, 4),
            "features": ["độ giống TF-IDF", "phủ định", "đảo chiều", "sai trường", "số ý thiếu", "khác loại"],
            "coef": [round(float(c), 3) for c in final.coef_[0]]}
    return final, meta


def model():
    """Mô hình kiểm tra ngược (huấn luyện ở nền nếu chưa có)"""
    if not models.libs_ok():
        return None
    return models.get(NAME, models.key_of(*_SOURCES), _build, background=True)


def warm_up():
    """Nạp sẵn mô hình kiểm tra ngược"""
    model()


def check(text, type_, params):
    """Kiểm tra ngược intent đã hiểu với câu gốc: điểm khớp, lỗi tìm thấy, có cần hỏi lại"""
    x, issues = features_of(text, type_, params)
    m = model()
    if m is not None:
        score = float(m.predict_proba([x])[0][list(m.classes_).index(1)])
    else:
        score = max(0.0, min(1.0, x[0] + 0.3 - 0.35 * (x[1] + x[2]) - 0.25 * x[3] - 0.1 * x[4] - 0.15 * x[5]))
    return {"canonical": canonical(type_, params), "score": round(score, 3), "similarity": round(x[0], 3),
            "issues": [{"kind": k, "kind_text": KIND_TEXT[k], "text": s} for k, s in issues],
            "confirm": any(k in CONFIRM_KINDS for k, _ in issues)}
