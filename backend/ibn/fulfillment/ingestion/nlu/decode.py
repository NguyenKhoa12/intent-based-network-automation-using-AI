import re

from ..parser import (APP_WORDS, BALANCE_WORDS, ERR_ACL, ERR_APP, ERR_BLOCK_MANY, ERR_LAN_ADD_NAME, ERR_LAN_ADD_WHAT, ERR_LAN_DELETE,
                      ERR_LAN_NAME, ERR_LAN_SUBNET, ERR_QOS_HOST, ERR_QOS_RATE, ERR_ROUTE, ERR_WAN, LAN_NAME_OK, SERVICE_WORDS,
                      SEG_FROM_RE, SUBNET_RE, WAN_WORDS, IntentError, hosts_of, lan_names, parse, plain, positions, priority_of, qos_rates, said_rate,
                      left_paths, sdwan_scope, seg_refs, service_of, sla_of)

ERR_VLAN_ID = 'Cần số VLAN, ví dụ: "Tạo VLAN 120 tên DuAn cho h1, h2".'
ERR_BLOCK = 'Cần hai host, ví dụ: "Chặn h1 truy cập h3".'
NUMBER_WORDS = {"mot": 1, "hai": 2, "ba": 3, "bon": 4, "tu": 4, "nam": 5, "sau": 6, "bay": 7, "tam": 8, "chin": 9,
                "muoi": 10, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                "nine": 9, "ten": 10}


def spans(tokens, tags):
    """Gom nhãn BIO thành đoạn: {tham số: [[từ gốc, ...], ...]} theo thứ tự xuất hiện trong câu."""
    out, cur = {}, None
    for (tok, _, _), tag in zip(tokens, tags):
        if tag == "O":
            cur = None
            continue
        bi, slot = tag.split("-", 1)
        if bi == "B" or cur is None or cur[0] != slot:
            cur = (slot, [])
            out.setdefault(slot, []).append(cur[1])
        cur[1].append(tok)
    return out


def _first(sp, slot):
    """Cụm từ đầu tiên của nhãn"""
    return sp.get(slot, [None])[0]


def _hosts(sp, slot):
    """Tên máy trong các cụm từ của nhãn, bỏ trùng"""
    found = [m.group() for words in sp.get(slot, []) for w in words if (m := re.fullmatch(r"h\d{1,6}", plain(w)))]
    return list(dict.fromkeys(found))


def _int(words):
    """Số nguyên từ cụm từ (chữ số hoặc chữ)"""
    if not words:
        return None
    p = plain(" ".join(words))
    m = re.search(r"\d+", p)
    if m:
        return int(m.group())
    return next((NUMBER_WORDS[w] for w in p.split() if w in NUMBER_WORDS), None)


def _float(words):
    """Số thực từ cụm từ"""
    m = re.search(r"\d+(?:[.,]\d+)?", plain(" ".join(words))) if words else None
    return float(m.group().replace(",", ".")) if m else None


def _name(words):
    """Tên viết liền như người dùng gõ (giữ hoa thường); tên có dấu cách thì ghép lại ("Kế Toán" -> "KếToán")."""
    return "".join(words).strip(".,;:") if words else None


def _lookup(words, table):
    """Đoạn từ -> khóa trong từ điển của parser quy tắc (WAN_WORDS, APP_WORDS); từ khóa đứng trước được chọn."""
    if not words:
        return None
    p = plain(" ".join(words))
    hits = sorted((pos, k) for k, ws in table.items() for pos in positions(p, ws))
    return hits[0][1] if hits else None


def _site(words):
    """Mã chi nhánh từ cụm từ (CN số hoặc tên)"""
    if not words:
        return None
    p = plain(" ".join(words))
    m = re.search(r"\d{1,3}", p)
    if m:
        return f"CN{int(m.group())}"
    rest = [w for w in p.split() if w not in ("site", "chi", "nhanh", "branch")]
    return rest[-1].upper() if rest else None


def _switch(words):
    """Tên switch từ cụm từ"""
    if not words:
        return None
    p = re.sub(r"^(switch|sw(?=[a-z]))", "", plain("".join(words)))
    return p if re.fullmatch(r"[a-z][a-z0-9_-]*\d+", p) else None


def _subnet(words, text):
    """Dải IP từ cụm từ, không có thì tìm trong cả câu"""
    m = SUBNET_RE.search(plain(" ".join(words))) if words else None
    m = m or SUBNET_RE.search(plain(text))
    return f"{m.group(1)}/{m.group(2)}" if m else None


