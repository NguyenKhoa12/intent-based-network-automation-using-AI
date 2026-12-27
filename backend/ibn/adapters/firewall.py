import ipaddress
import json
import re

from . import l2sec, router

TAG = "fw"
EST_TAG, L2_TAG, RELAY_TAG, UP_TAG, GUEST_TAG = "fwest", "fwl2", "fwrelay", "fwup", "fwguest"
IBN_CHAIN, IBN_TAG, IBN_EST, IBN_JUMP = "IBN_FW", "ibn", "ibnreply", "ibnjump"
ONLY_KEEP = (("udp", "67"),)
NAME_KEEP = (("udp", "53"), ("tcp", "53"))
NAME_ZONES = ("server", "dr")
FIXED_ZONES = ("server", "mgmt")
EST_RULE = (-1, "RETURN", None, None, None, None, None)
HOST_REF = re.compile(r"^h\d{1,6}$")
_IBN_LINE = re.compile(r"^-A IBN_FW\s+(.*)$")
LAN = "lan"
SITE_LANS = (LAN, "dr")
REMOTE = ("sdwan", "internet")
TRUST = ("noc", "srvbackup", "drad")
TRUST_ALIASES = {"srvbackup": "backup", "drad": "dr-ad"}
CORE_SEGMENTS = True
SEG_SHARED = ("server", "mgmt", "print")
VIPRET_TAG = "fwvipret"
VIP_TABLE, VIP_RULE = "121", 4900
ZONE_RE = re.compile(r"^[a-z][a-z0-9]{1,11}$")
ZONE_LABELS = {"lan": "LAN nội bộ", "server": "Server Farm", "dmz": "DMZ", "sdwan": "Chi nhánh (SD-WAN)",
               "internet": "Internet", "it": "IT", "hr": "Nhân sự", "acct": "Kế toán", "sales": "Kinh doanh",
               "exec": "Ban giám đốc", "voice": "Thoại IP", "cctv": "Camera", "print": "Máy in", "guest": "Khách (Wi-Fi)",
               "mgmt": "Quản trị", "dr": "Trung tâm DR", "noc": "Máy quản trị trụ sở (NOC)",
               "srvbackup": "Máy sao lưu trụ sở", "drad": "AD/DNS dự phòng ở DR"}
SERVICES = {
    "ping": (("icmp", None),),
    "dns": (("udp", "53"), ("tcp", "53")),
    "ad": (("tcp", "88"), ("udp", "88"), ("tcp", "389"), ("udp", "389"), ("tcp", "636")),
    "smb": (("tcp", "445"),),
    "web": (("tcp", "80"), ("tcp", "443")),
    "erp": (("tcp", "3200-3299"),),
    "voip": (("udp", "5060-5061"), ("udp", "16384-32767")),
    "video": (("udp", "8801-8810"),),
    "backup": (("tcp", "873"),),
    "mail": (("tcp", "25"), ("tcp", "587"), ("tcp", "993")),
    "smtp": (("tcp", "25"),),
    "ntp": (("udp", "123"),),
    "syslog": (("udp", "514"),),
    "print": (("tcp", "9100"), ("tcp", "631"), ("tcp", "515")),
    "cctv": (("tcp", "554"), ("udp", "554")),
}
SERVICE_LABELS = {"all": "Mọi dịch vụ", "ping": "Ping", "dns": "DNS", "ad": "AD (Kerberos, LDAP)", "smb": "Chia sẻ file (SMB)",
                  "web": "Web (HTTP/HTTPS)", "erp": "ERP", "voip": "Thoại (SIP/RTP)", "video": "Họp video",
                  "backup": "Sao lưu (rsync)", "mail": "Mail (SMTP, IMAPS)", "smtp": "SMTP", "ntp": "NTP",
                  "print": "In ấn (RAW, IPP, LPD)", "cctv": "Camera (RTSP)", "vip": "Dịch vụ công bố (VIP)",
                  "syslog": "Syslog"}
VIP_SERVICES = {"web": ("80", "443"), "mail": ("25",)}
VIP_LABELS = {"web": "Web công khai", "mail": "Mail"}
STAFF = ("lan", "it", "hr", "acct", "sales", "exec")
DEPTS = ("lan", "hr", "acct", "sales", "exec")
DEVICES = ("voice", "cctv", "print")
SERVER_APPS = ("ping", "dns", "ad", "smb", "web", "erp", "voip", "video", "backup")
REMOTE_APPS = SERVER_APPS + ("mail", "ntp")
PEER_APPS = ("ping", "voip", "video", "backup")
WEB_OUT = ("ping", "web")
GUEST_OUT = ("ping", "dns", "web")
SERVER_OUT = ("dns", "ntp", "web")
DR_APPS = ("ping", "dns", "ad", "smb", "web", "erp", "ntp")
POLICIES = (
    {"id": 1, "name": "Quản trị vào mọi vùng", "src": ("mgmt",), "dst": STAFF + DEVICES + ("guest", "server", "dmz", "sdwan"),
     "services": ("all",), "action": "accept"},
    {"id": 26, "name": "Máy quản trị trụ sở vào chi nhánh", "src": ("noc",), "dst": STAFF + DEVICES + ("guest", "server", "dr"),
     "services": ("all",), "action": "accept"},
    {"id": 27, "name": "Chỉ máy sao lưu trụ sở đẩy bản sao sang DR", "src": ("srvbackup",), "dst": ("dr",),
     "services": ("backup",), "action": "accept"},
    {"id": 2, "name": "IT hỗ trợ người dùng và thiết bị", "src": ("it",), "dst": DEPTS + DEVICES, "services": ("all",),
     "action": "accept"},
    {"id": 3, "name": "Người dùng ra chi nhánh", "src": STAFF, "dst": ("sdwan",), "services": REMOTE_APPS, "action": "accept"},
    {"id": 4, "name": "Chi nhánh vào người dùng", "src": ("sdwan",), "dst": STAFF, "services": PEER_APPS, "action": "accept"},
    {"id": 5, "name": "Người dùng duyệt web Internet", "src": STAFF + ("mgmt",), "dst": ("internet",), "services": WEB_OUT,
     "action": "accept", "nat": True},
    {"id": 6, "name": "Dùng dịch vụ Server Farm", "src": STAFF + ("sdwan",), "dst": ("server",), "services": SERVER_APPS + ("ntp",),
     "action": "accept"},
    {"id": 7, "name": "Server Farm gọi thoại, sao lưu sang người dùng / DR", "src": ("server",), "dst": STAFF + ("sdwan",),
     "services": ("ping", "voip", "backup"), "action": "accept"},
    {"id": 30, "name": "Server Farm dùng AD, DNS, giờ dự phòng ở DR", "src": ("server",), "dst": ("drad",),
     "services": ("dns", "ad", "ntp"), "action": "accept"},
    {"id": 8, "name": "Dùng web, mail ở DMZ", "src": STAFF + ("sdwan",), "dst": ("dmz",), "services": ("ping", "web", "mail"),
     "action": "accept"},
    {"id": 9, "name": "Internet vào DMZ qua VIP", "src": ("internet",), "dst": ("dmz",), "services": ("vip",),
     "action": "accept", "vip": True},
    {"id": 10, "name": "DMZ gửi mail, hỏi tên, tải bản vá", "src": ("dmz",), "dst": ("internet",),
     "services": ("dns", "smtp", "web"), "action": "accept", "nat": True},
    {"id": 11, "name": "Server Farm hỏi tên, giờ, tải bản vá", "src": ("server",), "dst": ("internet",), "services": SERVER_OUT,
     "action": "accept", "nat": True},
    {"id": 22, "name": "Thiết bị gửi nhật ký về Syslog", "src": ("dmz", "sdwan"), "dst": ("server",),
     "services": ("syslog",), "action": "accept"},
    {"id": 23, "name": "DMZ lấy giờ nội bộ", "src": ("dmz",), "dst": ("server",), "services": ("ntp",), "action": "accept"},
    {"id": 12, "name": "Chặn DMZ vào mạng trong", "src": ("dmz",),
     "dst": STAFF + DEVICES + ("guest", "mgmt", "server", "sdwan"), "services": ("all",), "action": "deny"},
    {"id": 13, "name": "In ấn", "src": STAFF, "dst": ("print",), "services": ("ping", "print"), "action": "accept"},
    {"id": 14, "name": "Thoại tới tổng đài ở Server Farm", "src": ("voice",), "dst": ("server",),
     "services": ("ping", "voip", "dns", "ntp"), "action": "accept"},
    {"id": 15, "name": "Tổng đài gọi điện thoại IP", "src": ("server",), "dst": ("voice",), "services": ("ping", "voip"),
     "action": "accept"},
    {"id": 16, "name": "Thoại đi chi nhánh, hỏi tên và giờ", "src": ("voice",), "dst": ("sdwan",),
     "services": ("ping", "voip", "dns", "ntp"), "action": "accept"},
    {"id": 17, "name": "Thoại từ chi nhánh", "src": ("sdwan",), "dst": ("voice",), "services": ("ping", "voip"),
     "action": "accept"},
    {"id": 18, "name": "Camera gửi hình, lấy giờ ở Server Farm", "src": ("cctv",), "dst": ("server",),
     "services": ("ping", "cctv", "ntp"), "action": "accept"},
    {"id": 19, "name": "Camera gửi hình, lấy giờ qua SD-WAN", "src": ("cctv",), "dst": ("sdwan",), "services": ("cctv", "ntp"),
     "action": "accept"},
    {"id": 20, "name": "Máy ghi hình nhận hình camera chi nhánh", "src": ("sdwan",), "dst": ("server",),
     "services": ("cctv",), "action": "accept"},
    {"id": 21, "name": "Khách chỉ duyệt web Internet", "src": ("guest",), "dst": ("internet",), "services": GUEST_OUT,
     "action": "accept", "nat": True},
    {"id": 25, "name": "Chi nhánh dùng dịch vụ DR", "src": ("sdwan",), "dst": ("dr",), "services": DR_APPS, "action": "accept"},
    {"id": 28, "name": "DR đồng bộ AD / DNS, gửi nhật ký về trụ sở", "src": ("dr",), "dst": ("sdwan",),
     "services": ("ping", "dns", "ad", "ntp", "syslog"), "action": "accept"},
    {"id": 29, "name": "DR hỏi tên, giờ, tải bản vá", "src": ("dr",), "dst": ("internet",), "services": SERVER_OUT,
     "action": "accept", "nat": True},
)
IMPLICIT = {"id": 0, "name": "Chặn ngầm định", "src": (), "dst": (), "services": ("all",), "action": "deny",
            "implicit": True}
