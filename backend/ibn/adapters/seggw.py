import ipaddress
import re

from . import firewall, router, services

EDGE_ZONES = ("dmz",) + firewall.REMOTE + firewall.TRUST
PROTO = 27
CHAIN = "IBN_SEG"
TAG = router.INTENT_TAG
JUMP_TAG = "ibnsegjump"
ACL_TAG = "ibnsegacl"
DSCP_TAG = "ibnsegqos"

_LINK = re.compile(r"^\d+:\s+(\S+?)(?:@\S+)?:\s+<([^>]*)>")
_ADDR = re.compile(r"^\d+:\s+(\S+)\s+inet\s+(\S+)")
_ROUTE = re.compile(r"^(\d+\.\d+\.\d+\.\d+)(/\d+)?\s+dev\s+(\S+)")
_NETCONF = re.compile(r"^\s*ipv4\s+(?:dev\s+)?(\S+)\s.*?\bproxy_neigh\s+(on|off)\b")
_DEFAULT = re.compile(r"^default\s+via\s+(\d+\.\d+\.\d+\.\d+)")
_BRIDGE = re.compile(r"^dci(\d+)$")
_PNEIGH = re.compile(r"^(\d+\.\d+\.\d+\.\d+)\s+dev\s+(\S+)\s.*\bproxy\b")


def subif(dev, vlan):
    """Tên cổng con VLAN của một phân đoạn intent trên router site: <cổng LAN>.<VLAN>"""
    return f"{dev}.{int(vlan)}"


def gateway_of(ip):
    """IP gateway của LAN (địa chỉ đầu tiên của dải) từ IP một máy trong LAN: "10.1.20.11/24" -> "10.1.20.1/24"."""
    net = ipaddress.ip_interface(ip).network
    return f"{next(net.hosts())}/{net.prefixlen}"


def _proxy(dev, on=True):
    """Lệnh bật / tắt proxy ARP trên một cổng"""
    return ["sysctl", "-qw", f"net.ipv4.conf.{services.sysctl_dev(dev)}.proxy_arp={1 if on else 0}"]


def seg_commands(dev, vlan, ip, cur):
    """Lệnh đưa cổng con của một phân đoạn về đúng: ip None là phân đoạn VLAN (không IP, proxy ARP), có ip là gateway của LAN; cur là trạng thái đang có hoặc None"""
    sub = subif(dev, vlan)
    out = [] if cur else [["ip", "link", "add", "link", dev, "name", sub, "type", "vlan", "id", str(int(vlan))]]
    if cur and cur.get("ip") and cur["ip"] != ip:
        out.append(["ip", "addr", "flush", "dev", sub])
    if ip and (not cur or cur.get("ip") != ip):
        out.append(["ip", "addr", "add", ip, "dev", sub])
    if not cur or (cur.get("proxy") is not None and cur["proxy"] != (ip is None)):
        out.append(_proxy(sub, ip is None))
    if not cur or not cur.get("up"):
        out.append(["ip", "link", "set", "dev", sub, "up"])
    return out


def core_commands(dev, vlan, ip, cur, keep=()):
    """Lệnh đưa cổng con của phân đoạn trên switch lõi lớp 3 về đúng cấu hình; keep: gateway ảo do VRRP giữ thì để yên"""
    sub, have = subif(dev, vlan), list((cur or {}).get("addrs") or ())
    out = [] if cur else [["ip", "link", "add", "link", dev, "name", sub, "type", "vlan", "id", str(int(vlan))]]
    out += [["ip", "addr", "del", a, "dev", sub] for a in have if a != ip and a not in keep]
    if ip and ip not in have:
        out.append(["ip", "addr", "add", ip, "dev", sub])
    if not cur:
        out.append(["sysctl", "-qw", f"net.ipv4.conf.{services.sysctl_dev(sub)}.rp_filter=1"])
    if not cur or cur.get("proxy"):
        out.append(_proxy(sub, False))
    if not cur or not cur.get("up"):
        out.append(["ip", "link", "set", "dev", sub, "up"])
    return out


