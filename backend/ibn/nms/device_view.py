import re
import shlex
import sys
import time
import traceback

from ..adapters import agent, firewall, gateway, mininet, ovs, router
from ..errors import IBNError
from ..ssot.network_model import check_key, network_label, network_title, read_live_state, running_network
from . import ipam

CACHE_SECONDS = 10
_cache = {}

GROUPS = ("physical", "bond", "vlan", "tunnel", "bridge", "loopback", "internal", "other")
GROUP_LABELS = {"physical": "Cổng vật lý", "bond": "Gộp kênh", "vlan": "Cổng con VLAN (802.1Q)", "tunnel": "Đường hầm",
                "bridge": "Bridge", "loopback": "Loopback", "internal": "Cổng nội bộ", "other": "Khác"}
SERVICE_HINTS = {"DNS": "Máy chủ tên miền nội bộ (dnsmasq)", "DHCP": "Cấp địa chỉ IP (máy chủ DHCP hoặc relay, dnsmasq)"}
_ETH = re.compile(r"eth(\d+)$")


def _kv(tokens, keys):
    """Các cặp "khóa giá trị" trong một dòng lệnh đã tách từ (ip route / ip rule)."""
    out = {}
    for i, t in enumerate(tokens[:-1]):
        if t in keys and t not in out:
            out[t] = tokens[i + 1]
    return out


def table_label(table):
    """Tên bảng định tuyến kèm đường WAN nếu là bảng SD-WAN (một đường, hoặc nhóm chia tải như bảng 113 = MPLS + Internet)"""
    t = str(table or "main")
    wan = router.wan_of_table(t)
    if not wan:
        return t
    names = [router.WAN_LABELS.get(w, w) for w in router.path_members(wan)]
    return f"{t} ({names[0]})" if len(names) == 1 else f"{t} (chia tải {' + '.join(names)})"


def parse_route(text):
    """Một dòng "route ..." (đã bỏ chữ route) -> {dest, via, dev, table, proto, scope, src, metric, kind, nexthops}."""
    tok = text.split()
    kind = "unicast"
    if tok and tok[0] in ("blackhole", "prohibit", "throw", "unreachable", "multicast"):
        kind, tok = tok[0], tok[1:]
    dest = tok[0] if tok else ""
    head, hops = tok, []
    if "nexthop" in tok:
        i = tok.index("nexthop")
        head = tok[:i]
        for part in " ".join(tok[i:]).split("nexthop")[1:]:
            kv = _kv(part.split(), ("via", "dev", "weight"))
            hops.append({"via": kv.get("via"), "dev": kv.get("dev"), "weight": kv.get("weight")})
    kv = _kv(head[1:], ("via", "dev", "table", "proto", "scope", "src", "metric"))
    table = kv.get("table", "main")
    return {"dest": dest, "via": kv.get("via"), "dev": kv.get("dev"), "table": table, "table_label": table_label(table),
            "proto": kv.get("proto"), "scope": kv.get("scope"), "src": kv.get("src"),
            "metric": int(kv["metric"]) if kv.get("metric", "").isdigit() else None, "kind": kind, "nexthops": hops}


def parse_rule(text):
    """Một dòng "rule <pref>: <điều kiện> lookup <bảng>" -> {pref, selector, table, table_label, intent}."""
    m = re.match(r"^(\d+):\s*(.*?)\s*(?:lookup\s+(\S+))?\s*$", text.strip())
    if not m:
        return None
    pref, table = int(m.group(1)), m.group(3)
    intent = None
    if pref in router.MANAGED:
        intent = pref - (router.APP_PREF if pref < router.ALL_PREF else router.ALL_PREF)
    return {"pref": pref, "selector": m.group(2), "table": table, "table_label": table_label(table) if table else None,
            "intent": intent}


_IPT_OPTS = {"-s": "src", "--source": "src", "-d": "dst", "--destination": "dst", "-p": "proto", "--protocol": "proto",
             "-i": "in", "--in-interface": "in", "-o": "out", "--out-interface": "out", "--dport": "dport",
             "--dports": "dport", "--sport": "sport", "--sports": "sport", "--comment": "comment", "--ctstate": "state",
             "--state": "state", "-j": "action", "--jump": "action", "--to-source": "to", "--to-destination": "to",
             "--to-ports": "to", "--to": "to", "--set-mark": "mark", "--set-xmark": "mark", "--mark": "match_mark",
             "--set-dscp-class": "dscp", "--set-dscp": "dscp"}


