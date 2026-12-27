import ipaddress
import re

WAN_TYPES = ("mpls", "internet", "lte")
WAN_LABELS = {"mpls": "MPLS", "internet": "Internet", "lte": "LTE/4G"}
TABLES = {"mpls": 101, "internet": 102, "lte": 103}
PREFERENCE = ("mpls", "internet", "lte")
COMBO_BASE = 110
WAN_BITS = {"mpls": 1, "internet": 2, "lte": 4}
MAX_WEIGHT = 256
MAX_DELAY_MS, MAX_JITTER_MS = 2000, 1000
DIA_WANS = ("internet", "lte")
DIA_METRIC = {"internet": 100, "lte": 200}
TUNNELS = {"mpls": "gre-mpls", "internet": "gre-inet", "lte": "gre-lte"}
BACKUP_TABLE, BACKUP_RULE, BACKUP_METRIC = "120", "5000", "500"
MGMT_TABLE, MGMT_RULE = "122", "4950"
FALLBACK_METRIC = "1000"
TUNNEL_TTL = "64"
UNDERLAY_BLOCK = 24
INTENT_TAG = "ibnseg"
PUBLIC_ADDRS = ("203.0.113.10/32", "203.0.113.53/32")
DIA_TARGET = PUBLIC_ADDRS[0].split("/")[0]
ENTERPRISE = "10.0.0.0/8"

_PING_STATS = re.compile(r"(\d+) packets transmitted, (\d+) (?:packets )?received")
_PING_RTT = re.compile(r"= [\d.]+/([\d.]+)/[\d.]+/([\d.]+) ms")


def lan_of(ip_prefix):
    """"10.1.0.1/24" -> "10.1.0.0/24" (dải LAN của site, từ IP cổng LAN của router)."""
    return str(ipaddress.ip_interface(ip_prefix).network)


def nat_argv(site, net, dev):
    """Lệnh NAT ra Internet qua cổng dev cho một dải của site; dải do intent tạo mang chú thích INTENT_TAG để xóa intent thì gỡ được"""
    tag = ["-m", "comment", "--comment", INTENT_TAG] if net in (site.get("intent_nets") or ()) else []
    return ["iptables", "-t", "nat", "-A", "POSTROUTING", "-o", dev, "-s", net, "!", "-d", ENTERPRISE, *tag, "-j", "MASQUERADE"]


def site_nets(site):
    """Các dải phía LAN của một site (dải LAN chính trước, rồi dải các vùng như Server Farm, DMZ, cuối cùng dải LAN do intent tạo mà router site làm gateway)."""
    nets = list(site.get("nets") or [site["lan"]])
    return nets + [n for n in site.get("intent_nets") or () if n not in nets]


def branches(model):
    """Các site không phải hub, theo thứ tự tên."""
    return sorted(s for s, v in model["sites"].items() if not v["hub"])


def common_wans(a, b):
    """Loại WAN mà cả hai site cùng có, theo thứ tự ưu tiên mặc định."""
    return [w for w in PREFERENCE if w in a["wans"] and w in b["wans"]]


def path_members(value):
    """Đường đi dạng chữ ("mpls" hoặc nhóm chia tải "mpls+internet") -> danh sách loại WAN theo thứ tự ưu tiên mặc"""
    parts = str(value or "").split("+")
    if not parts or any(p not in WAN_TYPES for p in parts) or len(set(parts)) != len(parts):
        raise ValueError("Loại đường WAN không hợp lệ")
    return [w for w in PREFERENCE if w in parts]


def path_value(wans):
    """Danh sách loại WAN -> đường đi dạng chữ chuẩn (theo thứ tự ưu tiên mặc định, nối bằng "+")."""
    return "+".join(w for w in PREFERENCE if w in set(wans))


def table_of(value):
    """Bảng định tuyến của một đường đi: một loại WAN -> bảng riêng của nó; nhóm -> bảng chia tải của nhóm."""
    wans = path_members(value)
    return TABLES[wans[0]] if len(wans) == 1 else COMBO_BASE + sum(WAN_BITS[w] for w in wans)


