import hashlib
import ipaddress
import re
import time

from . import mininet, onos, vlans

QUARANTINE_VLAN = 4000
MAX_HOSTS = 4
CHECK_S = 15
MODEL = "Open vSwitch · switch truy cập 8 cổng"
SERIAL_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{3,19}$")
NAME_RE = re.compile(r"^[a-z][a-z0-9]{1,9}$")
HOST_RE = re.compile(r"^h(\d+)$")


def check_serial(serial):
    """Số serial chuẩn hóa (chữ in hoa); sai dạng thì báo lỗi."""
    s = str(serial or "").strip().upper()
    if not SERIAL_RE.match(s):
        raise ValueError("Số serial gồm 4–20 ký tự: chữ in hoa, chữ số hoặc dấu gạch ngang")
    return s


def check_name(name):
    """Tên thiết bị theo quy ước của sơ đồ (vd. c6acc5): 2–10 chữ thường hoặc chữ số, bắt đầu bằng chữ."""
    n = str(name or "").strip()
    if not NAME_RE.match(n):
        raise ValueError("Tên thiết bị gồm 2–10 chữ thường hoặc chữ số, bắt đầu bằng chữ (vd. c6acc5)")
    return n


def dpid_of(serial):
    """DPID của switch theo số serial: 16 chữ số hex bắt đầu bằng e, không trùng DPID đặt trong file topo."""
    return "e" + hashlib.sha1(serial.encode()).hexdigest()[:15]


def _info(node):
    """Thông tin tiếp nhận gắn vào node (nếu là thiết bị cắm thêm)"""
    return getattr(node, "onboard", None)


def devices(net):
    """Switch vào mạng qua tiếp nhận thiết bị (đang chờ duyệt, bị từ chối hoặc đã duyệt)."""
    return [s for s in list(net.switches) if _info(s)]


def held_ports(net):
    """Cổng phía switch cha đang ở VLAN cách ly vì thiết bị cắm vào chưa được duyệt"""
    return {_info(s)["port"] for s in devices(net) if _info(s)["state"] in ("pending", "rejected")}


def _show(net, sw, hosts):
    """Thiết bị đã dựng xong: cho phần giám sát thấy nó (thiết bị chờ duyệt vẫn được giấu theo trạng thái)"""
    for node in [sw] + [net.get(h["name"]) for h in hosts]:
        node.building = False


def find(net, serial):
    """Switch tiếp nhận có số serial này (None nếu không có)."""
    return next((s for s in devices(net) if _info(s)["serial"] == serial), None)


def _parent(net, name):
    """Switch cha hợp lệ: switch đã khai báo của mạng, không phải switch nhà mạng WAN."""
    sw = next((s for s in list(net.switches) if s.name == name), None)
    if sw is None or mininet.is_foreign(sw):
        raise ValueError(f"Mạng đang chạy không có switch {name}")
    if getattr(sw, "wan", None) or (getattr(sw, "params", None) or {}).get("wan"):
        raise ValueError(f"{name} là switch của nhà mạng WAN, không cắm thiết bị truy cập vào đây")
    return sw


def _free_name(net, prefix):
    """Tên chưa dùng đầu tiên theo tiền tố"""
    n = 1
    while f"{prefix}{n}" in net:
        n += 1
    return f"{prefix}{n}"


def _check_ip(ip, gw):
    """IP dạng a.b.c.d/nn và gateway (có thể trống) -> (ip, gw)."""
    try:
        itf = ipaddress.ip_interface(str(ip))
        if "/" not in str(ip) or itf.network.prefixlen >= 31:
            raise ValueError
        if gw:
            ipaddress.ip_address(str(gw))
    except ValueError:
        raise ValueError(f"Địa chỉ không hợp lệ: {ip} (gateway {gw})")
    return str(ip), (str(gw) if gw else None)


