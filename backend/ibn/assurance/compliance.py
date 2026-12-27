import ipaddress
import itertools
import time

from ..adapters import firewall
from ..adapters.mininet import BW_PORT
from ..adapters.trunk import label as _trunk_label
from ..errors import IBNError
from ..fulfillment.orchestration.orchestrator import LOCK, applied_mark, check_agent, plan_for, routes_for
from ..fulfillment.planning.planner import initial_route
from ..fulfillment.translation import critical, sdwan
from ..fulfillment.translation.policy import (acl_blocks, acl_side, allow_items, blocker, find_lan, find_vlan, lan_members,
                                              lan_new_hosts, router_between, segment_of, segments, side_by_side, vlan_of)
from ..intent import PRIORITY_LABELS, allow_side, allow_text, hosts_of, natural_key, summarize
from ..ssot import runtime, store
from ..ssot.audit import audit
from ..ssot.db import db
from ..ssot.network_model import check_key, joined, live_topo, network_label, network_title, network_topo, read_live_state, running_network
from . import monitoring

ACTION = "Kiểm chứng intent"
ACTION_CHECK = "Đối chiếu cấu hình trên switch"
MAX_PAIRS = 100
MAX_BW = 4
BACKGROUND = ("periodic", "change")
CHUNK = 6
CHANGED = "Mạng vừa thay đổi trong lúc kiểm chứng nền, bỏ kết quả lượt này."
BW_TOLERANCE = 1.2
SEVERITY = {"high": "Cao", "medium": "Trung bình", "low": "Thấp"}
STATES = {"compliant": "Tuân thủ", "degraded": "Suy giảm", "violated": "Vi phạm", "unverified": "Chưa kiểm chứng",
          "unknown": "Chưa đánh giá"}
NO_CHECK = "Chưa kiểm chứng: không có phép thử nào chạy được cho intent này nên không tính là đạt"
IPERF = ("tcp", str(BW_PORT))


def _seg_home(enabled, fw, h):
    """Site có router làm gateway cho phân đoạn intent chứa máy h; None nếu mạng không có site"""
    homes = (fw or {}).get("homes") or {}
    members = next((m for _, _, m in segments(enabled) if h in m), [h])
    return next(iter(sorted({homes[x] for x in members if x in homes})), None)


def expect_check(enabled, a, b, fw=None, probe=None):
    """Một phép thử a gửi b gói probe (mặc định ping), kèm kết quả mong đợi và lý do; fw: tường lửa vùng của mạng (firewall.zoning)"""
    (va, la), (vb, lb) = segment_of(enabled, a), segment_of(enabled, b)
    blk = blocker(enabled, a, b)
    iso = va == vb == 0 and firewall.guest_isolated(fw, a, b)
    rt = router_between(enabled, a, b) if va != vb else None
    if rt and _seg_home(enabled, fw, a) != _seg_home(enabled, fw, b):
        rt = None
    segs, probe = (va != 0, vb != 0), probe or firewall.PING
    rules = firewall.intent_rules(fw, allow_items(enabled)) if fw else {}
    near = va != vb and not rt and firewall.seg_shared(fw, a, b, segs, rules, probe)
    far = near or (va != vb and not rt and firewall.seg_routed(fw, a, b, segs))
    acl = acl_blocks(enabled, a, b) if rt or (far and not near) else None
    wall = firewall.verdict(fw, a, b, probe, rules=rules) if fw and (va == vb == 0 or far) and not blk else None
    denied = wall is not None and wall["action"] != "accept"
    if va != vb and not rt and not far:
        reason = f"khác phân đoạn ({la} / {lb})"
    elif blk:
        reason = f"bị chặn bởi intent #{blk['id']}" if blk["id"] else "bị chặn bởi intent đang tạo"
    elif iso:
        reason = "cách ly VLAN khách: máy khách không gửi được tới máy khách khác cùng site"
    elif acl:
        reason = f"ACL trên router gateway chặn {la} mở kết nối tới {lb} ({_ref(acl)})"
    elif rt:
        how = "proxy ARP" if rt["params"].get("vlans") else "gateway"
        reason = f"{la} và {lb} được định tuyến qua {how} ({_ref(rt)})"
    elif wall and (denied or not far):
        reason = firewall.describe(wall)
    elif near:
        la, lb = (l if v else firewall.local_zone(fw, h) or l for h, v, l in ((a, va, la), (b, vb, lb)))
        reason = f"{la} và {lb} cùng trụ sở, switch lõi lớp 3 định tuyến theo quyền của vùng" + (f"; {firewall.describe(wall)}" if wall else "")
    elif far:
        homes = fw.get("homes") or {}
        reason = (f"{la} ({homes.get(a)}) và {lb} ({homes.get(b)}) ở hai site, router site làm gateway và định tuyến qua WAN"
                  + (f"; {firewall.describe(wall)}" if wall else ""))
    else:
        za = firewall.local_zone(fw, a) if fw and va == vb == 0 else None
        reason = f"cùng {za if za and za == firewall.local_zone(fw, b) else la}, không bị chặn"
    return {"src": a, "dst": b, "expect": (va == vb or rt is not None or far) and not blk and not acl and not denied and not iso,
            "reason": reason}


def reach_report(network, a, b, visible=None):
    """Dự đoán hai máy có liên lạc được không theo cấu hình đang triển khai; visible: hàm lọc máy tài khoản được xem"""
    key = check_key(network)
    topo = network_topo(key)
    if not topo:
        raise IBNError(400, f"Chưa đọc được sơ đồ của {network_title(key)}.")
    for h in (a, b):
        if h not in topo["hosts"] or (visible and not visible(h)):
            raise IBNError(404, f"Không có máy {h} trong phạm vi bạn được xem.")
    if a == b:
        raise IBNError(400, "Hãy chọn hai máy khác nhau.")
    st = running_network()[0]
    intents, rid = deployed(st, key) or store.current_intents(key)
    enabled, fw = [i for i in intents if i["enabled"]], firewall.zoning(topo)
    ping, back = expect_check(enabled, a, b, fw), expect_check(enabled, b, a, fw)
    services = []
    for name, ports in firewall.SERVICES.items():
        if name == "ping":
            continue
        got = [expect_check(enabled, a, b, fw, probe=(proto, (spec or "").split("-")[0] or None)) for proto, spec in ports]
        if all(g["expect"] for g in got):
            services.append({"key": name, "label": firewall.SERVICE_LABELS.get(name, name)})
    every = len(services) == len(firewall.SERVICES) - 1
    return {"network_key": key, "revision": rid, "a": a, "b": b, "ping": ping["expect"], "reason": ping["reason"],
            "back": back["expect"], "back_reason": back["reason"], "services": services, "all_services": every,
            "blocked": not ping["expect"] and not services}


