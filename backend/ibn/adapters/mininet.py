import hashlib
import ipaddress
import importlib.util
import inspect
import json
import re
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

from ..errors import IBNError
from . import fabric, firewall, gateway, ha, l3core, onos, router, services, vlans

try:
    from mininet.topo import Topo

    MININET_OK = True
except ImportError:
    Topo = None
    MININET_OK = False

_cache = {}
GONE_MACS = {}


def _site_profiles(declared):
    """Biến sites = {"CN3": {"name": ..., "city": ..., ...}} của file topo -> hồ sơ chi nhánh mặc định"""
    if not isinstance(declared, dict):
        return {}
    out = {}
    for code, info in declared.items():
        if isinstance(info, dict):
            out[str(code)] = {str(k): (v if isinstance(v, (int, float)) and not isinstance(v, bool) else str(v))
                              for k, v in info.items() if isinstance(v, (str, int, float)) and not isinstance(v, bool)}
    return out


def _read_file(path):
    """Trả về (danh sách mạng, lý do bỏ qua) của một file."""
    name = path.stem
    spec = importlib.util.spec_from_file_location(f"_topo_{name}", path)
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except Exception as e:
        return [], f"không đọc được file: {e}"

    declared = getattr(module, "topos", None)
    if isinstance(declared, dict):
        factories = dict(declared)
    else:
        factories = {
            cls_name: cls
            for cls_name, cls in inspect.getmembers(module, inspect.isclass)
            if issubclass(cls, Topo) and cls is not Topo and cls.__module__ == module.__name__
        }
    if not factories:
        return [], "không có biến topos hoặc class Topo (có thể là script dựng mạng trực tiếp)"
    doc = (module.__doc__ or "").strip()
    description = doc.splitlines()[0].strip() if doc else ""
    examples = getattr(module, "intents", None)
    examples = [s for s in examples if isinstance(s, str)][:20] if isinstance(examples, (list, tuple)) else []
    sites = _site_profiles(getattr(module, "sites", None))

    networks = []
    for topo_name, factory in factories.items():
        item = {"id": f"{name}:{topo_name}", "name": topo_name, "file": path.name, "error": None, "topo": None,
                "description": description, "examples": examples, "sites": sites}
        try:
            topo = factory()
            if not isinstance(topo, Topo):
                raise TypeError("không trả về Topo")
            item["topo"] = topo
        except Exception as e:
            item["error"] = str(e)
        networks.append(item)
    return networks, None


def scan_topo_dir(topo_dir):
    """(mọi mạng đọc được trong thư mục, các file bị bỏ qua kèm lý do)."""
    if not MININET_OK:
        raise IBNError(503, "Máy chủ chưa cài Mininet, không đọc được file topo.")
    if not topo_dir.is_dir():
        raise IBNError(404, f"Không tìm thấy thư mục: {topo_dir}")

    networks, skipped = [], []
    for path in sorted(topo_dir.glob("*.py")):
        if path.name.startswith("_"):
            continue
        mtime = path.stat().st_mtime
        key = str(path)
        if key not in _cache or _cache[key][0] != mtime:
            _cache[key] = (mtime, *_read_file(path))
        _, nets, err = _cache[key]
        networks += nets
        if err:
            skipped.append({"file": path.name, "reason": err})
    return networks, skipped


def topo_summary(topo):
    """Tóm tắt sơ đồ: số switch, host, router, liên kết, switch SDN"""
    routers = [n for n in topo.hosts() if any(topo.nodeInfo(n).get(k) for k in ("sdwan", "fabric", "internet", "wan", "ha", "l3core"))]
    out = {"switches": len(topo.switches()), "hosts": len(topo.hosts()) - len(routers), "links": len(topo.links())}
    if routers:
        out["routers"] = len(routers)
    sdn = sum(1 for n in topo.switches() if topo.nodeInfo(n).get("sdn"))
    out["sdn_switches"] = sdn
    out["switch_mode"] = "onos" if sdn else "bridge"
    return out


def topo_graph(topo):
    """Nút (switch/host/router, IP và tên hiển thị nếu file topo có khai báo) và liên kết của một mạng."""
    nodes = []
    edges = _graph_edges(topo)
    for n in topo.nodes():
        info = topo.nodeInfo(n)
        item = {"id": n, "label": str(info.get("label") or n), "type": "switch" if topo.isSwitch(n) else "host"}
        if info.get("ip"):
            item["ip"] = info["ip"]
        if type(info.get("vlan")) is int:
            item["vlan"] = info["vlan"]
        item.update({k: v for k, v in (("services", info.get("services")), ("dot1x", info.get("dot1x"))) if v and not topo.isSwitch(n)})
        if info.get("sdwan"):
            item.update(type="router", site=str(info.get("site") or n), hub=info["sdwan"] == "hub")
            item.update(_graph_zones(topo, n, info, routed=n in edges))
            if isinstance(info.get("ha"), dict):
                item["ha"] = "master"
                lan_dev = next((z["dev"] for z in item.get("zones") or () if z.get("zone") == firewall.LAN), None)
                if lan_dev and type(info["ha"].get("vip")) is int and item.get("ip"):
                    item["vip"], item["zones"] = ha.with_vips(item["zones"], lan_dev, item["ip"], info["ha"]["vip"])
                    item["zones"] = ha.with_port_vips(item["zones"], _backup_switches(topo, n), info["ha"]["vip"])
        elif isinstance(info.get("ha"), dict) and info["ha"].get("role") == "backup":
            peer = topo.nodeInfo(info["ha"]["peer"]) if info["ha"].get("peer") in topo.nodes() else {}
            item.update(type="router", site=str(info.get("site") or n), hub=peer.get("sdwan") == "hub", ha="backup")
        if isinstance(info.get("l3core"), dict) and not topo.isSwitch(n):
            item.update(type="router", **_graph_core(topo, n, info["l3core"]))
        if info.get("fabric"):
            item.update(type="router", fabric=str(info["fabric"]))
        if info.get("internet") and not topo.isSwitch(n):
            item.update(type="router", internet=True)
        if info.get("wan"):
            item["wan"] = str(info["wan"])
            if not topo.isSwitch(n):
                item["type"] = "router"
        nodes.append(item)
    return {"nodes": nodes, "links": [{"source": a, "target": b} for a, b in topo.links()]}


def _graph_edges(topo):
    """Router biên có switch lõi lớp 3 định tuyến VLAN dựng sẵn thay nó (khai báo l3core ở nút định tuyến của switch lõi)"""
    return {topo.nodeInfo(n)["l3core"].get("edge") for n in topo.nodes()
            if not topo.isSwitch(n) and isinstance(topo.nodeInfo(n).get("l3core"), dict)}


def _graph_core(topo, n, spec):
    """Nút định tuyến switch lõi lớp 3 đọc từ file topo: switch lõi, router biên, SVI theo VLAN dựng sẵn của router biên"""
    out = {"l3core": str(spec.get("switch")), "l3edge": str(spec.get("edge"))}
    edge = topo.nodeInfo(spec.get("edge")) if spec.get("edge") in topo.nodes() else {}
    try:
        segs = vlans.check_segments(spec.get("edge"), edge.get("segments"))
        core = {"dev": f"{n}-eth0", "host": l3core.check(n, spec)["host"], "switch": out["l3core"]}
        out["zones"] = l3core.svis(core, segs)
    except ValueError:
        pass
    return out


def _graph_zones(topo, n, info, routed=False):
    """Dải phía LAN và vùng an ninh của router n đọc từ file topo; routed: VLAN dựng sẵn do switch lõi lớp 3 định tuyến"""
    wan_sw = {x for x in topo.nodes() if topo.nodeInfo(x).get("wan")}
    ports = []
    for a, b, link in topo.links(withInfo=True):
        for me, far, k in ((a, b, "1"), (b, a, "2")):
            if me == n and far not in wan_sw and not (link.get("params" + k) or {}).get("transit"):
                ports.append((link.get("port" + k) or 0, far, link.get("params" + k) or {}))
    entries = []
    spare = next((far for _, far, params in ports if params.get("standby")), None)
    for i, (port, far, params) in enumerate(sorted(ports, key=lambda x: x[0])):
        ip = params.get("ip") or (info.get("ip") if i == 0 else None)
        if ip:
            both = spare if i == 0 else None
            entries.append({"ip": ip if "/" in str(ip) else f"{ip}/24", "dev": bond_dev(n) if both else f"{n}-eth{port}", "switch": far,
                            "zone": params.get("zone"), **({"standby": both} if both else {})})
    try:
        if entries and info.get("segments"):
            segs = vlans.check_segments(n, info["segments"])
            entries += l3core.routed_entries(entries[0], segs) if routed else vlans.entries(entries[0], segs)
        vips = firewall.check_vips(info.get("vips"))
        return firewall.site_zones(entries, vips) if entries else {}
    except ValueError:
        return {}


def _backup_switches(topo, master):
    """Các switch mà router dự phòng của master (khai báo ha role backup, peer = master) nối vào trong file topo"""
    backups = {x for x in topo.nodes() if isinstance(topo.nodeInfo(x).get("ha"), dict)
               and topo.nodeInfo(x)["ha"].get("role") == "backup" and topo.nodeInfo(x)["ha"].get("peer") == master}
    return {far for a, b in topo.links() for me, far in ((a, b), (b, a)) if me in backups and topo.isSwitch(far)}


def take_labels(topo):
    """Lấy tên hiển thị (label=...) ra khỏi topo trước khi dựng mạng -> {tên kỹ thuật: tên hiển thị}."""
    return {n: str(topo.nodeInfo(n).pop("label")) for n in topo.nodes() if topo.nodeInfo(n).get("label")}


