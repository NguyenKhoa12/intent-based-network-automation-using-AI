import re
import unicodedata

from ...adapters.router import PREFERENCE, WAN_LABELS
from ...intent import HOST_RE as HOST_ID_RE
from ...intent import PRIORITY_LABELS, allow_side, side, summarize
from ..translation import fixed, sdwan
from ..translation.policy import lan_members, lan_new_hosts, lan_switch, pin_addresses
from .parser import (ANY_BRANCH_WORDS, APP_WORDS, FALLBACK_WORDS, HOST_RE, MIN_WORDS, PRIO_WORDS, QOS_WORDS, ROUTE_STRONG,
                     SDWAN_WORDS, VLAN_LIST_RE, WAN_TYPES_ORDER, WAN_WORDS, IntentError, _ban_text, _has, hosts_of, lan_name_of,
                     parse, plain, positions, qos_rates, sdwan_scope, seg_refs, service_of, target_first, zone_refs)

LABEL = "Quy tắc (câu gỡ bỏ, phủ định)"
NOTE = "Câu gỡ bỏ: đối chiếu với các intent đang có, không hỏi LLM."
FIELD_TEXT = {"rate": "giới hạn tối đa", "min": "bảo đảm tối thiểu", "priority": "mức ưu tiên"}
FIELD_WORDS = {"rate": ["gioi han", "toi da", "han che", "khong che", "limit", "bop", "siet", "cap", "maximum"],
               "min": MIN_WORDS, "priority": PRIO_WORDS}
MAX_OPTIONS = 4
NO_INTERNET = ("Chưa có intent chặn ra Internet: intent chặn chỉ đặt được giữa hai máy, hai LAN / VLAN hoặc hai phòng ban / vùng trong công ty "
               '(Server Farm, DMZ, Máy in...). Ví dụ: "Chặn Kinh doanh truy cập Server Farm".')
PAUSE = ("Câu này là tạm tắt một intent, không phải xóa. Hãy gạt công tắc Bật / Tắt của intent đó ở trang Intent: tắt thì cấu hình được gỡ khỏi mạng nhưng "
         'intent vẫn giữ để bật lại sau. Muốn bỏ hẳn thì viết rõ, ví dụ "Xóa intent #140".')

_B, _E = r"(?<![a-z0-9])", r"(?![a-z0-9])"
_ACT = (r"(?:chan|cam|cach ly|co lap|ngan|khoa|block|gioi han|han che|bop|siet|limit|dinh tuyen|thong tuyen|route|routing|uu tien|"
        r"bao dam|dam bao|cam ket|prioriti[sz]e|acl|qos)")
_THING = (rf"(?:{_ACT}|bang thong|toc do|cho phep|lenh|viec|luat|quy tac|chinh sach|intent|v?lan|mang|may|host|pc|h\d+|quyen|"
          r"duong|mpls|internet|lte|4g|thoai|video|erp|web|sao luu|du phong|cau hinh|tat ca|het|bo|#)")
_ACCESS = (r"(?:truy cap|ket noi|lien lac|noi chuyen|giao tiep|ping|ssh|telnet|vao|toi|den|sang|gap|thay|mo|xem|reach|reaching|"
           r"access|accessing|talk|connect|communicate|see)")
_CREATE = (r"(?:tao|them|bo sung|lap|thiet lap|cau hinh|dua|chuyen|gan|ap dung|dat|create|add|make|move)")
_FILLER = r"(?:(?:duoc|can|nen|muon|co|phai|the|hay|de|ai|con|he|bi|phep|to|be|the|any)\s+)*"
_WANS = "|".join(re.escape(w) for ws in WAN_WORDS.values() for w in ws)

_MASKS = [re.compile(x) for x in (
    rf"{_B}khong\s+(?:duoc\s+|the\s+|nen\s+)?(?:vuot\s+qua|vuot|qua|hon|duoi|it\s+hon|nhieu\s+hon|cao\s+hon|lon\s+hon|nho\s+hon|"
    rf"thap\s+hon|kem){_E}",
    rf"{_B}(?:khong|dung)\s+(?:de|cho|duoc)\s[^.;,]{{0,60}}?{_B}(?:qua|vuot|hon)\s+(?:muc\s+|nguong\s+)?\d",
    rf"{_B}(?:khong|dung)\s+(?:de|cho|duoc)\s+(?:(?:h\s*\d+|may|host|pc|cac|va|and|\d+|,|&)\s*)+(?:duoc\s+)?(?:dung|xai|su\s+dung|chay|tai|"
    rf"chiem|vuot)\s[^.;,]{{0,30}}?{_B}(?:qua|hon)\s+(?:muc\s+)?\d",
    rf"{_B}(?:not\s+(?:to\s+)?exceed|no\s+more\s+than|not\s+more\s+than|no\s+less\s+than|not\s+over){_E}",
    rf"{_B}(?:neu|khi|luc|truong\s+hop|phong\s+khi|if|when|unless){_E}[^.;,]{{0,60}}?{_B}(?:khong|chua|not|mat|ngung|dung|down){_E}",
    rf"{_B}khong\s+(?:con\s+)?(?:dat|on|on\s+dinh|dam\s+bao|bao\s+dam|chay|hoat\s+dong|dung\s+duoc|vao\s+duoc|len)\s*[^.;]{{0,30}}?"
    rf"(?:,|{_B}thi{_E})",
    r"(?:(?<![a-z0-9])(?:duoc|on|nhe|dung|phai|the|hay|ha|a|nay)\s+)?(?<![a-z0-9])(?:khong|chua|ko)\s*[?!.\s]*$",
    rf"{_B}khong\s+(?:day|gian|phan\s+biet|doi|anh\s+huong|gian\s+doan)(?![a-z0-9])",
)]
_PUT_RE = re.compile(rf"{_B}bo\s+[^.;,]{{0,40}}?{_B}(?:vao|vo|sang)\s+(?:chung\s+|cung\s+|mang\s+)*(?:v?lan|nhom){_E}")
_BAN_FIRST_RE = re.compile(rf"{_B}(?:chan|cam|ngan|block|prevent|forbid|cach\s+ly|tu\s+choi){_E}")
_NEG_TAIL_RE = re.compile(rf"{_B}(?:khong|dung|not){_E}\s*(?:cho|de|duoc|the|con|vao|truy\s+cap|ket\s+noi|lien\s+lac|ping)")
_DONE_RE = re.compile(rf"{_B}(?:vua|moi|da|do\s+\w+)\s+(?:tao|them|lap|dat|chan|gioi\s+han){_E}")

_RM_MULTI = re.compile(rf"{_B}(?:thu\s+hoi|cham\s+dut|giai\s+tan|take\s+(?:off|away|out)|get\s+rid\s+of|turn\s+off){_E}")
_RM_EN = {"remove", "delete", "cancel", "undo", "revoke", "drop", "unblock", "discard", "erase", "removing", "deleting"}
_PAUSE_RE = re.compile(rf"{_B}(?:tam\s+(?:thoi\s+)?(?:dung|ngung|tat|bo|go|hoan|huy|vo\s+hieu)|vo\s+hieu\s+hoa|pause|suspend){_E}(?!\s+(?:de|cho)\s)")
_NO_WAN_RE = re.compile(rf"{_B}(?:chan|cam|ngan|block|forbid|prevent){_E}(?!\s+ket{_E})[^.;,]*?{_B}(?:di|qua|chay|dung|su\s+dung|xai|ra|via|over|use){_E}[^.;,]*?{_B}(?:{_WANS}){_E}")
_LEAVE_RE = re.compile(rf"{_B}ra\s+khoi{_E}|{_B}khoi\s+(?:(?:mang|the|cac|chinh\s+sach|intent)\s+)*(?:v?lan|dinh\s+tuyen|intent|#|"
                       rf"chinh\s+sach){_E}|{_B}(?:remove|take|kick|pull|delete|drop){_E}[^.;]*?{_B}(?:from|out\s+of)\s+(?:the\s+)?v?lan{_E}")
_NEG_WORDS = {"khong": ("không", "khong"), "ko": ("ko",), "chang": ("chẳng",), "chua": ("chưa", "chua"), "cho": ("chớ",),
              "dung": ("đừng",)}
_NEG_EN = {"not", "never", "without", "cannot", "dont", "doesnt", "shouldnt", "mustnt", "cant", "wont"}
_CLAUSE_RE = re.compile(rf"[;\n,]|\.(?!\d)|{_B}(?:roi|sau\s+do|dong\s+thoi|nhung|va|and|then|but){_E}")
_POSITIVE_RE = re.compile(rf"\s*(?:(?:hay|xin|vui\s+long|giup|giup\s+toi|please|lai|thi|sau\s+do)\s+)*(?:{_CREATE}|chi\s+cho\s+phep|cho\s+phep|"
                          rf"allow|chia\s+tai|mo|{_ACT}){_E}")
