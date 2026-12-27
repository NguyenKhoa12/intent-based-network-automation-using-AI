import ipaddress
import json
import re
import socket
import struct
import threading
import time
from collections import deque

from . import firewall, ha, l3core, router

DOMAIN = "congty.internal"
PID_GLOB = "/run/netlab-dnsmasq-*.pid"
SERVICE_KINDS = ("dns", "dhcp")
DHCP_MODES = ("local", "relay")
DHCP_POOL = (200, 249)
LEASE = "12h"
PUBLIC_NAMES = (("web.internet.test", "203.0.113.10"), ("dns.internet.test", "203.0.113.53"))
PUBLIC_DNS = PUBLIC_NAMES[1][1]
PUBLIC_DNS_ZONES = ("guest", "dmz")
PUBLIC_ZONE, COMPANY_ZONE = "internet.test", "congty.test"
SRV_RECORDS = (("_ldap._tcp", "ad", 389), ("_kerberos._udp", "ad", 88), ("_kerberos._tcp", "ad", 88), ("_sip._udp", "pbx", 5060))
CNAMES = (("ntp", "ad"), ("webmail", "mail"))
NO_DNSMASQ = "Máy ảo chưa cài dnsmasq nên chưa chạy DNS / DHCP: sudo apt install -y dnsmasq-base rồi sudo systemctl restart netlab-agent"
COPP_TAG, QOS_TAG = "copp", "qos"
VXLAN_PORT = "4789"
BGP_PORT, BFD_PORTS, CONNTRACK_PORT = "179", "3784:3785", "3780"
MGMT_PORTS = (("tcp", "22"), ("udp", "161"))
ICMP_LIMIT, OTHER_LIMIT = ("20/sec", "40"), ("10/sec", "20")
DSCP_MARKS = (
    ("voip", "udp", "16384:32767", "EF"),
    ("sip", "udp", "5060:5061", "CS3"),
    ("video", "udp", "8801:8810", "AF41"),
    ("erp", "tcp", "3200:3299", "AF31"),
    ("backup", "tcp", "873", "CS1"),
)
DSCP_NAMES = {0: "BE", 8: "CS1", 10: "AF11", 18: "AF21", 24: "CS3", 26: "AF31", 34: "AF41", 46: "EF", 48: "CS6"}
LISTEN_PORTS = {("udp", 53): "DNS", ("tcp", 53): "DNS", ("udp", 67): "DHCP"}
PROTO_NAMES = {1: "ICMP", 2: "IGMP", 6: "TCP", 17: "UDP", 47: "GRE", 50: "ESP", 89: "OSPF", 112: "VRRP"}
PROTO_APPS = {1: "ping", 2: "igmp", 89: "ospf", 112: "vrrp"}
EXTRA_APPS = {"dhcp": (("udp", "67-68"),), "ssh": (("tcp", "22"),), "bgp": (("tcp", "179"),), "bfd": (("udp", "3784-3785"),),
              "snmp": (("udp", "161-162"),)}
APP_LABELS = {**firewall.SERVICE_LABELS, "dhcp": "DHCP", "ssh": "SSH", "ospf": "OSPF (định tuyến)", "vrrp": "VRRP (gateway ảo)",
              "bgp": "BGP (định tuyến)", "bfd": "BFD (dò đứt đường)", "igmp": "IGMP (multicast)", "snmp": "SNMP"}
NETFLOW_ADDR = ("127.0.0.1", 2055)
NETFLOW_TIMEOUT = 30
NETFLOW_WINDOW = 600
NETFLOW_MAX = 50000
MAX_ENGINES = 255
LAG_RE = re.compile(r"^[a-z][a-z0-9]{0,7}$")
DNS_NAME_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,30}[a-z0-9])?$")
FQDN_RE = re.compile(r"^(?=.{1,253}$)([A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)*[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.?$")
_NATURAL = re.compile(r"(\d+)")


def _natural(name):
    """Khóa sắp xếp tên theo số (h2 trước h10)."""
    return [int(p) if p.isdigit() else p for p in _NATURAL.split(str(name))]


def check_services(node, value):
    """Biến services của host trong file topo ("dns", "dhcp" hoặc bộ của chúng) -> danh sách đã sắp xếp."""
    items = (value,) if isinstance(value, str) else tuple(value or ())
    if not items or any(s not in SERVICE_KINDS for s in items):
        raise ValueError(f"{node}: services chỉ gồm {', '.join(SERVICE_KINDS)}")
    return sorted(set(items))