def take_roles(topo):
    """Lấy vai trò SD-WAN và VXLAN Fabric ra khỏi topo trước khi dựng mạng (cùng lý do với take_labels)"""
    routers, wans, internet, backups, cores = {}, {}, [], {}, {}
    fab = _take_fabric(topo)
    svc, aliases, dhcp = _take_services(topo)
    for n in topo.nodes():
        info = topo.nodeInfo(n)
        if info.pop("internet", None):
            if topo.isSwitch(n) or info.get("sdwan") or n in fab:
                raise ValueError(f"{n}: internet chỉ khai báo cho một host riêng (không phải switch, router biên, fabric)")
            internet.append(n)
        role, site, wan = info.pop("sdwan", None), info.pop("site", None), info.pop("wan", None)
        vips, segs, ha = info.pop("vips", None), info.pop("segments", None), info.pop("ha", None)
        core = info.pop("l3core", None)
        if core is not None:
            if topo.isSwitch(n) or role is not None or ha is not None or wan is not None or n in fab or n in internet:
                raise ValueError(f"{n}: l3core chỉ khai báo cho host riêng làm nút định tuyến của switch lõi")
            cores[n] = l3core.check(n, core)
        if role is not None:
            if role not in ("hub", "branch") or topo.isSwitch(n):
                raise ValueError(f"{n}: sdwan phải là 'hub' hoặc 'branch' và chỉ khai báo cho host (router)")
            routers[n] = {"site": str(site or n), "hub": role == "hub"}
            if vips:
                routers[n]["vips"] = firewall.check_vips(vips)
            if segs is not None:
                routers[n]["segments"] = vlans.check_segments(n, segs)
            if ha is not None:
                routers[n]["ha"] = _check_ha(n, ha, "master")
        elif vips is not None or segs is not None:
            raise ValueError(f"{n}: vips / segments chỉ khai báo cho router biên (sdwan='hub' hoặc 'branch')")
        elif ha is not None:
            if topo.isSwitch(n) or n in fab or n in internet:
                raise ValueError(f"{n}: ha chỉ khai báo cho router biên hoặc router dự phòng (host)")
            backups[n] = {**_check_ha(n, ha, "backup"), "site": str(site or "")}
        if wan is not None:
            if wan not in router.WAN_TYPES or role is not None or n in fab or n in internet:
                raise ValueError(f"{n}: wan phải là một trong {', '.join(router.WAN_TYPES)} và chỉ khai báo cho switch hoặc router nhà mạng")
            wans[n] = wan
    _link_backups(routers, backups)
    if cores:
        l3core.link_cores(cores, routers, topo.isSwitch)
    if routers and sum(r["hub"] for r in routers.values()) != 1:
        raise ValueError("Mạng SD-WAN phải có đúng một router hub (sdwan='hub')")
    if len({r["site"] for r in routers.values()}) != len(routers):
        raise ValueError("Mỗi site chỉ có một router biên (tên site bị trùng)")
    if len(internet) > 1:
        raise ValueError(f"Chỉ khai báo một nút Internet (internet=True), đang có: {', '.join(internet)}")
    if internet and not routers:
        raise ValueError(f"{internet[0]}: nút Internet chỉ dùng trong mạng SD-WAN (có router biên sdwan=...)")
    for n in dhcp:
        if n not in routers and n not in backups or n in cores:
            raise ValueError(f"{n}: dhcp chỉ khai báo cho router biên (sdwan='hub' hoặc 'branch') hoặc router dự phòng")
    for n in svc:
        if n in routers or n in fab or n in internet or n in wans or n in backups or n in cores:
            raise ValueError(f"{n}: services chỉ khai báo cho host đầu cuối (máy chủ), không cho router")
    access = _take_vlans(topo, routers, fab, internet + list(backups) + list(cores) + [n for n in wans if not topo.isSwitch(n)])
    out = {"routers": routers, "wans": wans, "fabric": fab, "internet": internet[0] if internet else None,
           "services": svc, "aliases": aliases, "dhcp": dhcp, "vlans": access, "backups": backups}
    if cores:
        out["cores"] = cores
    return out


HA_PRIORITY = (1, 254)


def _check_ha(node, value, role):
    """Khai báo dự phòng router (VRRP + OSPF): router chính {priority, vip}; router dự phòng {role: 'backup', peer, priority}."""
    if not isinstance(value, dict):
        raise ValueError(f"{node}: ha phải là dict")
    prio = value.get("priority")
    if type(prio) is not int or not HA_PRIORITY[0] <= prio <= HA_PRIORITY[1]:
        raise ValueError(f"{node}: ha.priority phải là số nguyên từ {HA_PRIORITY[0]} đến {HA_PRIORITY[1]}")
    if role == "master":
        vip = value.get("vip")
        if type(vip) is not int or not 1 <= vip <= 254:
            raise ValueError(f"{node}: ha.vip (số thứ tự địa chỉ gateway ảo trong mỗi dải) phải từ 1 đến 254")
        return {"priority": prio, "vip": vip}
    if value.get("role") != "backup" or not isinstance(value.get("peer"), str):
        raise ValueError(f"{node}: router dự phòng khai báo ha={{'role': 'backup', 'peer': <router chính>, 'priority': ...}}")
    return {"peer": value["peer"], "priority": prio}


def _link_backups(routers, backups):
    """Gắn router dự phòng vào router chính: router chính phải khai báo ha, cùng site, ưu tiên cao hơn, mỗi router chính một dự phòng."""
    for name, b in backups.items():
        r = routers.get(b["peer"])
        if r is None or "ha" not in r:
            raise ValueError(f"{name}: router chính {b['peer']} không có hoặc chưa khai báo ha")
        if b["site"] and b["site"] != r["site"]:
            raise ValueError(f"{name}: router dự phòng phải cùng site {r['site']} với {b['peer']}")
        if b["priority"] >= r["ha"]["priority"]:
            raise ValueError(f"{name}: ha.priority phải nhỏ hơn của router chính {b['peer']}")
        if r["ha"].get("backup"):
            raise ValueError(f"{b['peer']}: chỉ một router dự phòng cho mỗi router chính")
        r["ha"]["backup"] = name
        b["site"] = r["site"]


def _take_vlans(topo, routers, fab, internet):
    """VLAN access của host khai báo vlan=... -> {host: VLAN}; VLAN đó phải là VLAN dựng sẵn của một router biên"""
    known = {s["vlan"] for r in routers.values() for s in r.get("segments") or ()}
    out = {}
    for n in topo.nodes():
        v = topo.nodeInfo(n).pop("vlan", None)
        if v is None:
            continue
        if topo.isSwitch(n) or n in routers or n in fab or n in internet:
            raise ValueError(f"{n}: vlan chỉ khai báo cho host đầu cuối")
        out[n] = vlans.check_vlan(n, v)
        if out[n] not in known:
            raise ValueError(f"{n}: VLAN {out[n]} chưa có router nào khai báo trong segments")
    return out


def _take_services(topo):
    """Dịch vụ mạng khai báo trong file topo: host services=("dns", "dhcp") và dns="tên ngắn", router biên dhcp="local" | "relay"."""
    svc, aliases, dhcp = {}, {}, {}
    for n in topo.nodes():
        info = topo.nodeInfo(n)
        items, alias, mode = info.pop("services", None), info.pop("dns", None), info.pop("dhcp", None)
        if (items is not None or alias is not None or mode is not None) and topo.isSwitch(n):
            raise ValueError(f"{n}: services / dns / dhcp không khai báo cho switch")
        if items is not None:
            svc[n] = {"services": services.check_services(n, items)}
        if alias is not None:
            aliases[n] = services.check_dns_name(n, alias)
        if mode is not None:
            dhcp[n] = services.check_dhcp_mode(n, mode)
    taken = {}
    for n, a in aliases.items():
        if a in taken:
            raise ValueError(f"Tên dns {a!r} bị trùng giữa {taken[a]} và {n}")
        taken[a] = n
    return svc, aliases, dhcp


def _take_fabric(topo):
    """Vai trò VXLAN Fabric: host khai báo fabric='spine' | 'vtep'"""
    out = {}
    for n in topo.nodes():
        info = topo.nodeInfo(n)
        role, lb, vlans = info.pop("fabric", None), info.pop("loopback", None), info.pop("vlans", None)
        if role is None:
            if lb is not None or vlans is not None:
                raise ValueError(f"{n}: loopback / vlans chỉ khai báo cho VTEP (fabric='vtep')")
            continue
        if role not in ("spine", "vtep") or topo.isSwitch(n):
            raise ValueError(f"{n}: fabric phải là 'spine' hoặc 'vtep' và chỉ khai báo cho host")
        if role == "spine":
            if lb is not None or vlans is not None:
                raise ValueError(f"{n}: spine không có loopback / vlans")
            out[n] = {"role": "spine"}
        else:
            vl = fabric.check_vlans(vlans if vlans is not None else fabric.DEFAULT_VLANS)
            out[n] = {"role": "vtep", "loopback": fabric.check_loopback(lb), "vlans": vl}
    lbs = [r["loopback"] for r in out.values() if r["role"] == "vtep"]
    if len(set(lbs)) != len(lbs):
        raise ValueError("Loopback của các VTEP bị trùng")
    if out and (not lbs or len(lbs) == len(out)):
        raise ValueError("VXLAN Fabric cần ít nhất một spine và một VTEP")
    return out


def _lag_key(info):
    """Liên kết khai báo lag=... ở cả hai đầu -> khóa của nhóm gộp kênh (nhiều dây một nhóm là một liên kết logic); không thì None."""
    l1, l2 = (info.get("params1") or {}).get("lag"), (info.get("params2") or {}).get("lag")
    if l1 is None or l2 is None:
        return None
    return frozenset(((info.get("node1"), l1), (info.get("node2"), l2)))


def _loop_switches(topo):
    """Các switch nằm trong một vùng switch nối nhau có vòng lặp (kể cả hai dây song song giữa hai switch, trừ dây cùng nhóm gộp kênh)"""
    root = {}

    def find(x):
        """Gốc của tập hợp (union-find)"""
        while root.setdefault(x, x) != x:
            x = root[x]
        return x

    looped, lags = set(), set()
    for a, b, info in topo.links(withInfo=True):
        if topo.isSwitch(a) and topo.isSwitch(b):
            lag = _lag_key(info)
            if lag is not None:
                if lag in lags:
                    continue
                lags.add(lag)
            ra, rb = find(a), find(b)
            if ra == rb:
                looped.add(ra)
                continue
            root[ra] = rb
            if ra in looped or rb in looped:
                looped.discard(ra)
                looped.add(rb)
    return {s for s in topo.switches() if s in root and find(s) in looped}


def sdn_switches(topo):
    """Chế độ OVS + ONOS: tên các switch nối ONOS."""
    marked = set()
    for n in topo.nodes():
        v = topo.nodeInfo(n).pop("sdn", None)
        if v is None:
            continue
        if v != "onos" or not topo.isSwitch(n):
            raise ValueError(f"{n}: sdn chỉ nhận giá trị 'onos' và chỉ khai báo cho switch")
        marked.add(n)
    return marked or set(topo.switches())