def new_hosts(net, items, reserved=()):
    """Máy phía sau switch mới [{ip, gw, label}] -> thêm tên h<số> nối tiếp máy của sơ đồ (bỏ máy do intent LAN tạo); ip trống: chờ chọn VLAN lúc duyệt."""
    items = items or []
    if not isinstance(items, list) or len(items) > MAX_HOSTS:
        raise ValueError(f"Tối đa {MAX_HOSTS} máy phía sau switch mới")
    last = max((int(m.group(1)) for h in list(net.hosts) if h.name not in reserved for m in [HOST_RE.match(h.name)] if m),
               default=0)
    while any(f"h{last + k}" in net for k in range(1, len(items) + 1)):
        last += 1
    out = []
    for k, it in enumerate(items, 1):
        ip, gw = _check_ip(it.get("ip"), it.get("gw")) if it.get("ip") else (None, None)
        out.append({"name": f"h{last + k}", "ip": ip, "gw": gw, "label": str(it.get("label") or f"PC mới {k}")[:40]})
    return out


def _known_hosts(net, items, own=()):
    """Máy phía sau thiết bị đã duyệt, giữ tên cũ (khôi phục sau khi dựng lại mạng)."""
    items = items or []
    if not isinstance(items, list) or len(items) > MAX_HOSTS:
        raise ValueError(f"Tối đa {MAX_HOSTS} máy phía sau một switch")
    out = []
    for it in items:
        name = str(it.get("name") or "")
        if not HOST_RE.match(name) or (name in net and name not in own):
            raise ValueError(f"Tên máy {name or '(trống)'} không hợp lệ hoặc đã có trong mạng")
        if not it.get("ip"):
            raise ValueError(f"Máy {name} chưa có địa chỉ IP: chọn VLAN cho máy phía sau rồi duyệt")
        ip, gw = _check_ip(it.get("ip"), it.get("gw"))
        out.append({"name": name, "ip": ip, "gw": gw, "label": str(it.get("label") or name)[:40],
                    **({"vlan": vlans.check_vlan(name, it["vlan"])} if it.get("vlan") is not None else {}),
                    **({"mac": it["mac"]} if it.get("mac") else {})})
    return out


def _build(net, name, dpid, parent, port, hosts):
    """Tạo switch nối vào cổng port (None: cổng mới) của switch cha cùng các máy phía sau -> (switch, cổng phía switch cha)"""
    extra = {}
    if net.controllers and not mininet.sdn_managed(parent):
        from mininet.node import OVSBridge

        extra["cls"] = OVSBridge
    sw = net.addSwitch(name, dpid=dpid, **extra)
    sw.building = True
    link = net.addLink(sw, parent, **({"port2": port} if port is not None else {}))
    made, tags = [], {}
    for h in hosts:
        node = net.addHost(h["name"], ip=h["ip"], **({"defaultRoute": f"via {h['gw']}"} if h.get("gw") else {}),
                           **({"mac": h["mac"]} if h.get("mac") else {}))
        node.building = True
        edge = net.addLink(node, sw, **({"addr1": h["mac"]} if h.get("mac") else {})).intf2
        if h.get("vlan") is not None:
            tags[edge.name] = h["vlan"]
        made.append(node)
    sw.start(net.controllers)
    for edge, vlan in tags.items():
        sw.vsctl("set", "Port", edge, f"tag={vlan}")
    mininet.attach_edge(parent, link.intf2)
    for node in made:
        node.configDefault()
    return sw, link.intf2


def _remove(net, sw):
    """Gỡ switch tiếp nhận cùng các máy phía sau khỏi mạng đang chạy -> số cổng của switch cha mà nó cắm vào."""
    d = _info(sw)
    sw.building = True
    parent = net.get(d["parent"]) if d["parent"] in net else None
    port = None
    if parent is not None:
        intf = next((i for i in parent.intfList() if i.name == d["port"]), None)
        port = parent.ports.get(intf) if intf is not None else None
    for h in d.get("hosts") or ():
        mininet.del_node(net, h["name"])
    mininet.del_node(net, sw.name)
    return port


def _macs(net, hosts):
    """Các máy kèm MAC đang dùng, để dựng lại vẫn giữ MAC cũ"""
    out = []
    for h in hosts or ():
        mac = None
        if h["name"] in net:
            try:
                mac = net.get(h["name"]).MAC()
            except Exception:
                mac = None
        out.append({**h, **({"mac": mac} if mac else {})})
    return out


