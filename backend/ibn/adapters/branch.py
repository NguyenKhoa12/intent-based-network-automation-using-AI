import ipaddress
import re

from . import mininet, onos, router

FIRST, LAST = 7, 99
WAN_PORTS = {"mpls": 1, "internet": 2, "lte": 3}
MODELS = {
    "flat": {"label": "Flat", "profile": "Flat", "access": (1, 1), "per": (1, 12)},
    "two_tier": {"label": "Two-Tier", "profile": "Two-Tier", "access": (1, 4), "per": (1, 6)},
    "three_tier": {"label": "Three-Tier", "profile": "Three-Tier", "access": (2, 4), "per": (1, 6)},
    "sdn": {"label": "SDN", "profile": "SDN Automation", "access": (1, 4), "per": (1, 6)},
}
LIMITS = {"bw": (1, 1000), "delay": (0, 500), "jitter": (0, 200), "loss": (0, 20)}
DEFAULT_WANS = {"mpls": {"bw": 20, "delay": 8, "jitter": 1, "loss": 0},
                "internet": {"bw": 50, "delay": 15, "jitter": 4, "loss": 0},
                "lte": {"bw": 10, "delay": 30, "jitter": 8, "loss": 0.5}}
NAME_MAX = 80
HOST_RE = re.compile(r"^h(\d+)$")
NODE_RE = re.compile(r"^[a-z][a-z0-9]{1,15}$")
MAC_RE = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")


def code_of(k):
    """Mã chi nhánh theo số campus: 7 -> CN7 (cùng quy ước CN1–CN5 của sơ đồ)."""
    return f"CN{k}"


def _num(v, lo, hi, what):
    """Kiểm tra số trong khoảng [lo, hi]"""
    if type(v) not in (int, float) or not lo <= v <= hi:
        raise ValueError(f"{what} phải là số từ {lo} đến {hi}")
    return v


def _int(v, lo, hi, what):
    """Kiểm tra số nguyên trong khoảng [lo, hi]"""
    if type(v) is not int or not lo <= v <= hi:
        raise ValueError(f"{what} phải là số nguyên từ {lo} đến {hi}")
    return v


def check_wans(wans):
    """Đường WAN của chi nhánh {loại: {bw Mbps, delay ms, jitter ms, loss %}} -> bản chuẩn hóa theo thứ tự ưu tiên."""
    if not isinstance(wans, dict) or not wans:
        raise ValueError("Chi nhánh cần ít nhất một đường WAN (MPLS, Internet hoặc LTE/4G)")
    out = {}
    for w in router.PREFERENCE:
        if w not in wans:
            continue
        v = wans[w]
        if not isinstance(v, dict):
            raise ValueError(f"Thông số đường {router.WAN_LABELS[w]} không hợp lệ")
        label = router.WAN_LABELS[w]
        p = {"bw": _num(v.get("bw"), *LIMITS["bw"], f"Băng thông {label} (Mbps)"),
             "delay": _num(v.get("delay", 0), *LIMITS["delay"], f"Độ trễ {label} (ms)"),
             "jitter": _num(v.get("jitter", 0), *LIMITS["jitter"], f"Jitter {label} (ms)"),
             "loss": _num(v.get("loss", 0), *LIMITS["loss"], f"Mất gói {label} (%)")}
        if p["jitter"] and not p["delay"]:
            raise ValueError(f"Jitter của {label} cần độ trễ lớn hơn 0 ms")
        out[w] = p
    extra = set(wans) - set(router.PREFERENCE)
    if extra:
        raise ValueError(f"Loại đường WAN không hỗ trợ: {', '.join(sorted(map(str, extra)))}")
    return out


def check_spec(spec):
    """Thông số chi nhánh mới (số campus, mô hình LAN, số switch truy cập, số máy, đường WAN, DHCP) -> bản chuẩn hóa."""
    if not isinstance(spec, dict):
        raise ValueError("Thông số chi nhánh không hợp lệ")
    k = _int(spec.get("k"), FIRST, LAST, "Số campus của chi nhánh")
    model = spec.get("lan_model")
    if model not in MODELS:
        raise ValueError(f"Mô hình LAN phải là một trong: {', '.join(m['label'] for m in MODELS.values())}")
    m = MODELS[model]
    access = _int(spec.get("access", m["access"][0]), *m["access"], f"Số switch truy cập ({m['label']})")
    per = _int(spec.get("per_access"), *m["per"], f"Số máy mỗi switch truy cập ({m['label']})")
    name = str(spec.get("name") or "").strip()[:NAME_MAX] or f"Chi nhánh {code_of(k)}"
    return {"k": k, "code": code_of(k), "name": name, "lan_model": model, "access": access, "per_access": per,
            "wans": check_wans(spec.get("wans")), "dhcp": spec.get("dhcp", True) is not False}


