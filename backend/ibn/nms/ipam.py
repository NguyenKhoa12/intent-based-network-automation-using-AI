import ipaddress
import os
import time

from ..adapters import agent, dot1x
from ..errors import IBNError
from ..ssot import alerts, store
from ..ssot.db import db
from ..ssot.network_model import check_key, file_topology, network_label, read_live_state, running_network
from .onboarding import QUARANTINE_VLAN

INTERVAL = float(os.environ.get("IPAM_INTERVAL", "60"))
CACHE_SECONDS = 15
LAN_RESERVED = 10
_cache = {"key": None, "run": None, "time": 0.0, "data": None}
_state = {"last": 0.0, "suspect": set()}
KIND_LABELS = {"lan": "LAN campus", "intent": "LAN theo intent", "wan": "WAN nhà mạng", "overlay": "Overlay GRE (SD-WAN)",
               "loopback": "Loopback", "p2p": "Điểm - điểm", "public": "Internet công cộng", "other": "Khác"}


def _addr_dump(st, key, fresh=False):
    """Kết quả op addr_dump của mạng đang chạy (giữ CACHE_SECONDS giây)."""
    if "addr_dump" not in (st.get("ops") or []):
        raise IBNError(503, "Dịch vụ netlab-agent đang chạy code cũ (chưa có lệnh addr_dump): chạy "
                            "sudo systemctl restart netlab-agent trong máy ảo.")
    now = time.time()
    if (not fresh and _cache["data"] is not None and _cache["key"] == key and _cache["run"] == st.get("run_id")
            and now - _cache["time"] < CACHE_SECONDS):
        return _cache["data"]
    data = agent.call_agent({"op": "addr_dump"}, timeout=60)
    _cache.update(key=key, run=st.get("run_id"), time=now, data=data)
    return data


def _addresses_live(data):
    """Mọi địa chỉ trên cổng thiết bị của mạng đang chạy"""
    out = []
    for n in data.get("nodes", []):
        for i in n.get("ifaces", []):
            for cidr in i.get("ips", []):
                out.append({"cidr": cidr, "node": n["name"], "kind": n.get("kind"), "label": n.get("label"), "iface": i["iface"],
                            "mac": i.get("mac")})
    return out


def _addresses_file(key):
    """Địa chỉ khai báo trong file sơ đồ (khi mạng chưa chạy)"""
    data = file_topology(key)
    if not data:
        return []
    out = []
    for n in data["nodes"]:
        ip = n.get("ip") or n.get("lan")
        if ip and n["type"] in ("host", "router"):
            out.append({"cidr": ip if "/" in ip else f"{ip}/8", "node": n["id"], "kind": n["type"], "label": n.get("label"),
                        "iface": None, "mac": None})
    return out


def _lan_intents(key):
    """Dải IP của các intent LAN đang bật"""
    intents, _ = store.current_intents(key)
    out = {}
    for i in intents:
        if i.get("enabled") and i["type"] == "lan" and i["params"].get("subnet"):
            try:
                net = ipaddress.ip_network(i["params"]["subnet"], strict=False)
            except ValueError:
                continue
            out[str(net)] = {"name": i["params"].get("name"), "vlan": i["params"].get("vlan_id"), "intent": i["id"]}
    return out


def _segments(key, running):
    """Dải của VLAN dựng sẵn (cổng con VLAN trên router biên, khai báo segments trong file topo) -> {dải: {"name", "vlan"}}"""
    nodes = ((read_live_state() or {}) if running else (file_topology(key) or {})).get("nodes", [])
    out = {}
    for n in nodes:
        for z in n.get("zones") or ():
            if z.get("vlan") is not None and z.get("net"):
                out[z["net"]] = {"name": z.get("label"), "vlan": z["vlan"], "day0": True}
    return out


def _classify(net, members, lan_intent):
    """Phân loại dải: intent, loopback, điểm-điểm, công cộng, LAN..."""
    if lan_intent:
        return "intent"
    if members and all(str(m.get("iface") or "").startswith("gre-") for m in members):
        return "overlay"
    if net.prefixlen == 32:
        return "loopback"
    if net.prefixlen >= 30:
        return "p2p"
    if not net.is_private:
        return "public"
    kinds = {m["kind"] for m in members}
    if kinds and kinds <= {"router"}:
        return "wan"
    return "lan"


