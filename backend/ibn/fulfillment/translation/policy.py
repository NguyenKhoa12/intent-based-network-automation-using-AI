import ipaddress
import itertools

from ...adapters import firewall
from . import sdwan, services


def allow_items(intents):
    """Các intent cho phép đang bật -> mục của firewall.allow_plan: {id, src, dst, site, only, match}"""
    return [{"id": i.get("id") or 0, "src": i["params"]["src"], "dst": i["params"]["dst"], "site": i["params"].get("site"),
             "only": bool(i["params"].get("only")), "match": services.match_of(i["params"].get("service")),
             **({"deny": True} if i["params"].get("deny") else {})}
            for i in intents if i.get("enabled", True) and i["type"] == "allow"]

LAN_RESERVED = 10


def lan_switch(p):
    """Tên switch mới của LAN (None nếu LAN không tạo switch mới)."""
    return f"lan{p['vlan_id']}" if p.get("new_switch") else None


def lan_new_hosts(p):
    """Tên host mới: h + VLAN ID + số thứ tự 2 chữ số (VLAN 10 -> h1001, h1002...), không trùng host của topo."""
    return [f"h{p['vlan_id']}{k:02d}" for k in range(1, int(p.get("new_hosts") or 0) + 1)]


def lan_members(p):
    """Mọi máy của LAN (có sẵn và máy mới)"""
    return list(p.get("hosts") or []) + lan_new_hosts(p)


def lan_capacity(subnet):
    """Số máy tối đa của dải LAN (trừ địa chỉ dành riêng)"""
    net = ipaddress.ip_network(subnet, strict=False)
    return max(0, net.num_addresses - 2 - LAN_RESERVED)


def lan_prefix_for(n):
    """Prefix lớn nhất (dải nhỏ nhất, từ /29 tới /16) đủ địa chỉ cho n host sau phần .1–.10 để dành"""
    return next((p for p in range(29, 15, -1) if 2 ** (32 - p) - 2 - LAN_RESERVED >= n), None)


def merge_lan(current, extra):
    """Gộp phần thêm ("Thêm 2 host mới", "Đưa h3 vào") vào params của LAN có sẵn -> (params mới, cảnh báo)."""
    p = dict(current)
    p["hosts"] = list(dict.fromkeys(p["hosts"] + extra["hosts"]))
    p["new_hosts"] = p["new_hosts"] + extra["new_hosts"]
    warnings = []
    if extra["switch"] and not p["switch"]:
        p["switch"] = extra["switch"]
    elif extra["switch"] and extra["switch"] != p["switch"]:
        warnings.append(f"LAN {p['name']} đã nối vào {p['switch']}; bỏ qua {extra['switch']}.")
    return p, warnings


def lan_addresses(p):
    """host -> "ip/prefix": địa chỉ đã lưu trong intent (ips) giữ nguyên, máy chưa có thì lấy địa chỉ trống nhỏ nhất từ .11"""
    try:
        net = ipaddress.ip_network(p["subnet"], strict=False)
    except ValueError:
        raise ValueError(f"Dải IP {p['subnet']} không hợp lệ.") from None
    kept = kept_addresses(p, net)
    used = set(kept.values())
    free = (str(ip) for ip in itertools.islice(net.hosts(), LAN_RESERVED, None) if str(ip) not in used)
    out = {}
    for h in lan_members(p):
        ip = kept.get(h) or next(free, None)
        if ip:
            out[h] = f"{ip}/{net.prefixlen}"
    return out


def kept_addresses(p, net):
    """{máy: IP} đã lưu trong intent mà còn dùng được: máy còn trong LAN, địa chỉ trong dải, không trùng, ngoài phần dành riêng"""
    members, out = set(lan_members(p)), {}
    low = int(net.network_address) + LAN_RESERVED
    for h, ip in (p.get("ips") or {}).items():
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            continue
        if h in members and addr in net and low < int(addr) < int(net.broadcast_address) and str(addr) not in out.values():
            out[h] = str(addr)
    return out


def pin_addresses(p, old=None):
    """Params LAN kèm ips = IP từng máy: máy đã ở LAN (old) giữ IP cũ, máy mới lấy địa chỉ trống nhỏ nhất"""
    same = old and ipaddress.ip_network(old["subnet"], strict=False) == ipaddress.ip_network(p["subnet"], strict=False)
    before = {h: ip.split("/")[0] for h, ip in lan_addresses(old).items()} if same else {}
    ips = lan_addresses({**p, "ips": {**(p.get("ips") or {}), **before}})
    return {**p, "ips": {h: ip.split("/")[0] for h, ip in ips.items()}}


def lan_gateway(p):
    """IP gateway của LAN dạng "ip/prefix": địa chỉ đầu tiên của dải"""
    net = ipaddress.ip_network(p["subnet"], strict=False)
    return f"{next(net.hosts())}/{net.prefixlen}"


