import re

from . import only, removal
from .parser import (APP_WORDS, CREATE_WORDS, DELETE_WORDS, DONT_RE, HOST_RE, HUB, HUB_WORDS, QOS_WORDS, RATE_RE, SITE_RE, SUBNET_RE, IntentError,
                     _ban_text, plain, positions, seg_refs, service_of, target_first, zone_refs)

TWO_WAY = re.compile(r"(?<![a-z])(?:giua|nhau|qua lai|hai chieu|cach ly|co lap|tach|between|each other|isolate)(?![a-z])")
NET_NAME = re.compile(r"(?<!\w)(?:vlan\s*\d|lan(?!\w)(?!\s+nhau))", re.I)
BAN_ONLY = re.compile(r"(?<![a-z0-9])(?:chan|cam|ngan|khong (?:duoc|cho|de)|block|deny|forbid|prevent)(?![a-z0-9])")
SEG_AT = re.compile(r"(?<![a-z0-9])v?lan\s+(?:so\s+)?[a-z0-9_-]+")
TO_INTERNET = re.compile(r"(?<![a-z])(?:truy cap|vao|ra|ket noi|dung|su dung|len|access|reach|use)\s+(?:(?:mang|duoc|toi|den|ra|vao|the)\s+)*internet(?![a-z])")
STEP = re.compile(r"[;,\n]|\.\s|(?<!\w)(?:rồi|roi|sau\s+đó|sau\s+do|đồng\s+thời|dong\s+thoi)(?!\w)", re.I)
JOINED = re.compile(r"(?:(?<![a-z])(?:va|voi|cung|hoac|and|with)|[,&/])\s*(?:(?:phong ban|phong|bo phan|nhom|ban|team|may)\s*)?$")
IT_NAME = re.compile(r"(?<!\w)(?:IT|CNTT)(?!\w)|(?i:phòng\s+it|phong\s+it)(?!\w)|(?i:công\s+nghệ\s+thông\s+tin|cong\s+nghe\s+thong\s+tin)")


def _say(ref):
    """Tên một phía để viết câu mẫu"""
    from ...intent import allow_side
    return allow_side(ref)


def _each_host(t, spots, hosts):
    """Câu chặn kể nhiều máy với một phòng ban / vùng -> hỏi lại kèm mỗi máy một câu"""
    zones = [r for r in spots if r not in hosts]
    if len(zones) > 1 or any(spots[hosts[0]] < spots[zones[0]] < spots[h] for h in hosts):
        return IntentError("Mỗi intent chặn giữa phòng ban / vùng chỉ nói một nguồn và một đích; hãy nhập lần lượt từng câu, ví dụ "
                           f'"Chặn {hosts[0]} truy cập {_say(zones[0])}".')
    inward = (spots[hosts[0]] < spots[zones[0]]) != target_first(t, min(spots.values()), spots[zones[0]] if spots[hosts[0]] < spots[zones[0]] else spots[hosts[0]])
    where, word = SITE_RE.search(t), service_of(t)
    tail = f" tại CN{int(where.group(1))}" if where else ""
    what = f"{word} của " if word else ""
    return removal.Unsure("Mỗi intent chặn chỉ nói một nguồn và một đích, nên câu được tách thành mỗi máy một câu.",
                          parts=[f"Chặn {h} truy cập {what}{_say(zones[0])}{tail}" if inward else f"Chặn {_say(zones[0])} truy cập {what}{h}{tail}" for h in hosts])


def refuse(text):
    """Câu chặn mà không loại intent nào làm được: máy tới cả một LAN / VLAN, máy hoặc phòng ban ra Internet -> báo rõ, không đoán sang việc khác"""
    t = plain(text)
    if not (BAN_ONLY.search(_ban_text(text)) or DONT_RE.search(text)) or only.clause(text) or positions(t, DELETE_WORDS + QOS_WORDS + CREATE_WORDS):
        return
    hosts = list(HOST_RE.finditer(t))
    seg = SEG_AT.search(t)
    if hosts and seg and only.ACCESS.search(t[min(hosts[0].start(), seg.start()):max(hosts[-1].start(), seg.start())]) and len(seg_refs(text)) == 1:
        h, name = hosts[0].group(0), text[seg.start():seg.end()] if len(t) == len(text) else seg.group(0).upper()
        raise IntentError(f"Chưa có intent chặn một máy với cả một LAN / VLAN. Hãy chặn từng cặp máy, ví dụ \"Chặn {h} truy cập h40\", hoặc chặn giữa hai "
                          f"LAN / VLAN, ví dụ \"Chặn VLAN 120 truy cập {name}\".")
    if TO_INTERNET.search(t) and not any(positions(t, w) for w in APP_WORDS.values()):
        raise IntentError(removal.NO_INTERNET)