def check_loops(topo, bridge, remote_controller, onos=False):
    """Trước khi dựng mạng: topo có vòng lặp lớp 2 mà không có gì chống vòng thì gói broadcast chạy vòng mãi"""
    loops = _loop_switches(topo)
    if not loops:
        return
    if bridge or onos:
        missing = [s for s in topo.switches() if s in loops and not topo.nodeInfo(s).get("stp")]
        if missing:
            raise ValueError(
                f"Mạng này có đường dự phòng (vòng lặp lớp 2) nhưng switch {', '.join(missing)} chưa bật STP, gói "
                "broadcast sẽ chạy vòng mãi. Khai báo addSwitch(..., stp=True) cho mọi switch của vùng có đường dự "
                "phòng trong file topo (xem campus 3 của topos/enterprise6.py)."
            )
    elif not remote_controller:
        raise ValueError(
            "Mạng này có đường dự phòng (vòng lặp lớp 2) mà controller mặc định của Mininet không chống được vòng "
            "lặp. Chạy ở chế độ switch tự học (--switch bridge, có STP) hoặc dùng controller ngoài tự xử lý vòng "
            "lặp (--controller IP:PORT)."
        )


def topo_from_live(state):
    """Từ trạng thái mạng (dạng /api/live) lấy danh sách switch và, cho từng host: IP"""
    nodes = state.get("nodes", [])
    types = {n["id"]: n["type"] for n in nodes}
    hosts = {
        n["id"]: {"ip": (n.get("ip") or "").split("/")[0] or None, "switch": None, "port": None,
                  **({"vlan": n["vlan"]} if type(n.get("vlan")) is int else {}), **({"dot1x": n["dot1x"]} if n.get("dot1x") else {}),
                  **({"services": list(n["services"])} if n.get("services") else {})}
        for n in nodes
        if n["type"] == "host"
    }
    for link in state.get("links", []):
        if link.get("kind") == "control":
            continue
        a, b = link["source"], link["target"]
        if types.get(a) == "host" and types.get(b) == "switch":
            host, sw = a, b
        elif types.get(b) == "host" and types.get(a) == "switch":
            host, sw = b, a
        else:
            continue
        if hosts[host]["port"] is None and link.get("iface"):
            hosts[host].update(switch=sw, port=link["iface"])
    l2 = l2_domains(state)
    day0 = vlans.terminals(hosts, {n["id"]: n.get("zones") or () for n in nodes
                                   if _site_router(n) or n.get("ha") == "backup" or n.get("l3core")})
    out = {"switches": [n["id"] for n in nodes if n["type"] == "switch"], "hosts": hosts, "l2": l2,
           "l2_routers": l2_routers(state, l2), "trunked": trunked_switches(state),
           "labels": {n["id"]: n["label"] for n in nodes if n.get("label") and n["label"] != n["id"]}}
    if day0:
        out["day0"] = {v: sorted(t) for v, t in sorted(day0.items())}
    if state.get("switch") == "onos":
        out["sdn"] = "onos"
        sws = [n for n in nodes if n["type"] == "switch" and n.get("dpid")]
        managed = [n for n in sws if n.get("sdn") == "onos"] or sws
        out["devices"] = {n["id"]: onos.device_id(n["dpid"]) for n in managed}
    wan = sdwan_from_graph(nodes, [l for l in state.get("links", []) if l.get("kind") != "control"])
    if wan:
        out["sdwan"] = wan
    if has_fabric(nodes):
        out["fabric"] = True
    trunks = trunk_graph(state)
    if trunks:
        out.update(trunks)
    return out


def trunk_graph(state):
    """Cổng trunk của mạng đang chạy (cho ibn/adapters/trunk.py)"""
    types = {n["id"]: n["type"] for n in state.get("nodes", [])}
    links, attach = [], []
    for link in state.get("links", []):
        if link.get("kind") == "control":
            continue
        a, b = link["source"], link["target"]
        ta, tb = types.get(a), types.get(b)
        if ta == "switch" and tb == "switch":
            if not link.get("iface") or not link.get("iface2"):
                return None
            links.append([a, link["iface"], b, link["iface2"]])
        elif "switch" in (ta, tb) and "router" in (ta, tb) and link.get("iface"):
            sw, node = (a, b) if ta == "switch" else (b, a)
            attach.append([sw, link["iface"], node])
    vteps = sorted(n["id"] for n in state.get("nodes", []) if n.get("fabric") == "vtep")
    return {"trunk_links": links, "trunk_attach": attach, "vteps": vteps}


def has_fabric(nodes):
    """Mạng có VXLAN Fabric (có VTEP) không — intent VLAN / LAN trên mạng này được cấp VNI khi triển khai."""
    return any(n.get("fabric") == "vtep" for n in nodes)


def l2_domains(state):
    """{switch: số thứ tự mạng lớp 2}: các switch nối nhau"""
    nodes = state.get("nodes", [])
    switches = sorted(n["id"] for n in nodes if n["type"] == "switch")
    vteps = {n["id"] for n in nodes if n.get("fabric") == "vtep"}
    overlay = "~fabric"
    root = {s: s for s in switches + ([overlay] if vteps else [])}

    def find(x):
        """Gốc của tập hợp (union-find)"""
        while root[x] != x:
            x = root[x]
        return x

    for link in state.get("links", []):
        if link.get("kind") == "control":
            continue
        a, b = (overlay if x in vteps else x for x in (link["source"], link["target"]))
        if a in root and b in root:
            root[find(a)] = find(b)
    ids = {}
    return {s: ids.setdefault(find(s), len(ids)) for s in switches}


def trunked_switches(state):
    """Switch có đường lên (nối switch khác hoặc router): nơi đặt được hàng đợi QoS bảo đảm / ưu tiên"""
    types = {n["id"]: n["type"] for n in state.get("nodes", [])}
    out = set()
    for link in state.get("links", []):
        if link.get("kind") == "control":
            continue
        a, b = link["source"], link["target"]
        for x, y in ((a, b), (b, a)):
            if types.get(x) == "switch" and types.get(y) in ("switch", "router"):
                out.add(x)
    return sorted(out)


def l2_routers(state, l2):
    """{số mạng lớp 2: router biên SD-WAN nối vào mạng đó}; vùng an ninh sau tường lửa (Server Farm, DMZ) không tính"""
    nodes = state.get("nodes", [])
    routers = {n["id"] for n in nodes if _site_router(n)}
    wan_sw = {n["id"] for n in nodes if n.get("wan")}
    zoned = {(n["id"], z.get("switch")) for n in nodes if _site_router(n) for z in n.get("zones") or ()
             if z.get("zone") not in firewall.SITE_LANS and z.get("vlan") is None}
    out = {}
    for link in state.get("links", []):
        if link.get("kind") == "control":
            continue
        a, b = link["source"], link["target"]
        for r, sw in ((a, b), (b, a)):
            if r in routers and sw in l2 and sw not in wan_sw and (r, sw) not in zoned:
                out.setdefault(l2[sw], r)
    return out


def l2_of_switches(net, vteps=()):
    """Như l2_domains nhưng trên mạng Mininet đang chạy (netlab-agent): {switch: số mạng lớp 2}."""
    names = sorted(s.name for s in net.switches)
    overlay = "~fabric"
    root = {s: s for s in names + ([overlay] if vteps else [])}

    def find(x):
        """Gốc của tập hợp (union-find)"""
        while root[x] != x:
            x = root[x]
        return x

    for link in net.links:
        a, b = (overlay if x in vteps else x for x in (link.intf1.node.name, link.intf2.node.name))
        if a in root and b in root:
            root[find(a)] = find(b)
    ids = {}
    return {s: ids.setdefault(find(s), len(ids)) for s in names}


def attached_switches(net, node, dev):
    """Các switch ở đầu kia cổng dev của nút node: cổng LAN gộp của router có hai switch, dây chính trước"""
    n = net.get(node)
    bond = getattr(n, "lan_bond", None)
    names = bond["ports"] if bond and bond["dev"] == dev else [dev]
    return [_peer(i).name for i in n.intfList() if i.name in names and i.link is not None]


def attached_switch(net, node, dev):
    """Switch ở đầu kia cổng dev của nút node (cổng gộp: switch của dây chính)"""
    return next(iter(attached_switches(net, node, dev)), None)


def _site_router(n):
    """Router biên của một site SD-WAN: không phải router gateway liên VLAN, spine / VTEP của fabric, nút Internet."""
    return n.get("type") == "router" and not any(n.get(k) for k in ("gateway", "fabric", "internet", "wan", "l3core")) and n.get("ha") != "backup"


def sdwan_from_graph(nodes, links):
    """Mô hình SD-WAN rút gọn từ sơ đồ (file topo hoặc trạng thái mạng đang chạy) — đủ cho kiểm tra khả thi"""
    routers = {n["id"]: n for n in nodes if _site_router(n)}
    if not routers:
        return None
    wan_sw = {n["id"]: n["wan"] for n in nodes if n.get("wan")}
    sites, hub = {}, None
    for name, n in routers.items():
        ip = n.get("lan") or n.get("ip") or ""
        if not ip:
            continue
        lan = ip if "/" in ip else f"{ip}/24"
        wans = sorted({wan_sw[l["target"]] for l in links if l["source"] == name and l["target"] in wan_sw}
                      | {wan_sw[l["source"]] for l in links if l["target"] == name and l["source"] in wan_sw})
        site = str(n.get("site") or name)
        sites[site] = {"router": name, "hub": bool(n.get("hub")), "lan": router.lan_of(lan), "gw": lan.split("/")[0],
                       "label": n.get("label") or name, "wans": wans, "nets": list(n.get("nets") or [router.lan_of(lan)])}
        if n.get("vip"):
            sites[site]["vip"] = n["vip"]
        if n.get("zones"):
            sites[site].update(zones=[dict(z) for z in n["zones"]], vips=[dict(v) for v in n.get("vips") or ()])
        if n.get("hub"):
            hub = site
    if not hub:
        return None
    for n in nodes:
        site = sites.get(str(n.get("site") or ""))
        if n.get("type") == "router" and n.get("ha") == "backup" and site:
            extra = {wan_sw[l["target"]] for l in links if l["source"] == n["id"] and l["target"] in wan_sw} | \
                    {wan_sw[l["source"]] for l in links if l["target"] == n["id"] and l["source"] in wan_sw}
            site["wans"] = sorted(set(site["wans"]) | extra)
            site["backup"] = n["id"]
    edge_site = {s["router"]: s for s in sites.values()}
    for n in nodes:
        if n.get("type") == "router" and n.get("l3core") and n.get("l3edge") in edge_site:
            edge_site[n["l3edge"]].setdefault("cores", []).append(n["id"])
    out = {"hub": hub, "sites": sites}
    isp = next((n["id"] for n in nodes if n.get("internet")), None)
    if isp:
        out["internet"] = {"node": isp, "target": router.DIA_TARGET}
    trust = firewall.trust_nets(sites, [(str(n.get("dns") or "").split(".")[0], n.get("ip")) for n in nodes if n.get("type") == "host"])
    if trust:
        out["trust"] = trust
    return out