def _dpid(k, i):
    """DPID của switch thứ i ở campus k"""
    return "%016x" % (0xC00 + k * 0x10 + i)


def _switches(spec):
    """Switch của chi nhánh theo mô hình LAN -> ([{name, dpid, label, sdn, stp, prio}], [[a, b] liên kết switch–switch], switch nối router, [switch có máy])."""
    k, model, n = spec["k"], spec["lan_model"], spec["access"]
    p = f"c{k}"

    def sw(name, i, label, sdn=False, stp=False, prio=None):
        """Mô tả một switch của chi nhánh mới"""
        return {"name": p + name, "dpid": _dpid(k, i), "label": label, "sdn": sdn, "stp": stp, "prio": prio}

    if model == "flat":
        s = sw("sw1", 1, "Switch (Flat)")
        return [s], [], s["name"], [s["name"]]
    if model == "two_tier":
        core = sw("core1", 1, "Collapsed Core (Two-Tier)")
        accs = [sw(f"acc{a}", 1 + a, f"Access {a} (Two-Tier)") for a in range(1, n + 1)]
        return [core] + accs, [[core["name"], a["name"]] for a in accs], core["name"], [a["name"] for a in accs]
    if model == "three_tier":
        cores = [sw(f"core{c}", c, f"Core {c} (Three-Tier)", stp=True, prio=4096 * c) for c in (1, 2)]
        dists = [sw(f"dist{d}", 2 + d, f"Distribution {d} (Three-Tier)", stp=True) for d in (1, 2)]
        accs = [sw(f"acc{a}", 4 + a, f"Access {a} (Three-Tier)", stp=True) for a in range(1, n + 1)]
        links = [[cores[0]["name"], cores[1]["name"]]]
        links += [[u["name"], d["name"]] for u in cores for d in dists]
        links += [[d["name"], a["name"]] for d in dists for a in accs]
        return cores + dists + accs, links, cores[0]["name"], [a["name"] for a in accs]
    root = sw("s1", 1, "Switch 1 (SDN)", sdn=True)
    accs = [sw(f"s{j}", j, f"Switch {j} (SDN)", sdn=True) for j in range(2, n + 2)]
    return [root] + accs, [[root["name"], a["name"]] for a in accs], root["name"], [a["name"] for a in accs]


def next_host(names, reserved=()):
    """Số của máy đầu tiên còn trống: nối tiếp máy h<số> lớn nhất đang có (bỏ máy do intent LAN tạo)."""
    nums = [int(m.group(1)) for n in names if n not in reserved for m in [HOST_RE.match(n)] if m]
    return max(nums, default=0) + 1


def layout(spec, wan_nets, start, taken=()):
    """Bố trí thiết bị và địa chỉ của chi nhánh mới: router r<k>, switch c<k>..., máy h<số> từ start (bỏ tên đã có), IP WAN theo dải của trụ sở."""
    k, code = spec["k"], spec["code"]
    lan = ipaddress.ip_network(f"10.{k}.0.0/24")
    gw = str(lan.network_address + 1)
    switches, links, root, edge = _switches(spec)
    taken = set(taken)
    hosts, num, i = [], start, 0
    for sw in edge:
        for _ in range(spec["per_access"]):
            while f"h{num}" in taken:
                num += 1
            i += 1
            hosts.append({"name": f"h{num}", "ip": f"{lan.network_address + 10 + i}/24", "gw": gw,
                          "label": f"PC {code}-{i}", "switch": sw})
            num += 1
    wans = {}
    for w, p in spec["wans"].items():
        if w not in wan_nets:
            raise ValueError(f"Trụ sở không có đường {router.WAN_LABELS[w]} nên chi nhánh không dùng được đường này")
        wans[w] = {**_wan_addrs(wan_nets[w], k), "port": WAN_PORTS[w], **p}
    model = MODELS[spec["lan_model"]]
    return {"code": code, "k": k, "name": spec["name"], "lan_model": spec["lan_model"], "lan": str(lan), "gw": gw,
            "router": {"name": f"r{k}", "ip": f"{gw}/24", "label": f"R{k} · {spec['name']} ({model['label']})"},
            "root": root, "switches": switches, "links": links, "hosts": hosts, "wans": wans, "dhcp": spec["dhcp"]}