PING = ("icmp", None)
MAX_PORTS = 15
LOG_LIMIT = ("30/min", "20")
LOG_TAG = "fwlog"
_COUNT = re.compile(r'^\[(\d+):(\d+)\]\s+-A\s+\S+\s.*--comment\s+"?([A-Za-z0-9_-]+)"?')
_CHAIN = re.compile(r"^:FORWARD\s+(\S+)\s+\[(\d+):(\d+)\]")


def zone_label(zone):
    """Tên hiển thị của một vùng."""
    return ZONE_LABELS.get(zone, str(zone).upper())


def check_zone(zone):
    """Tên vùng khai báo ở cổng router trong file topo: chữ thường không dấu 2–12 ký tự, khác tên trong REMOTE và TRUST."""
    if not isinstance(zone, str) or not ZONE_RE.match(zone) or zone in REMOTE + TRUST:
        raise ValueError(f"Vùng {zone!r} không hợp lệ: dùng chữ thường không dấu 2–12 ký tự, khác {' / '.join(REMOTE + TRUST)}")
    return zone


def trust_nets(sites, named):
    """Dải của các máy ở site khác được nhận theo địa chỉ (VLAN quản trị, máy sao lưu, AD/DNS dự phòng); named: [(tên DNS, IP)] -> {vùng giả: [dải]}"""
    out = {"noc": sorted({z["net"] for s in (sites or {}).values() for z in s.get("zones") or () if z.get("zone") == "mgmt"}),
           **{k: sorted({f"{str(ip).split('/')[0]}/32" for a, ip in named or () if a == alias and ip}) for k, alias in TRUST_ALIASES.items()}}
    return {k: v for k, v in out.items() if v}


def trusted_nets(site, trust):
    """Máy tin cậy ở site khác nhìn từ router của site (bỏ dải nằm trong chính site đó) -> {vùng giả: [dải]}"""
    nets = list(site.get("nets") or ([site["lan"]] if site.get("lan") else [])) + [z["net"] for z in site.get("zones") or ()]
    own = [ipaddress.ip_network(n, strict=False) for n in nets]
    out = {}
    for k, items in (trust or {}).items():
        keep = [n for n in items if not any(ipaddress.ip_network(n, strict=False).overlaps(o) for o in own)]
        if keep:
            out[k] = keep
    return out


def check_vips(vips):
    """Biến vips của router trong file topo [(dịch vụ, IP máy chủ)] -> [{service, ip}]."""
    if vips in (None, (), []):
        return []
    if not isinstance(vips, (list, tuple)):
        raise ValueError("vips phải là danh sách cặp (dịch vụ, IP máy chủ)")
    out = []
    for item in vips:
        if not isinstance(item, (list, tuple)) or len(item) != 2 or item[0] not in VIP_SERVICES:
            raise ValueError(f"vips phải là các cặp (dịch vụ, IP máy chủ), dịch vụ là {', '.join(VIP_SERVICES)}")
        try:
            ip = str(ipaddress.IPv4Address(str(item[1])))
        except ValueError:
            raise ValueError(f"IP máy chủ của VIP {item[0]} không hợp lệ: {item[1]}") from None
        out.append({"service": item[0], "ip": ip})
    return out


def site_zones(entries, vips=None):
    """Cổng phía LAN của router theo thứ tự cổng (cổng đầu là LAN chính) -> {"nets"}, thêm {"zones", "vips"} khi có cổng khai báo vùng"""
    nets, zones = [], []
    for i, e in enumerate(entries):
        iface = ipaddress.ip_interface(e["ip"])
        net = str(iface.network)
        if net not in nets:
            nets.append(net)
        zone = check_zone(e["zone"]) if e.get("zone") else (LAN if i == 0 else None)
        if zone:
            zones.append({"zone": zone, "label": e.get("label") or zone_label(zone), "dev": e.get("dev"), "net": net,
                          "gw": str(iface.ip), "switch": e.get("switch"), **({"vlan": e["vlan"]} if e.get("vlan") else {}),
                          **({"standby": e["standby"]} if e.get("standby") else {}),
                          **({"routed": True, "vip": str(iface.ip)} if e.get("routed") else {})})
    out = {"nets": nets}
    if any(e.get("zone") for e in entries):
        out["zones"] = zones
        out["vips"] = [dict(v) for v in vips or ()]
    return out


def wan_types(site):
    """Loại WAN của site theo thứ tự ưu tiên (mô hình agent: dict theo loại; mô hình từ sơ đồ: danh sách)."""
    return [w for w in router.PREFERENCE if w in (site.get("wans") or ())]