def combos():
    """Mọi nhóm từ hai loại WAN trở lên (mỗi nhóm một bảng chia tải), theo thứ tự ưu tiên."""
    out = []
    for mask in range(1, 8):
        wans = [w for w in PREFERENCE if mask & WAN_BITS[w]]
        if len(wans) >= 2:
            out.append(wans)
    return out


def _weight(a, b, w):
    """Trọng số chia tải của đường w giữa hai site: băng thông khai báo nhỏ hơn của hai đoạn (đường hẹp nhất)"""
    bws = [s["wans"][w].get("bw") for s in (a, b)]
    if any(not isinstance(x, (int, float)) or x <= 0 for x in bws):
        return 1
    return max(1, min(MAX_WEIGHT, round(min(bws))))


def wan_entry(w, dev, ip, provider, provider_ip=None, overlay=None, bw=None):
    """Một đường WAN của site trong mô hình: cổng, IP, nút nhà mạng; nhà mạng là router (provider_ip) và có overlay thì thêm đường hầm GRE"""
    out = {"dev": dev, "ip": ip, "switch": provider}
    if isinstance(bw, (int, float)) and bw > 0:
        out["bw"] = bw
    if provider_ip:
        out["nh"] = provider_ip
    if provider_ip and overlay:
        itf = ipaddress.ip_interface(overlay)
        out.update(tun=TUNNELS[w], overlay=str(itf.ip), overlay_cidr=str(itf))
    return out


def owner(site, w):
    """Router giữ đường WAN w của site: router dự phòng nếu đường đó nối vào nó, còn lại router chính"""
    return site["wans"][w].get("router") or site["router"]


def own_wans(site, name):
    """Các đường WAN nối vào router name của site -> {loại: thông tin}"""
    return {w: v for w, v in site["wans"].items() if owner(site, w) == name}


def tunneled(me, other, w):
    """Hai site nối nhau qua đường w bằng đường hầm GRE (cả hai cùng có địa chỉ overlay trên đường đó)"""
    return bool(me["wans"][w].get("tun") and other["wans"][w].get("overlay"))


def hop(me, other, w):
    """(bước kế tiếp, cổng ra) để router chính của site me tới site other qua đường w"""
    if owner(me, w) != me["router"]:
        tr = me["ha"]["transit"]
        return tr["peer_ip"], tr["dev"]
    if tunneled(me, other, w):
        return other["wans"][w]["overlay"], me["wans"][w]["tun"]
    return other["wans"][w]["ip"], me["wans"][w]["dev"]


def own_hop(me, other, w):
    """(bước kế tiếp, cổng ra) từ router đang giữ đường w của site me tới site other qua chính đường đó"""
    if tunneled(me, other, w):
        return other["wans"][w]["overlay"], me["wans"][w]["tun"]
    return other["wans"][w]["ip"], me["wans"][w]["dev"]


def peer_addr(me, other, w):
    """Địa chỉ của site other mà site me ping / định tuyến tới qua đường w"""
    return hop(me, other, w)[0]


def tunnel_commands(me, name=None):
    """Lệnh tạo đường hầm GRE nhiều điểm trên mỗi đường WAN có overlay của router name (mặc định router chính) ở site me"""
    cmds = []
    mine = own_wans(me, name or me["router"])
    for w in PREFERENCE:
        v = mine.get(w)
        if not v or not v.get("tun"):
            continue
        cmds += [["ip", "link", "add", v["tun"], "type", "gre", "local", v["ip"], "ttl", TUNNEL_TTL],
                 ["ip", "addr", "replace", v["overlay_cidr"], "dev", v["tun"]],
                 ["ip", "link", "set", "dev", v["tun"], "up"],
                 ["sysctl", "-qw", f"net.ipv4.conf.{v['tun']}.rp_filter=0"]]
    if cmds:
        mangle = ["iptables", "-w", "-t", "mangle"]
        cmds += [mangle + ["-F", "FORWARD"],
                 mangle + ["-A", "FORWARD", "-p", "tcp", "--tcp-flags", "SYN,RST", "SYN", "-j", "TCPMSS", "--clamp-mss-to-pmtu"]]
    return cmds


