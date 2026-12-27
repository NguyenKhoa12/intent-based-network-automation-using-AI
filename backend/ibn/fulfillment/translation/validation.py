import ipaddress
import itertools

from ...adapters import dci, firewall
from ...adapters.gateway import ROUTER
from ...adapters.ovs import UPLINK_MBPS
from ...adapters.router import ENTERPRISE, WAN_TYPES
from ...adapters.wanqos import SITE_PREFIX
from ...intent import allow_side, allow_text, hosts_of, natural_key, side
from . import fixed, sdwan, services
from .normalize import auto_vlan, reserved_vlans, vlan_errors
from .policy import (allow_items, blocker, find_lan, find_vlan, kept_addresses, lan_capacity, lan_members, lan_new_hosts, lan_switch,
                     router_between, segment_of, segments, side_by_side)

MAX_RATE = 10000
QOS_EXAMPLE = '"Giới hạn băng thông h1, h2 10 Mbps"'
ROUTE_EXAMPLE = '"Định tuyến giữa LAN KeToan và LAN KinhDoanh"'
ACL_EXAMPLE = '"Chặn LAN KeToan truy cập web của LAN KinhDoanh"'
PORT_NAME = 15


def _lan_net(p):
    """Dải IP của LAN nếu hợp lệ (IPv4, /16–/29), không thì None: các kiểm tra phụ thuộc dải IP được bỏ qua"""
    try:
        net = ipaddress.ip_network(p["subnet"], strict=False)
    except ValueError:
        return None
    return net if net.version == 4 and 16 <= net.prefixlen <= 29 else None


def check_validity(type_, p):
    """Kiểm tra hợp lệ tham số intent theo loại -> (lỗi, cảnh báo)"""
    errors, warnings = [], []
    if type_ in ("vlan", "lan"):
        errors += vlan_errors(p["vlan_id"])
        if type_ == "vlan" and not p["hosts"]:
            errors.append("Cần ít nhất một host, ví dụ: Tạo VLAN 120 cho h1, h2.")
        if type_ == "lan":
            _lan_validity(p, errors, warnings)
    elif type_ == "sdwan":
        _sdwan_validity(p, errors)
    elif type_ == "qos":
        _qos_validity(p, errors)
    elif type_ == "route":
        if p["lans"] and p["vlans"]:
            errors.append("Một intent định tuyến chỉ nối LAN với LAN (dải IP riêng, qua gateway) hoặc VLAN với VLAN (cùng dải, "
                          "proxy ARP) — tách thành hai intent.")
        elif len(p["lans"]) + len(p["vlans"]) < 2:
            errors.append(f"Cần ít nhất hai LAN / VLAN khác nhau, ví dụ: {ROUTE_EXAMPLE} hoặc \"Định tuyến giữa VLAN 120 và "
                          "VLAN 130\".")
        errors += [e for v in p["vlans"] for e in vlan_errors(v)]
    elif type_ == "acl":
        _acl_validity(p, errors)
    elif type_ == "allow":
        _allow_validity(p, errors)
    elif p["src"] == p["dst"]:
        errors.append("Nguồn và đích trùng nhau.")
    return errors, warnings


def _allow_validity(p, errors):
    """Intent cho phép: hai phía là host hoặc vùng hợp lệ, khác nhau, ít nhất một phía là vùng; dịch vụ nằm trong danh sách hỗ trợ"""
    for k, what in (("src", "nguồn"), ("dst", "đích")):
        try:
            firewall.check_ref(p.get(k))
        except ValueError:
            errors.append(f"Phía {what} {p.get(k)!r} không phải host hay phòng ban / vùng.")
    if p.get("src") == p.get("dst"):
        errors.append("Nguồn và đích trùng nhau.")
    elif firewall.is_host_ref(p.get("src")) and firewall.is_host_ref(p.get("dst")):
        errors.append("Intent tường lửa giữa phòng ban / vùng: cần ít nhất một phía là vùng, ví dụ \"Cho phép h57 "
                      "truy cập Máy in\". Hai host cùng LAN mặc định đã liên lạc được.")
    if p.get("service") is not None and p["service"] not in services.SERVICES:
        errors.append(f"Dịch vụ {p['service']!r} chưa hỗ trợ (có: {', '.join(services.SERVICES)}).")


def _qos_validity(p, errors):
    """Kiểm tra hợp lệ tham số intent QoS"""
    if not p["hosts"]:
        errors.append(f"Cần ít nhất một host, ví dụ: {QOS_EXAMPLE}.")
    rate, low, prio = p.get("rate"), p.get("min"), p.get("priority")
    if rate is None and low is None and prio is None:
        errors.append(f"Cần ít nhất một trong: băng thông tối đa, bảo đảm tối thiểu, mức ưu tiên — ví dụ {QOS_EXAMPLE}, "
                      "\"Bảo đảm tối thiểu 20 Mbps cho h1\", \"Ưu tiên lưu lượng của h1\".")
    if rate is not None and (type(rate) not in (int, float) or not 1 <= rate <= MAX_RATE or rate != int(rate)):
        errors.append(f"Băng thông tối đa phải là số nguyên từ 1 đến {MAX_RATE} Mbps, ví dụ: {QOS_EXAMPLE}.")
    if low is not None and (type(low) not in (int, float) or not 1 <= low <= UPLINK_MBPS or low != int(low)):
        errors.append(f"Băng thông bảo đảm phải là số nguyên từ 1 đến {UPLINK_MBPS} Mbps (dung lượng đường lên của switch "
                      "biên mà hệ thống giả định).")
    if prio not in (None, "high", "low"):
        errors.append("Mức ưu tiên phải là cao hoặc thấp.")
    if rate is not None and low is not None and low > rate:
        errors.append(f"Băng thông bảo đảm ({low:g} Mbps) không được lớn hơn băng thông tối đa ({rate:g} Mbps).")


def _acl_validity(p, errors):
    """Kiểm tra hợp lệ tham số intent ACL"""
    for k, what in (("src", "nguồn"), ("dst", "đích")):
        if not p.get(k) and p.get(k + "_vlan") is None:
            errors.append(f"Cần LAN / VLAN {what}, ví dụ: {ACL_EXAMPLE}.")
        elif p.get(k + "_vlan") is not None:
            errors += vlan_errors(p[k + "_vlan"])
    if side(p, "src").casefold() == side(p, "dst").casefold():
        errors.append("Nguồn và đích trùng nhau (cùng một LAN / VLAN).")
    if p.get("service") is not None and p["service"] not in services.SERVICES:
        errors.append(f"Dịch vụ không hỗ trợ. Có: {', '.join(s['label'] for s in services.SERVICES.values())}.")


