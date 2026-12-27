import ipaddress

from . import firewall, trunk

VLAN_MIN, VLAN_MAX = 2, 4094


def check_vlan(node, value):
    """VLAN access khai báo cho host trong file topo (vlan=30): số nguyên 2–4094."""
    if type(value) is not int or not VLAN_MIN <= value <= VLAN_MAX:
        raise ValueError(f"{node}: vlan phải là số nguyên {VLAN_MIN}–{VLAN_MAX}")
    return value


def check_segments(node, value):
    """VLAN dựng sẵn của router biên segments=((VLAN, tên, vùng, "IP gateway/prefix"), ...) -> [{vlan, name, zone, ip, net}]."""
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError(f"{node}: segments phải là danh sách (VLAN, tên, vùng, IP gateway/prefix)")
    out, seen, zones = [], set(), set()
    for item in value:
        if not isinstance(item, (list, tuple)) or len(item) != 4:
            raise ValueError(f"{node}: mỗi phần tử segments là (VLAN, tên, vùng, IP gateway/prefix)")
        vlan, name, zone, ip = item
        check_vlan(node, vlan)
        if vlan in seen:
            raise ValueError(f"{node}: VLAN {vlan} khai báo hai lần trong segments")
        firewall.check_zone(zone)
        if zone in zones or zone == firewall.LAN:
            raise ValueError(f"{node}: vùng {zone!r} của VLAN {vlan} bị trùng")
        try:
            iface = ipaddress.ip_interface(str(ip))
        except ValueError:
            raise ValueError(f"{node}: IP gateway của VLAN {vlan} không hợp lệ: {ip}") from None
        if iface.version != 4 or not 16 <= iface.network.prefixlen <= 29 or iface.ip == iface.network.network_address:
            raise ValueError(f"{node}: IP gateway của VLAN {vlan} phải là IPv4 trong dải /16–/29: {ip}")
        seen.add(vlan)
        zones.add(zone)
        out.append({"vlan": vlan, "name": str(name or f"VLAN {vlan}"), "zone": zone, "ip": str(iface),
                    "net": str(iface.network)})
    nets = [ipaddress.ip_network(s["net"]) for s in out]
    for a, b in ((a, b) for i, a in enumerate(nets) for b in nets[i + 1:]):
        if a.overlaps(b):
            raise ValueError(f"{node}: dải {a} và {b} của segments trùng nhau")
    return sorted(out, key=lambda s: s["vlan"])


def subif(dev, vlan):
    """Tên cổng con VLAN trên cổng LAN của router: r6-eth0.30 (dưới giới hạn 15 ký tự của Linux)."""
    name = f"{dev}.{int(vlan)}"
    if len(name) > 15:
        raise ValueError(f"Tên cổng con {name} dài quá 15 ký tự")
    return name


def entries(lan, segments):
    """Cổng con VLAN dạng cổng phía LAN của router (cho firewall.site_zones), cùng switch với cổng LAN chính lan."""
    spare = {"standby": lan["standby"]} if lan.get("standby") else {}
    return [{"dev": subif(lan["dev"], s["vlan"]), "ip": s["ip"], "switch": lan.get("switch"), "zone": s["zone"],
             "label": s["name"], "vlan": s["vlan"], **spare} for s in segments]


def subif_commands(dev, segment):
    """Lệnh tạo (hoặc đặt lại) cổng con VLAN mang IP gateway, chạy được nhiều lần."""
    name = subif(dev, segment["vlan"])
    return [["ip", "link", "add", "link", dev, "name", name, "type", "vlan", "id", str(segment["vlan"])],
            ["ip", "addr", "replace", segment["ip"], "dev", name],
            ["ip", "link", "set", "dev", name, "up"]]


def exists_error(err):
    """Lỗi "đã có cổng" của ip link add (dựng lại khi cổng con còn từ trước) thì bỏ qua."""
    return bool(err) and "File exists" in err


def tag_argv(ports):
    """Một lệnh ovs-vsctl (một giao dịch) gắn VLAN access cho các cổng {cổng: VLAN}."""
    argv = ["ovs-vsctl"]
    for port, vlan in sorted(ports.items()):
        argv += ["--", "set", "port", port, f"tag={int(vlan)}"]
    return argv


def terminals(hosts, routers):
    """Điểm cuối của từng VLAN dựng sẵn cho cắt tỉa trunk: {VLAN: {switch có máy, "router@switch"}}."""
    out = {}
    for h in hosts.values():
        if h.get("vlan") is not None and h.get("switch"):
            out.setdefault(int(h["vlan"]), set()).add(h["switch"])
    for name, zones in routers.items():
        for z in zones:
            if z.get("vlan") is not None and z.get("switch"):
                out.setdefault(int(z["vlan"]), set()).update(trunk.node_at(name, s) for s in (z["switch"], z.get("standby")) if s)
    return out
