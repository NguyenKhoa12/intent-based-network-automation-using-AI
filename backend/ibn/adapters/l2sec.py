import json
import os
import re

APP = "org.netlab.l2sec"
COOKIE = "0x15ec"
PRIO = {"dhcp_guard": 45000, "isolate": 40020, "arp_ok": 40010, "arp_drop": 40005, "dhcp_client": 25, "ip_bcast": 21, "ip_ok": 20,
        "ip_drop": 10, "bcast": 9}
USER_VLANS = (30, 40, 50, 60, 70, 80, 90, 99, 100, 110)
CAMPUSES = ("c6", "c3")
GUEST_VLAN = 110
BCAST = "ff:ff:ff:ff:ff:ff"
STORM_PPS = max(0, int(os.environ.get("NETLAB_STORM_PPS", "200")))
STORM_METER_BASE = 100
ISOLATE = os.environ.get("NETLAB_GUEST_ISOLATION", "1") != "0"
RULES = (("dhcp_guard", "DHCP Snooping: chặn máy chủ DHCP giả trên cổng người dùng"),
         ("isolate", "Cách ly VLAN khách: máy khách không gửi được tới máy khách khác"),
         ("arp_ok", "DAI: ARP đúng cặp IP / MAC"), ("arp_drop", "DAI: chặn ARP giả mạo"),
         ("dhcp_client", "Cho phép xin địa chỉ DHCP"), ("ip_bcast", "Storm Control: broadcast IP đi qua meter"),
         ("ip_ok", "IP Source Guard: gói đúng IP / MAC nguồn"), ("ip_drop", "IP Source Guard: chặn IP nguồn giả"),
         ("bcast", "Storm Control: broadcast khác đi qua meter"))
STORM_KINDS = ("ip_bcast", "bcast")


def eligible(switch, vlan):
    """Cổng được bảo vệ: cổng access của campus trụ sở / CN3 nối máy người dùng (VLAN phòng ban, khách)"""
    return any(switch.startswith(c) for c in CAMPUSES) and "acc" in switch and vlan in USER_VLANS


def _ip(v):
    """Địa chỉ IP của một máy, kèm /32"""
    return v if "/" in v else f"{v}/32"


def onos_flows(b, device, meter=None, isolate=()):
    """Các flow ONOS bảo vệ một cổng switch; b: {port, ip, mac}, meter: mã meter chặn bão broadcast, isolate: MAC máy khách khác cần chặn"""
    inp = {"type": "IN_PORT", "port": str(b["port"])}
    ip, arp = {"type": "ETH_TYPE", "ethType": "0x800"}, {"type": "ETH_TYPE", "ethType": "0x806"}
    udp = {"type": "IP_PROTO", "protocol": 17}
    src = [{"type": "ETH_SRC", "mac": b["mac"]}, {"type": "IPV4_SRC", "ip": _ip(b["ip"])}]
    bcast = {"type": "ETH_DST", "mac": BCAST}

    def flow(kind, criteria, outputs=(), metered=False):
        """Một flow ONOS của luật kind, metered: qua meter chặn bão"""
        ins = [{"type": "METER", "meterId": int(meter)}] if metered and meter is not None else []
        return {"priority": PRIO[kind], "isPermanent": True, "timeout": 0, "deviceId": device, "selector": {"criteria": criteria},
                "treatment": {"instructions": ins + [{"type": "OUTPUT", "port": p} for p in outputs]}}

    out = [flow("dhcp_guard", [inp, ip, udp, {"type": "UDP_SRC", "udpPort": 67}]),
           flow("arp_ok", [inp, arp, {"type": "ETH_SRC", "mac": b["mac"]}], ("NORMAL", "CONTROLLER"), True),
           flow("arp_drop", [inp, arp]),
           flow("dhcp_client", [inp, ip, udp, {"type": "IPV4_SRC", "ip": "0.0.0.0/32"}, {"type": "UDP_DST", "udpPort": 67}], ("NORMAL",), True),
           flow("ip_ok", [inp, ip] + src, ("NORMAL",)),
           flow("ip_drop", [inp, ip])]
    if meter is not None:
        out += [flow("ip_bcast", [inp, ip] + src + [bcast], ("NORMAL",), True), flow("bcast", [inp, bcast], ("NORMAL",), True)]
    return out + [flow("isolate", [inp, {"type": "ETH_DST", "mac": m}]) for m in isolate]


def onos_post(flows):
    """Lệnh REST cài một loạt flow của ứng dụng bảo vệ lớp 2"""
    return ["onos", "POST", f"/flows?appId={APP}", json.dumps({"flows": flows}, separators=(",", ":"))]