def check_dns_name(node, value):
    """Biến dns (tên gọi ngắn trong miền nội bộ, vd. "erp") của host trong file topo."""
    if not isinstance(value, str) or not DNS_NAME_RE.match(value):
        raise ValueError(f"{node}: dns phải là tên ngắn chữ thường không dấu, số, gạch nối (tối đa 32 ký tự)")
    return value


def check_dhcp_mode(node, value):
    """Biến dhcp của router biên trong file topo: "local" (router tự cấp) hoặc "relay" (chuyển tới máy chủ DHCP)."""
    if value not in DHCP_MODES:
        raise ValueError(f"{node}: dhcp phải là {' hoặc '.join(DHCP_MODES)}")
    return value


def check_lag(value):
    """Tên nhóm gộp kênh lag=... ở hai đầu liên kết switch–switch trong file topo (vd. "po1")."""
    if not isinstance(value, str) or not LAG_RE.match(value):
        raise ValueError(f"lag={value!r} không hợp lệ: chữ thường không dấu và số, tối đa 8 ký tự, bắt đầu bằng chữ")
    return value


def lan_devs(site):
    """Cổng phía LAN của router biên: LAN chính và các vùng (Server Farm, DMZ) nếu có."""
    devs = list(dict.fromkeys(z["dev"] for z in site.get("zones") or () if z.get("dev")))
    return devs or [site["lan_dev"]]


def _tag(name):
    """Chú thích iptables"""
    return ["-m", "comment", "--comment", name]


def _limit(name, rate):
    """Điều kiện iptables giới hạn tốc độ theo IP nguồn (hashlimit)"""
    return ["-m", "hashlimit", "--hashlimit-above", rate[0], "--hashlimit-burst", rate[1], "--hashlimit-mode", "srcip",
            "--hashlimit-name", name]


def sysctl_dev(dev):
    """Tên cổng trong khóa sysctl: dấu chấm của cổng con VLAN (r6-eth0.30) viết thành dấu gạch chéo."""
    return dev.replace(".", "/")


def urpf_commands(site):
    """uRPF chế độ chặt trên cổng phía LAN: gói vào cổng LAN mang IP nguồn không thuộc dải phía đó thì bỏ"""
    mode = site.get("urpf", 1)
    return [["sysctl", "-qw", f"net.ipv4.conf.{sysctl_dev(d)}.rp_filter={mode}"] for d in lan_devs(site)]


def mgmt_nets(model):
    """Dải VLAN quản trị (vùng mgmt) của mọi site: chỉ từ đây mới SSH / SNMP được vào router"""
    return sorted({z["net"] for s in (model or {}).get("sites", {}).values() for z in s.get("zones") or () if z.get("zone") == "mgmt"})