def _refs(text):
    """Câu chặn có nhắc phòng ban / vùng -> ([các phía theo thứ tự], đoạn chữ giữa hai phía đầu); None nếu không phải loại câu này"""
    t = plain(text)
    if not (only.BLOCKED.search(t) or DONT_RE.search(text)) or only.clause(text):
        return None
    if NET_NAME.search(text) or SUBNET_RE.search(t) or RATE_RE.search(t) or positions(t, DELETE_WORDS + QOS_WORDS):
        return None
    zones = [z for z in zone_refs(t) if z[1] != "it" or IT_NAME.search(text)]
    hosts = [(m.start(), f"h{m.group(1)}") for m in HOST_RE.finditer(t)]
    spots = {}
    for pos, ref in sorted(zones + hosts):
        spots.setdefault(ref, pos)
    refs = list(spots)
    if not zones or len(refs) < 2:
        return None
    many = [r for r in refs if HOST_RE.fullmatch(r)]
    if len(many) > 1:
        raise _each_host(t, spots, many)
    between = t[spots[refs[0]]:spots[refs[1]]]
    if len(refs) == 2 and target_first(t, spots[refs[0]], spots[refs[1]]):
        refs.reverse()
    return refs, between


def two_way(text, said=False):
    """Câu chặn đúng hai phòng ban / vùng mà không nói ai tới ai ("lẫn nhau", "A và B") -> hai câu chặn một chiều; None nếu có chiều rõ. said: chỉ nhận chữ "lẫn nhau" """
    got = _refs(text)
    if not got or len(got[0]) != 2:
        return None
    (a, b), between = got
    if not TWO_WAY.search(plain(text)) and (said or only.ACCESS.search(between) or not JOINED.search(between)):
        return None
    return [f"Chặn {_say(a)} truy cập {_say(b)}", f"Chặn {_say(b)} truy cập {_say(a)}"]


def steps_of(text):
    """Câu có vế chặn hai chiều giữa phòng ban -> các câu nhập lần lượt (vế đó thành hai câu); None nếu không có vế nào như vậy"""
    whole = two_way(text)
    if whole:
        return whole
    clauses = [c.strip() for c in STEP.split(text) if c.strip()]
    pairs = [two_way(c, said=True) for c in clauses]
    return [x for c, p in zip(clauses, pairs) for x in p or [c]] if any(pairs) else None


def ask_two_way(parts):
    """Câu hỏi lại kèm các câu chặn một chiều để bấm lần lượt"""
    return removal.Unsure("Mỗi intent chặn giữa phòng ban / vùng chỉ chặn một chiều, chưa có intent chặn cả hai chiều. "
                          "Muốn chặn cả hai chiều thì tạo hai intent.", parts=parts)


def zone_block(text):
    """Câu chặn có nhắc phòng ban / vùng -> ("allow", params có deny); None nếu không phải (chặn giữa hai host, LAN, VLAN đi đường cũ)"""
    got = _refs(text)
    if not got:
        return None
    t, refs = plain(text), got[0]
    if len(refs) > 2:
        raise IntentError("Mỗi intent chặn giữa phòng ban / vùng chỉ nói một nguồn và một đích; hãy nhập lần lượt từng câu, ví dụ "
                          + "; ".join(f'"Chặn {_say(refs[0])} truy cập {_say(r)}"' for r in refs[1:4]) + ".")
    a, b = refs
    both = two_way(text)
    if both:
        raise ask_two_way(both)
    where = {f"CN{int(m.group(1))}" for m in SITE_RE.finditer(t)} | ({HUB} if positions(t, HUB_WORDS) else set())
    if len(where) > 1:
        raise IntentError(f'Intent chặn giữa phòng ban / vùng chỉ nói được một nơi cho cả hai phía, ví dụ "Chặn {_say(a)} truy cập {_say(b)} tại CN3"; '
                          "không nói nơi nào thì chặn ở mọi nơi có hai phòng này.")
    return "allow", {"src": a, "dst": b, "site": next(iter(where), None), "service": service_of(t), "only": False, "deny": True}