def _usable(net):
    """Số địa chỉ dùng được của dải"""
    if net.prefixlen >= 31:
        return net.num_addresses
    return net.num_addresses - 2


def build(addresses, lans, segs=None):
    """Gộp địa chỉ theo dải -> (danh sách dải, xung đột IP); segs: dải của VLAN dựng sẵn để ghi tên và số VLAN."""
    by_net, by_ip = {}, {}
    wide = set()
    for a in addresses:
        try:
            itf = ipaddress.ip_interface(a["cidr"])
        except ValueError:
            continue
        if itf.network.prefixlen < 32:
            wide.add(itf.network)
    for a in addresses:
        try:
            itf = ipaddress.ip_interface(a["cidr"])
        except ValueError:
            continue
        if itf.ip.is_loopback or itf.ip.is_link_local:
            continue
        net = itf.network
        if net.prefixlen == 32:
            net = next((n for n in sorted(wide, key=lambda n: -n.prefixlen) if itf.ip in n), net)
        by_net.setdefault(str(net), []).append({**a, "ip": str(itf.ip)})
        by_ip.setdefault(str(itf.ip), []).append(a)
    for cidr in lans:
        by_net.setdefault(cidr, [])
    conflicts = []
    for ip, owners in sorted(by_ip.items(), key=lambda kv: ipaddress.ip_address(kv[0])):
        nodes = sorted({o["node"] for o in owners})
        if len(nodes) > 1:
            conflicts.append({"ip": ip, "nodes": nodes, "macs": sorted({o["mac"] for o in owners if o.get("mac")})})
    subnets = []
    conflict_ips = {c["ip"] for c in conflicts}
    for cidr, members in by_net.items():
        net = ipaddress.ip_network(cidr)
        lan = lans.get(cidr)
        seg = (segs or {}).get(cidr)
        kind = _classify(net, members, lan)
        used = sorted({m["ip"] for m in members}, key=ipaddress.ip_address)
        size = _usable(net)
        free_ips, reserved = [], LAN_RESERVED if kind == "intent" else 0
        if net.prefixlen >= 16 and size > 0:
            taken = set(used)
            for k, h in enumerate(net.hosts() if net.prefixlen < 31 else net):
                if k < reserved:
                    continue
                if str(h) not in taken:
                    free_ips.append(str(h))
                    if len(free_ips) >= 5:
                        break
        sites = sorted({m["label"] for m in members if m.get("label") and m["kind"] == "router" and "router biên" in (m["label"] or "")})
        subnets.append({
            "cidr": cidr, "kind": kind, "kind_label": "VLAN dựng sẵn" if seg and not lan else KIND_LABELS[kind],
            "name": (lan or seg or {}).get("name"), "vlan": (lan or seg or {}).get("vlan"), "intent": (lan or {}).get("intent"),
            "site": ", ".join(s.replace("router biên ", "") for s in sites) or None,
            "size": size, "used": len(used), "free": max(size - len(used) - reserved, 0), "reserved": reserved,
            "utilization": round(100 * len(used) / size, 1) if size else None,
            "next_free": free_ips, "conflicts": sorted(set(used) & conflict_ips),
            "addresses": sorted(({"ip": m["ip"], "node": m["node"], "iface": m.get("iface"), "mac": m.get("mac"),
                                  "kind": m.get("kind")} for m in members), key=lambda m: ipaddress.ip_address(m["ip"])),
        })
    order = {"lan": 0, "intent": 1, "wan": 2, "overlay": 3, "p2p": 4, "loopback": 5, "public": 6, "other": 7}
    subnets.sort(key=lambda s: (order[s["kind"]], ipaddress.ip_network(s["cidr"])))
    return subnets, conflicts


def view(key, fresh=False):
    """IPAM của một mạng (đang chạy: số thật; chưa chạy: theo file topo)."""
    key = check_key(key)
    st, run_key, _ = running_network()
    lans = _lan_intents(key)
    source, note = "file", None
    if key == run_key:
        try:
            addresses, source = _addresses_live(_addr_dump(st, key, fresh)), "live"
        except IBNError as e:
            note = e.detail
            addresses = []
            state = read_live_state() or {}
            for n in state.get("nodes", []):
                if n.get("ip"):
                    addresses.append({"cidr": n.get("lan") or f"{n['ip']}/8", "node": n["id"], "kind": n["type"],
                                      "label": n.get("label"), "iface": None, "mac": n.get("mac")})
            source = "state"
    else:
        addresses = _addresses_file(key)
    subnets, conflicts = build(addresses, lans, _segments(key, key == run_key))
    return {"network": key, "network_label": network_label(key), "source": source, "note": note, "time": time.time(),
            "subnets": subnets, "conflicts": conflicts,
            "summary": {"subnets": len(subnets), "addresses": sum(s["used"] for s in subnets), "conflicts": len(conflicts),
                        "full": sum(1 for s in subnets if s["utilization"] is not None and s["utilization"] >= 90)}}