def copp_commands(site, mgmt=None):
    """Lệnh bảo vệ mặt phẳng điều khiển (CoPP) của router: cho qua giao thức định tuyến và quản trị, giới hạn tốc độ phần còn lại"""
    ipt, tag = ["iptables", "-w"], _tag(COPP_TAG)
    cmds = [ipt + ["-F", "INPUT"],
            ipt + ["-A", "INPUT", "-i", "lo"] + tag + ["-j", "ACCEPT"],
            ipt + ["-A", "INPUT", "-m", "conntrack", "--ctstate", "INVALID"] + tag + ["-j", "DROP"],
            ipt + ["-A", "INPUT", "-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED"] + tag + ["-j", "ACCEPT"],
            ipt + ["-A", "INPUT", "-p", "icmp"] + _limit("copp-icmp", ICMP_LIMIT) + tag + ["-j", "DROP"],
            ipt + ["-A", "INPUT", "-p", "icmp"] + tag + ["-j", "ACCEPT"]]
    cmds += [ipt + ["-A", "INPUT", "-i", d, "-p", "udp", "--dport", "67"] + tag + ["-j", "ACCEPT"] for d in lan_devs(site)]
    cmds += [ipt + ["-A", "INPUT", "-i", d, "-p", ha.VRRP_PROTO, "-d", "224.0.0.18"] + tag + ["-j", "ACCEPT"] for d in site.get("vrrp") or ()]
    if site.get("transit"):
        cmds.append(ipt + ["-A", "INPUT", "-i", site["transit"]["dev"], "-p", ha.OSPF_PROTO] + tag + ["-j", "ACCEPT"])
    if site.get("ospf_lan"):
        cmds.append(ipt + ["-A", "INPUT", "-i", site["ospf_lan"], "-p", ha.OSPF_PROTO] + tag + ["-j", "ACCEPT"])
    wans = [site["wans"][w] for w in router.PREFERENCE if w in (site.get("wans") or {})]
    cmds += [ipt + ["-A", "INPUT", "-i", v["dev"], "-p", "47"] + tag + ["-j", "ACCEPT"] for v in wans if v.get("tun")]
    cmds += [ipt + ["-A", "INPUT", "-i", v["dev"], "-p", "udp", "--dport", VXLAN_PORT] + tag + ["-j", "ACCEPT"] for v in wans]
    cmds += [ipt + ["-A", "INPUT", "-i", v["dev"], "-p", "esp"] + tag + ["-j", "ACCEPT"] for v in wans if v.get("tun")]
    cmds += [ipt + ["-A", "INPUT", "-i", v["dev"], "-p", "tcp", "--dport", BGP_PORT] + tag + ["-j", "ACCEPT"] for v in wans if v.get("nh")]
    bfd = [v["dev"] for v in wans if v.get("nh")] + [v["tun"] for v in wans if v.get("tun")]
    cmds += [ipt + ["-A", "INPUT", "-i", d, "-p", "udp", "--dport", BFD_PORTS] + tag + ["-j", "ACCEPT"] for d in bfd]
    if site.get("transit"):
        cmds.append(ipt + ["-A", "INPUT", "-i", site["transit"]["dev"], "-p", "udp", "--dport", CONNTRACK_PORT] + tag + ["-j", "ACCEPT"])
    for proto, port in MGMT_PORTS:
        cmds += [ipt + ["-A", "INPUT", "-p", proto, "-s", n, "--dport", port] + tag + ["-j", "ACCEPT"] for n in mgmt or ()]
        cmds.append(ipt + ["-A", "INPUT", "-p", proto, "--dport", port] + _tag(f"{COPP_TAG}-mgmt") + ["-j", "DROP"])
    cmds += [ipt + ["-A", "INPUT", "-s", router.ENTERPRISE] + _limit("copp-lan", OTHER_LIMIT) + tag + ["-j", "DROP"],
             ipt + ["-A", "INPUT", "-s", router.ENTERPRISE] + tag + ["-j", "ACCEPT"],
             ipt + ["-A", "INPUT"] + tag + ["-j", "DROP"]]
    return cmds


def dscp_commands(site):
    """Phân loại và đánh dấu DSCP ở cổng phía LAN (ranh giới tin cậy): xóa dấu máy tự đặt rồi đánh lại theo ứng dụng."""
    ipt = ["iptables", "-w", "-t", "mangle"]
    cmds = [ipt + ["-F", "PREROUTING"]]
    for d in lan_devs(site):
        cmds.append(ipt + ["-A", "PREROUTING", "-i", d] + _tag(f"{QOS_TAG}-trust") + ["-j", "DSCP", "--set-dscp", "0"])
        for name, proto, ports, cls in DSCP_MARKS:
            cmds.append(ipt + ["-A", "PREROUTING", "-i", d, "-p", proto, "-m", "multiport", "--ports", ports]
                        + _tag(f"{QOS_TAG}-{name}") + ["-j", "DSCP", "--set-dscp-class", cls])
    return cmds


def router_commands(site, model=None):
    """Lệnh nền bảo vệ và QoS của một router biên: uRPF, CoPP (SSH / SNMP chỉ từ VLAN quản trị của mô hình), đánh dấu DSCP."""
    return urpf_commands(site) + copp_commands(site, mgmt_nets(model)) + dscp_commands(site)


def switch_argv(switches, collector=NETFLOW_ADDR, timeout=NETFLOW_TIMEOUT, start=1):
    """Một lệnh ovs-vsctl bật IGMP Snooping và xuất NetFlow v5 cho các switch -> (argv, {engine_id: switch}); start: engine_id đầu tiên."""
    argv, engines = ["ovs-vsctl"], {}
    for i, sw in enumerate(sorted(switches, key=_natural)[:max(0, MAX_ENGINES - start + 1)], start):
        engines[i] = sw
        argv += ["--", "set", "Bridge", sw, "mcast_snooping_enable=true", f"netflow=@nf{i}",
                 "--", f"--id=@nf{i}", "create", "NetFlow", f'targets="{collector[0]}:{collector[1]}"',
                 f"active_timeout={int(timeout)}", "engine_type=0", f"engine_id={i}"]
    return argv, engines


def bond_name(switch, lag):
    """Tên cổng bond của nhóm gộp kênh lag trên switch (duy nhất trong cả OVSDB)."""
    return f"{switch}-{lag}"


