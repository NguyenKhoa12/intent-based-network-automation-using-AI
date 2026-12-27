import copy
import difflib
import ipaddress
import json
import math
import re
import threading

from ...adapters.ovs import UPLINK_MBPS
from ...intent import natural_key, qos_text
from . import sdwan
from .normalize import auto_vlan, normalize
from .policy import find_lan, lan_capacity, lan_members, lan_prefix_for, merge_lan, segments
from .validation import MAX_RATE, check

PRIOR = {
    "close_name": 3.0,
    "free_vlan": 2.6,
    "add_to_lan": 2.4,
    "edit_existing": 2.2,
    "free_subnet": 2.2,
    "bigger_subnet": 2.2,
    "other_wan": 2.0,
    "all_branches": 2.0,
    "min_fit": 2.0,
    "min_eq_rate": 1.8,
    "rate_eq_min": 1.6,
    "drop_hosts": 1.6,
    "rate_only": 1.4,
    "one_campus": 1.2,
    "to_lan": 1.2,
}
KINDS = tuple(PRIOR)
MIN_CHOICES = 20
MAX_DEPTH = 2
MAX_SHOWN = 10
LAN_NAME = re.compile(r"^[^\W\d_][\w-]{0,29}$")


def _fix(kind, type_, params, title, why, changes=1, op="same", target=None, text=None, data=False):
    """Tạo một phương án sửa intent"""
    return {"kinds": [kind], "op": op, "target": target, "type": type_, "params": params, "title": title, "why": why,
            "changes": changes, "text": text, "data": data}


def _label(o, vid):
    """Tên phân đoạn (LAN / VLAN) để hiển thị"""
    return f"LAN {o['params']['name']}" if o["type"] == "lan" else f"VLAN {vid}"


def _net(s):
    """Chuỗi -> dải IP, sai thì None"""
    try:
        return ipaddress.ip_network(str(s), strict=False)
    except ValueError:
        return None


def _close(name, names):
    """Tên trong names gần giống name nhất (gõ nhầm, thiếu chữ, thừa dấu cách), không phân biệt hoa thường"""
    q = str(name).casefold()
    low = {n.casefold(): n for n in names if re.findall(r"\d+", n) == re.findall(r"\d+", q)}
    hit = difflib.get_close_matches(q, list(low), n=1, cutoff=0.6)
    return low[hit[0]] if hit else None


def _busy(net, members, c):
    """Lý do dải net không dùng được (đè LAN khác, chứa địa chỉ đang dùng của host ngoài intent)"""
    for o in c["others"]:
        n = _net(o["params"]["subnet"]) if o["type"] == "lan" else None
        if n and n.overlaps(net):
            return f"LAN {o['params']['name']} ({o['params']['subnet']}, intent #{o['id']})"
    in_lans = {h for o, _, m in segments(c["others"]) if o["type"] == "lan" for h in m}
    for h, info in sorted(((c["topo"] or {}).get("hosts") or {}).items(), key=lambda x: natural_key(x[0])):
        if h in members or h in in_lans or not info.get("ip"):
            continue
        try:
            if ipaddress.ip_address(info["ip"]) in net:
                return f"địa chỉ đang dùng của {h} ({info['ip']})"
        except ValueError:
            continue
    return None


def _free_subnet(prefix, near, vlan_id, members, c):
    """Dải trống cỡ /prefix gần dải người dùng viết: theo quy ước VLAN 20 <-> x.y.20.0/24 trước"""
    if near.version != 4 or not 16 <= prefix <= 29:
        return None
    block = ipaddress.ip_network(f"{near.network_address}/16", strict=False)
    tries = []
    if prefix == 24 and vlan_id and 1 <= vlan_id <= 254:
        tries.append(ipaddress.ip_network(f"{block.network_address + vlan_id * 256}/24"))
    start = ipaddress.ip_network(f"{near.network_address}/{prefix}", strict=False)
    subs = list(block.subnets(new_prefix=prefix))
    i = subs.index(start) if start in subs else 0
    for n in tries + subs[i:] + subs[:i]:
        if not _busy(n, members, c):
            return n
    return None


