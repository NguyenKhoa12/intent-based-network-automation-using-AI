import hashlib
import ipaddress
import json

from ... import config
from ...adapters import fabric, firewall, gateway, mininet, onos, ovs, router, seggw
from ...intent import PRIORITY_LABELS, allow_side, hosts_of
from ..translation import sdwan
from ..translation import services
from ..translation.policy import (acl_side, allow_items, find_lan, find_vlan, lan_addresses, lan_gateway, lan_members, lan_new_hosts, lan_switch,
                                  route_lans, route_vlans, translate)

PLAN_VERSION = 1


def lan_dpid(vlan_id):
    """DPID cho switch mới của LAN: tiền tố "LAN" (0x4c414e) + VLAN ID, không trùng switch của topo."""
    return "%016x" % (0x4C414E000000 + int(vlan_id))


def initial_route(p, model):
    """Đường ban đầu cho từng cặp site của intent SD-WAN khi chưa có số đo"""
    if not model:
        return None
    paths = {sdwan.link_id(a, b, model["hub"]): sdwan.decide(p, model, a, {}, peer=b)["wan"]
             for a, b in sdwan.target_links(p, model)}
    return {"hub": model["hub"], "paths": paths}


def steer_ops(route, match):
    """Thao tác steer của một intent SD-WAN từ đường đang dùng route {"hub", "paths": {đường liên kết: đường đi}}."""
    out = []
    for link, w in sorted((route or {}).get("paths", {}).items()):
        a, b = sdwan.link_pair(link, route["hub"])
        out.append({"op": "steer", "site": a, "peer": b, "wan": w, "match": [dict(m) for m in match]})
    return out


def intent_ops(item, route=None, enabled=None):
    """Các thao tác hiện thực một intent {id, type, params}, theo thứ tự thực hiện"""
    t, p = item["type"], item["params"]
    if t == "qos":
        ops = [{"op": "set_rate_limit", "host": h, "rate": int(p["rate"])} for h in p["hosts"] if p.get("rate")]
        if p.get("min") or p.get("priority"):
            ops += [{"op": "set_queue", "host": h, "min": int(p["min"]) if p.get("min") else None,
                     "priority": p.get("priority")} for h in p["hosts"]]
        return ops
    if t == "acl":
        sides = {}
        for k in ("src", "dst"):
            net, hosts = acl_side(enabled or [], p, k)
            sides[k] = ([net], []) if net else ([], hosts)
        return [{"op": "gw_deny", "src_nets": sides["src"][0], "src_hosts": sides["src"][1], "dst_nets": sides["dst"][0],
                 "dst_hosts": sides["dst"][1], "match": services.match_of(p.get("service"))}]
    if t == "route" and p.get("vlans"):
        segs = route_vlans(enabled or [], item)
        ops = [{"op": "add_proxy_gateway", "vlan": int(s["params"]["vlan_id"])} for s in segs]
        return ops + [{"op": "add_gw_route", "host": h, "vlan": int(s["params"]["vlan_id"])}
                      for s in segs for h in s["params"]["hosts"]]
    if t == "route":
        lans = [l["params"] for l in route_lans(enabled or [], item)]
        ops = [{"op": "add_gateway", "vlan": int(l["vlan_id"]), "ip": lan_gateway(l)} for l in lans]
        for a in lans:
            via = lan_gateway(a).split("/")[0]
            for b in lans:
                if b is not a:
                    dst = str(ipaddress.ip_network(b["subnet"], strict=False))
                    ops += [{"op": "add_route", "host": h, "dst": dst, "via": via} for h in lan_members(a)]
        return ops
    if t == "sdwan":
        return steer_ops(route, sdwan.APPS[p["app"]]["match"])
    if t == "vlan":
        return [{"op": "set_access_vlan", "host": h, "vlan": int(p["vlan_id"])} for h in p["hosts"]]
    if t == "block":
        return [{"op": "add_acl_drop", "src": p["src"], "dst": p["dst"]},
                {"op": "add_acl_drop", "src": p["dst"], "dst": p["src"]}]
    if t == "allow":
        return [{"op": "fw_allow", "src": p["src"], "dst": p["dst"], "site": p.get("site"), "only": bool(p.get("only")),
                 "match": services.match_of(p.get("service")), **({"deny": True} if p.get("deny") else {})}]
    if t == "lan":
        sw, addr = lan_switch(p), lan_addresses(p)
        ops = []
        if sw:
            ops.append({"op": "add_switch", "name": sw, "dpid": lan_dpid(p["vlan_id"]), "uplink": p["switch"]})
        ops += [{"op": "add_host", "name": h, "ip": addr.get(h), "attach": sw or p["switch"]} for h in lan_new_hosts(p)]
        ops += [{"op": "set_ip", "host": h, "ip": addr.get(h)} for h in p["hosts"]]
        ops += [{"op": "set_access_vlan", "host": h, "vlan": int(p["vlan_id"])} for h in lan_members(p)]
        return ops
    raise ValueError(f"Loại intent không hỗ trợ: {t}")