def present_zones(site, internet, trust=None):
    """Các vùng có trên router: vùng khai báo theo cổng LAN, sdwan, internet (khi mạng có nút Internet), máy tin cậy ở site khác (trust)."""
    local = list(dict.fromkeys(z["zone"] for z in site.get("zones") or ()))
    return local + ["sdwan"] + (["internet"] if internet else []) + [k for k in TRUST if k in trusted_nets(site, trust)]


def endpoints(site, model):
    """Các cổng của router tường lửa theo vùng trong mô hình netlab-agent -> {vùng: [(cổng, loại địa chỉ)]}"""
    isp = model.get("internet") or {}
    out = {}
    shared = {z["dev"] for z in site.get("zones") or () if z.get("routed")}
    for z in site.get("zones") or ():
        out.setdefault(z["zone"], []).append((z["dev"], z["net"] if z["dev"] in shared else None))
    for w in wan_types(site):
        v = site["wans"][w]
        out.setdefault("sdwan", []).append((v.get("tun") or v["dev"], "enterprise"))
        if w in router.DIA_WANS and w in (isp.get("gw") or {}):
            out.setdefault("internet", []).append((v["dev"], "public"))
    for zone, ends in (site.get("extra_ends") or {}).items():
        out.setdefault(zone, []).extend(ends)
    for zone, nets in trusted_nets(site, model.get("trust")).items() if site.get("zones") else ():
        out[zone] = [(dev, n) for dev, _ in out.get("sdwan", ()) for n in nets]
    return out


ENTERPRISE_RANGE = "10.0.0.0-10.255.255.255"


def _addr(flag, kind):
    """Điều kiện địa chỉ iptables: phía doanh nghiệp, công cộng, site khác (doanh nghiệp trừ dải của site), hoặc một dải cụ thể"""
    if kind == "enterprise":
        return [flag, router.ENTERPRISE]
    if kind == "public":
        return ["!", flag, router.ENTERPRISE]
    if isinstance(kind, tuple) and kind[0] == "remote":
        return ["-m", "iprange", "--src-range" if flag == "-s" else "--dst-range", ENTERPRISE_RANGE, "!", flag, kind[1]]
    if kind:
        return [flag, kind]
    return []


def _slots(port):
    """Số ô cổng multiport mà một cổng hoặc dải cổng chiếm"""
    return 2 if "-" in port else 1


def port_groups(services):
    """Dịch vụ của chính sách -> [(giao thức, [cổng])]: gom cổng cùng giao thức, mỗi nhóm vừa một luật multiport (15 chỗ, dải tính 2)."""
    ports, icmp = {"tcp": [], "udp": []}, False
    for s in services:
        for proto, port in SERVICES.get(s, ()):
            if proto == "icmp":
                icmp = True
            elif port not in ports[proto]:
                ports[proto].append(port)
    out = [("icmp", [])] if icmp else []
    for proto in ("tcp", "udp"):
        chunk, used = [], 0
        for p in ports[proto]:
            if chunk and used + _slots(p) > MAX_PORTS:
                out.append((proto, chunk))
                chunk, used = [], 0
            chunk.append(p)
            used += _slots(p)
        if chunk:
            out.append((proto, chunk))
    return out


def _match(proto, ports):
    """Điều kiện iptables theo giao thức và danh sách cổng"""
    if proto == "icmp":
        return ["-p", "icmp", "--icmp-type", "echo-request"]
    return ["-p", proto, "-m", "multiport", "--dports", ",".join(p.replace("-", ":") for p in ports)]


def _tag(pid):
    """Chú thích iptables đánh dấu luật thuộc chính sách nào"""
    return ["-m", "comment", "--comment", f"{TAG}{pid}"]


def log_rule(prefix, pid):
    """Phần đuôi luật ghi nhật ký gói bị chặn (giới hạn tốc độ), tiền tố gồm tiền tố của router và mã chính sách"""
    return ["-m", "limit", "--limit", LOG_LIMIT[0], "--limit-burst", LOG_LIMIT[1], "-m", "comment", "--comment", f"{LOG_TAG}{pid}",
            "-j", "LOG", "--log-prefix", f"{prefix}p{pid} "[:29], "--log-level", "4"]


def policy_rules(p, ends, log=None):
    """Luật chuỗi FORWARD của một chính sách theo từng cặp cổng vào / ra và nhóm dịch vụ, kèm luật ghi nhật ký cho chính sách chặn có log"""
    target = "ACCEPT" if p["action"] == "accept" else "DROP"
    matches = [[]] if "all" in p["services"] else [_match(proto, ports) for proto, ports in port_groups(p["services"])]
    out = []
    for sz in p["src"]:
        for dz in p["dst"]:
            for in_dev, in_kind in ends.get(sz, ()):
                for out_dev, out_kind in ends.get(dz, ()):
                    if in_dev == out_dev:
                        continue
                    for m in matches:
                        head = ["iptables", "-w", "-A", "FORWARD", "-i", in_dev] + _addr("-s", in_kind) + ["-o", out_dev] + _addr("-d", out_kind) + m
                        if log and target == "DROP":
                            out.append(head + log_rule(log, p["id"]))
                        out.append(head + _tag(p["id"]) + ["-j", target])
    return out


def vip_targets(site):
    """VIP của site có máy chủ nằm trong một vùng khai báo -> [{service, ip, zone, dev, ports}]."""
    out = []
    for v in site.get("vips") or ():
        addr = ipaddress.ip_address(v["ip"])
        z = next((z for z in site.get("zones") or () if addr in ipaddress.ip_network(z["net"])), None)
        if z:
            out.append({**v, "zone": z["zone"], "dev": z["dev"], "ports": list(VIP_SERVICES[v["service"]])})
    return out


def vip_groups(targets):
    """Gom máy chủ của VIP theo dịch vụ (giữ thứ tự khai báo): [(dịch vụ, [máy chủ])]"""
    out = {}
    for t in targets:
        out.setdefault(t["service"], []).append(t)
    return list(out.items())


def _spread(i, n):
    """Điều kiện chia đều kết nối mới cho máy chủ thứ i trong n máy (statistic nth, máy cuối nhận phần còn lại)."""
    return [] if i == n - 1 else ["-m", "statistic", "--mode", "nth", "--every", str(n - i), "--packet", "0"]


def vip_rules(p, site, ends):
    """(luật DNAT bảng nat, luật cho phép chuỗi FORWARD) của chính sách VIP: Internet vào máy chủ công bố qua IP cổng WAN"""
    nat, fwd = [], []
    groups = vip_groups([t for t in vip_targets(site) if t["zone"] in p["dst"]])
    for in_dev, in_kind in ends.get("internet", ()):
        ext = next((v["ip"] for v in site["wans"].values() if v["dev"] == in_dev), None)
        if not ext:
            continue
        for _, targets in groups:
            for i, t in enumerate(targets):
                m = _match("tcp", t["ports"])
                nat.append(["iptables", "-w", "-t", "nat", "-A", "PREROUTING", "-i", in_dev, "-d", ext] + m + _spread(i, len(targets))
                           + _tag(p["id"]) + ["-j", "DNAT", "--to-destination", t["ip"]])
                fwd.append(["iptables", "-w", "-A", "FORWARD", "-i", in_dev] + _addr("-s", in_kind) + ["-o", t["dev"], "-d", t["ip"]]
                           + m + _tag(p["id"]) + ["-j", "ACCEPT"])
    return nat, fwd