def onos_read():
    """Lệnh REST đọc mọi flow (lọc flow của ứng dụng bảo vệ lớp 2 khi phân tích, kèm bộ đếm gói)"""
    return ["onos", "GET", "/flows", ""]


def onos_delete(text, app=APP):
    """Lệnh REST xóa mọi flow của ứng dụng app có trong kết quả GET /flows (None nếu không có flow nào)"""
    gone = [{"deviceId": f["deviceId"], "flowId": f["id"]} for f in (json.loads(text or "{}").get("flows") or [])
            if f.get("appId") == app and f.get("id") and f.get("deviceId")]
    return ["onos", "DELETE", "/flows", json.dumps({"flows": gone}, separators=(",", ":"))] if gone else None


def ovs_flows(b, meter=None, isolate=()):
    """Các flow ovs-ofctl bảo vệ một cổng trên switch OVS tự học; meter: mã meter chặn bão broadcast, isolate: MAC máy khách khác cần chặn"""
    p, c = b["port"], f"cookie={COOKIE}"
    m = f"meter:{meter}," if meter is not None else ""
    out = [f"{c},priority={PRIO['dhcp_guard']},in_port={p},udp,tp_src=67,actions=drop",
           f"{c},priority={PRIO['arp_ok']},in_port={p},arp,arp_spa={b['ip']},arp_sha={b['mac']},actions={m}NORMAL",
           f"{c},priority={PRIO['arp_drop']},in_port={p},arp,actions=drop",
           f"{c},priority={PRIO['dhcp_client']},in_port={p},udp,nw_src=0.0.0.0,tp_dst=67,actions={m}NORMAL",
           f"{c},priority={PRIO['ip_ok']},in_port={p},ip,dl_src={b['mac']},nw_src={b['ip']},actions=NORMAL",
           f"{c},priority={PRIO['ip_drop']},in_port={p},ip,actions=drop"]
    if meter is not None:
        out += [f"{c},priority={PRIO['ip_bcast']},in_port={p},ip,dl_src={b['mac']},nw_src={b['ip']},dl_dst={BCAST},actions={m}NORMAL",
                f"{c},priority={PRIO['bcast']},in_port={p},dl_dst={BCAST},actions={m}NORMAL"]
    return out + [f"{c},priority={PRIO['isolate']},in_port={p},dl_dst={mac},actions=drop" for mac in isolate]


def ofctl(of13=False):
    """Đầu lệnh ovs-ofctl; of13: dùng OpenFlow 1.3 (bắt buộc khi flow có meter)"""
    return ["ovs-ofctl", "-O", "OpenFlow13"] if of13 else ["ovs-ofctl"]


def ovs_clear(switch):
    """Lệnh gỡ mọi flow bảo vệ lớp 2 trên switch OVS"""
    return ["ovs-ofctl", "del-flows", switch, f"cookie={COOKIE}/-1"]


def ovs_read(switch, of13=False):
    """Lệnh đọc flow bảo vệ lớp 2 trên switch OVS (kèm bộ đếm gói)"""
    return ofctl(of13) + ["--no-names", "dump-flows", switch, f"cookie={COOKIE}/-1"]


def ovs_meter_add(switch, meter, pps):
    """Lệnh tạo meter chặn bão broadcast pps gói mỗi giây trên switch OVS tự học"""
    return ofctl(True) + ["add-meter", switch, f"meter={meter},pktps,burst,band=type=drop,rate={pps},burst_size={pps}"]


def ovs_meter_stats(switch):
    """Lệnh đọc bộ đếm meter của switch OVS"""
    return ofctl(True) + ["meter-stats", switch]


def parse_meter_stats(text):
    """Kết quả ovs-ofctl meter-stats -> {mã meter: (số gói qua meter, số gói bị hủy)}"""
    out = {}
    for chunk in re.split(r"(?=\bmeter:\d+)", text or ""):
        mid, seen = re.match(r"meter:(\d+)", chunk), re.search(r"packet_in_count:(\d+)", chunk)
        drop = re.search(r"\b0:\s*packet_count:(\d+)", chunk)
        if mid and seen and drop:
            out[int(mid.group(1))] = (int(seen.group(1)), int(drop.group(1)))
    return out


def storm_ref(device, port):
    """Nhãn của meter chặn bão sắp tạo cho cổng port của thiết bị ONOS device"""
    return f"@meter:storm:{device}:{port}"