def plan_template(intents):
    """Kế hoạch mẫu của cả mạng (các intent đang bật): như build_plan nhưng intent SD-WAN chưa có đường"""
    enabled = [i for i in intents if i["enabled"]]
    out = []
    for i in intents:
        if not i["enabled"]:
            continue
        if i["type"] == "sdwan":
            match = [dict(m) for m in sdwan.APPS[i["params"]["app"]]["match"]]
            out.append({"id": i["id"], "type": "sdwan", "ops": [], "steer": {"match": match}})
        else:
            out.append({"id": i["id"], "type": i["type"], "ops": intent_ops(i, enabled=enabled)})
    return {"intents": out}


def vni_ops(ops):
    """Thao tác cấp VNI cho các VLAN mà một intent phân đoạn gắn vào cổng (mạng VXLAN Fabric)."""
    vlans = sorted({o["vlan"] for o in ops if o["op"] == "set_access_vlan"})
    return [{"op": "map_vni", "vlan": v, "vni": fabric.vni_of(v)} for v in vlans]


def bind(plan, routes=None, fabric_net=False, trunks=False):
    """Kế hoạch gửi netlab-agent: kế hoạch mẫu + đường đang dùng của từng intent SD-WAN"""
    routes = routes or {}
    out = []
    for it in plan["intents"]:
        ops = [dict(o) for o in it["ops"]]
        if it["type"] == "sdwan":
            ops = steer_ops(routes.get(it["id"]), it["steer"]["match"])
        elif fabric_net and it["type"] in ("vlan", "lan"):
            ops += vni_ops(ops)
        out.append({"id": it["id"], "type": it["type"], "ops": ops})
    return {"intents": out, "trunks": bool(trunks)}


def build_plan(intents, routes=None, fabric_net=False, trunks=False):
    """Kế hoạch cho cả mạng từ cấu hình mong muốn (các intent đang bật)."""
    return bind(plan_template(intents), routes, fabric_net, trunks)