def build(type_, tokens, tags, text):
    """Loại intent + từ đã gán nhãn -> (type, params)."""
    sp = spans(tokens, tags)
    if type_ == "vlan":
        vid = _int(_first(sp, "vlan_id"))
        if vid is None:
            m = re.search(r"vlan\s*(\d{1,5})", plain(text))
            vid = int(m.group(1)) if m else None
        if vid is None:
            raise IntentError(ERR_VLAN_ID)
        return "vlan", {"vlan_id": vid, "name": _name(_first(sp, "vlan_name")) or "", "hosts": _hosts(sp, "host")}

    if type_ == "block":
        if len(hosts_of(plain(text), ranges=False)) > 2:
            raise IntentError(ERR_BLOCK_MANY)
        src, dst = (_hosts(sp, "src") or [None])[0], (_hosts(sp, "dst") or [None])[0]
        if not src or not dst:
            rest = [h for h in dict.fromkeys(m.group() for m in re.finditer(r"\bh\d{1,6}\b", plain(text)))
                    if h not in (src, dst)]
            src = src or (rest.pop(0) if rest else None)
            dst = dst or (rest.pop(0) if rest else None)
        if not src or not dst or src == dst:
            raise IntentError(ERR_BLOCK)
        return "block", {"src": src, "dst": dst}

    if type_ in ("lan", "lan_add", "lan_delete"):
        name = _name(_first(sp, "lan_name"))
        name = name if name and LAN_NAME_OK.match(name) else None
        if type_ == "lan_delete":
            if not name:
                raise IntentError(ERR_LAN_DELETE)
            return "lan_delete", {"name": name}
        hosts, new_hosts, switch = _hosts(sp, "host"), _int(_first(sp, "new_hosts")) or 0, _switch(_first(sp, "switch"))
        if type_ == "lan_add":
            if not name:
                raise IntentError(ERR_LAN_ADD_NAME)
            if not hosts and not new_hosts:
                raise IntentError(ERR_LAN_ADD_WHAT)
            return "lan_add", {"name": name, "hosts": hosts, "new_hosts": new_hosts, "switch": switch}
        if not name:
            raise IntentError(ERR_LAN_NAME)
        subnet = _subnet(_first(sp, "subnet"), text)
        if not subnet:
            raise IntentError(ERR_LAN_SUBNET)
        return "lan", {"name": name, "subnet": subnet, "vlan_id": _int(_first(sp, "vlan_id")), "hosts": hosts,
                       "new_hosts": new_hosts, "new_switch": "new_switch" in sp, "switch": switch}

    if type_ == "sdwan":
        app = _lookup(_first(sp, "app"), APP_WORDS) or _lookup(text.split(), APP_WORDS)
        if not app:
            raise IntentError(ERR_APP)
        preferred = _lookup(_first(sp, "preferred"), WAN_WORDS)
        if not preferred:
            raise IntentError(ERR_WAN)
        fallback = _lookup(_first(sp, "fallback"), WAN_WORDS)
        t = plain(text)
        sla = {**{k: _float(_first(sp, k)) for k in ("latency", "jitter", "loss")}, **sla_of(t)}
        s2, p2 = sdwan_scope(t)
        site, peer = _site(_first(sp, "site")) or s2, None
        if p2 is not None:
            site, peer = s2, p2
        balance = []
        if positions(t, BALANCE_WORDS) or left_paths(t):
            _, rp = parse(text)
            if rp.get("balance") or left_paths(t) and rp.get("preferred"):
                preferred, balance, fallback = rp["preferred"], rp["balance"], rp["fallback"]
        return "sdwan", {"app": app, "site": site, "peer": peer, "preferred": preferred, "balance": balance,
                         "fallback": fallback if fallback != preferred and fallback not in balance else None, "sla": sla}

    if type_ == "qos":
        hosts = _hosts(sp, "host") or list(dict.fromkeys(m.group() for m in re.finditer(r"\bh\d{1,6}\b", plain(text))))
        if not hosts:
            raise IntentError(ERR_QOS_HOST)
        t = plain(text)
        r_max, r_min = qos_rates(t)
        rate, low = said_rate(t, _first(sp, "rate")), said_rate(t, _first(sp, "min"))
        rate = rate if rate is not None else (r_max if low is None else None)
        low = low if low is not None else r_min
        if low is not None and rate == low and r_max is None:
            rate = None
        prio = priority_of(t)
        if rate is None and low is None and prio is None:
            raise IntentError(ERR_QOS_RATE)
        return "qos", {"hosts": hosts, "rate": rate, "min": low, "priority": prio}

    if type_ == "acl":
        side = {}
        for k in ("src", "dst"):
            name = _name(_first(sp, k + "_lan"))
            vid = _int(_first(sp, k + "_vlan"))
            side[k] = ("lan", name) if name and LAN_NAME_OK.match(name) else ("vlan", vid) if vid is not None else None
        if not side["src"] or not side["dst"]:
            refs = [r for r in seg_refs(text) if r not in side.values()]
            side["src"] = side["src"] or (refs.pop(0) if refs else None)
            side["dst"] = side["dst"] or (refs.pop(0) if refs else None)
        if not side["src"] or not side["dst"] or side["src"] == side["dst"]:
            raise IntentError(ERR_ACL)
        svc = _lookup(_first(sp, "service"), SERVICE_WORDS) or service_of(plain(text))
        (ka, va), (kb, vb) = side["src"], side["dst"]
        if SEG_FROM_RE.search(plain(text)) and seg_refs(text)[:2] == [side["src"], side["dst"]]:
            (ka, va), (kb, vb) = side["dst"], side["src"]
        return "acl", {"src": va if ka == "lan" else None, "src_vlan": va if ka == "vlan" else None,
                       "dst": vb if kb == "lan" else None, "dst_vlan": vb if kb == "vlan" else None, "service": svc}

    if type_ == "route":
        lans = [n for n in (_name(w) for w in sp.get("lan_name", [])) if n and LAN_NAME_OK.match(n)]
        vlans = [v for v in (_int(w) for w in sp.get("vlan_id", [])) if v is not None]
        if len(lans) + len(vlans) < 2:
            lans = lans or lan_names(text)
            vlans = vlans or [int(x) for x in re.findall(r"vlan\s*(\d{1,4})", plain(text))]
        lans = list({n.casefold(): n for n in lans}.values())
        vlans = list(dict.fromkeys(vlans))
        if len(lans) + len(vlans) < 2:
            raise IntentError(ERR_ROUTE)
        return "route", {"lans": lans, "vlans": vlans}

    raise IntentError(f"Loại intent không hỗ trợ: {type_}.")