def _wan_addrs(info, k):
    """Địa chỉ đường WAN của campus k: đoạn /30 và địa chỉ overlay GRE nếu nhà mạng là router, IP thứ k của dải chung nếu là switch"""
    if isinstance(info, dict):
        block, overlay = ipaddress.ip_network(info["block"]), ipaddress.ip_network(info["overlay"])
        if 4 * k + 3 >= block.num_addresses or k >= overlay.num_addresses - 1:
            raise ValueError(f"Dải WAN {block} không còn đoạn /30 cho campus {k}")
        return {"ip": f"{block.network_address + 4 * k + 2}/30", "peer_ip": f"{block.network_address + 4 * k + 1}/30",
                "overlay": f"{overlay.network_address + k}/{overlay.prefixlen}", "provider": info["provider"]}
    net = ipaddress.ip_network(info)
    if k >= net.num_addresses - 1:
        raise ValueError(f"Dải WAN {net} không còn địa chỉ cho campus {k}")
    return {"ip": f"{net.network_address + k}/{net.prefixlen}"}


def check_layout(lay, spec):
    """Bố trí đã lưu (dựng lại chi nhánh sau khi mạng dựng lại) phải khớp thông số và đúng dạng."""
    if not isinstance(lay, dict) or lay.get("code") != spec["code"] or lay.get("k") != spec["k"]:
        raise ValueError(f"Bố trí đã lưu của {spec['code']} không khớp thông số chi nhánh")
    try:
        names = [lay["router"]["name"]] + [s["name"] for s in lay["switches"]] + [h["name"] for h in lay["hosts"]]
        for s in lay["switches"]:
            int(s["dpid"], 16)
        for h in lay["hosts"]:
            ipaddress.ip_interface(h["ip"])
            ipaddress.ip_address(h["gw"])
            if h.get("mac") and not MAC_RE.match(h["mac"]):
                raise ValueError
            if h["switch"] not in {s["name"] for s in lay["switches"]}:
                raise ValueError
        for w, v in lay["wans"].items():
            if w not in WAN_PORTS:
                raise ValueError
            for key in ("ip", "peer_ip", "overlay"):
                if key == "ip" or v.get(key):
                    ipaddress.ip_interface(v[key])
        ipaddress.ip_interface(lay["router"]["ip"])
    except (KeyError, TypeError, ValueError):
        raise ValueError(f"Bố trí đã lưu của {spec['code']} không đúng dạng") from None
    if len(set(names)) != len(names) or not all(NODE_RE.match(n) for n in names):
        raise ValueError(f"Bố trí đã lưu của {spec['code']} có tên thiết bị không hợp lệ")
    return lay


def node_names(lay):
    """Mọi thiết bị của chi nhánh: máy, switch, router."""
    return [h["name"] for h in lay["hosts"]] + [s["name"] for s in lay["switches"]] + [lay["router"]["name"]]


def hub_of(model):
    """Site trụ sở trong mô hình SD-WAN"""
    return model["sites"][model["hub"]]


def wan_nets(net, model):
    """Dải địa chỉ của từng loại WAN (đọc ở cổng WAN của router trụ sở): nhà mạng là switch -> "172.16.1.0/24"; nhà mạng là router -> {block, overlay, provider}."""
    hub = hub_of(model)
    node = net.get(hub["router"])
    out = {}
    for w, v in hub["wans"].items():
        if v.get("overlay_cidr"):
            out[w] = {"block": str(ipaddress.ip_interface(f"{v['ip']}/{router.UNDERLAY_BLOCK}").network),
                      "overlay": str(ipaddress.ip_interface(v["overlay_cidr"]).network), "provider": v["switch"]}
            continue
        intf = next((i for i in node.intfList() if i.name == v["dev"]), None)
        plen = getattr(intf, "prefixLen", None) or 24
        out[w] = str(ipaddress.ip_interface(f"{v['ip']}/{plen}").network)
    return out


def _used_addrs(net):
    """Mọi địa chỉ IP đang dùng trên mạng -> [(địa chỉ / dải, thiết bị)]"""
    out = []
    for node in list(net.hosts) + list(net.switches):
        for intf in node.intfList():
            ip = intf.IP() if hasattr(intf, "IP") else None
            if ip:
                out.append((ipaddress.ip_interface(f"{ip}/{getattr(intf, 'prefixLen', None) or 32}"), node.name))
    return out