def bond_argv(switch, bond, members):
    """Đối số ovs-vsctl gộp các cổng [(tên, số cổng OpenFlow)] thành một bond LACP, giữ nguyên số cổng OpenFlow."""
    names = [n for n, _ in members]
    argv = []
    for n in names:
        argv += ["--", "del-port", switch, n]
    argv += ["--", "add-bond", switch, bond] + names + ["lacp=active", "bond_mode=balance-tcp", "other_config:lacp-time=fast",
                                                        "other_config:lacp-fallback-ab=true"]
    for n, no in members:
        if isinstance(no, int) and no > 0:
            argv += ["--", "set", "Interface", n, f"ofport_request={no}"]
    return argv


def port_alias(argv, bonds):
    """Lệnh ovs-vsctl nhắc tới "port <cổng thành viên của bond>" -> đổi sang tên cổng bond (cấu hình VLAN / QoS đặt trên bond)."""
    out = list(argv)
    for i in range(len(out) - 1):
        if out[i].lower() == "port" and out[i + 1] in bonds:
            out[i + 1] = bonds[out[i + 1]]
    return out


def expand_bond_rows(text, bonds):
    """Kết quả ovs-vsctl --format=json list Port: dòng của cổng bond nhân ra thành từng cổng thành viên."""
    members = {}
    for m, b in bonds.items():
        members.setdefault(b, []).append(m)
    try:
        doc = json.loads(text or "{}")
    except ValueError:
        return text
    heads = doc.get("headings") or []
    if "name" not in heads:
        return text
    k, rows = heads.index("name"), []
    for row in doc.get("data") or []:
        if isinstance(row, list) and len(row) > k and row[k] in members:
            rows += [row[:k] + [m] + row[k + 1:] for m in sorted(members[row[k]])]
        else:
            rows.append(row)
    return json.dumps({**doc, "data": rows})


def _ip_in(ip, net):
    """IP có nằm trong dải không"""
    try:
        return ipaddress.ip_address(ip) in ipaddress.ip_network(net)
    except ValueError:
        return False


def dns_servers(svc):
    """Host chạy DNS theo thứ tự ưu tiên: host có cả DHCP (máy chủ chính) trước, rồi theo tên."""
    hosts = [n for n, r in svc.items() if "dns" in r.get("services", ())]
    return sorted(hosts, key=lambda n: ("dhcp" not in svc[n]["services"], _natural(n)))


def host_records(hosts, model):
    """Bản ghi tên của DNS nội bộ (kèm bản ghi ngược): mọi host (tên gọi ngắn và tên kỹ thuật) và gateway của từng router biên."""
    lines = []
    for h in hosts:
        names = ([f"{h['alias']}.{DOMAIN}", h["alias"]] if h.get("alias") else []) + [f"{h['name']}.{DOMAIN}", h["name"]]
        lines.append((ipaddress.ip_address(h["ip"]), names))
    for s in (model or {}).get("sites", {}).values():
        lines.append((ipaddress.ip_address(s["gw"]), [f"{s['router']}.{DOMAIN}", s["router"]]))
        if s.get("ha"):
            b = s["ha"]["backup"]
            lines.append((ipaddress.ip_network(s["lan"]).network_address + s["ha"]["host"], [f"{b}.{DOMAIN}", b]))
    return [f"host-record={','.join(names)},{ip}" for ip, names in sorted(lines)]


def extra_records(hosts):
    """Bản ghi MX (mail), SRV (AD, tổng đài), CNAME của miền nội bộ theo tên gọi các máy chủ có trong mạng"""
    aliases = {h["alias"] for h in hosts if h.get("alias")}
    out = [f"mx-host={DOMAIN},mail.{DOMAIN},10"] if "mail" in aliases else []
    out += [f"srv-host={name}.{DOMAIN},{target}.{DOMAIN},{port},0,100" for name, target, port in SRV_RECORDS if target in aliases]
    out += [f"cname={a}.{DOMAIN},{t}.{DOMAIN}" for a, t in CNAMES if t in aliases and a not in aliases]
    return out


def published_records(model):
    """Bản ghi DNS công cộng của dịch vụ công ty công bố qua VIP: tên trong miền congty.test trỏ về IP cổng WAN Internet của router"""
    for s in (model or {}).get("sites", {}).values():
        ext = (s.get("wans") or {}).get("internet", {}).get("ip")
        kinds = {v["service"] for v in s.get("vips") or ()}
        if not ext or not kinds:
            continue
        out = [f"host-record=www.{COMPANY_ZONE},{COMPANY_ZONE},{ext}"] if "web" in kinds else []
        if "mail" in kinds:
            out += [f"host-record=mail.{COMPANY_ZONE},{ext}", f"mx-host={COMPANY_ZONE},mail.{COMPANY_ZONE},10"]
        return out
    return []