def host_ip(node):
    """IP của host dạng "ip/prefix" theo giá trị Mininet nhớ (đặt lúc tạo hoặc lần setIP gần nhất)."""
    return f"{node.IP()}/{getattr(node.defaultIntf(), 'prefixLen', 8)}"


def read_ip(net, name):
    """IP THẬT của host dạng "ip/prefix", đọc bằng lệnh ip trong namespace của host"""
    node = net.get(name)
    if node.defaultIntf() is None:
        return None
    out, _, _ = node.pexec(["ip", "-4", "-o", "addr", "show", "dev", lan_dev(node)])
    m = re.search(r"inet (\d+\.\d+\.\d+\.\d+/\d+)", out or "")
    return m.group(1) if m else ""


STP_TIMEOUT = 60
BOND_BACK_MS = 5000
STP_PROTO = "rstp"
STP_TIMERS = {"stp-hello-time": 1, "stp-max-age": 8, "stp-forward-delay": 5}
_STP_WAIT = ("listening", "learning")


def sdn_managed(sw):
    """Switch nhận flow từ controller (fail-mode secure), không phải switch tự học (standalone)."""
    return getattr(sw, "failMode", None) != "standalone"


def _runs_stp(sw):
    """Switch có đang chạy STP không: switch tự học khai báo stp=True (Mininet tự bật STP)"""
    if getattr(sw, "stp_live", False):
        return True
    return bool(getattr(sw, "stp", False)) and not sdn_managed(sw)


def stp_bridge_opts(prio=None):
    """Tham số ovs-vsctl set Bridge bật chống vòng lặp (RSTP hoặc STP) theo STP_PROTO; prio: độ ưu tiên bridge"""
    ok = type(prio) is int and 0 <= prio <= 65535
    if STP_PROTO == "rstp":
        return ["rstp_enable=true"] + ([f"other_config:rstp-priority={min(prio // 4096 * 4096, 61440)}"] if ok else [])
    return (["stp_enable=true"] + [f"other_config:{k}={v}" for k, v in STP_TIMERS.items()]
            + ([f"other_config:stp-priority={prio}"] if ok else []))


_MAC_HOST = re.compile(r"^h(\d{1,4})$")
_MAC_ROUTER = re.compile(r"^r(\d{1,4})([a-z]?)$")


def fixed_mac(node, port, salt=0):
    """MAC cố định của cổng port trên máy / router tên node: h31 cổng 0 -> 02:00:00:00:31:00, r6b cổng 2 -> 02:01:02:00:06:02"""
    m_host, m_router = _MAC_HOST.match(str(node)), _MAC_ROUTER.match(str(node))
    if not salt and type(port) is int and 0 <= port < 100 and (m_host or m_router):
        num = f"{int((m_host or m_router).group(1)):04d}"
        kind = "00:00" if m_host else f"01:{(ord(m_router.group(2)) - 96 if m_router.group(2) else 0):02d}"
        return f"02:{kind}:{num[:2]}:{num[2:]}:{port:02d}"
    digest = hashlib.sha1(f"{node}:{port}:{salt}".encode()).hexdigest()
    return "02:ff:" + ":".join(digest[i:i + 2] for i in range(0, 8, 2))


def fixed_mac_net(base):
    """Lớp Mininet gán MAC cố định (fixed_mac) cho cổng của máy / router, kể cả dây thêm khi mạng đang chạy"""
    from mininet.node import Switch

    class FixedMacNet(base):
        def _fixed(self, node, port):
            """MAC cố định chưa dùng của cổng port trên node"""
            used = self.__dict__.setdefault("_fixed_macs", set())
            salt = 0
            mac = fixed_mac(node.name, port)
            while mac in used:
                salt += 1
                mac = fixed_mac(node.name, port, salt)
            used.add(mac)
            return mac

        def addLink(self, node1, node2, port1=None, port2=None, cls=None, **params):
            """Thêm dây như Mininet; đầu nối vào máy / router nhận MAC cố định theo tên và số cổng"""
            node1 = self[node1] if isinstance(node1, str) else node1
            node2 = self[node2] if isinstance(node2, str) else node2
            if "addr1" not in params and not isinstance(node1, Switch):
                port1 = node1.newPort() if port1 is None else port1
                params["addr1"] = self._fixed(node1, port1)
            if "addr2" not in params and not isinstance(node2, Switch):
                port2 = node2.newPort() if port2 is None else port2
                params["addr2"] = self._fixed(node2, port2)
            return super().addLink(node1, node2, port1, port2, cls, **params)

    return FixedMacNet


def stp_switch_cls(base):
    """Lớp switch bật chống vòng lặp ngay trong lệnh tạo bridge, theo STP_PROTO và độ ưu tiên stp_priority"""

    class StpSwitch(base):
        def bridgeOpts(self):
            """Tùy chọn bridge của Mininet kèm chống vòng lặp ngay lúc tạo bridge (RSTP hoặc STP theo STP_PROTO) và độ ưu tiên bridge"""
            opts = super().bridgeOpts()
            if not self.stp:
                return opts
            if self.failMode != "standalone":
                self.stp_live = True
            return opts.replace(" stp_enable=true", "") + "".join(f" {o}" for o in stp_bridge_opts(self.params.get("stp_priority")))

    return StpSwitch


def _rstp_state(state, role):
    """Trạng thái cổng RSTP -> tên chung với STP: Discarding của cổng Root / Designated là đang chuyển (listening), của cổng Alternate / Backup là bị chặn (blocking)"""
    s = str(state or "").lower()
    if role == "Disabled":
        return "disabled"
    if s == "discarding":
        return "listening" if role in ("Root", "Designated") else "blocking"
    return s


def enable_stp(net):
    """Chế độ OVS + ONOS: Mininet chỉ bật STP cho switch tự học"""
    on = []
    for sw in net.switches:
        if getattr(sw, "stp", False) and sdn_managed(sw) and not getattr(sw, "stp_live", False):
            sw.vsctl("set", "Bridge", sw.name, *stp_bridge_opts(sw.params.get("stp_priority")))
            sw.stp_live = True
            on.append(sw.name)
    return on


def _omap(v):
    """Giá trị kiểu map của OVSDB -> dict"""
    return dict(v[1]) if isinstance(v, list) and len(v) == 2 and v[0] == "map" else {}


def edge_opts():
    """Tùy chọn OVSDB của cổng biên theo STP_PROTO: không tham gia STP, hoặc là cổng biên chuyển tiếp ngay của RSTP"""
    if STP_PROTO == "rstp":
        return ["other_config:rstp-port-admin-edge=true", "other_config:rstp-port-auto-edge=true"]
    return ["other_config:stp-enable=false"]


def _is_edge(other_config):
    """other_config của cổng (dict) đánh dấu cổng biên (STP tắt, hoặc cổng biên RSTP) không"""
    return (other_config.get("stp-enable") == "false" or other_config.get("rstp-enable") == "false"
            or other_config.get("rstp-port-admin-edge") == "true")


def parse_stp(text, ports):
    """Kết quả ovs-vsctl dạng JSON -> {cổng: trạng thái} của các cổng tham gia STP / RSTP"""
    data = json.loads(text or "{}")
    cols = data.get("headings", [])
    out = {}
    for row in data.get("data", []):
        r = dict(zip(cols, row))
        if r.get("name") not in ports or _is_edge(_omap(r.get("other_config"))):
            continue
        st, rs = _omap(r.get("status")), _omap(r.get("rstp_status"))
        if "stp_state" in st:
            out[r["name"]] = st["stp_state"]
        elif "rstp_port_state" in rs:
            out[r["name"]] = _rstp_state(rs["rstp_port_state"], rs.get("rstp_port_role"))
    return out


def parse_edge(port_text, iface_text, ports):
    """Cổng biên (other_config stp-enable=false hoặc rstp-port-admin-edge=true, chuyển tiếp ngay) -> {cổng: "up" / "down"} theo link_state của Interface"""
    def rows(text):
        """Các dòng của kết quả 'ovs-vsctl --format=json list ...' dạng dict theo tên cột"""
        data = json.loads(text or "{}")
        cols = data.get("headings", [])
        return [dict(zip(cols, r)) for r in data.get("data", [])]

    link = {r.get("name"): r.get("link_state") for r in rows(iface_text)}
    return {r["name"]: "up" if link.get(r["name"]) == "up" else "down" for r in rows(port_text)
            if r.get("name") in ports and _is_edge(_omap(r.get("other_config")))}


def stp_switches(net):
    """Các switch đang chạy STP của mạng; rỗng nếu topo không khai báo STP."""
    return [s for s in net.switches if _runs_stp(s)]


def _edge_port(sw, intf):
    """Cổng nối host (hoặc nối switch lá do intent tạo) thôi tham gia STP nên chuyển tiếp ngay"""
    if _runs_stp(sw):
        sw.vsctl("set", "Port", intf.name, *edge_opts())


def attach_edge(sw, intf):
    """Thêm cổng mới vào switch đang chạy như cổng biên (không tham gia STP)."""
    sw.attach(intf)
    _edge_port(sw, intf)


def _stp_ready(sw):
    """Đã có cổng chuyển tiếp và không còn cổng nào đang nghe / học."""
    if STP_PROTO == "stp" and not sdn_managed(sw):
        out = sw.dpctl("show")
        return "STP_FORWARD" in out and "STP_LEARN" not in out
    try:
        states = parse_stp(sw.vsctl("--format=json", "--columns=name,status,rstp_status,other_config", "list", "Port"),
                           set(sw.intfNames()))
    except ValueError:
        return False
    return "forwarding" in states.values() and not any(s in _STP_WAIT for s in states.values())