_BULK_RE = re.compile(rf"{_B}(?:tat\s+ca|het|toan\s+bo|moi|all|every|sach)\s+(?:cac\s+|nhung\s+|the\s+)?(?:intent|cau\s+hinh|chinh\s+sach|"
                      rf"quy\s+tac|luat|v?lan|thiet\s+lap|config|rule|policy|policies)s?{_E}")
_ID_RE = re.compile(r"(?<![a-z0-9])intent\s*(?:so\s*)?#?\s*(\d+)|#\s*(\d+)")
_VLAN_NAME_RE = re.compile(r"(?<!\w)VLAN\s+(?:(?:tên|ten|named|called)\s+)?([^\W\d][\w-]{0,29})", re.IGNORECASE)
_VLAN_NOT_NAME = {"cho", "cua", "nay", "nua", "do", "kia", "va", "giua", "voi", "id", "so", "khoi", "ra", "di", "gom", "co", "khong",
                  "the", "for", "from", "and", "tu", "sang", "toi", "den", "vua", "moi", "ten", "nao", "dang", "duoc", "can"}
_FORBID_RE = re.compile(r"(?<!\w)(?:không|khong|đừng|dung|chớ|must|should|do|does|can|may)\s*(?:not|n't)?\s*(?:được\s+phép|duoc\s+phep|được|duoc|"
                        r"thể|the|nên|nen|muốn|muon|cho|để|de)?(?!\w)", re.IGNORECASE)
_NOT_ALLOWED_RE = re.compile(rf"\s*duoc\s+(?:phep\s+{_ACCESS}|(?!ket\s+noi){_ACCESS}){_E}")
_LET_ACCESS_RE = re.compile(rf"\s*cho\s+(?:phep\s+)?[^.;,]*?{_B}{_ACCESS}{_E}")
_TRIED_RE = re.compile(rf"{_B}(?:truy\s+cap|ket\s+noi|lien\s+lac|noi\s+chuyen|giao\s+tiep|ping|ssh|telnet|vao){_E}|"
                       rf"{_B}(?:tai\s+sao|vi\s+sao|sao|why){_E}")
_DIRECTED_RE = re.compile(rf"{_B}{_ACCESS}{_E}|->|→")


class Unsure(IntentError):
    def __init__(self, message, options=(), spec=None, parts=()):
        """Câu gỡ bỏ / phủ định chưa đủ chắc: lời hỏi lại, các cách hiểu để chọn, phần cần đối chiếu với intent đang có, các câu tách ra"""
        super().__init__(message)
        self.options, self.spec, self.parts = list(options), spec, list(parts)


def _blank(t, a, b):
    """Thay đoạn a..b của chuỗi bằng dấu cách (giữ nguyên vị trí các chữ khác)"""
    return t[:a] + " " * (b - a) + t[b:]


def _mask(t, low):
    """Bỏ các cụm có chữ phủ định nhưng không phủ định việc cần làm: "không quá 6 Mbps", "nếu không đạt SLA thì", "... được không?" """
    for rx in _MASKS:
        for m in list(rx.finditer(t)):
            if "dung" in m.group(0) and "đừng" not in low[m.start():m.end()] and not re.search(r"khong|chua|not|\bko\b", m.group(0)):
                continue
            t = _blank(t, m.start(), m.end())
    for m in list(_PUT_RE.finditer(t)):
        if low[m.start():m.start() + 2] in ("bỏ", "bo") and "khoi" not in m.group(0):
            t = _blank(t, m.start(), m.start() + 2)
    first = _BAN_FIRST_RE.search(t)
    tail = _NEG_TAIL_RE.search(t)
    if first and tail and first.start() < tail.start() and not re.search(rf"{_B}(?:khong|dung|bo|go|huy|ngung|thoi|xoa){_E}\s*(?:\w+\s+)?$",
                                                                         t[:first.start()]):
        t = _blank(t, tail.start(), tail.end())
        return t, True
    return t, False


def _removes(p, a, rest, before):
    """Chữ p (bỏ dấu), a (có dấu) có nghĩa gỡ bỏ không: "hard" chắc, "soft" chưa chắc, None không phải"""
    thing = re.match(rf"\s*{_THING}{_E}|\s*#\d", rest)
    if p == "xoa" or p in _RM_EN:
        return "hard"
    if p in ("rut", "ngung"):
        return "hard" if a in (p, "rút", "ngừng", "ngưng") else None
    if p in ("go", "bo", "huy", "dep", "thao"):
        if a in ("gỡ", "gở", "bỏ", "hủy", "huỷ", "dẹp", "tháo"):
            return None if p == "bo" and re.match(r"\s*qua(?![a-z0-9])", rest) else "hard"
        if a != p or not thing or re.search(r"(?:ten|named|called|lan)\s+$", before):
            return None
        return "soft" if p == "bo" and re.match(r"\s*dinh tuyen", rest) else "hard"
    if p == "loai":
        return "hard" if a in ("loại", "loai") and re.match(rf"\s*(?:bo|tru|khoi){_E}|.*{_B}khoi{_E}", rest) else None
    if p == "thoi":
        if re.search(r"(?<![a-z])(?:tam|dong|kip|tuc|nhat|hien|lam)\s+$", before):
            return None
        return "hard" if a in ("thôi", "thoi") and re.match(rf"\s*(?:{_ACT}|khong|cho|dung|su dung|ap dung|xai){_E}", rest) else None
    if p == "dung":
        if a == "dừng":
            return "hard"
        return "soft" if a == "dung" and re.match(rf"\s*(?:{_ACT}|cho\s+phep){_E}", rest) else None
    if p == "het":
        return "soft" if a in ("hết", "het") and re.match(rf"\s*(?:bi\s+)?{_ACT}{_E}", rest) else None
    if p == "tat":
        return "soft" if a in ("tắt", "tat") and thing and not re.match(r"\s*tat ca|\s*ca(?![a-z])", rest) else None
    if p == "stop":
        return "hard" if re.match(r"\s*(?:the\s+)?(?:\w+ing|block|limit|route)(?![a-z])", rest) else None
    if p in ("disable", "lift"):
        return "soft"
    return None


def _negates(p, a, rest):
    """Chữ p (bỏ dấu), a (có dấu) có nghĩa phủ định không"""
    if p in _NEG_WORDS:
        return a in _NEG_WORDS[p] or (p == "dung" and a == "dung" and bool(
            re.match(rf"\s*(?:cho|de)\s+(?!phep)(?:may\s+|host\s+)?\S+\s+(?:\S+\s+){{0,3}}?{_ACCESS}{_E}", rest)))
    if p == "khoi":
        return a == "khỏi" and bool(re.match(rf"\s*(?:can|phai){_E}", rest))
    if p == "no":
        return a == "no" and bool(re.match(rf"\s*(?:longer|more|need){_E}", rest))
    return p in _NEG_EN or p.endswith("n't")


def _forbids(rest, r, clause, word, before):
    """"không được truy cập", "đừng cho X truy cập Y" là chặn; có đường WAN, câu hỏi vì sao hoặc "truy cập ... không được" thì không chắc"""
    if re.search(rf"{_B}(?:{_WANS}){_E}", clause) or _TRIED_RE.search(before):
        return False
    return bool(_LET_ACCESS_RE.match(r) if word == "đừng" else word in ("không", "khong", "ko") and _NOT_ALLOWED_RE.match(rest))


def _neg_kind(rest, clause, word, before=""):
    """Phủ định này phủ định việc gì: keep (đừng xóa), avoid (không đi LTE), unact (không chặn), need (không cần), nocreate, ban (không cho), prohibit, other"""
    r = re.sub(rf"^\s*{_FILLER}", "", rest)
    first = re.match(r"\s*([a-z']+)", r)
    if first and re.match(rf"\s*(?:xoa|go|bo|huy|rut|dep|remove|delete|cancel|drop|unblock|loai\s+bo){_E}", r):
        return "keep"
    if re.search(rf"{_B}(?:{_WANS}){_E}", clause) and re.match(
            rf"\s*(?:cho\s+(?:phep\s+)?.*?)?{_B}(?:di|qua|chay|dung|su dung|xai|chuyen|ra|du phong|lay|chon|use|via|go|over){_E}", r):
        return "avoid"
    if re.match(rf"\s*{_ACT}{_E}", r):
        return "unact"
    if re.match(rf"\s*(?:cho|allow|permit)(?:\s+phep)?{_E}", r):
        return "ban" if word not in ("đừng", "dung", "chớ") or _forbids(rest, r, clause, word, before) else "prohibit"
    if re.match(rf"\s*(?:dung|xai|su dung|use|using|need|want){_E}", r) or re.search(rf"{_B}(?:can|need){_E}", rest[:12]):
        return "need"
    if re.match(rf"\s*{_CREATE}{_E}", r):
        return "nocreate"
    if re.search(rf"{_B}{_ACCESS}{_E}", r):
        return "ban" if _forbids(rest, r, clause, word, before) else "prohibit"
    return "other"


