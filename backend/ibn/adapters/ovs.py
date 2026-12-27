import json
import shlex

from . import trunk

COOKIE_PREFIX = 0x1B
COOKIE_ALL = "0x1b00000000000000/0xff00000000000000"
_COOKIE_EXACT = "0xffffffffffffffff"
ACL_PRIORITY = 40000
QUEUE_PRIORITY = 30000
UPLINK_MBPS = 100
HTB_PRIORITY = {"high": 0, None: 4, "low": 7}
MAX_QUEUE = 65000
UPLINK_MARK = "ibn=uplink"
TRUNK_MARK = ("ibn", "trunk")
_NOT_MATCH = {"cookie", "duration", "table", "n_packets", "n_bytes", "idle_age", "hard_age",
              "idle_timeout", "hard_timeout", "importance", "reset_counts", "send_flow_rem"}
MIN_BURST_KB = 1000
STATE_READS = 4
HIGH, MEDIUM, LOW = "high", "medium", "low"


def cookie(intent_id):
    """Cookie OpenFlow đánh dấu flow của intent"""
    return "0x%016x" % ((COOKIE_PREFIX << 56) | int(intent_id))


def intent_of(value):
    """Id intent ghi trong cookie (số) của flow; None nếu flow không do intent tạo."""
    return value & ((1 << 56) - 1) if value >> 56 == COOKIE_PREFIX else None


def _host(topo, name):
    """Thông tin host trong sơ đồ, thiếu host hoặc cổng thì ValueError"""
    h = topo["hosts"].get(name)
    if not h:
        raise ValueError(f"Mạng đang chạy không có {name}")
    if not h["port"]:
        raise ValueError(f"Không tìm thấy cổng switch nối tới {name}")
    return h


def _parts(ops, topo, intent_id=None):
    """Cấu hình OVS của MỘT intent theo thứ tự thao tác: ("tag", cổng, VLAN), ("qos", cổng, Mbps, host)"""
    out = []
    for o in ops:
        if o["op"] == "set_access_vlan":
            h = _host(topo, o["host"])
            out.append(("tag", h["port"], int(o["vlan"]), h["switch"]))
        elif o["op"] == "add_acl_drop":
            src, dst = _host(topo, o["src"]), _host(topo, o["dst"])
            if not src["ip"] or not dst["ip"]:
                raise ValueError("Host chưa có địa chỉ IP")
            match = f"priority={ACL_PRIORITY},ip,nw_src={src['ip']},nw_dst={dst['ip']}"
            out.append(("flow", src["switch"], match, o["src"], o["dst"]))
        elif o["op"] == "set_rate_limit":
            out.append(("qos", _host(topo, o["host"])["port"], int(o["rate"]), o["host"]))
        elif o["op"] == "set_queue":
            h = _host(topo, o["host"])
            if not h["ip"]:
                raise ValueError("Host chưa có địa chỉ IP")
            ups = (topo.get("uplinks") or {}).get(h["switch"])
            if not ups:
                raise ValueError(f"Switch {h['switch']} (nối {o['host']}) không có cổng đường lên để đặt hàng đợi QoS")
            match = f"priority={QUEUE_PRIORITY},ip,nw_src={h['ip']}"
            out.append(("queue", h["switch"], match, o["host"], int(intent_id or 0), o.get("min"), o.get("priority"), ups))
    return out


def _set_tag(port, vlan):
    """Lệnh gán VLAN access cho cổng OVS"""
    return ["ovs-vsctl", "set", "port", port, f"tag={int(vlan)}"]


def tag_ports(cmds):
    """Các cổng đổi VLAN access trong danh sách lệnh"""
    return {a[3] for a in cmds if len(a) == 5 and a[0] == "ovs-vsctl" and a[1] in ("set", "clear") and a[2] == "port" and a[4].split("=")[0] == "tag"}