def parse_iptables_rule(table, text):
    """Một luật "-A CHUỖI ..." của iptables-save"""
    try:
        tok = shlex.split(text)
    except ValueError:
        tok = text.split()
    row = {"table": table or "filter", "chain": tok[1] if len(tok) > 1 else "", "intent": None, "raw": text}
    extra, i = [], 2
    while i < len(tok):
        t, nxt = tok[i], tok[i + 1] if i + 1 < len(tok) else None
        neg = t == "!"
        if neg and nxt:
            t, nxt, i = nxt, tok[i + 2] if i + 2 < len(tok) else None, i + 1
        if t == "-m" and nxt:
            i += 2
            continue
        key = _IPT_OPTS.get(t)
        if key and nxt is not None:
            row[key] = ("!" if neg else "") + nxt
            i += 2
            continue
        extra.append(("! " if neg else "") + t)
        i += 1
    tag = row.get("comment") or ""
    if tag.startswith(gateway.ACL_TAG) and tag[len(gateway.ACL_TAG):].isdigit():
        row["intent"] = int(tag[len(gateway.ACL_TAG):])
    if tag.startswith(firewall.TAG) and tag[len(firewall.TAG):].isdigit():
        row["policy"] = int(tag[len(firewall.TAG):])
    row["extra"] = " ".join(extra)
    return row


def parse_node_config(text):
    """Văn bản cấu hình host / router (inventory.render_node) -> các bảng."""
    out = {"addrs": [], "forwarding": None, "routes": [], "rules": [], "iptables": [], "chains": [], "vxlan": [],
           "bridge_vlan": [], "services": []}
    table = None
    for line in (text or "").splitlines():
        if line.startswith("interface "):
            p = line.split()
            if len(p) >= 4:
                out["addrs"].append({"iface": p[1], "cidr": p[3]})
        elif line.startswith("sysctl net.ipv4.ip_forward="):
            out["forwarding"] = line.rsplit("=", 1)[1].strip() == "1"
        elif line.startswith("route "):
            out["routes"].append(parse_route(line[6:]))
        elif line.startswith("rule "):
            r = parse_rule(line[5:])
            if r:
                out["rules"].append(r)
        elif line.startswith("iptables "):
            body = line[9:].strip()
            if body.startswith("*"):
                table = body[1:]
            elif body.startswith(":"):
                p = body[1:].split()
                if len(p) >= 2:
                    out["chains"].append({"table": table or "filter", "chain": p[0], "policy": None if p[1] == "-" else p[1]})
            elif body.startswith("-A "):
                out["iptables"].append(parse_iptables_rule(table, body))
        elif line.startswith("vxlan "):
            p = line.split()
            kv = _kv(p[2:], ("id", "local", "remote", "dev", "dstport"))
            out["vxlan"].append({"name": p[1], "vni": int(kv["id"]) if kv.get("id", "").isdigit() else None,
                                 "local": kv.get("local"), "remote": kv.get("remote"), "dev": kv.get("dev"),
                                 "dstport": kv.get("dstport"), "learning": "nolearning" not in p})
        elif line.startswith("bridge-vlan "):
            p = line.split()
            if len(p) >= 3:
                out["bridge_vlan"].append({"port": p[1], "vlan": " ".join(p[2:])})
        elif line.startswith("service "):
            p = line.split()
            if len(p) >= 4:
                addr, _, port = p[2].rpartition(":")
                out["services"].append({"service": p[3], "proto": p[1], "addr": addr, "port": int(port) if port.isdigit() else None,
                                        "hint": SERVICE_HINTS.get(p[3])})
    return out


_QOS = re.compile(r"\bqos=(\S+(?:\s+(?!type=|policing=|options\()\S+)*)")