def _sdwan_validity(p, errors):
    """Kiểm tra hợp lệ tham số intent SD-WAN"""
    if p["app"] not in sdwan.APPS:
        errors.append(f"Ứng dụng không hỗ trợ. Có: {', '.join(a['label'] for a in sdwan.APPS.values())}.")
    for k in ("preferred", "fallback"):
        if p.get(k) is not None and p[k] not in WAN_TYPES:
            errors.append("Đường WAN phải là MPLS, Internet hoặc LTE.")
    balance = p.get("balance") or []
    if not isinstance(balance, list) or any(w not in WAN_TYPES for w in balance):
        errors.append("Nhóm chia tải chỉ gồm MPLS, Internet, LTE.")
    elif p.get("fallback") and p["fallback"] in sdwan.members(p):
        errors.append("Đường dự phòng phải khác đường ưu tiên và các đường trong nhóm chia tải."
                      if balance else "Đường dự phòng phải khác đường ưu tiên.")
    peer = p.get("peer")
    if peer is not None and (not isinstance(peer, str) or not peer.strip()):
        errors.append("Site đầu kia của chính sách không hợp lệ.")
    elif peer and p.get("site") and peer not in sdwan.PEER_SCOPES and peer.casefold() == str(p["site"]).casefold():
        errors.append("Hai đầu của chính sách SD-WAN phải là hai site khác nhau.")
    for k, (lo, hi) in sdwan.SLA_LIMITS.items():
        v = p["sla"].get(k)
        if type(v) not in (int, float) or not lo <= v <= hi:
            errors.append(f"SLA {k} phải là số từ {lo} đến {hi} {sdwan.SLA_UNITS[k]}.")


def _sdwan_scope(p):
    """Phạm vi viết tay khi chưa biết sơ đồ mạng: (site hoặc None, peer hoặc None) chữ thường — để so trùng."""
    return ((p.get("site") or "").casefold() or None, (p.get("peer") or "").casefold() or None)


def _sdwan_overlap(p, o, model):
    """Hai chính sách cùng ứng dụng có chung cặp site nào không."""
    if model:
        mine = set(sdwan.target_links(p, model))
        return sorted(mine & set(sdwan.target_links(o, model)))
    (s1, p1), (s2, p2) = _sdwan_scope(p), _sdwan_scope(o)
    if p1 != p2:
        return []
    return [(s1 or "*", p1 or "*")] if (not s1 or not s2 or s1 == s2) else []


def _lan_validity(p, errors, warnings):
    """Kiểm tra hợp lệ dải IP, switch và máy của intent LAN"""
    try:
        net = ipaddress.ip_network(p["subnet"], strict=False)
    except ValueError:
        errors.append(f"Dải IP {p['subnet']} không hợp lệ.")
        return
    if net.version != 4 or not 16 <= net.prefixlen <= 29:
        errors.append("Dải IP của LAN phải là IPv4 với prefix từ /16 đến /29 (ví dụ 192.168.10.0/24).")
        return
    members = lan_members(p)
    if not members:
        errors.append('LAN cần ít nhất một host: host có sẵn ("cho h1, h2") hoặc host mới ("gồm 3 host mới").')
    if len(members) > lan_capacity(p["subnet"]):
        errors.append(f"Dải {p['subnet']} không đủ địa chỉ cho {len(members)} host (dành .1–.10 cho thiết bị mạng).")
    wrong = sorted(set(p.get("ips") or {}) - set(kept_addresses(p, net)), key=natural_key)
    if wrong:
        errors.append(f"IP ghi sẵn của {', '.join(wrong)} không dùng được: phải nằm trong {p['subnet']}, ngoài .1–.10, không trùng "
                      "nhau và đúng máy của LAN.")
    if p["new_hosts"] > 50:
        errors.append("Tối đa 50 host mới cho một LAN.")
    if (p["new_hosts"] or p["new_switch"]) and not p["switch"]:
        errors.append('Cần cho biết nối vào switch nào, ví dụ: "switch mới nối vào core1" hoặc "nối vào acc1".')
    if p["new_switch"] and not p["new_hosts"]:
        warnings.append("Switch mới chưa có host nào.")


def check_conflicts(type_, p, others, topo=None):
    """others: các intent ĐANG BẬT khác của cùng mạng."""
    errors, warnings = [], []
    net = _lan_net(p) if type_ == "lan" else None
    if net:
        for code, site in sorted((((topo or {}).get("sdwan") or {}).get("sites") or {}).items()):
            for n in site.get("nets") or ():
                if ipaddress.ip_network(n).overlaps(net):
                    errors.append(f"Dải {p['subnet']} trùng dải {n} của site {code} trong sơ đồ mạng.")
        for o in others:
            if o["type"] != "lan":
                continue
            op = o["params"]
            if op["name"].casefold() == p["name"].casefold():
                errors.append(f"Đã có LAN tên {op['name']} (intent #{o['id']}).")
            if ipaddress.ip_network(op["subnet"], strict=False).overlaps(net):
                errors.append(f"Dải {p['subnet']} trùng với LAN {op['name']} ({op['subnet']}, intent #{o['id']}).")
    if type_ in ("vlan", "lan"):
        vid = p["vlan_id"]
        if vid in reserved_vlans(topo):
            errors.append(fixed.vlan_error(vid, topo, auto_vlan(others, topo=topo)))
        for o, ovid, members in segments(others):
            label = f"LAN {o['params']['name']}" if o["type"] == "lan" else f"VLAN {ovid}"
            for h in p["hosts"]:
                if h in members:
                    errors.append(f"{h} đang thuộc {label} (intent #{o['id']}). Mỗi host chỉ thuộc một phân đoạn: sửa hoặc tắt intent đó trước.")
            if ovid == vid and (type_ == "lan" or o["type"] == "lan"):
                errors.append(f"VLAN {vid} đang được dùng cho {label} (intent #{o['id']}).")
            elif ovid == vid and p.get("name") and o["params"].get("name") and o["params"]["name"] != p["name"]:
                warnings.append(f"VLAN {vid} đang có tên \"{o['params']['name']}\" ở intent #{o['id']}.")
    elif type_ == "sdwan":
        model = (topo or {}).get("sdwan")
        for o in others:
            if o["type"] != "sdwan" or o["params"]["app"] != p["app"]:
                continue
            both = _sdwan_overlap(p, o["params"], model)
            if both:
                where = ", ".join(f"{a} ↔ {b}" for a, b in both[:3]) + (f" và {len(both) - 3} cặp khác" if len(both) > 3 else "")
                if not model:
                    where = sdwan.scope_text(o["params"])
                errors.append(f"Đã có chính sách SD-WAN cho {sdwan.app_label(p['app'])} ở {where} (intent #{o['id']}): "
                              "sửa hoặc tắt intent đó trước.")
    elif type_ == "qos":
        for o in others:
            if o["type"] != "qos":
                continue
            for h in p["hosts"]:
                if h in o["params"]["hosts"]:
                    errors.append(f"{h} đã có QoS ở intent #{o['id']}: sửa hoặc tắt intent đó trước.")
    elif type_ == "route":
        _route_conflicts(p, others, errors)
    elif type_ == "acl":
        _acl_conflicts(p, others, errors, warnings, topo)
    elif type_ == "allow":
        _allow_conflicts(p, others, errors)
    else:
        dup = blocker(others, p["src"], p["dst"])
        if dup:
            errors.append(f"Đã có intent chặn giữa {p['src']} và {p['dst']} (#{dup['id']}).")
        (va, la), (vb, lb) = segment_of(others, p["src"]), segment_of(others, p["dst"])
        if va != vb and not router_between(others, p["src"], p["dst"]):
            warnings.append(
                f"{p['src']} và {p['dst']} đang khác phân đoạn ({la} / {lb}) nên vốn đã không liên lạc được; "
                "intent chặn vẫn giữ đúng ý định nếu sau này phân đoạn thay đổi."
            )
        elif va == vb == 0 and topo:
            fw = firewall.zoning(topo)
            walls = [firewall.blocks_all(fw, p["src"], p["dst"]), firewall.blocks_all(fw, p["dst"], p["src"])]
            if all(walls):
                first = firewall.describe(walls[0])
                warnings.append(
                    f"{first[:1].upper()}{first[1:]}; {firewall.describe(walls[1])}: {p['src']} và {p['dst']} vốn đã không mở "
                    "được kết nối tới nhau; intent chặn vẫn giữ đúng ý định nếu sau này chính sách tường lửa thay đổi."
                )
    return errors, warnings


