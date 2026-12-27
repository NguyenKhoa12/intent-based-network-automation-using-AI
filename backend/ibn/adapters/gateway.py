import re
import shlex

ROUTER = "gw0"
TRUNK = f"{ROUTER}-eth0"
PROTO = 27
CHAIN = "IBN_ACL"
ACL_TAG = "ibn"

_ADDR = re.compile(rf"^\d+:\s+{re.escape(TRUNK)}\.(\d+)(?:@\S+)?\s+inet\s+(\S+)")
_LINK = re.compile(rf"^\d+:\s+{re.escape(TRUNK)}\.(\d+)(?:@\S+)?:\s+<([^>]*)>")
_ROUTE = re.compile(r"^(\d+\.\d+\.\d+\.\d+/\d+)\s+via\s+(\d+\.\d+\.\d+\.\d+)")
_DEV_ROUTE = re.compile(rf"^(\d+\.\d+\.\d+\.\d+)(/\d+)?\s+dev\s+{re.escape(TRUNK)}\.(\d+)\b")
_NETCONF = re.compile(rf"\bdev\s+{re.escape(TRUNK)}\.(\d+)\b.*\bproxy_neigh\s+(on|off)\b")


def subif(vlan):
    """Tên cổng con VLAN của router (tối đa 13 ký tự, dưới giới hạn 15 của Linux)."""
    return f"{TRUNK}.{int(vlan)}"


def router_setup():
    """Lệnh ngay sau khi tạo router: bật cổng trunk (không có IP), chuyển tiếp IP, chuỗi luật ACL (rỗng)."""
    return [["ip", "link", "set", "dev", TRUNK, "up"], ["sysctl", "-qw", "net.ipv4.ip_forward=1"]] + acl_setup()


def gateway_add(vlan, ip):
    """Tạo cổng con VLAN mang IP gateway ("192.168.10.1/24")."""
    dev = subif(vlan)
    return [["ip", "link", "add", "link", TRUNK, "name", dev, "type", "vlan", "id", str(int(vlan))],
            ["ip", "addr", "add", ip, "dev", dev],
            ["ip", "link", "set", "dev", dev, "up"]]


def gateway_fix(vlan, ip):
    """Cổng con đã có nhưng sai IP hoặc đang tắt: đặt lại đúng một IP rồi bật."""
    dev = subif(vlan)
    return [["ip", "addr", "flush", "dev", dev], ["ip", "addr", "add", ip, "dev", dev], ["ip", "link", "set", "dev", dev, "up"]]


def gateway_del(vlan):
    """Lệnh gỡ cổng con gateway của VLAN"""
    return [["ip", "link", "del", "dev", subif(vlan)]]


def read_gateways_argv():
    """Lệnh đọc cổng và địa chỉ trên gateway"""
    return [["ip", "-o", "link", "show"], ["ip", "-4", "-o", "addr", "show"]]


def parse_gateways(link_text, addr_text):
    """Cổng con VLAN đang có trên router -> {VLAN: {"ip": "ip/prefix" hoặc None, "up": bool}}."""
    out = {}
    for line in (link_text or "").splitlines():
        m = _LINK.match(line.strip())
        if m:
            out[int(m.group(1))] = {"ip": None, "up": "UP" in m.group(2).split(",")}
    for line in (addr_text or "").splitlines():
        m = _ADDR.match(line.strip())
        if m and int(m.group(1)) in out and out[int(m.group(1))]["ip"] is None:
            out[int(m.group(1))]["ip"] = m.group(2)
    return out


def route_add(dst, via):
    """Lệnh thêm / thay tuyến tĩnh do hệ thống quản lý"""
    return ["ip", "route", "replace", dst, "via", via, "proto", str(PROTO)]


def route_del(dst):
    """Lệnh xóa tuyến tĩnh do hệ thống quản lý"""
    return ["ip", "route", "del", dst, "proto", str(PROTO)]


def read_routes_argv():
    """Lệnh đọc các tuyến tĩnh do hệ thống quản lý"""
    return ["ip", "-4", "route", "show", "proto", str(PROTO)]


def parse_routes(text):
    """Tuyến do intent tạo trên một host -> {dải đích: gateway}."""
    out = {}
    for line in (text or "").splitlines():
        m = _ROUTE.match(line.strip())
        if m:
            out[m.group(1)] = m.group(2)
    return out


def fmt(node, argv):
    """Lệnh hiển thị / ghi log, có tên nút để biết chạy ở đâu."""
    return f"{node}# " + " ".join(argv)


def _proxy_key(vlan, on=True):
    """Khóa sysctl bật / tắt proxy ARP trên cổng con VLAN"""
    return f"net.ipv4.conf.{subif(vlan).replace('.', '/')}.proxy_arp={1 if on else 0}"


def proxy_add(vlan):
    """Tạo cổng con VLAN không mang IP, bật proxy ARP."""
    dev = subif(vlan)
    return [["ip", "link", "add", "link", TRUNK, "name", dev, "type", "vlan", "id", str(int(vlan))],
            ["ip", "link", "set", "dev", dev, "up"],
            ["sysctl", "-qw", _proxy_key(vlan)]]