def peer_commands(me, other):
    """Lệnh trên router của site me để tới site other: tuyến underlay, ánh xạ overlay -> IP WAN, tuyến tới các dải ở mọi bảng"""
    shared = common_wans(me, other)
    cmds = _underlay(me, other, [w for w in shared if owner(me, w) == me["router"]])
    for dst in site_nets(other):
        for w in shared:
            cmds.append(_route(dst, *hop(me, other, w), TABLES[w]))
        for group in combos():
            use = [w for w in group if w in shared]
            if not use:
                continue
            table = COMBO_BASE + sum(WAN_BITS[w] for w in group)
            if len(use) == 1:
                cmds.append(_route(dst, *hop(me, other, use[0]), table))
            else:
                cmds.append(_multipath(dst, [(*hop(me, other, w), _weight(me, other, w)) for w in use], table))
        if shared:
            cmds.append(_route(dst, *hop(me, other, shared[0])) + ["metric", FALLBACK_METRIC])
    return cmds


def _underlay(me, other, wans):
    """Tuyến tới IP WAN của site other qua nhà mạng và ánh xạ overlay -> IP WAN trên đường hầm GRE, cho các đường wans của site me"""
    cmds = []
    for w in wans:
        if tunneled(me, other, w):
            mine, theirs = me["wans"][w], other["wans"][w]
            cmds += [["ip", "route", "replace", f"{theirs['ip']}/32", "via", mine["nh"], "dev", mine["dev"], "metric", FALLBACK_METRIC],
                     ["ip", "neigh", "replace", theirs["overlay"], "lladdr", theirs["ip"], "dev", mine["tun"], "nud", "permanent"]]
    return cmds


def backup_peer_commands(me, other):
    """Lệnh trên router dự phòng của site me để tới site other qua đường WAN của nó"""
    b = me["ha"]["backup"]
    mine = [w for w in common_wans(me, other) if owner(me, w) == b]
    if not mine:
        return []
    cmds = _underlay(me, other, mine)
    for dst in site_nets(other):
        via, dev = own_hop(me, other, mine[0])
        cmds += [_route(dst, via, dev, BACKUP_TABLE), _route(dst, via, dev) + ["metric", BACKUP_METRIC]]
    return cmds


def mgmt_return(me):
    """Lệnh để router dự phòng trả lời VLAN quản trị thẳng qua switch lõi lớp 3 thay vì vòng qua router chính -> [argv]"""
    l3, ha = me.get("l3") or {}, me["ha"]
    net = next((s["net"] for s in l3.get("segments") or () if s["zone"] == "mgmt"), None)
    if not net or not l3.get("cores"):
        return []
    ip = str(ipaddress.ip_network(me["lan"], strict=False).network_address + ha["host"])
    return [_route(net, l3["cores"][0]["ip"], ha["lan_dev"], MGMT_TABLE), ["ip", "rule", "del", "pref", MGMT_RULE],
            ["ip", "rule", "add", "pref", MGMT_RULE, "from", ip, "to", net, "iif", "lo", "lookup", MGMT_TABLE]]


def backup_commands(model, site):
    """Lệnh cấu hình router dự phòng của các site có hai router biên -> {router dự phòng: [argv]}"""
    me = model["sites"][site]
    b, tr = me["ha"]["backup"], me["ha"]["transit"]
    mine = own_wans(me, b)
    cmds = [["sysctl", "-qw", "net.ipv4.ip_forward=1"], ["sysctl", "-qw", "net.ipv4.conf.all.rp_filter=0"],
            ["sysctl", "-qw", f"net.ipv4.conf.{tr['peer_dev']}.rp_filter=0"],
            ["sysctl", "-qw", "net.ipv4.conf.all.ignore_routes_with_linkdown=1"]]
    cmds += [["sysctl", "-qw", f"net.ipv4.conf.{v['dev']}.rp_filter=0"] for v in mine.values()]
    cmds += tunnel_commands(me, b)
    for other_name, other in sorted(model["sites"].items()):
        if other_name != site:
            cmds += backup_peer_commands(me, other)
    cmds += [["ip", "route", "replace", "throw", n, "table", BACKUP_TABLE] for n in site_nets(me)]
    cmds += [["ip", "rule", "del", "pref", BACKUP_RULE],
             ["ip", "rule", "add", "pref", BACKUP_RULE, "iif", tr["peer_dev"], "lookup", BACKUP_TABLE]]
    cmds += mgmt_return(me)
    isp = model.get("internet")
    dia = [w for w in DIA_WANS if isp and w in isp["gw"] and w in mine and mine[w].get("nh")]
    for w in dia:
        cmds += [["ip", "route", "replace", "default", "via", mine[w]["nh"], "dev", mine[w]["dev"], "metric", str(DIA_METRIC[w])],
                 ["ip", "route", "replace", "default", "via", mine[w]["nh"], "dev", mine[w]["dev"], "table", BACKUP_TABLE]]
    if dia:
        cmds.append(["iptables", "-t", "nat", "-F", "POSTROUTING"])
        cmds += [nat_argv(me, net, mine[w]["dev"]) for w in dia for net in site_nets(me)]
    return {b: cmds}