def _allow_conflicts(p, others, errors):
    """Intent cho phép trùng nguồn, đích, site, dịch vụ với một intent cho phép khác"""
    key = (p["src"], p["dst"], p.get("site"), p.get("service"))
    for o in others:
        op = o["params"]
        if o["type"] == "allow" and (op["src"], op["dst"], op.get("site"), op.get("service")) == key:
            if bool(op.get("deny")) != bool(p.get("deny")):
                errors.append(f"Ngược với intent {allow_text(op)} (#{o['id']}) đang có: gỡ hoặc tắt intent đó trước.")
            elif bool(op.get("only")) == bool(p.get("only")):
                errors.append(f"Đã có intent giống hệt: {allow_text(op)} (#{o['id']}).")
            else:
                errors.append(f"Đã có intent {allow_text(op)} (#{o['id']}): sửa intent đó (thêm / bỏ chữ \"chỉ\") thay vì tạo "
                              "thêm.")


def _route_conflicts(p, others, errors):
    """Intent định tuyến: mọi LAN phải là intent LAN đang bật (có dải IP riêng để đặt gateway)"""
    for n in p["lans"]:
        if not find_lan(others, n):
            errors.append(f"Chưa có LAN {n} (hoặc LAN đang tắt): tạo LAN trước, ví dụ \"Tạo LAN {n} 192.168.30.0/24 cho h5, "
                          "h6\".")
    for v in p["vlans"]:
        if not find_vlan(others, v):
            errors.append(f"Chưa có VLAN {v} (hoặc intent VLAN đang tắt): tạo VLAN trước, ví dụ \"Tạo VLAN {v} cho h5, h6\".")
    mine = [n.casefold() for n in p["lans"]]
    for o in others:
        if o["type"] != "route":
            continue
        theirs = {n.casefold() for n in o["params"]["lans"]}
        for a, b in itertools.combinations(p["lans"], 2):
            if a.casefold() in theirs and b.casefold() in theirs and a.casefold() != b.casefold():
                errors.append(f"LAN {a} và LAN {b} đã được định tuyến (intent #{o['id']}).")
        vt = set(o["params"].get("vlans") or [])
        for a, b in itertools.combinations(p["vlans"], 2):
            if a in vt and b in vt and a != b:
                errors.append(f"VLAN {a} và VLAN {b} đã được định tuyến (intent #{o['id']}).")
    if len(set(mine)) != len(mine) or len(set(p["vlans"])) != len(p["vlans"]):
        errors.append("Một LAN / VLAN được nhắc hai lần.")


def _acl_side_hosts(p, k, others):
    """Host của một phía ACL (LAN hoặc VLAN đang bật) -> danh sách, None nếu phía đó không còn."""
    if p.get(k):
        lan = find_lan(others, p[k])
        return lan_members(lan["params"]) if lan else None
    seg = find_vlan(others, p.get(k + "_vlan"))
    return list(seg["params"]["hosts"]) if seg else None


def _acl_conflicts(p, others, errors, warnings, topo=None):
    """ACL: hai phía phải là LAN / VLAN đang bật; trùng ACL khác; chưa có định tuyến giữa hai phía thì chỉ cảnh báo."""
    hosts = {}
    for k in ("src", "dst"):
        hosts[k] = _acl_side_hosts(p, k, others)
        if hosts[k] is None:
            what = f"LAN {p[k]}" if p.get(k) else f"intent VLAN {p.get(k + '_vlan')}"
            errors.append(f"Chưa có {what} (hoặc đang tắt): ACL trên router gateway lọc giữa các LAN / VLAN đã tạo.")
    for o in others:
        if o["type"] != "acl":
            continue
        q = o["params"]
        if side(q, "src").casefold() == side(p, "src").casefold() and side(q, "dst").casefold() == side(p, "dst").casefold():
            if q.get("service") == p.get("service"):
                errors.append(f"Đã có ACL này (intent #{o['id']}).")
            elif q.get("service") is None:
                warnings.append(f"Intent #{o['id']} đã chặn mọi lưu lượng {side(p, 'src')} → {side(p, 'dst')}; ACL này không "
                                "thêm tác dụng.")
    home = firewall.homes(topo)
    apart = hosts["src"] and hosts["dst"] and home.get(hosts["src"][0]) != home.get(hosts["dst"][0])
    if hosts["src"] and hosts["dst"] and not apart and not router_between(others, hosts["src"][0], hosts["dst"][0]):
        warnings.append(f"Chưa có intent định tuyến giữa {side(p, 'src')} và {side(p, 'dst')} nên hai bên vốn đã không liên "
                        "lạc được; luật ACL được cài lên router gateway khi có định tuyến.")


def member_sites(type_, p, topo):
    """{site: [máy]} của VLAN / LAN theo mạng lớp 2 của máy và router biên nối vào mạng đó (máy mới của LAN tính theo switch khai báo)"""
    l2, routers = topo.get("l2") or {}, topo.get("l2_routers") or {}
    by_router = {s["router"]: name for name, s in ((topo.get("sdwan") or {}).get("sites") or {}).items()}
    out = {}
    for h in hosts_of(type_, p):
        site = by_router.get(routers.get(l2.get((topo["hosts"].get(h) or {}).get("switch"))))
        if site:
            out.setdefault(site, []).append(h)
    if type_ == "lan" and p.get("switch") and p.get("new_hosts"):
        site = by_router.get(routers.get(l2.get(p["switch"])))
        if site:
            out.setdefault(site, []).append(f"switch {p['switch']}")
    return out


