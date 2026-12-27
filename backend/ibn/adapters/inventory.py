import json
import re

from . import services

SEP = "@@netadmin@@"
_STATS = re.compile(r"\b(duration|n_packets|n_bytes|idle_age|hard_age)=[^,\s]+,?\s*")
_MAC = re.compile(r"^[0-9a-f]{2}(:[0-9a-f]{2}){5}$")

NODE_CONFIG = (f"ip -4 -o addr show; echo {SEP}; ip -4 route show table all; echo {SEP}; ip -4 rule show; echo {SEP}; "
               f"iptables-save 2>/dev/null; echo {SEP}; sysctl -n net.ipv4.ip_forward 2>/dev/null; echo {SEP}; "
               f"ip -d -o link show type vxlan 2>/dev/null; echo {SEP}; bridge vlan show 2>/dev/null; echo {SEP}; "
               f"ss -H -lntu 2>/dev/null")
NODE_ADDR = f"ip -o link show; echo {SEP}; ip -4 -o addr show; echo {SEP}; ip -4 neigh show"


def _val(v):
    """Giá trị OVSDB JSON (uuid / set / map) -> kiểu Python"""
    if isinstance(v, list) and len(v) == 2 and v[0] in ("uuid", "named-uuid"):
        return v[1]
    if isinstance(v, list) and len(v) == 2 and v[0] == "set":
        return [_val(x) for x in v[1]]
    if isinstance(v, list) and len(v) == 2 and v[0] == "map":
        return {str(_val(k)): _val(x) for k, x in v[1]}
    return v


def _as_list(v):
    """Ép giá trị thành danh sách"""
    return v if isinstance(v, list) else ([] if v in (None, "") else [v])


def ovsdb_rows(text):
    """Kết quả `ovs-vsctl --format=json list <bảng>` -> [dict] (uuid, set, map đã đổi sang kiểu Python)."""
    try:
        doc = json.loads(text or "{}")
    except ValueError:
        return []
    heads = doc.get("headings", [])
    return [dict(zip(heads, [_val(x) for x in row])) for row in doc.get("data", [])]


def normalize_flows(text):
    """Bảng flow của `ovs-ofctl dump-flows` -> các dòng không bộ đếm, sắp xếp."""
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line.startswith("cookie=") and " actions=" not in line:
            continue
        if line.startswith(("NXST_FLOW", "OFPST_FLOW")):
            continue
        out.append(_STATS.sub("", line).replace(", ", ",").strip(", "))
    return sorted(out)


def _fmt_map(m):
    """Map -> chuỗi k=v sắp theo khóa"""
    return ",".join(f"{k}={v}" for k, v in sorted((m or {}).items())) if m else ""


