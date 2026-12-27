from ...adapters import firewall
from ...intent import allow_side, natural_key

ZONES = {"server": "Server Farm", "dmz": "DMZ", "mgmt": "vùng quản trị"}
NAMING = {"dns": "DNS", "dhcp": "DHCP"}
OWNED = "do sơ đồ mạng đặt cố định, IBN không đổi, kể cả với Super Admin"


def naming_hosts(topo):
    """{máy: tên dịch vụ} của các máy chủ DNS / DHCP trong mạng"""
    out = {}
    for h, v in ((topo or {}).get("hosts") or {}).items():
        have = [label for s, label in NAMING.items() if s in (v.get("services") or ())]
        if have:
            out[h] = ", ".join(sorted(have, reverse=True))
    return out


def host_zones(topo):
    """{máy: vùng tường lửa} của mọi máy nằm sau tường lửa vùng"""
    fw, out = firewall.zoning(topo), {}
    for h, ip in fw["ips"].items() if fw else ():
        zone = next((z for z in (firewall.zone_of(s, ip) for _, s in fw["walls"]) if z not in firewall.REMOTE), None)
        if zone and firewall.is_host_ref(h):
            out[h] = zone
    return out


def locked_hosts(topo):
    """{máy: vai trò} của các thiết bị cố định: máy ở Server Farm, DMZ, vùng quản trị và mọi máy chủ DNS / DHCP"""
    names = naming_hosts(topo)
    out = {h: ZONES[z] for h, z in host_zones(topo).items() if z in ZONES}
    for h, what in names.items():
        out[h] = ", ".join(x for x in (out.get(h), f"máy chủ {what}") if x)
    return dict(sorted(out.items(), key=lambda x: natural_key(x[0])))


def vlan_label(vid, topo):
    """Tên của một VLAN dựng sẵn trong sơ đồ mạng; None nếu không phải VLAN dựng sẵn"""
    if str(vid) not in {str(v) for v in (topo or {}).get("day0") or ()}:
        return None
    sites = ((topo or {}).get("sdwan") or {}).get("sites") or {}
    z = next((z for s in sites.values() for z in s.get("zones") or () if str(z.get("vlan")) == str(vid)), None)
    return (z.get("label") or firewall.zone_label(z["zone"])) if z else "VLAN của sơ đồ mạng"


def vlan_error(vid, topo, free=None):
    """Câu từ chối tạo / đổi một VLAN dựng sẵn, kèm số VLAN còn trống"""
    label = vlan_label(vid, topo)
    return f"VLAN {vid} ({label}) {OWNED}: chọn số VLAN khác{f', ví dụ VLAN {free}' if free else ''}." if label else None


def _listed(hosts, locked):
    """Các máy kèm vai trò, vd. "h43 (Server Farm, máy chủ DNS, DHCP)" """
    return "; ".join(f"{h} ({locked[h]})" for h in sorted(hosts, key=natural_key))


def _segment_errors(type_, p, topo, locked):
    """VLAN / LAN lấy thiết bị cố định, hoặc cắm máy mới vào switch chỉ có thiết bị cố định"""
    what, out = type_.upper(), []
    mine = [h for h in p.get("hosts") or [] if h in locked]
    if mine:
        out.append(f"{_listed(mine, locked)}: VLAN và IP của thiết bị này {OWNED}, nên không đưa vào {what} khác. Muốn đổi phòng nào được dùng dịch vụ nào "
                   'thì nhập câu cho phép / chặn, ví dụ "Chặn Kinh doanh truy cập SSH của Server Farm".')
    switch = p.get("switch") if type_ == "lan" and p.get("new_hosts") else None
    near = [h for h, v in topo["hosts"].items() if switch and v.get("switch") == switch]
    if near and all(h in locked for h in near):
        out.append(f"Switch {switch} chỉ nối thiết bị cố định ({_listed(near, locked)}): không cắm máy mới của LAN vào đây, hãy chọn switch của phòng ban.")
    return out


def _block_errors(p, topo, locked):
    """Chặn hẳn hai máy: không cắt máy chủ DNS / DHCP, máy quản trị, hay hai thiết bị cố định với nhau"""
    names, zones, ends = naming_hosts(topo), host_zones(topo), (p.get("src"), p.get("dst"))
    for h, other in (ends, ends[::-1]):
        if h in names:
            return [f"{h} là máy chủ {names[h]} dùng chung: chặn cả máy thì {other} mất {names[h]}, nên IBN không chặn, kể cả với Super Admin. Muốn cấm các dịch vụ khác "
                    f'thì nhập "Chặn {other} truy cập {allow_side(zones[h]) if h in zones else h}": hệ thống tự giữ lại DNS và DHCP.']
    for h in ends:
        if zones.get(h) == "mgmt":
            return [f"{h} là máy quản trị mạng: đường quản lý thiết bị {OWNED}, nên không chặn máy này."]
    return [f"{_listed(ends, locked)}: liên lạc giữa hai thiết bị cố định {OWNED}."] if all(h in locked for h in ends) else []


def _allow_errors(p, topo, locked):
    """Cho phép / chặn theo phòng ban, vùng: không mở vùng cố định cho Khách, không mở thêm đường vào vùng quản trị, không cắt DNS / DHCP và quyền của máy quản trị"""
    zones, names = host_zones(topo), naming_hosts(topo)
    src, dst, deny = p["src"], p["dst"], bool(p.get("deny"))
    zone = {r: zones.get(r) if firewall.is_host_ref(r) else r for r in (src, dst)}
    inside = {r: {h for h in locked if h == r or zones.get(h) == r} for r in (src, dst)}
    a, b = allow_side(src), allow_side(dst)
    if not deny and zone[dst] == "mgmt":
        return [f"Không mở thêm đường vào vùng quản trị ({b}): quyền vào vùng này {OWNED}."]
    if not deny and zone[src] == "guest" and inside[dst]:
        return [f"Không mở cho Khách vào {b}: đây là nơi có thiết bị cố định ({_listed(sorted(inside[dst], key=natural_key)[:3], locked)}{'...' if len(inside[dst]) > 3 else ''}), "
                "Khách chỉ được ra Internet."]
    if deny and zone[src] == "mgmt":
        return [f"Không chặn {a}: đường quản lý thiết bị {OWNED}."]
    if p.get("service") == "dns" and (deny or p.get("only")) and any(h in names for h in inside[dst]):
        return [f"Không chặn DNS của {b}: cả doanh nghiệp hỏi tên miền ở đây, mất DNS thì các phòng không vào được web và ứng dụng theo tên."]
    if deny and inside[src] and inside[dst]:
        return [f"{a} và {b} đều có thiết bị cố định: liên lạc giữa hai bên {OWNED}."]
    return []


def errors(type_, p, topo):
    """Các lỗi khóa thiết bị cố định của một intent; rỗng nếu intent không đụng tới thiết bị cố định"""
    locked = locked_hosts(topo)
    if not locked:
        return []
    if type_ in ("vlan", "lan"):
        return _segment_errors(type_, p, topo, locked)
    if type_ == "qos":
        mine = [h for h in p.get("hosts") or [] if h in locked]
        return [f"{_listed(mine, locked)}: băng thông và mức ưu tiên của thiết bị này {OWNED}. Hãy đặt cho máy người dùng, hoặc chọn đường WAN cho ứng dụng, "
                'ví dụ "Ưu tiên ERP tại CN2 đi MPLS, dự phòng Internet".'] if mine else []
    if type_ == "block":
        return _block_errors(p, topo, locked)
    return _allow_errors(p, topo, locked) if type_ == "allow" else []
