import ipaddress
import re

VNI_BASE = 10000
VXLAN_PORT = 4789
UNDERLAY_MTU = 9000
OVERLAY_MTU = 1500
BRIDGE = "br0"
DEFAULT_VLANS = (1,) + tuple(range(10, 101, 10))
FLOOD_MAC = "00:00:00:00:00:00"
MAX_VNI = 16777215
FALLBACK_METRIC = "1000"
_VXLAN = re.compile(r"^\d+:\s+vx(\d+)(?:@\S+)?:.*?\svxlan id (\d+)")


def vni_of(vlan):
    """VLAN -> VNI của VXLAN"""
    return VNI_BASE + int(vlan)


def vx_dev(vlan):
    """Tên cổng VXLAN của VLAN"""
    return f"vx{int(vlan)}"


def check_vlans(vlans):
    """Danh sách VLAN của fabric khai báo trong file topo -> danh sách tăng dần, không trùng."""
    out = []
    for v in vlans:
        if type(v) is not int or not 1 <= v <= 4094:
            raise ValueError(f"VLAN của fabric phải là số nguyên 1–4094 (gặp {v!r})")
        out.append(v)
    if not out:
        raise ValueError("Fabric phải có ít nhất một VLAN")
    return sorted(set(out))


def check_loopback(ip):
    """Địa chỉ loopback của VTEP (IPv4, không kèm prefix)."""
    try:
        return str(ipaddress.IPv4Address(str(ip)))
    except ValueError:
        raise ValueError(f"Địa chỉ loopback của VTEP không hợp lệ: {ip!r}") from None


def underlay_commands(model):
    """{tên nút: [argv...]}: underlay lớp 3 của spine và VTEP; tuyến tĩnh tới loopback VTEP mang metric FALLBACK_METRIC, chỉ dùng khi OSPF (BIRD) không chạy"""
    out = {}
    for name, sp in model["spines"].items():
        cmds = [["sysctl", "-qw", "net.ipv4.ip_forward=1"], ["sysctl", "-qw", "net.ipv4.conf.all.rp_filter=0"]]
        for l in sp["links"]:
            cmds.append(["ip", "link", "set", "dev", l["dev"], "mtu", str(UNDERLAY_MTU)])
            cmds.append(["sysctl", "-qw", f"net.ipv4.conf.{l['dev']}.rp_filter=0"])
            lb = model["vteps"][l["peer"]]["loopback"]
            cmds.append(["ip", "route", "replace", f"{lb}/32", "via", l["peer_ip"], "dev", l["dev"], "metric", FALLBACK_METRIC])
        out[name] = cmds
    for name, vt in model["vteps"].items():
        cmds = [["sysctl", "-qw", "net.ipv4.conf.all.rp_filter=0"],
                ["ip", "addr", "replace", f"{vt['loopback']}/32", "dev", "lo"]]
        for u in vt["uplinks"]:
            cmds.append(["ip", "link", "set", "dev", u["dev"], "mtu", str(UNDERLAY_MTU)])
            cmds.append(["sysctl", "-qw", f"net.ipv4.conf.{u['dev']}.rp_filter=0"])
        for other, ov in sorted(model["vteps"].items()):
            if other == name or not vt["uplinks"]:
                continue
            route = ["ip", "route", "replace", f"{ov['loopback']}/32", "metric", FALLBACK_METRIC]
            for u in vt["uplinks"]:
                route += ["nexthop", "via", u["peer_ip"], "dev", u["dev"]]
            cmds.append(route)
        out[name] = cmds
    return out


def _remotes(model, name):
    """Địa chỉ loopback của các VTEP khác trong fabric"""
    return [ov["loopback"] for other, ov in sorted(model["vteps"].items()) if other != name]


def vni_add(model, name, vlan, vni=None):
    """Lệnh tạo VNI cho một VLAN trên VTEP name: cổng vxlan, gắn vào bridge đúng VLAN"""
    vt, dev = model["vteps"][name], vx_dev(vlan)
    cmds = [["ip", "link", "add", dev, "mtu", str(OVERLAY_MTU), "type", "vxlan", "id", str(vni or vni_of(vlan)),
             "local", vt["loopback"], "dstport", str(VXLAN_PORT)],
            ["ip", "link", "set", dev, "master", BRIDGE]]
    if vlan != 1:
        cmds.append(["bridge", "vlan", "del", "dev", dev, "vid", "1"])
        cmds.append(["bridge", "vlan", "add", "dev", dev, "vid", str(vlan), "pvid", "untagged"])
        cmds.append(["bridge", "vlan", "add", "dev", vt["access_dev"], "vid", str(vlan)])
    cmds += [["bridge", "fdb", "append", FLOOD_MAC, "dev", dev, "dst", r] for r in _remotes(model, name)]
    cmds.append(["ip", "link", "set", dev, "up"])
    return cmds


def vni_del(model, name, vlan):
    """Lệnh gỡ VNI của một VLAN khỏi VTEP name (cổng vxlan và VLAN trên cổng trunk tới leaf)."""
    return [["ip", "link", "del", vx_dev(vlan)],
            ["bridge", "vlan", "del", "dev", model["vteps"][name]["access_dev"], "vid", str(int(vlan))]]


def read_vnis_argv():
    """Lệnh đọc các cổng VXLAN đang có"""
    return ["ip", "-d", "-o", "link", "show", "type", "vxlan"]


def parse_vnis(text):
    """Cổng vxlan đang có trên một VTEP -> {VLAN: VNI} (theo tên cổng vx<VLAN>)."""
    out = {}
    for line in (text or "").splitlines():
        m = _VXLAN.match(line.strip())
        if m:
            out[int(m.group(1))] = int(m.group(2))
    return out


def static_vlans(model):
    """VLAN có VNI cố định từ lúc dựng fabric (không bao giờ bị gỡ theo intent)."""
    return sorted({v for vt in model["vteps"].values() for v in vt["vlans"]})


def overlay_commands(model):
    """{tên VTEP: [argv...]}: bridge lọc VLAN, mỗi VLAN trong danh sách cố định một cổng vxlan"""
    out = {}
    for name, vt in model["vteps"].items():
        cmds = [["ip", "link", "add", BRIDGE, "type", "bridge", "vlan_filtering", "1"],
                ["ip", "link", "set", vt["access_dev"], "master", BRIDGE]]
        for v in vt["vlans"]:
            cmds += vni_add(model, name, v)
        cmds.append(["ip", "link", "set", BRIDGE, "up"])
        out[name] = cmds
    return out


def summary(model):
    """Thông tin fabric cho website / netlab-agent status: số spine, VTEP, VLAN ↔ VNI."""
    vlans = sorted({v for vt in model["vteps"].values() for v in vt["vlans"]})
    return {"spines": sorted(model["spines"]), "vteps": {n: {"leaf": vt["leaf"], "loopback": vt["loopback"]}
                                                         for n, vt in sorted(model["vteps"].items())},
            "vlans": vlans, "vnis": {str(v): vni_of(v) for v in vlans}}


def fmt(node, argv):
    """Lệnh hiển thị / ghi log, có tên nút để biết chạy ở đâu."""
    return f"{node}# " + " ".join(argv)