def compile_revision(intents):
    """Dịch một phiên bản (danh sách intent) thành tài liệu lưu vào SSoT: {version, policy, plan, digest}."""
    enabled = [i for i in intents if i["enabled"]]
    plan = plan_template(intents)
    digest = hashlib.sha256(json.dumps(plan, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    return {"version": PLAN_VERSION, "policy": translate(enabled), "plan": plan, "digest": digest}


def describe_op(op):
    """Một thao tác trừu tượng bằng tiếng Việt (không phải lệnh thiết bị)."""
    k = op["op"]
    if k == "set_access_vlan":
        return f"Đưa cổng nối {op['host']} vào VLAN {op['vlan']}"
    if k == "add_acl_drop":
        return f"Chặn gói IP {op['src']} → {op['dst']} ở switch biên của {op['src']}"
    if k == "set_ip":
        return f"Đổi IP {op['host']} thành {op['ip']}"
    if k == "add_host":
        return f"Thêm host {op['name']} ({op['ip']}) nối vào {op['attach']}"
    if k == "add_switch":
        return f"Thêm switch {op['name']} nối lên {op['uplink']}"
    if k == "steer":
        how = "chia tải" if "+" in op["wan"] else "đi"
        return f"{op['site']} ↔ {op['peer']}: {how} {sdwan.wan_label(op['wan'])}"
    if k == "set_rate_limit":
        return f"Giới hạn băng thông {op['host']}: {op['rate']} Mbps mỗi chiều (cổng switch nối {op['host']})"
    if k == "set_queue":
        what = ", ".join(x for x in (f"bảo đảm {op['min']} Mbps" if op.get("min") else "",
                                     PRIORITY_LABELS.get(op.get("priority"), "")) if x)
        return f"Hàng đợi QoS cho lưu lượng {op['host']} gửi đi: {what} (đường lên của switch biên)"
    if k == "add_proxy_gateway":
        return f"Router gateway {gateway.ROUTER}: cổng VLAN {op['vlan']} không IP, bật proxy ARP"
    if k == "add_gw_route":
        return f"Router gateway {gateway.ROUTER}: tuyến tới {op['host']} qua cổng VLAN {op['vlan']}"
    if k == "gw_deny":
        src = ", ".join(op["src_nets"] + op["src_hosts"])
        dst = ", ".join(op["dst_nets"] + op["dst_hosts"])
        what = ", ".join(f"{m['proto']}{' ' + m['port'] if m.get('port') else ''}" for m in op["match"]) or "mọi lưu lượng"
        return f"ACL trên {gateway.ROUTER}: chặn {src} mở kết nối tới {dst} ({what})"
    if k == "add_gateway":
        return f"Router gateway {gateway.ROUTER}: cổng VLAN {op['vlan']} mang IP {op['ip']}"
    if k == "add_route":
        return f"{op['host']} đi tới {op['dst']} qua gateway {op['via']}"
    if k == "map_vni":
        return f"VXLAN Fabric: VLAN {op['vlan']} ↔ VNI {op['vni']}"
    if k == "fw_allow":
        what = ", ".join(f"{m['proto']}{' ' + m['port'] if m.get('port') else ''}" for m in op["match"]) or "mọi lưu lượng"
        where = f" {op['site']}" if op.get("site") else " các site có cả hai đầu"
        verb = "chặn" if op.get("deny") else "chỉ cho phép" if op["only"] else "cho phép"
        return (f"Tường lửa vùng{where} (chuỗi {firewall.IBN_CHAIN}): {verb} {allow_side(op['src'])} → {allow_side(op['dst'])} "
                f"({what})")
    return json.dumps(op, ensure_ascii=False)


def _steps(doc):
    """Các bước (intent, câu mô tả) của một tài liệu đã dịch"""
    wan = {w["intent"]: w for w in doc["policy"]["wan"]} if doc else {}
    out = []
    for it in (doc or {"plan": {"intents": []}})["plan"]["intents"]:
        if it["type"] == "sdwan":
            w = wan.get(it["id"])
            if w:
                head = "chia tải" if sdwan.is_balance(w) else "ưu tiên"
                out.append((it["id"], f"Chọn đường cho {sdwan.app_label(w['app'])} ({sdwan.scope_text(w)}): {head} "
                                      f"{sdwan.wan_label(sdwan.path_value(sdwan.members(w)))}"
                                      + (f", dự phòng {sdwan.wan_label(w['fallback'])}" if w.get("fallback") else "")))
            continue
        out += [(it["id"], describe_op(o)) for o in it["ops"]]
    return out


def plan_changes(before, after):
    """Thay đổi trên mạng giữa hai tài liệu đã dịch (None = chưa có cấu hình): {"add": [...], "remove": [...]}"""
    a, b = _steps(before), _steps(after)
    old, new = {t for _, t in a}, {t for _, t in b}
    return {"add": [{"intent": i, "text": t} for i, t in b if t not in old],
            "remove": [{"intent": i, "text": t} for i, t in a if t not in new]}


def preview_commands(item, topo, intents=None):
    """Lệnh sẽ chạy cho một intent, để người dùng xem trước."""
    t = topo or {"switches": [], "hosts": {}}
    p = item["params"]
    if item["type"] == "sdwan":
        if topo is None:
            return ["# Chưa biết cấu trúc mạng này (chưa chạy, không đọc được file topo) nên chưa viết được lệnh."]
        return _preview_sdwan(item, t.get("sdwan"))
    if item["type"] == "route":
        return _preview_route(item, [i for i in (intents or []) if i["enabled"]], topo)
    if item["type"] == "acl":
        return _preview_acl(item, [i for i in (intents or []) if i["enabled"]], topo)
    if item["type"] == "allow":
        return _preview_allow(item, topo)
    hosts = dict(t["hosts"])
    names = lan_members(p) if item["type"] == "lan" else hosts_of(item["type"], p)
    for h in names:
        if not hosts.get(h) or not hosts[h]["port"]:
            hosts[h] = {"ip": f"<IP {h}>", "switch": f"<switch nối {h}>", "port": f"<cổng nối {h}>"}
    ups = dict(t.get("uplinks") or {})
    for h in hosts.values():
        ups.setdefault(h["switch"], [f"<cổng đường lên của {h['switch']}>"])
    view = {"switches": t["switches"], "hosts": hosts, "uplinks": ups}
    if config.TRUNK_PRUNING and t.get("trunk_links") is not None:
        view.update({k: t.get(k) or [] for k in ("trunk_links", "trunk_attach", "vteps")})
    flow_cmd = qos_cmd = None
    if t.get("sdn") == "onos":
        devices = t.get("devices", {})
        flow_cmd = lambda sw, iid, match, act="drop": (onos.add_flow(devices[sw], iid, match, act) if sw in devices
                                                       else None if sw in view["switches"]
                                                       else onos.add_flow(f"<thiết bị ONOS của {sw}>", iid, match, act))
        qos_cmd = lambda h, rate, iid, q: (onos.rate_limit(devices[h["switch"]], iid, h["ip"], rate, q) if h["switch"] in devices
                                           else None if h["switch"] in view["switches"]
                                           else onos.rate_limit(f"<thiết bị ONOS của {h['switch']}>", iid, h["ip"], rate, q))
    try:
        ops = intent_ops(item)
        cmds = [onos.fmt(c) if c[0] == "onos" else ovs.fmt(c) for c in ovs.render(ops, view, item["id"], flow_cmd, qos_cmd)]
    except ValueError as e:
        return [f"# {e}"]
    trunks = [c for c in cmds if " trunks=" in c]
    if trunks:
        cmds = (["# Cổng trunk nằm trên đường giữa các switch có host của VLAN: mở VLAN trước khi gắn cổng host (danh sách "
                 "VLAN được phép, 0 = khung không gắn tag; trunk không nằm trên đường nào thì VLAN bị cắt khi triển khai):"]
                + trunks + [f"# Gán VLAN cho cổng nối tới host (cổng access):"] + [c for c in cmds if c not in trunks])
    if item["type"] == "lan":
        cmds = (["# Dựng LAN (tạo thiết bị, đổi IP) — tương đương các lệnh gõ ở mininet>:"] + mininet.steps(ops, view)
                + ([] if trunks else [f"# Gán VLAN {p['vlan_id']} cho cổng nối tới các host của LAN:"]) + cmds)
    if item["type"] in ("vlan", "lan") and t.get("fabric"):
        cmds += [f"# VXLAN Fabric: VLAN {o['vlan']} ↔ VNI {o['vni']} — VLAN chưa có trong fabric thì tạo VNI trên mọi VTEP "
                 "khi triển khai (ip link add vx... type vxlan, bridge vlan add ...)" for o in vni_ops(ops)]
    if item["type"] == "qos":
        head = []
        if p.get("rate") and t.get("sdn") == "onos":
            head.append("# Giới hạn băng thông qua ONOS: mỗi chiều một meter OpenFlow (dải DROP) + flow gắn meter ở switch "
                        "biên của host (ip,nw_src = host gửi đi; ip,nw_dst = tới host); @meter:... là mã meter ONOS cấp "
                        "khi tạo. Host nối switch tự học (mạng hỗn hợp) vẫn dùng policing + linux-htb:")
        elif p.get("rate"):
            head.append("# Giới hạn chiều host gửi đi (policing) và chiều switch gửi tới host (hàng đợi linux-htb):")
        if p.get("min") or p.get("priority"):
            head.append(f"# Bảo đảm / ưu tiên: hàng đợi số {item['id'] or '<id intent>'} trên đường lên của switch biên "
                        f"(linux-htb, giả định đường lên {ovs.UPLINK_MBPS} Mbps) + flow set_queue theo IP nguồn:")
        cmds = head + cmds
    return cmds


def _host_ip(topo, h):
    """IP của máy trong sơ đồ, không có thì chỗ giữ chỗ"""
    return ((topo or {}).get("hosts", {}).get(h) or {}).get("ip") or f"<IP {h}>"


def _seg_routers(topo, items):
    """Router site hoặc switch lõi lớp 3 đang làm gateway cho các intent LAN / VLAN items -> {tên: cổng phía LAN}; {} nếu mạng không có site"""
    sites, home = ((topo or {}).get("sdwan") or {}).get("sites") or {}, firewall.homes(topo)
    out = {}
    for i in items:
        members = lan_members(i["params"]) if i["type"] == "lan" else i["params"]["hosts"]
        code = next(iter(sorted({home[h] for h in members if h in home})), None)
        site = sites.get(code)
        if site:
            out.update({n: site.get("lan_dev") or f"<cổng LAN của {n}>" for n in (site["cores"] if firewall.core_segments(site) else [site["router"]])})
    return out


def _preview_seg_route(item, enabled, topo, ops):
    """Lệnh của intent định tuyến khi router site / switch lõi đã là gateway của các phân đoạn; None nếu mạng không có site"""
    p = item["params"]
    segs = [s for s in [find_lan(enabled, n) for n in p["lans"]] + [find_vlan(enabled, v) for v in p.get("vlans") or []] if s]
    routers = _seg_routers(topo, segs)
    if not routers:
        return None
    vlans = sorted({s["params"]["vlan_id"] for s in segs})
    out = [f"# {', '.join(routers)} đã là gateway của các LAN / VLAN này, intent chỉ mở hai chiều giữa hai cổng con trong chuỗi {seggw.CHAIN}:"]
    for name, dev in routers.items():
        devs = {v: seggw.subif(dev, v) for v in vlans}
        out += [gateway.fmt(name, a) for i, x in enumerate(vlans) for y in vlans[i + 1:] for a in seggw.pair_rules(devs, (x, y))]
    routes = [gateway.fmt(o["host"], gateway.route_add(o["dst"], o["via"])) for o in ops if o["op"] == "add_route"]
    return out + (["# Tuyến sang LAN kia qua gateway của LAN mình (proto 27 = tuyến do intent tạo):"] + routes if routes else [])


def _preview_route(item, enabled, topo=None):
    """Lệnh tạo router gateway, cổng con VLAN, tuyến trên host của intent định tuyến"""
    try:
        ops = intent_ops(item, enabled=enabled)
    except ValueError as e:
        return [f"# {e}"]
    seg = _preview_seg_route(item, enabled, topo, ops)
    if seg:
        return seg
    out = [f"# Router gateway {gateway.ROUTER} (tạo nếu chưa có), nối vào switch lõi bằng cổng trunk (không gắn VLAN):"]
    out += mininet.steps([{"op": "add_router", "name": gateway.ROUTER, "attach": "<switch lõi>"}])
    if item["params"].get("vlans"):
        out.append("# Cổng con VLAN không mang IP, bật proxy ARP (router trả lời ARP thay cho host VLAN kia):")
        out += [gateway.fmt(gateway.ROUTER, a) for o in ops if o["op"] == "add_proxy_gateway" for a in gateway.proxy_add(o["vlan"])]
        out.append("# Tuyến /32 tới từng host của các VLAN, ra cổng con VLAN của host (host không phải đổi gì):")
        out += [gateway.fmt(gateway.ROUTER, gateway.host_route_add(_host_ip(topo, o["host"]), o["vlan"]))
                for o in ops if o["op"] == "add_gw_route"]
        return out
    out.append("# Cổng con VLAN mang IP gateway của từng LAN:")
    out += [gateway.fmt(gateway.ROUTER, a) for o in ops if o["op"] == "add_gateway" for a in gateway.gateway_add(o["vlan"], o["ip"])]
    out.append("# Tuyến sang LAN kia qua gateway của LAN mình (proto 27 = tuyến do intent tạo):")
    out += [gateway.fmt(o["host"], gateway.route_add(o["dst"], o["via"])) for o in ops if o["op"] == "add_route"]
    return out


def acl_keys(iid, op, ip_of):
    """Khóa các luật iptables của một thao tác gw_deny (gateway.acl_key); ip_of(host) -> IP hoặc None (host bỏ qua)."""
    src = list(op["src_nets"]) + [ip for ip in (ip_of(h) for h in op["src_hosts"]) if ip]
    dst = list(op["dst_nets"]) + [ip for ip in (ip_of(h) for h in op["dst_hosts"]) if ip]
    return [gateway.acl_key(iid, s, d, m) for s in src for d in dst for m in (op["match"] or [{}])]


def _preview_acl(item, enabled, topo=None):
    """Lệnh iptables trên router gateway của intent ACL."""
    try:
        ops = intent_ops(item, enabled=enabled)
    except ValueError as e:
        return [f"# {e}"]
    routers = _seg_routers(topo, [i for i in enabled if i["type"] in ("lan", "vlan")])
    if routers:
        keys = [k for o in ops for k in acl_keys(item["id"] or 0, o, lambda h: _host_ip(topo, h))]
        return [f"# ACL trong chuỗi {seggw.CHAIN} của các router đang làm gateway cho LAN / VLAN của intent: chặn gói mở kết nối mới nguồn → đích, "
                "gói trả lời vẫn đi:"] + [gateway.fmt(n, seggw.acl_rule(k)) for n in routers for k in keys]
    out = [f"# ACL trên router {gateway.ROUTER} (chuỗi {gateway.CHAIN}, gắn đầu FORWARD): chặn gói mở kết nối mới nguồn → đích,"
           " gói trả lời vẫn đi; router chỉ có khi có intent định tuyến"]
    iid = item["id"] or 0
    for o in ops:
        out += [gateway.fmt(gateway.ROUTER, gateway.acl_rule(k)) for k in acl_keys(iid, o, lambda h: _host_ip(topo, h))]
    return out


def _preview_allow(item, topo):
    """Lệnh iptables trên router tường lửa vùng (chính và dự phòng) của intent cho phép"""
    fw = firewall.zoning(topo)
    if not fw:
        return ["# Mạng đang chạy không có tường lửa vùng nên chưa viết được lệnh."]
    plan = firewall.allow_plan(allow_items([{**item, "id": item["id"] or 0, "enabled": True}]), fw["sites"], fw["ips"])
    if not plan:
        return ["# Không site nào chứa cả hai đầu của intent nên không có lệnh."]
    out = [f"# Chuỗi {firewall.IBN_CHAIN} đứng đầu FORWARD, trước luật cho qua kết nối đã mở nên lệnh chặn cắt cả kết nối đang dùng; "
           "chạy trước các chính sách vùng; luật cho phép đứng trước luật chặn; router dự phòng nhận cùng luật để khi VRRP chuyển "
           "vai vẫn giữ đúng ý định:"]
    for name, rules in sorted(plan.items()):
        out += [firewall.fmt_ibn(name, firewall.ibn_rule_argv(r)) for r in rules]
    return out


def _preview_sdwan(item, model):
    """Lệnh ip rule sẽ chạy trên router biên (đường ban đầu, chưa tính số đo); id intent mới chưa có thì dùng 0."""
    if not model:
        return ["# Mạng này không có SD-WAN (router biên các site) nên chưa có lệnh."]
    route = initial_route(item["params"], model)
    out = []
    for o in intent_ops(item, route):
        how = "chia tải trên" if "+" in o["wan"] else "đi"
        out.append(f"# {o['site']} ↔ {o['peer']}: {sdwan.app_label(item['params']['app'])} {how} {sdwan.wan_label(o['wan'])}"
                   + (f" (bảng {router.table_of(o['wan'])}: tuyến nhiều đường, chia theo luồng, trọng số theo băng thông)"
                      if "+" in o["wan"] else ""))
        for name, rules in router.steer_rules(o, model, item["id"]).items():
            out += [router.fmt_rule(name, r) for r in rules]
    return out or ["# Không có cặp site nào có chung đường WAN để áp dụng."]