def find_lan(intents, name):
    """Intent LAN tên name (không phân biệt hoa thường) trong danh sách; None nếu không có."""
    return next((i for i in intents if i["type"] == "lan" and i["params"]["name"].casefold() == (name or "").casefold()), None)


def route_lans(enabled, item):
    """Các intent LAN mà intent định tuyến nối với nhau, theo thứ tự trong intent."""
    out = []
    for name in item["params"]["lans"]:
        lan = find_lan(enabled, name)
        if lan is None:
            ref = f"#{item['id']}" if item.get("id") else "đang tạo"
            raise ValueError(f"Intent định tuyến {ref} dùng LAN {name} nhưng LAN này không còn hoặc đang tắt: "
                             "sửa hoặc tắt intent định tuyến trước.")
        out.append(lan)
    return out


def segments(enabled):
    """Các phân đoạn (VLAN và LAN) của intent đang bật: [(intent, vlan_id, thành viên)]."""
    out = []
    for i in enabled:
        if i["type"] == "vlan":
            out.append((i, i["params"]["vlan_id"], list(i["params"]["hosts"])))
        elif i["type"] == "lan":
            out.append((i, i["params"]["vlan_id"], lan_members(i["params"])))
    return out


def side_by_side(item, fw, enabled):
    """Máy hai phía của intent chặn đang chung một VLAN / LAN nên không qua tường lửa vùng -> [(tên phân đoạn, máy nguồn, máy đích)]"""
    if not fw or not firewall.strict(item):
        return []

    def inside(nets):
        """Các máy có địa chỉ thuộc những dải này"""
        nets = [ipaddress.ip_network(n) for n in set(nets)]
        return {h for h, ip in fw["ips"].items() if firewall.is_host_ref(h) and any(ipaddress.ip_address(ip) in n for n in nets)}

    pairs = firewall.allow_pairs(item, fw["sites"], fw["ips"])
    src, dst = inside(a for _, a, _, _ in pairs), inside(b for _, _, _, b in pairs)
    if item.get("only"):
        src = {h for h in fw["ips"] if firewall.is_host_ref(h)} - src - dst
    out = []
    for i, vid, members in segments(enabled):
        a, b = (sorted(side & set(members), key=lambda h: (len(h), h)) for side in (src, dst))
        if a and b:
            out.append((f"LAN {i['params']['name']}" if i["type"] == "lan" else f"VLAN {vid}", a, b))
    return out


def segment_of(enabled, host):
    """(vlan_id, nhãn) của phân đoạn chứa host; (0, 'LAN mặc định') nếu không thuộc phân đoạn nào."""
    for i, vid, members in segments(enabled):
        if host in members:
            return vid, (f"LAN {i['params']['name']}" if i["type"] == "lan" else f"VLAN {vid}")
    return 0, "LAN mặc định"


def vlan_of(enabled, host):
    """VLAN của máy theo intent đang bật"""
    return segment_of(enabled, host)[0]


def find_vlan(intents, vlan_id):
    """Intent VLAN (không có dải IP riêng) dùng VLAN vlan_id; None nếu không có."""
    return next((i for i in intents if i["type"] == "vlan" and i["params"]["vlan_id"] == vlan_id), None)


def route_vlans(enabled, item):
    """Các intent VLAN mà intent định tuyến (dạng VLAN, proxy ARP) nối với nhau."""
    out = []
    for v in item["params"].get("vlans") or []:
        seg = find_vlan(enabled, v)
        if seg is None:
            ref = f"#{item['id']}" if item.get("id") else "đang tạo"
            raise ValueError(f"Intent định tuyến {ref} dùng VLAN {v} nhưng không còn intent VLAN {v} đang bật: "
                             "sửa hoặc tắt intent định tuyến trước.")
        out.append(seg)
    return out


def router_between(enabled, a, b):
    """Intent định tuyến nối phân đoạn của host a với phân đoạn của host b (khác nhau): hai LAN"""
    la = next((i for i in enabled if i["type"] == "lan" and a in lan_members(i["params"])), None)
    lb = next((i for i in enabled if i["type"] == "lan" and b in lan_members(i["params"])), None)
    if la and lb and la is not lb:
        names = {la["params"]["name"].casefold(), lb["params"]["name"].casefold()}
        return next((i for i in enabled if i["type"] == "route" and names <= {n.casefold() for n in i["params"]["lans"]}), None)
    va = next((i for i in enabled if i["type"] == "vlan" and a in i["params"]["hosts"]), None)
    vb = next((i for i in enabled if i["type"] == "vlan" and b in i["params"]["hosts"]), None)
    if va and vb and va is not vb:
        ids = {va["params"]["vlan_id"], vb["params"]["vlan_id"]}
        return next((i for i in enabled if i["type"] == "route" and ids <= set(i["params"].get("vlans") or [])), None)
    return None