def locate(data):
    """Từ addr_dump: mỗi MAC switch học được (bỏ cổng veth nối hostapd của 802.1X) -> thiết bị sở hữu, vị trí, trạng thái."""
    owner = {}
    for n in data.get("nodes", []):
        for i in n.get("ifaces", []):
            if i.get("mac") and not i.get("bond"):
                owner[i["mac"]] = (n["name"], i["iface"], [c.split("/")[0] for c in i.get("ips", [])], n.get("kind"))
    switch_macs = data.get("switch_macs") or {}
    switches = set(data.get("switches") or data.get("fdb", {}).keys())
    peer = {}
    for a_if, a_node, b_if, b_node in data.get("links", []):
        peer[a_if] = b_node
        peer[b_if] = a_node
    kinds = {n["name"]: n.get("kind") for n in data.get("nodes", [])}
    arp = {}
    for n in data.get("nodes", []):
        for e in n.get("neigh", []):
            arp.setdefault(e["mac"], e["ip"])
    seen = {}
    for sw, entries in (data.get("fdb") or {}).items():
        for e in entries:
            if not dot1x.is_pae_port(e["port"]):
                seen.setdefault(e["mac"], []).append({**e, "switch": sw, "peer": peer.get(e["port"])})
    out = []
    for mac, entries in seen.items():
        if mac in switch_macs:
            continue
        own = owner.get(mac)
        node = own[0] if own else None
        direct = [e for e in entries if node and e["peer"] == node]
        at_host = [e for e in entries if e["peer"] and e["peer"] not in switches and kinds.get(e["peer"]) == "host"]
        unknown_port = [e for e in entries if e["peer"] is None and e["port"] not in ("LOCAL",)]
        if own and direct:
            loc, status = min(direct, key=lambda e: e["age"] or 0), "ok"
        elif own and at_host:
            loc, status = min(at_host, key=lambda e: e["age"] or 0), "moved"
        elif own:
            loc, status = min(entries, key=lambda e: e["age"] or 0), "ok"
        else:
            loc = min(unknown_port or at_host or entries, key=lambda e: e["age"] or 0)
            status = "unknown"
        out.append({"mac": mac, "node": node, "node_kind": own[3] if own else None, "iface": own[1] if own else None,
                    "ip": (own[2][0] if own and own[2] else arp.get(mac)), "switch": loc["switch"], "port": loc["port"],
                    "vlan": loc["vlan"], "age": loc["age"], "peer": loc["peer"], "status": status,
                    "seen_on": len(entries)})
    out.sort(key=lambda r: ({"unknown": 0, "moved": 1, "ok": 2}[r["status"]], r["node"] or "~", r["mac"]))
    return out


def _save(key, items, now):
    """Lưu thiết bị đầu cuối quét được, xóa bản ghi quá 30 ngày"""
    with db() as c:
        for r in items:
            c.execute("INSERT INTO endpoints(network, mac, ip, node, switch, port, vlan, status, first_seen, last_seen) "
                      "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(network, mac) DO UPDATE SET ip = excluded.ip, "
                      "node = excluded.node, switch = excluded.switch, port = excluded.port, vlan = excluded.vlan, "
                      "status = excluded.status, last_seen = excluded.last_seen",
                      (key, r["mac"], r["ip"], r["node"], r["switch"], r["port"], r["vlan"], r["status"], now, now))
        c.execute("DELETE FROM endpoints WHERE last_seen < ?", (now - 30 * 86400,))


def _history(key):
    """Thiết bị đầu cuối đã biết của mạng theo MAC"""
    with db() as c:
        return {r["mac"]: dict(r) for r in c.execute("SELECT * FROM endpoints WHERE network = ?", (key,)).fetchall()}