def _ref(item):
    """Tên intent để hiển thị trong thông báo"""
    return f"intent #{item['id']}" if item["id"] else "intent đang tạo"


def _route_checks(item, enabled, hosts, here, fw=None):
    """Phép thử intent định tuyến: mỗi cặp LAN, máy đầu tiên của LAN này ping máy đầu tiên của LAN kia"""
    if item["params"].get("vlans"):
        segs = [find_vlan(enabled, v) for v in item["params"]["vlans"]]
        firsts = [next((h for h in s["params"]["hosts"] if here(h)), None) if s else None for s in segs]
    else:
        lans = [find_lan(enabled, n) for n in item["params"]["lans"]]
        firsts = [next((h for h in lan_members(l["params"]) if here(h)), None) if l else None for l in lans]
    checks = []
    for a, b in itertools.combinations([h for h in firsts if h], 2):
        checks += [expect_check(enabled, a, b, fw), expect_check(enabled, b, a, fw)]
    a = next((h for h in firsts if h), None)
    if a and hosts:
        other = next((h for h in hosts if h not in firsts and not expect_check(enabled, a, h, fw)["expect"]
                      and vlan_of(enabled, h) != vlan_of(enabled, a)), None)
        if other:
            checks.append(expect_check(enabled, a, other, fw))
    return checks


def _qos_config(item, mine):
    """Phép thử đọc lại hàng đợi, mức trần và luật ưu tiên thật trên switch của các máy có QoS"""
    p = item["params"]
    what = ", ".join(x for x in (f"tối đa {p['rate']:g} Mbps" if p.get("rate") else "", f"bảo đảm {p['min']:g} Mbps" if p.get("min") else "",
                                 {"high": "ưu tiên cao", "low": "ưu tiên thấp"}.get(p.get("priority"), "")) if x)
    return {"kind": "config", "intent": item["id"], "src": mine[0], "dst": mine[0], "expect": True,
            "label": f"Cấu hình QoS của {', '.join(mine)} trên switch", "expect_text": "đúng như intent",
            "reason": f"Đọc lại cấu hình thật trên switch: {what} ({_ref(item)}); ping thông không chứng minh được QoS đang có"}


def _segment_config(item, members):
    """Phép thử đọc lại VLAN thật trên cổng switch của các máy trong VLAN / LAN: dùng khi không máy nào bên ngoài chứng minh được sự cách ly"""
    vid = item["params"]["vlan_id"]
    return {"kind": "config", "intent": item["id"], "src": members[0], "dst": members[0], "expect": True,
            "label": f"Cấu hình VLAN {vid} của {', '.join(members)} trên switch", "expect_text": "đúng như intent",
            "reason": f"Đọc lại cấu hình thật trên switch ({_ref(item)}): các máy ngoài phân đoạn vốn đã bị chặn vì lý do khác nên ping không "
                      "chứng minh được sự cách ly là do intent này"}


def _qos_checks(item, enabled, hosts, here, fw=None):
    """Phép thử intent QoS: đọc lại cấu hình thật trên switch, thêm ping và đo iperf khi có mức tối đa (tường lửa vùng phải cho đo hai chiều)"""
    p = item["params"]
    rate = p.get("rate")
    mine = [h for h in p["hosts"] if here(h)]
    if not mine:
        return []
    config = _qos_config(item, mine)
    pair = next(((h, x) for h in p["hosts"] if here(h) for x in (hosts or [])
                 if x != h and expect_check(enabled, h, x, fw)["expect"]
                 and (not rate or (firewall.allows(fw, h, x, IPERF) and firewall.allows(fw, x, h, IPERF)))), None)
    if not pair:
        peer = next(((h, x) for h in mine for x in (hosts or []) if x != h and expect_check(enabled, h, x, fw)["expect"]), None)
        return ([expect_check(enabled, *peer, fw)] if peer else []) + [config]
    h, peer = pair
    out = [expect_check(enabled, h, peer, fw), config]
    if not rate:
        return out
    for a, b, way in ((h, peer, f"{h} gửi đi"), (peer, h, f"{h} nhận về")):
        out.append({"kind": "bandwidth", "src": a, "dst": b, "label": f"{a} → {b} (iperf)", "expect": rate,
                    "expect_text": f"≤ {rate} Mbps", "reason": f"{way}: giới hạn {rate} Mbps ({_ref(item)})"})
    return out


def _acl_checks(item, enabled, hosts, here, fw=None):
    """Phép thử ACL trên router gateway: máy đầu tiên của bên nguồn ping máy đầu tiên của bên đích"""
    if item["params"].get("service") not in (None, "ping"):
        return []
    try:
        (_, src), (_, dst) = acl_side(enabled, item["params"], "src"), acl_side(enabled, item["params"], "dst")
    except ValueError:
        return []
    a, b = next((h for h in src if here(h)), None), next((h for h in dst if here(h)), None)
    return [expect_check(enabled, a, b, fw), expect_check(enabled, b, a, fw)] if a and b else []