def vip_nat(site, model, healthy=None):
    """Luật DNAT của mọi chính sách VIP trên router của site; healthy: IP máy chủ còn sống (nhóm dịch vụ không còn máy nào sống thì giữ cả nhóm)"""
    ends = endpoints(site, model)
    out = []
    for p in POLICIES:
        if not p.get("vip"):
            continue
        view = site
        if healthy is not None:
            groups = vip_groups([t for t in vip_targets(site) if t["zone"] in p["dst"]])
            dead = {t["ip"] for _, ts in groups if any(x["ip"] in healthy for x in ts) for t in ts if t["ip"] not in healthy}
            view = {**site, "vips": [v for v in site.get("vips") or () if v["ip"] not in dead]}
        out += vip_rules(p, view, ends)[0]
    return out


def commands(site, model):
    """Lệnh dựng tường lửa vùng trên router của site: mặc định chặn, cho qua kết nối đã mở, rồi các chính sách theo thứ tự"""
    if not site or not site.get("zones"):
        return []
    ends = endpoints(site, model)
    cmds = [["iptables", "-w", "-P", "FORWARD", "DROP"], ["iptables", "-w", "-F", "FORWARD"],
            ["iptables", "-w", "-t", "nat", "-F", "PREROUTING"],
            ["iptables", "-w", "-A", "FORWARD", "-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED", "-m", "comment",
             "--comment", EST_TAG, "-j", "ACCEPT"],
            ["iptables", "-w", "-A", "FORWARD", "-i", "dci+", "-m", "comment", "--comment", L2_TAG, "-j", "ACCEPT"]]
    if site.get("uplink"):
        cmds += [["iptables", "-w", "-A", "FORWARD", flag, site["uplink"], "-m", "comment", "--comment", UP_TAG, "-j", "ACCEPT"]
                 for flag in ("-i", "-o")]
        cmds.append(["iptables", "-w", "-A", "FORWARD", "-p", "udp", "--sport", "67", "--dport", "67",
                     "-m", "comment", "--comment", RELAY_TAG, "-j", "ACCEPT"])
    if site.get("ha") and site.get("transit"):
        cmds.append(["iptables", "-w", "-A", "FORWARD", "-i", site["transit"]["dev"], "-p", "udp", "--sport", "67", "--dport", "67",
                     "-m", "comment", "--comment", RELAY_TAG, "-j", "ACCEPT"])
    cmds += guest_rules(site, model, ends)
    log = f"nlfw {site['router']} "
    for p in POLICIES:
        if p.get("vip"):
            nat, fwd = vip_rules(p, site, ends)
            cmds += nat + fwd
        else:
            cmds += policy_rules(p, ends, log)
    cmds.append(["iptables", "-w", "-A", "FORWARD"] + log_rule(log, 0))
    return cmds + vip_return(site)


def vip_return(site):
    """Lệnh để khách Internet vào VIP qua đường của router dự phòng vẫn tới máy chủ khi router chính đang giữ gateway -> [argv]"""
    out = []
    for i, r in enumerate(site.get("vip_return") or ()):
        out += [["ip", "route", "replace", r["net"], "dev", r["dev"], "src", r["src"], "table", VIP_TABLE],
                ["iptables", "-w", "-t", "nat", "-A", "POSTROUTING", "-o", r["dev"], "-d", r["net"], "-m", "conntrack", "--ctstate", "DNAT",
                 "-m", "comment", "--comment", VIPRET_TAG, "-j", "SNAT", "--to-source", r["src"]]]
        for j, dev in enumerate(r["wans"]):
            pref = str(VIP_RULE + 10 * i + j)
            out += [["ip", "rule", "del", "pref", pref], ["ip", "rule", "add", "pref", pref, "iif", dev, "to", r["net"], "lookup", VIP_TABLE]]
    return out


def remote_guests(site, model):
    """Dải Wi-Fi khách của các site khác (vùng guest khai báo ở router các site đó)"""
    own = {z["net"] for z in site.get("zones") or ()}
    nets = {z["net"] for s in (model or {}).get("sites", {}).values() for z in s.get("zones") or () if z["zone"] == "guest"}
    return sorted(nets - own)


def guest_rules(site, model, ends):
    """Chặn gói từ đường hầm có nguồn là Wi-Fi khách của site khác (lớp chặn thứ hai, sau tường lửa ở site của khách)"""
    return [["iptables", "-w", "-A", "FORWARD", "-i", dev, "-s", net, "-m", "comment", "--comment", GUEST_TAG, "-j", "DROP"]
            for dev, kind in ends.get("sdwan", ()) if kind == "enterprise" for net in remote_guests(site, model)]


def zone_of(site, ip):
    """Vùng của một địa chỉ nhìn từ router tường lửa: vùng khai báo chứa nó, không thì sdwan (trong doanh nghiệp) hoặc internet."""
    addr = ipaddress.ip_address(ip)
    for z in site.get("zones") or ():
        if addr in ipaddress.ip_network(z["net"]):
            return z["zone"]
    return "sdwan" if addr in ipaddress.ip_network(router.ENTERPRISE) else "internet"


def _hit(spec, port):
    """Cổng có khớp đặc tả cổng / dải cổng không"""
    if spec is None or port is None:
        return spec is None and port is None
    (lo, hi), (a, b) = _ports(spec), _ports(port)
    return lo <= a and b <= hi


def covers(services, probe):
    """Các dịch vụ của chính sách có khớp gói probe (giao thức, cổng đích; ICMP không có cổng) không."""
    proto, port = probe
    return "all" in services or any(p == proto and _hit(spec, port) for s in services for p, spec in SERVICES.get(s, ()))


def _names(site, zone, ip, trust):
    """Các tên vùng của một địa chỉ nhìn từ router: vùng của nó, thêm vùng giả khi nó là máy tin cậy ở site khác (NOC, máy sao lưu trụ sở, AD/DNS dự phòng)"""
    if zone != "sdwan" or not trust:
        return [zone]
    addr = ipaddress.ip_address(ip)
    extra = [k for k, nets in trusted_nets(site, trust).items() if any(addr in ipaddress.ip_network(n) for n in nets)]
    return [k for k in TRUST if k in extra] + [zone]


def decide(site, src, dst, probe=PING, rules=(), trust=None):
    """Quyết định của tường lửa site với gói probe từ src tới dst; None nếu gói không đi qua tường lửa này"""
    zs, zd = zone_of(site, src), zone_of(site, dst)
    local = {z["zone"] for z in site.get("zones") or ()}
    if zs == zd or not ({zs, zd} & local):
        return None
    hit = intent_hit(rules, src, dst, probe)
    if hit:
        name = ("Intent cho phép" if hit["action"] == "accept" else "Intent chặn giữa vùng" if hit.get("deny") else
                "Intent chỉ cho phép (chặn nguồn khác)")
        return {"id": None, "name": name, "action": hit["action"], "intent": hit["intent"], "by_intent": True, "from": zs,
                "to": zd, **({"deny": True} if hit.get("deny") else {})}
    srcs, dsts = _names(site, zs, src, trust), _names(site, zd, dst, trust)
    p = next((p for p in POLICIES if not p.get("vip") and any(z in p["src"] for z in srcs) and any(z in p["dst"] for z in dsts)
              and covers(p["services"], probe)), IMPLICIT)
    return {**p, "from": next((z for z in srcs if z in p["src"]), zs), "to": next((z for z in dsts if z in p["dst"]), zd)}