def _add_to_lan(type_, p, lan):
    """Thêm host của câu vào LAN đã có (câu "Đưa h3 vào LAN X"), thay vì tạo LAN trùng tên / VLAN trùng số của LAN."""
    lp = lan["params"]
    have = set(lan_members(lp))
    add = [h for h in p["hosts"] if h not in have]
    new = (p.get("new_hosts") or 0) if type_ == "lan" else 0
    if not add and not new:
        return []
    switch = p.get("switch") if new and not lp.get("switch") else None
    q, _ = merge_lan(lp, {"hosts": add, "new_hosts": new, "switch": switch})
    text = f"Đưa {', '.join(add)} vào LAN {lp['name']}" if add else f"Thêm {new} host mới vào LAN {lp['name']}"
    if add and new:
        text += f" gồm {new} host mới"
    if switch:
        text += f", nối vào {switch}"
    what = ", ".join(add + ([f"{new} host mới"] if new else []))
    if type_ == "lan":
        why = f"Đã có LAN {lp['name']} ({lp['subnet']}, intent #{lan['id']})"
        if p.get("subnet") and str(p["subnet"]) != lp["subnet"]:
            why += f"; dải {p['subnet']} trong câu không dùng"
    else:
        why = f"VLAN {p['vlan_id']} là VLAN của LAN {lp['name']} ({lp['subnet']}, intent #{lan['id']})"
    return [_fix("add_to_lan", "lan", q, f"Thêm {what} vào LAN {lp['name']} đã có",
                 why + ": thêm vào LAN đó thay vì tạo phân đoạn mới.", op="edit", target=lan["id"], text=text)]


def _lan_range(p, c):
    """Dải IP của LAN: không đủ chỗ cho số host -> dải nhỏ nhất đủ chỗ"""
    net = _net(p.get("subnet"))
    if not net or net.version != 4 or not 16 <= net.prefixlen <= 29:
        return []
    members = lan_members(p)
    need = lan_prefix_for(len(members))
    if need is not None and len(members) > lan_capacity(str(net)):
        bigger = _free_subnet(need, net, p.get("vlan_id"), members, c)
        if not bigger:
            return []
        return [_fix("bigger_subnet", "lan", {**p, "subnet": str(bigger)}, f"Dùng dải {bigger} (đủ cho {len(members)} host)",
                     f"Dải {p['subnet']} chỉ có {lan_capacity(str(net))} địa chỉ cho host (dành .1–.10 cho thiết bị mạng) "
                     f"mà cần {len(members)}: /{need} là dải nhỏ nhất đủ chỗ.")]
    why = _busy(net, members, c)
    if not why:
        return []
    free = _free_subnet(net.prefixlen, net, p.get("vlan_id"), members, c)
    if not free:
        return []
    return [_fix("free_subnet", "lan", {**p, "subnet": str(free)}, f"Dùng dải {free} (còn trống)",
                 f"Dải {p['subnet']} trùng với {why}; {free} cùng cỡ và chưa có ai dùng.")]


def _campus(type_, p, c):
    """Host của VLAN / LAN nằm ở nhiều mạng lớp 2 (nhiều campus nối nhau qua router) mà không trải được"""
    topo = c["topo"] or {}
    l2, hosts = topo.get("l2") or {}, topo.get("hosts") or {}
    groups = {}
    for h in p["hosts"]:
        d = l2.get((hosts.get(h) or {}).get("switch"))
        if d is not None:
            groups.setdefault(d, []).append(h)
    if len(groups) < 2:
        return []
    out = []
    for hs in sorted(groups.values(), key=lambda v: (-len(v), natural_key(v[0])))[:2]:
        drop = [h for h in p["hosts"] if h not in hs]
        out.append(_fix("one_campus", type_, {**p, "hosts": hs}, f"Chỉ giữ {', '.join(hs)} (cùng một campus)",
                        f"Host của intent nằm ở {len(groups)} campus nối nhau qua router; bỏ {', '.join(drop)}.",
                        changes=len(drop)))
    name = p.get("name") or ""
    if type_ == "vlan" and LAN_NAME.match(name) and not find_lan(c["others"], name):
        prefix = min(24, lan_prefix_for(len(p["hosts"])) or 24)
        near = ipaddress.ip_network(f"192.168.{p['vlan_id'] if p['vlan_id'] <= 254 else 0}.0/24")
        free = _free_subnet(prefix, near, p["vlan_id"], p["hosts"], c)
        if free:
            q = {"name": name, "subnet": str(free), "vlan_id": p["vlan_id"], "hosts": list(p["hosts"]), "new_hosts": 0,
                 "new_switch": False, "switch": None}
            out.append(_fix("to_lan", "lan", q, f"Tạo LAN {name} {free} thay cho VLAN",
                            "VLAN trải nhiều campus không liên lạc được (host mỗi campus giữ dải IP của campus mình); LAN có "
                            "dải IP riêng trải được nhiều campus qua VXLAN giữa router biên.", changes=2))
    return out