def _scan(text):
    """Các dấu hiệu gỡ bỏ / phủ định trong câu: {"raw", "t" (bỏ dấu, đã che cụm vô hại), "marks": [(vị trí, loại, chắc hay chưa)], "banned"}"""
    raw = unicodedata.normalize("NFC", text or "")
    low, full = raw.lower(), plain(raw)
    if len(low) != len(full):
        low = full
    t, banned = _mask(full, low)
    marks, skip = [], -1
    ends = [m.start() for m in _CLAUSE_RE.finditer(t)] + [len(t)]
    for m in re.finditer(r"[a-z][a-z']*", t):
        if m.start() < skip:
            continue
        p, a, rest = m.group(0), low[m.start():m.end()], t[m.end():]
        how = _removes(p, a, rest, t[:m.start()])
        if how:
            marks.append((m.start(), "rm", how == "hard"))
            both = re.match(r"\s*(?:khong|bo|go|huy)(?![a-z0-9])", rest)
            skip = m.end() + both.end() if both else -1
            continue
        if _negates(p, a, rest):
            end = next(e for e in ends if e >= m.start())
            start = max([0] + [e for e in ends if e < m.start()])
            kind = _neg_kind(rest, t[m.end():max(end, m.end())], a, t[start:m.start()])
            hard = bool(re.match(rf"\s*(?:con|longer|more){_E}", rest)) or bool(_again(low, full))
            marks.append((m.start(), kind, hard))
            if kind == "keep":
                skip = m.end() + len(rest) - len(re.sub(rf"^\s*{_FILLER}[a-z]+", "", rest))
    marks += [(m.start(), "rm", True) for m in _RM_MULTI.finditer(t)]
    if not marks and _app(full) and not hosts_of(full) and not seg_refs(raw) and (m := _NO_WAN_RE.search(_ban_text(raw))):
        marks.append((min(m.start(), len(t) - 1), "avoid", False))
    marks += [(m.start(), "leave", True) for m in _LEAVE_RE.finditer(t)]
    return {"raw": raw, "t": t, "full": full, "marks": sorted(marks), "banned": banned}


def _again(low, full):
    """Vị trí chữ "nữa" (không tính "nửa"); không có thì None"""
    return next((m for m in re.finditer(rf"{_B}(?:nua|anymore|any\s+more){_E}", full) if low[m.start():m.end()] != "nửa"), None)


def _clauses(s):
    """Các vế của câu: [(đầu, cuối, có dấu hiệu gỡ bỏ / phủ định, là một việc cấu hình khác)]"""
    cuts, out, a = [m for m in _CLAUSE_RE.finditer(s["t"])], [], 0
    for m in cuts + [None]:
        b = m.start() if m else len(s["t"])
        part = _DONE_RE.sub(lambda x: " " * len(x.group(0)), s["t"][a:b])
        marked = any(a <= pos < b for pos, *_ in s["marks"])
        out.append((a, b, marked, bool(_POSITIVE_RE.match(part)) and not marked))
        a = m.end() if m else b
    return out


def _parts(s):
    """Tách câu nhiều việc thành từng câu: vế không có động từ đi theo vế đứng trước"""
    out = []
    for a, b, marked, positive in _clauses(s):
        if marked or positive or not out:
            out.append([a, b])
        else:
            out[-1][1] = b
    return [x for x in (s["raw"][a:b].strip(" ,.;") for a, b in out) if x]


def _segments(s):
    """Các LAN / VLAN câu nhắc tới: [("lan", tên) | ("vlan", số)], kể cả "VLAN 20, 30" """
    refs = seg_refs(s["raw"])
    for m in VLAN_LIST_RE.finditer(s["full"]):
        refs += [("vlan", int(x)) for x in re.findall(r"\d+", m.group(2)) if ("vlan", int(x)) not in refs]
    if not any(k == "lan" for k, _ in refs) and re.search(rf"{_B}(?:lan|mang|phan doan){_E}", s["full"]) and not refs:
        name = lan_name_of(s["raw"])
        refs += [("lan", name)] if name and plain(name) not in ("lan", "he", "nay") else []
    return refs


def _wans(t):
    """Các đường WAN trong một đoạn câu, theo thứ tự nhắc tới"""
    hits = sorted((min(positions(t, WAN_WORDS[w])), w) for w in WAN_TYPES_ORDER if positions(t, WAN_WORDS[w]))
    return [w for _, w in hits]


def _app(t):
    """Ứng dụng câu nhắc tới; không có thì None"""
    return next((a for a, words in APP_WORDS.items() if positions(t, words)), None)


def _side_refs(s):
    """Hai phía của câu cho phép: vùng hoặc máy, nguồn trước đích sau"""
    t, spots = s["full"], {}
    for pos, ref in sorted(zone_refs(t) + [(m.start(), f"h{m.group(1)}") for m in HOST_RE.finditer(t)]):
        spots.setdefault(ref, pos)
    refs = list(spots)
    return refs[::-1] if len(refs) == 2 and target_first(t, spots[refs[0]], spots[refs[1]]) else refs


def _by_id(s, iid):
    """Phần cần gỡ của câu nói thẳng số intent ("Gỡ h31 khỏi intent #142", "Bỏ LTE khỏi intent #141, đi MPLS, dự phòng Internet")"""
    t = _ID_RE.sub(lambda m: " " * len(m.group(0)), s["full"])
    out = {"id": iid}
    if hosts_of(t):
        out["hosts"] = hosts_of(t)
    elif _segments({**s, "raw": s["raw"], "full": t}):
        out["segs"] = [list(x) for x in _segments({**s, "full": t})]
    elif _wans(t):
        cut = min(positions(t, ["khoi", "di", "chia tai"]) or [len(t)])
        fb = min(positions(t, ["du phong"]) or [len(t)])
        path = _wans(t[cut:fb])
        out["wans"] = _wans(t[:cut]) or _wans(t)
        if path:
            out.update(preferred=path[0], balance=path[1:])
            out["fallback"] = next(iter(_wans(t[fb:])), None)
    else:
        fields = [k for k, ws in FIELD_WORDS.items() if _has(t, ws)]
        if fields:
            out["fields"] = fields
    return out


def _spec(s):
    """Phần cần gỡ đọc từ câu: {"kind", ...}; không rõ thì None"""
    full, bt = s["full"], _ban_text(s["raw"])
    ids = [int(a or b) for a, b in _ID_RE.findall(full)]
    if ids:
        return _by_id(s, ids[0]) if len(set(ids)) == 1 else {"kind": "ids", "ids": list(dict.fromkeys(ids))}
    hosts, segs = hosts_of(full), _segments(s)
    leave = any(k == "leave" for _, k, _ in s["marks"])
    if _BULK_RE.search(full) and not hosts and not segs and not _app(full):
        return {"kind": "bulk"}
    qos = _has(full, QOS_WORDS + PRIO_WORDS) or (hosts and _has(full, ["bao dam", "dam bao", "cam ket"]))
    away = any(k == "avoid" for _, k, _ in s["marks"])
    block = not away and _has(bt, ["chan", "cam", "cach ly", "co lap", "ngan", "block", "blocking", "unblock", "acl", "khoa"]) and not (
        qos and _has(full, ["cam ket"]) and not _has(bt, ["chan"]))
    if leave and hosts and segs and not qos and not block:
        return {"kind": "member", "hosts": hosts, "segs": [list(x) for x in segs]}
    if block and not qos:
        refs = _side_refs(s)
        if not segs and any(not HOST_ID_RE.match(r) for r in refs) and len(hosts) < 2:
            return {"kind": "allow", "deny": True, "refs": refs, "site": sdwan_scope(full)[0], "service": service_of(full)}
        out = {"kind": "block", "hosts": hosts} if hosts or not segs else {"kind": "acl", "segs": [list(x) for x in segs]}
        return {**out, "service": service_of(full), "directed": bool(_DIRECTED_RE.search(full))}
    if qos and not block:
        fields = [k for k, ws in FIELD_WORDS.items() if _has(full, ws)]
        if fields == ["rate"] and not hosts and segs:
            return None
        rate, low = qos_rates(full)
        return {"kind": "qos", "hosts": hosts, "fields": fields, "rate": rate, "min": low}
    app, wans = _app(full), _wans(full)
    if _has(full, ROUTE_STRONG) or (len(segs) >= 2 and _has(full, ["lien lac", "ket noi", "thong", "qua lai", "giao tiep"])):
        return {"kind": "route", "segs": [list(x) for x in segs]}
    if _has(full, ["cho phep", "allow", "permit", "allowing", "quyen"]) or re.search(rf"{_B}cho\s+\S.*{_B}{_ACCESS}{_E}", full):
        refs = _side_refs(s)
        if segs and len(refs) < 2:
            return {"kind": "route", "segs": [list(x) for x in segs], "loose": True}
        site, _ = sdwan_scope(full)
        return {"kind": "allow", "refs": refs, "site": site, "service": service_of(full)}
    if segs and not hosts and not (app and wans):
        if len(segs) > 1:
            return {"kind": "segs", "segs": [list(x) for x in segs]}
        k, v = segs[0]
        return {"kind": "lan", "name": v} if k == "lan" else {"kind": "vlan", "vlan": v}
    if segs and hosts:
        return {"kind": "vlan" if segs[0][0] == "vlan" else "lan", "vlan" if segs[0][0] == "vlan" else "name": segs[0][1],
                "hosts": hosts}
    named = next((m.group(1) for m in _VLAN_NAME_RE.finditer(s["raw"]) if plain(m.group(1)) not in _VLAN_NOT_NAME), None)
    if named and not app:
        return {"kind": "vlan", "name": named, **({"hosts": hosts} if hosts else {})}
    if app or wans or _has(full, SDWAN_WORDS + ["chinh sach", "duong du phong"]):
        site, peer = sdwan_scope(full)
        out = {"kind": "sdwan", "app": app, "site": site, "peer": peer, "every": _has(full, ANY_BRANCH_WORDS)}
        if wans and (away or leave or _has(full, FALLBACK_WORDS + ["khoi"]) or not app):
            out.update(kind="avoid", wans=_avoided(s, wans))
        elif _has(full, FALLBACK_WORDS):
            out["kind"] = "fallback"
        return out
    if hosts:
        return {"kind": "host", "hosts": hosts}
    return None


