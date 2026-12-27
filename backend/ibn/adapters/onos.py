import base64
import json
import os
import re
import time
import urllib.error
import urllib.request

from . import ovs

APP = "org.netlab.ibn"
BASE_PRIORITY = 1
ARP_PRIORITY = 40001
METER_PRIORITY = 35000
METER_BURST_MIN_KB = 1000
DEFAULT_URL = "http://127.0.0.1:8181/onos/v1"
DEFAULT_OF = "127.0.0.1:6653"
ENV_FILE = os.environ.get("ONOS_ENV_FILE", "/etc/netlab/onos.env")
API_PATH = "/onos/v1"
READY_TIMEOUT = 30
GRID_WIDTH = 1000
GRID_TOP = 150
GRID_ROW = 220
GRID_HOST = 140
GRID_STAGGER = 45
ADDED_TIMEOUT = 15
PRESENT = ("PENDING_ADD", "ADDED")
_APP_RE = re.compile(r"^" + re.escape(APP) + r"\.(\d+)$")
_ETH = {"ip": "0x800", "arp": "0x806"}
_ETH_NAMES = {"0x800": "ip", "0x806": "arp", "0x86dd": "ipv6", "0x88cc": "lldp", "0x8942": "bddp"}
VIEW_APPS = ("org.onosproject.openflow", "org.onosproject.hostprovider", "org.onosproject.lldpprovider",
             "org.onosproject.fwd")


def _env(name, default=None):
    """Biến môi trường; không có thì tìm trong ENV_FILE (dòng TÊN=GIÁ_TRỊ)"""
    if os.environ.get(name):
        return os.environ[name]
    try:
        with open(ENV_FILE, encoding="utf-8") as f:
            for line in f:
                k, sep, v = line.strip().partition("=")
                if sep and k.strip() == name and not k.startswith("#"):
                    return v.strip().strip('"').strip("'")
    except OSError:
        pass
    return default


def of_address(addr=None):
    """(IP, cổng) OpenFlow để switch nối tới ONOS: addr dạng IP:PORT nếu có, không thì ONOS_OF."""
    ip, _, port = (addr or _env("ONOS_OF", DEFAULT_OF)).partition(":")
    return ip, int(port or 6653)


def device_id(dpid):
    """Mã thiết bị ONOS của switch OpenFlow: "of:" + datapath ID 16 chữ số hex."""
    return "of:" + str(dpid).lower().rjust(16, "0")


NAME_MAX = 60


def display_name(name, label=None):
    """Tên hiện trên giao diện ONOS: tên kỹ thuật, kèm tên trong file topo nếu có"""
    text = f"{name} · {label}" if label and label != name else str(name)
    return text if len(text) <= NAME_MAX else text[:NAME_MAX - 1] + "…"


def host_id(mac):
    """Mã host ONOS của một card mạng không gắn tag VLAN: "<MAC>/None"."""
    return f"{str(mac).upper()}/None"


def names_config(devices, hosts=None, grid=None):
    """Khối network configuration: tên hiển thị, kèm tọa độ lưới (locType grid) cho sơ đồ Topology của ONOS"""
    grid = grid or {}

    def basic(key, name):
        """Cấu hình basic của một switch / host"""
        b = {"name": name}
        if key in grid:
            b.update(locType="grid", gridX=grid[key][0], gridY=grid[key][1])
        return {"basic": b}

    out = {"devices": {d: basic(d, n) for d, n in devices.items()}}
    if hosts:
        out["hosts"] = {host_id(m): basic(m, n) for m, n in hosts.items()}
    return out


def _natural(name):
    """Khóa sắp xếp tự nhiên: h2 trước h10"""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", str(name))]


def _tiers(names, links):
    """Tầng của switch trên sơ đồ: core 0, distribution 1, access / leaf 2; tên khác theo số bước từ switch nhiều dây nhất"""
    adj = {n: set() for n in names}
    for a, b in links:
        if a in adj and b in adj:
            adj[a].add(b)
            adj[b].add(a)
    keyword = {}
    for n in names:
        low = n.lower()
        keyword[n] = 0 if "core" in low or "spine" in low else 1 if "dist" in low else 2 if "acc" in low or "leaf" in low else None
    tier, groups, seen = {}, [], set()
    for start in sorted(names, key=_natural):
        if start in seen:
            continue
        comp, stack = [], [start]
        seen.add(start)
        while stack:
            n = stack.pop()
            comp.append(n)
            for m in adj[n] - seen:
                seen.add(m)
                stack.append(m)
        root = min(comp, key=lambda n: (-len(adj[n]), _natural(n)))
        depth, queue = {root: 0}, [root]
        for n in queue:
            for m in sorted(adj[n], key=_natural):
                if m not in depth:
                    depth[m] = depth[n] + 1
                    queue.append(m)
        for n in comp:
            tier[n] = keyword[n] if keyword[n] is not None else depth[n]
        groups.append(sorted(comp, key=_natural))
    return tier, groups


