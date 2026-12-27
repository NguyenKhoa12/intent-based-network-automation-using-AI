import re

from ...ai.text import jaro_winkler, ngram_sim, plain, squash

DEPARTMENTS = {
    "ke toan": ["KeToan", "KT", "Accounting"], "kt": ["KeToan", "KyThuat"], "tai vu": ["KeToan", "TaiChinh"],
    "accounting": ["KeToan", "Accounting"], "tai chinh": ["TaiChinh", "Finance"], "finance": ["TaiChinh", "Finance"],
    "nhan su": ["NhanSu", "HR"], "hr": ["NhanSu", "HR"], "human resources": ["NhanSu", "HR"], "to chuc": ["NhanSu"],
    "kinh doanh": ["KinhDoanh", "Sales"], "ban hang": ["KinhDoanh", "Sales", "BanHang"], "sales": ["Sales", "KinhDoanh"],
    "ky thuat": ["KyThuat", "IT", "Tech"], "cong nghe thong tin": ["IT", "CNTT"], "cntt": ["IT", "CNTT"], "it": ["IT", "CNTT"],
    "marketing": ["Marketing", "TiepThi"], "tiep thi": ["Marketing", "TiepThi"], "truyen thong": ["TruyenThong", "Marketing"],
    "hanh chinh": ["HanhChinh", "Admin"], "van phong": ["VanPhong", "HanhChinh"], "admin": ["Admin", "HanhChinh"],
    "ban giam doc": ["BanGiamDoc", "BGD"], "giam doc": ["BanGiamDoc", "BGD"], "bgd": ["BanGiamDoc", "BGD"],
    "le tan": ["LeTan", "Reception"], "kho": ["Kho", "Warehouse"], "san xuat": ["SanXuat"], "nghien cuu": ["NghienCuu", "RnD"],
    "phap che": ["PhapChe", "Legal"], "phap ly": ["PhapChe", "Legal"], "cham soc khach hang": ["CSKH"], "cskh": ["CSKH"],
    "khach": ["Guest", "Khach"], "khach hang": ["Guest", "Khach"], "guest": ["Guest", "Khach"], "camera": ["Camera"],
    "may chu": ["Server", "MayChu"], "server": ["Server", "MayChu"], "du an": ["DuAn", "Project"], "dao tao": ["DaoTao"],
    "phong lab": ["Lab"], "phong thi nghiem": ["Lab"], "wifi": ["Wifi", "Guest"],
}
MENTION_RE = re.compile(
    r"(?:phong|bo phan|nhom|team|khoi|department|dept|lan|vlan|mang|subnet|may chu|server|pc|may|chi nhanh|site)"
    r"\s+[a-z0-9&][a-z0-9& -]{0,30}")
_STOP = re.compile(r"\s+(?:truy cap|vao|toi|den|sang|cho|voi|va|di|qua|bang|tai|o|gioi han|chan|dinh tuyen|toi da|"
                   r"bao dam|uu tien|duoc|khong|tu|ra|web|ssh|ping|dns|ftp|mbps|$).*$")