def _allow_checks(item, enabled, hosts, here, fw=None):
    """Phép thử của intent cho phép (chỉ khi mở mọi lưu lượng hoặc ping): ping giữa máy đại diện hai đầu; "chỉ cho phép" thêm một máy nguồn khác cùng site phải bị chặn"""
    p = item["params"]
    if not fw or p.get("service") not in (None, "ping"):
        return []
    pairs = firewall.allow_pairs(allow_items([{**item, "enabled": True}])[0], fw["sites"], fw["ips"])
    ends = sorted(((h, ip) for h, ip in fw["ips"].items() if firewall.is_host_ref(h) and here(h)), key=lambda x: natural_key(x[0]))

    def inside(net):
        """Các máy (trong phạm vi kiểm tra) thuộc một dải"""
        n = ipaddress.ip_network(net)
        return [h for h, ip in ends if ipaddress.ip_address(ip) in n]

    if p.get("deny"):
        return _deny_checks(enabled, pairs, inside, fw)
    if p.get("only") and pairs:
        return _only_checks(item, enabled, pairs, inside, [h for h, _ in ends], fw)
    checks = []
    for _, a, _, b in pairs[:3]:
        src, dst = inside(a), inside(b)
        if src and dst:
            checks.append(expect_check(enabled, src[0], dst[0], fw))
    return checks


def _deny_checks(enabled, pairs, inside, fw, limit=6):
    """Phép thử của intent chặn giữa phòng ban / vùng: mỗi cặp nơi một máy nguồn ping một máy đích"""
    checks = []
    for _, a, _, b in sorted(pairs, key=lambda x: (x[0] != x[2], x[0], x[2])):
        src, dst = inside(a), inside(b)
        if src and dst and len(checks) < limit:
            ck = expect_check(enabled, src[0], dst[0], fw)
            checks += [] if ck["expect"] else [ck]
    return checks


def _only_checks(item, enabled, pairs, inside, hosts, fw):
    """Phép thử của "chỉ cho phép" ở TỪNG nơi có đích: nguồn được phép (ưu tiên cùng site) vào được, một máy cùng site và một máy site khác không vào được"""
    rule = allow_items([{**item, "enabled": True}])[0]
    home = {h: firewall.site_of_ip(fw["sites"], fw["ips"][h]) for h in hosts}
    rules = firewall.intent_rules(fw, allow_items(enabled))
    zones = {h: next((z for z in (firewall.zone_of(s, fw["ips"][h]) for _, s in fw["walls"]) if z not in firewall.REMOTE), None) for h in hosts}
    checks = []
    for code, net in firewall.allow_targets(rule, fw["sites"], fw["ips"]):
        inner = inside(net)
        nets = sorted((sa != code, a) for sa, a, sb, b in pairs if (sb, b) == (code, net))
        good = [h for _, a in nets for h in inside(a)]
        dst = next((h for h in inner if h not in good), None)
        if not dst:
            continue
        if good:
            checks.append(expect_check(enabled, good[0], dst, fw))
        rest = [h for h in hosts if h not in good and h not in inner and zones[h] not in firewall.FIXED_ZONES and not _other_opens(item, fw, rules, h, dst)]
        for group in ([h for h in rest if home[h] == code], [h for h in rest if home[h] != code]):
            other = next((h for h in group if firewall.allows(fw, h, dst)), None) or next(iter(group), None)
            if other:
                src_, dst_ = allow_side(item["params"]["src"]), allow_side(item["params"]["dst"])
                checks.append({**expect_check(enabled, other, dst, fw), "expect": False,
                               "reason": f"chỉ cho phép {src_} vào {dst_}, máy khác không được vào ({_ref(item)})"})
    return checks


def _other_opens(item, fw, rules, a, b):
    """Một intent cho phép KHÁC đang mở a tới b (ngoại lệ có chủ đích của "chỉ cho phép")"""
    hit = firewall.verdict(fw, a, b, rules=rules)
    return bool(hit and hit["action"] == "accept" and hit.get("intent") not in (None, item["id"]))


def live_gaps(intents):
    """Chỗ intent chặn / "chỉ cho phép" chưa giữ được trên mạng đang chạy -> {id intent: (chỗ hở, ngoại lệ do intent cho phép khác)}"""
    only = [i for i in intents if i["type"] == "allow" and i["enabled"] and (i["params"].get("only") or i["params"].get("deny"))]
    fw = firewall.zoning(live_topo()) if only else None
    out = {}
    for i in only:
        lost, notes = _overridden(i, intents, fw)
        out[i["id"]] = (allow_gaps(i, fw, [x for x in intents if x["enabled"]]) + lost, notes)
    return out


def _overridden(item, intents, fw):
    """Intent chặn bị intent cho phép khác vượt qua: (câu nêu nơi lệnh chặn mất hẳn tác dụng, câu nêu ngoại lệ theo dịch vụ / máy)"""
    lost, notes = [], []
    for o in intents if item["params"].get("deny") else ():
        hit = critical.overridden(item, o, fw) if o["type"] == "allow" and o["enabled"] and not o["params"].get("deny") else None
        if hit:
            name = f"intent #{o['id']} ({allow_text(o['params'])})"
            (lost if hit[1] else notes).append(f"Đang bị {name} vượt qua ở {', '.join(hit[0])}: luật cho phép đứng trước luật chặn" if hit[1] else
                                               f"Có ngoại lệ do {name} ở {', '.join(hit[0])}")
    return lost, notes


def allow_gaps(item, fw, enabled=()):
    """Câu nêu các máy mà intent chặn / "chỉ cho phép" không giữ được trên mạng đang chạy (enabled: các intent đang bật, để biết máy nào chung VLAN / LAN)"""
    if item["type"] != "allow":
        return []
    rule = allow_items([{**item, "enabled": True}])[0]
    near = [f"Không chặn được giữa {', '.join(a)} và {', '.join(b)}: đang cùng {name} nên liên lạc thẳng, không qua tường lửa"
            for name, a, b in side_by_side(rule, fw, enabled)]
    return _net_gaps(item, rule, fw) + near


def _net_gaps(item, rule, fw):
    """Câu nêu các máy của phòng ban có địa chỉ nằm ngoài các dải mà luật tường lửa nhắm tới"""
    if rule.get("deny"):
        return [f"Không chặn được cho {h} ở {c} ({ip}): máy đã chuyển sang LAN / VLAN khác, nằm ngoài dải của phòng ban"
                for c, h, ip in firewall.deny_gaps(rule, fw)]
    gaps = firewall.only_gaps(rule, fw)
    return [f"Không áp được cho {h} ở {c} ({ip}): máy đã chuyển sang LAN / VLAN khác, nằm ngoài dải {allow_side(item['params']['dst'])}"
            for c, h, ip in gaps]