def public_dns(model):
    """(nút Internet, cấu hình dnsmasq) của DNS công cộng mô phỏng ở 203.0.113.53; None nếu mạng không có nút Internet"""
    isp = (model or {}).get("internet")
    if not isp:
        return None
    conf = [f"listen-address={PUBLIC_DNS}", "bind-interfaces", "no-resolv", "no-hosts", f"local=/{PUBLIC_ZONE}/",
            f"local=/{COMPANY_ZONE}/", "log-queries"] + [f"host-record={a},{ip}" for a, ip in PUBLIC_NAMES] + published_records(model)
    return isp["node"], _common(isp["node"]) + conf


def pid_path(node):
    """Tệp pid của dnsmasq trên một nút (đường dẫn hồ sơ AppArmor usr.sbin.dnsmasq của Ubuntu cho phép ghi)."""
    return f"/run/netlab-dnsmasq-{node}.pid"


def _common(node):
    """Cấu hình dnsmasq chung: file pid, file lease, chạy bằng root"""
    return [f"pid-file={pid_path(node)}", f"dhcp-leasefile=/var/lib/misc/dnsmasq.netlab-{node}.leases", "user=root", "group=root"]


def daemon_argv(conf):
    """Lệnh chạy dnsmasq với mọi tùy chọn trên dòng lệnh (không đọc tệp cấu hình nào, nhật ký ra syslog)."""
    return ["dnsmasq", "--keep-in-foreground", "--conf-file=/dev/null"] + [f"--{line}" for line in conf]


def _pool(net):
    """Dải cấp động trong một LAN (.200–.249 của dải /24 trở lên); None với dải nhỏ hơn (chỉ cấp theo MAC)."""
    n = ipaddress.ip_network(net)
    if n.num_addresses < 256:
        return None
    return str(n.network_address + DHCP_POOL[0]), str(n.network_address + DHCP_POOL[1])


def _scope(tag, net, gw, hosts):
    """Dòng cấu hình DHCP cho một dải: dải cấp động, gateway, IP cố định theo MAC của các máy trong dải."""
    net = ipaddress.ip_network(net)
    pool = _pool(net)
    lines = [f"dhcp-range=set:{tag},{pool[0]},{pool[1]},{net.netmask},{LEASE}" if pool
             else f"dhcp-range=set:{tag},{net.network_address},static,{net.netmask},{LEASE}",
             f"dhcp-option=tag:{tag},option:router,{gw}"]
    for h in sorted(hosts, key=lambda h: ipaddress.ip_address(h["ip"])):
        if h.get("mac") and _ip_in(h["ip"], net):
            lines.append(f"dhcp-host={h['mac']},{h['ip']},{h['name']}")
    return lines


def dhcp_segments(code, site, routed=True):
    """Các dải cấp DHCP của một site -> [(tag, dải, gateway, cổng của router, IP của router)]; routed=False: bỏ VLAN do switch lõi lớp 3 định tuyến"""
    out = [(code.lower(), site["lan"], site.get("vip") or site["gw"], site["lan_dev"], site["gw"])]
    for z in site.get("zones") or ():
        if z.get("routed") and not routed:
            continue
        if z.get("vlan") is not None and z.get("dev"):
            out.append((f"{code.lower()}v{z['vlan']}", z["net"], z.get("vip") or z["gw"], z["dev"], z["gw"]))
    return out


def resolvers(model, ip, dns_ips):
    """DNS mà một máy dùng: máy vùng khách, DMZ hỏi DNS công cộng (tường lửa không cho hỏi DNS nội bộ), máy khác hỏi DNS nội bộ chính rồi dự phòng"""
    sites = (model or {}).get("sites") or {}
    code = firewall.site_of_ip(sites, ip) if sites and (model or {}).get("internet") else None
    return [PUBLIC_DNS] if code and firewall.zone_of(sites[code], ip) in PUBLIC_DNS_ZONES else list(dns_ips)


def _scopes(code, site, hosts, public=False, segs=()):
    """Dòng cấu hình DHCP cho mọi dải của một site; public: cấp DNS công cộng cho vùng không được hỏi DNS nội bộ"""
    out = []
    outside = {z["net"] for z in [*(site.get("zones") or ()), *segs] if public and z["zone"] in PUBLIC_DNS_ZONES}
    ranges = [(tag, net, gw) for tag, net, gw, _, _ in dhcp_segments(code, site)]
    for tag, net, gw in ranges + [(f"{code.lower()}v{g['vlan']}", g["net"], g["gw"]) for g in segs]:
        out += _scope(tag, net, gw, hosts)
        if net in outside:
            out.append(f"dhcp-option=tag:{tag},option:dns-server,{PUBLIC_DNS}")
    return out