def render_switch(bridge, ports, ifaces, qos, queues, flows):
    """Cấu hình một switch OVS dạng văn bản: bridge, từng cổng (VLAN, trunk, QoS, policing), flow."""
    lines = [f"! switch {bridge['name']} (Open vSwitch)",
             f"bridge {bridge['name']} fail_mode={bridge.get('fail_mode') or 'standalone'} "
             f"stp_enable={str(bridge.get('stp_enable')).lower()} rstp_enable={str(bridge.get('rstp_enable')).lower()} protocols={','.join(_as_list(bridge.get('protocols'))) or 'default'}"
             + (" mcast_snooping=true" if bridge.get("mcast_snooping_enable") is True else "")]
    oc = {k: v for k, v in (bridge.get("other_config") or {}).items() if k not in ("hwaddr",)}
    if oc:
        lines.append(f" other_config {_fmt_map(oc)}")
    nf = bridge.get("netflow_row")
    if nf:
        lines.append(f" netflow targets={','.join(str(t) for t in _as_list(nf.get('targets')))} "
                     f"active_timeout={nf.get('active_timeout')} engine_id={nf.get('engine_id')}")
    for pid in sorted(_as_list(bridge.get("ports")), key=lambda u: (ports.get(u) or {}).get("name", "")):
        p = ports.get(pid)
        if not p:
            continue
        parts = [f"port {p['name']}"]
        tag = p.get("tag")
        if isinstance(tag, int):
            parts.append(f"tag={tag}")
        trunks = _as_list(p.get("trunks"))
        if trunks:
            parts.append("trunks=" + ",".join(str(t) for t in sorted(trunks)))
        if isinstance(p.get("vlan_mode"), str) and p["vlan_mode"]:
            parts.append(f"vlan_mode={p['vlan_mode']}")
        if p.get("members"):
            parts.append(f"bond={','.join(p['members'])} lacp={p.get('lacp') or 'off'} bond_mode={p.get('bond_mode') or 'active-backup'}")
        q = qos.get(p.get("qos")) if isinstance(p.get("qos"), str) else None
        if q:
            qd = [f"qos={q.get('type')}"]
            if q.get("other_config"):
                qd.append(_fmt_map(q["other_config"]))
            for num, qid in sorted((q.get("queues") or {}).items(), key=lambda kv: int(kv[0]) if str(kv[0]).isdigit() else 0):
                qq = queues.get(qid) or {}
                qd.append(f"queue{num}({_fmt_map(qq.get('other_config'))})")
            parts.append(" ".join(qd))
        i = ifaces.get(p["name"]) or {}
        if i.get("type") not in (None, "", "system"):
            parts.append(f"type={i['type']}")
            if i.get("options"):
                parts.append(f"options({_fmt_map(i['options'])})")
        if i.get("ingress_policing_rate"):
            parts.append(f"policing={i['ingress_policing_rate']}kbps/burst={i.get('ingress_policing_burst') or 0}")
        lines.append(" ".join(x for x in parts if x))
    for f in flows:
        lines.append(f"flow {f}")
    return "\n".join(lines) + "\n"


def ovs_tables(exec_fn):
    """Đọc một lần các bảng OVSDB của mọi switch"""
    def rows(table, cols):
        """Đọc một bảng OVSDB với các cột chỉ định"""
        code, out = exec_fn(["ovs-vsctl", "--format=json", f"--columns={cols}", "list", table])
        return ovsdb_rows(out) if code == 0 else []
    bridges = {r["name"]: r for r in rows("Bridge", "_uuid,name,ports,stp_enable,rstp_enable,fail_mode,protocols,other_config,"
                                                    "mcast_snooping_enable,netflow")}
    ports = {r["_uuid"]: r for r in rows("Port", "_uuid,name,tag,trunks,vlan_mode,qos,interfaces,bond_mode,lacp")}
    iface_rows = rows("Interface", "_uuid,name,type,options,ingress_policing_rate,ingress_policing_burst,ofport,mac_in_use")
    ifaces = {r["name"]: r for r in iface_rows}
    qos = {r["_uuid"]: r for r in rows("QoS", "_uuid,type,other_config,queues")}
    queues = {r["_uuid"]: r for r in rows("Queue", "_uuid,other_config")}
    netflows = {r["_uuid"]: r for r in rows("NetFlow", "_uuid,targets,active_timeout,engine_id")}
    names = {r.get("_uuid"): r.get("name") for r in iface_rows}
    for p in ports.values():
        members = sorted(names.get(u) or "" for u in _as_list(p.get("interfaces")))
        p["members"] = members if len(members) > 1 else []
    for b in bridges.values():
        nf = _as_list(b.get("netflow"))
        b["netflow_row"] = netflows.get(nf[0]) if nf else None
    return bridges, ports, ifaces, qos, queues


def switch_configs(switch_names, exec_fn):
    """{switch: văn bản cấu hình} của các switch OVS đang chạy."""
    bridges, ports, ifaces, qos, queues = ovs_tables(exec_fn)
    out = {}
    for sw in switch_names:
        br = bridges.get(sw)
        if not br:
            continue
        code, text = exec_fn(["ovs-ofctl", "-O", "OpenFlow13", "dump-flows", sw])
        if code != 0:
            code, text = exec_fn(["ovs-ofctl", "dump-flows", sw])
        out[sw] = render_switch(br, ports, ifaces, qos, queues, normalize_flows(text if code == 0 else ""))
    return out