def _avoided(s, wans):
    """Các đường WAN bị bỏ: nhắc sau chữ phủ định trong cùng vế; không thấy thì mọi đường câu nhắc tới"""
    out = []
    for a, b, marked, _ in _clauses(s):
        pos = min((p for p, *_ in s["marks"] if a <= p < b), default=None)
        if marked and pos is not None:
            cut = min([p for p in positions(s["t"][pos:b], ["khoi"])] or [b - pos])
            out += _wans(s["t"][pos:pos + cut]) or _wans(s["t"][pos:b])
    return list(dict.fromkeys(out)) or wans


def block_reading(text):
    """Cách hiểu "chặn" của câu không được / đừng cho, đọc bằng quy tắc: [("block" | "acl", params)] hoặc []"""
    raw = unicodedata.normalize("NFC", text)
    for said in (text, "Chặn " + _FORBID_RE.sub(" ", raw, count=1)):
        try:
            type_, params = parse(said)
        except IntentError:
            continue
        if type_ in ("block", "acl"):
            return [(type_, params)]
    return []


def read(text):
    """Đọc ý gỡ bỏ / phủ định của câu: None (câu thường), ban (không cho = chặn), remove, keep, unsure hoặc mixed"""
    s = _scan(text)
    if not hosts_of(s["full"]) and not any(k == "rm" for _, k, _ in s["marks"]):
        s["marks"] = [m for m in s["marks"] if m[1] != "leave"]
    kinds = {k for _, k, _ in s["marks"]}
    if ("rm" in kinds or _ID_RE.search(s["full"])) and _PAUSE_RE.search(s["t"]):
        return {"kind": "unsure", "message": PAUSE, "spec": None}
    if not kinds:
        return {"kind": "ban"} if s["banned"] else None
    others = [c for c in _clauses(s) if c[3]]
    drop = kinds & {"rm", "need", "unact", "leave"}
    if others and (drop or kinds & {"keep", "ban", "prohibit"}):
        parts = _parts(s)
        bans = sum(1 for _, k, _ in s["marks"] if k == "ban") if kinds == {"ban"} else 0
        return {"kind": "mixed", "parts": parts if len(parts) > 1 else [], "bans": bans,
                "message": "Câu này vừa có việc gỡ bỏ / phủ định vừa có việc cấu hình khác. Mỗi lần chỉ nhập một việc."}
    if "keep" in kinds and not drop - {"leave"}:
        return {"kind": "keep", "message": "Câu này yêu cầu giữ nguyên (không gỡ), nên không có gì thay đổi trên mạng."}
    if drop:
        if "ban" in kinds or "prohibit" in kinds:
            return {"kind": "unsure", "message": "Câu này vừa có ý gỡ bỏ vừa có ý cấm nên chưa rõ cần làm gì. Hãy viết từng việc một."}
        spec = _spec(s)
        if spec is None:
            return {"kind": "unsure", "message": 'Câu này có ý gỡ bỏ nhưng chưa rõ gỡ phần nào. Ghi rõ intent cần gỡ, ví dụ "Xóa VLAN 210", '
                                                 '"Bỏ chặn h1 với h3", "Gỡ h31 khỏi LAN DuAn" hoặc "Xóa intent #135".'}
        soft = not any(hard for _, k, hard in s["marks"] if k in drop)
        return {"kind": "remove", "spec": spec, "soft": soft}
    if "avoid" in kinds:
        if not _app(s["full"]) and _side_refs(s) and _wans(s["full"]) == ["internet"]:
            return {"kind": "unsure", "message": NO_INTERNET}
        spec = _spec(s)
        if spec and spec.get("kind") == "avoid":
            return {"kind": "remove", "spec": spec, "soft": True}
        return {"kind": "unsure", "message": "Câu này nói KHÔNG đi một đường WAN nhưng chưa rõ áp cho ứng dụng nào. Hãy viết rõ đường muốn "
                                             'dùng, ví dụ "Thoại tại CN3 đi MPLS, dự phòng Internet".'}
    if "nocreate" in kinds:
        return {"kind": "keep", "message": "Câu này yêu cầu KHÔNG làm việc đó, nên không có gì thay đổi trên mạng."}
    if "other" in kinds:
        return {"kind": "unsure", "message": "Câu này có ý phủ định nên hệ thống không tự đoán. Hãy viết lại chỉ phần muốn làm, bỏ phần "
                                             "\"không ...\"."}
    again = any(hard for _, k, hard in s["marks"] if k in ("ban", "prohibit"))
    was = _allow_spec(s) if again else None
    if kinds == {"ban"}:
        return {"kind": "ban", **({"spec": was} if was else {})}
    return {"kind": "unsure", "options": block_reading(text), "spec": was,
            "message": "Câu này có thể là yêu cầu chặn, cũng có thể chỉ báo là đang không truy cập được."}


def split(text):
    """Các việc trong một câu, mỗi việc một câu con"""
    return _parts(_scan(text))


def one_by_one(parts):
    """Có câu con nào là gỡ bỏ / phủ định không: có thì phải nhập từng việc, không đưa cho LLM phân rã"""
    return any((read(p) or {"kind": "ban"})["kind"] != "ban" for p in parts)


def guarded(text):
    """Câu có ý gỡ bỏ / phủ định (trừ "không cho"): không điền vào câu hỏi đang dở, không đưa cho LLM phân rã"""
    rd = read(text)
    return bool(rd) and rd["kind"] != "ban" and not rd.get("bans")


def _allow_spec(s):
    """Câu "không cho ... nữa": phần cho phép / định tuyến đang có mà câu có thể muốn gỡ"""
    segs, refs = _segments(s), _side_refs(s)
    if len(segs) >= 2:
        return {"kind": "route", "segs": [list(x) for x in segs[:2]]}
    if len(refs) == 2:
        return {"kind": "allow", "refs": refs, "site": sdwan_scope(s["full"])[0], "service": service_of(s["full"])}
    return None


def info():
    """Thông tin bộ hiểu câu của câu gỡ bỏ"""
    return {"parser": "rule", "label": LABEL, "confidence": None, "note": NOTE}


def request(rd):
    """Kết quả read() của câu gỡ bỏ -> (type, params, info) khi đủ rõ; chưa đủ rõ thì raise Unsure"""
    kind = rd["kind"]
    if kind == "remove":
        spec = rd["spec"]
        if spec.get("kind") == "lan" and not spec.get("hosts") and not rd["soft"]:
            return "lan_delete", {"name": spec["name"]}, info()
        return "remove", {**spec, **({"soft": True} if rd["soft"] else {})}, info()
    raise Unsure(rd["message"] + (" Chọn cách hiểu đúng ý bạn, hoặc viết lại câu rõ hơn." if rd.get("options") else ""),
                 rd.get("options") or [], rd.get("spec"), rd.get("parts") or [])


