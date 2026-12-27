import re

from .fulfillment.translation import sdwan
from .fulfillment.translation.policy import lan_members, lan_switch

TYPE_LABELS = {"vlan": "VLAN", "block": "Chặn truy cập (LAN)", "lan": "LAN (dải IP riêng)", "sdwan": "SD-WAN (chọn đường)",
               "qos": "QoS (băng thông, ưu tiên)", "route": "Định tuyến giữa VLAN", "acl": "ACL trên router gateway",
               "allow": "Cho phép / chặn giữa vùng (tường lửa)"}
HOST_RE = re.compile(r"^h\d{1,6}$")
PRIORITY_LABELS = {"high": "ưu tiên cao", "low": "ưu tiên thấp"}


def side(p, k):
    """Một phía của intent ACL dạng chữ: "LAN KeToan" hoặc "VLAN 10"."""
    return f"LAN {p[k]}" if p.get(k) else f"VLAN {p.get(k + '_vlan')}"


def allow_side(ref):
    """Tên hiển thị một phía của intent cho phép: host giữ nguyên, vùng ra tên phòng ban / vùng"""
    from .adapters.firewall import zone_label
    return ref if HOST_RE.match(str(ref)) else zone_label(ref)


def allow_verb(p):
    """Động từ của intent tường lửa vùng: Chặn, Chỉ cho phép hay Cho phép"""
    return "Chặn" if p.get("deny") else "Chỉ cho phép" if p.get("only") else "Cho phép"


def allow_text(p):
    """Câu ngắn của intent cho phép, vd. "Chỉ cho phép IT → Camera (mọi lưu lượng) tại HQ"."""
    from .fulfillment.translation.services import label
    s = f"{allow_verb(p)} {allow_side(p['src'])} → {allow_side(p['dst'])} ({label(p.get('service'))})"
    return s + (f" tại {p['site']}" if p.get("site") else "")


def qos_text(p):
    """Phần QoS của intent dạng chữ, vd. "tối đa 10 Mbps, bảo đảm 5 Mbps, ưu tiên cao"."""
    parts = []
    if p.get("rate"):
        parts.append(f"tối đa {p['rate']:g} Mbps mỗi chiều")
    if p.get("min"):
        parts.append(f"bảo đảm {p['min']:g} Mbps")
    if p.get("priority"):
        parts.append(PRIORITY_LABELS.get(p["priority"], p["priority"]))
    return ", ".join(parts)


def summarize(type_, p):
    """Một dòng người dùng đọc được, vd. "VLAN 10 (KeToan): h1, h2"."""
    if type_ == "vlan":
        return f"VLAN {p['vlan_id']}" + (f" ({p['name']})" if p.get("name") else "") + f": {', '.join(p['hosts'])}"
    if type_ == "lan":
        s = f"LAN {p['name']} {p['subnet']} · VLAN {p['vlan_id']}: {', '.join(lan_members(p)) or 'chưa có host'}"
        sw = lan_switch(p)
        if sw:
            s += f" · switch mới {sw} → {p['switch']}"
        elif p.get("new_hosts"):
            s += f" · host mới nối vào {p['switch']}"
        return s
    if type_ == "sdwan":
        return sdwan.summarize(p)
    if type_ == "qos":
        return f"QoS {', '.join(p['hosts'])}: {qos_text(p)}"
    if type_ == "route":
        return "Định tuyến " + " ↔ ".join([f"LAN {n}" for n in p["lans"]] + [f"VLAN {v}" for v in p.get("vlans") or []])
    if type_ == "acl":
        from .fulfillment.translation.services import label
        return f"ACL gateway: chặn {side(p, 'src')} → {side(p, 'dst')} ({label(p.get('service'))})"
    if type_ == "allow":
        return allow_text(p)
    return f"Chặn {p['src']} ↔ {p['dst']}"


def hosts_of(type_, p):
    """Host CÓ SẴN mà intent nhắc tới (host mới của LAN do hệ thống tạo nên không tính)."""
    if type_ in ("vlan", "lan", "qos"):
        return list(p["hosts"])
    if type_ == "block":
        return [p["src"], p["dst"]]
    if type_ == "allow":
        return [r for r in (p["src"], p["dst"]) if HOST_RE.match(str(r))]
    return []


def natural_key(h):
    """Khóa sắp xếp tên thiết bị tự nhiên: h2 trước h10."""
    m = re.match(r"([a-z]+)(\d+)$", h)
    return (m.group(1), int(m.group(2))) if m else (h, 0)