def _lan_zone_errors(where, model, topo):
    """LAN ở site có tường lửa vùng: máy chủ ở DR giữ nguyên IP, mỗi LAN nằm trong một site và gồm các máy cùng nhóm quyền (các phòng ban, hoặc cùng một loại thiết bị)"""
    errors = []
    for site in sorted(s for s in where if any(z.get("zone") == "dr" for z in model["sites"][s].get("zones") or ())):
        errors.append(f"{', '.join(where[site])} ở {model['sites'][site].get('label') or site}: đây là máy chủ, DNS và các chi nhánh gọi theo IP cố định nên "
                      f'không đổi dải IP bằng intent LAN; dùng intent VLAN để tách nhóm máy mà vẫn giữ IP, ví dụ "Tạo VLAN 120 tên DuAn cho {", ".join(where[site][:2])}".')
    if len(where) > 1 and any(model["sites"][s].get("zones") for s in where):
        errors.append(f"LAN trải nhiều chi nhánh ({'; '.join(f'{s}: ' + ', '.join(hs) for s, hs in sorted(where.items()))}): mỗi chi nhánh có tường lửa vùng riêng "
                      "nên mỗi LAN chỉ nằm trong một chi nhánh; tạo mỗi chi nhánh một LAN rồi các LAN liên lạc qua WAN theo chính sách của vùng.")
    for site, hs in sorted(where.items()):
        groups = {}
        for h in hs:
            vlan = (topo["hosts"].get(h) or {}).get("vlan")
            zone = next((z["zone"] for z in model["sites"][site].get("zones") or () if z.get("vlan") == vlan), firewall.LAN)
            groups.setdefault("người dùng" if zone in firewall.STAFF else firewall.zone_label(zone), []).append(h)
        if len(groups) > 1:
            errors.append(f"{' | '.join(f'{g}: ' + ', '.join(v) for g, v in sorted(groups.items()))}: các máy này có quyền khác nhau trên tường lửa "
                          f"{model['sites'][site]['router']}, gộp vào một LAN thì cả nhóm dùng chung một quyền; tạo mỗi nhóm một LAN riêng.")
    return errors


def _core_errors(type_, p, topo, site, where):
    """Lỗi của VLAN / LAN ở trụ sở có hai switch lõi lớp 3 làm gateway: số VLAN, dải LAN và gateway của các máy"""
    s, vid, errors = topo["sdwan"]["sites"][site], p.get("vlan_id"), []
    label = s.get("label") or site
    zones = {z.get("vlan"): z for z in s.get("zones") or () if z.get("routed")}
    room = PORT_NAME - max(len(f"{c}-eth0.") for c in s["cores"])
    if vid and len(str(vid)) > room:
        errors.append(f"VLAN {vid} ở {label}: gateway nằm trên hai switch lõi lớp 3, tên cổng con trên lõi chỉ đủ chỗ cho số VLAN tối đa {room} chữ số; "
                      f"chọn VLAN từ 2 đến {10 ** room - 1}.")
    net = _lan_net(p) if type_ == "lan" else None
    block = ipaddress.ip_network(s["lan"], strict=False).supernet(new_prefix=SITE_PREFIX)
    if net and not net.subnet_of(block):
        errors.append(f"Dải {p['subnet']} nằm ngoài dải {block} của {label}: router biên và chính sách SD-WAN nhận ra trụ sở theo dải này. "
                      f"Dùng dải dạng {str(block.network_address).rsplit('.', 2)[0]}.<VLAN>.0/24, ví dụ "
                      f"{ipaddress.ip_network((int(block.network_address) + ((vid if vid and vid < 255 else 150) << 8), 24))}.")
    away = [h for h in where[site] if type_ == "vlan" and h in topo["hosts"] and topo["hosts"][h].get("vlan") not in zones]
    if away:
        errors.append(f"{', '.join(away)} ở {label} chưa thuộc VLAN phòng ban nào nên gateway không nằm trên switch lõi lớp 3: dùng intent LAN (dải IP riêng) cho các máy này.")
    return errors


def _site_errors(type_, p, topo):
    """Lỗi của VLAN / LAN ở site có router biên: điều kiện ở trụ sở và dải LAN phải thuộc 10.0.0.0/8"""
    model = topo.get("sdwan") or {}
    if type_ not in ("vlan", "lan") or not model.get("sites"):
        return []
    where = member_sites(type_, p, topo)
    errors = []
    for site in sorted(s for s in where if model["sites"][s].get("cores") or model["sites"][s].get("backup")):
        if firewall.core_segments(model["sites"][site]):
            errors += _core_errors(type_, p, topo, site, where)
            continue
        label = model["sites"][site].get("label") or site
        errors.append(f"{', '.join(where[site])} ở {label}: trụ sở có hai router biên và switch lõi lớp 3 nên VLAN ở đây do lõi "
                      "quản lý (cổng SVI, VRRP, OSPF), không tạo VLAN / LAN bằng intent; dùng intent VLAN / LAN cho máy ở chi nhánh.")
    if type_ == "lan":
        errors += _lan_zone_errors(where, model, topo)
    net = _lan_net(p) if type_ == "lan" else None
    branches = sorted(s for s in where if not firewall.core_segments(model["sites"][s]))
    if net and branches and not net.subnet_of(ipaddress.ip_network(ENTERPRISE)):
        first = branches[0]
        k = "".join(ch for ch in first if ch.isdigit()) or "1"
        errors.append(f"Dải {p['subnet']} nằm ngoài dải doanh nghiệp {ENTERPRISE}: router chi nhánh làm gateway của LAN nhưng router "
                      f"các site khác và tường lửa trụ sở chỉ định tuyến, cho qua dải 10.x. Dùng dải dạng 10.<site>.<VLAN>.0/24, "
                      f"ví dụ 10.{k}.{p.get('vlan_id') or 20}.0/24.")
    return errors


def check_presence(type_, p, others, topo):
    """Máy, switch intent nhắc tới mà mạng không có -> (lỗi, cảnh báo); mạng chưa chạy thì chỉ cảnh báo"""
    lans = [o["params"] for o in others if o["type"] == "lan"]
    hosts = set(topo["hosts"]).union(*map(lan_new_hosts, lans))
    lost = [h for h in hosts_of(type_, p) if h not in hosts]
    switch = p.get("switch") if type_ == "lan" else None
    if switch in topo["switches"] or switch in map(lan_switch, lans):
        switch = None
    if not any(h.get("port") for h in topo["hosts"].values()):
        lost += [f"switch {switch}"] if switch else []
        return [], [f"Sơ đồ mạng không có {', '.join(lost)}: intent sẽ báo lỗi nếu lúc mạng chạy vẫn thiếu."] if lost else []
    errors = [f"Mạng đang chạy không có {', '.join(lost)}: xem tên máy ở Hạ tầng › Thiết bị đầu cuối."] if lost else []
    if switch:
        errors.append(f"Mạng đang chạy không có switch {switch}: xem tên switch ở Hạ tầng › Thiết bị.")
    return errors, []


