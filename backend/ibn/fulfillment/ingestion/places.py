import re
import unicodedata

from .parser import (ALL_LINKS_WORDS, ALL_SITES_WORDS, ANY_BRANCH_WORDS, APP_WORDS, BALANCE_WORDS, BRANCHES_WORDS, HOST_RE, SDWAN_WORDS,
                     SUBNET_RE, WAN_WORDS, plain, positions, site_numbers, zone_refs)

OTHER_NAMES = {
    "ho chi minh": ("Sài Gòn", "TPHCM", "TP HCM", "TP.HCM", "HCM"),
    "quy nhon": ("Bình Định",),
    "hoa lac": ("Hoà Lạc",),
}
PROVINCES = (
    "Hà Nội", "Hải Phòng", "Đà Nẵng", "Hồ Chí Minh", "Sài Gòn", "Cần Thơ", "Huế", "An Giang", "Bà Rịa", "Vũng Tàu", "Bắc Giang", "Bắc Kạn",
    "Bạc Liêu", "Bắc Ninh", "Bến Tre", "Bình Định", "Bình Dương", "Bình Phước", "Bình Thuận", "Cà Mau", "Cao Bằng", "Đắk Lắk", "Đắk Nông",
    "Điện Biên", "Đồng Nai", "Đồng Tháp", "Gia Lai", "Hà Giang", "Hà Nam", "Hà Tĩnh", "Hải Dương", "Hậu Giang", "Hòa Bình", "Hưng Yên",
    "Khánh Hòa", "Kiên Giang", "Kon Tum", "Lai Châu", "Lâm Đồng", "Lạng Sơn", "Lào Cai", "Long An", "Nam Định", "Nghệ An", "Ninh Bình",
    "Ninh Thuận", "Phú Thọ", "Phú Yên", "Quảng Bình", "Quảng Nam", "Quảng Ngãi", "Quảng Ninh", "Quảng Trị", "Sóc Trăng", "Sơn La",
    "Tây Ninh", "Thái Bình", "Thái Nguyên", "Thanh Hóa", "Tiền Giang", "Trà Vinh", "Tuyên Quang", "Vĩnh Long", "Vĩnh Phúc", "Yên Bái",
    "Nha Trang", "Đà Lạt", "Quy Nhơn", "Biên Hòa", "Buôn Ma Thuột", "Phan Thiết", "Phan Rang", "Hạ Long", "Móng Cái", "Việt Trì", "Vinh",
    "Pleiku", "Rạch Giá", "Long Xuyên", "Mỹ Tho", "Tam Kỳ", "Hội An", "Đồng Hới", "Đông Hà", "Tuy Hòa", "Cam Ranh", "Phú Quốc", "Hòa Lạc",
    "Thủ Đức", "Thủ Dầu Một", "Châu Đốc", "Sa Đéc", "Uông Bí", "Cẩm Phả", "Sầm Sơn", "Bảo Lộc",
)
LEAD = (r"(?:(?:các\s+|hai\s+)?chi\s+nhánh|chi\s+nhanh|văn\s+phòng|van\s+phong|cơ\s+sở|co\s+so|branch|site|"
        r"trung\s+tâm(?:\s+dữ\s+liệu)?(?:\s+dự\s+phòng)?|trung\s+tam(?:\s+du\s+lieu)?(?:\s+du\s+phong)?|trụ\s+sở(?:\s+chính)?|tru\s+so(?:\s+chinh)?)")
NEAR = r"(?:(?:ở|tại|o|tai|in|at)\s+)"
CITY = r"(?:(?:thành\s+phố|thanh\s+pho|tỉnh|tinh|tp\.?)\s*)"
PREFIX = rf"(?:{LEAD}\s+(?:{NEAR})?(?:{CITY})?|{NEAR}?{CITY})"
PLACE_BEFORE = re.compile(r"(?<!\w)(?:ở|tại|o|tai|in|at|chi\s+nhánh|chi\s+nhanh|văn\s+phòng|van\s+phong|branch|site|cơ\s+sở|co\s+so|của|cua|giữa|giua|"
                          r"thành\s+phố|thanh\s+pho|tỉnh|tinh|tp\.?|từ|tu)\s*$", re.I)