def settle_stp(net, timeout=STP_TIMEOUT, only=None):
    """Mạng vừa chạy có switch bật STP (topo có vòng lặp lớp 2); only: chỉ các switch này (chi nhánh vừa mở)"""
    switches = [s for s in stp_switches(net) if only is None or s.name in only]
    if not switches:
        return 0
    for sw in switches:
        prio = [o for o in stp_bridge_opts(sw.params.get("stp_priority")) if "-priority=" in o]
        if prio:
            sw.vsctl("set", "Bridge", sw.name, *prio)
    hosts = set(net.hosts)
    waiting = []
    for link in list(net.links):
        for near, far in ((link.intf1, link.intf2), (link.intf2, link.intf1)):
            if only is not None and near.node.name not in only:
                continue
            if far.node in hosts:
                _edge_port(near.node, near)
            elif _runs_stp(near.node) and near.node not in waiting:
                waiting.append(near.node)
    t0 = time.time()
    while waiting and time.time() - t0 < timeout:
        time.sleep(0.5)
        waiting = [s for s in waiting if not _stp_ready(s)]
    return None if waiting else round(time.time() - t0, 1)


_DPCTL_STP = {"STP_FORWARD": "forwarding", "STP_BLOCK": "blocking", "STP_LEARN": "learning", "STP_LISTEN": "listening"}


def parse_dpctl_stp(text, ports):
    """Kết quả 'ovs-ofctl show' -> {cổng: trạng thái STP} (dự phòng khi OVSDB chưa có stp_state)."""
    out, cur = {}, None
    for line in (text or "").splitlines():
        m = re.match(r"\s*\d+\(([^)]+)\):", line)
        if m:
            cur = m.group(1)
            continue
        m = re.match(r"\s*state:\s*(.*)", line)
        if m and cur in ports:
            st = next((v for k, v in _DPCTL_STP.items() if k in m.group(1)), None)
            if st:
                out[cur] = st
    return out


def parse_bridge_status(text):
    """Kết quả 'ovs-vsctl get Bridge X status' ({k="v", ...}) -> dict."""
    return {k: v for k, v in re.findall(r'([\w-]+)="?([^",}]*)"?', text or "")}


def stp_view(net):
    """Trạng thái STP của mọi switch đang chạy STP: [{switch, bridge, root, ports: {cổng: trạng thái}, edge: {cổng biên: up / down}}]."""
    out = []
    for sw in stp_switches(net):
        names = set(sw.intfNames())
        try:
            port_text = sw.vsctl("--format=json", "--columns=name,status,rstp_status,other_config", "list", "Port")
            ports = parse_stp(port_text, names)
        except ValueError:
            port_text, ports = "", {}
        try:
            edge = parse_edge(port_text, sw.vsctl("--format=json", "--columns=name,link_state", "list", "Interface"), names)
        except ValueError:
            edge = {}
        if not ports and not sdn_managed(sw):
            try:
                ports = parse_dpctl_stp(sw.dpctl("show"), names)
            except Exception:
                ports = {}
        status = parse_bridge_status(sw.vsctl("get", "Bridge", sw.name, "status"))
        if STP_PROTO == "rstp":
            status.update(parse_bridge_status(sw.vsctl("get", "Bridge", sw.name, "rstp_status")))
        out.append({"switch": sw.name, "bridge": status.get("stp_bridge_id") or status.get("rstp_bridge_id"),
                    "root": status.get("stp_designated_root") or status.get("rstp_root_id"), "ports": ports, "edge": edge,
                    "proto": STP_PROTO})
    return out


def setup_bonds(net):
    """Gộp các liên kết switch–switch khai báo cùng lag=... (params1 / params2 trong file topo) thành một cổng bond LACP"""
    out = {}
    stp_names = {s.name for s in net.switches if getattr(s, "stp", False) or _runs_stp(s)}
    for sw in net.switches:
        groups = {}
        for intf in sw.intfList():
            lag = (getattr(intf, "params", None) or {}).get("lag")
            if lag is not None and intf.link is not None:
                groups.setdefault(services.check_lag(lag), []).append(intf)
        sw.bonds = {}
        for lag, intfs in sorted(groups.items()):
            peers = {(i.link.intf2 if i.link.intf1 is i else i.link.intf1).node.name for i in intfs}
            if len(intfs) < 2 or len(peers) != 1:
                raise ValueError(f"{sw.name}: nhóm gộp kênh {lag} cần ít nhất hai liên kết tới cùng một switch")
            if sw.name in stp_names:
                raise ValueError(f"{sw.name}: Open vSwitch không chạy STP trên cổng gộp kênh; chỉ gộp kênh ở vùng không bật STP")
            bond = services.bond_name(sw.name, lag)
            members = [(i.name, sw.ports.get(i)) for i in intfs]
            err = (sw.vsctl(*services.bond_argv(sw.name, bond, members)) or "").strip()
            if "ovs-vsctl:" in err:
                raise ValueError(f"{sw.name}: không gộp được kênh {lag}: {err}")
            sw.bonds[bond] = [i.name for i in intfs]
        if sw.bonds:
            out[sw.name] = dict(sw.bonds)
    return out


def bond_dev(name):
    """Tên cổng LAN gộp (active-backup) của router có hai dây LAN"""
    return f"{name}-bond0"


def lan_dev(node):
    """Cổng đang mang IP phía LAN của router: cổng gộp nếu có hai dây LAN, không thì cổng đầu"""
    bond = getattr(node, "lan_bond", None)
    return bond["dev"] if bond else node.defaultIntf().name


def lan_bond_commands(dev, ports, ip):
    """Lệnh gộp các cổng LAN ports (dây chính đứng đầu) thành cổng active-backup dev mang địa chỉ ip"""
    cmds = [["ip", "link", "add", dev, "type", "bond", "mode", "active-backup", "miimon", "100", "updelay", str(BOND_BACK_MS)]]
    for p in ports:
        cmds += [["ip", "link", "set", p, "down"], ["ip", "addr", "flush", "dev", p], ["ip", "link", "set", p, "master", dev]]
    return cmds + [["ip", "link", "set", dev, "type", "bond", "primary", ports[0]], ["ip", "addr", "replace", ip, "dev", dev],
                   ["ip", "link", "set", dev, "up"]]


def setup_lan_bonds(net):
    """Gộp dây LAN chính với dây dự phòng (params standby=True) của router thành một cổng active-backup -> {router: {dev, ports, switches} hoặc {error}}"""
    out = {}
    for node in net.hosts:
        spare = [i for i in node.intfList() if (getattr(i, "params", None) or {}).get("standby") and i.link is not None]
        if not spare:
            continue
        main = node.defaultIntf()
        if len(spare) != 1 or main is None or main.link is None or not main.IP():
            raise ValueError(f"{node.name}: dây LAN dự phòng (standby=True) cần đúng một dây, bên cạnh dây LAN chính có IP")
        dev, ip, ports = bond_dev(node.name), f"{main.IP()}/{main.prefixLen}", [main.name, spare[0].name]
        _run_in(node, ["modprobe", "bonding", "max_bonds=0"])
        err = next((e for e in (_run_in(node, argv) for argv in lan_bond_commands(dev, ports, ip)) if e), None)
        if err:
            for argv in (["ip", "link", "del", dev], ["ip", "addr", "replace", ip, "dev", main.name], ["ip", "link", "set", main.name, "up"],
                         ["ip", "link", "set", spare[0].name, "down"]):
                _run_in(node, argv)
            out[node.name] = {"error": err}
            continue
        node.lan_bond = {"dev": dev, "ports": ports, "switches": [_peer(main).name, _peer(spare[0]).name]}
        GONE_MACS[str(spare[0].mac).lower()] = time.time()
        spare[0].mac = main.mac
        main.updateIP = lambda ip=main.IP(): ip
        out[node.name] = dict(node.lan_bond)
    return out


def bond_members(net):
    """{cổng thành viên: cổng bond} của mọi switch có gộp kênh."""
    return {m: b for s in getattr(net, "switches", None) or () for b, ms in (getattr(s, "bonds", None) or {}).items() for m in ms}


def _switch(net, name):
    """Switch theo tên trên mạng đang chạy, không có thì ValueError"""
    sw = next((s for s in net.switches if s.name == name), None)
    if sw is None:
        raise ValueError(f"Mạng đang chạy không có switch {name}")
    return sw


def add_node(net, op):
    """Thêm switch (add_switch) hoặc host (add_host) vào mạng đang chạy."""
    name = op["name"]
    if name in net:
        raise ValueError(f"Đã có thiết bị tên {name} trong mạng")
    if op["op"] == "add_switch":
        up = _switch(net, op["uplink"])
        extra = {}
        if net.controllers and not sdn_managed(up):
            from mininet.node import OVSBridge

            extra["cls"] = OVSBridge
        sw = net.addSwitch(name, dpid=op["dpid"], **extra)
        link = net.addLink(sw, up)
        sw.start(net.controllers)
        up.attach(link.intf2)
        _edge_port(up, link.intf2)
    else:
        sw = _switch(net, op["attach"])
        h = net.addHost(name, ip=op["ip"])
        link = net.addLink(h, sw)
        sw.attach(link.intf2)
        _edge_port(sw, link.intf2)
        h.configDefault()
        offload_off(h)


def live_fdb(fdb, now=None):
    """Bảng MAC của các switch, bỏ mục còn sót của thiết bị mà hệ thống đã gỡ"""
    now = now or time.time()
    return {sw: [e for e in rows if e.get("age") is None or now - e["age"] > GONE_MACS.get(e["mac"], 0) + 2] for sw, rows in fdb.items()}


def del_node(net, name):
    """Gỡ thiết bị khỏi mạng đang chạy (không có thì thôi)."""
    if name not in net:
        return
    node = net.get(name)
    macs = [str(i.mac).lower() for i in node.intfList() if getattr(i, "mac", None)]
    for link in [l for l in list(net.links) if node in (l.intf1.node, l.intf2.node)]:
        other = link.intf2 if link.intf1.node is node else link.intf1
        if other.node in net.switches:
            try:
                other.node.detach(other)
            except Exception:
                pass
        net.delLink(link)
    net.delNode(node)
    GONE_MACS.update(dict.fromkeys(macs, time.time()))


def topo_gateway(node):
    """Gateway trong defaultRoute của host lúc dựng mạng ("via 10.1.0.1" -> "10.1.0.1"); không khai báo -> None"""
    dr = str(getattr(node, "params", {}).get("defaultRoute") or "").split()
    return dr[dr.index("via") + 1] if "via" in dr[:-1] else None