def acl_side(enabled, p, k):
    """Một phía của intent ACL -> (dải IP của LAN hoặc None, host thành viên)."""
    if p.get(k):
        lan = find_lan(enabled, p[k])
        if lan is None:
            raise ValueError(f"Intent ACL dùng LAN {p[k]} nhưng LAN này không còn hoặc đang tắt.")
        return str(ipaddress.ip_network(lan["params"]["subnet"], strict=False)), lan_members(lan["params"])
    seg = find_vlan(enabled, p.get(k + "_vlan"))
    if seg is None:
        raise ValueError(f"Intent ACL dùng VLAN {p.get(k + '_vlan')} nhưng không còn intent VLAN đó đang bật.")
    return None, list(seg["params"]["hosts"])


def acl_blocks(enabled, a, b):
    """Intent ACL đang chặn host a mở kết nối tới host b bằng ping (mọi lưu lượng hoặc dịch vụ ping)"""
    for i in enabled:
        if i["type"] != "acl" or i["params"].get("service") not in (None, "ping"):
            continue
        try:
            (_, src), (_, dst) = acl_side(enabled, i["params"], "src"), acl_side(enabled, i["params"], "dst")
        except ValueError:
            continue
        if a in src and b in dst:
            return i
    return None


def rate_limit(enabled, host):
    """Intent QoS đang giới hạn băng thông của host, None nếu không có."""
    return next((i for i in enabled if i["type"] == "qos" and host in i["params"]["hosts"]), None)


def blocker(enabled, a, b):
    """Intent chặn giữa a và b (không phân biệt chiều), None nếu không có."""
    return next((i for i in enabled if i["type"] == "block" and {i["params"]["src"], i["params"]["dst"]} == {a, b}), None)


def translate(enabled):
    """Chính sách của cả mạng từ các intent đang bật (dạng dữ liệu, đọc được, lưu cùng phiên bản)"""
    segs = []
    for i, vid, members in segments(enabled):
        p = i["params"]
        s = {"intent": i["id"], "kind": i["type"], "vlan": vid, "name": p.get("name") or "", "members": members}
        if i["type"] == "lan":
            s.update(subnet=p["subnet"], addresses=lan_addresses(p), new_hosts=lan_new_hosts(p),
                     new_switch=lan_switch(p), uplink=p.get("switch"))
        segs.append(s)
    acl = [{"intent": i["id"], "src": i["params"]["src"], "dst": i["params"]["dst"], "action": "deny", "both_ways": True}
           for i in enabled if i["type"] == "block"]
    wan = [{"intent": i["id"], "app": i["params"]["app"], "match": [dict(m) for m in sdwan.APPS[i["params"]["app"]]["match"]],
            "site": i["params"].get("site"), "peer": i["params"].get("peer"), "preferred": i["params"]["preferred"],
            "balance": list(i["params"].get("balance") or []), "fallback": i["params"].get("fallback"),
            "sla": dict(i["params"].get("sla") or {})}
           for i in enabled if i["type"] == "sdwan"]
    routes = []
    for i in enabled:
        if i["type"] != "route":
            continue
        if i["params"].get("vlans"):
            routes.append({"intent": i["id"], "mode": "proxy_arp", "lans": [], "vlans": list(i["params"]["vlans"]),
                           "members": {str(v["params"]["vlan_id"]): list(v["params"]["hosts"]) for v in route_vlans(enabled, i)}})
        else:
            routes.append({"intent": i["id"], "mode": "gateway", "lans": [l["params"]["name"] for l in route_lans(enabled, i)],
                           "gateways": {l["params"]["name"]: lan_gateway(l["params"]) for l in route_lans(enabled, i)}})
    gw_acl = []
    for i in enabled:
        if i["type"] == "acl":
            p = i["params"]
            (sn, sh), (dn, dh) = acl_side(enabled, p, "src"), acl_side(enabled, p, "dst")
            gw_acl.append({"intent": i["id"], "src": {"net": sn, "hosts": [] if sn else sh},
                           "dst": {"net": dn, "hosts": [] if dn else dh}, "service": p.get("service"),
                           "match": services.match_of(p.get("service")), "action": "deny", "direction": "src->dst"})
    qos = [{"intent": i["id"], "hosts": list(i["params"]["hosts"]), "rate": i["params"].get("rate"),
            "min": i["params"].get("min"), "priority": i["params"].get("priority"), "both_ways": True}
           for i in enabled if i["type"] == "qos"]
    allow = [{"intent": it["id"], "src": it["src"], "dst": it["dst"], "site": it["site"], "only": it["only"],
              "match": it["match"], "action": "deny" if it.get("deny") else "accept", "direction": "src->dst"} for it in allow_items(enabled)]
    return {"segments": segs, "acl": acl, "wan": wan, "routes": routes, "gw_acl": gw_acl, "qos": qos, "allow": allow}