def endpoints(key, fresh=False):
    """Thiết bị đầu cuối của mạng đang chạy (MAC, IP, thiết bị, switch, cổng, VLAN, trạng thái, lần đầu / cuối thấy)."""
    key = check_key(key)
    st, run_key, why = running_network()
    if key != run_key:
        hist = sorted(_history(key).values(), key=lambda r: -r["last_seen"])[:500]
        return {"network": key, "network_label": network_label(key), "running": False, "note": why or "Mạng này không chạy.",
                "items": hist, "summary": _summary(hist)}
    data = _addr_dump(st, key, fresh)
    items = locate(data)
    now = time.time()
    _save(key, items, now)
    hist = _history(key)
    for r in items:
        h = hist.get(r["mac"]) or {}
        r["first_seen"], r["last_seen"] = h.get("first_seen", now), h.get("last_seen", now)
    return {"network": key, "network_label": network_label(key), "running": True, "time": data.get("time"), "items": items,
            "fdb_empty": not any(data.get("fdb", {}).values()), "summary": _summary(items)}


def _summary(items):
    """Đếm thiết bị đầu cuối theo trạng thái"""
    return {k: sum(1 for r in items if r.get("status") == k) for k in ("ok", "moved", "unknown")} | {"total": len(items)}


def scan(now=None):
    """Vòng nền: quét IPAM + thiết bị đầu cuối của mạng đang chạy, mở / đóng cảnh báo xung đột IP (còn thấy ở lần quét kế tiếp mới báo), thiết bị lạ"""
    now = now or time.time()
    if INTERVAL <= 0 or now - _state["last"] < INTERVAL:
        return None
    _state["last"] = now
    st, key, why = running_network()
    if why or "addr_dump" not in (st.get("ops") or []):
        return {"skipped": why or "netlab-agent chưa có lệnh addr_dump"}
    try:
        data = _addr_dump(st, key, fresh=True)
    except IBNError as e:
        return {"skipped": e.detail}
    run_id = st.get("run_id")
    _, conflicts = build(_addresses_live(data), {})
    seen = {(run_id, c["ip"]) for c in conflicts}
    if seen - _state["suspect"]:
        _state["last"] = now - INTERVAL
    keep = set()
    for c in conflicts:
        akey = f"ipam:ip:{key}:{c['ip']}"
        keep.add(akey)
        if (run_id, c["ip"]) not in _state["suspect"]:
            continue
        alerts.raise_alert(key, "ipam", "ip_conflict", f"Xung đột IP {c['ip']}: dùng cùng lúc trên {', '.join(c['nodes'])}"
                           + (f" (MAC {', '.join(c['macs'])})" if c["macs"] else ""), "critical", akey, device=c["nodes"][0],
                           detail=c, run_id=run_id, t=now)
    _state["suspect"] = seen
    alerts.resolve_missing(f"ipam:ip:{key}:", keep, now)
    items = locate(data)
    _save(key, items, now)
    keep = set()
    for r in items:
        if r["status"] == "unknown" and r.get("vlan") != QUARANTINE_VLAN:
            akey = f"ipam:rogue:{key}:{r['mac']}"
            msg = (f"Thiết bị lạ MAC {r['mac']}" + (f" (IP {r['ip']})" if r.get("ip") else "") + f" ở cổng {r['port']} của "
                   f"{r['switch']}" + (f", VLAN {r['vlan']}" if r.get("vlan") else "") + " — không thuộc thiết bị nào của mạng")
            alerts.raise_alert(key, "ipam", "rogue", msg, "warning", akey, device=r["switch"], detail=r, run_id=run_id, t=now)
            keep.add(akey)
        elif r["status"] == "moved":
            akey = f"ipam:moved:{key}:{r['mac']}"
            msg = (f"MAC của {r['node']} ({r['mac']}) xuất hiện ở cổng {r['port']} của {r['switch']} — cổng nối {r['peer']}, "
                   f"không phải cổng của {r['node']} (giả mạo MAC hoặc cắm nhầm)")
            alerts.raise_alert(key, "ipam", "rogue", msg, "warning", akey, device=r["switch"], detail=r, run_id=run_id, t=now)
            keep.add(akey)
    alerts.resolve_missing(f"ipam:rogue:{key}:", {k for k in keep if ":rogue:" in k}, now)
    alerts.resolve_missing(f"ipam:moved:{key}:", {k for k in keep if ":moved:" in k}, now)
    return {"conflicts": len(conflicts), "unknown": sum(1 for r in items if r["status"] == "unknown"),
            "moved": sum(1 for r in items if r["status"] == "moved"), "endpoints": len(items)}
