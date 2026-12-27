import re

from .parser import BLOCK_WORDS, plain

BAN_TYPES = ("block", "acl")
_SAY = r"(?:truy cap|ket noi|lien lac|giao tiep|noi chuyen|vao|ping|ssh|access|reach|connect|talk|communicate)"
ACCESS = re.compile(rf"(?<![a-z0-9]){_SAY}(?![a-z0-9])")
ONLY = re.compile(r"(?<![a-z0-9])(?<!dia )(?:chi(?=\s+(?:duoc|cho|co|h\d|may|phong|lan|vlan)(?![a-z]))|only)(?![a-z0-9])")
END = re.compile(r"[;\n]|\.(?=\s|$)|,(?!\s*(?:h\d|v?lan(?![a-z])|\d))|(?<![a-z])(?:con lai|nhung|but)(?![a-z])")
BLOCKED = re.compile(r"(?<![a-z0-9])(?:" + "|".join(re.escape(w) for w in sorted(BLOCK_WORDS, key=len, reverse=True)) + r")(?![a-z0-9])")
FILLER = {"duoc", "cho", "phep", "co", "the", "moi", "allow", "allowed", "permit", "let", "can", "may", "to", "is", "are"}
ERR_ONLY = ('Câu nói "chỉ được / chỉ cho phép", tức là mở đúng nơi đó, nhưng LLM lại hiểu là chặn chính nơi đó nên hệ thống đã bỏ cách hiểu này. '
            'Nếu chỉ một phòng ban được vào một vùng, hãy viết như "Chỉ cho phép Kế toán truy cập Server Farm". Nếu một máy hay phòng ban '
            'không được đi nơi khác, hãy viết rõ từng nơi cần chặn, ví dụ "Chặn VLAN 120 truy cập VLAN 130".')


def clause(text):
    """Vế "chỉ được / chỉ cho phép ... truy cập ..." -> (ai được phép, nơi được tới), dạng không dấu; câu không có vế này thì None"""
    t = plain(text)
    for m in ONLY.finditer(t):
        end = END.search(t, m.end())
        body = t[m.end():end.start() if end else len(t)]
        verb = ACCESS.search(body)
        if not verb or BLOCKED.search(body[:verb.start()]):
            continue
        before, who, where = t[:m.start()], body[:verb.start()], body[verb.end():]
        if not set(re.findall(r"[a-z0-9]+", who)) - FILLER:
            who = before
        elif not re.search(r"[a-z0-9]", where):
            where = before
        return who, where
    return None


def _named(ends, part):
    """Máy, VLAN hoặc LAN này có được nêu trong đoạn câu không"""
    from .llm import host_refs, squash, vlan_refs
    name, vlan = ends
    if vlan is not None:
        return vlan in vlan_refs(part)
    if re.fullmatch(r"h\d+", str(name)):
        return name in host_refs(part)
    return squash(str(name)) in squash(part)


def flipped(text, type_, params):
    """LLM trả về "chặn" đúng nơi mà câu nói "chỉ được / chỉ cho phép" tới; câu không có chữ chặn nào thì mọi bước chặn đều là hiểu ngược"""
    said = clause(text) if type_ in BAN_TYPES else None
    if not said:
        return False
    if not BLOCKED.search(plain(text)):
        return True
    p, (who, where) = params or {}, said
    src, dst = (p.get("src"), p.get("src_vlan")), (p.get("dst"), p.get("dst_vlan"))
    if dst == (None, None):
        return False
    same = _named(dst, where) and (src == (None, None) or _named(src, who))
    return same or (type_ == "block" and src != (None, None) and _named(src, where) and _named(dst, who))