def _key(kind, value, intents):
    """Khóa so khớp một phân đoạn: VLAN của một LAN tạo bằng intent được tính là LAN đó"""
    if kind == "vlan":
        lan = next((i for i in intents if i["type"] == "lan" and i["params"]["vlan_id"] == value), None)
        return ("lan", lan["params"]["name"].casefold()) if lan else ("vlan", value)
    return "lan", str(value).casefold()


def _seg_text(seg):
    """Tên hiển thị một phân đoạn: "LAN KeToan", "VLAN 20" """
    return f"LAN {seg[1]}" if seg[0] == "lan" else f"VLAN {seg[1]}"


def _and(items):
    """Nối danh sách bằng dấu phẩy và chữ "và" """
    items = [str(x) for x in items]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " và " + items[-1]


def _apply(intent, change):
    """Tham số mới của intent sau khi gỡ phần change; None khi gỡ cả intent"""
    p = {k: (dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v) for k, v in intent["params"].items()}
    if change.get("hosts"):
        p["hosts"] = [h for h in p.get("hosts") or [] if h not in change["hosts"]]
        if not p["hosts"] and not p.get("new_hosts"):
            return None
        return pin_addresses(p, intent["params"]) if intent["type"] == "lan" else p
    if change.get("fields"):
        for k in change["fields"]:
            p[k] = None
        return p if any(p.get(k) for k in FIELD_TEXT) else None
    if change.get("segs"):
        gone = {(k, str(v).casefold()) for k, v in change["segs"]}
        p["lans"] = [n for n in p.get("lans") or [] if ("lan", n.casefold()) not in gone]
        p["vlans"] = [v for v in p.get("vlans") or [] if ("vlan", str(v)) not in gone]
        return p if len(p["lans"]) + len(p["vlans"]) >= 2 else None
    if change.get("wans"):
        p.update(preferred=change["preferred"], balance=list(change.get("balance") or []), fallback=change.get("fallback"))
        return p
    return None


def option(intent, change, intents=()):
    """Một cách gỡ để người dùng chọn: câu chuẩn, tóm tắt intent bị xóa hoặc sau khi sửa"""
    params = {"id": intent["id"], **change}
    new = _apply(intent, change)
    if new is None:
        head = f"Xóa intent #{intent['id']}: {summarize(intent['type'], intent['params'])}"
    else:
        head = f"Sửa intent #{intent['id']} thành: {summarize(intent['type'], new)}"
    return {"type": "remove", "type_label": "Gỡ bỏ", "params": params, "summary": head, "text": canonical(params), "source": "Quy tắc"}


def canonical(p):
    """Câu chuẩn của một yêu cầu gỡ bỏ — read() đọc lại ra đúng params"""
    p = p or {}
    if not p.get("id"):
        what = {"block": "chặn", "acl": "chặn", "qos": "QoS", "route": "định tuyến", "allow": "chặn" if p.get("deny") else "cho phép",
                "sdwan": "chính sách SD-WAN",
                "vlan": f"VLAN {p.get('vlan') or p.get('name') or ''}".strip(), "lan": f"LAN {p.get('name') or ''}".strip()}
        return "Gỡ bỏ " + what.get(p.get("kind"), "intent")
    ref = f"intent #{p['id']}"
    if p.get("hosts"):
        return f"Gỡ {', '.join(p['hosts'])} khỏi {ref}"
    if p.get("fields"):
        return f"Bỏ {_and(FIELD_TEXT[k] for k in p['fields'])} khỏi {ref}"
    if p.get("segs"):
        return f"Gỡ {_and(_seg_text(x) for x in p['segs'])} khỏi {ref}"
    if p.get("wans"):
        s = f"Bỏ {_and(WAN_LABELS[w] for w in p['wans'])} khỏi {ref}"
        group = [p["preferred"], *(p.get("balance") or [])] if p.get("preferred") else []
        s += (f", chia tải {_and(WAN_LABELS[w] for w in group)}" if len(group) > 1 else f", đi {WAN_LABELS[group[0]]}" if group else "")
        return s + (f", dự phòng {WAN_LABELS[p['fallback']]}" if p.get("fallback") else "")
    return f"Xóa {ref}"


def clean(params):
    """Tham số gỡ bỏ gửi lên từ trình duyệt -> kiểm khuôn (chỉ nhận dạng đã chỉ rõ số intent)"""
    bad = IntentError("Dữ liệu gỡ bỏ gửi lên không hợp lệ.")
    if type(params.get("id")) is not int or params["id"] < 1:
        raise bad
    out = {"id": params["id"]}
    hosts, fields, segs, wans = (params.get(k) or [] for k in ("hosts", "fields", "segs", "wans"))
    if not all(isinstance(x, list) for x in (hosts, fields, segs, wans)) or sum(bool(x) for x in (hosts, fields, segs, wans)) > 1:
        raise bad
    if hosts:
        if not all(isinstance(h, str) and HOST_ID_RE.match(h) for h in hosts):
            raise bad
        out["hosts"] = hosts
    if fields:
        if not all(k in FIELD_TEXT for k in fields):
            raise bad
        out["fields"] = fields
    if segs:
        if not all(isinstance(x, list) and len(x) == 2 and x[0] in ("lan", "vlan") and isinstance(x[1], (str, int)) for x in segs):
            raise bad
        out["segs"] = segs
    if wans:
        balance, fallback = params.get("balance") or [], params.get("fallback")
        if not isinstance(balance, list) or not all(w in PREFERENCE for w in [*wans, params.get("preferred"), *balance]) \
                or (fallback is not None and fallback not in PREFERENCE):
            raise bad
        out.update(wans=wans, preferred=params["preferred"], balance=balance, fallback=fallback)
    return out


def _none(message):
    """Không có gì khớp để gỡ -> hỏi lại, nói rõ là không tạo gì mới"""
    return Unsure(f"{message} Không có gì để gỡ nên mạng giữ nguyên.")


def _pick(message, items, intents):
    """Nhiều cách gỡ có thể đúng -> hỏi người dùng chọn"""
    return Unsure(f"{message} Chọn đúng phần cần gỡ.", [option(i, ch, intents) for i, ch in items][:MAX_OPTIONS])


def _check_change(it, change):
    """Phần cần gỡ có thật trong intent không; sai thì raise Unsure"""
    p, ref = it["params"], f"Intent #{it['id']} ({summarize(it['type'], it['params'])})"
    if change.get("hosts"):
        have = p.get("hosts") if it["type"] in ("vlan", "lan", "qos") else []
        inside = [h for h in change["hosts"] if h in (have or [])]
        if not inside:
            raise _none(f"{ref} không có {_and(change['hosts'])}.")
        return {**change, "hosts": inside}
    if change.get("fields"):
        inside = [k for k in change["fields"] if it["type"] == "qos" and p.get(k)]
        if not inside:
            raise _none(f"{ref} không có {_and(FIELD_TEXT[k] for k in change['fields'])}.")
        return {**change, "fields": inside}
    if change.get("segs"):
        have = {("lan", n.casefold()) for n in p.get("lans") or []} | {("vlan", str(v)) for v in p.get("vlans") or []}
        if it["type"] != "route" or not all((k, str(v).casefold()) in have for k, v in change["segs"]):
            raise _none(f"{ref} không có {_and(_seg_text(x) for x in change['segs'])}.")
    if change.get("wans"):
        if it["type"] != "sdwan" or not change.get("preferred"):
            raise Unsure(f"{ref}: cần nói rõ đường còn lại để dùng, ví dụ \"Bỏ LTE khỏi intent #{it['id']}, đi MPLS, dự phòng Internet\".")
        if set(change["wans"]) & {change["preferred"], change.get("fallback"), *(change.get("balance") or [])}:
            raise Unsure(f"{ref}: đường cần bỏ lại nằm trong đường muốn dùng.")
    return change


def _find_id(p, intents, topo):
    """Câu nói thẳng số intent"""
    it = next((i for i in intents if i["id"] == p["id"]), None)
    if not it:
        raise _none(f"Mạng này không có intent #{p['id']}.")
    change = _check_change(it, {k: v for k, v in p.items() if k not in ("id", "soft", "kind")})
    return it, change


def _segment_intent(seg, intents, topo, name=None):
    """Intent tạo ra LAN / VLAN câu nhắc tới; không có thì raise Unsure kèm lý do (VLAN dựng sẵn, chưa có intent)"""
    if seg[0] == "lan":
        it = next((i for i in intents if i["type"] == "lan" and i["params"]["name"].casefold() == str(seg[1]).casefold()), None)
        it = it or next((i for i in intents if i["type"] == "vlan" and (i["params"].get("name") or "").casefold() == str(seg[1]).casefold()), None)
        if not it:
            raise _none(f"Không có intent nào tạo LAN {seg[1]}.")
        return it
    it = next((i for i in intents if i["type"] in ("vlan", "lan") and i["params"]["vlan_id"] == seg[1]), None)
    if it:
        return it
    if str(seg[1]) in ((topo or {}).get("day0") or {}):
        raise _none(f"VLAN {seg[1]} ({fixed.vlan_label(seg[1], topo)}) {fixed.OWNED}, nên không xóa được và không rút máy ra được.")
    raise _none(f"Không có intent nào tạo VLAN {seg[1]}.")