def _segment(type_, p, c):
    """VLAN và LAN: host đang thuộc phân đoạn khác, số VLAN đã dùng, LAN trùng tên, dải IP, trải nhiều campus."""
    out, segs = [], segments(c["others"])
    taken = {}
    for o, vid, members in segs:
        for h in p["hosts"]:
            if h in members and h not in taken:
                taken[h] = f"{h} đang thuộc {_label(o, vid)} (intent #{o['id']})"
    if taken:
        q = {**p, "hosts": [h for h in p["hosts"] if h not in taken]}
        if q["hosts"] or (type_ == "lan" and lan_members(q)):
            out.append(_fix("drop_hosts", type_, q, f"Bỏ {', '.join(taken)} khỏi intent",
                            "; ".join(taken.values()) + ". Mỗi host chỉ thuộc một phân đoạn.", changes=len(taken)))
    clash = next(((o, vid) for o, vid, _ in segs if vid == p.get("vlan_id") and (type_ == "lan" or o["type"] == "lan")), None)
    if clash:
        o, vid = clash
        free = auto_vlan(c["intents"], c["self_id"])
        out.append(_fix("free_vlan", type_, {**p, "vlan_id": free}, f"Dùng VLAN {free} (còn trống)",
                        f"VLAN {vid} đang được dùng cho {_label(o, vid)} (intent #{o['id']}); VLAN {free} chưa phân đoạn "
                        "nào dùng."))
    if not c["self_id"]:
        lan = find_lan(c["others"], p.get("name")) if type_ == "lan" else None
        if type_ == "vlan" and clash and clash[0]["type"] == "lan":
            lan = clash[0]
        if lan:
            out += _add_to_lan(type_, p, lan)
    if type_ == "lan":
        out += _lan_range(p, c)
    return out + _campus(type_, p, c)


def _wan_order(site, wans, wan):
    """Đường theo chất lượng đo được (độ trễ p95 lúc bình thường, thấp trước) nếu có số đo"""
    st = {w: (wan or {}).get((site, w)) for w in wans}
    if all(s and s.get("ok") for s in st.values()):
        return sorted(wans, key=lambda w: st[w]["latency"]["need"]), st
    return list(wans), {}