def parse_switch_config(text):
    """Văn bản cấu hình switch OVS (inventory.render_switch) -> {bridge, ports, flows}."""
    out = {"bridge": {}, "ports": {}, "flows": []}
    for line in (text or "").splitlines():
        if line.startswith("bridge "):
            p = line.split()
            kv = dict(x.split("=", 1) for x in p[2:] if "=" in x)
            out["bridge"] = {"name": p[1], "fail_mode": kv.get("fail_mode"), "stp": "true" in (kv.get("stp_enable"), kv.get("rstp_enable")),
                             "stp_proto": "RSTP" if kv.get("rstp_enable") == "true" else "STP" if kv.get("stp_enable") == "true" else None,
                             "protocols": kv.get("protocols"), "igmp_snooping": kv.get("mcast_snooping") == "true",
                             "netflow": None}
        elif line.startswith(" netflow "):
            kv = dict(x.split("=", 1) for x in line.split()[1:] if "=" in x)
            out["bridge"]["netflow"] = {"targets": kv.get("targets"), "active_timeout": kv.get("active_timeout"),
                                        "engine_id": kv.get("engine_id")}
        elif line.startswith("port "):
            name = line.split()[1]
            g = lambda rx: (re.search(rx, line) or [None, None])[1]  # noqa: E731
            tag, trunks = g(r"\btag=(\d+)"), g(r"\btrunks=([\d,]+)")
            q = _QOS.search(line)
            bond = g(r"\bbond=(\S+)")
            out["ports"][name] = {"bond": bond.split(",") if bond else [], "lacp": g(r"\blacp=(\S+)"),
                                  "bond_mode": g(r"\bbond_mode=(\S+)"), "tag": int(tag) if tag else None,
                                  "trunks": [int(x) for x in trunks.split(",") if x] if trunks else [],
                                  "vlan_mode": g(r"\bvlan_mode=(\S+)"), "type": g(r"\btype=(\S+)"),
                                  "options": g(r"\boptions\(([^)]*)\)"), "policing": g(r"\bpolicing=(\S+)"),
                                  "qos": q.group(1) if q else None}
        elif line.startswith("flow "):
            out["flows"].append(parse_flow(line[5:]))
    return out


def parse_flow(text):
    """Một flow đã bỏ bộ đếm -> {intent, table, priority, match, actions}."""
    match, _, actions = text.partition("actions=")
    fields, rest = {}, []
    for part in match.strip(", ").split(","):
        k, eq, v = part.partition("=")
        if eq and k in ("cookie", "table", "priority"):
            fields[k] = v
        elif part:
            rest.append(part)
    intent = None
    try:
        intent = ovs.intent_of(int(fields.get("cookie", "0"), 16))
    except ValueError:
        pass
    return {"intent": intent, "table": int(fields["table"]) if fields.get("table", "").isdigit() else 0,
            "priority": int(fields["priority"]) if fields.get("priority", "").isdigit() else None,
            "match": ",".join(rest) or "(mọi gói)", "actions": actions.strip() or "drop"}


def _port_no(name):
    """Số thứ tự cổng từ tên (eth3 -> 3)"""
    m = _ETH.search(name or "")
    return int(m.group(1)) if m else None


def _sort_key(i):
    """Khóa sắp xếp cổng theo nhóm rồi số"""
    n = _port_no(i["name"])
    return (GROUPS.index(i["group"]), n if n is not None else 10_000, i["name"])