def pneigh(ip, sub, on=True):
    """Lệnh thêm / bỏ một địa chỉ mà cổng con trả lời ARP thay (hai VLAN có intent định tuyến nhưng máy cùng dải IP gốc)"""
    return ["ip", "neigh", "replace" if on else "del", "proxy", ip, "dev", sub]


def pneigh_read_argv():
    """Lệnh đọc các địa chỉ đang trả lời ARP thay"""
    return ["ip", "-4", "neigh", "show", "proxy"]


def parse_pneigh(dev, static, text):
    """Kết quả pneigh_read_argv -> {(địa chỉ, cổng con)} trên các cổng con của phân đoạn intent"""
    pre, out = f"{dev}.", set()
    for line in (text or "").splitlines():
        m = _PNEIGH.match(line.strip() + " ")
        if m and m.group(2).startswith(pre) and m.group(2)[len(pre):].isdigit() and int(m.group(2)[len(pre):]) not in static:
            out.add((m.group(1), m.group(2)))
    return out


def seg_del(dev, vlan):
    """Lệnh gỡ cổng con của phân đoạn"""
    return [["ip", "link", "del", "dev", subif(dev, vlan)]]


def host_route(ip, dev, vlan):
    """Tuyến /32 từ router site tới một máy của phân đoạn VLAN, ra cổng con của phân đoạn"""
    return ["ip", "route", "replace", f"{ip.split('/')[0]}/32", "dev", subif(dev, vlan), "proto", str(PROTO)]


def host_routes(segs):
    """Các tuyến /32 tới từng máy của những phân đoạn VLAN (phân đoạn LAN có IP riêng nên không cần) -> {đích: VLAN}"""
    return {dst: v for v, seg in segs.items() if seg["ip"] is None and not seg.get("bridge") for dst in seg["hosts"]}


def host_route_del(dst):
    """Lệnh xóa tuyến /32 do phân đoạn tạo"""
    return ["ip", "route", "del", dst, "proto", str(PROTO)]


def proxy_read_argv(dev, vlan):
    """Lệnh đọc thẳng proxy_arp của cổng con (kernel không phải lúc nào cũng báo proxy_neigh trong ip netconf)"""
    return ["sysctl", "-n", f"net.ipv4.conf.{services.sysctl_dev(subif(dev, vlan))}.proxy_arp"]


def read_argv():
    """Lệnh đọc cổng, địa chỉ, proxy ARP và tuyến /32 của phân đoạn trên router site"""
    return [["ip", "-o", "link", "show"], ["ip", "-4", "-o", "addr", "show"], ["ip", "-4", "netconf", "show"],
            ["ip", "-4", "route", "show", "proto", str(PROTO)]]


def parse_state(dev, static, link_text, addr_text, netconf_text, route_text):
    """Kết quả read_argv -> trạng thái cổng LAN, cổng con từng VLAN, tuyến /32 và bridge; static: bỏ qua VLAN có sẵn trong sơ đồ"""
    pre = f"{dev}."
    segs, parent = {}, False
    for line in (link_text or "").splitlines():
        m = _LINK.match(line.strip())
        if m and m.group(1) == dev:
            parent = "UP" in m.group(2).split(",")
        if not m or " master " in line or not m.group(1).startswith(pre) or not m.group(1)[len(pre):].isdigit():
            continue
        if int(m.group(1)[len(pre):]) not in static:
            segs[int(m.group(1)[len(pre):])] = {"ip": None, "addrs": [], "up": "UP" in m.group(2).split(","), "proxy": None}
    bridges = {}
    for line in (addr_text or "").splitlines():
        m = _ADDR.match(line.strip())
        if not m:
            continue
        b = _BRIDGE.match(m.group(1))
        if b:
            bridges.setdefault(int(b.group(1)), m.group(2))
        elif m.group(1).startswith(pre) and m.group(1)[len(pre):].isdigit():
            seg = segs.get(int(m.group(1)[len(pre):]))
            if seg is not None:
                seg["ip"] = seg["ip"] or m.group(2)
                seg["addrs"].append(m.group(2))
    for line in (netconf_text or "").splitlines():
        m = _NETCONF.search(line)
        if m and m.group(1).startswith(pre) and m.group(1)[len(pre):].isdigit():
            seg = segs.get(int(m.group(1)[len(pre):]))
            if seg is not None:
                seg["proxy"] = m.group(2) == "on"
    routes = {}
    for line in (route_text or "").splitlines():
        m = _ROUTE.match(line.strip())
        if m and m.group(2) in (None, "/32") and m.group(3).startswith(pre) and m.group(3)[len(pre):].isdigit():
            routes[f"{m.group(1)}/32"] = int(m.group(3)[len(pre):])
    return {"segs": segs, "routes": routes, "bridges": bridges, "parent": parent}