def _sdwan(type_, p, c):
    """SD-WAN: trùng chính sách -> sửa chính sách cũ; chi nhánh gõ gần đúng; ghi trụ sở -> mọi chi nhánh"""
    out = []
    model = (c["topo"] or {}).get("sdwan")
    for o in c["others"]:
        if o["type"] != "sdwan" or o["params"]["app"] != p["app"]:
            continue
        if model:
            clash = bool(set(sdwan.target_links(p, model)) & set(sdwan.target_links(o["params"], model)))
        else:
            a, b = (p["site"] or "").casefold(), (o["params"]["site"] or "").casefold()
            clash = (p.get("peer") or None) == (o["params"].get("peer") or None) and (not a or not b or a == b)
        if clash:
            lost = sdwan.link_names(sdwan.lost_links(o["params"], p, model), model["hub"]) if model else ""
            out.append(_fix("edit_existing", "sdwan", copy.deepcopy(p), f"Sửa intent #{o['id']} thành chính sách này" + (f", bỏ chính sách ở {lost}" if lost else ""),
                            f"Đã có chính sách {sdwan.summarize(o['params'])} (intent #{o['id']}). Mỗi ứng dụng giữa một cặp "
                            "site chỉ có một chính sách: sửa chính sách cũ thay vì tạo thêm."
                            + (f" Chính sách cũ đang dùng chung cho {lost}: sửa xong các nơi này không còn chính sách." if lost else ""), op="edit", target=o["id"]))
    if not model or not p["site"]:
        return out
    branches = sorted(s for s, v in model["sites"].items() if not v["hub"])
    site = sdwan.find_site(model, p["site"])
    if not site:
        hit = _close(p["site"], branches)
        if hit:
            out.append(_fix("close_name", "sdwan", {**p, "site": hit}, f"Ý bạn là chi nhánh {hit}?",
                            f"Không có chi nhánh {p['site']}; các chi nhánh: {', '.join(branches)}."))
        return out
    if model["sites"][site]["hub"] and not p.get("peer"):
        out.append(_fix("all_branches", "sdwan", {**p, "site": None}, "Áp cho mọi chi nhánh",
                        f"{site} là trụ sở: chính sách SD-WAN áp cho lưu lượng giữa chi nhánh và trụ sở."))
        return out
    peer = p.get("peer")
    if peer in sdwan.PEER_SCOPES:
        return out
    other = sdwan.find_site(model, peer) if peer else None
    common = sdwan.common_wans(model, site, other)
    usable = sdwan.members(p) + ([p["fallback"]] if p.get("fallback") else [])
    if not common or any(w in common for w in usable):
        return out
    order, st = _wan_order(site, common, c["wan"]) if not other else (list(common), {})
    lead = f"{site} và {other or 'trụ sở'} không cùng có {' / '.join(sdwan.wan_label(w) for w in usable)}"
    for k, w in enumerate(order[:2]):
        seen = f" (trễ p95 {st[w]['latency']['need']:.1f} ms)".replace(".", ",") if st else ""
        out.append(_fix("other_wan", "sdwan", {**p, "preferred": w, "balance": [], "fallback": None}, f"Đi {sdwan.wan_label(w)}{seen}",
                        f"{lead}; đường chung: {', '.join(sdwan.wan_label(x) for x in common)}"
                        + (" — xếp theo độ trễ đo được." if st else "."), changes=1 + k, data=bool(st)))
    return out


def _uplink_room(p, c):
    """Mức bảo đảm lớn nhất mỗi host của câu còn đặt được mà tổng bảo đảm trên đường lên của switch biên không vượt"""
    hosts = (c["topo"] or {}).get("hosts") or {}
    load, mine = {}, {}
    for o in c["others"]:
        if o["type"] == "qos" and o["params"].get("min"):
            for h in o["params"]["hosts"]:
                sw = (hosts.get(h) or {}).get("switch")
                if sw:
                    load[sw] = load.get(sw, 0) + o["params"]["min"]
    for h in p["hosts"]:
        sw = (hosts.get(h) or {}).get("switch")
        if sw:
            mine[sw] = mine.get(sw, 0) + 1
    if not mine:
        return None, ""
    room = {sw: (UPLINK_MBPS - load.get(sw, 0)) / n for sw, n in mine.items()}
    sw = min(room, key=room.get)
    fit = math.floor(room[sw])
    return fit, (f"Đường lên của switch {sw} giả định {UPLINK_MBPS} Mbps, intent khác đã bảo đảm {load.get(sw, 0):g} Mbps; "
                 f"chia cho {mine[sw]} host của câu này còn {fit} Mbps mỗi host.")