def _dhcp_common(dns_ips):
    """Tùy chọn DHCP chung: DNS, tên miền nội bộ"""
    out = [f"dhcp-option=option:domain-name,{DOMAIN}", "dhcp-authoritative", "log-dhcp"]
    if dns_ips:
        out.insert(0, "dhcp-option=option:dns-server," + ",".join(dns_ips))
    return out


def _site_of_router(model, name):
    """Site có router biên (chính hoặc dự phòng) là name -> (mã site, site nhìn từ router đó)"""
    return ha.router_view(model, name)


def _toward(site, ip):
    """Cổng của router hướng tới vùng chứa địa chỉ ip: cổng LAN của vùng, hoặc liên kết transit nếu vùng ở router chính (None nếu không nằm sau router này)."""
    dev = next((z["dev"] for z in site.get("zones") or () if z.get("dev") and _ip_in(ip, z["net"])), None)
    if dev or not site.get("transit"):
        return dev
    return site["transit"]["dev"] if any(_ip_in(ip, n) for n in site.get("nets") or ()) else None


def plan(hosts, model, svc, dhcp, lans=()):
    """Kế hoạch DNS / DHCP của mạng; lans: các LAN do intent tạo ở trụ sở [{site, vlan, net, gw, zone}] cũng được cấp DHCP"""
    by_name = {h["name"]: h for h in hosts}
    order = [n for n in dns_servers(svc) if n in by_name]
    dns_ips = [by_name[n]["ip"] for n in order]
    central = next((n for n in sorted(svc, key=_natural) if "dhcp" in svc[n].get("services", ()) and n in by_name), None)
    out = {"domain": DOMAIN, "dns": [{"node": n, "ip": by_name[n]["ip"]} for n in order], "dhcp": {}, "instances": {},
           "errors": []}
    records = host_records(hosts, model) if order else []
    public = public_dns(model) if order else None
    relayed = []
    for name, mode in sorted(dhcp.items(), key=lambda kv: _natural(kv[0])):
        code, site = _site_of_router(model, name)
        if site is None:
            out["errors"].append(f"{name}: dhcp chỉ khai báo cho router biên của mạng SD-WAN")
            continue
        full = model["sites"][code]
        if mode == "relay" and l3core.cores_of(full):
            server = by_name.get(central) if central else None
            if not server:
                out["errors"].append(f"{name}: relay DHCP cần một máy chủ DHCP (services có \"dhcp\")")
            elif code not in out["dhcp"]:
                cores = l3core.cores_of(full)
                for c in cores:
                    out["instances"][c["name"]] = {"role": "relay", "conf": _common(c["name"])
                                                   + l3core.relay_conf(full, c, server["ip"], [g for g in lans if g["site"] == code])}
                out["dhcp"][code] = {"mode": "relay", "server": central, "router": cores[0]["name"],
                                     **({"backup": cores[1]["name"]} if len(cores) > 1 else {})}
                relayed.append((code, full))
            continue
        segs = dhcp_segments(code, site, routed=False)
        if mode == "local":
            conf = ["port=0"] + [f"interface={d}" for _, _, _, d, _ in segs] + _scopes(code, site, hosts, bool(public)) + _dhcp_common(dns_ips)
            out["instances"][name] = {"role": "dhcp", "conf": _common(name) + conf}
            out["dhcp"][code] = {"mode": "local", "server": name, "router": name}
            continue
        server = by_name.get(central) if central else None
        dev = _toward(site, server["ip"]) if server else None
        if not server or not dev:
            out["errors"].append(f"{name}: relay DHCP cần một máy chủ DHCP (services có \"dhcp\") nằm sau chính router này")
            continue
        conf = (["port=0"] + [f"interface={d}" for _, _, _, d, _ in segs] + [f"interface={dev}"]
                + [f"dhcp-relay={addr},{server['ip']}" for _, _, _, _, addr in segs] + ["log-dhcp"])
        out["instances"][name] = {"role": "relay", "conf": _common(name) + conf}
        if code not in out["dhcp"]:
            out["dhcp"][code] = {"mode": "relay", "server": central, "router": name}
            relayed.append((code, site))
        else:
            out["dhcp"][code].setdefault("backup", name)
    upstream = [f"server={PUBLIC_DNS}"] if public else [f"host-record={a},{ip}" for a, ip in PUBLIC_NAMES]
    for n in order:
        h = by_name[n]
        conf = [f"interface={h['iface']}", "bind-interfaces", "no-resolv", "no-hosts", f"domain={DOMAIN}", f"local=/{DOMAIN}/",
                "log-queries"] + records + extra_records(hosts) + upstream
        role = "dns"
        if n == central and relayed:
            for code, site in relayed:
                conf += _scopes(code, site, hosts, bool(public), [g for g in lans if g["site"] == code])
            conf += _dhcp_common(dns_ips)
            role = "dns+dhcp"
        out["instances"][n] = {"role": role, "conf": _common(n) + conf}
    if public:
        out["instances"][public[0]] = {"role": "public-dns", "conf": public[1]}
        out["public_dns"] = {"node": public[0], "ip": PUBLIC_DNS}
    for n in sorted(svc, key=_natural):
        if n not in by_name:
            out["errors"].append(f"{n}: services chỉ khai báo cho host có IP")
    return out