def _set_trunks(port, vlans):
    """Danh sách VLAN được phép trên cổng trunk (luôn gồm VLAN 0 = khung không gắn tag) + dấu của hệ thống."""
    return ["ovs-vsctl", "set", "port", port, f"trunks={trunk.text(vlans)}", f"external_ids:{TRUNK_MARK[0]}={TRUNK_MARK[1]}"]


def _clear_trunks(port):
    """Trả cổng về mặc định của OVS (mang mọi VLAN) và bỏ dấu của hệ thống."""
    return ["ovs-vsctl", "--", "clear", "port", port, "trunks", "--", "remove", "port", port, "external_ids", TRUNK_MARK[0]]


def _switch_of_port(port):
    """Tên switch từ tên cổng Mininet "<switch>-ethN" (cổng hệ thống không còn quản lý thì không có trong mô hình)."""
    return port.rsplit("-", 1)[0] if "-" in port else port


def trunk_view(topo, terminals):
    """Danh sách VLAN mong muốn của các cổng trunk: ({cổng: tập VLAN}, {cổng: (switch, nút đầu kia)})."""
    links, attach, vteps = topo.get("trunk_links") or [], topo.get("trunk_attach") or [], topo.get("vteps") or []
    want = {port: frozenset(v) for (_, port), v in trunk.allowed(links, attach, vteps, terminals).items()}
    info = {}
    for a, pa, b, pb in links:
        info[pa], info[pb] = (a, b), (b, a)
    for sw, port, node in attach:
        info[port] = (sw, node)
    return want, {p: info.get(p, (_switch_of_port(p), None)) for p in want}


def _add_flow(switch, ck, match, actions="drop"):
    """Lệnh thêm flow OpenFlow có cookie của intent"""
    return ["ovs-ofctl", "add-flow", switch, f"cookie={ck},{match},actions={actions}"]