def provider_commands(model):
    """Lệnh cấu hình router nhà mạng và nút Internet: chuyển tiếp, tuyến mặc định, tuyến về dải của từng nhà mạng"""
    out = {}
    providers = model.get("providers") or {}
    for name, p in sorted(providers.items()):
        cmds = [["sysctl", "-qw", "net.ipv4.ip_forward=1"]]
        up = p.get("uplink")
        if up:
            cmds.append(["ip", "route", "replace", "default", "via", up["via"], "dev", up["dev"]])
        out[name] = cmds
    isp = model.get("internet")
    if isp:
        cmds = [["ip", "addr", "replace", a, "dev", "lo"] for a in PUBLIC_ADDRS]
        routed = [(b, p["uplink"]["ip"]) for _, p in sorted(providers.items()) if p.get("uplink") for b in p.get("blocks") or ()]
        if routed:
            cmds.insert(0, ["sysctl", "-qw", "net.ipv4.ip_forward=1"])
            cmds += [["ip", "route", "replace", b, "via", via, "metric", FALLBACK_METRIC] for b, via in routed]
        out[isp["node"]] = cmds
    return out


def base_commands(model):
    """{tên router: [argv...]}: bật chuyển tiếp IP, tắt kiểm tra đường về, đường hầm GRE, tuyến tới các site khác ở mọi bảng, DIA; thêm router nhà mạng và nút Internet"""
    out = {}
    for name, me in model["sites"].items():
        cmds = [["sysctl", "-qw", "net.ipv4.ip_forward=1"], ["sysctl", "-qw", "net.ipv4.conf.all.rp_filter=0"],
                ["sysctl", "-qw", "net.ipv4.fib_multipath_hash_policy=1"]]
        cmds += [["sysctl", "-qw", f"net.ipv4.conf.{w['dev']}.rp_filter=0"] for w in own_wans(me, me["router"]).values()]
        if me.get("ha"):
            cmds += [["sysctl", "-qw", f"net.ipv4.conf.{me['ha']['transit']['dev']}.rp_filter=0"],
                     ["sysctl", "-qw", "net.ipv4.conf.all.ignore_routes_with_linkdown=1"]]
        cmds += tunnel_commands(me)
        for other_name, other in sorted(model["sites"].items()):
            if other_name != name:
                cmds += peer_commands(me, other)
        cmds += dia_commands(model, name)
        out[me["router"]] = cmds
        if me.get("ha"):
            out.update(backup_commands(model, name))
    out.update(provider_commands(model))
    return out


def routes_to(model, site):
    """Lệnh trên router các site khác để tới site khi mở / đóng chi nhánh lúc mạng đang chạy -> {tên router: [argv]}"""
    target = model["sites"][site]
    out = {}
    for name, other in sorted(model["sites"].items()):
        if name == site:
            continue
        cmds = peer_commands(other, target)
        if cmds:
            out[other["router"]] = cmds
        if other.get("ha"):
            extra = backup_peer_commands(other, target)
            if extra:
                out[other["ha"]["backup"]] = extra
    return out


def backup_local(net, on=True):
    """Lệnh trên router dự phòng để gói tới một dải của chính site không đi bảng đường dự phòng mà tra tiếp bảng chính (on False: gỡ)"""
    return ["ip", "route", "replace" if on else "del", "throw", net, "table", BACKUP_TABLE]