def parse_listening(text):
    """Kết quả `ss -H -lntu` -> dòng "service <giao thức> <địa chỉ>:<cổng> <dịch vụ>" cho các cổng dịch vụ mạng đã biết."""
    out = set()
    for line in (text or "").splitlines():
        p = line.split()
        if len(p) < 5 or p[0] not in ("tcp", "udp"):
            continue
        local = p[4]
        if local.startswith("["):
            continue
        addr, _, port = local.rpartition(":")
        addr = addr.split("%", 1)[0]
        if not port.isdigit():
            continue
        label = LISTEN_PORTS.get((p[0], int(port)))
        if label:
            out.add(f"service {p[0]} {addr}:{port} {label}")
    return sorted(out)


def _in_spec(spec, port):
    """Cổng có khớp đặc tả cổng / dải cổng không"""
    lo, _, hi = str(spec).partition("-")
    return int(lo) <= int(port) <= int(hi or lo)


def app_of(proto, sport, dport):
    """Dịch vụ của một luồng theo giao thức và cổng (bảng dịch vụ của tường lửa vùng) -> mã dịch vụ hoặc None."""
    name = PROTO_NAMES.get(proto, "").lower()
    if proto in PROTO_APPS:
        return PROTO_APPS[proto]
    for svc, items in list(firewall.SERVICES.items()) + list(EXTRA_APPS.items()):
        for p, spec in items:
            if p == name and spec and (_in_spec(spec, dport) or _in_spec(spec, sport)):
                return svc
    return None


def by_app(flows):
    """Tổng byte, gói, số luồng theo ứng dụng của mọi luồng, nhiều byte trước"""
    out = {}
    for f in flows:
        app = app_of(f["proto"], f["sport"], f["dport"])
        a = out.setdefault(app or "other", {"app": app, "label": APP_LABELS.get(app) if app else "Khác", "bytes": 0, "packets": 0,
                                            "flows": 0})
        a["bytes"] += f["bytes"]
        a["packets"] += f["packets"]
        a["flows"] += 1
    return sorted(out.values(), key=lambda a: -a["bytes"])


V5_HEAD = struct.Struct("!HHIIIIBBH")
V5_REC = struct.Struct("!4s4s4sHHIIIIHHBBBBHHBBH")


def parse_v5(data):
    """Một gói NetFlow v5 -> (engine_id, [bản ghi {src, dst, proto, sport, dport, packets, bytes, tos, in, out}])."""
    if len(data) < V5_HEAD.size:
        raise ValueError("Gói NetFlow quá ngắn")
    version, count, _, _, _, _, _, engine, _ = V5_HEAD.unpack_from(data)
    if version != 5 or len(data) < V5_HEAD.size + V5_REC.size * count:
        raise ValueError("Không phải gói NetFlow v5")
    recs = []
    for i in range(count):
        f = V5_REC.unpack_from(data, V5_HEAD.size + V5_REC.size * i)
        recs.append({"src": socket.inet_ntoa(f[0]), "dst": socket.inet_ntoa(f[1]), "in": f[3], "out": f[4], "packets": f[5],
                     "bytes": f[6], "sport": f[9], "dport": f[10], "proto": f[13], "tos": f[14]})
    return engine, recs