def _host_in(topo, lan):
    """Host đầu tiên (theo tên) mang IP trong dải lan; None nếu không có."""
    net = ipaddress.ip_network(lan)
    return next((h for h, v in sorted(topo["hosts"].items(), key=lambda x: natural_key(x[0]))
                 if v.get("ip") and ipaddress.ip_address(v["ip"]) in net), None)


def sdwan_checks(item, topo, route=None):
    """Phép thử của intent SD-WAN: với mỗi cặp site, gói của ứng dụng"""
    model = (topo or {}).get("sdwan")
    if not model:
        return []
    p = item["params"]
    route = route or initial_route(p, model)
    m = (sdwan.APPS[p["app"]]["match"] or [{}])[0]
    what = f"{m['proto']} {m.get('port', '')}".strip() if m else "mọi lưu lượng"
    hub = route["hub"]
    out = []
    for link, w in sorted(route["paths"].items()):
        site, peer = sdwan.link_pair(link, hub)
        balance = "+" in w
        for a, b, way in ((site, peer, "chiều đi"), (peer, site, "chiều về")):
            out.append({
                "kind": "path", "src": a, "dst": b, "label": f"{a} → {b} ({what})",
                "probe": {"site": a, "peer": b, **({"proto": m["proto"]} if m else {}), **({"port": m["port"]} if m.get("port") else {})},
                "expect": w, "expect_text": f"chia tải {sdwan.wan_label(w)}" if balance else f"đi {sdwan.wan_label(w)}",
                "reason": f"{sdwan.app_label(p['app'])} {way}: đường đang chọn cho {sdwan.link_label(link, hub)}",
            })
        if p["app"] == "all" and topo.get("hosts"):
            a, b = _host_in(topo, model["sites"][site]["lan"]), _host_in(topo, model["sites"][peer]["lan"])
            if a and b:
                where = f"trụ sở {peer}" if peer == hub else peer
                out.append({"src": a, "dst": b, "expect": True, "reason": f"máy ở {site} liên lạc được máy ở {where}"})
    return out


def plan_checks(item, intents, present=None, topo=None, route=None):
    """Các phép thử để kiểm chứng một intent."""
    if item["type"] == "sdwan":
        return sdwan_checks(item, topo, route)
    enabled = [i for i in intents if i["enabled"]]
    fw = firewall.zoning(topo)
    if item["type"] in ("route", "qos", "acl"):
        hosts = sorted(present, key=natural_key) if present else None

        def here_(h):
            """Máy có thuộc phạm vi kiểm tra không"""
            return hosts is None or h in hosts

        fn = {"route": _route_checks, "qos": _qos_checks, "acl": _acl_checks}[item["type"]]
        return fn(item, enabled, hosts, here_, fw)
    if item["type"] == "allow":
        hosts = sorted(present, key=natural_key) if present else None
        return _allow_checks(item, enabled, hosts, lambda h: hosts is None or h in hosts, fw)
    hosts = sorted(present, key=natural_key) if present else None
    p = item["params"]
    new = set(lan_new_hosts(p)) if item["type"] == "lan" else set()

    def here(h):
        """Máy có thuộc phạm vi kiểm tra (kể cả máy mới) không"""
        return hosts is None or h in hosts or h in new

    checks = []
    if item["type"] in ("vlan", "lan"):
        members = [h for h in (p["hosts"] if item["type"] == "vlan" else lan_members(p)) if here(h)]
        for a, b in list(itertools.combinations(members, 2))[:6]:
            checks.append(expect_check(enabled, a, b, fw))
        others = [h for h in (hosts or []) if h not in members and vlan_of(enabled, h) != p["vlan_id"]]
        homes = (fw or {}).get("homes") or {}
        home = homes.get(members[0]) if members else None
        local = [h for h in others if home and homes.get(h) == home]
        shared = {h for h in local if firewall.seg_shared(fw, members[0], h, (True, vlan_of(enabled, h) != 0))}
        without = [i for i in enabled if i["id"] != item["id"]]
        proof = next((h for h in local + others if members and not expect_check(enabled, members[0], h, fw)["expect"]
                      and expect_check(without, members[0], h, fw)["expect"]), None)
        outsider = proof or next((h for h in local + others if h not in shared and (not members or not router_between(enabled, members[0], h))), None) or \
            next(iter(others), None)
        if outsider:
            for a in members[:3]:
                checks.append(expect_check(enabled, a, outsider, fw))
        common = next((h for h in local if h in shared and expect_check(enabled, members[0], h, fw)["expect"]), None)
        if common:
            checks.append(expect_check(enabled, members[0], common, fw))
        remote = next((h for h in others if home and homes.get(h) not in (None, home)
                       and expect_check(enabled, members[0], h, fw)["expect"]), None)
        if remote:
            checks.append(expect_check(enabled, members[0], remote, fw))
        if members and not proof:
            checks.append(_segment_config(item, members))
    else:
        s, d = p["src"], p["dst"]
        if here(s) and here(d):
            checks += [expect_check(enabled, s, d, fw), expect_check(enabled, d, s, fw)]
            ctrl = next((h for h in (hosts or []) if h not in (s, d) and expect_check(enabled, s, h, fw)["expect"]), None)
            if ctrl:
                checks.append(expect_check(enabled, s, ctrl, fw))
    return checks


def _key(ck):
    """Khóa tra kết quả quan sát của một phép thử: cặp ping (nguồn, đích) hoặc truy vấn đường đi."""
    if ck.get("kind") == "path":
        q = ck["probe"]
        return ("path", q["site"], q["peer"], q.get("proto"), q.get("port"))
    if ck.get("kind") == "bandwidth":
        return "bw", ck["src"], ck["dst"]
    if ck.get("kind") == "config":
        return "config", ck["intent"]
    return ck["src"], ck["dst"]