def split_camel(name):
    """"KeToan" -> "ke toan" (cách đọc tên viết liền)."""
    return plain(re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", str(name)))


def aliases(name):
    """Các cách gọi của một tên LAN / VLAN: chính tên, tên tách chữ, các cụm phòng ban trỏ tới tên đó."""
    out = {plain(name), split_camel(name), squash(name)}
    for phrase, names in DEPARTMENTS.items():
        if any(squash(n) == squash(name) for n in names):
            out.add(phrase)
    return [a for a in out if a]


def inventory(intents, topo):
    """Kho thực thể của mạng: [{kind, id, label, names}]."""
    inv = []
    for i in intents or []:
        p = i.get("params") or {}
        if i.get("type") == "lan" and p.get("name"):
            inv.append({"kind": "lan", "id": p["name"], "label": f"LAN {p['name']}", "names": aliases(p["name"])})
        if i.get("type") == "vlan" and p.get("vlan_id") is not None:
            names = [f"vlan {p['vlan_id']}"] + (aliases(p["name"]) if p.get("name") else [])
            inv.append({"kind": "vlan", "id": p["vlan_id"], "label": f"VLAN {p['vlan_id']}" + (f" ({p['name']})" if p.get("name") else ""),
                        "names": names})
    labels = (topo or {}).get("labels") or {}
    for h in (topo or {}).get("hosts", {}):
        names = [h, f"may {h[1:]}", f"pc {h[1:]}"]
        if labels.get(h):
            names.append(plain(labels[h]))
        inv.append({"kind": "host", "id": h, "label": labels.get(h) or h, "names": names})
    for s in (topo or {}).get("switches", []):
        inv.append({"kind": "switch", "id": s, "label": labels.get(s) or s, "names": [s] + ([plain(labels[s])] if labels.get(s) else [])})
    for site, v in ((topo or {}).get("sdwan") or {}).get("sites", {}).items():
        inv.append({"kind": "site", "id": site, "label": v.get("label") or site, "names": [plain(site), plain(v.get("label") or site)]})
    return inv


def score(mention, names):
    """Điểm 0–1 cụm từ khớp một trong các cách gọi."""
    m = plain(mention).strip()
    m = re.sub(r"^(?:phong|bo phan|nhom|team|khoi|department|dept|lan|mang|subnet)\s+", "", m)
    sm = squash(m)
    best = 0.0
    for n in names:
        sn = squash(n)
        if not sm or not sn:
            continue
        if sm == sn:
            return 1.0
        s = max(jaro_winkler(sm, sn) * 0.95, ngram_sim(m, plain(n)))
        if len(sm) <= 3 or len(sn) <= 3:
            s = min(s, 0.6)
        best = max(best, s)
    for phrase, targets in DEPARTMENTS.items():
        if re.search(rf"(?<![a-z]){re.escape(phrase)}(?![a-z])", m) and any(squash(t) in {squash(n) for n in names} for t in targets):
            best = max(best, 0.93 if len(phrase) > 3 else 0.86)
    return round(best, 3)


def mentions(text):
    """Các cụm từ trong câu có thể chỉ một thực thể (đã bỏ dấu)."""
    t = plain(text)
    out = []
    for m in MENTION_RE.finditer(t):
        phrase = _STOP.sub("", m.group()).strip(" ,.;")
        if phrase and len(phrase) >= 3:
            out.append(phrase)
    for phrase in DEPARTMENTS:
        if re.search(rf"(?<![a-z]){re.escape(phrase)}(?![a-z])", t):
            out.append(phrase)
    return list(dict.fromkeys(out))


def link(mention, inv, kinds=None, k=3):
    """Ứng viên tốt nhất cho một cụm từ: [{kind, id, label, score}] (điểm cao trước)."""
    cands = [{"kind": e["kind"], "id": e["id"], "label": e["label"], "score": score(mention, e["names"])}
             for e in inv if not kinds or e["kind"] in kinds]
    return sorted([c for c in cands if c["score"] > 0.5], key=lambda c: -c["score"])[:k]


def resolve_name(name, text, known, min_score=0.75):
    """LLM trả tên LAN `name` không có nguyên văn trong câu"""
    target = next((n for n in known if squash(n) == squash(name)), None)
    if not target:
        return None
    best, others = None, [aliases(n) for n in known if squash(n) != squash(target)]
    for phrase in mentions(text):
        s = score(phrase, aliases(target))
        if any(score(phrase, o) >= s for o in others):
            continue
        if s >= min_score and (best is None or s > best[1]):
            best = (phrase, s)
    return best


def resolve_host(host, text, labels, min_score=0.75):
    """LLM trả host hX mà câu không nhắc tên kỹ thuật: câu có nhắc nhãn hiển thị của hX ("PC 201") -> (nhãn, điểm)."""
    label = (labels or {}).get(host)
    if not label:
        return None
    t, sl = plain(text), squash(label)
    if sl and sl in squash(text):
        return label, 1.0
    best = max((ngram_sim(p, plain(label)) for p in mentions(text)), default=0.0)
    return (label, round(best, 3)) if best >= min_score and re.search(r"\d", label) and re.search(
        re.escape(re.sub(r"\D", "", label)), t) else None


def labels_from_context(context):
    """{host: nhãn} từ ngữ cảnh gửi LLM (llm.context_of: "h31 = PC 201")."""
    out = {}
    for entry in (context or {}).get("tên hiển thị", []):
        h, _, lab = str(entry).partition(" = ")
        if h and lab:
            out[h.strip()] = lab.strip()
    return out


def lans_from_context(context):
    """Tên các LAN đã có từ ngữ cảnh gửi LLM ("KeToan (VLAN 10, 192.168.10.0/24)")."""
    return [str(e).split(" (")[0] for e in (context or {}).get("LAN đã có", [])]