NAMED_BRANCH = re.compile(r"(?<!\w)(?:[Cc]hi\s+[Nn]hánh|[Cc]hi\s+[Nn]hanh|[Bb]ranch|[Vv]ăn\s+[Pp]hòng)\s+((?:[^\W\d_a-zà-ỹđ][^\W\d_]*)(?:\s+[^\W\d_a-zà-ỹđ][^\W\d_]*){0,3})")
NOT_PLACE = {"cn", "hq", "sdn", "wan", "internet", "mpls", "lte", "sd", "vpn", "ip", "web", "erp", "voip", "video", "dmz", "it", "noc", "vxlan"}
EVEN = re.compile(r"(?<!\w)(?:cân\s+bằng|cân\s+đều|chia\s+đều|san\s+đều|dàn\s+đều|rải\s+đều|phân\s+bổ\s+đều|san\s+tải|phân\s+tải|dàn\s+tải|chia\s+sẻ\s+tải|"
                  r"can\s+bang(?=\s+(?:deu|giua|tren|qua|luu\s+luong|cac\s+duong|(?:hai|ba|2|3)\s+duong))|chia\s+deu|san\s+tai|phan\s+tai)"
                  r"(?:\s+(?:tải|tai|đều|deu))?(?!\w)", re.I)
CLAUSE = re.compile(r"[;,\n]|\.\s|(?<!\w)(?:và|va|rồi|roi|sau\s+đó|sau\s+do|đồng\s+thời|dong\s+thoi|còn)(?!\w)", re.I)


def _nfc(s):
    """Chuỗi Unicode dựng sẵn, để so chữ có dấu"""
    return unicodedata.normalize("NFC", s or "")


def _city_names(city):
    """Tên thành phố trong hồ sơ -> (tên chính, tên riêng trong ngoặc): "Hà Nội (Hòa Lạc)" -> ("Hà Nội", "Hòa Lạc")"""
    m = re.match(r"\s*([^()]*?)\s*(?:\(([^()]+)\)\s*)?$", _nfc(city))
    main, inner = (m.group(1), m.group(2)) if m else (_nfc(city), None)
    return re.sub(r"^(?:thành phố|tỉnh|tp\.?)\s*", "", main, flags=re.I).strip(), (inner or "").strip()


def catalog(places):
    """{tên địa điểm: [mã chi nhánh]} từ hồ sơ chi nhánh; tên trong ngoặc riêng hơn nên chỉ thuộc chi nhánh đó"""
    out, loose = {}, []
    for code, p in (places or {}).items():
        main, inner = _city_names(p.get("city"))
        if inner:
            out.setdefault(inner, []).append(code)
            loose.append((main, code))
        elif main:
            out.setdefault(main, []).append(code)
    for main, code in loose:
        if main and main not in out:
            out.setdefault(main, []).append(code)
    for name in list(out):
        for more in OTHER_NAMES.get(plain(name), ()):
            out.setdefault(more, out[name])
    return out


def _written(name):
    """Mẫu tìm một tên địa điểm: khoảng trắng, dấu chấm co giãn được"""
    return r"[\s.]*".join(re.escape(w) for w in re.split(r"[\s.]+", name)) if name.isupper() else r"\s+".join(re.escape(w) for w in name.split())


def _spots(text, name):
    """Các chỗ câu nhắc địa điểm này -> [(đầu, cuối)]; viết không dấu thì phải viết hoa hoặc đứng sau "ở / tại / chi nhánh", không nhầm "hai phòng" """
    out = []
    flat = plain(name)
    marked = _nfc(name).lower() != flat
    for m in re.finditer(rf"(?<!\w){_written(_nfc(name))}(?!\w)", text, re.I) if marked or name.isupper() else ():
        out.append(m.span())
    if name.isupper():
        return out
    for m in re.finditer(rf"(?<!\w){_written(flat)}(?!\w)", text, re.I):
        if m.span() in out or zone_refs(plain(text[m.end():]).lstrip()[:20])[:1] and flat.split()[0] in ("hai", "ba"):
            continue
        words = m.group(0).split()
        if PLACE_BEFORE.search(text[:m.start()]) or (len(words) > 1 and all(w[:1].isupper() for w in words)):
            out.append(m.span())
    return out