def set_ip(net, host, ip):
    """Đặt IP cho một host bằng lệnh ip, bỏ IP cũ trên cổng; IP mới cùng dải gateway của file topo thì đặt lại tuyến mặc định (kernel xóa tuyến này khi bỏ IP cũ)"""
    node = net.get(host)
    intf = node.defaultIntf()
    if intf is None or not ip or "/" not in ip:
        node.setIP(ip)
        return
    old, dev = read_ip(net, host), lan_dev(node)
    if old and old != ip:
        node.pexec(["ip", "addr", "del", old, "dev", dev])
    node.pexec(["ip", "addr", "replace", ip, "dev", dev])
    node.pexec(["ip", "link", "set", "dev", dev, "up"])
    intf.ip, intf.prefixLen = ip.split("/")[0], int(ip.split("/")[1])
    gw = topo_gateway(node)
    try:
        same = gw is not None and ipaddress.ip_address(gw) in ipaddress.ip_interface(ip).network
    except ValueError:
        same = False
    if same:
        node.pexec(["ip", "route", "replace", "default", "via", gw, "dev", dev])


def fix_host32(net):
    """Đặt lại bằng lệnh ip các địa chỉ /32 Mininet đã đặt lúc dựng mạng (ifconfig biến /32 thành mặt nạ 0.0.0.0, sinh tuyến 0.0.0.0/0 nối thẳng) -> các cổng đã sửa"""
    fixed = []
    for node in net.hosts:
        for intf in node.intfList():
            if intf.ip and str(intf.prefixLen) == "32" and intf.name != "lo":
                node.pexec(["ip", "addr", "flush", "dev", intf.name])
                node.pexec(["ip", "addr", "add", f"{intf.ip}/32", "dev", intf.name])
                fixed.append(intf.name)
    return fixed


def is_foreign(node):
    """Thiết bị cắm vào mạng mà chưa được duyệt, hoặc thuộc chi nhánh đang dựng / đang gỡ, nên hệ thống chưa quản lý"""
    if getattr(node, "building", False):
        return True
    return (getattr(node, "onboard", None) or {}).get("state") in ("pending", "rejected")


def _peer(intf):
    """Nút ở đầu kia liên kết của một cổng (None nếu cổng không nối liên kết nào)."""
    link = getattr(intf, "link", None)
    if link is None:
        return None
    return (link.intf2 if link.intf1 is intf else link.intf1).node


def uplink_ports(net, host_ports):
    """{switch: [cổng đường lên]} — cổng của switch nối tới switch khác hoặc router"""
    out = {}
    for sw in net.switches:
        if is_foreign(sw):
            continue
        ports = [i.name for i in getattr(sw, "intfList", lambda: [])() if i.name != "lo" and i.name not in host_ports
                 and not is_foreign(_peer(i))]
        if ports:
            out[sw.name] = sorted(ports)
    return out


def core_switch(net, exclude=(), within=None):
    """Switch lõi để nối router gateway: switch ở tâm mạng (within: chỉ xét các switch này, ví dụ một miền lớp 2)"""
    names = {s.name for s in net.switches if s.name not in exclude and (within is None or s.name in within)}
    if not names:
        raise ValueError("Mạng đang chạy không có switch để nối router gateway")
    nbr = {n: set() for n in names}
    for link in net.links:
        a, b = link.intf1.node.name, link.intf2.node.name
        if a in names and b in names and a != b:
            nbr[a].add(b)
            nbr[b].add(a)

    def ecc(start):
        """Độ lệch tâm của switch trong đồ thị (phạt nếu không tới được hết)"""
        dist, todo = {start: 0}, [start]
        for x in todo:
            for y in nbr[x] - dist.keys():
                dist[y] = dist[x] + 1
                todo.append(y)
        return max(dist.values()) + len(names) * (len(names) - len(dist))

    return min(names, key=lambda n: (ecc(n), "core" not in n.lower(), -len(nbr[n]), _natural(n)))


def _natural(name):
    """Khóa sắp xếp tự nhiên cho tên thiết bị (h2 trước h10)"""
    m = re.match(r"([A-Za-z_\-]*)(\d*)$", name)
    return (m.group(1), int(m.group(2) or 0), name) if m else (name, 0, name)


def add_gateway(net, switch):
    """Tạo router gateway (gateway.ROUTER) nối vào switch bằng cổng không gắn tag (trunk mọi VLAN)"""
    name = gateway.ROUTER
    if name in net:
        raise ValueError(f"Đã có thiết bị tên {name} trong mạng")
    sw = _switch(net, switch)
    h = net.addHost(name, ip=None, role="gateway")
    link = net.addLink(h, sw)
    sw.attach(link.intf2)
    _edge_port(sw, link.intf2)
    for argv in gateway.router_setup():
        e = _run_in(h, argv)
        if e:
            raise ValueError(e)


TC_KEYS = ("bw", "delay", "jitter", "loss", "max_queue_size")


def wan_model(net, roles):
    """Mô hình SD-WAN (xem ibn/adapters/router.py) đọc từ mạng đang chạy"""
    if not roles["routers"]:
        return None
    model = _wan_sites(net, roles)
    isp = roles.get("internet")
    if isp:
        gw = {}
        for intf in net.get(isp).intfList():
            if intf.link is None or not intf.IP():
                continue
            far = intf.link.intf2 if intf.link.intf1 is intf else intf.link.intf1
            wan = roles["wans"].get(far.node.name)
            if wan in router.DIA_WANS:
                gw[wan] = intf.IP()
        if gw:
            model["internet"] = {"node": isp, "gw": gw}
    providers = wan_providers(net, roles, model)
    if providers:
        model["providers"] = providers
    trust = firewall.trust_nets(model["sites"], [(a, net.get(h).IP()) for h, a in sorted((roles.get("aliases") or {}).items()) if h in net])
    if trust:
        model["trust"] = trust
    return model


def wan_providers(net, roles, model):
    """Router nhà mạng (nút wan=... không phải switch) -> {tên: {wan, uplink (đường lên nút Internet), blocks (dải /24 chứa IP WAN của các site)}}"""
    out = {}
    switches = {s.name for s in net.switches}
    for name, w in sorted((roles.get("wans") or {}).items()):
        if name in switches or name not in net:
            continue
        up = None
        for intf in net.get(name).intfList():
            far = _peer_intf(intf)
            if far is not None and far.node.name == roles.get("internet") and intf.IP() and far.IP():
                up = {"dev": intf.name, "ip": intf.IP(), "via": far.IP()}
        blocks = sorted({str(ipaddress.ip_interface(f"{s['wans'][w]['ip']}/{router.UNDERLAY_BLOCK}").network)
                         for s in model["sites"].values() if s["wans"].get(w, {}).get("switch") == name})
        out[name] = {"wan": w, "uplink": up, "blocks": blocks}
    return out


def _peer_intf(intf):
    """Cổng ở đầu kia liên kết của một cổng (None nếu cổng không nối liên kết nào)."""
    link = getattr(intf, "link", None)
    if link is None:
        return None
    return link.intf2 if link.intf1 is intf else link.intf1


def router_ports(node, wans):
    """Cổng có IP của một router -> (cổng phía LAN theo số cổng [{dev, ip, switch, zone}], {loại WAN: {dev, ip, switch, bw}})"""
    lans, out = [], {}
    bond = getattr(node, "lan_bond", None) or {"ports": ()}
    for intf in node.intfList():
        if intf.link is None or not intf.IP():
            continue
        far = intf.link.intf2 if intf.link.intf1 is intf else intf.link.intf1
        params = getattr(intf, "params", None) or {}
        if params.get("transit"):
            continue
        wan = wans.get(far.node.name)
        if wan:
            out[wan] = router.wan_entry(wan, intf.name, intf.IP(), far.node.name, far.IP(), params.get("overlay"), params.get("bw"))
        else:
            both = intf.name in bond["ports"]
            lans.append({"dev": bond["dev"] if both else intf.name, "ip": f"{intf.IP()}/{intf.prefixLen}", "switch": far.node.name,
                         "zone": params.get("zone"), **({"standby": bond["switches"][1]} if both else {})})
    return lans, out


def router_lans(node, roles):
    """Như router_ports, thêm cổng con VLAN dựng sẵn (segments) sau các cổng LAN thật của router"""
    lans, wans = router_ports(node, roles["wans"])
    r = roles["routers"].get(node.name) or {}
    segs = r.get("segments")
    if lans and segs:
        lans = lans + (l3core.routed_entries(lans[0], segs) if r.get("l3core") else vlans.entries(lans[0], segs))
    return lans, wans


def router_zones(node, roles):
    """Dải phía LAN ({"nets"}) và, nếu router khai báo vùng an ninh, {"zones", "vips"} của một router biên đang chạy."""
    lans, _ = router_lans(node, roles)
    return firewall.site_zones(lans, roles["routers"].get(node.name, {}).get("vips")) if lans else {}


def wan_site(net, roles, name):
    """Một site của wan_model: router biên name, cổng nối switch nhà mạng là cổng WAN"""
    r = roles["routers"][name]
    lans, wans = router_lans(net.get(name), roles)
    if not lans or not wans:
        raise ValueError(f"Router {name} phải có một cổng LAN và ít nhất một cổng WAN có IP")
    lan = lans[0]["ip"]
    site = {"router": name, "hub": r["hub"], "lan": router.lan_of(lan), "gw": lan.split("/")[0],
            "lan_dev": lans[0]["dev"], "wans": wans, **firewall.site_zones(lans, r.get("vips"))}
    if (r.get("ha") or {}).get("backup"):
        site.update(_ha_site(net, roles, name, site))
    if r.get("l3core"):
        site["l3"] = {"cores": l3core.site_part(r["l3core"], roles, net), "segments": [dict(s) for s in r["segments"]],
                      "vip": l3core.VIP, "edge_gw": site.get("vip") or site["gw"]}
        site["cores"] = list(r["l3core"])
    return site


def transit_link(node):
    """Liên kết nối thẳng hai router biên cùng site (OSPF) nhìn từ node -> {dev, ip, peer, peer_dev, peer_ip, net} hoặc None"""
    for intf in node.intfList():
        far = _peer_intf(intf)
        if far is not None and (getattr(intf, "params", None) or {}).get("transit") and intf.IP() and far.IP():
            return {"dev": intf.name, "ip": intf.IP(), "peer": far.node.name, "peer_dev": far.name, "peer_ip": far.IP(),
                    "net": str(ipaddress.ip_interface(f"{intf.IP()}/{intf.prefixLen}").network)}
    return None