def zoning(topo):
    """Ngữ cảnh tường lửa vùng của mạng (topo có sdwan và IP từng host) để dự đoán liên lạc; None nếu mạng không có tường lửa vùng."""
    model = (topo or {}).get("sdwan") or {}
    base = dict(model.get("sites") or {})
    moved = moved_zones(topo, base)
    sites = {code: {**s, "zones": [*(s.get("zones") or ()), *moved[code]]} if code in moved else s for code, s in base.items()}
    walls = [(name, s) for name, s in sorted(sites.items()) if s.get("zones")]
    if not walls:
        return None
    ips = {h: v["ip"] for h, v in ((topo or {}).get("hosts") or {}).items() if v.get("ip")}
    return {"walls": walls, "ips": ips, "sites": with_moved(base, moved), "homes": homes(topo), "trust": dict(model.get("trust") or {}),
            "guests": isolated_guests(topo)}


def moved_zones(topo, sites):
    """{mã site: [vùng /32]} của máy đã đổi dải IP do intent LAN: máy giữ vùng an ninh của VLAN gốc, như chuỗi IBN_SEG trên router site"""
    hosts, extra = (topo or {}).get("hosts") or {}, {}
    for h, code in homes(topo).items():
        ip, zones = hosts[h].get("ip"), sites[code].get("zones") or ()
        if ip and zones and zone_of(sites[code], ip) in REMOTE:
            z = next((z for z in zones if z.get("vlan") == hosts[h].get("vlan")), None) or {"zone": LAN, "label": zone_label(LAN)}
            extra.setdefault(code, []).append({**z, "net": f"{ip}/32"})
    return extra


def moved_hosts(sites, orig, ips):
    """Như moved_zones nhưng tính trên agent từ IP gốc và IP sẽ mang của máy; máy mới của LAN thuộc LAN nội bộ ở site có dải đó"""
    out = {}
    for h, ip in sorted(ips.items()):
        if not is_host_ref(h) or not ip or ip == orig.get(h):
            continue
        code = site_of_ip(sites, orig.get(h) or ip)
        site = sites.get(code) or {}
        if site.get("zones") and zone_of(site, ip) in REMOTE:
            zone = zone_of(site, orig[h]) if h in orig else LAN
            out.setdefault(code, []).append({"zone": LAN if zone in REMOTE else zone, "net": f"{ip}/32"})
    return out


def with_moved(sites, moved):
    """Các site kèm danh sách moved: dải /32 của máy đã chuyển sang LAN của intent, để intent chặn / chỉ cho phép theo phòng ban tính cả các máy này"""
    return {code: {**s, "moved": moved[code]} if code in moved else s for code, s in sites.items()}


def isolated_guests(topo):
    """{host: campus} của máy VLAN khách nằm trên campus có cách ly khách (l2sec); rỗng khi tắt cách ly"""
    if not l2sec.ISOLATE:
        return {}
    out = {}
    for h, v in ((topo or {}).get("hosts") or {}).items():
        campus = next((c for c in l2sec.CAMPUSES if (v.get("switch") or "").startswith(c)), None)
        if campus and v.get("vlan") == l2sec.GUEST_VLAN:
            out[h] = campus
    return out


def guest_isolated(fw, a, b):
    """Hai máy khách cùng campus không liên lạc được với nhau do cách ly VLAN khách"""
    g = (fw or {}).get("guests") or {}
    return a in g and g.get(a) == g.get(b)


def homes(topo):
    """{host: site} theo mạng lớp 2 của máy và router biên nối vào mạng đó, máy DMZ theo switch của vùng (không đổi khi intent LAN đổi IP của máy)"""
    l2, routers = (topo or {}).get("l2") or {}, (topo or {}).get("l2_routers") or {}
    sites = ((topo or {}).get("sdwan") or {}).get("sites") or {}
    by_router = {s["router"]: code for code, s in sites.items()}
    by_switch = {z["switch"]: code for code, s in sites.items() for z in s.get("zones") or () if z.get("switch") and z.get("vlan") is None}
    out = {}
    for h, v in ((topo or {}).get("hosts") or {}).items():
        code = by_router.get(routers.get(l2.get(v.get("switch")))) or by_switch.get(v.get("switch"))
        if code:
            out[h] = code
    return out


def seg_routed(fw, a, b, segs=(True, True)):
    """Hai máy ở hai site khác nhau có đi được qua WAN nhờ gateway của phân đoạn do intent tạo (segs) không"""
    h = (fw or {}).get("homes") or {}
    sa, sb = h.get(a), h.get(b)
    if not sa or not sb or sa == sb:
        return False
    return not any(on and not seg_ready((fw.get("sites") or {}).get(code, {})) for code, on in zip((sa, sb), segs))


def seg_ready(site):
    """Site nhận VLAN / LAN do intent tạo: chi nhánh có một router biên, hoặc trụ sở có switch lõi lớp 3 làm gateway (CORE_SEGMENTS)"""
    return core_segments(site) or not (site.get("cores") or site.get("backup"))


def core_segments(site):
    """Site đặt gateway của VLAN / LAN do intent tạo trên các switch lõi lớp 3 (trụ sở)"""
    return CORE_SEGMENTS and bool(site.get("cores"))


def seg_shared(fw, a, b, segs=(True, True), rules=None, probe=PING):
    """Hai máy cùng site có phải qua switch lõi lớp 3 và để tường lửa vùng quyết định không"""
    h, ips = (fw or {}).get("homes") or {}, (fw or {}).get("ips") or {}
    code = h.get(a)
    if not code or code != h.get(b) or not any(segs) or not ips.get(a) or not ips.get(b):
        return False
    site = (fw.get("sites") or {}).get(code, {})
    if not core_segments(site):
        return False
    if intent_hit((rules or {}).get(site["router"]), ips[a], ips[b], probe):
        return True
    return (segs[0] != segs[1] and zone_of(site, ips[b] if segs[0] else ips[a]) in SEG_SHARED + ("dmz",)
            and local_zone(fw, a) != local_zone(fw, b))


def is_host_ref(ref):
    """Một phía của intent cho phép là host (h12) hay vùng (acct, guest...)"""
    return isinstance(ref, str) and bool(HOST_REF.match(ref))


def check_ref(ref):
    """Một phía hợp lệ của intent cho phép: tên host hoặc tên vùng (không phải sdwan / internet)"""
    if is_host_ref(ref):
        return ref
    return check_zone(ref)


def site_routers(site):
    """Router tường lửa của một site: router chính, router dự phòng (nếu có cặp VRRP) và nút định tuyến của switch lõi lớp 3 (nếu có)"""
    backup = (site.get("ha") or {}).get("backup") or site.get("backup")
    return [site["router"]] + ([backup] if backup else []) + list(site.get("cores") or ())


def site_of_ip(sites, ip):
    """Mã site có dải (LAN, VLAN, Server Farm, DMZ) chứa địa chỉ ip"""
    addr = ipaddress.ip_address(ip)
    for code, s in sorted(sites.items()):
        nets = list(s.get("nets") or [s["lan"]]) + list(s.get("intent_nets") or ()) + [z["net"] for k in ("zones", "moved") for z in s.get(k) or ()]
        if any(addr in ipaddress.ip_network(n, strict=False) for n in nets):
            return code
    return None


def allow_ends(ref, sites, ips, where=None, moved=False):
    """Một phía của intent cho phép -> [(mã site, dải)]; where: các site xét vùng (None: mọi site có vùng đó), moved: máy đã chuyển sang LAN của intent"""
    if is_host_ref(ref):
        ip = ips.get(ref)
        code = site_of_ip(sites, ip) if ip else None
        return [(code, f"{ip}/32")] if code else []
    out = []
    for code, s in sorted(sites.items()):
        if where is not None and code not in where:
            continue
        z = next((z for z in s.get("zones") or () if z["zone"] == ref), None)
        if z:
            out.append((code, str(ipaddress.ip_network(z["net"], strict=False))))
        out += [(code, m["net"]) for m in s.get("moved") or () if moved and m["zone"] == ref]
    return out