def unroute_argv(argv):
    """Lệnh ip route / ip neigh replace -> lệnh xóa đúng mục đó (cùng đích, cùng bảng hoặc cùng cổng)."""
    if argv[:3] == ["ip", "neigh", "replace"]:
        return ["ip", "neigh", "del", argv[3], "dev", argv[argv.index("dev") + 1]]
    out = ["ip", "route", "del", argv[3]]
    for key in ("table", "metric"):
        if key in argv:
            out += [key, argv[argv.index(key) + 1]]
    return out


def dia_commands(model, site):
    """Lệnh DIA của router một site (rỗng nếu mạng không có nút Internet hoặc site không có đường ra Internet)"""
    isp = model.get("internet")
    me = model["sites"][site]
    wans = [w for w in DIA_WANS if isp and w in isp["gw"] and w in me["wans"]]
    if not wans:
        return []
    mine = [w for w in wans if owner(me, w) == me["router"]]
    cmds = []
    for w in wans:
        via, dev = (me["wans"][w].get("nh") or isp["gw"][w], me["wans"][w]["dev"]) if w in mine else hop(me, me, w)
        cmds.append(["ip", "route", "replace", "default", "via", via, "dev", dev, "metric", str(DIA_METRIC[w])])
    cmds.append(["iptables", "-t", "nat", "-F", "POSTROUTING"])
    cmds += [nat_argv(me, net, me["wans"][w]["dev"]) for w in mine for net in site_nets(me)]
    return cmds


def dia_demote(model, site):
    """Lệnh hạ tuyến mặc định tĩnh của router chính xuống FALLBACK_METRIC để gói đi qua router dự phòng khi BGP rút tuyến -> [argv]"""
    isp = model.get("internet")
    me = model["sites"][site]
    wans = [w for w in DIA_WANS if isp and w in isp["gw"] and w in me["wans"]]
    if not any(owner(me, w) != me["router"] for w in wans):
        return []
    cmds = []
    for w in wans:
        if owner(me, w) == me["router"]:
            via, dev = me["wans"][w].get("nh") or isp["gw"][w], me["wans"][w]["dev"]
            cmds += [["ip", "route", "replace", "default", "via", via, "dev", dev, "metric", FALLBACK_METRIC],
                     ["ip", "route", "del", "default", "via", via, "dev", dev, "metric", str(DIA_METRIC[w])]]
    return cmds


def _route(dst, via, dev, table=None):
    """Lệnh thêm / thay tuyến, có thể vào bảng định tuyến riêng"""
    argv = ["ip", "route", "replace", dst, "via", via, "dev", dev]
    return argv + ["table", str(table)] if table else argv


def _multipath(dst, hops, table):
    """Tuyến nhiều bước kế tiếp (ECMP có trọng số): hops = [(IP bước kế tiếp, cổng, trọng số)]."""
    argv = ["ip", "route", "replace", dst, "table", str(table)]
    for via, dev, weight in hops:
        argv += ["nexthop", "via", via, "dev", dev, "weight", str(int(weight))]
    return argv


MAX_PAIRS = 30


def probe_targets(model, pairs=()):
    """Các phép đo SLA [(site, peer, wan, router của site, IP đích)]"""
    hub_name = model["hub"]
    hub = model["sites"][hub_name]
    out = []
    for s in branches(model):
        site = model["sites"][s]
        for w in common_wans(site, hub):
            out.append((s, None, w, owner(site, w), peer_addr(site, hub, w)))
    seen = set()
    for a, b in pairs:
        if a == b or hub_name in (a, b) or a not in model["sites"] or b not in model["sites"]:
            continue
        key = tuple(sorted((a, b)))
        if key in seen:
            continue
        seen.add(key)
        a, b = key
        sa, sb = model["sites"][a], model["sites"][b]
        for w in common_wans(sa, sb):
            out.append((a, b, w, owner(sa, w), peer_addr(sa, sb, w)))
    return out


def ping_argv(ip, count, interval, source=None):
    """-q: chỉ in dòng thống kê; -W 1: chờ trả lời tối đa 1 giây."""
    return ["ping", "-n", "-q", "-c", str(int(count)), "-i", str(interval), "-W", "1"] + (["-I", source] if source else []) + [ip]