def _attach_info(net, sw, d, hosts):
    """Gắn thông tin tiếp nhận vào switch và các máy phía sau"""
    d["hosts"] = [{k: v for k, v in h.items() if k != "mac"} for h in hosts]
    sw.onboard = d
    for h in hosts:
        net.get(h["name"]).onboard = d


def _isolate(net, name, dpid, parent, port, hosts, d):
    """Dựng switch chưa cấu hình nối vào switch cha, cổng phía switch cha ở VLAN cách ly -> switch"""
    sw, intf = _build(net, name, dpid, parent, port, hosts)
    parent.vsctl("set", "Port", intf.name, f"tag={QUARANTINE_VLAN}")
    _attach_info(net, sw, {**d, "parent": parent.name, "port": intf.name, "state": "pending"}, hosts)
    _show(net, sw, hosts)
    return sw


def describe(net, sw):
    """Thông tin một switch tiếp nhận như switch cha thấy (LLDP) hoặc ONOS thấy (switch SDN)."""
    d = _info(sw)
    sdn = mininet.sdn_managed(sw) and bool(net.controllers)
    hosts = []
    for h in d.get("hosts") or ():
        node = net.get(h["name"]) if h["name"] in net else None
        mac = None
        if node is not None:
            try:
                mac = node.MAC()
            except Exception:
                mac = None
        hosts.append({**{k: v for k, v in h.items() if k != "mac"}, "mac": mac})
    return {"serial": d["serial"], "name": sw.name, "dpid": sw.dpid, "device": onos.device_id(sw.dpid) if sdn else None,
            "state": d["state"], "parent": d["parent"], "port": d["port"], "sdn": sdn, "model": d.get("model") or MODEL,
            "since": d.get("since"), "adopted_at": d.get("adopted_at"), "hosts": hosts,
            "seen_by": "onos" if sdn else "lldp"}


def view(net):
    """Bảng thiết bị mới: switch cha thấy hàng xóm LLDP lạ, hoặc ONOS thấy switch lạ nối vào."""
    return {"time": time.time(), "quarantine_vlan": QUARANTINE_VLAN, "devices": [describe(net, s) for s in devices(net)]}


def plug(net, req, reserved=()):
    """Mô phỏng kỹ thuật viên cắm switch mới (chưa cấu hình) vào cổng trống của switch cha: cổng đó vào VLAN cách ly."""
    serial = check_serial(req.get("serial"))
    if find(net, serial) is not None:
        raise ValueError(f"Thiết bị {serial} đã cắm vào mạng")
    parent = _parent(net, req.get("parent"))
    dpid = dpid_of(serial)
    if any(getattr(s, "dpid", None) == dpid for s in list(net.switches)):
        raise ValueError(f"Đã có switch mang DPID {dpid}")
    hosts = new_hosts(net, req.get("hosts"), reserved)
    sw = _isolate(net, _free_name(net, "new"), dpid, parent, None, hosts,
                  {"serial": serial, "model": str(req.get("model") or MODEL)[:60], "since": time.time()})
    return {"device": describe(net, sw)}


def _keep_vlans(table, hosts):
    """Ghi VLAN access của các máy phía sau vào bảng VLAN dựng sẵn của mạng (máy không có VLAN thì bỏ khỏi bảng)"""
    for h in hosts if table is not None else ():
        table.pop(h["name"], None)
        if h.get("vlan") is not None:
            table[h["name"]] = h["vlan"]