def addr_read_argv():
    """Lệnh đọc mọi địa chỉ IPv4 của router"""
    return ["ip", "-4", "-o", "addr", "show"]


def parse_addrs(text):
    """Kết quả addr_read_argv -> {(địa chỉ/prefix, cổng)}"""
    return {(m.group(2), m.group(1)) for m in (_ADDR.match(line.strip()) for line in (text or "").splitlines()) if m}


def default_via(text):
    """Kết quả 'ip -4 route show default' -> IP gateway mặc định hoặc None"""
    for line in (text or "").splitlines():
        m = _DEFAULT.match(line.strip())
        if m:
            return m.group(1)
    return None


def _rule(*spec):
    """Lệnh thêm một luật vào cuối chuỗi IBN_SEG"""
    return ["iptables", "-w", "-A", CHAIN, *spec]


def zone_rules(view, model, devs_by_zone):
    """Luật vùng cho cổng con phân đoạn ở router có tường lửa vùng: cổng con thuộc vùng của máy trong phân đoạn, theo đúng các chính sách của vùng đó"""
    ends = firewall.endpoints(view, model)
    out = []
    for zone, devs in sorted(devs_by_zone.items()):
        mine = {**{z: e for z, e in ends.items() if z != zone}, zone: [(d, None) for d in devs]}
        for p in firewall.POLICIES:
            if p.get("vip") or (zone not in p["src"] and zone not in p["dst"]):
                continue
            for argv in firewall.policy_rules(p, mine):
                if any(d in argv for d in devs):
                    out.append(_rule(*argv[4:]))
    return out


def shared_rules(view, model, ends_by_zone, shared):
    """Luật vùng trên switch lõi giữa phân đoạn intent và các vùng dùng chung như Server Farm, theo chính sách của vùng gốc"""
    ends = {z: e for z, e in firewall.endpoints(view, model).items() if z in shared}
    out = []
    for zone, mine in sorted(ends_by_zone.items()):
        devs = {d for d, _ in mine}
        for p in firewall.POLICIES:
            if p.get("vip") or (zone not in p["src"] and zone not in p["dst"]):
                continue
            out += [_rule(*argv[4:]) for argv in firewall.policy_rules(p, {**ends, zone: mine}) if any(d in argv for d in devs)]
    return out


def _established():
    """Luật của chuỗi IBN_SEG đứng ngay sau các luật ACL: gói của kết nối đã mở đi tiếp như cũ"""
    return _rule("-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED", "-m", "comment", "--comment", TAG, "-j", "RETURN")


def pair_rules(devs, pair):
    """Luật cho hai phân đoạn có intent định tuyến mở kết nối tới nhau, mỗi chiều một luật"""
    a, b = pair
    return [_rule("-i", devs[x], "-o", devs[y], "-m", "comment", "--comment", TAG, "-j", "ACCEPT") for x, y in ((a, b), (b, a))]