def proxy_fix(vlan):
    """Cổng con đã có nhưng đang mang IP (từng là gateway của LAN), tắt proxy ARP hoặc đang tắt: đưa về đúng."""
    dev = subif(vlan)
    return [["ip", "addr", "flush", "dev", dev], ["sysctl", "-qw", _proxy_key(vlan)], ["ip", "link", "set", "dev", dev, "up"]]


def proxy_off(vlan):
    """Cổng con chuyển từ proxy ARP sang gateway của LAN: tắt proxy ARP (chạy trước gateway_fix)."""
    return [["sysctl", "-qw", _proxy_key(vlan, False)]]


def read_netconf_argv():
    """Lệnh đọc cấu hình mạng IPv4 (netconf) của các cổng"""
    return ["ip", "-4", "netconf", "show"]


def parse_proxy(text):
    """Kết quả 'ip -4 netconf show' -> {VLAN: proxy ARP đang bật?} của các cổng con (IPv4: proxy_neigh = proxy_arp)."""
    out = {}
    for line in (text or "").splitlines():
        m = _NETCONF.search(line)
        if m:
            out[int(m.group(1))] = m.group(2) == "on"
    return out


def host_route_add(ip, vlan):
    """Tuyến /32 trên router tới một host của VLAN được định tuyến, ra cổng con VLAN của host đó."""
    return ["ip", "route", "replace", f"{ip.split('/')[0]}/32", "dev", subif(vlan), "proto", str(PROTO)]


def parse_host_routes(text):
    """Tuyến /32 do intent tạo trên router -> {"ip/32": VLAN của cổng ra}."""
    out = {}
    for line in (text or "").splitlines():
        m = _DEV_ROUTE.match(line.strip())
        if m and m.group(2) in (None, "/32"):
            out[f"{m.group(1)}/32"] = int(m.group(3))
    return out


def acl_setup():
    """Chuỗi luật riêng của intent ACL, gắn vào ĐẦU chuỗi FORWARD (lọc trước mọi luật khác)."""
    return [["iptables", "-w", "-N", CHAIN], ["iptables", "-w", "-I", "FORWARD", "1", "-j", CHAIN]]


def acl_read_argv():
    """Đọc chuỗi FORWARD (có luật nhảy sang CHAIN chưa) rồi các luật trong CHAIN (chuỗi chưa có thì lệnh lỗi)."""
    return [["iptables", "-w", "-S", "FORWARD"], ["iptables", "-w", "-S", CHAIN]]


def _net32(a):
    """Thêm /32 cho địa chỉ đơn"""
    return a if "/" in a else f"{a}/32"


def acl_key(iid, src, dst, m):
    """Khóa so sánh của một luật ACL (không phụ thuộc cách iptables in lại): (intent, nguồn, đích, giao thức, cổng)."""
    port = m.get("port")
    return (int(iid), _net32(src), _net32(dst), m.get("proto"), port.replace("-", ":") if port else None)


def acl_rule(key):
    """Lệnh thêm một luật ACL (cuối CHAIN): chặn kết nối do src mở tới dst, kể cả kết nối đang dùng; gói trả lời vẫn đi (khớp dịch vụ nếu có)."""
    iid, src, dst, proto, port = key
    argv = ["iptables", "-w", "-A", CHAIN, "-s", src, "-d", dst]
    if proto:
        argv += ["-p", proto]
    if port:
        argv += ["--dport", port]
    return argv + ["-m", "conntrack", "--ctdir", "ORIGINAL", "-m", "comment", "--comment", f"{ACL_TAG}{iid}", "-j", "DROP"]


def parse_acl(forward_text, chain_text):
    """Kết quả acl_read_argv"""
    jump = any(line.split() == ["-A", "FORWARD", "-j", CHAIN] for line in (forward_text or "").splitlines())
    rules = {}
    for line in (chain_text or "").splitlines():
        tok = shlex.split(line)
        if len(tok) < 2 or tok[0] != "-A" or tok[1] != CHAIN:
            continue
        opt = {}
        for i, t in enumerate(tok):
            if t in ("-s", "-d", "-p", "--dport", "--comment") and i + 1 < len(tok):
                opt[t] = tok[i + 1]
        tag = opt.get("--comment", "")
        iid = int(tag[len(ACL_TAG):]) if tag.startswith(ACL_TAG) and tag[len(ACL_TAG):].isdigit() else None
        key = (iid, _net32(opt.get("-s", "0.0.0.0/0")), _net32(opt.get("-d", "0.0.0.0/0")), opt.get("-p"), opt.get("--dport"))
        rules[key] = ["iptables", "-w", "-D"] + tok[1:]
    return {"jump": jump, "chain": chain_text is not None, "rules": rules}


def describe_acl(key):
    """Chuỗi mô tả một luật ACL: nguồn → đích (giao thức, cổng)"""
    iid, src, dst, proto, port = key
    what = f"{proto}{' ' + port if port else ''}" if proto else "mọi gói IP"
    return f"{src} → {dst} ({what})"