def adopt(net, spec, sdn=None, labels=None, table=None):
    """Đưa thiết bị đã duyệt vào mạng: đặt tên, nạp cấu hình, gán VLAN và IP cho máy phía sau; trial: còn chờ ping thử gateway"""
    serial = check_serial(spec.get("serial"))
    name = check_name(spec.get("name"))
    label = str(spec.get("label") or name)[:60]
    cur = find(net, serial)
    if cur is not None and cur.name == name and _info(cur)["state"] == "active":
        return {"changed": False, "device": describe(net, cur), "steps": []}
    if name in net and net.get(name) is not cur:
        raise ValueError(f"Đã có thiết bị tên {name} trong mạng")
    old = _info(cur) if cur is not None else None
    parent = _parent(net, old["parent"] if old else spec.get("parent"))
    if old:
        own = {h["name"] for h in old.get("hosts") or ()}
        given = {h["name"]: h for h in spec.get("hosts") or () if isinstance(h, dict) and h.get("name")}
        hosts = [{**h, **{k: v for k, v in (given.get(h["name"]) or {}).items() if k in ("ip", "gw", "vlan") and v is not None}}
                 for h in _macs(net, old.get("hosts"))]
        hosts = _known_hosts(net, hosts, own)
        port = _remove(net, cur)
    else:
        hosts = _known_hosts(net, spec.get("hosts"))
        port = None
    labels_of = {h["name"]: h["label"] for h in spec.get("hosts") or () if isinstance(h, dict) and h.get("name")}
    for h in hosts:
        h["label"] = str(labels_of.get(h["name"]) or h["label"])[:40]
    sw, intf = _build(net, name, dpid_of(serial), parent, port, hosts)
    _attach_info(net, sw, {"serial": serial, "model": (old or {}).get("model") or str(spec.get("model") or MODEL)[:60],
                           "parent": parent.name, "port": intf.name, "state": "trial" if spec.get("trial") else "active",
                           "since": (old or {}).get("since") or time.time(), "adopted_at": time.time()}, hosts)
    _keep_vlans(table, hosts)
    steps = [f"mininet> py net.delNode(net['{cur.name}'])"] if cur is not None else []
    steps += [f"mininet> py net.addSwitch('{name}', dpid='{sw.dpid}')",
              f"mininet> py net.addLink(net['{name}'], net['{parent.name}'])",
              f"mininet> py net['{name}'].start(net.controllers)",
              f"mininet> py net['{parent.name}'].attach('{intf.name}')"]
    steps += [f"mininet> py net.addHost('{h['name']}', ip='{h['ip']}')" for h in hosts]
    steps += [f"ovs-vsctl set Port {edge} tag={vlan}" for edge, vlan in _tags(net, hosts).items()]
    try:
        steps += _join_onos(net, sw, sdn, onos.display_name(name, label))
    finally:
        _show(net, sw, hosts)
    if labels is not None:
        labels[name] = label
        for h in hosts:
            labels[h["name"]] = h["label"]
    return {"changed": True, "device": describe(net, sw), "steps": steps}


def _join_onos(net, sw, sdn, label):
    """Switch do ONOS điều khiển: chờ ONOS nhận switch, cài flow nền, đặt tên hiển thị -> lệnh đã chạy"""
    if sdn is None or not mininet.sdn_managed(sw) or not net.controllers:
        return []
    dev = onos.device_id(sw.dpid)
    sdn.prepare([dev])
    try:
        sdn.set_names({dev: label})
    except ValueError:
        pass
    return [onos.fmt(onos.base_flows([dev]))]


def _tags(net, hosts):
    """{cổng của switch nối máy: VLAN access} của các máy có VLAN"""
    out = {}
    for h in hosts:
        if h.get("vlan") is not None:
            intf = net.get(h["name"]).defaultIntf()
            link = intf.link
            out[(link.intf2 if link.intf1 is intf else link.intf1).name] = h["vlan"]
    return out


def check(net, serial, neighbor=None, timeout=CHECK_S):
    """Từng máy phía sau thiết bị đang duyệt thử ping gateway của mình, thử lại tới hết timeout giây; máy nào cũng tới được thì thiết bị thành đang hoạt động"""
    serial = check_serial(serial)
    sw = find(net, serial)
    if sw is None:
        raise ValueError(f"Không có thiết bị {serial} trong mạng")
    d, t0, rows = _info(sw), time.time(), {}
    left = [h for h in d.get("hosts") or () if h.get("gw")]
    while left:
        for h in list(left):
            if mininet.ping_from(net, h["name"], h["gw"]):
                rows[h["name"]] = {"host": h["name"], "gw": h["gw"], "ok": True}
                left.remove(h)
        if not left or time.time() - t0 >= timeout:
            break
        time.sleep(0.5)
    for h in left:
        out, _, _ = net.get(h["name"]).pexec(["ip", "neigh", "show", h["gw"]])
        rows[h["name"]] = {"host": h["name"], "gw": h["gw"], "ok": False, "arp": "lladdr" in (out or "")}
    res = {"reached": not left, "rows": [rows[h["name"]] for h in d.get("hosts") or () if h["name"] in rows],
           "seconds": round(time.time() - t0, 1)}
    if not left:
        d["state"] = "active" if d["state"] == "trial" else d["state"]
    elif neighbor and neighbor in net:
        res["neighbor"] = {"host": neighbor, "ok": mininet.ping_from(net, neighbor, left[0]["gw"])}
    return {**res, "device": describe(net, sw)}