def strict(item):
    """Intent chặn hoặc "chỉ cho phép": phải giữ với mọi máy của phòng ban, kể cả máy đã chuyển sang LAN của intent"""
    return bool(item.get("only") or item.get("deny"))


def allow_where(item, sites, ips):
    """Các site một intent cho phép xét tới; None: mọi site ("chỉ cho phép" không nói site luôn xét mọi site để không bỏ sót nơi có đích)"""
    if item.get("site"):
        return {item["site"]}
    hosts = [r for r in (item["src"], item["dst"]) if is_host_ref(r)]
    if hosts and not item.get("only") and not item.get("deny"):
        return {c for h in hosts for c, _ in allow_ends(h, sites, ips)}
    return None


def allow_targets(item, sites, ips):
    """Mọi nơi có đích của intent cho phép: [(mã site, dải đích)]"""
    return allow_ends(item["dst"], sites, ips, allow_where(item, sites, ips), strict(item))


def only_gaps(item, fw):
    """Máy thuộc phòng đích của intent "chỉ cho phép" nhưng địa chỉ nằm ngoài dải được chặn (đã chuyển sang LAN / VLAN khác): [(site, host, ip)]"""
    if not fw or not item.get("only") or is_host_ref(item["dst"]):
        return []
    where = allow_where(item, fw["sites"], fw["ips"])
    nets = [ipaddress.ip_network(n) for _, n in allow_targets(item, fw["sites"], fw["ips"])]
    out = []
    for h, ip in sorted(fw["ips"].items()):
        if not is_host_ref(h) or h == item["src"] or any(ipaddress.ip_address(ip) in n for n in nets):
            continue
        code = next((c for c, s in fw["walls"] if zone_of(s, ip) == item["dst"]), None)
        if code and (where is None or code in where):
            out.append((code, h, ip))
    return out


def deny_gaps(item, fw):
    """Máy thuộc hai phòng của intent chặn nhưng địa chỉ nằm ngoài dải được chặn (đã chuyển sang LAN / VLAN khác): [(site, host, ip)]"""
    if not fw or not item.get("deny"):
        return []
    where, out = allow_where(item, fw["sites"], fw["ips"]), []
    for ref in (r for r in (item["src"], item["dst"]) if not is_host_ref(r)):
        nets = [ipaddress.ip_network(n) for _, n in allow_ends(ref, fw["sites"], fw["ips"], where, True)]
        for h, ip in sorted(fw["ips"].items()):
            if not is_host_ref(h) or h in (item["src"], item["dst"]) or any(ipaddress.ip_address(ip) in n for n in nets):
                continue
            code = next((c for c, s in fw["walls"] if zone_of(s, ip) == ref), None)
            if code and (where is None or code in where):
                out.append((code, h, ip))
    return out


def allow_pairs(item, sites, ips):
    """Các cặp (site nguồn, dải nguồn, site đích, dải đích) của một intent cho phép"""
    where = allow_where(item, sites, ips)
    src, dst = (allow_ends(item[k], sites, ips, where, strict(item)) for k in ("src", "dst"))
    same = where is None and not item.get("only") and not item.get("deny")
    return [(sa, a, sb, b) for sa, a in src for sb, b in dst
            if (sa == sb or not same) and not ipaddress.ip_network(a).overlaps(ipaddress.ip_network(b))]


def _ports(spec):
    """Dải cổng (đầu, cuối) của một đặc tả cổng; không nói cổng thì mọi cổng"""
    lo, _, hi = str(spec or "0-65535").partition("-")
    return int(lo), int(hi or lo)


def _service_meet(a, b):
    """Hai đặc tả dịch vụ (giao thức, cổng): (có gói chung không, b bao trọn a không)"""
    if a.get("proto") and b.get("proto") and a["proto"] != b["proto"]:
        return False, False
    (a1, a2), (b1, b2) = _ports(a.get("port")), _ports(b.get("port"))
    return a1 <= b2 and b1 <= a2, (not b.get("proto") or a.get("proto") == b["proto"]) and b1 <= a1 and a2 <= b2


def overrides(deny, allow, fw):
    """Nơi luật cho phép của intent allow đứng trước luật chặn của intent deny: {(site nguồn, site đích): True nếu ở đó lệnh chặn mất hẳn tác dụng}"""
    sites, out = fw.get("sites") or dict(fw["walls"]), {}
    opened = [(ipaddress.ip_network(a), ipaddress.ip_network(b)) for _, a, _, b in allow_pairs(allow, sites, fw["ips"])]
    opens = allow.get("match") or [{}]
    for sa, a, sb, b in allow_pairs(deny, sites, fw["ips"]):
        na, nb = ipaddress.ip_network(a), ipaddress.ip_network(b)
        for oa, ob in opened:
            if not (na.overlaps(oa) and nb.overlaps(ob)):
                continue
            meets = [[_service_meet(m, o) for o in opens] for m in deny.get("match") or [{}]]
            if any(hit for row in meets for hit, _ in row):
                whole = na.subnet_of(oa) and nb.subnet_of(ob) and all(any(w for _, w in row) for row in meets)
                out[sa, sb] = out.get((sa, sb), False) or whole
    return out


def _rank(action, src, proto):
    """Hạng của luật trong chuỗi IBN_FW: cho phép (0), chặn có nguồn (1), vùng cố định (2), chặn của "chỉ cho phép" (3)"""
    if action == "DROP":
        return 1 if src else 3
    return 2 if action == "RETURN" and not proto else 0


def _rule_key(rule):
    """Thứ tự luật trong chuỗi IBN_FW: luật cho phép trước luật chặn, rồi theo intent"""
    rank, _, src, dst, proto, port, iid = rule
    return rank, iid or 0, src or "", dst or "", proto or "", str(port or "")


def _fixed_nets(sites):
    """[(vùng, dải)] của các vùng cố định (Server Farm, quản trị) trong mọi site"""
    return sorted((z["zone"], str(ipaddress.ip_network(z["net"], strict=False))) for s in sites.values() for z in s.get("zones") or () if z["zone"] in FIXED_ZONES)


def _name_keep(item, site, net):
    """Cổng DNS phải giữ khi lệnh chặn không nói dịch vụ mà đích nằm trong vùng có máy chủ DNS"""
    return NAME_KEEP if not item.get("match") and zone_of(site, str(ipaddress.ip_network(net).network_address)) in NAME_ZONES else ()


def allow_plan(items, sites, ips):
    """Luật chuỗi IBN_FW của các intent cho phép -> {router: [(hạng, hành động, nguồn, đích, giao thức, cổng, id)]}"""
    out, fixed = {}, _fixed_nets(sites)
    for it in items:
        matches = it.get("match") or [{}]
        pairs = allow_pairs(it, sites, ips)
        action = "DROP" if it.get("deny") else "ACCEPT"
        keep = ONLY_KEEP if it.get("deny") and not it.get("match") and (it["dst"] == "server" or is_host_ref(it["dst"])) else ()
        for sa, a, sb, b in pairs:
            for code in dict.fromkeys((sa, sb)):
                for r in site_routers(sites[code]):
                    rules = out.setdefault(r, set())
                    rules.update((0, "ACCEPT", a, b, proto, port, it["id"]) for proto, port in keep)
                    rules.update((0, "RETURN", a, b, proto, port, it["id"]) for proto, port in (_name_keep(it, sites[sb], b) if it.get("deny") else ()))
                    rules.update((_rank(action, a, m.get("proto")), action, a, b, m.get("proto"), m.get("port"), it["id"]) for m in matches)
        if it.get("only") and pairs:
            keep = ONLY_KEEP if not it.get("match") else ()
            for sb, b in allow_targets(it, sites, ips):
                for r in site_routers(sites[sb]):
                    rules = out.setdefault(r, set())
                    rules.update((0, "ACCEPT", None, b, proto, port, it["id"]) for proto, port in keep)
                    rules.update((0, "RETURN", None, b, proto, port, it["id"]) for proto, port in _name_keep(it, sites[sb], b))
                    rules.update((2, "RETURN", net, b, None, None, it["id"]) for zone, net in fixed
                                 if zone not in (it["src"], it["dst"]) and not ipaddress.ip_network(net).overlaps(ipaddress.ip_network(b)))
                    rules.update((3, "DROP", None, b, m.get("proto"), m.get("port"), it["id"]) for m in matches)
    return {r: sorted(rules, key=_rule_key) for r, rules in out.items()}