def build_view(device, kind, label, cfg_text, addr, live):
    """Màn hình một thiết bị."""
    live = live or {}
    nodes = {n["id"]: n for n in live.get("nodes", [])}
    live_links = [l for l in live.get("links", []) if l.get("kind") != "control"]
    addr = addr or {}
    anodes = {n["name"]: n for n in addr.get("nodes", [])}
    me = anodes.get(device) or {}
    is_switch = kind == "switch"
    zones = (nodes.get(device) or {}).get("zones") or ()
    zone_of = {z["dev"]: z.get("label") or z["zone"] for z in zones if z.get("dev") and not z.get("routed")}
    zone_at = {z["switch"]: z.get("label") or z["zone"] for z in zones if z.get("switch")}
    spare = {z["standby"] for z in zones if z.get("standby")}
    sw = parse_switch_config(cfg_text) if is_switch and cfg_text else {"bridge": {}, "ports": {}, "flows": []}
    nc = parse_node_config(cfg_text) if not is_switch and cfg_text else parse_node_config("")

    owner = {}
    for n in addr.get("nodes", []):
        for i in n.get("ifaces", []):
            if i.get("mac") and not i.get("bond"):
                owner[i["mac"]] = {"device": n["name"], "iface": i["iface"], "ips": [c.split("/")[0] for c in i.get("ips", [])]}
    for mac, port in (addr.get("switch_macs") or {}).items():
        owner.setdefault(mac, {"device": port.rsplit("-", 1)[0], "iface": port, "ips": []})

    wires = []
    if addr.get("links"):
        for i1, n1, i2, n2 in addr["links"]:
            if n1 == device:
                wires.append((i1, n2, i2))
            elif n2 == device:
                wires.append((i2, n1, i1))
    else:
        mine_links = [l for l in live_links if device in (l["source"], l["target"])]
        own = sorted({a["iface"] for a in nc["addrs"] if a["iface"] != "lo" and "." not in a["iface"]})
        for l in mine_links:
            peer = l["target"] if l["source"] == device else l["source"]
            iface = l.get("iface")
            if is_switch and iface:
                mine = iface
            elif len(mine_links) == 1 and len(own) == 1:
                mine = own[0]
            else:
                mine = f"{device}→{peer}"
            wires.append((mine, peer, iface if not is_switch else None))

    by_iface = {l["iface"]: l for l in live_links if l.get("iface")}
    ifs = {i["iface"]: i for i in me.get("ifaces", [])}
    bond_of = {n: i["bond"] for n, i in ifs.items() if i.get("bond")}
    ips_of = {}
    for a in nc["addrs"]:
        ips_of.setdefault(a["iface"], []).append(a["cidr"])
    mac_of_port = {port: mac for mac, port in (addr.get("switch_macs") or {}).items()}
    vxlan = {v["name"]: v for v in nc["vxlan"]}
    member_of = {m: n for n, info in sw["ports"].items() for m in info.get("bond") or []}
    bvlan = {}
    for b in nc["bridge_vlan"]:
        bvlan.setdefault(b["port"], []).append(b["vlan"])

    def vlan_mode(p, peer_type):
        """Chế độ VLAN của cổng (access / trunk)"""
        if not p:
            return None
        if p.get("tag") is not None:
            return f"access VLAN {p['tag']}"
        if p.get("trunks"):
            tagged = [str(t) for t in p["trunks"] if t]
            return "trunk " + (f"VLAN {','.join(tagged)}" if tagged else "") + (
                (" + không gắn tag" if tagged else "chỉ khung không gắn tag") if 0 in p["trunks"] else "")
        return "access (VLAN mặc định)" if peer_type == "host" else "trunk (mọi VLAN)"

    out, seen = [], set()
    for mine, peer, peer_if in wires:
        seen.add(mine)
        ln = by_iface.get(mine) if is_switch else by_iface.get(peer_if)
        if ln is None and not is_switch:
            ln = next((l for l in live_links if {l["source"], l["target"]} == {device, peer} and not l.get("iface")), None)
        st = (ifs.get(mine) or {}).get("state")
        if ln is not None:
            up = ln.get("up") is not False
        else:
            up = None if st is None else st.upper() in ("UP", "UNKNOWN")
        rx, tx = (ln or {}).get("rx_mbps"), (ln or {}).get("tx_mbps")
        if not is_switch:
            rx, tx = tx, rx
        p = sw["ports"].get(mine) or sw["ports"].get(member_of.get(mine))
        pn = nodes.get(peer) or {}
        if is_switch:
            mode = vlan_mode(p, pn.get("type"))
            if mine in member_of:
                mode = f"LACP {member_of[mine]}" + (f" · {mode}" if mode else "")
        elif mine in bond_of:
            mode = f"Thành viên {bond_of[mine]} ({'dự phòng' if peer in spare else 'chính'})"
        elif peer in spare:
            mode = "LAN (dây dự phòng)"
        elif zone_of.get(mine) or zone_at.get(peer):
            mode = f"Vùng {zone_of.get(mine) or zone_at.get(peer)}"
        elif pn.get("wan"):
            mode = f"WAN {router.WAN_LABELS.get(pn['wan'], pn['wan'].upper())}"
        elif kind == "router" and pn.get("type") == "switch":
            mode = "LAN"
        else:
            mode = None
        out.append({"name": mine, "group": "physical", "port": _port_no(mine), "peer": peer, "peer_iface": peer_if,
                    "peer_label": pn.get("label") if pn.get("label") not in (None, peer) else None, "peer_type": pn.get("type"),
                    "up": up, "state": st, "mac": (ifs.get(mine) or {}).get("mac") or mac_of_port.get(mine),
                    "ips": (ifs.get(mine) or {}).get("ips") or ips_of.get(mine, []), "mode": mode,
                    "vlan": p.get("tag") if p else None, "trunks": p.get("trunks") if p else [],
                    "qos": p.get("qos") if p else None, "policing": p.get("policing") if p else None,
                    "mbps": (ln or {}).get("mbps"), "rx_mbps": rx, "tx_mbps": tx, "capacity": (ln or {}).get("capacity"),
                    "errs": (ln or {}).get("errs"), "drops": (ln or {}).get("drops"), "members": [],
                    "bridge_vlan": bvlan.get(mine, [])})

    rest = set(ifs) | set(ips_of) | set(vxlan) | set(bvlan)
    if is_switch:
        rest |= set(sw["ports"])
    bridges = sorted(n for n in rest - seen if n.startswith("br"))
    for name in sorted(rest - seen):
        i, p = ifs.get(name) or {}, sw["ports"].get(name) or {}
        parent, vlan, members, extra = None, None, [], {}
        if name in vxlan or (p.get("type") in ("vxlan", "gre", "geneve", "stt")):
            group = "tunnel"
            v = vxlan.get(name) or {}
            extra = {"vni": v.get("vni"), "local": v.get("local"), "remote": v.get("remote"), "parent": v.get("dev"),
                     "tunnel_type": "VXLAN" if name in vxlan else (p.get("type") or "").upper(), "options": p.get("options")}
            parent = v.get("dev")
        elif is_switch and p.get("bond"):
            group, members = "bond", list(p["bond"])
            extra = {"lacp": p.get("lacp"), "bond_mode": p.get("bond_mode")}
        elif name in bond_of.values():
            group, members = "bond", sorted(m for m, b in bond_of.items() if b == name)
            extra = {"bond_mode": "active-backup", "mode": f"Vùng {zone_of[name]}" if name in zone_of else "LAN"}
        elif "." in name and name.rsplit(".", 1)[1].isdigit():
            group, parent, vlan = "vlan", name.rsplit(".", 1)[0], int(name.rsplit(".", 1)[1])
        elif name == "lo":
            group = "loopback"
        elif is_switch and (p.get("type") == "internal" or name == device):
            group = "internal"
        elif name in bridges:
            group = "bridge"
            members = sorted(b for b in bvlan if b != name) if len(bridges) == 1 else []
        else:
            group = "other"
        st = i.get("state")
        out.append({"name": name, "group": group, "port": None, "peer": None, "peer_iface": None, "peer_label": None,
                    "peer_type": None, "up": None if not st else st.upper() in ("UP", "UNKNOWN"), "state": st,
                    "mac": i.get("mac") or mac_of_port.get(name), "ips": i.get("ips") or ips_of.get(name, []),
                    "mode": vlan_mode(p, None) if is_switch and group != "internal" else (f"VLAN {vlan}" if vlan else None),
                    "vlan": vlan if vlan is not None else p.get("tag"), "trunks": p.get("trunks") or [],
                    "qos": p.get("qos"), "policing": p.get("policing"), "parent": parent, "members": members,
                    "bridge_vlan": bvlan.get(name, []), **extra})
    out.sort(key=_sort_key)

    def with_owner(mac):
        """Thiết bị sở hữu MAC (tên, cổng, IP)"""
        o = owner.get(mac)
        return {"owner": o["device"], "owner_iface": o["iface"], "owner_ips": o["ips"]} if o else {"owner": None}

    mac_table = [{**e, **with_owner(e["mac"])} for e in (addr.get("fdb") or {}).get(device, [])] if is_switch else []
    arp = [{**e, **with_owner(e["mac"])} for e in me.get("neigh", [])]
    ipt = nc["iptables"]
    node = nodes.get(device) or {}
    return {
        "device": device, "kind": kind, "label": label or (node.get("label") if node.get("label") != device else None),
        "type": node.get("type") or kind, "site": node.get("site"), "wan": node.get("wan"), "fabric": node.get("fabric"),
        "groups": GROUP_LABELS,
        "interfaces": out,
        "ports_up": sum(1 for i in out if i["group"] == "physical" and i["up"]),
        "ports_total": sum(1 for i in out if i["group"] == "physical"),
        "bridge": sw["bridge"],
        "flows": sorted(sw["flows"], key=lambda f: (f["table"], -(f["priority"] or 0))),
        "forwarding": nc["forwarding"],
        "routes": sorted(nc["routes"], key=lambda r: (r["table"] != "main", r["table"], r["dest"] != "default", r["dest"])),
        "rules": sorted(nc["rules"], key=lambda r: r["pref"]),
        "firewall": [r for r in ipt if r["table"] != "nat"],
        "nat": [r for r in ipt if r["table"] == "nat"],
        "chains": [c for c in nc["chains"] if c["policy"]],
        "vxlan": nc["vxlan"],
        "services": nc["services"],
        "mac_table": sorted(mac_table, key=lambda e: (_port_no(e["port"]) or 0, e["vlan"], e["mac"])),
        "arp": sorted(arp, key=lambda e: tuple(int(x) for x in e["ip"].split("."))),
        "config": cfg_text,
    }