def _ha_site(net, roles, name, site):
    """Phần dự phòng của site có hai router biên: gateway ảo, đường WAN của router dự phòng, liên kết transit"""
    r = roles["routers"][name]
    b = r["ha"]["backup"]
    if b not in net:
        raise ValueError(f"Không thấy router dự phòng {b} của {name}")
    blans, bwans = router_ports(net.get(b), roles["wans"])
    tr = transit_link(net.get(name))
    if not blans or tr is None or tr["peer"] != b:
        raise ValueError(f"Router dự phòng {b} phải nối LAN và nối thẳng {name} bằng liên kết transit=True")
    clash = sorted(set(bwans) & set(site["wans"]))
    if clash:
        raise ValueError(f"{name} và {b} cùng nối đường {', '.join(clash)}: mỗi đường WAN chỉ nối một router của site")
    vip = r["ha"]["vip"]
    by_switch = {e.get("switch"): e["dev"] for e in blans[1:]}
    zone_devs = {z["dev"]: by_switch[z["switch"]] for z in site.get("zones") or ()
                 if z.get("dev") != site["lan_dev"] and z.get("vlan") is None and not z.get("routed") and z.get("switch") in by_switch}
    out = {"wans": {**site["wans"], **{w: {**v, "router": b} for w, v in bwans.items()}},
           "vip": str(ipaddress.ip_network(site["lan"]).network_address + vip),
           "ha": {"backup": b, "priority": r["ha"]["priority"], "backup_priority": roles["backups"][b]["priority"], "vip": vip,
                  "transit": tr, "lan_dev": blans[0]["dev"], "switch": blans[0].get("switch"),
                  "host": ha.host_index(blans[0]["ip"].split("/")[0], site["lan"]), "zone_devs": zone_devs}}
    if site.get("zones"):
        vz = {z["zone"] for z in ha.vrrp_zones({**site, **out})}
        out["zones"] = [{**z, "vip": str(ipaddress.ip_network(z["net"]).network_address + vip)} if z["zone"] in vz else z
                        for z in site["zones"]]
    return out


def access_ports(net, access):
    """{cổng switch nối host: VLAN} của các host khai báo vlan=... (cổng access)."""
    out = {}
    for name, vlan in sorted(access.items()):
        intf = net.get(name).defaultIntf() if name in net else None
        link = getattr(intf, "link", None)
        if link is None:
            raise ValueError(f"{name} khai báo vlan={vlan} nhưng không nối switch nào")
        far = link.intf2 if link.intf1 is intf else link.intf1
        if far.node not in net.switches:
            raise ValueError(f"{name} khai báo vlan={vlan} nhưng đầu kia không phải switch")
        out[far.name] = vlan
    return out


def setup_vlans(net, roles, exec_fn):
    """VLAN dựng sẵn: gắn VLAN access cho cổng nối host (một giao dịch OVSDB) và tạo cổng con gateway trên router -> {"access", "segments"}"""
    ports = access_ports(net, roles.get("vlans") or {})
    errors = []
    if ports:
        code, out = exec_fn(vlans.tag_argv(ports))
        if code != 0:
            raise ValueError(f"Không gắn được VLAN access: {out or 'mã lỗi ' + str(code)}")
    count = 0
    for name, r in sorted(roles["routers"].items()):
        segs = r.get("segments") or ()
        if not segs:
            continue
        if r.get("l3core"):
            for c in r["l3core"]:
                node = net.get(c)
                for argv in l3core.svi_commands(node.defaultIntf().name, roles["cores"][c]["host"], segs):
                    e = _run_in(node, argv)
                    if e and not (argv[2] == "add" and vlans.exists_error(e)):
                        errors.append(e)
                count += len(segs)
            continue
        node = net.get(name)
        dev = lan_dev(node)
        for seg in segs:
            for argv in vlans.subif_commands(dev, seg):
                e = _run_in(node, argv)
                if e and not (argv[2] == "add" and vlans.exists_error(e)):
                    errors.append(e)
            count += 1
    for name, b in sorted((roles.get("backups") or {}).items()):
        if roles["routers"][b["peer"]].get("l3core"):
            continue
        segs = roles["routers"][b["peer"]].get("segments") or ()
        node, peer = net.get(name), net.get(b["peer"])
        lan = f"{peer.IP()}/{peer.defaultIntf().prefixLen}"
        for argv in ha.backup_subifs(node.defaultIntf().name, ha.host_index(node.IP(), lan), segs):
            e = _run_in(node, argv)
            if e and not (argv[2] == "add" and vlans.exists_error(e)):
                errors.append(e)
        count += len(segs)
    if errors:
        raise ValueError("Không tạo được cổng con VLAN: " + "; ".join(errors[:3]))
    return {"access": len(ports), "segments": count}


def _wan_sites(net, roles):
    """{"hub", "sites"} của wan_model: mỗi router biên một site"""
    sites, hub = {}, None
    for name, r in roles["routers"].items():
        sites[r["site"]] = wan_site(net, roles, name)
        if r["hub"]:
            hub = r["site"]
    return {"hub": hub, "sites": sites}


def _run_in(node, argv):
    """Chạy một lệnh (không qua shell) trong namespace của router -> thông báo lỗi hoặc None."""
    out, err, code = node.pexec(argv)
    return None if code == 0 else f"{node.name}: {' '.join(argv)}: {(err or out).strip() or 'mã lỗi ' + str(code)}"


_PROXY_SYSCTL = re.compile(r"^net\.ipv4\.conf\.[A-Za-z0-9_/-]{1,15}\.(?:proxy_arp=[01]|rp_filter=1)$")
_PROXY_READ = re.compile(r"^net\.ipv4\.conf\.[A-Za-z0-9_/-]{1,15}\.proxy_arp$")


def offload_off(node):
    """Tắt TSO / GSO trên cổng của host để bộ giới hạn băng thông của switch chạy đúng mức -> lỗi hoặc None"""
    host = node.name
    intf = node.defaultIntf()
    if intf is None:
        return None
    argv = ["ethtool", "-K", intf.name, "tso", "off", "gso", "off"]
    try:
        out, err, code = node.pexec(argv)
    except OSError as e:
        return f"{host}: {' '.join(argv)}: {e}"
    return None if code == 0 else f"{host}: {' '.join(argv)}: {(err or out).strip() or 'mã lỗi ' + str(code)}"


def ping_from(net, name, ip, dev=None, timeout=1):
    """Một gói ping từ nút name tới ip (ra cổng dev nếu có) -> True khi có trả lời"""
    argv = ["ping", "-n", "-q", "-c", "1", "-W", str(int(timeout))] + (["-I", dev] if dev else []) + [ip]
    _, _, code = net.get(name).pexec(argv)
    return code == 0


def run_in(net, name, argv):
    """Chạy một lệnh ip / bridge / iptables, hoặc ghi / đọc proxy_arp, bật uRPF bằng sysctl (không qua shell) trong namespace của router name"""
    if argv[0] not in ("ip", "bridge", "iptables", "sysctl") or (
            argv[0] == "sysctl" and not (len(argv) == 3 and ((argv[1] == "-qw" and _PROXY_SYSCTL.match(argv[2]))
                                                            or (argv[1] == "-n" and _PROXY_READ.match(argv[2]))))):
        return 1, "không được phép"
    out, err, code = net.get(name).pexec(argv)
    return code, (out if code == 0 else (err or out)).strip()


def route_paths(net, model, queries):
    """Kiểm chứng đường đi: với mỗi truy vấn {site, peer, proto?, port?} hỏi kernel router của site"""
    out = []
    for q in queries:
        code, text = run_in(net, model["sites"][q["site"]]["router"],
                            router.route_get_argv(model, q["site"], q["peer"], q.get("proto"), q.get("port")))
        out.append({**q, "wan": router.parse_route_get(text, model, q["site"]) if code == 0 else None,
                    "table": router.parse_route_table(text) if code == 0 else None,
                    **({} if code == 0 else {"error": text})})
    return out


def setup_routers(net, model, only=None):
    """Dựng định tuyến nền cho các router SD-WAN (router.base_commands), tường lửa vùng nếu router khai báo vùng, rồi uRPF / CoPP / DSCP; only: chỉ các router này."""
    errors = []
    walls = {name: firewall.commands(view, model) + services.router_commands(view, model)
             for s in model["sites"].values() for name, view in ha.views(s)}
    for name, cmds in router.base_commands(model).items():
        if only is not None and name not in only:
            continue
        node = net.get(name)
        for argv in cmds + walls.get(name, []):
            e = _run_in(node, argv)
            if e and not (argv[:3] == ["ip", "link", "add"] and vlans.exists_error(e)) and argv[:3] != ["ip", "rule", "del"]:
                errors.append(e)
    for s in model["sites"].values():
        for core in l3core.cores_of(s):
            if (only is not None and core["name"] not in only) or core["name"] not in net:
                continue
            node = net.get(core["name"])
            for argv in l3core.base_commands(s, core) + firewall.commands(l3core.firewall_view(s, core), model):
                e = _run_in(node, argv)
                if e:
                    errors.append(e)
    return errors


def fabric_model(net, roles):
    """Mô hình VXLAN Fabric (xem ibn/adapters/fabric.py) đọc từ mạng đang chạy"""
    roles = roles.get("fabric") or {}
    if not roles:
        return None
    spines = {n: {"links": []} for n, r in roles.items() if r["role"] == "spine"}
    vteps = {}
    for name, r in roles.items():
        node = net.get(name)
        if r["role"] == "vtep":
            vteps[name] = {"leaf": None, "loopback": r["loopback"], "access_dev": None, "vlans": list(r["vlans"]),
                           "uplinks": []}
        for intf in node.intfList():
            if intf.link is None:
                continue
            far = intf.link.intf2 if intf.link.intf1 is intf else intf.link.intf1
            peer = far.node.name
            if peer in roles:
                if roles[peer]["role"] == r["role"]:
                    raise ValueError(f"Fabric chỉ nối spine – VTEP, không nối {name} – {peer}")
                if not intf.IP() or not far.IP():
                    raise ValueError(f"Liên kết underlay {name} – {peer} phải khai báo IP ở cả hai đầu")
                if r["role"] == "spine":
                    spines[name]["links"].append({"dev": intf.name, "ip": intf.IP(), "peer": peer, "peer_ip": far.IP()})
                else:
                    vteps[name]["uplinks"].append({"dev": intf.name, "ip": intf.IP(), "peer": peer, "peer_ip": far.IP(),
                                                   "peer_dev": far.name})
            elif r["role"] == "vtep" and peer in {s.name for s in net.switches}:
                if vteps[name]["access_dev"]:
                    raise ValueError(f"VTEP {name} chỉ nối một switch leaf")
                vteps[name].update(leaf=peer, access_dev=intf.name)
    for name, vt in vteps.items():
        if not vt["access_dev"] or not vt["uplinks"]:
            raise ValueError(f"VTEP {name} phải nối một switch leaf và ít nhất một spine")
    return {"spines": spines, "vteps": vteps}