def _find_member(p, intents, topo):
    """Rút máy khỏi một LAN / VLAN"""
    if len(p["segs"]) != 1:
        raise Unsure("Câu này nhắc nhiều LAN / VLAN. Hãy nhập từng việc: rút máy khỏi LAN / VLAN cũ, rồi đưa vào LAN / VLAN mới.")
    it = _segment_intent(p["segs"][0], intents, topo)
    where, have = _seg_text(p["segs"][0]), it["params"]["hosts"]
    inside = [h for h in p["hosts"] if h in have]
    if not inside:
        made = [h for h in p["hosts"] if it["type"] == "lan" and h in lan_new_hosts(it["params"])]
        if made:
            raise Unsure(f"{_and(made)} là máy do intent #{it['id']} tạo ra. Muốn bớt thì sửa số host mới của intent đó ở trang Intent.")
        raise _none(f"{_and(p['hosts'])} không nằm trong {where} (intent #{it['id']} đang có: {', '.join(have) or 'chưa có máy nào'}).")
    if len(inside) == len(have) and not it["params"].get("new_hosts"):
        raise _pick(f"{_and(inside)} là toàn bộ máy của {where}; gỡ ra thì {where} không còn máy nào.", [(it, {})], intents)
    if len(inside) < len(p["hosts"]):
        rest = [h for h in p["hosts"] if h not in inside]
        raise _pick(f"{_and(rest)} không nằm trong {where}.", [(it, {"hosts": inside})], intents)
    return it, {"hosts": inside}


def _find_block(p, intents, topo):
    """Bỏ chặn giữa hai máy"""
    hosts = p["hosts"]
    items = [i for i in intents if i["type"] == "block"]
    if not hosts:
        hits = items + [i for i in intents if i["type"] == "acl"]
        if not hits:
            raise _none("Mạng chưa có intent chặn nào.")
        raise _pick("Câu chưa nói bỏ chặn giữa máy / LAN / VLAN nào.", [(i, {}) for i in hits], intents)
    if len(hosts) == 1:
        hits = [i for i in items if hosts[0] in (i["params"]["src"], i["params"]["dst"])]
    else:
        hits = [i for i in items if {i["params"]["src"], i["params"]["dst"]} <= set(hosts)]
    if not hits:
        who = f"giữa {_and(hosts)}" if len(hosts) > 1 else f"liên quan {hosts[0]}"
        raise _none(f"Không có intent chặn nào {who}.")
    if len(hits) > 1 or len(hosts) > 2:
        raise _pick(f"Có {len(hits)} intent chặn khớp câu này.", [(i, {}) for i in hits], intents)
    if p.get("service"):
        raise _pick(f"Intent #{hits[0]['id']} chặn mọi liên lạc giữa hai máy, không tách riêng dịch vụ {p['service']}.", [(hits[0], {})], intents)
    return hits[0], {}


def _acl_sides(it, intents):
    """Khóa hai phía của intent ACL"""
    p = it["params"]
    return tuple(_key("lan", p[k], intents) if p.get(k) else _key("vlan", p.get(k + "_vlan"), intents) for k in ("src", "dst"))


def _find_acl(p, intents, topo):
    """Bỏ chặn giữa các LAN / VLAN"""
    want = [_key(k, v, intents) for k, v in p["segs"]]
    items = [i for i in intents if i["type"] == "acl"]
    hits = [i for i in items if set(want) <= set(_acl_sides(i, intents))]
    who = _and(_seg_text(x) for x in p["segs"])
    if not hits:
        raise _none(f"Không có intent chặn nào {'giữa' if len(want) > 1 else 'của'} {who}.")
    exact = [i for i in hits if _acl_sides(i, intents) == tuple(want[:2])] if p.get("directed") and len(want) == 2 else hits
    exact = [i for i in exact if not p.get("service") or i["params"].get("service") == p["service"]]
    if len(exact) == 1 and (len(hits) == 1 or p.get("directed")):
        return exact[0], {}
    why = "Có nhiều intent chặn khớp câu này." if len(hits) > 1 else f"Intent #{hits[0]['id']} khác chiều hoặc khác dịch vụ câu nói tới."
    raise _pick(why, [(i, {}) for i in hits], intents)


def _find_vlan(p, intents, topo):
    """Xóa một VLAN, hoặc rút máy khỏi VLAN khi câu nói cả hai"""
    if p.get("name") and p.get("vlan") is None:
        it = next((i for i in intents if i["type"] == "vlan" and (i["params"].get("name") or "").casefold() == p["name"].casefold()), None)
        if not it:
            raise _none(f"Không có intent nào tạo VLAN tên {p['name']}.")
    else:
        it = _segment_intent(("vlan", p["vlan"]), intents, topo)
    if it["type"] == "lan":
        raise _pick(f"VLAN {it['params']['vlan_id']} thuộc LAN {it['params']['name']}.", [(it, {})], intents)
    if p.get("hosts") and set(p["hosts"]) != set(it["params"]["hosts"]):
        inside = [h for h in p["hosts"] if h in it["params"]["hosts"]]
        if not inside:
            raise _none(f"{_and(p['hosts'])} không nằm trong VLAN {it['params']['vlan_id']}.")
        raise _pick("Câu chưa rõ là rút máy khỏi VLAN hay xóa cả VLAN.", [(it, {"hosts": inside}), (it, {})], intents)
    return it, {}


def _find_lan(p, intents, topo):
    """Câu nhắc cả máy lẫn LAN, hoặc câu xóa LAN chưa chắc"""
    it = _segment_intent(("lan", p["name"]), intents, topo)
    if not p.get("hosts"):
        return it, {}
    inside = [h for h in p["hosts"] if h in it["params"]["hosts"]]
    if not inside:
        raise _none(f"{_and(p['hosts'])} không nằm trong LAN {it['params']['name']}.")
    raise _pick("Câu chưa rõ là rút máy khỏi LAN hay xóa cả LAN.", [(it, {"hosts": inside}), (it, {})], intents)


def _find_segs(p, intents, topo):
    """Câu xóa nhiều LAN / VLAN một lúc"""
    hits = []
    for seg in p["segs"]:
        try:
            hits.append((_segment_intent(seg, intents, topo), {}))
        except Unsure:
            continue
    if not hits:
        raise _none(f"Không có intent nào tạo {_and(_seg_text(x) for x in p['segs'])}.")
    raise _pick("Mỗi lần chỉ gỡ một intent.", hits, intents)


def _qos_value(p):
    """Mức băng thông của intent QoS dạng chữ"""
    return ", ".join(x for x in (f"tối đa {p['rate']:g} Mbps" if p.get("rate") else "", f"bảo đảm {p['min']:g} Mbps" if p.get("min") else "",
                                 PRIORITY_LABELS.get(p.get("priority"), "")) if x)


def _find_qos(p, intents, topo):
    """Bỏ giới hạn / bảo đảm / ưu tiên của máy"""
    hosts, fields = p["hosts"], p["fields"]
    items = [i for i in intents if i["type"] == "qos" and (not fields or any(i["params"].get(k) for k in fields))]
    what = _and(FIELD_TEXT[k] for k in fields) if fields else "QoS"
    if not hosts:
        if not items:
            raise _none(f"Mạng chưa có intent {what} nào.")
        raise _pick(f"Câu chưa nói bỏ {what} của máy nào.", [(i, {}) for i in items], intents)
    hits = [i for i in items if set(hosts) & set(i["params"]["hosts"])]
    if not hits:
        raise _none(f"Không có intent {what} nào cho {_and(hosts)}.")
    if len(hits) > 1:
        raise _pick(f"Có {len(hits)} intent {what} khớp câu này.",
                    [(i, _qos_change(i, hosts, fields)) for i in hits], intents)
    it = hits[0]
    have = it["params"]
    inside = [h for h in hosts if h in have["hosts"]]
    said = [(k, p[k]) for k in ("rate", "min") if p.get(k)]
    wrong = [k for k, v in said if have.get(k) != v]
    if p.get("rate") and not p.get("min") and have.get("min") == p["rate"] and "min" in fields:
        wrong = []
    if wrong:
        raise _pick(f"Intent #{it['id']} đang đặt {_qos_value(have)} chứ không phải {_and(f'{v:g} Mbps' for _, v in said)}.",
                    [(it, _qos_change(it, inside, fields))], intents)
    if len(inside) < len(hosts):
        raise _pick(f"Intent #{it['id']} chỉ áp cho {_and(have['hosts'])}.", [(it, _qos_change(it, inside, fields))], intents)
    keep_hosts = [h for h in have["hosts"] if h not in inside]
    keep_fields = [k for k in FIELD_TEXT if have.get(k) and fields and k not in fields]
    if keep_hosts and keep_fields:
        raise _pick(f"Intent #{it['id']} áp cho {_and(have['hosts'])} và còn {_and(FIELD_TEXT[k] for k in keep_fields)}, không tách riêng được.",
                    [(it, {"hosts": inside}), (it, {"fields": [k for k in fields if have.get(k)]})], intents)
    return it, _qos_change(it, inside, fields)