def _config(st, device, fresh=False):
    """Mục của thiết bị trong config_dump (giữ CACHE_SECONDS giây)."""
    if "config_dump" not in (st.get("ops") or []):
        raise IBNError(503, "Dịch vụ netlab-agent đang chạy code cũ (chưa có lệnh config_dump): chạy "
                            "sudo systemctl restart netlab-agent trong máy ảo.")
    ck, now = (st.get("run_id"), device), time.time()
    hit = _cache.get(ck)
    if hit and not fresh and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    res = agent.call_agent({"op": "config_dump", "devices": [device]}, timeout=120)
    dev = next((d for d in res.get("devices", []) if d.get("name") == device), None)
    if len(_cache) > 64:
        _cache.clear()
    _cache[ck] = (now, dev)
    return dev


def zone_policy(live, device, interfaces, counters=None):
    """Chính sách tường lửa vùng của router device (firewall.policy_view) từ trạng thái mạng; None nếu router không khai báo vùng."""
    nodes = live.get("nodes", [])
    node = next((n for n in nodes if n.get("id") == device), None) or {}
    if not node.get("zones"):
        return None
    owners = {n["ip"]: n["id"] for n in nodes if n.get("type") == "host" and n.get("ip")}
    if node.get("l3core"):
        site = {"router": device, "zones": node["zones"], "vips": [], "wans": []}
        return firewall.policy_view(site, False, counters, owners, {}, local=True)
    model = mininet.sdwan_from_graph(nodes, [l for l in live.get("links", []) if l.get("kind") != "control"]) or {}
    site = next((s for s in (model.get("sites") or {}).values() if s["router"] == device), None)
    wan_of = {n["id"]: n["wan"] for n in nodes if n.get("wan")}
    wan_ips = {wan_of[i["peer"]]: i["ips"][0].split("/")[0] for i in interfaces
               if i.get("group") == "physical" and i.get("peer") in wan_of and i.get("ips")}
    if not site and node.get("ha") == "backup":
        master = next((s for s in (model.get("sites") or {}).values() if s.get("backup") == device), None)
        site = master and {**master, "router": device, "zones": node["zones"], "vips": [], "wans": sorted(wan_ips)}
    if not site:
        return None
    return firewall.policy_view(site, bool(model.get("internet")), counters, owners, wan_ips, trust=model.get("trust"))