def parse_ping(text):
    """Kết quả ping -q -> {sent, received, loss (%), latency (RTT trung bình, ms), jitter (mdev, ms)}."""
    m = _PING_STATS.search(text or "")
    if not m:
        raise ValueError("Không đọc được kết quả ping")
    sent, received = int(m.group(1)), int(m.group(2))
    rtt = _PING_RTT.search(text)
    return {
        "sent": sent,
        "received": received,
        "loss": round(100 * (sent - received) / sent, 1) if sent else 100.0,
        "latency": float(rtt.group(1)) if rtt and received else None,
        "jitter": float(rtt.group(2)) if rtt and received else None,
    }


def impair_params(delay=None, jitter=None, loss=None):
    """Thông số netem (tham số TCLink của Mininet) cho một đường WAN, từ số người dùng nhập (ms, ms, %)."""
    out = {}
    for key, v, top, unit in (("delay", delay, MAX_DELAY_MS, "ms"), ("jitter", jitter, MAX_JITTER_MS, "ms"), ("loss", loss, 100, None)):
        if v is None:
            continue
        if type(v) not in (int, float) or not 0 <= v <= top:
            raise ValueError(f"{key} phải là số từ 0 đến {top}")
        out[key] = f"{v:g}{unit}" if unit else float(v)
    return out


APP_PREF, ALL_PREF = 10000, 20000
MAX_INTENT_ID = 9999
MANAGED = range(APP_PREF, ALL_PREF + MAX_INTENT_ID + 1)
PROTOS = ("tcp", "udp", "icmp")
_PROTO_NUM = {"6": "tcp", "17": "udp", "1": "icmp"}
_PORT_RE = re.compile(r"^(\d{1,5})(?:-(\d{1,5}))?$")
_RULE_RE = re.compile(r"^(\d+):\s+from\s+(\S+)(.*?)\s+lookup\s+(\S+)")


def check_match(m):
    """Một bộ lọc lưu lượng của ứng dụng {proto, port?} (port: "443" hoặc "16384-32767")."""
    if not isinstance(m, dict) or m.get("proto") not in PROTOS:
        raise ValueError("Giao thức của ứng dụng không hợp lệ")
    port = m.get("port")
    if port is None:
        return {"proto": m["proto"]}
    pm = _PORT_RE.match(port) if isinstance(port, str) else None
    if m["proto"] == "icmp" or not pm or not 1 <= int(pm.group(1)) <= int(pm.group(2) or pm.group(1)) <= 65535:
        raise ValueError("Cổng của ứng dụng không hợp lệ")
    return {"proto": m["proto"], "port": port}


def rule_pref(intent_id, match):
    """Độ ưu tiên ip rule của intent SD-WAN (theo ứng dụng hoặc mọi lưu lượng)"""
    return (APP_PREF if match else ALL_PREF) + int(intent_id)


def steer_rules(op, model, intent_id):
    """Luật cần có cho một thao tác steer {site, peer, wan, match}: {tên router: [luật]}, mỗi luật là bộ"""
    a, b = model["sites"][op["site"]], model["sites"][op["peer"]]
    pref, table = rule_pref(intent_id, op["match"]), str(table_of(op["wan"]))
    out = {}
    for me, other in ((a, b), (b, a)):
        rules = out.setdefault(me["router"], [])
        for dst in site_nets(other):
            if not op["match"]:
                rules.append((pref, dst, None, None, None, table))
            for m in op["match"]:
                if "port" not in m:
                    rules.append((pref, dst, m["proto"], None, None, table))
                    continue
                rules.append((pref, dst, m["proto"], None, m["port"], table))
                rules.append((pref, dst, m["proto"], m["port"], None, table))
    return out


def rule_argv(rule, action="add"):
    """Lệnh ip rule thêm / xóa từ bộ luật"""
    pref, to, proto, sport, dport, table = rule
    argv = ["ip", "rule", action, "pref", str(pref), "to", to]
    if proto:
        argv += ["ipproto", proto]
    if sport:
        argv += ["sport", sport]
    if dport:
        argv += ["dport", dport]
    return argv + ["table", table]


def read_rules_argv():
    """Lệnh đọc các ip rule"""
    return ["ip", "rule", "show"]


