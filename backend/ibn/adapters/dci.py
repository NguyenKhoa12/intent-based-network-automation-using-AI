import re

VNI_BASE = 20000
VXLAN_PORT = 4789
MTU = 1500
FLOOD_MAC = "00:00:00:00:00:00"
UNDERLAYS = ("mpls", "internet", "lte")

_VX = re.compile(r"^\d+:\s+dvx(\d+)(?:@\S+)?:.*?\svxlan id (\d+)\b.*?\slocal (\d+\.\d+\.\d+\.\d+)")
_LINK = re.compile(r"^\d+:\s+([^\s@:]+)(?:@\S+)?:\s+<")
_MASTER = re.compile(r"\smaster\s+(\S+)")
_FDB = re.compile(r"^00:00:00:00:00:00\s+dev\s+dvx(\d+)\s+dst\s+(\d+\.\d+\.\d+\.\d+)")


def vni_of(vlan):
    """VLAN -> VNI của VXLAN"""
    return VNI_BASE + int(vlan)


def underlay(site_wans):
    """Đường WAN mang VXLAN của một LAN: loại đường đầu tiên (theo UNDERLAYS) mà mọi site của LAN cùng có"""
    return next((w for w in UNDERLAYS if all(w in set(v) for v in site_wans.values())), None)


def names(vlan, lan_dev):
    """(bridge, vxlan, cổng con VLAN) của một VLAN trên một router."""
    v = int(vlan)
    return f"dci{v}", f"dvx{v}", f"{lan_dev}.{v}"


def add(vlan, lan_dev, local, peers):
    """Lệnh trải VLAN qua router: bridge + cổng con VLAN + vxlan + nhân bản BUM tới router các campus kia."""
    br, vx, sub = names(vlan, lan_dev)
    cmds = [["ip", "link", "add", br, "type", "bridge"],
            ["ip", "link", "add", "link", lan_dev, "name", sub, "type", "vlan", "id", str(int(vlan))],
            ["ip", "link", "add", vx, "mtu", str(MTU), "type", "vxlan", "id", str(vni_of(vlan)), "local", local,
             "dstport", str(VXLAN_PORT)],
            ["ip", "link", "set", sub, "master", br],
            ["ip", "link", "set", vx, "master", br]]
    cmds += [["bridge", "fdb", "append", FLOOD_MAC, "dev", vx, "dst", p] for p in sorted(peers)]
    return cmds + [["ip", "link", "set", d, "up"] for d in (br, sub, vx)]


def remove(vlan, lan_dev):
    """Lệnh gỡ bridge, cổng VXLAN và cổng con VLAN của kết nối liên trung tâm dữ liệu"""
    br, vx, sub = names(vlan, lan_dev)
    return [["ip", "link", "del", vx], ["ip", "link", "del", sub], ["ip", "link", "del", br]]


def read_argv():
    """Đọc: mọi cổng (để biết cổng con nào đã gắn vào bridge nào), chi tiết vxlan, bảng fdb."""
    return [["ip", "-o", "link", "show"], ["ip", "-d", "-o", "link", "show", "type", "vxlan"], ["bridge", "fdb", "show"]]


def parse(link_text, vxlan_text, fdb_text, lan_dev):
    """Kết quả read_argv"""
    out = {}
    for line in (vxlan_text or "").splitlines():
        m = _VX.match(line.strip())
        if m:
            out[int(m.group(1))] = {"vni": int(m.group(2)), "local": m.group(3), "peers": [], "port": False}
    for line in (fdb_text or "").splitlines():
        m = _FDB.match(line.strip())
        if m and int(m.group(1)) in out:
            out[int(m.group(1))]["peers"].append(m.group(2))
    for line in (link_text or "").splitlines():
        m = _LINK.match(line.strip())
        if not m:
            continue
        dev = m.group(1)
        mm = _MASTER.search(line)
        master = mm.group(1) if mm else None
        if dev.startswith(lan_dev + ".") and dev[len(lan_dev) + 1:].isdigit():
            v = int(dev[len(lan_dev) + 1:])
            if v in out and master == f"dci{v}":
                out[v]["port"] = True
    for v in out:
        out[v]["peers"] = sorted(out[v]["peers"])
    return out


def wanted(vlan, local, peers):
    """Trạng thái mong muốn của VLAN mở rộng qua DCI: VNI, địa chỉ cục bộ, các đầu xa"""
    return {"vni": vni_of(vlan), "local": local, "peers": sorted(peers), "port": True}


def fmt(node, argv):
    """Chuỗi hiển thị một lệnh chạy trên thiết bị (thiết bị# lệnh)"""
    return f"{node}# " + " ".join(argv)