def _fw_counters(st, device):
    """Bộ đếm theo chính sách của tường lửa vùng trên router (lệnh fw_counters của netlab-agent, chỉ đọc)."""
    if "fw_counters" not in (st.get("ops") or []):
        raise IBNError(503, "netlab-agent đang chạy code cũ (chưa có lệnh fw_counters): chạy "
                            "sudo systemctl restart netlab-agent trong máy ảo.")
    return agent.call_agent({"op": "fw_counters", "device": device}, timeout=30)


def _ha_status(device):
    """Trạng thái cặp router biên chứa device (VRRP, OSPF) đọc từ netlab-agent; None nếu device không thuộc cặp nào."""
    data = agent.call_agent({"op": "ha_status"}, timeout=20)
    info = (data.get("info") or {}).get("sites") or {}
    cores = (data.get("info") or {}).get("cores") or {}
    for s in data.get("sites") or ():
        if any(r["router"] == device for r in s["routers"]):
            mode = cores.get(s.get("code")) if s.get("kind") == "l3core" else info.get(s["site"])
            return {**s, "mode": mode or {}, "errors": (data.get("info") or {}).get("errors") or []}
    return None


def _broken(device, part, err):
    """Một phần màn hình thiết bị lỗi khi dựng: ghi traceback vào nhật ký backend, trả câu ghi chú thay vì lỗi 500 cho cả trang"""
    print(f"[device_view] {device}: lỗi khi dựng {part}", file=sys.stderr)
    traceback.print_exc()
    return f"Không hiển thị được {part} ({type(err).__name__}: {err}); xem nhật ký netlab-backend."