def quarantine(net, serial, sdn=None, labels=None, table=None):
    """Đưa thiết bị duyệt thử không đạt về chờ duyệt: gỡ cấu hình vừa nạp, IP và VLAN của máy phía sau, cổng switch cha trở lại VLAN cách ly"""
    serial = check_serial(serial)
    sw = find(net, serial)
    if sw is None:
        raise ValueError(f"Không có thiết bị {serial} trong mạng")
    d = _info(sw)
    if d["state"] == "active":
        raise ValueError(f"Thiết bị {serial} đã được duyệt: muốn bỏ thì gỡ khỏi mạng")
    if d["state"] != "trial":
        return {"changed": False, "device": describe(net, sw), "gone": []}
    warning = None
    if sdn is not None and mininet.sdn_managed(sw) and net.controllers:
        try:
            sdn.purge([onos.device_id(sw.dpid)])
        except ValueError as e:
            warning = f"ONOS: {e}"
    gone, dpid, parent = [sw.name] + [h["name"] for h in d.get("hosts") or ()], sw.dpid, net.get(d["parent"])
    hosts = [{**{k: v for k, v in h.items() if k != "vlan"}, "ip": None, "gw": None} for h in _macs(net, d.get("hosts"))]
    port = _remove(net, sw)
    for name in gone:
        (labels if labels is not None else {}).pop(name, None)
        (table if table is not None else {}).pop(name, None)
    sw = _isolate(net, _free_name(net, "new"), dpid, parent, port, hosts, {k: d[k] for k in ("serial", "model", "since") if k in d})
    return {"changed": True, "device": describe(net, sw), "gone": gone, "warning": warning}


def reject(net, serial):
    """Từ chối thiết bị: tắt cổng phía switch cha (cách ly hẳn); thiết bị còn cắm cho tới khi kỹ thuật viên rút ra."""
    serial = check_serial(serial)
    sw = find(net, serial)
    if sw is None:
        raise ValueError(f"Không có thiết bị {serial} trong mạng")
    d = _info(sw)
    if d["state"] == "active":
        raise ValueError(f"Thiết bị {serial} đã được duyệt: muốn bỏ thì gỡ khỏi mạng")
    parent = net.get(d["parent"])
    out, err, code = parent.pexec(["ip", "link", "set", "dev", d["port"], "down"])
    if code != 0:
        raise ValueError(f"Không tắt được cổng {d['port']}: {(err or out).strip() or 'mã lỗi ' + str(code)}")
    d["state"] = "rejected"
    return {"device": describe(net, sw), "steps": [f"{parent.name}$ ip link set dev {d['port']} down"]}


def unplug(net, serial, sdn=None, table=None):
    """Rút thiết bị khỏi mạng (mô phỏng kỹ thuật viên tháo ra, hoặc gỡ thiết bị đã duyệt)."""
    serial = check_serial(serial)
    sw = find(net, serial)
    if sw is None:
        raise ValueError(f"Không có thiết bị {serial} trong mạng")
    d = _info(sw)
    name, dev = sw.name, (onos.device_id(sw.dpid) if mininet.sdn_managed(sw) and net.controllers else None)
    if sdn is not None and dev and d["state"] in ("active", "trial"):
        sdn.purge([dev])
    _remove(net, sw)
    _keep_vlans(table, [{"name": h["name"]} for h in d.get("hosts") or ()])
    if sdn is not None and dev:
        sdn.run(["onos", "DELETE", f"/devices/{dev}"])
    return {"serial": serial, "name": name, "removed": [name] + [h["name"] for h in d.get("hosts") or ()]}