def policing_burst(kbps):
    """Burst của bộ policing (kb) theo khuyến nghị của OVS: tối thiểu 80 % tốc độ để TCP đạt gần mức giới hạn"""
    return max(kbps * 8 // 10, MIN_BURST_KB)


def _policing(port, rate):
    """Giới hạn chiều host gửi vào switch; rate Mbps."""
    kbps = int(rate) * 1000
    return ["ovs-vsctl", "set", "interface", port, f"ingress_policing_rate={kbps}",
            f"ingress_policing_burst={policing_burst(kbps)}"]


def _destroy(records):
    """Phần lệnh xóa bản ghi QoS / Queue cũ: [("qos" | "queue", uuid)]."""
    out = []
    for table, uuid in records or []:
        out += ["--", "destroy", table, uuid]
    return out


def _shaping(port, rate, old=None):
    """Giới hạn chiều switch gửi tới host: hàng đợi linux-htb, mọi gói vào queue 0. old: bản ghi cũ cần xóa."""
    bps = str(int(rate) * 1_000_000)
    return (["ovs-vsctl", "--", "set", "port", port, "qos=@q",
             "--", "--id=@q", "create", "qos", "type=linux-htb", f"other-config:max-rate={bps}", "queues:0=@q0",
             "--", "--id=@q0", "create", "queue", f"other-config:max-rate={bps}"] + _destroy(old))


def queue_actions(qid):
    """Hành động OpenFlow đưa gói vào queue rồi chuyển tiếp bình thường"""
    return f"set_queue:{int(qid)},NORMAL"


def _uplink_qos(port, queues, old=None):
    """QoS linux-htb của một cổng đường lên: max-rate UPLINK_MBPS, queue 0 mặc định + một queue mỗi intent."""
    bps = str(UPLINK_MBPS * 1_000_000)
    refs = ["queues:0=@q0"] + [f"queues:{q}=@q{q}" for q in sorted(queues)]
    cmd = ["ovs-vsctl", "--", "set", "port", port, "qos=@q",
           "--", "--id=@q", "create", "qos", "type=linux-htb", f"other-config:max-rate={bps}",
           f"external-ids:{UPLINK_MARK}"] + refs
    cmd += ["--", "--id=@q0", "create", "queue", f"other-config:priority={HTB_PRIORITY[None]}"]
    for q, (low, prio) in sorted(queues.items()):
        cmd += ["--", f"--id=@q{q}", "create", "queue", f"other-config:priority={HTB_PRIORITY[prio]}"]
        if low:
            cmd.append(f"other-config:min-rate={int(low) * 1_000_000}")
    return cmd + _destroy(old)


def _clear_uplink(port, old=None):
    """Lệnh gỡ QoS khỏi cổng uplink và xóa bản ghi QoS cũ"""
    return ["ovs-vsctl", "--", "clear", "port", port, "qos"] + _destroy(old)


def _clear_qos(port, old=None):
    """Bỏ giới hạn băng thông cả hai chiều của cổng (một lệnh, một giao dịch OVSDB)."""
    return (["ovs-vsctl", "--", "set", "interface", port, "ingress_policing_rate=0", "ingress_policing_burst=0",
             "--", "clear", "port", port, "qos"] + _destroy(old))


def render(ops, topo, intent_id, flow_cmd=None, qos_cmd=None):
    """Lệnh OVS hiện thực MỘT intent (bỏ qua thao tác không thuộc OVS như thêm thiết bị, đổi IP) — để xem trước"""
    ck = cookie(intent_id)
    out = []
    parts = _parts(ops, topo, intent_id)
    queue_of = {p[3]: p[4] for p in parts if p[0] == "queue"}
    if topo.get("trunk_links") is not None:
        terms = {}
        for p in parts:
            if p[0] == "tag" and p[3]:
                terms.setdefault(p[2], set()).add(p[3])
        full = topo.get("trunk_want") or {}
        for port, vlans in sorted(trunk_view(topo, terms)[0].items()):
            if vlans - {trunk.NATIVE}:
                out.append(_set_trunks(port, full.get(port, vlans)))
    for p in parts:
        if p[0] == "tag":
            out.append(_set_tag(p[1], p[2]))
        elif p[0] == "qos":
            cmds = qos_cmd(_host(topo, p[3]), p[2], intent_id, queue_of.get(p[3])) if qos_cmd else None
            out += cmds if cmds is not None else [_policing(p[1], p[2]), _shaping(p[1], p[2])]
        elif p[0] == "queue":
            out += [_uplink_qos(port, {p[4]: (p[5], p[6])}) for port in p[7]]
            act = queue_actions(p[4])
            out.append((flow_cmd(p[1], intent_id, p[2], act) if flow_cmd else None) or _add_flow(p[1], ck, p[2], act))
        else:
            out.append((flow_cmd(p[1], intent_id, p[2]) if flow_cmd else None) or _add_flow(p[1], ck, p[2]))
    return out


def flow_key(switch, match):
    """Khóa so sánh flow: switch + tập trường khớp (không phụ thuộc thứ tự OVS / ONOS in ra)."""
    return switch, tuple(sorted(match.split(",")))


def configured(items, topo, trunk_terms=None):
    """Cấu hình OVS mong muốn của các intent [(id, thao tác)] trên mạng topo; cổng không có intent giữ VLAN dựng sẵn của host (nếu có)."""
    tags = {h["port"]: h.get("vlan") for h in topo["hosts"].values() if h["port"]}
    qos = dict.fromkeys(tags)
    owners, qos_owners, flows, errors, uplinks, up_owners = {}, {}, {}, {}, {}, {}
    switch_of = {}
    for iid, ops in items:
        try:
            parts = _parts(ops, topo, iid)
        except ValueError as e:
            errors[iid] = str(e)
            continue
        for p in parts:
            if p[0] == "tag":
                tags[p[1]] = p[2]
                owners[p[1]] = iid
                switch_of[p[1]] = p[3]
            elif p[0] == "qos":
                qos[p[1]] = p[2]
                qos_owners[p[1]] = iid
            elif p[0] == "queue":
                flows[flow_key(p[1], p[2])] = {"switch": p[1], "match": p[2], "cookie": cookie(iid),
                                               "actions": queue_actions(p[4]), "src": p[3], "dst": None, "intent": iid,
                                               "purpose": "queue"}
                for port in p[7]:
                    uplinks.setdefault(port, {})[p[4]] = (p[5], p[6])
                    up_owners.setdefault(port, iid)
            else:
                flows[flow_key(p[1], p[2])] = {"switch": p[1], "match": p[2], "cookie": cookie(iid), "actions": "drop",
                                           "src": p[3], "dst": p[4], "intent": iid}
    out = {"tags": tags, "owners": owners, "flows": flows, "qos": qos, "qos_owners": qos_owners, "uplinks": uplinks,
           "uplink_owners": up_owners}
    if trunk_terms is not None:
        terms = {int(v): set(n) for v, n in trunk_terms.items()}
        for v, nodes in (topo.get("day0") or {}).items():
            terms.setdefault(int(v), set()).update(nodes)
        vlan_owner = {}
        for port, vlan in tags.items():
            if vlan is not None and switch_of.get(port):
                terms.setdefault(vlan, set()).add(switch_of[port])
                vlan_owner.setdefault(vlan, owners[port])
        want, info = trunk_view(topo, terms)
        out.update(trunks=want, trunk_info=info, vlan_owner=vlan_owner)
    return out, errors


def read_commands(switches):
    """Lệnh đọc cấu hình đang có: STATE_READS lệnh đọc trạng thái mọi cổng"""
    return ([["ovs-vsctl", "--format=json", "--columns=name,tag,qos,trunks,external_ids", "list", "Port"],
             ["ovs-vsctl", "--format=json", "--columns=name,ingress_policing_rate", "list", "Interface"],
             ["ovs-vsctl", "--format=json", "--columns=_uuid,other_config,queues,external_ids", "list", "QoS"],
             ["ovs-vsctl", "--format=json", "--columns=_uuid,other_config", "list", "Queue"]]
            + [["ovs-ofctl", "dump-flows", sw, "cookie=" + COOKIE_ALL] for sw in switches])


def _rows(text):
    """Kết quả 'ovs-vsctl --format=json list ...' -> [{cột: giá trị}]."""
    data = json.loads(text or "{}")
    cols = data.get("headings", [])
    return [dict(zip(cols, row)) for row in data.get("data", [])]


def _uuid(v):
    """["uuid", "..."] -> "..."; cột rỗng (["set", []]) -> None."""
    return v[1] if isinstance(v, list) and len(v) == 2 and v[0] == "uuid" else None


def _map(v):
    """["map", [[khóa, giá trị], ...]] -> dict."""
    return {k: x for k, x in v[1]} if isinstance(v, list) and len(v) == 2 and v[0] == "map" else {}


def parse_qos(port_text, iface_text, qos_text, queue_text=None):
    """QoS đang có trên từng cổng"""
    police = {r["name"]: r.get("ingress_policing_rate") for r in _rows(iface_text)}
    qos = {_uuid(r.get("_uuid")): r for r in _rows(qos_text)}
    queue_cfg = {_uuid(r.get("_uuid")): _map(r.get("other_config")) for r in _rows(queue_text)}
    out = {}
    for r in _rows(port_text):
        q = qos.get(_uuid(r.get("qos")))
        rate = _map(q.get("other_config")).get("max-rate") if q else None
        qmap = {int(k): _uuid(v) for k, v in _map(q.get("queues")).items()} if q else {}
        records = [("qos", _uuid(q["_uuid"]))] + [("queue", u) for u in qmap.values()] if q else []
        queues = {}
        for k, u in qmap.items():
            c = queue_cfg.get(u, {})
            low = int(c["min-rate"]) // 1_000_000 if c.get("min-rate") else None
            prio = next((p for p, v in HTB_PRIORITY.items() if str(v) == c.get("priority")), "?")
            queues[k] = (low, prio)
        mark = "=".join(next(iter(_map(q.get("external_ids")).items()), ("", ""))) if q else ""
        out[r["name"]] = {"police": int(police.get(r["name"]) or 0), "max_rate": int(rate) if rate else None,
                          "uplink": mark == UPLINK_MARK, "queues": queues, "records": records}
    return out


def uplink_queues(outs):
    """Hàng đợi QoS do hệ thống đặt trên cổng đường lên, từ kết quả các lệnh đọc trạng thái -> {cổng: {queue: (bảo đảm Mbps, mức ưu tiên)}}"""
    return {port: q["queues"] for port, q in parse_qos(*outs[:STATE_READS]).items() if q["uplink"]}


def queue_class(qid):
    """Mã lớp HTB của một queue OVS trong kết quả tc (hệ 16, queue 0 là lớp 1)"""
    return format(int(qid) + 1, "x")


def parse_tags(text):
    """Kết quả 'ovs-vsctl --format=json --columns=name,tag list Port' -> {cổng: VLAN hoặc None}."""
    data = json.loads(text or "{}")
    cols = data.get("headings", ["name", "tag"])
    i_name, i_tag = cols.index("name"), cols.index("tag")
    return {row[i_name]: row[i_tag] if isinstance(row[i_tag], int) else None for row in data.get("data", [])}


def parse_trunks(text):
    """Kết quả 'ovs-vsctl --format=json --columns=name,...,trunks,external_ids list Port'"""
    rows = _rows(text)
    out, marked = {}, set()
    for r in rows:
        if "trunks" not in r:
            continue
        v = r["trunks"]
        vals = v[1] if isinstance(v, list) and len(v) == 2 and v[0] == "set" else [v] if isinstance(v, int) else []
        out[r["name"]] = frozenset(int(x) for x in vals) or None
        if _map(r.get("external_ids")).get(TRUNK_MARK[0]) == TRUNK_MARK[1]:
            marked.add(r["name"])
    return out, marked


def parse_flows(text):
    """Kết quả 'ovs-ofctl dump-flows' -> [{"cookie": số, "match", "actions"}]."""
    out = []
    for line in (text or "").splitlines():
        head, sep, actions = line.strip().partition(" actions=")
        if not sep or not head.startswith("cookie="):
            continue
        fields = [f.strip() for f in head.split(",") if f.strip()]
        ck = next(int(f[7:], 16) for f in fields if f.startswith("cookie="))
        match = ",".join(f for f in fields if f.partition("=")[0] not in _NOT_MATCH)
        out.append({"cookie": ck, "match": match, "actions": actions.strip()})
    return out


def uplink_ports(qos):
    """Cổng đang có bản ghi QoS đường lên do hệ thống tạo (parse_qos)"""
    return {p: {k: v for k, v in q["queues"].items() if k != 0} for p, q in qos.items() if q.get("uplink")}


def observed(state_texts, flow_texts, topo):
    """Cấu hình đang có trên switch, cùng dạng với configured(): tag và giới hạn băng thông của cổng nối host"""
    all_tags = parse_tags(state_texts[0])
    all_qos = parse_qos(*state_texts[:STATE_READS])
    host_of_ip = {h["ip"]: n for n, h in topo["hosts"].items() if h["ip"]}
    flows = {}
    for sw, text in flow_texts.items():
        for f in parse_flows(text):
            iid = intent_of(f["cookie"])
            if iid is None:
                continue
            m = dict(x.partition("=")[::2] for x in f["match"].split(","))
            flows[flow_key(sw, f["match"])] = {"switch": sw, "match": f["match"], "cookie": "0x%016x" % f["cookie"],
                                           "actions": f["actions"], "intent": iid,
                                           "src": host_of_ip.get(m.get("nw_src")), "dst": host_of_ip.get(m.get("nw_dst")),
                                           **({"purpose": "queue"} if f["actions"].startswith("set_queue") else {})}
    ports = [h["port"] for h in topo["hosts"].values() if h["port"]]
    none = {"police": 0, "max_rate": None, "records": []}
    up = uplink_ports(all_qos)
    trunks, marked = parse_trunks(state_texts[0])
    return {"tags": {p: all_tags.get(p) for p in ports}, "flows": flows, "qos": {p: all_qos.get(p, none) for p in ports},
            "uplinks": up, "uplink_records": {p: all_qos[p]["records"] for p in up}, "trunks": trunks,
            "trunk_marked": marked}


def compare(want, have, topo, segments):
    """Điểm lệch giữa cấu hình mong muốn và thực tế (chỉ phần intent quản lý)"""
    host_of = {h["port"]: n for n, h in topo["hosts"].items() if h["port"]}
    drift = []
    for port, w in want["tags"].items():
        h = have["tags"].get(port)
        if w == h:
            continue
        ids = [want["owners"][port]] if port in want["owners"] else []
        if h is not None and segments.get(h) not in (None, *ids):
            ids.append(segments[h])
        drift.append({"kind": "vlan", "host": host_of.get(port), "port": port, "want": w, "have": h,
                      "intents": ids, "severity": HIGH if ids else MEDIUM})
    for k, f in want["flows"].items():
        g = have["flows"].get(k)
        if g is not None and g["actions"] == f["actions"] and g["cookie"] == f["cookie"]:
            continue
        sev = (MEDIUM if f.get("purpose") == "queue" else HIGH) if g is None or g["actions"] != f["actions"] else LOW
        drift.append({"kind": "acl", "switch": f["switch"], "match": f["match"], "cookie": f["cookie"],
                      "src": f["src"], "dst": f["dst"], "want": f["actions"], "have": g["actions"] if g else None,
                      "intents": [f["intent"]], "severity": sev, **({"purpose": "queue"} if f.get("purpose") else {})})
    for k, g in have["flows"].items():
        if k not in want["flows"]:
            drift.append({"kind": "acl", "switch": g["switch"], "match": g["match"], "cookie": g["cookie"],
                          "src": g["src"], "dst": g["dst"], "want": None, "have": g["actions"],
                          "intents": [g["intent"]], "severity": MEDIUM, **({"purpose": "queue"} if g.get("purpose") else {})})
    want_qos, have_qos = want.get("qos", {}), have.get("qos", {})
    for port in list(want_qos) + [p for p in have_qos if p not in want_qos]:
        w = want_qos.get(port)
        h = have_qos.get(port) or {"police": 0, "max_rate": None, "records": []}
        up = h["police"] / 1000 if h["police"] else None
        down = h["max_rate"] / 1_000_000 if h["max_rate"] else None
        if w is None and up is None and not h["records"]:
            continue
        if w is not None and up == w and down == w:
            continue
        drift.append({"kind": "qos", "host": host_of.get(port), "port": port, "want": w, "have": {"up": up, "down": down},
                      "records": h["records"], "intents": [want["qos_owners"][port]] if w is not None else [],
                      "severity": MEDIUM})
    have_up = have.get("uplinks") or {}
    for port in sorted(set(want.get("uplinks") or {}) | set(have_up)):
        w, h = (want.get("uplinks") or {}).get(port), have_up.get(port)
        if w == h:
            continue
        drift.append({"kind": "uplinkqos", "port": port, "want": w, "have": h,
                      "records": (have.get("uplink_records") or {}).get(port, []),
                      "intents": [want["uplink_owners"][port]] if w else [], "severity": MEDIUM})
    if "trunks" in want:
        drift += trunk_drift(want, have)
    return drift


def trunk_read_argv():
    """Lệnh chỉ đọc danh sách VLAN và dấu của mọi cổng (lượt trunk cuối của một lần áp dụng)."""
    return ["ovs-vsctl", "--format=json", "--columns=name,trunks,external_ids", "list", "Port"]


def is_trunk_cmd(argv):
    """Lệnh đặt / bỏ danh sách VLAN của cổng trunk (_set_trunks, _clear_trunks)?"""
    return (argv[:3] == ["ovs-vsctl", "set", "port"] and len(argv) > 4 and argv[4].startswith("trunks=")) or (
        argv[:3] == ["ovs-vsctl", "--", "clear"] and "trunks" in argv)


def trunk_drift(want, have):
    """Điểm lệch danh sách VLAN của cổng trunk."""
    ht, marked = have.get("trunks") or {}, have.get("trunk_marked") or set()
    info, owner = want.get("trunk_info") or {}, want.get("vlan_owner") or {}
    out = []
    for port in sorted(want["trunks"]):
        w, h = set(want["trunks"][port]), ht.get(port)
        if h is not None and set(h) == w:
            continue
        missing = sorted(w - set(h)) if h is not None else []
        sw, peer = info.get(port, (_switch_of_port(port), None))
        out.append({"kind": "trunk", "switch": sw, "port": port, "peer": peer, "want": sorted(w),
                    "have": sorted(h) if h is not None else None, "missing": missing,
                    "extra": sorted(set(h) - w) if h is not None else None,
                    "intents": sorted({owner[v] for v in missing if v in owner}), "severity": MEDIUM if missing else LOW})
    for port in sorted(marked - set(want["trunks"])):
        h = ht.get(port)
        out.append({"kind": "trunk", "switch": _switch_of_port(port), "port": port, "peer": None, "want": None,
                    "have": sorted(h) if h is not None else None, "missing": [], "extra": None, "intents": [],
                    "severity": LOW})
    return out


def fix_commands(drift, acl_fix=None, qos_fix=None):
    """Lệnh sửa các điểm lệch OVS, chia hai đợt để không lúc nào mạng "hở" hơn cả cấu hình cũ lẫn mới"""
    before, after = [], []
    for d in drift:
        owner = d["intents"][0] if d["intents"] else None
        fixed = (acl_fix(d) if d["kind"] == "acl" and acl_fix
                 else qos_fix(d) if d["kind"] == "qos" and qos_fix else None)
        if fixed is not None:
            grp = (0, 1) if d["kind"] == "acl" else (2, 2)
            before += [(grp[0], owner, x) for x in fixed[0]]
            after += [(grp[1], None, x) for x in fixed[1]]
        elif d["kind"] == "acl" and d["want"]:
            before.append((0, owner, _add_flow(d["switch"], d["cookie"], d["match"], d["want"])))
        elif d["kind"] == "vlan" and d["want"] is not None:
            before.append((1, owner, _set_tag(d["port"], d["want"])))
        elif d["kind"] == "vlan":
            after.append((0, None, ["ovs-vsctl", "clear", "port", d["port"], "tag"]))
        elif d["kind"] == "acl":
            flow = f"cookie={d['cookie']}/{_COOKIE_EXACT},{d['match']}"
            after.append((1, None, ["ovs-ofctl", "--strict", "del-flows", d["switch"], flow]))
        elif d["kind"] == "qos" and d["want"] is not None:
            if d["have"]["up"] != d["want"]:
                before.append((2, owner, _policing(d["port"], d["want"])))
            if d["have"]["down"] != d["want"]:
                before.append((2, owner, _shaping(d["port"], d["want"], d["records"])))
        elif d["kind"] == "qos":
            after.append((2, None, _clear_qos(d["port"], d["records"])))
        elif d["kind"] == "uplinkqos" and d["want"]:
            before.append((2, owner, _uplink_qos(d["port"], d["want"], d["records"])))
        elif d["kind"] == "uplinkqos":
            after.append((2, None, _clear_uplink(d["port"], d["records"])))
        elif d["kind"] == "trunk" and d["want"] is not None:
            w = set(d["want"])
            h = set(d["have"]) if d["have"] is not None else None
            if h is not None and w - h:
                before.append((0, owner, _set_trunks(d["port"], h | w)))
            if h is None or h - w:
                after.append((3, owner, _set_trunks(d["port"], w)))
        elif d["kind"] == "trunk":
            after.append((3, None, _clear_trunks(d["port"])))
    return [c[1:] for c in sorted(before, key=lambda c: c[0])], [c[1:] for c in sorted(after, key=lambda c: c[0])]


def fmt(argv):
    """Lệnh dạng chữ để hiển thị và ghi log."""
    return shlex.join(argv)