def _qos(type_, p, c):
    """QoS: host đã có QoS ở intent khác; bảo đảm lớn hơn tối đa; vượt dung lượng đường lên"""
    out, topo = [], c["topo"] or {}
    owners = {}
    for o in c["others"]:
        if o["type"] == "qos":
            hs = [h for h in p["hosts"] if h in o["params"]["hosts"]]
            if hs:
                owners[o["id"]] = (o, hs)
    if owners:
        dup = [h for h in p["hosts"] if any(h in hs for _, hs in owners.values())]
        keep = [h for h in p["hosts"] if h not in dup]
        refs = "; ".join(f"{', '.join(hs)} đã có QoS ở intent #{oid}" for oid, (_, hs) in owners.items())
        if keep:
            out.append(_fix("drop_hosts", "qos", {**p, "hosts": keep}, f"Bỏ {', '.join(dup)} khỏi intent", refs + ".",
                            changes=len(dup)))
        if len(owners) == 1:
            oid, (o, _) = next(iter(owners.items()))
            if set(o["params"]["hosts"]) <= set(p["hosts"]):
                out.append(_fix("edit_existing", "qos", copy.deepcopy(p), f"Sửa intent #{oid} thành mức QoS mới",
                                f"Intent #{oid} ({qos_text(o['params'])}) chỉ gồm host của câu này: thay mức cũ bằng mức "
                                "mới thay vì tạo thêm.", op="edit", target=oid))
    rate, low = p.get("rate"), p.get("min")
    if rate and low and low > rate:
        why = f"Bảo đảm tối thiểu ({low:g} Mbps) không được lớn hơn tối đa ({rate:g} Mbps)."
        out.append(_fix("min_eq_rate", "qos", {**p, "min": rate}, f"Bảo đảm {rate:g} Mbps (bằng mức tối đa)", why))
        if low <= MAX_RATE:
            out.append(_fix("rate_eq_min", "qos", {**p, "rate": low}, f"Tối đa {low:g} Mbps (bằng mức bảo đảm)", why))
    if low and topo.get("hosts"):
        fit, why = _uplink_room(p, c)
        if fit is not None and 1 <= fit < low:
            out.append(_fix("min_fit", "qos", {**p, "min": fit}, f"Bảo đảm {fit} Mbps (vừa đường lên)", why))
    if (low or p.get("priority")) and "trunked" in topo:
        lone = [h for h in p["hosts"] if ((topo.get("hosts") or {}).get(h) or {}).get("switch") not in (None, *topo["trunked"])]
        if lone:
            why = (f"Switch nối {', '.join(lone)} không có đường lên: bảo đảm / ưu tiên đặt ở hàng đợi đường lên nên "
                   "không áp dụng được ở đó.")
            keep = [h for h in p["hosts"] if h not in lone]
            if keep:
                out.append(_fix("drop_hosts", "qos", {**p, "hosts": keep}, f"Bỏ {', '.join(lone)} khỏi intent", why,
                                changes=len(lone)))
            if rate:
                out.append(_fix("rate_only", "qos", {**p, "min": None, "priority": None},
                                f"Chỉ giới hạn tối đa {rate:g} Mbps", why))
    return out


def _route(type_, p, c):
    """Định tuyến: tên LAN chưa có nhưng gần giống một LAN đang có (gõ nhầm)."""
    names = [o["params"]["name"] for o in c["others"] if o["type"] == "lan"]
    out = []
    for n in p["lans"]:
        if find_lan(c["others"], n):
            continue
        hit = _close(n, names)
        if hit and hit.casefold() not in {x.casefold() for x in p["lans"]}:
            q = {**p, "lans": [hit if x == n else x for x in p["lans"]]}
            out.append(_fix("close_name", "route", q, f"Ý bạn là LAN {hit}?",
                            f"Chưa có LAN {n} (hoặc đang tắt); LAN {hit} đang có tên gần giống."))
    return out


def _acl(type_, p, c):
    """ACL: tên LAN của một phía chưa có nhưng gần giống một LAN đang có."""
    names = [o["params"]["name"] for o in c["others"] if o["type"] == "lan"]
    out = []
    for k in ("src", "dst"):
        if not p.get(k) or find_lan(c["others"], p[k]):
            continue
        hit = _close(p[k], names)
        other = p.get("dst" if k == "src" else "src") or ""
        if hit and hit.casefold() != other.casefold():
            out.append(_fix("close_name", "acl", {**p, k: hit}, f"Ý bạn là LAN {hit}?",
                            f"Chưa có LAN {p[k]} (hoặc đang tắt); LAN {hit} đang có tên gần giống."))
    return out


GENERATORS = {"vlan": _segment, "lan": _segment, "sdwan": _sdwan, "qos": _qos, "route": _route, "acl": _acl}


def _chain(base, f):
    """Phương án hai bước: bước sau sửa tiếp kết quả của bước trước."""
    return {**f, "kinds": base["kinds"] + f["kinds"], "title": f"{base['title']}; {f['title'][:1].lower()}{f['title'][1:]}",
            "why": f"{base['why']} {f['why']}", "changes": base["changes"] + f["changes"], "data": base["data"] or f["data"]}