def assess(checks, reach):
    """Ghép kết quả quan sát vào các phép thử của một intent: phép thử nào đạt (thực tế == mong đợi)."""
    done = []
    for ck in checks:
        k = _key(ck)
        if k not in reach:
            continue
        item = {**ck, "reachable": reach[k], "ok": reach[k] == ck["expect"]}
        if ck.get("kind") == "path":
            got = reach[k] if isinstance(reach[k], dict) else {"wan": reach[k], "table": None}
            group = ck["expect"].split("+")
            if len(group) == 1:
                item.update(reachable=got["wan"], ok=got["wan"] == ck["expect"])
            else:
                item.update(reachable=got["wan"], ok=got["table"] == ck["expect"] and got["wan"] in group)
            item["actual_text"] = (f"đi {sdwan.wan_label(got['wan'])}" if got["wan"] else "không đi qua đường WAN nào") + (
                f" (bảng {'chia tải ' + sdwan.wan_label(got['table']) if '+' in got['table'] else 'của ' + sdwan.wan_label(got['table'])})"
                if len(group) > 1 and got.get("table") else " (không theo bảng chia tải nào)" if len(group) > 1 else "")
        elif ck.get("kind") == "bandwidth":
            mbps = reach[k]
            item["ok"] = mbps is not None and 0 < mbps <= ck["expect"] * BW_TOLERANCE
            item["actual_text"] = f"{mbps:g} Mbps" if mbps is not None else "không đo được"
        elif ck.get("kind") == "config":
            item["actual_text"] = {True: "đúng như intent", False: "lệch so với intent"}.get(reach[k], "không đọc được cấu hình")
        done.append(item)
    return {"time": time.time(), "passed": sum(ck["ok"] for ck in done), "total": len(done), "checks": done}


def deployed(st, key):
    """(intent, id phiên bản) đã triển khai lên lần chạy mạng hiện tại — chuẩn để đối chiếu"""
    s = runtime.network_state(key)
    if not s or s["run_id"] != st.get("run_id"):
        return None
    rev = store.get_revision(s["deployed"]) if s["deployed"] else None
    return (store.snapshot(rev) if rev else [], s["deployed"])


def verify(user, ids=None, trigger="manual", log=True):
    """Kiểm chứng bằng ping thật các intent đang áp dụng trên mạng đang chạy (ids: chỉ các intent này); lượt chạy nền không giữ khóa"""
    st, key, why = running_network()
    if why:
        raise IBNError(400, why)
    if trigger not in BACKGROUND:
        with LOCK:
            job = _verify_job(st, key, ids, trigger)
            return _verify_save(user, st, key, trigger, log, job, _verify_reach(user, st, key, log, job))
    with LOCK:
        job, mark = _verify_job(st, key, ids, trigger), applied_mark()
    reach = _verify_reach(user, st, key, log, job, CHUNK, mark)
    with LOCK:
        if applied_mark() != mark:
            raise IBNError(409, CHANGED)
        return _verify_save(user, st, key, trigger, log, job, reach)


def _usable(item, hosts, groups):
    """Các máy dùng để thử một intent: máy intent nêu tên và máy còn nối dây được tới chúng; máy đã tắt / rút dây hay nơi bị cô lập không làm đối chứng"""
    named = set(hosts_of(item["type"], item["params"]))
    near = max((groups[h] for h in (named & set(groups) or groups)), key=len, default=None)
    return hosts if near is None else [h for h in hosts if h in named or h in near]


def _verify_job(st, key, ids, trigger):
    """Các intent cần kiểm chứng và phép thử của từng intent"""
    with LOCK:
        intents, rid = deployed(st, key) or store.current_intents(key)
        rt = runtime.runtime_all()
        targets = [
            i for i in intents
            if i["enabled"] and (ids is None or i["id"] in ids)
            and rt.get(i["id"], {}).get("run_id") == st.get("run_id") and rt[i["id"]]["status"] == "applied"
        ]
        if not targets:
            raise IBNError(400, "Không có intent nào đang áp dụng trên mạng đang chạy để kiểm chứng.")
        topo = live_topo()
        present, groups = (list(topo["hosts"]), joined(read_live_state())) if topo else (None, {})
        routes = routes_for(st, key, targets, (topo or {}).get("sdwan"))
        plans = {i["id"]: plan_checks(i, intents, present and _usable(i, present, groups), topo, routes.get(i["id"])) for i in targets}
        kept = {}
        if trigger in BACKGROUND:
            kept = {i["id"]: _kept_bandwidth(plans[i["id"]], rt[i["id"]].get("verify")) for i in targets}
            plans = {k: [c for c in v if c.get("kind") != "bandwidth"] for k, v in plans.items()}
        checks = [c for cs in plans.values() for c in cs]
        pairs = list(dict.fromkeys((c["src"], c["dst"], c["expect"]) for c in checks
                                   if c.get("kind") not in ("path", "bandwidth", "config")))[:MAX_PAIRS]
        queries = list({_key(c): c["probe"] for c in checks if c.get("kind") == "path"}.values())[:MAX_PAIRS]
        bw = list(dict.fromkeys((c["src"], c["dst"]) for c in checks if c.get("kind") == "bandwidth"))[:MAX_BW]
        configs = sorted({c["intent"] for c in checks if c.get("kind") == "config"})
        if not pairs and not queries and not bw and not configs:
            raise IBNError(400, f"Chưa kiểm chứng {', '.join('#' + str(i['id']) for i in targets)}: không có phép thử nào chạy được cho intent này "
                                "nên không tính là đạt.")
        return {"intents": intents, "rid": rid, "targets": targets, "plans": plans, "pairs": pairs, "queries": queries, "bw": bw,
                "configs": configs, "kept": kept, "t0": time.time()}


def _kept_bandwidth(plan, last):
    """Kết quả đo băng thông của lần kiểm chứng trước mà lượt chạy nền không đo lại, còn đúng với mức intent đang yêu cầu"""
    want = {(c["src"], c["dst"], c["expect"]) for c in plan if c.get("kind") == "bandwidth"}
    done = [c for c in (last or {}).get("checks") or [] if c.get("kind") == "bandwidth" and (c["src"], c["dst"], c["expect"]) in want]
    return [c if c.get("measured_at") else {**c, "measured_at": last["time"], "actual_text": f"{c['actual_text']} (đo lúc {time.strftime('%H:%M %d/%m', time.localtime(last['time']))})"}
            for c in done]