def view(key, device, fresh=False):
    """Màn hình một thiết bị của mạng đang chạy (đọc thật)."""
    key = check_key(key)
    st, run_key, why = running_network()
    if key != run_key:
        raise IBNError(400, why if run_key is None and why else
                       f"{network_title(key, True)} chưa chạy: cấu hình thiết bị chỉ đọc được khi mạng đang chạy.")
    live = read_live_state() or {}
    node = next((n for n in live.get("nodes", []) if n.get("id") == device), None)
    if node is None:
        raise IBNError(404, f"Không có thiết bị {device} trong mạng đang chạy.")
    if node.get("type") == "controller":
        raise IBNError(400, "Controller không có cổng / định tuyến để xem ở đây: xem tab Controller & flow.")
    notes, dev, addr = [], None, None
    try:
        dev = _config(st, device, fresh)
        if dev is None:
            notes.append("netlab-agent không trả về cấu hình của thiết bị này.")
    except IBNError as e:
        notes.append(f"Chưa đọc được cấu hình đang chạy: {e.detail}")
    try:
        addr = ipam._addr_dump(st, key, fresh)
    except IBNError as e:
        notes.append(f"Chưa đọc được MAC / trạng thái cổng / bảng ARP: {e.detail}")
    kind = (dev or {}).get("kind") or ("switch" if node.get("type") == "switch" else "router" if node.get("type") == "router" else "host")
    try:
        out = build_view(device, kind, (dev or {}).get("label"), (dev or {}).get("config"), addr, live)
    except Exception as e:
        notes.append(_broken(device, "cấu hình đang chạy (định tuyến, cổng, luật)", e))
        out = build_view(device, kind, (dev or {}).get("label"), None, addr, live)
    if node.get("zones"):
        counters = None
        try:
            counters = _fw_counters(st, device)
        except IBNError as e:
            notes.append(f"Chưa đọc được bộ đếm tường lửa: {e.detail}")
        try:
            out["zone_policy"] = zone_policy(live, device, out["interfaces"], counters)
        except Exception as e:
            notes.append(_broken(device, "chính sách tường lửa vùng", e))
    if node.get("ha") or node.get("l3core"):
        try:
            out["ha"] = _ha_status(device)
        except IBNError as e:
            notes.append(f"Chưa đọc được trạng thái VRRP / OSPF: {e.detail}")
        except Exception as e:
            notes.append(_broken(device, "trạng thái VRRP / OSPF", e))
    out.update(network=key, network_label=network_label(key), time=time.time(), notes=notes,
               live_at=live.get("updated_at"))
    return out