def onos_meter(device, ref, pps):
    """Lệnh REST tạo meter chặn bão broadcast (gói mỗi giây) trên thiết bị ONOS; ref: nhãn để lấy mã meter ONOS cấp"""
    body = {"deviceId": device, "unit": "PKTS_PER_SEC", "burst": True, "bands": [{"type": "DROP", "rate": int(pps), "burstSize": int(pps)}]}
    return ["onos", "POST", f"/meters/{device}", json.dumps(body, separators=(",", ":")), ref]


def is_storm_meter(meter):
    """Meter ONOS (JSON) do Storm Control tạo: đơn vị gói / giây (meter QoS của intent tính theo kbps)"""
    return (meter or {}).get("unit") == "PKTS_PER_SEC"


def onos_meter_counts(meter):
    """Meter ONOS (JSON) -> (số gói qua meter, số gói bị hủy)"""
    bands = [b for b in (meter or {}).get("bands") or [] if b.get("type") == "DROP"]
    return int((meter or {}).get("packets") or 0), sum(int(b.get("packets") or 0) for b in bands)


def _campus(switch):
    """Campus của switch (tiền tố c6 / c3)"""
    return next((c for c in CAMPUSES if switch.startswith(c)), None)


def guest_peers(binds):
    """{(switch, cổng): [MAC các máy khách khác cùng campus]} của cổng VLAN khách khi bật cách ly"""
    if not ISOLATE:
        return {}
    guests = [b for b in binds if b.get("vlan") == GUEST_VLAN]
    out = {}
    for b in guests:
        macs = sorted(o["mac"] for o in guests if o is not b and _campus(o["switch"]) == _campus(b["switch"]))
        if macs:
            out[(b["switch"], b["port"])] = macs
    return out


def rstp_rx(text):
    """Kết quả 'ovs-vsctl --format=json --columns=name,rstp_statistics list Port' -> {cổng: số BPDU đã nhận}"""
    doc = json.loads(text or "{}")
    heads, out = doc.get("headings", []), {}
    for row in doc.get("data", []):
        r = dict(zip(heads, row))
        st = r.get("rstp_statistics")
        stats = dict(st[1]) if isinstance(st, list) and len(st) == 2 and st[0] == "map" else {}
        if isinstance(r.get("name"), str) and "rstp_rx_count" in stats:
            out[r["name"]] = int(stats["rstp_rx_count"])
    return out


def kind_of_priority(prio):
    """Độ ưu tiên flow -> loại luật"""
    return next((k for k, v in PRIO.items() if v == int(prio)), None)


def parse_ovs(text):
    """Kết quả ovs-ofctl dump-flows -> [(cổng, loại luật, số gói)]"""
    out = []
    for line in (text or "").splitlines():
        fields = dict(f.split("=", 1) for f in line.replace(" ", ",").split(",") if "=" in f)
        kind = kind_of_priority(fields.get("priority", -1)) if fields.get("priority", "").isdigit() else None
        if kind and fields.get("in_port", "").isdigit():
            out.append((int(fields["in_port"]), kind, int(fields.get("n_packets", 0) or 0)))
    return out


def parse_onos(text, device_of):
    """Kết quả GET /flows -> [(switch, cổng, loại luật, số gói)] của flow bảo vệ lớp 2; device_of: mã thiết bị ONOS -> tên switch"""
    out = []
    for f in (json.loads(text or "{}").get("flows") or []):
        if f.get("appId") != APP:
            continue
        kind = kind_of_priority(f.get("priority", -1))
        port = next((c.get("port") for c in f.get("selector", {}).get("criteria", []) if c.get("type") == "IN_PORT"), None)
        sw = device_of.get(f.get("deviceId"))
        if kind and sw and port is not None:
            out.append((sw, int(port), kind, int(f.get("packets") or 0)))
    return out


def summarize(bindings, counters, storm=None):
    """Bảng gắn kết (binding table) kèm số gói bị chặn theo từng loại -> danh sách hàng cho giao diện; storm: {(switch, cổng): bộ đếm meter chặn bão}"""
    rows = []
    for b in bindings:
        c = counters.get((b["switch"], b["port"]), {})
        rows.append({**b, "dai": "mac" if b.get("sdn") else "ip_mac",
                     "blocked": {"arp": c.get("arp_drop", 0), "ip": c.get("ip_drop", 0), "dhcp": c.get("dhcp_guard", 0),
                                 "guest": c.get("isolate", 0)},
                     "allowed": {"arp": c.get("arp_ok", 0), "ip": c.get("ip_ok", 0)},
                     "storm": (storm or {}).get((b["switch"], b["port"]))})
    return rows