def _sections(text, n):
    """Tách đầu ra lệnh gộp thành n phần theo dấu ngăn cách"""
    parts = (text or "").split(SEP)
    return [p.strip("\n") for p in parts] + [""] * (n - len(parts))


def normalize_addrs(text):
    """`ip -4 -o addr show` -> ["interface <cổng> inet <ip/prefix>"] (bỏ lo, brd, thời hạn)."""
    out = []
    for line in (text or "").splitlines():
        m = re.match(r"^\d+:\s+(\S+)\s+inet\s+(\S+)", line.strip())
        if m and m.group(1) != "lo":
            out.append(f"interface {m.group(1).split('@')[0]} inet {m.group(2)}")
        elif m and m.group(1) == "lo" and not m.group(2).startswith("127."):
            out.append(f"interface lo inet {m.group(2)}")
    return sorted(out)


def normalize_routes(text):
    """`ip -4 route show table all` -> các tuyến (bỏ bảng local, broadcast, cờ trạng thái linkdown / dead)."""
    joined = []
    for line in (text or "").splitlines():
        line = " ".join(line.split())
        if line.startswith("nexthop ") and joined:
            joined[-1] += " " + line
        elif line:
            joined.append(line)
    out = []
    for line in joined:
        if "table local" in line or line.startswith(("broadcast ", "local ", "unreachable ")):
            continue
        line = re.sub(r"\s(linkdown|dead|onlink|offload)\b", "", line)
        out.append(f"route {line}")
    return sorted(out)


def normalize_rules(text):
    """Chuẩn hóa ip rule để so sánh (bỏ luật mặc định)"""
    lines = [" ".join(l.replace(":", ": ", 1).split()) for l in (text or "").splitlines() if l.strip()]
    default = {"0: from all lookup local", "32766: from all lookup main", "32767: from all lookup default"}
    return [] if set(lines) <= default else [f"rule {l}" for l in lines]


def normalize_iptables(text):
    """Chuẩn hóa iptables-save để so sánh (bỏ bộ đếm và chú thích)"""
    out = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        out.append(re.sub(r"\[\d+:\d+\]", "[0:0]", line))
    return [] if not any(l.startswith("-A ") for l in out) else [f"iptables {l}" for l in out]


def normalize_vxlan(text):
    """Chuẩn hóa danh sách cổng VXLAN để so sánh"""
    out = []
    for line in (text or "").splitlines():
        m = re.match(r"^\d+:\s+([^:@\s]+)", line.strip())
        if not m:
            continue
        keys = re.findall(r"\b(vxlan id \d+|local \S+|remote \S+|dev \S+|dstport \d+|nolearning)\b", line)
        out.append(f"vxlan {m.group(1)} " + " ".join(keys))
    return sorted(out)


def normalize_bridge_vlan(text):
    """Chuẩn hóa bảng VLAN của bridge Linux để so sánh"""
    out, port = [], None
    for line in (text or "").splitlines():
        if not line.strip() or line.startswith("port"):
            continue
        parts = line.split()
        if not line.startswith((" ", "\t")):
            port, parts = parts[0], parts[1:]
        if port and parts:
            out.append(f"bridge-vlan {port} {' '.join(parts)}")
    return sorted(out)


def render_node(name, kind, label, text):
    """Văn bản cấu hình của một host / router từ kết quả chuỗi lệnh NODE_CONFIG."""
    addr, routes, rules, ipt, fwd, vx, bv, ss = _sections(text, 8)
    lines = [f"! {kind} {name}" + (f" ({label})" if label else "")]
    lines += normalize_addrs(addr)
    if fwd.strip() in ("0", "1") and kind != "host":
        lines.append(f"sysctl net.ipv4.ip_forward={fwd.strip()}")
    lines += normalize_routes(routes) + normalize_rules(rules)
    if kind != "host":
        lines += normalize_iptables(ipt)
    lines += normalize_vxlan(vx) + normalize_bridge_vlan(bv) + services.parse_listening(ss)
    return "\n".join(lines) + "\n"