def parse_rules(text):
    """Kết quả `ip rule show` -> tập luật DO INTENT QUẢN LÝ (pref trong MANAGED), cùng dạng steer_rules()."""
    out = set()
    for line in (text or "").splitlines():
        m = _RULE_RE.match(line.strip())
        if not m or int(m.group(1)) not in MANAGED:
            continue
        rest = m.group(3).split()
        fields = dict(zip(rest[0::2], rest[1::2]))
        if m.group(2) != "all" or "to" not in fields or set(fields) - {"to", "ipproto", "sport", "dport"}:
            raise ValueError(f"Không hiểu luật định tuyến: {line.strip()}")
        proto = fields.get("ipproto")
        out.add((int(m.group(1)), fields["to"], _PROTO_NUM.get(proto, proto), fields.get("sport"), fields.get("dport"), m.group(4)))
    return out


def rule_order(rule):
    """Khóa sắp xếp luật (trường trống là None) để lệnh chạy theo thứ tự ổn định."""
    return tuple("" if x is None else str(x).zfill(6) if isinstance(x, int) else str(x) for x in rule)


def intent_of_rule(rule):
    """Id intent từ độ ưu tiên của ip rule"""
    return rule[0] - (APP_PREF if rule[0] < ALL_PREF else ALL_PREF)


def wan_of_table(table):
    """Bảng định tuyến -> đường đi dạng chữ ("mpls", hoặc nhóm chia tải "mpls+internet"); bảng khác -> None."""
    t = str(table)
    single = next((w for w, n in TABLES.items() if str(n) == t), None)
    if single:
        return single
    return next((path_value(g) for g in combos() if str(COMBO_BASE + sum(WAN_BITS[w] for w in g)) == t), None)


def fmt_rule(router, rule, action="add"):
    """Lệnh hiển thị / ghi log, có tên router để biết chạy ở đâu."""
    return f"{router}# " + " ".join(rule_argv(rule, action))


def describe_rule(rule):
    """Phần chọn lưu lượng của luật, để mô tả điểm lệch: "to 10.1.0.0/24 udp dport 5060"."""
    _, to, proto, sport, dport, _ = rule
    s = f"to {to}"
    if proto:
        s += f" {proto}"
    if sport:
        s += f" sport {sport}"
    if dport:
        s += f" dport {dport}"
    return s


def probe_addresses(model, site):
    """(địa chỉ nguồn giả lập một máy trong LAN của site, địa chỉ đích đại diện LAN của site)"""
    s = model["sites"][site]
    net = ipaddress.ip_network(s["lan"])
    return str(net.broadcast_address - 1), s["gw"]


def route_get_argv(model, site, peer, proto=None, port=None):
    """Hỏi kernel của router site: gói của một máy trong LAN site gửi tới LAN peer"""
    src, _ = probe_addresses(model, site)
    _, dst = probe_addresses(model, peer)
    argv = ["ip", "route", "get", dst, "from", src, "iif", model["sites"][site]["lan_dev"]]
    if proto:
        argv += ["ipproto", proto]
        if port:
            argv += ["dport", port.split("-")[0]]
    return argv


def parse_route_get(text, model, site):
    """Kết quả ip route get -> loại WAN của cổng ra (None nếu không đi qua cổng WAN nào / không có đường)."""
    m = re.search(r"\bdev (\S+)", text or "")
    if not m:
        return None
    s = model["sites"][site]
    hit = next((w for w, v in own_wans(s, s["router"]).items() if m.group(1) in (v["dev"], v.get("tun"))), None)
    if hit or not s.get("ha") or m.group(1) != s["ha"]["transit"]["dev"]:
        return hit
    table = parse_route_table(text)
    if table and "+" not in table:
        return table
    return next((w for w in PREFERENCE if w in own_wans(s, s["ha"]["backup"])), None)


def parse_route_table(text):
    """Kết quả ip route get -> đường đi của bảng định tuyến đã dùng (luật ip rule đưa gói vào bảng nào): "mpls\""""
    m = re.search(r"\btable (\S+)", text or "")
    return wan_of_table(m.group(1)) if m else None


def parse_route_via(text):
    """Kết quả ip route get -> "via <IP> dev <cổng>" (cổng ra và bước kế tiếp), None nếu không đọc được."""
    m = re.search(r"\bvia (\S+) dev (\S+)", text or "")
    return f"{m.group(1)} dev {m.group(2)}" if m else None