def _own_parts(text):
    """Các đoạn [đầu, cuối] nói về LAN / VLAN / máy cụ thể: tên trong đó là tên riêng, không phải địa điểm"""
    out, start = [], 0
    for m in [*CLAUSE.finditer(text), None]:
        end = m.start() if m else len(text)
        t = plain(text[start:end])
        if HOST_RE.search(t) or SUBNET_RE.search(t) or re.search(r"(?<!\w)v?lan(?!\w)(?!\s+nhau)", text[start:end], re.I):
            out.append((start, end))
        start = m.end() if m else end
    return out


def _about_sites(t):
    """Câu nói về đường WAN, ứng dụng hoặc phòng ban (loại intent có phạm vi chi nhánh)"""
    words = [w for ws in (*WAN_WORDS.values(), *APP_WORDS.values()) for w in ws] + SDWAN_WORDS + ["chinh sach", "policy"]
    return bool(positions(t, words) or zone_refs(t))


def _even(text):
    """ "cân bằng giữa A và B", "chia đều qua A và B" -> "chia tải ..." khi câu nói từ hai đường WAN"""
    t = plain(text)
    if positions(t, BALANCE_WORDS):
        return text
    ways = {k for k, ws in WAN_WORDS.items() if positions(t, ws)}
    if len(ways) < 2 and not positions(t, ALL_LINKS_WORDS) and not re.search(r"(?<![a-z0-9])(?:hai|ba|2|3)\s+duong", t):
        return text
    return EVEN.sub("chia tải", text)


def _swap(text, spots, places):
    """Thay các chỗ nhắc địa điểm bằng mã chi nhánh (hoặc "mọi chi nhánh"), bỏ luôn chữ "chi nhánh / thành phố" đứng trước"""
    out, end = [], 0
    for a, b, code in sorted(spots):
        if a < end:
            continue
        lead = re.search(rf"(?<!\w){PREFIX}$", text[end:a], re.I)
        near = re.match(NEAR, lead.group(0), re.I) if lead else None
        start = end + lead.start() + (near.end() if near else 0) if lead else a
        out += [text[end:start], "trụ sở" if (places.get(code) or {}).get("hub") else code]
        end = b
    return "".join(out) + text[end:]


def read(text, places, anywhere=False):
    """Thay tên thành phố trong câu bằng mã chi nhánh, kèm địa điểm tra ra (found) và chưa tra ra (unknown, shared); anywhere: tra ở mọi câu"""
    raw = _even(site_numbers(_nfc(text)))
    out = {"text": raw if raw != _nfc(text) else text, "raw": raw, "found": [], "unknown": [], "shared": {}, "spots": [], "open": []}
    if not places or not (anywhere or _about_sites(plain(raw))):
        return out
    known, spots, taken = catalog(places), [], _own_parts(raw)
    free = lambda s: all(s[1] <= a or s[0] >= b for a, b in taken)
    for name in sorted(known, key=len, reverse=True):
        for s in _spots(raw, name):
            if not free(s):
                continue
            taken.append(s)
            if len(known[name]) > 1:
                out["shared"][raw[s[0]:s[1]]] = known[name]
                out["open"].append(s)
            else:
                spots.append((*s, known[name][0]))
    for name in sorted(PROVINCES, key=len, reverse=True):
        for s in _spots(raw, name):
            if free(s):
                taken.append(s)
                out["open"].append(s)
                out["unknown"].append(raw[s[0]:s[1]])
    for m in NAMED_BRANCH.finditer(raw):
        first = plain(m.group(1).split()[0])
        if free(m.span(1)) and re.sub(r"\d", "", first) not in NOT_PLACE and not zone_refs(plain(m.group(1))):
            out["open"].append(m.span(1))
            out["unknown"].append(m.group(1))
    out["found"] = [(raw[a:b], code) for a, b, code in sorted(spots)]
    out["text"], out["spots"] = _swap(raw, spots, places), spots
    return out