def check_feasibility(type_, p, others, topo, current=None):
    """topo: cấu trúc của mạng đang cấu hình (None = chưa biết, bỏ qua bước này)."""
    errors, warnings = [], []
    if not topo:
        return errors, warnings
    if type_ == "sdwan":
        return _sdwan_feasibility(p, topo.get("sdwan"))
    locked = fixed.errors(type_, p, topo)
    if locked:
        return locked, warnings
    if type_ == "allow":
        return _allow_feasibility(p, others, topo)
    if type_ == "route" and (ROUTER in topo["hosts"] or ROUTER in topo["switches"]):
        errors.append(f"Mạng đã có thiết bị tên {ROUTER}, trùng tên router gateway hệ thống tạo cho định tuyến giữa VLAN.")
    net = _lan_net(p) if type_ == "lan" else None
    if net:
        members = lan_members(p)
        in_lans = {h for _, _, m in segments([o for o in others if o["type"] == "lan"]) for h in m}
        if current and current["enabled"] and current["type"] == "lan":
            in_lans |= set(lan_members(current["params"]))
        for h, info in sorted(topo["hosts"].items(), key=lambda x: natural_key(x[0])):
            if h in members or h in in_lans or not info["ip"]:
                continue
            if ipaddress.ip_address(info["ip"]) in net:
                errors.append(f"Dải {p['subnet']} trùng với địa chỉ đang dùng: {h} ({info['ip']}).")
                break
    absent, unsure = check_presence(type_, p, others, topo)
    errors += absent
    warnings += unsure
    errors += _l2_errors(type_, p, topo) or _same_vlan_errors(type_, p, others, topo)
    errors += _site_errors(type_, p, topo)
    errors += _route_site_errors(type_, p, others, topo) + _routed_errors(type_, p, others, topo)
    if type_ == "qos" and p.get("min"):
        errors += _uplink_errors(p, others, topo)
    if type_ == "qos" and (p.get("min") or p.get("priority")) and "trunked" in topo:
        lone = [h for h in p["hosts"] if (topo["hosts"].get(h) or {}).get("switch") not in (None, *topo["trunked"])]
        if lone:
            errors.append(f"Switch nối {', '.join(lone)} không có đường lên (mạng một switch): bảo đảm / ưu tiên đặt ở hàng "
                          "đợi đường lên nên không có chỗ áp dụng — chỉ giới hạn tối đa được.")
    return errors, warnings


def _allow_ends_errors(p, sites, fw):
    """Lỗi hai đầu của intent cho phép trên mạng đang chạy: site có thật, vùng có ở site, host có IP và nằm sau tường lửa vùng"""
    errors = []
    if p.get("site") and p["site"] not in sites:
        return [f"Không có site {p['site']} trong sơ đồ mạng (có: {', '.join(sorted(sites))})."]
    for k in ("src", "dst"):
        ref = p[k]
        if firewall.is_host_ref(ref):
            code = firewall.site_of_ip(sites, fw["ips"][ref]) if ref in fw["ips"] else None
            if ref not in fw["ips"]:
                errors.append(f"Mạng đang chạy không có {ref} (hoặc {ref} chưa có IP).")
            elif not code:
                errors.append(f"{ref} ({fw['ips'][ref]}) không thuộc dải nào của các site (có thể đã chuyển sang LAN của intent).")
            elif not sites[code].get("zones"):
                errors.append(f"{ref} ở {code}, site không có tường lửa vùng (mạng phẳng / fabric): không có chỗ đặt luật cho phép.")
            elif p.get("site") and code != p["site"]:
                errors.append(f"{ref} ở {code}, không phải {p['site']}.")
            continue
        have = [c for c, s in sorted(sites.items()) if any(z["zone"] == ref for z in s.get("zones") or ())]
        if not have:
            errors.append(f"Không site nào có vùng {allow_side(ref)}.")
        elif p.get("site") and p["site"] not in have:
            errors.append(f"{p['site']} không có vùng {allow_side(ref)} (có ở: {', '.join(have)}).")
    return errors


def _allow_probe(p):
    """Gói đại diện của intent cho phép: cổng đầu tiên của dịch vụ, không nói dịch vụ thì ping"""
    m = services.match_of(p.get("service"))
    return (m[0]["proto"], m[0].get("port")) if m else firewall.PING


def _only_shut(p, item, fw, others):
    """Phòng nào đang vào được đích mà "chỉ cho phép" sẽ chặn: [(vùng, tên phòng, các máy)], phòng cùng tên ở site khác, máy quản trị, Server Farm đứng đầu"""
    probe, kept = _allow_probe(p), allow_items(others)
    before, after = firewall.intent_rules(fw, kept), firewall.intent_rules(fw, [*kept, item])
    nets = [ipaddress.ip_network(n) for _, n in firewall.allow_targets(item, fw["sites"], fw["ips"])]
    hosts = sorted((h for h in fw["ips"] if firewall.is_host_ref(h)), key=natural_key)
    inner = [h for h in hosts if any(ipaddress.ip_address(fw["ips"][h]) in n for n in nets)]
    groups = {}
    for h in hosts:
        if any(d != h and firewall.allows(fw, h, d, probe, before) and not firewall.allows(fw, h, d, probe, after) for d in inner):
            zone = next((z for z in (firewall.zone_of(s, fw["ips"][h]) for _, s in fw["walls"]) if z not in firewall.REMOTE), firewall.LAN)
            groups.setdefault(zone, []).append(h)
    first = [p["dst"], "mgmt", "server"]
    return [(z, firewall.zone_label(z), groups[z]) for z in sorted(groups, key=lambda z: (first.index(z) if z in first else len(first), z))]


def _shut_text(p, groups):
    """Câu nêu các phòng bị chặn thêm, phòng ít máy thì nêu tên máy"""
    names = {p["dst"]: f"{allow_side(p['dst'])} ở chi nhánh khác", "mgmt": "máy quản trị"}
    return "; ".join(f"{names.get(z, label)} ({', '.join(hs) if len(hs) <= 6 else f'{len(hs)} máy'})" for z, label, hs in groups)