def check_free(net, lay, model):
    """Tên, DPID, dải LAN, IP WAN của chi nhánh chưa ai dùng trong mạng đang chạy."""
    code = lay["code"]
    if code in model["sites"]:
        raise ValueError(f"Mạng đang chạy đã có chi nhánh {code}")
    clash = [n for n in node_names(lay) if n in net]
    if clash:
        raise ValueError(f"Tên thiết bị đã có trong mạng: {', '.join(clash[:5])}")
    dpids = {str(getattr(s, "dpid", "") or "").lower() for s in net.switches}
    dup = [s["name"] for s in lay["switches"] if s["dpid"].lower() in dpids]
    if dup:
        raise ValueError(f"DPID của {', '.join(dup)} trùng switch đang chạy")
    zone = ipaddress.ip_network(f"10.{lay['k']}.0.0/16")
    wan_ips = {ipaddress.ip_interface(v[key]).ip for v in lay["wans"].values() for key in ("ip", "peer_ip") if v.get(key)}
    for itf, owner in _used_addrs(net):
        if itf.ip in zone:
            raise ValueError(f"Dải {zone} đã có địa chỉ đang dùng ({itf.ip} trên {owner})")
        if itf.ip in wan_ips:
            raise ValueError(f"Địa chỉ WAN {itf.ip} đã dùng trên {owner}")
    overlays = {v.get("overlay") for s in model["sites"].values() for v in s["wans"].values()} - {None}
    for w, v in lay["wans"].items():
        if v.get("overlay") and str(ipaddress.ip_interface(v["overlay"]).ip) in overlays:
            raise ValueError(f"Địa chỉ overlay {v['overlay']} của đường {router.WAN_LABELS[w]} đã có site khác dùng")
        prov = v.get("provider")
        if prov and prov in net and f"{prov}-eth{lay['k']}" in net.get(prov).intfNames():
            raise ValueError(f"Router nhà mạng {prov} đã có cổng {prov}-eth{lay['k']}")
    return lay


def plan(net, model, spec, saved=None, reserved=()):
    """Bố trí chi nhánh trên mạng đang chạy: dùng bố trí đã lưu (dựng lại) hoặc xếp mới, rồi kiểm tra không trùng."""
    if saved:
        lay = check_layout(saved, spec)
    else:
        names = {n.name for n in list(net.hosts) + list(net.switches)}
        lay = layout(spec, wan_nets(net, model), next_host(names, reserved), names)
    return check_free(net, lay, model)


def _tc(p):
    """Thông số đường WAN -> tham số giới hạn băng thông / trễ / mất gói cho liên kết"""
    out = {"bw": p["bw"], "delay": f"{p['delay']:g}ms"}
    if p.get("jitter"):
        out["jitter"] = f"{p['jitter']:g}ms"
    if p.get("loss"):
        out["loss"] = float(p["loss"])
    return out


def _switch_cls(net, s, sdn):
    """Lớp switch: SDN nối ONOS khi mạng có controller ONOS; còn lại switch tự học (bật STP nếu mô hình có đường dự phòng)."""
    if s["sdn"] and sdn is not None:
        return {}
    if net.controllers:
        from mininet.node import OVSBridge

        return {"cls": mininet.stp_switch_cls(OVSBridge) if s["stp"] else OVSBridge}
    return {}


def build(net, lay, model, sdn=None):
    """Dựng thiết bị của chi nhánh vào mạng đang chạy (ẩn khỏi trạng thái tới khi xong) -> {thiết bị đã tạo}."""
    from mininet.link import TCLink

    made = []
    try:
        for s in lay["switches"]:
            extra = {"stp": True, **({"stp_priority": s["prio"]} if s.get("prio") else {})} if s["stp"] else {}
            node = net.addSwitch(s["name"], dpid=s["dpid"], **_switch_cls(net, s, sdn), **extra)
            node.building = True
            made.append(s["name"])
        r = lay["router"]
        rnode = net.addHost(r["name"], ip=r["ip"])
        rnode.building = True
        made.append(r["name"])
        hosts = []
        for h in lay["hosts"]:
            node = net.addHost(h["name"], ip=h["ip"], defaultRoute=f"via {h['gw']}", **({"mac": h["mac"]} if h.get("mac") else {}))
            node.building = True
            made.append(h["name"])
            hosts.append(node)
        for a, b in lay["links"]:
            net.addLink(net.get(a), net.get(b))
        for h, node in zip(lay["hosts"], hosts):
            net.addLink(node, net.get(h["switch"]))
        net.addLink(rnode, net.get(lay["root"]), port1=0)
        hub = hub_of(model)
        uplinks = []
        for w, v in sorted(lay["wans"].items(), key=lambda kv: kv[1]["port"]):
            wan_node = net.get(hub["wans"][w]["switch"])
            if v.get("peer_ip"):
                net.addLink(rnode, wan_node, port1=v["port"], port2=lay["k"], cls=TCLink, params1={"ip": v["ip"], "overlay": v["overlay"]},
                            params2={"ip": v["peer_ip"]}, **_tc(v))
                continue
            link = net.addLink(rnode, wan_node, port1=v["port"], cls=TCLink, params1={"ip": v["ip"]}, **_tc(v))
            uplinks.append((wan_node, link.intf2))
        for node in hosts + [rnode]:
            node.configDefault()
        for s in lay["switches"]:
            net.get(s["name"]).start(net.controllers)
        for wan_sw, intf in uplinks:
            mininet.attach_edge(wan_sw, intf)
    except Exception:
        teardown(net, lay)
        raise
    return made