class FlowStore:
    def __init__(self, window=NETFLOW_WINDOW, cap=NETFLOW_MAX):
        """Bản ghi NetFlow nhận được trong window giây gần nhất (tối đa cap bản ghi)."""
        self.window = window
        self.items = deque(maxlen=cap)
        self.engines = {}
        self.received = 0
        self.lock = threading.Lock()

    def reset(self, engines):
        """Mạng vừa dựng lại: đổi bảng engine_id -> switch và xóa bản ghi cũ."""
        with self.lock:
            self.engines = dict(engines)
            self.items.clear()
            self.received = 0

    def extend(self, engines):
        """Switch mới (chi nhánh vừa mở) bắt đầu xuất NetFlow: thêm vào bảng engine_id -> switch, giữ bản ghi cũ."""
        with self.lock:
            self.engines.update(engines)

    def drop(self, switches):
        """Switch đã gỡ khỏi mạng: bỏ khỏi bảng engine_id -> switch."""
        gone = set(switches)
        with self.lock:
            self.engines = {e: s for e, s in self.engines.items() if s not in gone}

    def next_engine(self):
        """engine_id còn trống tiếp theo."""
        with self.lock:
            return max(self.engines, default=0) + 1

    def add(self, engine, recs, now=None):
        """Thêm các bản ghi của một gói (bỏ bản ghi không có địa chỉ IPv4 hoặc của engine lạ)."""
        now = time.time() if now is None else now
        with self.lock:
            sw = self.engines.get(engine)
            if sw is None:
                return
            for r in recs:
                if r["src"] == "0.0.0.0" or r["dst"] == "0.0.0.0":
                    continue
                key = (r["src"], r["dst"], r["proto"], r["sport"], r["dport"])
                self.items.append((now, sw, key, r["packets"], r["bytes"], r["tos"] >> 2))
                self.received += 1

    def summary(self, limit=50, now=None):
        """Luồng nhiều byte nhất và tổng theo switch trong cửa sổ; một luồng đi qua nhiều switch lấy số lớn nhất."""
        now = time.time() if now is None else now
        cut = now - self.window
        flows, per_switch = {}, {}
        with self.lock:
            items = [x for x in self.items if x[0] >= cut]
            engines, received = dict(self.engines), self.received
        for t, sw, key, pk, by, dscp in items:
            f = flows.setdefault(key, {"sw": {}, "dscp": 0, "first": t, "last": t})
            cur = f["sw"].setdefault(sw, [0, 0])
            cur[0] += pk
            cur[1] += by
            f["dscp"] = max(f["dscp"], dscp)
            f["first"], f["last"] = min(f["first"], t), max(f["last"], t)
            s = per_switch.setdefault(sw, {"switch": sw, "packets": 0, "bytes": 0, "flows": set()})
            s["packets"] += pk
            s["bytes"] += by
            s["flows"].add(key)
        rows = []
        for key, f in flows.items():
            rows.append({"src": key[0], "dst": key[1], "proto": key[2], "sport": key[3], "dport": key[4],
                         "packets": max(v[0] for v in f["sw"].values()), "bytes": max(v[1] for v in f["sw"].values()),
                         "dscp": f["dscp"], "switches": sorted(f["sw"], key=_natural), "first": f["first"], "last": f["last"]})
        rows.sort(key=lambda r: (-r["bytes"], -r["packets"]))
        switches = sorted(({**s, "flows": len(s["flows"])} for s in per_switch.values()), key=lambda s: -s["bytes"])
        return {"window": self.window, "exporters": len(engines), "received": received, "total_flows": len(rows),
                "total_bytes": sum(r["bytes"] for r in rows), "total_packets": sum(r["packets"] for r in rows),
                "apps": by_app(rows), "flows": rows[:max(1, int(limit))], "switches": switches}


class Collector:
    def __init__(self, store, addr=NETFLOW_ADDR):
        """Bộ thu NetFlow v5 chạy trong netlab-agent (máy ảo), nhận gói Open vSwitch gửi tới addr."""
        self.store, self.addr = store, addr
        self.sock, self.error, self.thread = None, None, None

    def start(self):
        """Mở cổng UDP nhận NetFlow (một lần); trả về lỗi dạng chữ hoặc None."""
        if self.sock is not None:
            return None
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind(self.addr)
        except OSError as e:
            self.error = f"Không mở được cổng nhận NetFlow {self.addr[0]}:{self.addr[1]}: {e}"
            return self.error
        self.sock, self.error = s, None
        self.thread = threading.Thread(target=self._loop, name="netflow", daemon=True)
        self.thread.start()
        return None

    def _loop(self):
        """Vòng nhận gói NetFlow v5 và lưu bản ghi"""
        while self.sock is not None:
            try:
                data, _ = self.sock.recvfrom(65535)
            except OSError:
                break
            try:
                engine, recs = parse_v5(data)
            except (ValueError, struct.error):
                continue
            self.store.add(engine, recs)

    def stop(self):
        """Dừng bộ thu NetFlow"""
        s, self.sock = self.sock, None
        if s is not None:
            s.close()