def _only_scope(p, item, pairs, sites, fw, others):
    """Phạm vi của "chỉ cho phép": chặn ở mọi nơi có đích, nguồn nào được vào, giữ dịch vụ nào, nơi nào không áp được"""
    src, dst = allow_side(p["src"]), allow_side(p["dst"])
    froms, tos = (sorted({x[k] for x in pairs}) for k in (0, 2))
    tos = sorted({c for c, _ in firewall.allow_targets(item, sites, fw["ips"])} | set(tos))
    out = [f"Chặn ở mọi nơi có {dst}: {', '.join(tos)}. Được vào: {src} ở {', '.join(froms)}."]
    shut = _only_shut(p, item, fw, others)
    if shut:
        out.append(f"Cũng bị chặn, dù hiện đang vào được {dst}: {_shut_text(p, shut)}.")
    if not p.get("service"):
        out.append(f"Vẫn giữ: máy {dst} ở cùng một nơi liên lạc với nhau; {dst} vẫn tự mở kết nối ra ngoài (DNS, web, in ấn...) và nhận trả lời; "
                   f"cấp địa chỉ DHCP{_dns_text(p, sites, fw)}.")
    keep = [z for z in firewall.FIXED_ZONES if z not in (p["src"], p["dst"])]
    out.append(f"Không đổi quyền của vùng cố định: {' và '.join(fixed.ZONES[z] for z in keep)} vẫn vào {dst} theo chính sách mặc định.")
    gaps = firewall.only_gaps(item, fw)
    if gaps:
        out.append(f"KHÔNG áp được cho {', '.join(f'{h} ở {c} ({ip})' for c, h, ip in gaps)}: máy đã chuyển sang LAN / VLAN khác nên máy ngoài {src} "
                   "vẫn có thể vào. Intent sẽ không được ghi Tuân thủ khi còn các máy này.")
    return out + _side_text(item, fw, others)


def _dns_text(p, sites, fw):
    """Phần câu nói DNS được giữ khi đích của lệnh chặn không nói dịch vụ nằm ở vùng có máy chủ DNS"""
    zones = {firewall.zone_of(sites[c], str(ipaddress.ip_network(n).network_address)) for c, n in firewall.allow_ends(p["dst"], sites, fw["ips"])}
    return " và DNS" if not p.get("service") and zones & set(firewall.NAME_ZONES) else ""


def _hosts_text(side, fw):
    """Các máy của một phía theo từng nơi, vd. "HQ (h12, h13), CN2 (h33)" -> (câu, tổng số máy)"""
    nets, out, total = {}, [], 0
    for code, net in dict.fromkeys(side):
        nets.setdefault(code, []).append(ipaddress.ip_network(net))
    for code, ns in nets.items():
        hs = sorted((h for h, ip in fw["ips"].items() if firewall.is_host_ref(h) and any(ipaddress.ip_address(ip) in n for n in ns)), key=natural_key)
        total += len(hs)
        out.append(f"{code} ({', '.join(hs) or 'chưa có máy'})")
    return ", ".join(out), total


def _side_text(item, fw, others):
    """Cảnh báo các máy hai phía đang chung VLAN / LAN của intent nên lệnh chặn không giữ được giữa chúng"""
    near = side_by_side(item, fw, others)
    return [f"KHÔNG chặn được giữa {', '.join(a)} và {', '.join(b)}: đang cùng {name} nên liên lạc thẳng, không qua tường lửa." for name, a, b in near]


def _deny_scope(p, item, pairs, sites, fw, others):
    """Phạm vi của intent chặn giữa phòng ban / vùng: đủ các máy bị chặn, chiều chặn, phần vốn đã chặn sẵn, ngoại lệ, máy không áp được"""
    src, dst = allow_side(p["src"]), allow_side(p["dst"])
    (froms, n), (tos, m) = (_hosts_text([(x[k], x[k + 1]) for x in pairs], fw) for k in (0, 2))
    out = [f"Bị chặn: {n} máy phía {src}: {froms}. Không mở được kết nối tới {m} máy phía {dst}: {tos}.",
           f"Chỉ chặn một chiều: {src} vẫn trả lời được khi {dst} mở kết nối tới, nếu chính sách cho phép."]
    probe, kept = _allow_probe(p), allow_items(others)
    before, after = firewall.intent_rules(fw, kept), firewall.intent_rules(fw, [*kept, item])
    now, left = 0, {}
    ends = [(h, ipaddress.ip_address(ip)) for h, ip in fw["ips"].items() if firewall.is_host_ref(h)]
    couples = {(a, b) for _, na, _, nb in pairs for a, ia in ends if ia in ipaddress.ip_network(na)
               for b, ib in ends if ib in ipaddress.ip_network(nb)}
    for a, b in couples:
        now += bool(firewall.allows(fw, a, b, probe, before))
        if firewall.allows(fw, a, b, probe, after):
            hit = firewall.verdict(fw, a, b, probe, rules=after) or {}
            left.setdefault(hit.get("intent"), []).append((a, b))
    what = "ping" if not p.get("service") else "dịch vụ này"
    if couples and not now:
        out.append(f"Tường lửa vùng đang chặn sẵn {what} ở cả {len(couples)} cặp máy; intent giữ đúng ý định nếu sau này chính sách thay đổi.")
    elif couples:
        out.append(f"Trong {len(couples)} cặp máy có {now} cặp đang đi được {what}, sẽ bị chặn sau khi áp dụng.")
    for iid, cs in sorted(left.items(), key=lambda x: x[0] or 0):
        some = ", ".join(f"{a} → {b}" for a, b in sorted(cs, key=lambda c: (natural_key(c[0]), natural_key(c[1])))[:4])
        out.append(f"Vẫn đi được {len(cs)} cặp ({some}{', ...' if len(cs) > 4 else ''}): "
                   + (f"intent cho phép #{iid} đứng trước luật chặn." if iid else "không đi qua tường lửa vùng."))
    if _dns_text(p, sites, fw):
        out.append(f"Vẫn giữ DNS và DHCP: {src} vẫn hỏi được tên miền và xin được địa chỉ từ {dst}.")
    if not p.get("site"):
        flat = sorted(c for c, s in sites.items() if not s.get("zones"))
        if flat:
            out.append(f"Không xét máy ở {', '.join(flat)}: nơi đó không có tường lửa vùng.")
    gaps = firewall.deny_gaps(item, fw)
    if gaps:
        out.append(f"KHÔNG chặn được cho {', '.join(f'{h} ở {c} ({ip})' for c, h, ip in gaps)}: máy đã chuyển sang LAN / VLAN khác.")
    return out + _side_text(item, fw, others)


def _allow_overrides(p, pairs, sites, fw):
    """Cảnh báo của "chỉ cho phép": các chính sách mặc định đang mở tới đích sẽ bị luật chặn của intent ghi đè"""
    probe = _allow_probe(p) if p.get("service") else None
    out = []
    for code, net in dict.fromkeys((sb, b) for _, _, sb, b in pairs):
        site = sites[code]
        dz = firewall.zone_of(site, str(ipaddress.ip_network(net).network_address)) if firewall.is_host_ref(p["dst"]) else p["dst"]
        allowed = {firewall.zone_of(sites[sa], str(ipaddress.ip_network(a).network_address)) for sa, a, sb, b in pairs
                   if (sb, b) == (code, net) and ipaddress.ip_network(a).prefixlen < 32}
        here = {z["zone"] for z in site.get("zones") or ()} | set(firewall.REMOTE)
        hit = [pol for pol in firewall.POLICIES if pol["action"] == "accept" and dz in pol["dst"]
               and (probe is None or firewall.covers(pol["services"], probe)) and (set(pol["src"]) & here) - allowed]
        for pol in hit:
            srcs = ", ".join(firewall.zone_label(z) for z in pol["src"] if z in here and z not in allowed)
            out.append(f"{code}: chính sách #{pol['id']} {pol['name']} ({srcs} → {firewall.zone_label(dz)}) sẽ bị chặn bởi intent này.")
    return list(dict.fromkeys(out))