def _qos_change(it, hosts, fields):
    """Phần cần gỡ của một intent QoS: máy, trường, hoặc cả intent"""
    have = it["params"]
    inside = [h for h in hosts if h in have["hosts"]]
    keep = [k for k in FIELD_TEXT if have.get(k) and fields and k not in fields]
    if len(inside) < len(have["hosts"]):
        return {"hosts": inside}
    return {"fields": [k for k in fields if have.get(k)]} if keep else {}


def _find_route(p, intents, topo):
    """Bỏ định tuyến giữa các LAN / VLAN"""
    want = {_key(k, v, intents) for k, v in p["segs"]}
    items = [i for i in intents if i["type"] == "route"]
    sides = lambda i: {_key("lan", n, intents) for n in i["params"]["lans"]} | {_key("vlan", v, intents) for v in i["params"].get("vlans") or []}  # noqa: E731
    who = _and(_seg_text(x) for x in p["segs"]) if p["segs"] else ""
    if not want:
        if not items:
            raise _none("Mạng chưa có intent định tuyến nào.")
        raise _pick("Câu chưa nói bỏ định tuyến giữa những LAN / VLAN nào.", [(i, {}) for i in items], intents)
    hits = [i for i in items if want <= sides(i)]
    if not hits:
        raise _none(f"Không có intent định tuyến nào {'giữa' if len(want) > 1 else 'của'} {who}.")
    if len(hits) > 1:
        raise _pick(f"Có {len(hits)} intent định tuyến khớp câu này.", [(i, {}) for i in hits], intents)
    it = hits[0]
    if p.get("loose"):
        raise _pick(f"{who} đang nằm trong intent định tuyến #{it['id']}.", [(it, {})], intents)
    if len(sides(it)) == 2 or len(want) == len(sides(it)):
        return it, {}
    named = [x for x in [("lan", n) for n in it["params"]["lans"]] + [("vlan", v) for v in it["params"].get("vlans") or []]
             if _key(*x, intents) in want]
    if len(want) == 1:
        return it, {"segs": [list(named[0])]}
    raise _pick(f"Intent #{it['id']} định tuyến giữa nhiều hơn hai LAN / VLAN.", [(it, {"segs": [list(x)]}) for x in named] + [(it, {})], intents)


def _find_allow(p, intents, topo):
    """Bỏ một intent cho phép (hoặc intent chặn giữa phòng ban / vùng khi câu nói bỏ chặn)"""
    deny = bool(p.get("deny"))
    items = [i for i in intents if i["type"] == "allow" and bool(i["params"].get("deny")) == deny]
    what = "chặn" if deny else "cho phép"
    refs = p["refs"]
    if len(refs) < 2:
        hits = [i for i in items if not refs or refs[0] in (i["params"]["src"], i["params"]["dst"])]
        if not hits:
            raise _none(f"Không có intent {what} nào khớp câu này.")
        raise _pick("Câu chưa nói đủ nguồn và đích.", [(i, {}) for i in hits], intents)
    a, b = refs[:2]
    who = f"{allow_side(a)} → {allow_side(b)}"
    near = [i for i in items if {i["params"]["src"], i["params"]["dst"]} == {a, b}]
    if not near:
        if HOST_ID_RE.match(a) and HOST_ID_RE.match(b):
            raise Unsure(f"Không có intent cho phép {who} để gỡ. Nếu ý bạn là cấm thì chọn cách hiểu dưới đây.",
                         [("block", {"src": a, "dst": b})])
        raise _none(f"Không có intent {what} {who}. Quyền giữa hai vùng này do chính sách tường lửa dựng sẵn quyết định.")
    exact = [i for i in near if (i["params"]["src"], i["params"]["dst"]) == (a, b)
             and (not p.get("service") or i["params"].get("service") == p["service"])
             and (not p.get("site") or i["params"].get("site") == p["site"])]
    if len(exact) == 1 and len(refs) == 2:
        return exact[0], {}
    raise _pick(f"Các intent {what} giữa {allow_side(a)} và {allow_side(b)} không khớp hẳn câu này.", [(i, {}) for i in exact or near], intents)


def _policies(p, intents, topo):
    """Các chính sách SD-WAN câu nói tới: (khớp đúng phạm vi, khớp ứng dụng nhưng phạm vi khác)"""
    items = [i for i in intents if i["type"] == "sdwan" and (not p.get("app") or i["params"]["app"] == p["app"])]
    hub = ((topo or {}).get("sdwan") or {}).get("hub")
    site, peer = p.get("site"), p.get("peer")
    if peer and str(peer).upper() == str(hub or "").upper():
        peer = None
    scoped = bool(site or peer or p.get("every"))
    exact = [i for i in items if (i["params"].get("site"), i["params"].get("peer")) == (site, peer)] if scoped else items
    return exact, [i for i in items if i not in exact and (not site or i["params"].get("site") in (None, site))]


def _find_sdwan(p, intents, topo):
    """Xóa một chính sách chọn đường WAN"""
    exact, near = _policies(p, intents, topo)
    what = (f"{sdwan.app_label(p['app'])} " if p.get("app") else "") + (f"tại {p['site']}" if p.get("site") else "")
    if len(exact) == 1 and (p.get("app") or p.get("site")):
        return exact[0], {}
    hits = exact or near
    if not hits:
        raise _none(f"Không có chính sách SD-WAN nào {('cho ' + what).strip() if what.strip() else 'trên mạng này'}.".replace("  ", " "))
    why = f"Có {len(hits)} chính sách SD-WAN khớp câu này." if len(hits) > 1 else f"Chính sách gần nhất là intent #{hits[0]['id']}, phạm vi khác câu nói tới."
    raise _pick(why, [(i, {}) for i in hits], intents)


def _find_fallback(p, intents, topo):
    """Câu bỏ đường dự phòng mà không nói đường nào: không xóa cả chính sách, hỏi lại kèm cách bỏ đường dự phòng đang ghi"""
    exact, near = _policies(p, intents, topo)
    hits = exact or near
    if not hits:
        raise _none(f"Không có chính sách SD-WAN nào khớp câu này{(' cho ' + sdwan.app_label(p['app'])) if p.get('app') else ''}.")
    named = [i for i in hits if i["params"].get("fallback")]
    if not named:
        raise Unsure(f"Intent #{hits[0]['id']} ({sdwan.summarize(hits[0]['params'])}) không ghi đường dự phòng riêng, hệ thống tự chọn khi cần. Không cần đổi gì.")
    raise Unsure("Bỏ đường dự phòng đang ghi thì hệ thống tự chọn đường khác khi đường chính không đạt; chính sách vẫn giữ. Chọn đúng phần cần sửa.",
                 [option(i, {"wans": [i["params"]["fallback"]], "preferred": i["params"]["preferred"], "balance": list(i["params"].get("balance") or []),
                             "fallback": None}, intents) for i in named][:MAX_OPTIONS])


def _paths_without(params, wans, model):
    """Các cách đặt đường cho chính sách để không dùng wans: [{preferred, balance, fallback}]; không còn đường dự phòng nào khác thì rỗng"""
    common = sdwan.common_wans(model, params["site"], params.get("peer")) if model and params.get("site") else list(PREFERENCE)
    left = [w for w in common if w not in wans]
    group = [w for w in sdwan.members(params) if w not in wans]
    if group:
        fallback = params["fallback"] if params.get("fallback") in left else next((w for w in left if w not in group), None)
        return [{"preferred": group[0], "balance": group[1:], "fallback": fallback}] if fallback else []
    return [{"preferred": w, "balance": [], "fallback": next(x for x in left if x != w)} for w in left] if len(left) > 1 else []


def _avoid_option(it, change, intents, model):
    """Một cách sửa chính sách để thôi dùng một đường WAN, nói rõ nơi nào sẽ không còn đường dự phòng"""
    o, new = option(it, change, intents), _apply(it, change)
    lone = {k: w for k, w in sdwan.lone_links(new, model).items() if k not in sdwan.lone_links(it["params"], model)}
    return {**o, "summary": f"{o['summary']} (lưu ý: {sdwan.lone_text(lone, model['hub'])}, không có dự phòng)"} if lone else o