def grid_layout(switches, links, under, width=GRID_WIDTH):
    """Vị trí trên lưới ONOS: mỗi site một cột theo số thiết bị, switch xếp theo tầng, máy dưới switch của nó -> {tên switch / MAC: (x, y)}"""
    under = {sw: sorted(hs, key=lambda h: _natural(h[0])) for sw, hs in (under or {}).items()}
    tier, groups = _tiers(list(switches), links)
    weight = [sum(1 + len(under.get(n, ())) for n in g) for g in groups]
    total, left, out = sum(weight) or 1, 0.0, {}
    for g, w in zip(groups, weight):
        span, bottom = width * w / total, max(tier[n] for n in g)
        for t in sorted({tier[n] for n in g}):
            row = [n for n in g if tier[n] == t]
            units = [max(1, len(under.get(n, ()))) for n in row]
            done, y = 0, GRID_TOP + t * GRID_ROW
            for n, u in zip(row, units):
                x0 = left + span * done / sum(units)
                slot = span * u / sum(units)
                out[n] = (round(x0 + slot / 2), y)
                hosts = under.get(n, ())
                for j, (_, mac) in enumerate(hosts):
                    hy = y + GRID_HOST + (j % 2) * GRID_STAGGER if t == bottom else y - GRID_HOST + (j % 2) * GRID_STAGGER
                    out[mac] = (round(x0 + slot * (j + 0.5) / len(hosts)), hy)
                done += u
        left += span
    return out


def app_of(intent_id):
    """Tên ứng dụng ONOS của một intent"""
    return f"{APP}.{int(intent_id)}"


def intent_of_app(app):
    """Id intent sở hữu flow theo tên app; None nếu không phải luật của intent."""
    m = _APP_RE.match(app or "")
    return int(m.group(1)) if m else None


def ours(app):
    """Flow do hệ thống này cài (flow nền hoặc luật của intent)."""
    return app == APP or intent_of_app(app) is not None


def _criteria(match):
    """"priority=P,ip,nw_src=A,nw_dst=B" (cách ovs.py viết) -> (ưu tiên, tiêu chí ONOS)."""
    prio, crit = None, []
    for f in match.split(","):
        k, _, v = f.partition("=")
        if k == "priority" and v.isdigit():
            prio = int(v)
        elif k in _ETH and not v:
            crit.append({"type": "ETH_TYPE", "ethType": _ETH[k]})
        elif k in ("nw_src", "nw_dst") and v:
            crit.append({"type": "IPV4_SRC" if k == "nw_src" else "IPV4_DST", "ip": v if "/" in v else v + "/32"})
        else:
            raise ValueError(f"Chế độ ONOS chưa hỗ trợ trường khớp {f}")
    if prio is None:
        raise ValueError("Luật thiếu priority")
    return prio, crit


def _hex(v):
    """Giá trị DPID / số -> chuỗi hex, sai thì None"""
    try:
        return hex(int(v, 16) if isinstance(v, str) else int(v))
    except (TypeError, ValueError):
        return None


def _match(flow):
    """Flow ONOS (JSON) -> trường khớp kiểu ovs.py; None nếu có tiêu chí ngoài những gì luật chặn dùng."""
    eth = {v: k for k, v in _ETH.items()}
    out = [f"priority={flow.get('priority')}"]
    for c in flow.get("selector", {}).get("criteria", []):
        t = c.get("type")
        if t == "ETH_TYPE" and _hex(c.get("ethType")) in eth:
            out.append(eth[_hex(c.get("ethType"))])
        elif t in ("IPV4_SRC", "IPV4_DST") and c.get("ip"):
            ip = c["ip"][:-3] if c["ip"].endswith("/32") else c["ip"]
            out.append(("nw_src=" if t == "IPV4_SRC" else "nw_dst=") + ip)
        else:
            return None
    return ",".join(out)


def _actions(flow):
    """Hành động theo cách viết ovs-ofctl: "drop" khi không có lệnh nào (ONOS ghi luật drop thành NOACTION)."""
    out = []
    for i in flow.get("treatment", {}).get("instructions", []):
        if i.get("type") == "OUTPUT":
            out.append(str(i.get("port")))
        elif i.get("type") == "QUEUE":
            out.append(f"set_queue:{i.get('queueId')}")
        elif i.get("type") == "METER":
            out.append(f"meter:{_mid(i.get('meterId'))}")
        elif i.get("type") != "NOACTION":
            out.append(str(i.get("type")).lower())
    return ",".join(out) or "drop"