def parse_links(text):
    """`ip -o link show` -> {cổng: {"mac", "state", "bond": cổng gộp chứa nó}} (bỏ lo)."""
    out = {}
    for line in (text or "").splitlines():
        m = re.match(r"^\d+:\s+([^:\s]+?)(?:@\S+)?:\s.*?state\s+(\S+).*?link/ether\s+([0-9a-f:]{17})", line.strip(), re.I)
        if m and m.group(1) != "lo":
            out[m.group(1)] = {"mac": m.group(3).lower(), "state": m.group(2)}
            slave = re.search(r"<[^>]*\bSLAVE\b[^>]*>.*?\bmaster\s+(\S+)", line)
            if slave:
                out[m.group(1)]["bond"] = slave.group(1)
    return out


def parse_addrs(text):
    """Đầu ra ip -o addr -> {cổng: [địa chỉ]} (bỏ lo)"""
    out = {}
    for line in (text or "").splitlines():
        m = re.match(r"^\d+:\s+(\S+)\s+inet\s+(\S+)", line.strip())
        if m and m.group(1) != "lo":
            out.setdefault(m.group(1).split("@")[0], []).append(m.group(2))
    return out


def parse_neigh(text, limit=300):
    """`ip -4 neigh show` -> [{ip, dev, mac, state}] (bỏ mục FAILED / INCOMPLETE không có MAC)."""
    out = []
    for line in (text or "").splitlines():
        m = re.match(r"^(\d+\.\d+\.\d+\.\d+)\s+dev\s+(\S+)\s+lladdr\s+([0-9a-f:]{17})\s*(\S*)", line.strip(), re.I)
        if m:
            out.append({"ip": m.group(1), "dev": m.group(2), "mac": m.group(3).lower(), "state": m.group(4) or ""})
        if len(out) >= limit:
            break
    return out


def node_addresses(text):
    """Cổng, MAC, trạng thái, IP và bảng hàng xóm của thiết bị từ đầu ra lệnh gộp"""
    links_t, addrs_t, neigh_t = _sections(text, 3)
    links, addrs = parse_links(links_t), parse_addrs(addrs_t)
    ifaces = [{"iface": i, **v, "ips": addrs.get(i, [])} for i, v in sorted(links.items())]
    for i, ips in addrs.items():
        if i not in links:
            ifaces.append({"iface": i, "mac": None, "state": "", "ips": ips})
    return {"ifaces": ifaces, "neigh": parse_neigh(neigh_t)}


def parse_fdb(text, port_names):
    """`ovs-appctl fdb/show <switch>` -> [{port, vlan, mac, age}] (port là tên cổng; LOCAL / không rõ giữ số)."""
    out = []
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) < 4 or not _MAC.match(parts[2].lower()):
            continue
        port = port_names.get(parts[0], parts[0])
        try:
            vlan = int(parts[1])
        except ValueError:
            vlan = 0
        out.append({"port": port, "vlan": vlan, "mac": parts[2].lower(), "age": int(parts[3]) if parts[3].isdigit() else None})
    return out


def fdb_tables(switch_names, exec_fn):
    """({switch: [mục bảng MAC]}, {MAC của cổng switch: tên cổng}) — bảng MAC switch học được"""
    bridges, ports, ifaces, _, _ = ovs_tables(exec_fn)
    ofport = {}
    for sw, br in bridges.items():
        for pid in _as_list(br.get("ports")):
            name = (ports.get(pid) or {}).get("name")
            num = (ifaces.get(name) or {}).get("ofport")
            if name and isinstance(num, int) and num > 0:
                ofport.setdefault(sw, {})[str(num)] = name
    out = {}
    for sw in switch_names:
        code, text = exec_fn(["ovs-appctl", "fdb/show", sw])
        if code == 0:
            out[sw] = parse_fdb(text, ofport.get(sw, {}))
    macs = {str(i.get("mac_in_use")).lower(): name for name, i in ifaces.items()
            if isinstance(i.get("mac_in_use"), str) and _MAC.match(str(i["mac_in_use"]).lower())}
    return out, macs