def core_rules(dev, devs, pairs=(), acl=(), shared=(), hairpin=()):
    """Luật chuỗi IBN_SEG trên switch lõi lớp 3: ACL, relay DHCP, cặp được định tuyến, vùng dùng chung, rồi cách ly phân đoạn"""
    out = [acl_rule(k) for k in sorted(acl, key=str)] + [_established()]
    out.append(_rule("-p", "udp", "--sport", "67", "--dport", "67", "-m", "comment", "--comment", TAG, "-j", "ACCEPT"))
    for pair in sorted(pairs):
        out += pair_rules(devs, pair)
    out += [_rule("-i", devs[v], "-o", devs[v], "-m", "comment", "--comment", TAG, "-j", "ACCEPT") for v in sorted(hairpin)]
    out += list(shared)
    for v in sorted(devs):
        out += [_rule("-i", devs[v], "-o", f"{dev}.+", "-m", "comment", "--comment", TAG, "-j", "DROP"),
                _rule("-i", f"{dev}.+", "-o", devs[v], "-m", "comment", "--comment", TAG, "-j", "DROP")]
    return out


def edge_rules(view, model, nets):
    """Luật chuỗi IBN_SEG trên router biên của trụ sở cho các dải LAN của intent, theo chính sách của vùng gốc"""
    ends = firewall.endpoints(view, model)
    partners = {z: e for z, e in ends.items() if z in EDGE_ZONES}
    out = [_established()] if nets else []
    for net, zone in sorted(nets.items()):
        own = {z["net"] for z in view.get("zones") or () if z["zone"] == zone}
        mine = [(d, net) for d, n in ends.get(zone, ()) if n in own]
        for p in firewall.POLICIES:
            if p.get("vip") or (zone not in p["src"] and zone not in p["dst"]):
                continue
            out += [_rule(*argv[4:]) for argv in firewall.policy_rules(p, {**partners, zone: mine}) if net in argv]
        out += [_rule(flag, net, "-m", "comment", "--comment", TAG, "-j", "DROP") for flag in ("-s", "-d")]
    return out


def mixed_vlans(segs):
    """Các VLAN của intent có máy thuộc hơn một dải /24 (gộp máy của hai phòng ban): các máy này liên lạc với nhau qua chính cổng con của VLAN"""
    return {v for v, seg in segs.items() if len({ipaddress.ip_network(h).supernet(new_prefix=24) for h in seg["hosts"]}) > 1}


def chain_rules(dev, devs, pairs=(), acl=(), zoned=(), hairpin=()):
    """Luật chuỗi IBN_SEG của một router site: ACL, kết nối đã mở, cặp được định tuyến, cách ly phân đoạn, rồi luật vùng; devs: VLAN -> cổng lớp 3"""
    out = [acl_rule(k) for k in sorted(acl, key=str)] + [_established()]
    for pair in sorted(pairs):
        out += pair_rules(devs, pair)
    out += [_rule("-i", devs[v], "-o", devs[v], "-m", "comment", "--comment", TAG, "-j", "ACCEPT") for v in sorted(hairpin)]
    lan = f"{dev}+"
    for v in sorted(devs):
        d = devs[v]
        others = [lan] + [devs[x] for x in sorted(devs) if x != v and not devs[x].startswith(f"{dev}.")]
        for o in others:
            out += [_rule("-i", d, "-o", o, "-m", "comment", "--comment", TAG, "-j", "DROP"),
                    _rule("-i", o, "-o", d, "-m", "comment", "--comment", TAG, "-j", "DROP")]
    return out + list(zoned)


def acl_rule(key):
    """Luật chặn của intent ACL trong chuỗi IBN_SEG (khóa giống gateway.acl_key)"""
    iid, src, dst, proto, port = key
    spec = ["-s", src, "-d", dst] + (["-p", proto] if proto else []) + (["--dport", port] if port else [])
    return _rule(*spec, "-m", "conntrack", "--ctdir", "ORIGINAL", "-m", "comment", "--comment", f"{ACL_TAG}{iid}", "-j", "DROP")