def _find_avoid(p, intents, topo):
    """Câu "không đi LTE", "bỏ Internet khỏi chính sách ERP": luôn hỏi lại, kèm cách sửa chính sách đang có"""
    exact, near = _policies(p, intents, topo)
    names = _and(WAN_LABELS[w] for w in p["wans"])
    app = sdwan.app_label(p["app"]) if p.get("app") else "Ứng dụng này"
    limit = f"Chính sách SD-WAN chỉ đặt thứ tự đường, không cấm hẳn: khi các đường còn lại đều hỏng, hệ thống vẫn có thể dùng {names}."
    model, items, done, stuck = (topo or {}).get("sdwan"), [], [], []
    for it in exact or near:
        q = it["params"]
        if not set(sdwan.members(q)) & set(p["wans"]) and q.get("fallback") and q["fallback"] not in p["wans"]:
            done.append(it)
            continue
        ways = _paths_without(q, p["wans"], model)
        items += [(it, {"wans": list(p["wans"]), **w}) for w in ways]
        if not ways:
            stuck.append(it)
    if items:
        now = "; ".join(f"#{i['id']} {sdwan.summarize(i['params'])}" for i in {x["id"]: x for x, _ in items}.values())
        raise Unsure(f"Câu này nói KHÔNG đi {names} nhưng không nói rõ đi đường nào. Chính sách đang có: {now}. {limit} "
                     "Chọn cách sửa chính sách, hoặc viết rõ đường muốn dùng.", [_avoid_option(i, ch, intents, model) for i, ch in items][:MAX_OPTIONS])
    if done:
        raise Unsure(f"{_and('Intent #' + str(i['id']) for i in done)} ({sdwan.summarize(done[0]['params'])}) đã không dùng {names}. {limit} "
                     "Không cần đổi gì.")
    if stuck:
        raise Unsure(f"Intent #{stuck[0]['id']} ({sdwan.summarize(stuck[0]['params'])}) không còn đường nào khác {names} để làm dự phòng. {limit}")
    raise Unsure(f"{app} chưa có chính sách SD-WAN nào khớp câu này nên không có gì để sửa. Hãy viết rõ đường muốn dùng, ví dụ "
                 f"\"{app if p.get('app') else 'Thoại'} tại {p.get('site') or 'mọi chi nhánh'} đi "
                 f"{WAN_LABELS[next(w for w in PREFERENCE if w not in p['wans'])]}\". {limit}" if len(p["wans"]) < len(PREFERENCE) else limit)


def _find_ids(p, intents, topo):
    """Câu nhắc nhiều số intent"""
    hits = [(i, {}) for i in intents if i["id"] in p["ids"]]
    if not hits:
        raise _none(f"Mạng này không có intent {_and('#' + str(n) for n in p['ids'])}.")
    raise _pick("Mỗi lần chỉ gỡ một intent.", hits, intents)


def _find_host(p, intents, topo):
    """Câu chỉ nói gỡ một máy: liệt kê các intent có máy đó"""
    hits = []
    for i in intents:
        q = i["params"]
        if i["type"] in ("vlan", "lan", "qos") and set(p["hosts"]) & set(q["hosts"]):
            inside = [h for h in p["hosts"] if h in q["hosts"]]
            hits.append((i, {"hosts": inside} if len(inside) < len(q["hosts"]) or q.get("new_hosts") else {}))
        elif i["type"] in ("block", "allow") and set(p["hosts"]) & {q["src"], q["dst"]}:
            hits.append((i, {}))
    if not hits:
        raise _none(f"Không có intent nào nhắc tới {_and(p['hosts'])}.")
    raise _pick(f"Câu chưa nói gỡ {_and(p['hosts'])} khỏi đâu.", hits, intents)


def _find_bulk(p, intents, topo):
    """Câu xóa hàng loạt: không làm bằng một câu"""
    raise Unsure("Không xóa hàng loạt bằng một câu. Xóa từng intent ở trang Intent, hoặc quay lại một phiên bản cũ ở trang Phiên bản cấu hình.")


FINDERS = {"member": _find_member, "block": _find_block, "acl": _find_acl, "vlan": _find_vlan, "lan": _find_lan, "segs": _find_segs,
           "qos": _find_qos, "route": _find_route, "allow": _find_allow, "sdwan": _find_sdwan, "avoid": _find_avoid, "fallback": _find_fallback, "ids": _find_ids,
           "host": _find_host, "bulk": _find_bulk}


def find(p, intents, topo=None):
    """Yêu cầu gỡ -> (intent, phần cần gỡ) khi chỉ có đúng một cách hiểu; không chắc thì raise Unsure kèm các lựa chọn"""
    it, change = _find_id(p, intents, topo) if p.get("id") else FINDERS[p["kind"]](p, intents, topo)
    if p.get("soft"):
        raise _pick("Câu này có ý gỡ bỏ nhưng chưa nói chắc.", [(it, change)], intents)
    if not it["enabled"] and not p.get("id"):
        raise _pick(f"Intent #{it['id']} đang tắt nên hiện không có tác dụng trên mạng.", [(it, change)], intents)
    return it, change


def options_of(spec, intents, topo=None):
    """Các lựa chọn gỡ bỏ khớp spec (dùng kèm cách hiểu khác của câu): danh sách, có thể rỗng"""
    if not spec:
        return []
    try:
        it, change = find(spec, intents, topo)
        return [option(it, change, intents)]
    except Unsure as e:
        return [o for o in e.options if isinstance(o, dict)]


def _dependents(it, gone, left, intents):
    """Cảnh báo các intent định tuyến / chặn đang dùng LAN / VLAN này mà không còn áp dụng cho máy bị rút ra"""
    me, out = {_key("vlan", it["params"]["vlan_id"], intents)}, []
    if it["type"] == "lan":
        me.add(_key("lan", it["params"]["name"], intents))
    who, stay = ", ".join(gone), ", ".join(left)
    for x in intents:
        if not x.get("enabled", True) or x["type"] not in ("route", "acl"):
            continue
        q = x["params"]
        sides = [("lan", n) for n in q.get("lans") or []] + [("vlan", v) for v in q.get("vlans") or []] if x["type"] == "route" else _acl_refs(q)
        others = [s for s in sides if _key(*s, intents) not in me]
        if len(others) == len(sides):
            continue
        names = _and([_seg_text(s) for s in others])
        lost = (f"{who} không còn đường sang {names}, {stay} vẫn còn" if x["type"] == "route"
                else f"{who} không còn bị luật này chặn với {names}, {stay} vẫn bị chặn")
        out.append(f"Ảnh hưởng intent #{x['id']} ({summarize(x['type'], q)}): {lost}.")
    return out


def _acl_refs(q):
    """Hai phía của intent chặn giữa LAN / VLAN: [("lan", tên) | ("vlan", số)]"""
    return [("lan", q[k]) if q.get(k) else ("vlan", q[k + "_vlan"]) for k in ("src", "dst") if q.get(k) or q.get(k + "_vlan") is not None]


def effects(it, new, intents=()):
    """Cảnh báo điều gì đổi trên mạng khi gỡ cả intent (new = None) hoặc một phần"""
    p, out = it["params"], []
    if it["type"] == "lan" and new is None:
        gone = lan_new_hosts(p) + ([lan_switch(p)] if lan_switch(p) else [])
        if gone:
            out.append(f"Sẽ xóa khỏi mạng: {', '.join(gone)}.")
        if p["hosts"]:
            out.append(f"{', '.join(p['hosts'])} trở về IP ban đầu và LAN mặc định.")
    elif it["type"] in ("vlan", "lan"):
        gone = [h for h in p["hosts"] if new is None or h not in new["hosts"]]
        if gone:
            out.append(f"{', '.join(gone)} trở về {'IP và ' if it['type'] == 'lan' else ''}VLAN ban đầu của mạng.")
        if gone and new is not None:
            out += _dependents(it, gone, lan_members(new) if it["type"] == "lan" else new["hosts"], intents)
    if it["type"] == "block" and new is None:
        out.append(f"{p['src']} và {p['dst']} liên lạc lại được nếu tường lửa vùng cho phép.")
    if it["type"] == "acl" and new is None:
        out.append(f"Router thôi chặn {side(p, 'src')} → {side(p, 'dst')}; hai bên chỉ liên lạc được khi đã có định tuyến giữa chúng.")
    if it["type"] == "allow" and new is None:
        out.append("Quyền truy cập trở về chính sách tường lửa dựng sẵn.")
    if it["type"] == "sdwan" and new is None:
        out.append(f"{sdwan.app_label(p['app'])} {sdwan.scope_text(p)} trở về đường đi mặc định.")
    return out


apply = _apply