def _allow_feasibility(p, others, topo):
    """Intent cho phép trên mạng đang chạy: hai đầu có thật và nằm sau tường lửa vùng; cảnh báo đã được phép sẵn, intent chặn vẫn thắng, chính sách bị ghi đè"""
    fw = firewall.zoning(topo)
    if not fw:
        return ["Mạng đang chạy không có tường lửa vùng nên intent cho phép không có chỗ áp dụng."], []
    sites = fw["sites"]
    errors = _allow_ends_errors(p, sites, fw)
    if errors:
        return errors, []
    warnings = []
    item = allow_items([{"id": 0, "type": "allow", "params": p, "enabled": True}])[0]
    pairs = firewall.allow_pairs(item, sites, fw["ips"])
    if not pairs:
        where = f" tại {p['site']}" if p.get("site") else ""
        return [f"Không có cặp nào{where} để {'chặn' if p.get('deny') else 'mở'}: {allow_side(p['src'])} và {allow_side(p['dst'])} phải ở cùng một site và khác "
                "phân đoạn (hai máy cùng VLAN vốn liên lạc trực tiếp, không qua tường lửa). Nói rõ site, ví dụ \"tại CN3\"."], []
    if p.get("deny"):
        return errors, _deny_scope(p, item, pairs, sites, fw, others)
    if p.get("only"):
        warnings += _only_scope(p, item, pairs, sites, fw, others)
    else:
        codes = sorted({c for sa, _, sb, _ in pairs for c in (sa, sb)})
        warnings.append(f"Áp dụng ở {', '.join(codes)} ({len(pairs)} cặp dải), trên router chính và router dự phòng nếu có.")
    rules = firewall.intent_rules(fw, allow_items(others))
    probe = _allow_probe(p)
    if not p.get("only"):
        open_ = []
        for sa, a, sb, b in pairs:
            src, dst = str(ipaddress.ip_network(a).network_address), str(ipaddress.ip_network(b).network_address)
            hit = firewall.decide(sites[sa], src, dst, probe, rules.get(sites[sa]["router"], ()), fw.get("trust"))
            if hit and hit["action"] == "accept":
                open_.append(f"#{hit['id']} {hit['name']}" if hit.get("id") else f"intent #{hit.get('intent')}")
        if len(open_) == len(pairs):
            warnings.append(f"Các cặp này đã được mở sẵn ({', '.join(dict.fromkeys(open_))}); intent vẫn giữ đúng ý định nếu "
                            "sau này chính sách thay đổi.")
    else:
        warnings += _allow_overrides(p, pairs, sites, fw)
        for o in others:
            if o["type"] == "allow" and o["params"]["dst"] == p["dst"] and o["params"]["src"] != p["src"]:
                warnings.append(f"Intent #{o['id']} ({allow_text(o['params'])}) vẫn mở tới cùng đích, đứng trước luật chặn.")
    nets = [(ipaddress.ip_network(a), ipaddress.ip_network(b)) for _, a, _, b in pairs]
    for o in others:
        if o["type"] != "block":
            continue
        s, d = fw["ips"].get(o["params"]["src"]), fw["ips"].get(o["params"]["dst"])
        if s and d and any(ipaddress.ip_address(x) in na and ipaddress.ip_address(y) in nb
                           for na, nb in nets for x, y in ((s, d), (d, s))):
            warnings.append(f"Intent chặn #{o['id']} ({o['params']['src']} ↔ {o['params']['dst']}) vẫn chặn cặp máy này ở switch, "
                            "trước khi tới tường lửa.")
    return errors, warnings


def _uplink_errors(p, others, topo):
    """Tổng băng thông bảo đảm của các host cùng một switch biên không vượt dung lượng đường lên giả định"""
    load = {}
    for item in [{"params": p}] + [o for o in others if o["type"] == "qos"]:
        for h in item["params"]["hosts"]:
            sw = (topo["hosts"].get(h) or {}).get("switch")
            if sw and item["params"].get("min"):
                load[sw] = load.get(sw, 0) + item["params"]["min"]
    return [f"Tổng băng thông bảo đảm trên switch {sw} là {total:g} Mbps, vượt dung lượng đường lên {UPLINK_MBPS} Mbps."
            for sw, total in sorted(load.items()) if total > UPLINK_MBPS]


def site_label(topo, code):
    """Tên một site để hiện trong thông báo"""
    return "trụ sở" if (topo["sdwan"]["sites"].get(code) or {}).get("hub") else code


def _same_vlan_errors(type_, p, others, topo):
    """VLAN trùng số với một intent VLAN ở site khác: hai nhóm máy không liên lạc được dù cùng số VLAN nên không coi là cùng một VLAN"""
    if type_ != "vlan" or not (topo.get("sdwan") or {}).get("sites"):
        return []
    home = firewall.homes(topo)
    mine = sorted({home[h] for h in p["hosts"] if h in home})
    out = []
    for o in others:
        if o["type"] != "vlan" or o["params"]["vlan_id"] != p["vlan_id"]:
            continue
        there = sorted({home[h] for h in o["params"]["hosts"] if h in home})
        if mine and there and mine != there:
            name = f" ({o['params']['name']})" if o["params"].get("name") else ""
            out.append(f"VLAN {p['vlan_id']}{name} đang ở {', '.join(site_label(topo, c) for c in there)} (intent #{o['id']}), còn "
                       f"{', '.join(p['hosts'])} ở {', '.join(site_label(topo, c) for c in mine)}: VLAN không trải qua hai nơi nối nhau bằng WAN. "
                       "Chọn số VLAN khác, hoặc dùng LAN (dải IP riêng) để trải nhiều nơi.")
    return out


def _route_site_errors(type_, p, others, topo):
    """Intent định tuyến giữa LAN / VLAN ở hai site: router từng site đã định tuyến qua WAN theo tường lửa nên intent này không có gì để mở"""
    if type_ != "route" or not (topo.get("sdwan") or {}).get("sites"):
        return []
    home, at = firewall.homes(topo), {}
    for what, key, seg in [("LAN", n, find_lan(others, n)) for n in p["lans"]] + [("VLAN", v, find_vlan(others, v)) for v in p["vlans"]]:
        members = (lan_members(seg["params"]) if seg["type"] == "lan" else seg["params"]["hosts"]) if seg else []
        codes = sorted({home[h] for h in members if h in home})
        if codes:
            at[f"{what} {key}"] = codes[0]
    if len(set(at.values())) < 2:
        return []
    where = ", ".join(f"{k} ở {site_label(topo, c)}" for k, c in at.items())
    return [f"{where}: intent định tuyến chỉ mở giữa các LAN / VLAN cùng một nơi. Hai nơi khác nhau đã được router định tuyến qua WAN, phần "
            "được phép hay bị chặn do tường lửa quyết định; muốn mở hoặc cấm thêm thì dùng intent cho phép / chặn, ví dụ "
            '"Chặn h1 truy cập h3".']