def intent_rules(fw, items):
    """Luật IBN_FW theo router của các intent cho phép trên ngữ cảnh tường lửa fw (nhớ lại theo bộ intent để không tính lại mỗi cặp host)"""
    if not fw or not items:
        return {}
    key = json.dumps(items, sort_keys=True)
    cache = fw.setdefault("_ibn", {})
    if key not in cache:
        cache[key] = allow_plan(items, fw.get("sites") or dict(fw["walls"]), fw["ips"])
    return cache[key]


def intent_hit(rules, src, dst, probe=PING):
    """Luật intent đầu tiên trong chuỗi IBN_FW khớp gói probe từ src tới dst -> {"intent", "action"}; None nếu không luật nào khớp hoặc luật trả về chính sách mặc định"""
    proto, port = probe
    s, d = ipaddress.ip_address(src), ipaddress.ip_address(dst)
    for _, action, a, b, p, pt, iid in rules or ():
        if (a and s not in ipaddress.ip_network(a)) or d not in ipaddress.ip_network(b):
            continue
        if (p and p != proto) or (pt and not _hit(pt, port)):
            continue
        if action == "RETURN":
            return None
        return {"intent": iid, "action": "accept" if action == "ACCEPT" else "deny", **({"deny": True} if a and action == "DROP" else {})}
    return None


def fmt_ibn(name, argv):
    """Lệnh iptables dạng chữ, có tên router để biết chạy ở đâu"""
    return f"{name}# " + " ".join(argv)


def ibn_rule_argv(rule):
    """Lệnh iptables thêm một luật vào cuối chuỗi IBN_FW (luật đầu chuỗi: gói trả lời của kết nối đã mở đi tiếp như cũ, gói chiều đi vẫn xét luật)"""
    if rule == EST_RULE:
        return ["iptables", "-w", "-A", IBN_CHAIN, "-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED", "--ctdir", "REPLY", "-m", "comment",
                "--comment", IBN_EST, "-j", "RETURN"]
    _, action, src, dst, proto, port, iid = rule
    argv = ["iptables", "-w", "-A", IBN_CHAIN] + (["-s", src] if src else []) + ["-d", dst]
    if proto:
        argv += ["-p", proto] + (["--dport", str(port).replace("-", ":")] if port else [])
    return argv + ["-m", "comment", "--comment", f"{IBN_TAG}{iid}", "-j", action]


def _flag(body, flag):
    """Giá trị đi sau một cờ trong dòng iptables -S (bỏ ngoặc kép)"""
    m = re.search(rf"(?:^|\s){re.escape(flag)}\s+(\S+)", body)
    return m.group(1).strip('"') if m else None


def parse_ibn(text):
    """Kết quả iptables -S IBN_FW -> [luật] theo thứ tự (luật đầu chuỗi là EST_RULE; luật không mang chú thích ibn<id> có id None)"""
    out = []
    for line in (text or "").splitlines():
        m = _IBN_LINE.match(line.strip())
        if not m:
            continue
        body = m.group(1)
        tag = _flag(body, "--comment")
        if tag == IBN_EST:
            out.append(EST_RULE)
            continue
        hit = re.fullmatch(rf"{IBN_TAG}(\d+)", tag or "")
        action, port, src, proto = _flag(body, "-j"), _flag(body, "--dport"), _flag(body, "-s"), _flag(body, "-p")
        out.append((_rank(action, src, proto), action, src, _flag(body, "-d"), proto, port.replace(":", "-") if port else None, int(hit.group(1)) if hit else None))
    return out


def ibn_jump(forward_text):
    """(luật nhảy vào IBN_FW: True đứng trước luật cho qua kết nối đã mở, None có nhưng đứng sau, False chưa có; vị trí chèn luật nhảy)"""
    at = est = None
    for i, l in enumerate(l for l in (forward_text or "").splitlines() if l.strip().startswith("-A FORWARD")):
        at = i if at is None and re.search(rf"-j {IBN_CHAIN}(\s|$)", l) else at
        est = i if est is None and f"--comment {EST_TAG}" in l else est
    return (False if at is None else True if est is None or at < est else None), 1


def ibn_sync_argv(rules, jump, cur, pos):
    """Lệnh đưa chuỗi IBN_FW của một router về đúng luật mong muốn (cur None: chưa có chuỗi; không còn luật nào thì gỡ chuỗi)"""
    if not rules:
        out = [["iptables", "-w", "-D", "FORWARD", "-m", "comment", "--comment", IBN_JUMP, "-j", IBN_CHAIN]] if jump is not False else []
        return out + ([["iptables", "-w", "-F", IBN_CHAIN], ["iptables", "-w", "-X", IBN_CHAIN]] if cur is not None else [])
    want = [EST_RULE] + list(rules)
    out = [["iptables", "-w", "-N", IBN_CHAIN]] if cur is None else []
    if cur != want:
        out += [["iptables", "-w", "-F", IBN_CHAIN]] + [ibn_rule_argv(r) for r in want]
    if jump is None:
        out.append(["iptables", "-w", "-D", "FORWARD", "-m", "comment", "--comment", IBN_JUMP, "-j", IBN_CHAIN])
    if not jump:
        out.append(["iptables", "-w", "-I", "FORWARD", str(pos), "-m", "comment", "--comment", IBN_JUMP, "-j", IBN_CHAIN])
    return out


def describe_rule(rule):
    """Câu ngắn cho một luật IBN_FW, vd. "cho phép 10.6.50.0/24 → 10.6.60.0/24 (tcp 445)"."""
    _, action, src, dst, proto, port, _ = rule
    svc = f" ({proto}{' ' + port if port else ''})" if proto else ""
    if action == "DROP":
        return f"chặn {src or 'mọi nguồn khác'} → {dst}{svc}"
    if action == "RETURN":
        return f"giữ chính sách mặc định {src or 'mọi nguồn'} → {dst}{svc}"
    return f"cho phép {src or 'mọi nguồn'} → {dst}{svc}"


def verdict(fw, a, b, probe=PING, rules=None):
    """Quyết định của tường lửa vùng với gói probe host a gửi host b; rules: luật intent cho phép theo router; None nếu không qua tường lửa nào"""
    if not fw:
        return None
    src, dst = fw["ips"].get(a), fw["ips"].get(b)
    if not src or not dst:
        return None
    seen = None
    for name, site in fw["walls"]:
        try:
            p = decide(site, src, dst, probe, (rules or {}).get(site["router"], ()), fw.get("trust"))
        except ValueError:
            continue
        if p is None:
            continue
        hit = {"router": site["router"], "site": name, "policy": p["id"], "name": p["name"], "action": p["action"],
               "intent": p.get("intent"), "by_intent": bool(p.get("by_intent")), "deny": bool(p.get("deny")),
               "from": p["from"], "to": p["to"], "from_label": zone_label(p["from"]), "to_label": zone_label(p["to"])}
        if p["action"] != "accept":
            return hit
        seen = seen or hit
    return seen