def teardown(net, lay):
    """Gỡ mọi thiết bị của chi nhánh khỏi mạng đang chạy (thiết bị nào không có thì bỏ qua)."""
    for name in node_names(lay):
        if name in net:
            try:
                net.get(name).building = True
            except Exception:
                pass
    for name in node_names(lay):
        try:
            mininet.del_node(net, name)
        except Exception:
            pass


def reveal(net, lay):
    """Chi nhánh dựng xong: hiện thiết bị trong trạng thái mạng (sơ đồ, giám sát, intent)."""
    for name in node_names(lay):
        if name in net:
            net.get(name).building = False


def foreign_peers(net, lay):
    """Thiết bị ngoài chi nhánh đang nối vào switch / router của chi nhánh (trừ switch nhà mạng WAN): phải gỡ trước khi đóng chi nhánh."""
    mine = set(node_names(lay))
    out = set()
    for name in mine:
        if name not in net:
            continue
        for intf in net.get(name).intfList():
            peer = mininet._peer(intf)
            if peer is None or peer.name in mine or getattr(peer, "wan", None):
                continue
            out.add(peer.name)
    return sorted(out)


def sdn_devices(net, lay, sdn):
    """Mã ONOS của các switch chi nhánh nối controller."""
    if sdn is None:
        return []
    return [onos.device_id(s["dpid"]) for s in lay["switches"] if s["name"] in net and mininet.sdn_managed(net.get(s["name"]))]


def onos_names(net, lay):
    """Tên hiển thị trên ONOS của switch SDN và máy nối vào chúng: ({mã thiết bị: tên}, {MAC: tên})."""
    devices, hosts = {}, {}
    sdn_sw = {s["name"] for s in lay["switches"] if s["name"] in net and mininet.sdn_managed(net.get(s["name"]))}
    for s in lay["switches"]:
        if s["name"] in sdn_sw:
            devices[onos.device_id(s["dpid"])] = onos.display_name(s["name"], s["label"])
    for h in lay["hosts"]:
        if h["switch"] in sdn_sw and h["name"] in net:
            try:
                hosts[net.get(h["name"]).MAC()] = onos.display_name(h["name"], h["label"])
            except Exception:
                pass
    return devices, hosts


def labels(lay):
    """Tên hiển thị của từng thiết bị chi nhánh cho sơ đồ."""
    out = {lay["router"]["name"]: lay["router"]["label"]}
    out.update({s["name"]: s["label"] for s in lay["switches"]})
    out.update({h["name"]: h["label"] for h in lay["hosts"]})
    return out


def describe(net, lay):
    """Bố trí kèm MAC thật của các máy (để dựng lại đúng như cũ sau khi mạng dựng lại)."""
    hosts = []
    for h in lay["hosts"]:
        mac = h.get("mac")
        if h["name"] in net:
            try:
                mac = net.get(h["name"]).MAC() or mac
            except Exception:
                pass
        hosts.append({**h, "mac": mac})
    return {**lay, "hosts": hosts}


def route_summary(model, code):
    """Số tuyến sẽ thêm (hoặc gỡ) trên router các site khác khi mở (đóng) chi nhánh: {router: số tuyến}."""
    return {name: len(cmds) for name, cmds in router.routes_to(model, code).items()}


def preview_model(model, lay):
    """Mô hình SD-WAN giả định có thêm chi nhánh (chỉ để đếm tuyến xem trước, không đổi mô hình thật)."""
    sites = dict(model["sites"])
    sites[lay["code"]] = {"router": lay["router"]["name"], "hub": False, "lan": lay["lan"], "gw": lay["gw"],
                          "lan_dev": f"{lay['router']['name']}-eth0", "nets": [lay["lan"]],
                          "wans": {w: router.wan_entry(w, f"{lay['router']['name']}-eth{v['port']}", v["ip"].split("/")[0],
                                                       hub_of(model)["wans"][w]["switch"],
                                                       v["peer_ip"].split("/")[0] if v.get("peer_ip") else None, v.get("overlay"), v["bw"])
                                   for w, v in lay["wans"].items()}}
    return {**model, "sites": sites}