def _yield_to_change(mark):
    """Lượt chạy nền dừng ngay khi mạng bắt đầu được thay đổi, để thao tác mới không phải chờ"""
    if mark is not None and applied_mark() != mark:
        raise IBNError(409, CHANGED)


def _verify_reach(user, st, key, log, job, chunk=None, mark=None):
    """Chạy các phép thử thật; chunk: chia nhỏ số cặp ping mỗi lần gọi, mark: dấu lúc bắt đầu để dừng khi mạng đổi"""
    pairs, rid, reach = job["pairs"], job["rid"], {}
    size = chunk or len(pairs) or 1
    try:
        for i in range(0, len(pairs), size):
            _yield_to_change(mark)
            reach.update(monitoring.probe(pairs[i:i + size]))
        _yield_to_change(mark)
        if job["queries"]:
            reach.update(monitoring.route_paths(job["queries"]))
        _yield_to_change(mark)
        if job["bw"]:
            reach.update(monitoring.bandwidth(job["bw"]))
        if job["configs"]:
            reach.update(_config_reach(st, key, rid, job["intents"], job["configs"]))
    except IBNError as e:
        if log:
            audit(user, "intent", ACTION, f"[{network_label(key)}] lỗi: {e.detail}", result="error", revision_id=rid)
        raise
    job["ms"] = round((time.time() - job["t0"]) * 1000)
    return reach


def _verify_save(user, st, key, trigger, log, job, reach):
    """Chấm từng intent, lưu kết quả và ghi nhật ký"""
    targets, plans, rid, ms, label = job["targets"], job["plans"], job["rid"], job["ms"], network_label(key)
    with LOCK:
        out, passed, total = [], 0, 0
        with db() as c:
            for i in targets:
                v = assess(plans[i["id"]], reach)
                old = job["kept"].get(i["id"]) or []
                runtime.set_verify(c, i["id"], {**v, "checks": v["checks"] + old, "total": v["total"] + len(old), "passed": v["passed"] + sum(bool(k["ok"]) for k in old)})
                passed += v["passed"]
                total += v["total"]
                out.append({"id": i["id"], "summary": summarize(i["type"], i["params"]), **v})
            failed = [{"intent": it["id"], "text": check_text(ck)} for it in out for ck in it["checks"] if not ck["ok"]]
            runtime.add_verify_run(c, key, st.get("run_id"), rid, trigger, len(targets), passed, total, ms, failed)
    accuracy = round(100 * passed / total, 1) if total else None
    unverified = [it["id"] for it in out if not it["total"]]
    left = f"; chưa kiểm chứng (0 phép thử): {', '.join('#' + str(n) for n in unverified)}" if unverified else ""
    if log:
        audit(
            user, "intent", ACTION,
            f"[{label}] {len(targets) - len(unverified)} intent, {passed}/{total} phép thử đạt (độ chính xác {accuracy}%), {ms} ms{left}",
            result="ok" if passed == total else "error", revision_id=rid,
        )
    return {"intents": out, "passed": passed, "total": total, "accuracy": accuracy, "duration_ms": ms,
            "revision": rid, "network_key": key, "unverified": unverified}


def _config_reach(st, key, rid, intents, ids):
    """Phép thử đọc lại cấu hình: netlab-agent so cấu hình thật với kế hoạch -> {("config", id intent): không có điểm lệch nào của intent đó}; đọc lỗi -> None"""
    try:
        drift = monitoring.observe(plan_for(st, key, rid, intents)).get("drift", [])
    except IBNError:
        return {("config", i): None for i in ids}
    bad = {i for d in drift for i in d.get("intents") or ()}
    return {("config", i): i not in bad for i in ids}


def check_text(ck):
    """Câu tiếng Việt cho một phép thử KHÔNG đạt (đã ghép kết quả thật)."""
    if ck.get("kind") in ("path", "bandwidth", "config"):
        return f"{ck['label']}: {ck.get('actual_text')}, mong đợi {ck['expect_text']}"
    if ck["expect"]:
        return f"{ck['src']} ping {ck['dst']}: đáng ra liên lạc được nhưng không liên lạc được"
    return f"{ck['src']} ping {ck['dst']}: bị cấm ({ck['reason']}) nhưng vẫn liên lạc được"


def _field(d, name):
    """Giá trị một trường trong chuỗi match của flow"""
    return dict(x.partition("=")[::2] for x in d.get("match", "").split(",")).get(name, "?")