def _routed_errors(type_, p, others, topo):
    """VLAN / LAN đang được intent định tuyến dùng: nội dung mới đưa hai phía sang hai nơi thì intent định tuyến đó hết tác dụng"""
    if type_ not in ("vlan", "lan"):
        return []
    mine, out = {"id": 0, "type": type_, "params": p, "enabled": True}, []
    for o in others:
        uses = o["type"] == "route" and (p.get("vlan_id") in (o["params"].get("vlans") or []) if type_ == "vlan" else
                                         str(p.get("name")).casefold() in {n.casefold() for n in o["params"].get("lans") or []})
        out += [f"Intent định tuyến #{o['id']} đang dùng {type_.upper()} này. {e}" for e in
                (_route_site_errors("route", o["params"], [*others, mine], topo) if uses else [])]
    return out


def _l2_errors(type_, p, topo):
    """Phân đoạn trải nhiều mạng lớp 2 (mạng nhiều campus / site, vd. enterprise6, nối các campus qua router)"""
    l2 = topo.get("l2") or {}
    if type_ not in ("vlan", "lan") or len(set(l2.values())) < 2:
        return []
    where = {}
    for h in p.get("hosts") or []:
        sw = (topo["hosts"].get(h) or {}).get("switch")
        if sw in l2:
            where.setdefault(l2[sw], []).append(h)
    if type_ == "lan" and p.get("switch") in l2 and p.get("new_hosts"):
        where.setdefault(l2[p["switch"]], []).append(f"switch {p['switch']}")
    if len(where) < 2:
        return []
    groups = " | ".join(", ".join(v) for _, v in sorted(where.items()))
    if type_ == "lan":
        routers = topo.get("l2_routers") or {}
        lack = [", ".join(v) for d, v in sorted(where.items()) if d not in routers]
        if not lack and topo.get("sdwan"):
            by_router = {s["router"]: (name, s.get("wans") or []) for name, s in topo["sdwan"]["sites"].items()}
            sites = dict(by_router[routers[d]] for d in where if routers[d] in by_router)
            if sites and not dci.underlay(sites):
                return [f"LAN trải {len(where)} campus ({groups}) nhưng router biên của {', '.join(sorted(sites))} không có "
                        "chung đường WAN nào để nối bằng VXLAN."]
            return []
        return [f"LAN trải {len(where)} campus ({groups}) cần router biên SD-WAN ở mỗi campus để nối bằng VXLAN; "
                f"không có router biên ở: {' | '.join(lack) or 'mạng này không có SD-WAN'}."]
    return [f"Các host của VLAN nằm ở {len(where)} mạng lớp 2 khác nhau, nối nhau qua router ({groups}): host mỗi campus "
            "giữ dải IP của campus mình nên VLAN trải nhiều campus không liên lạc được. Dùng LAN (dải IP riêng) để trải "
            "nhiều campus, ví dụ \"Tạo LAN DuAn 10.1.20.0/24 cho h1, h19\"."]


def _sdwan_feasibility(p, model):
    """Mạng có router biên SD-WAN không; site / site đầu kia có tồn tại không"""
    errors, warnings = [], []
    if not model:
        return ["Mạng này không có SD-WAN (router biên các site và đường WAN), ví dụ mạng enterprise6 (topos/enterprise6.py)."], []
    hub = model["hub"]
    sites = sorted(model["sites"])
    branches = [s for s in sites if not model["sites"][s]["hub"]]
    peer = p.get("peer")
    if p["site"]:
        site = sdwan.find_site(model, p["site"])
        if not site:
            return [f"Không có site {p['site']}. Các site: {', '.join(sites)}."], []
        if model["sites"][site]["hub"] and not peer:
            return [f"{site} là trụ sở; chính sách giữa chi nhánh và trụ sở ghi chi nhánh ({', '.join(branches)}), hoặc "
                    f"ghi site đầu kia (\"giữa {site} và CN2\")."], []
    if peer and peer not in sdwan.PEER_SCOPES and not sdwan.find_site(model, peer):
        return [f"Không có site {peer}. Các site: {', '.join(sites)}."], []
    links = sdwan.target_links(p, model)
    if not links:
        return ["Không có cặp site nào có chung đường WAN để áp dụng chính sách này."], []
    specific = bool(p["site"]) and peer not in sdwan.PEER_SCOPES
    group = sdwan.members(p)
    usable = group + ([p["fallback"]] if p.get("fallback") else [])
    lone = sdwan.lone_links(p, model)
    for a, b in links:
        common = sdwan.common_wans(model, a, b)
        where = f"{a} và {'trụ sở' if b == hub else b}"
        lack = [w for w in usable if w not in common]
        if len(lack) == len(usable):
            msg = (f"{where} không cùng có {' / '.join(sdwan.wan_label(w) for w in usable)} "
                   f"(đường chung: {', '.join(sdwan.wan_label(w) for w in common)}).")
            (errors if specific else warnings).append(msg + ("" if specific else " Cặp này sẽ dùng đường chung tốt nhất."))
        elif len(group) > 1 and len([w for w in group if w in common]) < 2:
            have = [w for w in group if w in common]
            warnings.append(f"{where} không cùng có {', '.join(sdwan.wan_label(w) for w in group if w not in common)}: "
                            + (f"chỉ đi {sdwan.wan_label(have[0])}, không chia tải." if have else "dùng đường dự phòng."))
        elif lack:
            warnings.append(f"{where} không cùng có đường {', '.join(sdwan.wan_label(w) for w in lack)}"
                            + (f": ở đây chỉ còn {sdwan.wan_label(lone[a, b])}, không có đường dự phòng." if (a, b) in lone else "."))
    if len(links) > 1 and any(b != hub for _, b in links):
        warnings.append(f"Áp cho {len(links)} cặp site: " + ", ".join(f"{a} ↔ {b}" for a, b in links[:6])
                        + (f"... (+{len(links) - 6})" if len(links) > 6 else "") + ".")
    return errors, warnings


def check(type_, p, intents, topo, self_id=None):
    """(lỗi, cảnh báo) qua cả ba bước."""
    others = [i for i in intents if i["enabled"] and i["id"] != self_id]
    current = next((i for i in intents if i["id"] == self_id), None) if self_id else None
    errors, warnings = [], []
    for e, w in (check_validity(type_, p), check_conflicts(type_, p, others, topo),
                 check_feasibility(type_, p, others, topo, current)):
        errors += e
        warnings += w
    return list(dict.fromkeys(errors)), list(dict.fromkeys(warnings))