def named_at(text, places):
    """Các địa điểm câu ghi sau chữ "ở / tại" -> [(tên trong câu, {mã chi nhánh})], dùng cho câu tạo LAN / VLAN"""
    out = []
    for name, codes in catalog(places).items():
        for a, b in _spots(_nfc(text), name):
            if re.search(rf"(?<!\w){NEAR}(?:{LEAD}\s+)?{CITY}?$", text[:a], re.I):
                out.append((text[a:b], set(codes)))
    return out


def _branches(places):
    """[(mã, "CN1 (Hải Phòng)")] của các chi nhánh, trừ trụ sở"""
    out = []
    for c, p in places.items():
        main, inner = _city_names(p.get("city"))
        if not p.get("hub"):
            out.append((c, f"{c} ({inner or main})" if inner or main else c))
    return out


def _listed(places):
    """Danh sách chi nhánh để người dùng chọn: "CN1 (Hải Phòng), CN2 (Đà Nẵng)" """
    return ", ".join(label for _, label in _branches(places))


def options(r, places):
    """Nút chọn cho câu hỏi lại: mỗi chi nhánh một câu viết lại; rỗng khi còn từ hai địa điểm chưa rõ"""
    spots, blank = r["spots"], r["open"]
    if not blank:
        spots, blank = [], [s[:2] for s in r["spots"]]
    if len(blank) != 1:
        return []
    picks = [codes for codes in r["shared"].values()] or [[c for c, _ in _branches(places)]]
    labels = dict(_branches(places))
    out = [(labels.get(c, c), c) for c in picks[0]] + ([] if r["shared"] else [("Mọi chi nhánh", "mọi chi nhánh")])
    return [{"label": label, "send": _swap(r["raw"], [*spots, (*blank[0], c)], places)} for label, c in out]


def question(r, places):
    """Câu hỏi lại khi câu nhắc địa điểm không tra ra đúng một chi nhánh; None nếu tra được hết"""
    if r["unknown"]:
        return (f"Chưa rõ chi nhánh: không có chi nhánh nào ở {', '.join(dict.fromkeys(r['unknown']))}. Hãy viết lại với một chi nhánh của mạng: "
                f"{_listed(places)}, hoặc nói rõ \"mọi chi nhánh\".")
    for name, codes in r["shared"].items():
        return f"Chưa rõ chi nhánh: {name} có {' và '.join(codes)}. Hãy viết lại với mã chi nhánh."
    return None


def hub_only(r, places, type_, params):
    """Câu hỏi lại khi địa điểm nêu trong câu là trụ sở nên chính sách SD-WAN thành áp cho mọi chi nhánh; None nếu không phải vậy"""
    if type_ != "sdwan" or params.get("site") or params.get("peer") or not r["found"]:
        return None
    t = plain(r["text"])
    if any(positions(t, ws) for ws in (ANY_BRANCH_WORDS, ALL_SITES_WORDS, BRANCHES_WORDS)):
        return None
    name = r["found"][0][0]
    return (f"Chưa rõ chi nhánh: {name} là trụ sở, đường WAN của trụ sở nối tới mọi chi nhánh. Hãy viết rõ áp cho chi nhánh nào ({_listed(places)}), "
            "hoặc nói \"mọi chi nhánh\".")


def note(r):
    """Ghi chú cách hiểu địa điểm để hiện cho người dùng: 'Hiểu "Đà Nẵng" là CN2.'"""
    return "Hiểu " + ", ".join(f'"{n}" là {c}' for n, c in dict.fromkeys(r["found"])) + "." if r["found"] else None