def chain_read_argv():
    """Lệnh đọc chuỗi FORWARD và chuỗi IBN_SEG (chuỗi chưa có thì lệnh thứ hai lỗi)"""
    return [["iptables", "-w", "-S", "FORWARD"], ["iptables", "-w", "-S", CHAIN]]


def parse_chain(forward_text, chain_text):
    """Đọc chuỗi IBN_SEG -> {"jump": luật nhảy đứng đúng chỗ (None: chưa), "pos": vị trí chèn luật nhảy, "rules": số luật, None nếu chưa có chuỗi}"""
    lines = [l.strip() for l in (forward_text or "").splitlines() if l.strip().startswith("-A FORWARD")]
    at = next((i for i, l in enumerate(lines) if re.search(rf"-j {CHAIN}(\s|$)", l)), None)
    est = next((i for i, l in enumerate(lines) if f"--comment {firewall.EST_TAG}" in l), None)
    jump = False if at is None else True if est is None or at < est else None
    pos = 2 if lines and re.search(rf"-j {firewall.IBN_CHAIN}(\s|$)", lines[0]) else 1
    rules = None if chain_text is None else sum(1 for l in chain_text.splitlines() if l.strip().startswith(f"-A {CHAIN} "))
    return {"jump": jump, "pos": pos, "rules": rules}


def chain_sync(rules, state, force=False):
    """Lệnh đưa chuỗi IBN_SEG về đúng luật mong muốn: dựng lại cả chuỗi khi khác số luật hoặc khi force; không còn luật thì gỡ chuỗi"""
    jump_spec = ["-m", "comment", "--comment", JUMP_TAG, "-j", CHAIN]
    if not rules:
        out = [["iptables", "-w", "-D", "FORWARD", *jump_spec]] if state["jump"] is not False else []
        return out + ([["iptables", "-w", "-F", CHAIN], ["iptables", "-w", "-X", CHAIN]] if state["rules"] is not None else [])
    out = [["iptables", "-w", "-N", CHAIN]] if state["rules"] is None else []
    if force or state["rules"] != len(rules):
        out += [["iptables", "-w", "-F", CHAIN]] + [list(r) for r in rules]
    if state["jump"] is None:
        out.append(["iptables", "-w", "-D", "FORWARD", *jump_spec])
    if not state["jump"]:
        out.append(["iptables", "-w", "-I", "FORWARD", str(state["pos"]), *jump_spec])
    return out


def dscp_rules(sub):
    """Luật đánh dấu DSCP cho cổng con phân đoạn (giống cổng phía LAN của router), không kèm -A / -D"""
    out = [["-i", sub, "-m", "comment", "--comment", DSCP_TAG, "-j", "DSCP", "--set-dscp", "0"]]
    for name, proto, ports, cls in services.DSCP_MARKS:
        out.append(["-i", sub, "-p", proto, "-m", "multiport", "--ports", ports, "-m", "comment", "--comment", DSCP_TAG,
                    "-j", "DSCP", "--set-dscp-class", cls])
    return out


def mangle(action, spec):
    """Lệnh thêm (-A), kiểm (-C) hoặc xóa (-D) một luật bảng mangle chuỗi PREROUTING"""
    return ["iptables", "-w", "-t", "mangle", action, "PREROUTING", *spec]


def nat_rule(action, net, dev):
    """Lệnh thêm / kiểm / xóa luật NAT ra Internet cho dải LAN của intent qua cổng WAN dev"""
    return ["iptables", "-w", "-t", "nat", action, "POSTROUTING", "-o", dev, "-s", net, "!", "-d", router.ENTERPRISE,
            "-m", "comment", "--comment", TAG, "-j", "MASQUERADE"]