def describe(d, known=None):
    """Câu tiếng Việt cho một điểm lệch (dạng dữ liệu từ adapter)."""
    k, ids = d["kind"], d.get("intents") or []
    if k == "vlan":
        where = f"Cổng {d['port']} ({d['host']})"
        other = f" — lọt vào phân đoạn của intent #{ids[-1]}" if d["have"] is not None and len(ids) > (d["want"] is not None) else ""
        if d["want"] is None:
            return f"{where} bị gắn VLAN {d['have']} ngoài intent{other}"
        if d["have"] is None:
            return f"{where} mất VLAN {d['want']}: {d['host']} rơi về LAN mặc định"
        return f"{where} đang ở VLAN {d['have']}, mong đợi VLAN {d['want']}{other}"
    if k == "acl" and d.get("purpose") == "queue":
        what = f"Flow xếp lưu lượng {d['src'] or _field(d, 'nw_src')} vào hàng đợi QoS trên {d['switch']}"
        if d["want"] is None:
            return f"{what} thừa"
        return f"{what} thiếu" if d["have"] is None else f"{what} đang là actions={d['have']}, mong đợi {d['want']}"
    if k == "acl":
        pair = f"{d['src'] or _field(d, 'nw_src')} → {d['dst'] or _field(d, 'nw_dst')}"
        if d["want"] is None:
            gone = known is not None and ids and ids[0] not in known
            return f"Luật chặn thừa {pair} trên {d['switch']}" + (f" (của intent #{ids[0]} đã xóa)" if gone else "")
        if d["have"] is None:
            return f"Thiếu luật chặn {pair} trên {d['switch']}"
        if d["have"] != d["want"]:
            return f"Luật chặn {pair} trên {d['switch']} bị sửa thành actions={d['have']}"
        return f"Luật chặn {pair} trên {d['switch']} mang cookie của intent khác"
    if k == "ip":
        return f"{d['host']} đang mang IP {d['have'] or '(trống)'}, mong đợi {d['want']}"
    if k == "route":
        where = f"Router {d['router']}" + (f" ({d['site']})" if d.get("site") else "") + f", luật {d['rule']}"
        if d["want"] is None:
            return f"{where}: luật chọn đường thừa (đưa vào {sdwan.wan_label(d['have'])})"
        if d["have"] is None:
            return f"{where}: thiếu luật chọn đường {sdwan.wan_label(d['want'])}, lưu lượng đi theo định tuyến mặc định"
        return f"{where}: đang đi {sdwan.wan_label(d['have'])}, mong đợi {sdwan.wan_label(d['want'])}"
    if k == "firewall":
        where = f"Tường lửa {d['router']}" + (f" ({d['site']})" if d.get("site") else "")
        if d["have"] is None:
            return f"{where}: {d['rule']}"
        if d["want"]:
            return f"{where}: thiếu luật intent ({d['rule']})"
        gone = known is not None and ids and ids[0] not in known
        return f"{where}: luật intent thừa ({d['rule']})" + (f" của intent #{ids[0]} đã xóa" if gone else "")
    if k == "trunk":
        where = f"Cổng trunk {d['port']} ({d['switch']}" + (f" ↔ {d['peer']}" if d.get("peer") else "") + ")"
        have = trunk_label(d["have"])
        if d["want"] is None:
            return f"{where}: còn danh sách VLAN do hệ thống đặt ({have}) dù không còn VLAN nào cần quản lý"
        if d["missing"]:
            miss = [str(v) for v in d["missing"] if v]
            parts = ([f"VLAN {', '.join(miss)}"] if miss else []) + (["khung không gắn tag"] if 0 in d["missing"] else [])
            return f"{where}: thiếu {' và '.join(parts)} — không đi qua được cổng này (đang mang {have})"
        return f"{where}: đang mang {have}, cần cắt bớt còn {trunk_label(d['want'])}"
    if k == "qos":
        where = f"Cổng {d['port']} ({d['host']})" if d.get("host") else f"Switch {d['port']}"
        have = d["have"] or {}
        cur = f"gửi đi {_mbps(have.get('up'))}, nhận về {_mbps(have.get('down'))}"
        if d["want"] is None:
            return f"{where}: giới hạn băng thông thừa ({cur})"
        return f"{where}: giới hạn băng thông đang là {cur}, mong đợi {d['want']} Mbps mỗi chiều"
    if k == "uplinkqos":
        def queues(q):
            """Chuỗi mô tả các hàng đợi QoS"""
            return ", ".join(f"hàng đợi {n}: {'bảo đảm ' + str(lo) + ' Mbps' if lo else 'không bảo đảm'}, {PRIORITY_LABELS.get(pr, 'ưu tiên thường')}"
                             for n, (lo, pr) in sorted(q.items())) or "chỉ hàng đợi mặc định"
        if not d["want"]:
            return f"Cổng đường lên {d['port']}: hàng đợi QoS thừa ({queues(d['have'] or {})}), đường lên bị giới hạn không cần thiết"
        if d["have"] is None:
            return f"Cổng đường lên {d['port']}: thiếu hàng đợi QoS ({queues(d['want'])})"
        return f"Cổng đường lên {d['port']}: hàng đợi đang là {queues(d['have'])}; mong đợi {queues(d['want'])}"
    if k == "gwacl":
        if not d["want"]:
            return f"Router {d['router']}: luật ACL thừa {d['rule']} (chặn nhầm lưu lượng hợp lệ)"
        return f"Router {d['router']}: thiếu luật ACL {d['rule']} — lưu lượng bị cấm đi qua được"
    if k == "aclchain":
        return f"Router {d['router']}: chuỗi luật ACL không còn / không còn được gọi từ FORWARD — mọi ACL mất tác dụng"
    if k == "gwroute":
        if d["want"] is None:
            return f"Router {d['router']}: tuyến thừa tới {d['dst']} (cổng VLAN {d['have']}) — trả lời ARP thay cho host không được định tuyến"
        if d["have"] is None:
            return f"Router {d['router']}: thiếu tuyến tới {d['dst']} qua cổng VLAN {d['want']} (host mất đường sang VLAN kia)"
        return f"Router {d['router']}: tuyến tới {d['dst']} ra cổng VLAN {d['have']}, mong đợi VLAN {d['want']}"
    if k == "dci":
        where = f"Router biên {d['router']}, VLAN {d['vlan']} (LAN trải nhiều campus)"
        if d["want"] is None:
            return f"{where}: VXLAN thừa (VNI {d['have']['vni']}) không còn LAN nào cần"
        if d["have"] is None:
            return f"{where}: thiếu VXLAN tới {', '.join(d['want']['peers'])} — host của LAN ở các campus mất liên lạc"
        return (f"{where}: VXLAN đang là VNI {d['have']['vni']}, tới {', '.join(d['have']['peers']) or 'không router nào'}"
                f"{'' if d['have']['port'] else ', cổng VLAN chưa gắn bridge'}; mong đợi VNI {d['want']['vni']}, tới "
                f"{', '.join(d['want']['peers'])}")
    if k == "gateway":
        where = f"Router {d['router']}, cổng VLAN {d['vlan']}"
        if d["want"] is None:
            return f"{where}: cổng gateway thừa ({d['have'] or 'không có IP'})"
        if d["have"] is None and not d.get("up"):
            return f"{where}: thiếu gateway {d['want']}"
        return f"{where}: đang là {d['have'] or 'không có IP'}{'' if d.get('up') else ', đang tắt'}, mong đợi {d['want']}"
    if k == "hostroute":
        if d["want"] is None:
            return f"{d['host']} có tuyến thừa tới {d['dst']} qua {d['have']} (đi được sang LAN không được định tuyến)"
        if d["have"] is None:
            return f"{d['host']} thiếu tuyến tới {d['dst']} qua gateway {d['want']}"
        return f"{d['host']} đi tới {d['dst']} qua {d['have']}, mong đợi qua gateway {d['want']}"
    if k == "vni":
        if d["want"] is None:
            return f"{d['vtep']}: VNI {d['have']} (VLAN {d['vlan']}) không còn intent nào dùng"
        if d["have"] is None:
            return f"{d['vtep']}: thiếu VNI {d['want']} cho VLAN {d['vlan']} — phân đoạn không thông giữa các leaf"
        return f"{d['vtep']}: VLAN {d['vlan']} đang dùng VNI {d['have']}, mong đợi VNI {d['want']}"
    if k == "sdn":
        return f"Switch {d['switch']} ({d.get('device')}) thiếu flow nền trên ONOS ({d['want']}): switch không chuyển gói nào"
    if k == "node":
        if not d["want"]:
            return f"Thiết bị {d['name']} không còn trong cấu hình nhưng vẫn ở trong mạng"
        return f"Thiết bị {d['name']} khác kế hoạch" if d["have"] else f"Thiếu thiết bị {d['name']}"
    return str(d)