def _criterion(c):
    """Một tiêu chí khớp của ONOS -> chữ ngắn để hiển thị"""
    t = str(c.get("type", "?"))
    if t == "ETH_TYPE":
        v = _hex(c.get("ethType"))
        return _ETH_NAMES.get(v, f"eth_type={v}")
    vals = [v for k, v in c.items() if k != "type"]
    return f"{t.lower()}={vals[0]}" if vals else t.lower()


def flow_view(f, switch_of):
    """Flow ONOS (JSON) -> dòng hiển thị ở tab Controller."""
    app = f.get("appId") or ""
    iid = intent_of_app(app)
    crit = f.get("selector", {}).get("criteria", [])
    return {"switch": switch_of.get(f.get("deviceId")), "device": f.get("deviceId"), "id": f.get("id"), "app": app,
            "owner": "base" if app == APP else "intent" if iid is not None else "onos", "intent": iid,
            "priority": f.get("priority"), "match": ", ".join(_criterion(c) for c in crit) or "mọi gói",
            "actions": _actions(f), "state": f.get("state"), "packets": f.get("packets"), "bytes": f.get("bytes")}


def _location(h):
    """Vị trí host ONOS học được: [(mã thiết bị, cổng)] — ONOS 2.x ghi "locations", bản cũ ghi "location"."""
    locs = h.get("locations") or ([h["location"]] if isinstance(h.get("location"), dict) else [])
    return [(x.get("elementId"), str(x.get("port"))) for x in locs if isinstance(x, dict)]


def ui_url(api_url):
    """Địa chỉ giao diện web của ONOS từ địa chỉ REST (…/onos/v1 -> …/onos/ui/ — thiếu dấu / cuối thì ONOS trả 404)."""
    base = api_url.rstrip("/")
    return (base[: -len(API_PATH)] if base.endswith(API_PATH) else base) + "/onos/ui/"


def summarize(apps, devices, links, hosts, flows, switch_of, api_url):
    """Gom kết quả REST của ONOS thành dữ liệu tab Controller, chỉ phần thuộc mạng đang chạy"""
    mine = set(switch_of)
    per_dev = {}
    for f in flows:
        per_dev[f.get("deviceId")] = per_dev.get(f.get("deviceId"), 0) + 1
    devs = [{"id": d.get("id"), "switch": switch_of[d.get("id")], "available": bool(d.get("available")),
             "role": d.get("role"), "sw": d.get("sw"), "protocol": (d.get("annotations") or {}).get("protocol"),
             "flows": per_dev.get(d.get("id"), 0)} for d in devices if d.get("id") in mine]
    seen = {d["id"] for d in devs}
    devs += [{"id": i, "switch": s, "available": False, "role": None, "sw": None, "protocol": None,
             "flows": per_dev.get(i, 0)}
             for i, s in switch_of.items() if i not in seen]
    pairs = {tuple(sorted((l.get("src", {}).get("device"), l.get("dst", {}).get("device")))) for l in links
             if l.get("src", {}).get("device") in mine and l.get("dst", {}).get("device") in mine}
    host_rows = []
    for h in hosts:
        locs = [(switch_of[d], p) for d, p in _location(h) if d in mine]
        if locs:
            host_rows.append({"mac": h.get("mac"), "ips": h.get("ipAddresses") or [],
                              "location": ", ".join(f"{s}/{p}" for s, p in locs)})
    return {
        "url": api_url, "ui": ui_url(api_url),
        "apps": {**{a.rsplit(".", 1)[-1]: a in apps for a in VIEW_APPS},
                 "openflow": bool(apps & {"org.onosproject.openflow", "org.onosproject.openflow-base"})},
        "devices": sorted(devs, key=lambda d: d["switch"]),
        "links": len(pairs),
        "hosts": sorted(host_rows, key=lambda h: h["location"]),
        "flows": sorted((flow_view(f, switch_of) for f in flows if f.get("deviceId") in mine),
                        key=lambda f: (f["switch"], -(f["priority"] or 0))),
    }


def foreign(devices, links, known, ports=None):
    """Thiết bị ONOS biết mà không có trong mạng đang chạy (known: mã thiết bị -> tên switch), kèm cổng nối với switch của mạng"""
    ports = ports or {}
    out = {}
    for d in devices:
        did = d.get("id")
        if not did or did in known:
            continue
        ann = d.get("annotations") or {}
        desc = ann.get("name") or ann.get("datapathDescription")
        out[did] = {"id": did, "type": d.get("type"), "available": bool(d.get("available")), "mfr": d.get("mfr"),
                    "hw": d.get("hw"), "sw": d.get("sw"), "serial": d.get("serial"), "driver": d.get("driver"),
                    "address": ann.get("managementAddress"), "protocol": ann.get("protocol"),
                    "desc": None if desc in (None, "", "None", did) else str(desc), "links": []}
    for link in links:
        if link.get("state", "ACTIVE") != "ACTIVE":
            continue
        ends = (link.get("src") or {}, link.get("dst") or {})
        for a, b in (ends, ends[::-1]):
            if a.get("device") in out and b.get("device") in known:
                port = str(b.get("port"))
                item = {"port": str(a.get("port")), "switch": known[b["device"]],
                        "iface": (ports.get(b["device"]) or {}).get(port) or port,
                        "direct": link.get("type", "DIRECT") == "DIRECT"}
                if item not in out[a["device"]]["links"]:
                    out[a["device"]]["links"].append(item)
    return sorted(out.values(), key=lambda x: x["id"])