def setup_fabric(net, model, only=None, overlay=True):
    """Dựng underlay (và overlay nếu overlay=True) của fabric; only: chỉ các nút này."""
    errors, count = [], 0
    for cmds in (fabric.underlay_commands(model),) + ((fabric.overlay_commands(model),) if overlay else ()):
        for name, argvs in cmds.items():
            if only is not None and name not in only:
                continue
            node = net.get(name)
            for argv in argvs:
                count += 1
                e = _run_in(node, argv)
                if e:
                    errors.append(e)
    return errors, count


def measure_wan(net, model, count=10, interval=0.2, pairs=()):
    """Đo SLA mọi đường WAN (router.probe_targets: chi nhánh – trụ sở, và các cặp chi nhánh trong pairs) CÙNG LÚC"""
    procs = []
    for site, peer, wan, rname, ip in router.probe_targets(model, pairs):
        p = net.get(rname).popen(router.ping_argv(ip, count, interval), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        procs.append((site, peer, wan, rname, ip, p))
    out = []
    for site, peer, wan, rname, ip, p in procs:
        try:
            text = p.communicate(timeout=count * interval + 5)[0]
        except subprocess.TimeoutExpired:
            p.kill()
            text = p.communicate()[0]
        text = text.decode(errors="replace") if isinstance(text, bytes) else text
        try:
            r = router.parse_ping(text)
        except ValueError:
            r = {"sent": count, "received": 0, "loss": 100.0, "latency": None, "jitter": None}
        out.append({"site": site, "peer": peer, "wan": wan, "router": rname, "target": ip, "up": r["received"] > 0, **r})
    return out


def dia_check(net, model, count=3, interval=0.2):
    """Ra Internet trực tiếp (DIA) tại từng site, CÙNG LÚC: hỏi kernel router đường tới máy chủ công cộng mô phỏng"""
    procs = []
    for site, s in sorted(model["sites"].items()):
        node = net.get(s["router"])
        code, text = run_in(net, s["router"], ["ip", "route", "get", router.DIA_TARGET])
        route = {"wan": router.parse_route_get(text, model, site) if code == 0 else None,
                 "via": router.parse_route_via(text) if code == 0 else None}
        if code != 0:
            route["error"] = text
        p = node.popen(router.ping_argv(router.DIA_TARGET, count, interval, source=s["gw"]),
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        procs.append((site, s["router"], route, p))
    out = []
    for site, rname, route, p in procs:
        try:
            text = p.communicate(timeout=count * interval + 5)[0]
        except subprocess.TimeoutExpired:
            p.kill()
            text = p.communicate()[0]
        text = text.decode(errors="replace") if isinstance(text, bytes) else text
        try:
            res = router.parse_ping(text)
        except ValueError:
            res = {"sent": 0, "received": 0, "loss": 100.0, "latency": None, "jitter": None}
            route.setdefault("error", (text or "").strip()[:200] or "ping không chạy được")
        out.append({"site": site, "router": rname, **route, **res, "ok": res["received"] > 0})
    return out


def ping_pairs(pairs, count=5, interval=0.2):
    """Ping thật từng cặp (host nguồn, host đích) CÙNG LÚC (giống measure_wan): thời gian đo bằng một lần ping."""
    procs = [(a, b, a.popen(router.ping_argv(b.IP(), count, interval), stdout=subprocess.PIPE, stderr=subprocess.STDOUT))
             for a, b in pairs]
    out = []
    for a, b, p in procs:
        try:
            text = p.communicate(timeout=count * interval + 5)[0]
        except subprocess.TimeoutExpired:
            p.kill()
            text = p.communicate()[0]
        text = text.decode(errors="replace") if isinstance(text, bytes) else text
        try:
            r = router.parse_ping(text)
        except ValueError:
            r = {"sent": count, "received": 0, "loss": 100.0, "latency": None, "jitter": None}
        out.append({"src": a.name, "dst": b.name, **r})
    return out


PING_WORKERS = 48
PING_BUDGET_S = 150
BW_PORT = 5099
BW_WARMUP_S = 1


def ping_once(src, dst):
    """Một gói ping src -> dst, chờ tối đa 1 giây -> có trả lời không"""
    p = src.popen(["ping", "-c", "1", "-W", "1", dst.IP()], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        return p.wait(timeout=5) == 0
    except subprocess.TimeoutExpired:
        p.kill()
        p.wait()
        return False


def ping_all(hosts, workers=PING_WORKERS, budget=PING_BUDGET_S):
    """Ping mọi cặp máy, nhiều cặp cùng lúc, dừng khi hết budget giây -> (phần trăm mất, bảng kết quả dạng chữ)"""
    end = time.time() + budget

    def one(pair):
        """Ping một cặp, None nếu đã hết giờ"""
        return ping_once(*pair) if time.time() < end else None

    pairs = [(a, b) for a in hosts for b in hosts if a is not b]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        res = dict(zip(((a.name, b.name) for a, b in pairs), pool.map(one, pairs)))
    done = [v for v in res.values() if v is not None]
    loss = round(100 * done.count(False) / len(done), 1) if done else None
    mark = {True: "{}", False: "X", None: "?"}
    lines = [f"{a.name} -> " + " ".join(mark[res[a.name, b.name]].format(b.name) for b in hosts if a is not b) for a in hosts]
    lines.append(f"*** Results: {loss}% dropped ({done.count(True)}/{len(done)} received)")
    if len(done) < len(pairs):
        lines.append(f"*** Hết {budget} giây: còn {len(pairs) - len(done)} cặp chưa ping (dấu ?)")
    return loss, "\n".join(lines)


def steady_mbps(text, warmup=BW_WARMUP_S):
    """Kết quả CSV của iperf phía nhận -> Mbps trung bình các giây sau giây khởi động; None nếu không đọc được"""
    steady, total = [], None
    for row in (l.split(",") for l in (text or "").splitlines() if l.count(",") >= 8):
        try:
            a, b = (float(x) for x in row[6].split("-"))
            bps = int(row[8])
        except ValueError:
            continue
        if b - a > 1.5:
            total = bps
        elif a >= warmup - 0.01:
            steady.append(bps)
    if steady:
        return round(sum(steady) / len(steady) / 1e6, 3)
    return round(total / 1e6, 3) if total is not None else None


def measure_bandwidth(src, dst, seconds=3, warmup=BW_WARMUP_S):
    """Băng thông TCP bền vững src -> dst (Mbps, phía nhận đo) bằng iperf 2: chạy thêm warmup giây đầu rồi bỏ đi; None nếu không đo được"""
    server = dst.popen(["iperf", "-s", "-p", str(BW_PORT), "-y", "C", "-i", "1"], stdout=subprocess.PIPE,
                       stderr=subprocess.DEVNULL)
    try:
        time.sleep(0.3)
        client = src.popen(["iperf", "-c", dst.IP(), "-p", str(BW_PORT), "-t", str(seconds + warmup)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            client.wait(timeout=seconds + warmup + 5)
        except subprocess.TimeoutExpired:
            client.kill()
            client.wait()
            return None
        time.sleep(0.3)
    finally:
        server.terminate()
        try:
            text = server.communicate(timeout=5)[0]
        except subprocess.TimeoutExpired:
            server.kill()
            text = server.communicate()[0]
    text = text.decode(errors="replace") if isinstance(text, bytes) else (text or "")
    return steady_mbps(text, warmup)


def wan_links(net, model, site, wan):
    """Liên kết giữa router của site và switch nhà mạng của loại WAN đó."""
    s = model["sites"].get(site)
    if not s or wan not in s["wans"]:
        raise ValueError(f"Site {site} không có đường {router.WAN_LABELS.get(wan, wan)}")
    links = net.linksBetween(net.get(router.owner(s, wan)), net.get(s["wans"][wan]["switch"]))
    if not links:
        raise ValueError(f"Không tìm thấy liên kết WAN {wan} của site {site}")
    return links


def tc_params(link):
    """Thông số netem / băng thông đang khai báo cho một liên kết (lấy ở đầu phía router, hai đầu như nhau)."""
    return {k: v for k, v in link.intf1.params.items() if k in TC_KEYS and v is not None}


def shape_link(link, params):
    """Đặt lại netem / băng thông cho cả hai đầu liên kết (TCLink áp dụng cho cả hai chiều)."""
    for intf in (link.intf1, link.intf2):
        intf.config(**params)


def steps(ops, topo=None):
    """Thao tác thêm thiết bị và đổi IP, viết dạng lệnh gõ ở dòng mininet> (để hiển thị, ghi log, đếm số lệnh)."""
    ports = (topo or {}).get("hosts", {})
    out = []
    for o in ops:
        if o["op"] == "add_switch":
            name, up = o["name"], o["uplink"]
            out += [
                f"mininet> py net.addSwitch('{name}', dpid='{o['dpid']}')",
                f"mininet> py net.addLink(net['{name}'], net['{up}'])",
                f"mininet> py net['{name}'].start(net.controllers)",
                f"mininet> py net['{up}'].attach(<cổng mới nối {name}>)",
            ]
        elif o["op"] == "add_host":
            name, sw = o["name"], o["attach"]
            port = (ports.get(name) or {}).get("port") or f"<cổng mới nối {name}>"
            out += [
                f"mininet> py net.addHost('{name}', ip='{o['ip'] or '<hết địa chỉ>'}')",
                f"mininet> py net.addLink(net['{name}'], net['{sw}'])",
                f"mininet> py net['{sw}'].attach('{port}')",
                f"mininet> py net['{name}'].configDefault()",
            ]
        elif o["op"] == "set_ip":
            out.append(f"mininet> py net['{o['host']}'].setIP('{o['ip'] or '<hết địa chỉ>'}')")
        elif o["op"] == "del_node":
            out.append(f"mininet> py net.delNode(net['{o['name']}'])")
        elif o["op"] == "add_router":
            name, sw = o["name"], o["attach"]
            out += [
                f"mininet> py net.addHost('{name}', ip=None)",
                f"mininet> py net.addLink(net['{name}'], net['{sw}'])",
                f"mininet> py net['{sw}'].attach(<cổng mới nối {name}>)",
            ] + [gateway.fmt(name, a) for a in gateway.router_setup()]
    return out