def _mbps(v):
    """Mbps -> chuỗi, 0 là không giới hạn"""
    return f"{v:g} Mbps" if v else "không giới hạn"


def describe_all(drift, intents):
    """Thêm câu mô tả và nhãn mức nghiêm trọng cho các điểm lệch (giữ nguyên dữ liệu gốc)."""
    known = {i["id"] for i in intents}
    return [{**d, "text": describe(d, known), "severity_label": SEVERITY.get(d["severity"], d["severity"])} for d in drift or []]


def attribute(items, intents):
    """Chia các điểm lệch (đã mô tả) theo intent còn trong cấu hình; điểm lệch không thuộc intent nào"""
    known = {i["id"] for i in intents}
    per, net = {}, []
    for d in items:
        ids = [i for i in d.get("intents") or [] if i in known]
        for i in ids:
            per.setdefault(i, []).append(d)
        if not ids:
            net.append(d)
    return per, net


def summary(items):
    """Tóm tắt các điểm lệch (đã mô tả): số lượng theo mức và vài điểm đầu."""
    if not items:
        return "cấu hình trên switch khớp với phiên bản đã triển khai"
    count = {}
    for d in items:
        count[d["severity"]] = count.get(d["severity"], 0) + 1
    by = ", ".join(f"{SEVERITY[s]} {count[s]}" for s in ("high", "medium", "low") if s in count)
    head = "; ".join(d["text"] for d in items[:3]) + ("; ..." if len(items) > 3 else "")
    return f"{len(items)} điểm lệch ({by}): {head}"


def explain(result):
    """Thêm câu mô tả cho phần còn lệch trong kết quả áp dụng (orchestrator) trước khi trả cho website."""
    if result and result.get("drift"):
        intents, _ = store.current_intents(result["network_key"])
        result["drift"] = describe_all(result["drift"], intents)
    return result


def intent_state(status, message, drift, verify_result, checked, gaps=()):
    """Trạng thái tuân thủ của một intent trên mạng đang chạy, kèm lý do"""
    checks = (verify_result or {}).get("checks", [])
    pings = [c for c in checks if c.get("kind") not in ("path", "bandwidth")]
    leak = [c for c in pings if not c["ok"] and not c["expect"]]
    lost = [c for c in pings if not c["ok"] and c["expect"]]
    lost += [c for c in checks if c.get("kind") in ("path", "bandwidth") and not c["ok"]]
    reasons = [d["text"] for d in drift] + list(gaps)
    reasons += [f"{c['src']} ping {c['dst']}: bị cấm nhưng vẫn liên lạc được" for c in leak]
    reasons += [check_text(c) for c in lost]
    if status == "failed":
        state = "violated"
        reasons.insert(0, f"Áp dụng lỗi: {message or 'chưa có cấu hình trên mạng'}")
    elif leak or any(d["severity"] == "high" for d in drift):
        state = "violated"
    elif drift or lost or gaps:
        state = "degraded"
    elif checks:
        state = "compliant"
    else:
        state = "unverified" if checked or verify_result else "unknown"
        reasons += [NO_CHECK] if state == "unverified" else []
    return {"state": state, "label": STATES[state], "reasons": reasons, "drift": drift}


def check_config(st, key):
    """Giám sát (5.2.1) + đánh giá (5.2.2): netlab-agent đọc cấu hình thật và so với phiên bản đã triển khai lên lần"""
    check_agent(st)
    ref = deployed(st, key)
    if ref is None:
        raise IBNError(400, "Chưa áp dụng cấu hình lên lần chạy mạng này nên chưa có chuẩn để đối chiếu.")
    intents, rid = ref
    try:
        resp = monitoring.observe(plan_for(st, key, rid, intents))
    except IBNError as e:
        with db() as c:
            runtime.save_check(c, key, None, e.detail)
        raise
    drift = resp.get("drift", [])
    with db() as c:
        streak = runtime.save_check(c, key, drift)
    return {"revision": rid, "intents": intents, "drift": drift, "fix": resp.get("fix", []), "streak": streak,
            "duration_ms": resp.get("duration_ms")}


def check_now(user):
    """Người dùng bấm "Đối chiếu cấu hình": đọc cấu hình thật, so với phiên bản đã triển khai, ghi nhật ký."""
    st, key, why = running_network()
    if why:
        raise IBNError(400, why)
    label = network_label(key)
    with LOCK:
        try:
            r = check_config(st, key)
        except IBNError as e:
            audit(user, "assurance", ACTION_CHECK, f"[{label}] lỗi: {e.detail}", result="error")
            raise
    items = describe_all(r["drift"], r["intents"])
    audit(user, "assurance", ACTION_CHECK, f"[{label}] phiên bản #{r['revision']}: {summary(items)}, {r['duration_ms']} ms",
          result="error" if items else "ok", revision_id=r["revision"])
    return {"network": label, "network_key": key, "revision": r["revision"], "drift": items, "fix": r["fix"],
            "duration_ms": r["duration_ms"], "time": time.time()}


def trunk_label(vlans):
    """Danh sách VLAN của cổng trunk dạng chữ (None = mọi VLAN)."""
    return _trunk_label(None if vlans is None else set(vlans))