def _flow(priority, criteria, outputs=(), device=None, queue=None, meter=None):
    """Thân flow ONOS: độ ưu tiên, điều kiện, cổng ra, meter / queue"""
    ins = (([{"type": "METER", "meterId": meter}] if meter is not None else [])
           + ([{"type": "QUEUE", "queueId": int(queue)}] if queue is not None else [])
           + [{"type": "OUTPUT", "port": p} for p in outputs])
    body = {"priority": priority, "isPermanent": True, "timeout": 0, "selector": {"criteria": criteria},
            "treatment": {"instructions": ins}}
    if device:
        body["deviceId"] = device
    return body


def _json(body):
    """JSON gọn không dấu cách"""
    return json.dumps(body, separators=(",", ":"))


def add_flow(device, intent_id, match, actions="drop"):
    """Lệnh cài flow của một intent lên switch qua ONOS: luật chặn"""
    prio, crit = _criteria(match)
    if actions == "drop":
        body = _flow(prio, crit)
    else:
        m = re.fullmatch(r"set_queue:(\d+),NORMAL", actions)
        if not m:
            raise ValueError(f"Chế độ ONOS chưa hỗ trợ hành động {actions}")
        body = _flow(prio, crit, ["NORMAL"], queue=int(m.group(1)))
    return ["onos", "POST", f"/flows/{device}?appId={app_of(intent_id)}", _json(body)]


def del_flow(device, flow_id):
    """Lệnh xóa một flow trên ONOS"""
    return ["onos", "DELETE", f"/flows/{device}/{flow_id}", ""]


def meter_ref(ip, way):
    """Nhãn của meter sắp tạo cho chiều way ("up" = host gửi đi, "down" = tới host) của host IP ip"""
    return f"@meter:{way}:{ip}"