def local_zone(fw, host):
    """Tên vùng (VLAN, Server Farm, DMZ...) chứa host trên tường lửa site của nó; None nếu host không sau tường lửa nào."""
    ip = (fw or {}).get("ips", {}).get(host)
    if not ip:
        return None
    for _, site in fw["walls"]:
        addr = ipaddress.ip_address(ip)
        z = next((z for z in site.get("zones") or () if addr in ipaddress.ip_network(z["net"])), None)
        if z:
            return z.get("label") or zone_label(z["zone"])
    return None


def blocks_all(fw, a, b):
    """Tường lửa vùng chặn mọi kết nối mở từ host a tới host b (không chính sách cho phép nào khớp cặp vùng) -> phán quyết chặn, không thì None."""
    if not fw or not fw["ips"].get(a) or not fw["ips"].get(b):
        return None
    for name, site in fw["walls"]:
        try:
            zs, zd = zone_of(site, fw["ips"][a]), zone_of(site, fw["ips"][b])
        except ValueError:
            continue
        if zs == zd or not ({zs, zd} & {z["zone"] for z in site.get("zones") or ()}):
            continue
        srcs, dsts = (_names(site, z, fw["ips"][h], fw.get("trust")) for z, h in ((zs, a), (zd, b)))
        p = next((p for p in POLICIES if not p.get("vip") and any(z in p["src"] for z in srcs) and any(z in p["dst"] for z in dsts)
                  and (p["action"] == "accept" or "all" in p["services"])), IMPLICIT)
        if p["action"] != "accept":
            return {"router": site["router"], "site": name, "policy": p["id"], "name": p["name"], "action": p["action"],
                    "from": zs, "to": zd, "from_label": zone_label(zs), "to_label": zone_label(zd)}
    return None


def allows(fw, a, b, probe=PING, rules=None):
    """Gói probe từ a tới b có lọt qua mọi tường lửa vùng trên đường đi không."""
    hit = verdict(fw, a, b, probe, rules)
    return hit is None or hit["action"] == "accept"


def describe(hit):
    """Câu ngắn cho một phán quyết, vd. "tường lửa r6 chặn DMZ → LAN nội bộ (chính sách #10 Chặn DMZ vào mạng trong)"."""
    if hit.get("by_intent"):
        rule = (f"intent #{hit['intent']}" if hit.get("intent") else "intent đang tạo") + \
            ("" if hit["action"] == "accept" or hit.get("deny") else ": chỉ nguồn được phép mới vào")
    elif hit["policy"] == 0:
        rule = "chặn ngầm định: không có chính sách nào cho phép"
    else:
        rule = f"chính sách #{hit['policy']} {hit['name']}"
    verb = "cho phép" if hit["action"] == "accept" else "chặn"
    return f"tường lửa {hit['router']} {verb} {hit['from_label']} → {hit['to_label']} ({rule})"


def parse_counters(text):
    """Kết quả iptables-save -c -> {"policies": {mã: [gói, byte]}, "default"}; mã 0 là gói rơi vào chính sách mặc định DROP"""
    table, out, default = None, {}, None
    for line in (text or "").splitlines():
        line = line.strip()
        if line.startswith("*"):
            table = line[1:]
            continue
        if table != "filter":
            continue
        m = _CHAIN.match(line)
        if m:
            default = m.group(1)
            if default == "DROP":
                out[0] = [int(m.group(2)), int(m.group(3))]
            continue
        m = _COUNT.match(line)
        t = re.fullmatch(rf"{TAG}(\d+)", m.group(3)) if m else None
        if t:
            cur = out.setdefault(int(t.group(1)), [0, 0])
            cur[0] += int(m.group(1))
            cur[1] += int(m.group(2))
    return {"policies": {str(k): v for k, v in sorted(out.items())}, "default": default}


def _ports_text(services):
    """Chuỗi mô tả các dịch vụ (giao thức và cổng) của chính sách"""
    parts = []
    for proto, ports in port_groups(services):
        parts.append("ICMP echo" if proto == "icmp" else f"{proto.upper()} {', '.join(ports)}")
    return "; ".join(parts)


def policy_view(site, internet, counters=None, owners=None, wan_ips=None, local=False, trust=None):
    """Bảng tường lửa của router để hiển thị: vùng, VIP, chính sách và lượt khớp; wan_ips: {loại WAN: IP cổng}, local: chỉ vùng nội bộ"""
    present = list(dict.fromkeys(z["zone"] for z in site.get("zones") or ())) if local else present_zones(site, internet, trust)
    owners = owners or {}
    if wan_ips is None:
        wans = site.get("wans")
        wan_ips = {w: v.get("ip") for w, v in wans.items()} if isinstance(wans, dict) else {}
    hits = {int(k): {"packets": v[0], "bytes": v[1]}
            for k, v in ((counters or {}).get("policies") or {}).items() if str(k).isdigit() and len(v) == 2}
    wans = wan_types(site)
    zones = [{"zone": z["zone"], "label": z["label"], "kind": "local", "dev": z.get("dev"), "net": z["net"], "gw": z.get("gw"),
              "switch": z.get("switch"), "wans": []} for z in site.get("zones") or ()]
    if not local:
        zones.append({"zone": "sdwan", "label": zone_label("sdwan"), "kind": "remote", "dev": None, "net": router.ENTERPRISE,
                      "gw": None, "switch": None, "wans": wans})
    if internet and not local:
        zones.append({"zone": "internet", "label": zone_label("internet"), "kind": "remote", "dev": None,
                      "net": f"ngoài {router.ENTERPRISE}", "gw": None, "switch": None,
                      "wans": [w for w in wans if w in router.DIA_WANS]})
    vips = []
    public = [wan_ips[w] for w in wans if w in router.DIA_WANS and internet and wan_ips.get(w)]
    for service, targets in vip_groups(vip_targets(site)):
        t = targets[0]
        vips.append({"service": service, "label": VIP_LABELS.get(service, service), "ip": t["ip"], "host": owners.get(t["ip"]),
                     "servers": [{"ip": x["ip"], "host": owners.get(x["ip"]), "zone": x["zone"]} for x in targets],
                     "balance": "round-robin" if len(targets) > 1 else None,
                     "zone": t["zone"], "zone_label": zone_label(t["zone"]), "ports": t["ports"], "public": public})
    rows = []
    for p in POLICIES + (IMPLICIT,):
        src = [z for z in p["src"] if z in present]
        dst = [z for z in p["dst"] if z in present]
        if not p.get("implicit") and not (src and dst):
            continue
        if p.get("vip") and not any(v["zone"] in p["dst"] for v in vips):
            continue
        rows.append({"id": p["id"], "name": p["name"], "from": [zone_label(z) for z in src] or ["Mọi vùng"],
                     "to": [zone_label(z) for z in dst] or ["Mọi vùng"],
                     "services": [SERVICE_LABELS.get(s, s) for s in p["services"]],
                     "ports": "VIP: " + "; ".join(f"{v['label']} TCP {', '.join(v['ports'])}" for v in vips if v["zone"] in p["dst"])
                     if p.get("vip") else ("" if "all" in p["services"] else _ports_text(p["services"])),
                     "action": p["action"], "nat": bool(p.get("nat")), "vip": bool(p.get("vip")),
                     "implicit": bool(p.get("implicit")), "hits": hits.get(p["id"])})
    return {"router": site["router"], "default": "DROP", "zones": zones, "vips": vips, "policies": rows,
            "counted": counters is not None, **({"local": True} if local else {})}