def candidates(type_, params, intents, topo=None, self_id=None, wan=None):
    """Phương án sửa ĐÃ KIỂM TRA cho intent (type_, params) còn lỗi -> [phương án], chưa xếp hạng."""
    found, seen, frontier = [], set(), [None]
    ctx = {"others": [i for i in intents if i["enabled"] and i["id"] != self_id], "intents": intents, "topo": topo,
           "self_id": self_id, "wan": wan}
    for _ in range(MAX_DEPTH):
        nxt = []
        for base in frontier:
            t, p = (type_, params) if base is None else (base["type"], base["params"])
            gen = GENERATORS.get(t)
            for f in gen(t, copy.deepcopy(p), ctx) if gen else []:
                f = _chain(base, f) if base else f
                key = (f["op"], f["target"], f["type"], json.dumps(f["params"], sort_keys=True, default=str))
                if key in seen:
                    continue
                seen.add(key)
                target = f["target"] if f["op"] == "edit" else self_id
                q = copy.deepcopy(f["params"])
                normalize(f["type"], q, intents, target, topo)
                errors, warnings = check(f["type"], q, intents, topo, target)
                f["params"], f["warnings"] = q, warnings
                if not errors:
                    found.append(f)
                elif f["op"] == "same":
                    nxt.append(f)
        frontier = nxt
    return found


_model = {"n": -1, "clf": None}
_lock = threading.Lock()


def features(f):
    """Vector đặc trưng của một phương án cho bộ xếp hạng (giống nhau lúc học và lúc dùng): loại phương án"""
    kinds = f.get("kinds") or []
    return [1.0 if k in kinds else 0.0 for k in KINDS] + [float(f.get("changes") or 0), 1.0 if f.get("op") == "edit" else 0.0,
                                                          1.0 if f.get("data") else 0.0, float(len(kinds))]


def rule_score(f):
    """Điểm quy tắc: trung bình PRIOR của các bước, trừ theo số thay đổi và số bước."""
    kinds = f["kinds"] or ["drop_hosts"]
    return sum(PRIOR.get(k, 1.0) for k in kinds) / len(kinds) - 0.3 * f["changes"] - 0.4 * (len(kinds) - 1)


def _learned(history):
    """Logistic Regression học từ các lần bấm chọn: mỗi đề xuất đã hiện là một mẫu, nhãn 1 nếu được bấm."""
    if len(history) < MIN_CHOICES:
        return None
    with _lock:
        if _model["n"] == len(history):
            return _model["clf"]
        x, y = [], []
        for h in history:
            for k, f in enumerate(h["shown"]):
                x.append(features(f))
                y.append(1 if k == h["chosen"] else 0)
        clf = None
        if len(set(y)) == 2:
            try:
                from sklearn.linear_model import LogisticRegression
                clf = LogisticRegression(max_iter=1000, class_weight="balanced").fit(x, y)
            except (ImportError, ValueError):
                clf = None
        _model.update(n=len(history), clf=clf)
        return clf


def rank(fixes, history=()):
    """Sắp xếp phương án, tốt nhất trước; ghi score và ranker ("ml" = Logistic Regression, "rule" = điểm quy tắc)."""
    clf = _learned(list(history))
    for f in fixes:
        if clf is not None:
            f["score"], f["ranker"] = round(float(clf.predict_proba([features(f)])[0][1]), 4), "ml"
        else:
            f["score"], f["ranker"] = round(rule_score(f), 3), "rule"
    return sorted(fixes, key=lambda f: -f["score"])


def clean_shown(shown):
    """Đặc trưng của các đề xuất website gửi lại khi người dùng bấm một đề xuất -> danh sách đã kiểm (để lưu, học)."""
    if not isinstance(shown, list) or not 1 <= len(shown) <= MAX_SHOWN:
        raise ValueError(f"Danh sách đề xuất phải có 1–{MAX_SHOWN} mục.")
    out = []
    for f in shown:
        kinds = f.get("kinds") if isinstance(f, dict) else None
        if not isinstance(kinds, list) or not 1 <= len(kinds) <= MAX_DEPTH or any(k not in KINDS for k in kinds):
            raise ValueError("Loại đề xuất không hợp lệ.")
        changes = f.get("changes")
        if type(changes) is not int or not 0 <= changes <= 100:
            raise ValueError("Số thay đổi của đề xuất không hợp lệ.")
        out.append({"kinds": kinds, "changes": changes, "op": "edit" if f.get("op") == "edit" else "same",
                    "data": bool(f.get("data"))})
    return out