def _meter_body(device, rate):
    """Thân meter ONOS giới hạn băng thông theo Mbps"""
    kbps = int(rate) * 1000
    return {"deviceId": device, "unit": "KB_PER_SEC", "burst": True,
            "bands": [{"type": "DROP", "rate": kbps, "burstSize": max(kbps * 8 // 10, METER_BURST_MIN_KB)}]}


_WAYS = (("up", "nw_src"), ("down", "nw_dst"))


def rate_limit(device, intent_id, ip, rate, queue=None):
    """Lệnh giới hạn băng thông rate Mbps mỗi chiều cho host IP ip (switch biên là device) qua ONOS"""
    out = []
    for way, field in _WAYS:
        ref = meter_ref(ip, way)
        prio, crit = _criteria(f"priority={METER_PRIORITY},ip,{field}={ip}")
        out.append(["onos", "POST", f"/meters/{device}", _json(_meter_body(device, rate)), ref])
        out.append(["onos", "POST", f"/flows/{device}?appId={app_of(intent_id)}",
                    _json(_flow(prio, crit, ["NORMAL"], queue=queue if way == "up" else None, meter=ref))])
    return out


def del_meter(device, meter_id):
    """Lệnh xóa một meter trên ONOS"""
    return ["onos", "DELETE", f"/meters/{device}/{meter_id}", ""]


def meters_argv():
    """Lệnh đọc mọi meter ONOS đang giữ (một lời gọi)."""
    return ["onos", "GET", "/meters", ""]


def base_flows(devices):
    """MỘT lệnh (POST hàng loạt) cài flow nền NORMAL + ARP cho các switch."""
    arp = [{"type": "ETH_TYPE", "ethType": _ETH["arp"]}]
    flows = []
    for d in devices:
        flows += [_flow(BASE_PRIORITY, [], ["NORMAL"], d), _flow(ARP_PRIORITY, arp, ["NORMAL", "CONTROLLER"], d)]
    return ["onos", "POST", f"/flows?appId={APP}", _json({"flows": flows})]


def read_argv():
    """Lệnh đọc mọi flow ONOS đang giữ (của mọi switch, một lời gọi)."""
    return ["onos", "GET", "/flows", ""]


def fmt(argv):
    """Lệnh REST dạng chữ để hiển thị và ghi log."""
    return " ".join(x for x in (argv[1], API_PATH + argv[2], argv[3] if len(argv) > 3 else "") if x)


def parse_flows(text):
    """Kết quả GET /flows -> danh sách flow (JSON) của ONOS."""
    data = json.loads(text or "{}")
    if not isinstance(data, dict) or not isinstance(data.get("flows", []), list):
        raise ValueError("kết quả GET /flows không đúng định dạng")
    return data.get("flows", [])


def base_missing(flows, devices):
    """Các switch (mã thiết bị) đang thiếu flow nền — ONOS khởi động lại thì xóa flow nó không biết."""
    have = {}
    for f in flows:
        if f.get("appId") == APP and f.get("state") in PRESENT:
            have.setdefault(f.get("deviceId"), set()).add(f.get("priority"))
    return [d for d in devices if not {BASE_PRIORITY, ARP_PRIORITY} <= have.get(d, set())]


def observed_flows(flows, switch_of, topo):
    """Luật chặn của intent đang có theo ONOS, cùng dạng ovs.observed()["flows"]: khóa ovs.flow_key"""
    host_of_ip = {h["ip"]: n for n, h in topo["hosts"].items() if h["ip"]}
    out = {}
    for f in flows:
        iid, sw = intent_of_app(f.get("appId")), switch_of.get(f.get("deviceId"))
        match = _match(f) if iid is not None and sw and f.get("state") in PRESENT and _meter_of(f) is None else None
        if match is None:
            continue
        m = dict(x.partition("=")[::2] for x in match.split(","))
        out[ovs.flow_key(sw, match)] = {"switch": sw, "match": match, "cookie": ovs.cookie(iid), "actions": _actions(f),
                                        "intent": iid, "src": host_of_ip.get(m.get("nw_src")),
                                        "dst": host_of_ip.get(m.get("nw_dst")), "ref": (f["deviceId"], f["id"])}
    return out


def fix_acl(d, have, devices):
    """Lệnh sửa một điểm lệch luật chặn (từ ovs.compare) qua ONOS -> (đợt trước, đợt sau) như ovs.fix_commands."""
    g = have["flows"].get(ovs.flow_key(d["switch"], d["match"]))
    old = [del_flow(*g["ref"])] if g and g.get("ref") else []
    if d["want"]:
        return old + [add_flow(devices.get(d["switch"], d["switch"]), d["intents"][0], d["match"], d["want"])], []
    return [], old


def _mid(v):
    """Mã meter trong JSON ONOS trả về"""
    try:
        return str(int(str(v), 16))
    except ValueError:
        return None


def _meter_of(flow):
    """Mã meter (thập phân) mà flow ONOS (JSON) gắn vào; None nếu flow không có lệnh METER."""
    for i in flow.get("treatment", {}).get("instructions", []):
        if i.get("type") == "METER":
            return _mid(i.get("meterId"))
    return None


def _queue_of(flow):
    """Queue mà flow ONOS gán, không có thì None"""
    for i in flow.get("treatment", {}).get("instructions", []):
        if i.get("type") == "QUEUE":
            return int(i.get("queueId"))
    return None


def parse_meters(text):
    """Kết quả GET /meters -> {(mã thiết bị, mã meter thập phân): meter (JSON)}."""
    data = json.loads(text or "{}")
    if not isinstance(data, dict) or not isinstance(data.get("meters", []), list):
        raise ValueError("kết quả GET /meters không đúng định dạng")
    return {(m.get("deviceId"), _mid(m.get("id"))): m for m in data.get("meters", [])}


def _meter_kbps(meter):
    """Tốc độ (kbps) của dải DROP; None nếu meter không phải kiểu hệ thống tạo (kbps, có dải DROP) hoặc đã bị gỡ."""
    if not meter or meter.get("unit") != "KB_PER_SEC" or meter.get("state") not in PRESENT:
        return None
    band = next((b for b in meter.get("bands") or [] if b.get("type") == "DROP"), None)
    return int(band["rate"]) if band and band.get("rate") is not None else None


def wanted_queues(want_flows):
    """{IP host: số hàng đợi} từ flow phân loại hàng đợi mong muốn (ovs.configured()["flows"], purpose "queue")."""
    out = {}
    for f in want_flows.values():
        if f.get("purpose") == "queue":
            m = dict(x.partition("=")[::2] for x in f["match"].split(","))
            q = re.fullmatch(r"set_queue:(\d+),NORMAL", f["actions"])
            if m.get("nw_src") and q:
                out[m["nw_src"]] = int(q.group(1))
    return out


def observed_qos(flows, meters, switch_of, topo, queues=None):
    """Giới hạn băng thông đang có theo ONOS, cùng dạng ovs.observed()["qos"] để ovs.compare so như chế độ OVS"""
    queues = queues or {}
    managed = set(switch_of.values())
    by_ip = {(h["switch"], h["ip"]): h["port"] for h in topo["hosts"].values() if h.get("ip") and h.get("port")}
    out = {h["port"]: {"police": 0, "max_rate": None, "records": []}
           for h in topo["hosts"].values() if h.get("port") and h.get("switch") in managed}
    for f in flows:
        mid, sw = _meter_of(f), switch_of.get(f.get("deviceId"))
        if mid is None or sw is None or intent_of_app(f.get("appId")) is None or f.get("state") not in PRESENT:
            continue
        crit = {c.get("type"): c.get("ip") for c in f.get("selector", {}).get("criteria", [])}
        way = "up" if crit.get("IPV4_SRC") else "down" if crit.get("IPV4_DST") else None
        ip = crit.get("IPV4_SRC") or crit.get("IPV4_DST") or ""
        ip = ip[:-3] if ip.endswith("/32") else ip
        port = by_ip.get((sw, ip)) or f"{sw}/ip {ip}"
        cur = out.setdefault(port, {"police": 0, "max_rate": None, "records": []})
        meter = meters.get((f["deviceId"], mid))
        cur["records"].append({"what": "flow", "device": f["deviceId"], "id": f["id"], "app": f.get("appId"),
                               "ip": ip, "way": way})
        if meter:
            cur["records"].append({"what": "meter", "device": f["deviceId"], "id": mid})
        kbps = _meter_kbps(meter)
        if kbps is None or f.get("priority") != METER_PRIORITY:
            continue
        if way == "up" and _queue_of(f) == queues.get(ip):
            cur["police"] = kbps
        elif way == "down":
            cur["max_rate"] = kbps * 1000
    users = {}
    for port, cur in out.items():
        for r in cur["records"]:
            if r["what"] == "meter":
                users.setdefault((r["device"], r["id"]), set()).add(port)
    for cur in out.values():
        for r in cur["records"]:
            if r["what"] == "meter" and len(users[(r["device"], r["id"])]) > 1:
                r["shared"] = True
    return out


def fix_qos(d, devices, host, queue=None):
    """Lệnh sửa một điểm lệch giới hạn băng thông (từ ovs.compare) qua ONOS"""
    recs = d.get("records") or []
    flows = [r for r in recs if r.get("what") == "flow"]
    meters = list({(r["device"], r["id"]): r for r in recs if r.get("what") == "meter" and not r.get("shared")}.values())
    drop_meters = [del_meter(r["device"], r["id"]) for r in meters]
    if d["want"] is None or not host or host.get("switch") not in devices:
        return [], [del_flow(r["device"], r["id"]) for r in flows] + drop_meters
    dev, app = devices[host["switch"]], app_of(d["intents"][0])
    stale = [del_flow(r["device"], r["id"]) for r in flows
             if (r.get("app"), r["device"], r.get("ip")) != (app, dev, host["ip"]) or r.get("way") not in ("up", "down")]
    return stale + rate_limit(dev, d["intents"][0], host["ip"], d["want"], queue), drop_meters


def _message(text):
    """Câu báo lỗi trong JSON ONOS trả về (nếu có)."""
    try:
        return json.loads(text).get("message") or text
    except (ValueError, AttributeError):
        return (text or "").strip()[:200]


class Client:
    def __init__(self, url, user, password, timeout=10):
        """Kết nối REST ONOS bằng Basic Auth"""
        self.url = url.rstrip("/")
        self.auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
        self.timeout = timeout
        self._meters = {}

    @classmethod
    def from_env(cls):
        """Tạo kết nối ONOS từ biến môi trường / file env của agent"""
        user, password = _env("ONOS_USER"), _env("ONOS_PASSWORD")
        if not user or not password:
            raise ValueError(f"Chưa có tài khoản ONOS cho netlab-agent: ghi ONOS_USER và ONOS_PASSWORD vào {ENV_FILE} "
                             "(xem README.md, mục ONOS)")
        return cls(_env("ONOS_URL", DEFAULT_URL), user, password)

    def request(self, method, path, body=None, headers=None):
        """-> (mã HTTP, nội dung trả về); headers (dict) nếu truyền vào thì nhận các header trả về."""
        data = body.encode() if body else None
        req = urllib.request.Request(self.url + path, data=data, method=method)
        req.add_header("Authorization", self.auth)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                if headers is not None:
                    headers.update(r.headers.items())
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as e:
            raise ValueError(f"Không kết nối được ONOS tại {self.url}: {getattr(e, 'reason', e)}") from None

    def run(self, argv):
        """Chạy một lệnh REST dạng argv như PlanExecutor chạy lệnh OVS -> (0, nội dung) nếu 2xx, (1, lỗi) nếu không."""
        body = argv[3] if len(argv) > 3 else None
        try:
            for ref in re.findall(r'"(@meter:[^"]+)"', body or ""):
                body = body.replace(f'"{ref}"', self._resolve(ref))
            hdrs = {} if len(argv) > 4 else None
            code, text = self.request(argv[1], argv[2], body, hdrs)
            if 200 <= code < 300 and hdrs is not None:
                self._meters[argv[4]] = (argv[2].rsplit("/", 1)[-1], self._created_meter(argv[2], hdrs))
        except ValueError as e:
            return 1, str(e)
        if 200 <= code < 300:
            return 0, text
        return 1, "sai tài khoản ONOS (HTTP 401)" if code == 401 else f"HTTP {code}: {_message(text)}"

    def _created_meter(self, path, headers):
        """Mã meter ONOS vừa cấp, lấy từ header Location (…/meters/<thiết bị>/<mã>)."""
        loc = next((v for k, v in headers.items() if k.lower() == "location"), "")
        mid = loc.rstrip("/").rsplit("/", 1)[-1]
        if not mid.isdigit():
            raise ValueError(f"ONOS tạo meter ({API_PATH}{path}) nhưng không trả mã meter (Location: {loc or 'trống'})")
        return mid

    def _resolve(self, ref):
        """Nhãn meter -> mã meter (chữ số) khi meter đã ADDED"""
        if ref not in self._meters:
            raise ValueError(f"meter {ref} chưa được tạo (lệnh tạo meter ở trước lỗi)")
        dev, mid = self._meters[ref]
        t0 = time.time()
        while True:
            m = next((x for x in self.get(f"/meters/{dev}").get("meters", []) if _mid(x.get("id")) == mid), None)
            if m and m.get("state") == "ADDED":
                return mid
            if time.time() - t0 >= ADDED_TIMEOUT:
                raise ValueError(f"meter {mid} trên {dev} chưa lên switch sau {ADDED_TIMEOUT} giây "
                                 f"(trạng thái {m.get('state') if m else 'không còn trên ONOS'})")
            time.sleep(0.5)

    def meter_id(self, ref):
        """Mã meter (chữ số) của nhãn ref đã tạo bằng run(), chờ meter lên switch (ADDED)"""
        return self._resolve(ref)

    def get(self, path):
        """GET REST ONOS -> JSON, lỗi thì ValueError"""
        code, out = self.run(["onos", "GET", path, ""])
        if code:
            raise ValueError(f"Không đọc được {API_PATH}{path} từ ONOS: {out}")
        return json.loads(out or "{}")

    def flows(self):
        """Mọi flow trên ONOS"""
        return self.get("/flows").get("flows", [])

    def meters(self):
        """Mọi meter trên ONOS"""
        return self.get("/meters").get("meters", [])

    def view(self, switch_of):
        """Dữ liệu tab Controller (xem summarize) — 5 lời gọi GET, không thay đổi gì."""
        apps = {a.get("name") for a in self.get("/applications").get("applications", []) if a.get("state") == "ACTIVE"}
        return summarize(apps, self.get("/devices").get("devices", []), self.get("/links").get("links", []),
                         self.get("/hosts").get("hosts", []), self.flows(), switch_of, self.url)

    def set_names(self, devices, hosts=None, grid=None):
        """Ghi tên hiển thị (và vị trí trên lưới nếu có) của switch / host vào network configuration của ONOS"""
        if not devices and not hosts:
            return
        code, out = self.run(["onos", "POST", "/network/configuration", _json(names_config(devices, hosts, grid))])
        if code:
            raise ValueError(f"Không ghi được tên thiết bị lên ONOS: {out}")

    def tidy(self, keep_macs, keep_devices):
        """Dọn ONOS lúc dựng mạng: xóa host có MAC không còn trong mạng, switch đã ngắt không thuộc mạng, cấu hình tên cũ"""
        keep = {str(m).upper() for m in keep_macs}
        devices = set(keep_devices)
        out = {"hosts": 0, "devices": 0, "errors": []}

        def call(method, path, what):
            """Một lệnh xóa; lỗi ghi vào errors, không dừng"""
            code, text = self.request(method, path)
            if 200 <= code < 300 or code == 404:
                return True
            out["errors"].append(f"{what}: HTTP {code} {_message(text)}")
            return False

        for h in self.get("/hosts").get("hosts", []):
            mac = str(h.get("mac") or "").upper()
            if mac and mac not in keep and call("DELETE", f"/hosts/{mac}/{h.get('vlan') or 'None'}", f"host {mac}"):
                out["hosts"] += 1
        for d in self.get("/devices").get("devices", []):
            did = d.get("id")
            if did and did not in devices and not d.get("available") and call("DELETE", f"/devices/{did}", f"switch {did}"):
                out["devices"] += 1
        code, text = self.request("GET", "/network/configuration/devices")
        try:
            cfg = json.loads(text or "{}") if code == 200 else {}
        except ValueError:
            cfg = {}
        for did in cfg:
            if did not in devices:
                call("DELETE", f"/network/configuration/devices/{did}", f"tên switch {did}")
        call("DELETE", "/network/configuration/hosts", "tên host cũ")
        return out

    def available(self):
        """{mã thiết bị: đang nối với ONOS} của mọi switch ONOS biết."""
        return {d["id"]: bool(d.get("available")) for d in self.get("/devices").get("devices", [])}

    def inventory(self, known, ports=None):
        """Thiết bị ONOS biết mà không có trong known (xem foreign) — 2 lời gọi GET, không thay đổi gì."""
        return foreign(self.get("/devices").get("devices", []), self.get("/links").get("links", []), known, ports)

    def check_apps(self):
        """Chế độ onos cần app openflow và KHÔNG được bật app fwd: fwd tự cài flow chuyển tiếp theo MAC"""
        apps = {a.get("name") for a in self.get("/applications").get("applications", []) if a.get("state") == "ACTIVE"}
        if "org.onosproject.fwd" in apps:
            raise ValueError("ONOS đang bật app org.onosproject.fwd (Reactive Forwarding), app này phá cách ly VLAN ở chế độ "
                             "OVS + ONOS. Tắt nó (giao diện ONOS > Applications) hoặc: curl -u <tài khoản> -X DELETE "
                             f"{self.url}/applications/org.onosproject.fwd/active")
        if not apps & {"org.onosproject.openflow", "org.onosproject.openflow-base"}:
            raise ValueError("ONOS chưa bật app org.onosproject.openflow nên switch không nối được (chạy container với "
                             "ONOS_APPS=drivers,openflow,gui2)")

    def wait_devices(self, devices, timeout=READY_TIMEOUT):
        """Chờ ONOS thấy mọi switch -> các switch vẫn chưa nối khi hết giờ."""
        t0 = time.time()
        while True:
            avail = self.available()
            missing = [d for d in devices if not avail.get(d)]
            if not missing or time.time() - t0 >= timeout:
                return missing
            time.sleep(0.5)

    def wait_added(self, devices, timeout=ADDED_TIMEOUT):
        """Chờ flow của hệ thống trên các switch qua hết PENDING_ADD -> số flow chưa ADDED khi hết giờ."""
        t0 = time.time()
        while True:
            left = [f for f in self.flows() if ours(f.get("appId")) and f.get("deviceId") in devices
                    and f.get("state") not in ("ADDED", "PENDING_REMOVE", "REMOVED")]
            if not left or time.time() - t0 >= timeout:
                return len(left)
            time.sleep(0.5)

    def prepare(self, devices, timeout=READY_TIMEOUT):
        """Switch vừa chạy: chờ ONOS thấy switch, cài flow nền, chờ flow lên switch -> số lệnh REST thay đổi đã chạy."""
        missing = self.wait_devices(devices, timeout)
        if missing:
            raise ValueError(f"Sau {timeout} giây ONOS vẫn chưa thấy switch {', '.join(missing)}: kiểm tra ONOS đang chạy "
                             "và đã bật app openflow (sudo docker ps; giao diện ONOS mục Applications). Container ONOS "
                             "vừa bị dừng rồi bật lại mà dựng lại mạng vẫn lỗi thì tạo lại container: sudo docker rm -f onos "
                             "rồi chạy lại lệnh docker run lúc cài (trang Hệ thống › Mạng mô phỏng), đợi 2–3 phút rồi "
                             "sudo systemctl restart netlab-agent")
        code, out = self.run(base_flows(devices))
        if code:
            raise ValueError(f"Không cài được flow nền qua ONOS: {out}")
        left = self.wait_added(devices)
        if left:
            raise ValueError(f"{left} flow nền chưa lên switch sau {ADDED_TIMEOUT} giây")
        return 1

    def purge(self, devices=None):
        """Xóa mọi flow của hệ thống (flow nền + luật của intent) và meter các flow đó dùng"""
        mine = [f for f in self.flows() if ours(f.get("appId")) and (devices is None or f.get("deviceId") in devices)]
        gone = [{"deviceId": f["deviceId"], "flowId": f["id"]} for f in mine]
        if gone:
            code, out = self.run(["onos", "DELETE", "/flows", _json({"flows": gone})])
            if code:
                raise ValueError(f"Không xóa được flow cũ trên ONOS: {out}")
        meters = sorted({(f["deviceId"], _meter_of(f)) for f in mine if _meter_of(f) is not None})
        for dev, mid in meters:
            code, out = self.run(del_meter(dev, mid))
            if code and not out.startswith("HTTP 404"):
                raise ValueError(f"Không xóa được meter cũ trên ONOS: {out}")
        return len(gone) + len(meters)
