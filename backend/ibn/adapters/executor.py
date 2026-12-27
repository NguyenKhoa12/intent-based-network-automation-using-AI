import ipaddress
import re
import time

from . import dci, fabric, firewall, gateway, ha, l3core, mininet, onos, ovs, router, seggw, services, trunk


def planner_acl_keys(iid, op, ip_of):
    """Khóa các luật iptables của một thao tác gw_deny — cùng cách tính với phần xem trước ở backend"""
    src = list(op["src_nets"]) + [ip for ip in (ip_of(h) for h in op["src_hosts"]) if ip]
    dst = list(op["dst_nets"]) + [ip for ip in (ip_of(h) for h in op["dst_hosts"]) if ip]
    return [gateway.acl_key(iid, s, d, m) for s in src for d in dst for m in (op["match"] or [{}])]

NAME_RE = re.compile(r"^[A-Za-z0-9_\-]{1,32}$")
DPID_RE = re.compile(r"^[0-9a-f]{16}$")
TYPES = ("vlan", "block", "lan", "sdwan", "qos", "route", "acl", "allow")
MAX_RATE = 10000
MAX_MATCH = 10
MAX_INTENTS = 500
MAX_OPS = 200
MAX_ACL_SIDE = 60
GW_READY_S = 10
VRRP_READY_S = 12
VRRP_GONE_S = 5
VRRP_RECHECK_S = 5
MAX_INTENT_ID = 1 << 62


def _ofctl_switch(argv):
    """Switch mà một lệnh ovs-ofctl tác động tới (tham số thứ hai không phải tùy chọn, sau tên lệnh con)."""
    args = [a for a in argv[1:] if not a.startswith("-")]
    return args[1] if len(args) > 1 else None


def _fmt(argv):
    """Lệnh dạng chữ (hiển thị, ghi log, đếm số lệnh): lời gọi REST của ONOS hoặc lệnh OVS."""
    return onos.fmt(argv) if argv[0] == "onos" else ovs.fmt(argv)


def _name(v, what):
    """Kiểm tra tên thiết bị hợp lệ"""
    if not isinstance(v, str) or not NAME_RE.match(v):
        raise ValueError(f"{what} không hợp lệ")
    return v


def _ip(v):
    """Kiểm tra địa chỉ IPv4 (có thể kèm prefix) hợp lệ"""
    try:
        ip = ipaddress.ip_interface(v)
    except (TypeError, ValueError):
        raise ValueError("Địa chỉ IP không hợp lệ") from None
    if ip.version != 4:
        raise ValueError("Địa chỉ IP không hợp lệ")
    return str(ip)


def _vlan(v):
    """Kiểm tra VLAN ID trong 1–4094"""
    if type(v) is not int or not 1 <= v <= 4094:
        raise ValueError("VLAN ID không hợp lệ")
    return v


def _net(v):
    """Kiểm tra dải IPv4 hợp lệ"""
    try:
        net = ipaddress.ip_network(v)
    except (TypeError, ValueError):
        raise ValueError("Dải IP không hợp lệ") from None
    if net.version != 4:
        raise ValueError("Dải IP không hợp lệ")
    return str(net)


def _clean_op(o):
    """Kiểm tra và chuẩn hóa một thao tác sửa sơ đồ (thêm switch / host, đổi IP...)"""
    kind = o.get("op") if isinstance(o, dict) else None
    if kind == "add_switch":
        if not isinstance(o.get("dpid"), str) or not DPID_RE.match(o["dpid"]):
            raise ValueError("DPID không hợp lệ")
        return {"op": kind, "name": _name(o.get("name"), "Tên switch"), "dpid": o["dpid"], "uplink": _name(o.get("uplink"), "Tên switch")}
    if kind == "add_host":
        return {"op": kind, "name": _name(o.get("name"), "Tên host"), "ip": _ip(o.get("ip")), "attach": _name(o.get("attach"), "Tên switch")}
    if kind == "set_ip":
        return {"op": kind, "host": _name(o.get("host"), "Tên host"), "ip": _ip(o.get("ip"))}
    if kind == "set_access_vlan":
        return {"op": kind, "host": _name(o.get("host"), "Tên host"), "vlan": _vlan(o.get("vlan"))}
    if kind == "set_rate_limit":
        rate = o.get("rate")
        if type(rate) is not int or not 1 <= rate <= MAX_RATE:
            raise ValueError(f"Băng thông phải là số nguyên 1–{MAX_RATE} Mbps")
        return {"op": kind, "host": _name(o.get("host"), "Tên host"), "rate": rate}
    if kind == "add_gateway":
        return {"op": kind, "vlan": _vlan(o.get("vlan")), "ip": _ip(o.get("ip"))}
    if kind == "add_proxy_gateway":
        return {"op": kind, "vlan": _vlan(o.get("vlan"))}
    if kind == "add_gw_route":
        return {"op": kind, "host": _name(o.get("host"), "Tên host"), "vlan": _vlan(o.get("vlan"))}
    if kind == "set_queue":
        low, prio = o.get("min"), o.get("priority")
        if low is not None and (type(low) is not int or not 1 <= low <= ovs.UPLINK_MBPS):
            raise ValueError(f"Băng thông bảo đảm phải là số nguyên 1–{ovs.UPLINK_MBPS} Mbps")
        if prio not in (None, "high", "low") or (low is None and prio is None):
            raise ValueError("Hàng đợi QoS cần băng thông bảo đảm hoặc mức ưu tiên")
        return {"op": kind, "host": _name(o.get("host"), "Tên host"), "min": low, "priority": prio}
    if kind == "gw_deny":
        out = {"op": kind}
        for k in ("src", "dst"):
            nets, hosts = o.get(k + "_nets"), o.get(k + "_hosts")
            if not isinstance(nets, list) or not isinstance(hosts, list) or not nets + hosts or len(nets + hosts) > MAX_ACL_SIDE:
                raise ValueError("Phía nguồn / đích của ACL không hợp lệ")
            out[k + "_nets"] = [_net(x) for x in nets]
            out[k + "_hosts"] = [_name(x, "Host") for x in hosts]
        match = o.get("match")
        if not isinstance(match, list) or len(match) > MAX_MATCH:
            raise ValueError("Bộ lọc dịch vụ không hợp lệ")
        out["match"] = [router.check_match(m) for m in match]
        return out
    if kind == "add_route":
        return {"op": kind, "host": _name(o.get("host"), "Tên host"), "dst": _net(o.get("dst")),
                "via": _ip(o.get("via")).split("/")[0]}
    if kind == "map_vni":
        vni = o.get("vni")
        if type(vni) is not int or not 1 <= vni <= fabric.MAX_VNI:
            raise ValueError("VNI không hợp lệ")
        return {"op": kind, "vlan": _vlan(o.get("vlan")), "vni": vni}
    if kind == "add_acl_drop":
        return {"op": kind, "src": _name(o.get("src"), "Host"), "dst": _name(o.get("dst"), "Host")}
    if kind == "fw_allow":
        out = {"op": kind, "src": firewall.check_ref(o.get("src")), "dst": firewall.check_ref(o.get("dst"))}
        out["site"] = None if o.get("site") is None else _name(o.get("site"), "Site")
        if type(o.get("only")) is not bool:
            raise ValueError("Cờ \"chỉ cho phép\" không hợp lệ")
        out["only"] = o["only"]
        if o.get("deny") is not None:
            if type(o["deny"]) is not bool or (o["deny"] and o["only"]):
                raise ValueError("Cờ chặn giữa vùng không hợp lệ")
            out["deny"] = o["deny"]
        match = o.get("match")
        if not isinstance(match, list) or len(match) > MAX_MATCH:
            raise ValueError("Bộ lọc dịch vụ không hợp lệ")
        out["match"] = [router.check_match(m) for m in match]
        return out
    if kind == "steer":
        wan = router.path_value(router.path_members(o.get("wan")))
        match = o.get("match")
        if not isinstance(match, list) or len(match) > MAX_MATCH:
            raise ValueError("Bộ lọc lưu lượng không hợp lệ")
        site, peer = _name(o.get("site"), "Site"), _name(o.get("peer"), "Site")
        if site == peer:
            raise ValueError("Hai đầu của chính sách SD-WAN phải là hai site khác nhau")
        return {"op": kind, "site": site, "peer": peer, "wan": wan, "match": [router.check_match(m) for m in match]}
    raise ValueError("Thao tác không hỗ trợ")


def clean_plan(plan):
    """Kiểm tra kế hoạch nhận từ backend trước khi đụng tới mạng."""
    items = plan.get("intents") if isinstance(plan, dict) else None
    if not isinstance(items, list) or len(items) > MAX_INTENTS:
        raise ValueError("Kế hoạch không hợp lệ")
    out = []
    for it in items:
        if not isinstance(it, dict) or type(it.get("id")) is not int or it.get("type") not in TYPES:
            raise ValueError("Intent không hợp lệ")
        if it["type"] == "sdwan" and not 0 < it["id"] <= router.MAX_INTENT_ID:
            raise ValueError(f"Id intent SD-WAN phải từ 1 đến {router.MAX_INTENT_ID}")
        if it["type"] == "qos" and not 0 < it["id"] <= ovs.MAX_QUEUE:
            raise ValueError(f"Id intent QoS phải từ 1 đến {ovs.MAX_QUEUE}")
        ops = it.get("ops")
        if not isinstance(ops, list) or len(ops) > MAX_OPS:
            raise ValueError("Danh sách thao tác không hợp lệ")
        out.append({"id": it["id"], "type": it["type"], "ops": [_clean_op(o) for o in ops]})
    return out


class PlanExecutor:
    def __init__(self, net, switch_kind, exec_fn, read_topology, wan=None, run_in=None, fabric_model=None, sdn=None):
        """Bộ thực thi kế hoạch intent trên mạng Mininet đang chạy (OVS, gateway, router, ONOS)"""
        self.net = net
        self.normal = switch_kind in ("bridge", "onos")
        self.sdn = sdn
        self.exec = exec_fn
        self.read_topology = read_topology
        self.dyn = {}
        self.orig_ips = {h.name: mininet.host_ip(h) for h in net.hosts if h.IP()}
        self.wan = wan
        self.fabric = fabric_model
        self.run_in = run_in or (lambda name, argv: mininet.run_in(net, name, argv))
        self.gw_switch = None
        self.l3_used = False
        self.dci_used = False
        self.trunks = False
        self.seg_want = {}
        self.last = None
        self.seg_have = {}
        self.seg_sig = {}
        self.edge_have = {}
        self.on_routing = None
        self.on_vrrp = None

    def _plan_flags(self, plan):
        """Đọc cờ của kế hoạch (có cấu hình trunk / VLAN pruning hay không)"""
        self.trunks = isinstance(plan, dict) and plan.get("trunks") is True

    def apply(self, plan):
        """Đưa mạng về đúng kế hoạch, chỉ đổi phần chênh lệch."""
        items = clean_plan(plan)
        self._plan_flags(plan)
        t0 = time.time()
        results = self._precheck(items)
        errors, changes = self._sync_nodes(items, results)
        changes += self._sync_vnis(items, results, errors, "add")
        targets = self._ip_targets(items, results)
        self.seg_want = self._seg_wanted(items, results, targets)
        self.last = (items, results, targets)
        topo = self._topo(targets)
        ready = self._ovs_items(items, results)
        want, bad = ovs.configured(ready, topo, self._trunk_terms(items, results))
        for iid, e in bad.items():
            results[iid].update(ok=False, error=e)
        have, err = self._observe(topo, want)
        if err:
            for iid in set(want["owners"].values()) | set(want["qos_owners"].values()) | {f["intent"] for f in want["flows"].values()}:
                results[iid].update(ok=False, error=err)
            errors.append(err)
            before, after = [], []
        else:
            for argv in self._base_drift(have)[1]:
                e = self._run(argv)
                changes.append(_fmt(argv))
                if e:
                    errors.append(e)
            before, after = ovs.fix_commands(ovs.compare(want, have, topo, self._segments(items, results)),
                                             acl_fix=self._acl_fix(have), qos_fix=self._qos_fix(topo, want))
            after = [x for x in after if not ovs.is_trunk_cmd(x[1])]
        for owner, argv in before:
            e = self._run(argv)
            changes.append(_fmt(argv))
            if e and owner in results:
                r = results[owner]
                r.update(ok=False, error="; ".join(x for x in (r["error"], e) if x))
        if self.sdn and any(a[0] == "onos" and a[1] == "POST" for _, a in before):
            try:
                left = self.sdn.wait_added(list(self._devices().values()))
            except ValueError as e:
                left = 0
                errors.append(str(e))
            if left:
                errors.append(f"{left} luật chặn chưa lên switch sau {onos.ADDED_TIMEOUT} giây (ONOS còn PENDING_ADD)")
        changes += self._sync_ips(targets)
        changes += self._sync_l3(items, results, errors, targets)
        changes += self._sync_dci(items, results, errors)
        changes += self._sync_seg(items, results, errors, targets)
        for _, argv in after:
            e = self._run(argv)
            changes.append(_fmt(argv))
            if e:
                errors.append(e)
        changes += self._sync_vnis(items, results, errors, "remove")
        changes += self._trunk_pass([x for x in ready if x[0] not in bad], items, results, errors, targets)
        self._gw_ready(items, results, errors, targets)
        if "trunks" in want:
            topo["trunk_want"] = want["trunks"]
        for iid, ops in ready:
            if iid not in bad:
                results[iid]["commands"] = (mininet.steps(ops, topo) + [_fmt(c) for c in ovs.render(ops, topo, iid, self._flow_cmd(),
                                                                                                    self._qos_cmd())]
                                            + results[iid]["commands"])
        changes += self._sync_rules(items, results, errors)
        changes += self._sync_fw(items, results, errors, targets)
        changes += self._fresh_arp(ovs.tag_ports([argv for _, argv in before + after]))
        duration = round((time.time() - t0) * 1000)
        drift, _, drift_error = self._assess(items)
        return {
            "results": list(results.values()),
            "changes": changes,
            "reset": [_fmt(argv) for _, argv in after],
            "reset_errors": errors,
            "drift": None if drift_error else drift,
            "drift_error": drift_error,
            "duration_ms": duration,
        }

    def check(self, plan):
        """Đối chiếu mạng đang chạy với kế hoạch, KHÔNG thay đổi gì: các điểm lệch và việc sẽ làm nếu áp dụng lại."""
        items = clean_plan(plan)
        self._plan_flags(plan)
        t0 = time.time()
        drift, fix, err = self._assess(items)
        if err:
            raise ValueError(err)
        return {"drift": drift, "fix": fix, "duration_ms": round((time.time() - t0) * 1000)}

    def _assess(self, items):
        """So mạng với kế hoạch: thiết bị do intent tạo, IP thật của host, cấu hình OVS."""
        results = self._precheck(items)
        wanted = self._wanted_nodes(items, results)
        drift, fix, skip = [], [], set()
        for n, (iid, o) in wanted.items():
            if n not in self.dyn or self.dyn[n][1] != o:
                drift.append({"kind": "node", "name": n, "want": True, "have": n in self.dyn, "intents": [iid], "severity": ovs.MEDIUM})
                fix += mininet.steps(([{"op": "del_node", "name": n}] if n in self.dyn else []) + [o])
                skip.add(iid)
        for n, (iid, _) in self.dyn.items():
            if n not in wanted:
                drift.append({"kind": "node", "name": n, "want": False, "have": True, "intents": [iid], "severity": ovs.LOW})
                fix += mininet.steps([{"op": "del_node", "name": n}])
        targets = self._ip_targets(items, results)
        self.seg_want = self._seg_wanted(items, results, targets)
        ip_fix = []
        for h, (ip, owner) in targets.items():
            real = mininet.read_ip(self.net, h)
            if real is not None and real != ip:
                drift.append({"kind": "ip", "host": h, "want": ip, "have": real or None, "intents": [owner] if owner else [], "severity": ovs.MEDIUM})
                ip_fix += mininet.steps([{"op": "set_ip", "host": h, "ip": ip}])
        topo = self._topo(targets)
        want, _ = ovs.configured([x for x in self._ovs_items(items, results) if x[0] not in skip], topo,
                                 self._trunk_terms(items, results))
        have, err = self._observe(topo, want)
        if err:
            return drift, fix + ip_fix, err
        base, base_fix = self._base_drift(have)
        found = base + ovs.compare(want, have, topo, self._segments(items, results))
        before, after = ovs.fix_commands(found, acl_fix=self._acl_fix(have), qos_fix=self._qos_fix(topo, want))
        fix += [_fmt(a) for a in base_fix] + [_fmt(a) for _, a in before] + ip_fix + [_fmt(a) for _, a in after]
        l3_drift, l3_fix, err = self._l3_drift(items, results, targets)
        if err:
            return drift + found, fix, err
        vni_drift, vni_fix, err = self._vni_drift(items, results)
        if err:
            return drift + found + l3_drift, fix + l3_fix, err
        dci_drift, dci_fix, err = self._dci_drift(items, results)
        if err:
            return drift + found + l3_drift + vni_drift, fix + l3_fix + vni_fix, err
        seg_drift, seg_fix, err = self._seg_drift()
        if err:
            return drift + found + l3_drift + vni_drift + dci_drift, fix + l3_fix + vni_fix + dci_fix, err
        drift = drift + found + l3_drift + vni_drift + dci_drift + seg_drift
        fix = fix + l3_fix + vni_fix + dci_fix + seg_fix
        rules = self._rule_state(items, results)
        if rules[2]:
            return drift, fix, rules[2]
        r_drift, r_fix = self._rule_drift(*rules[:2])
        walls = self._fw_state(items, results, targets)
        if walls[2]:
            return drift + r_drift, fix + r_fix, walls[2]
        f_drift, f_fix = self._fw_drift(*walls[:2])
        return drift + r_drift + f_drift, fix + r_fix + f_fix, None

    def _precheck(self, items):
        """Kết quả ban đầu theo intent; intent mà mạng đang chạy không làm được thì đánh dấu lỗi ngay."""
        results = {it["id"]: {"id": it["id"], "ok": True, "commands": [], "error": None} for it in items}
        for it in items:
            r = results[it["id"]]
            if it["type"] == "sdwan":
                e = self._sdwan_error(it)
                if e:
                    r.update(ok=False, error=e)
                continue
            if any(o["op"] == "map_vni" for o in it["ops"]) and not self.fabric:
                r.update(ok=False, error="Mạng đang chạy không có VXLAN Fabric để cấp VNI")
                continue
            if it["type"] == "route" and gateway.ROUTER in self.net and not self.gw_switch:
                r.update(ok=False, error=f"Mạng đã có thiết bị tên {gateway.ROUTER} (trùng tên router gateway)")
                continue
            if not self.normal and any(o["op"] == "set_access_vlan" for o in it["ops"]):
                label = "LAN" if it["type"] == "lan" else "VLAN"
                r.update(ok=False, error=f"{label} (cổng access) chỉ áp dụng được khi mạng chạy ở chế độ switch tự học (bridge) "
                                         "hoặc OVS + ONOS")
                continue
            link = self._transit_overlap(it)
            if link:
                r.update(ok=False, error=f"Dải IP của LAN trùng dải {link} của liên kết giữa hai router biên trụ sở: chọn dải khác")
                continue
            missing = [o["host"] for o in it["ops"] if o["op"] == "set_ip" and o["host"] not in self.orig_ips]
            if missing:
                r.update(ok=False, error=f"Mạng đang chạy không có {', '.join(missing)}")
        return results

    def _transit_overlap(self, it):
        """Dải của liên kết giữa hai router biên (site có cặp dự phòng) mà dải IP của một intent LAN trùng vào; None nếu không trùng"""
        nets = {ipaddress.ip_interface(o["ip"]).network for o in it["ops"] if o["op"] in ("set_ip", "add_host") and "/" in str(o.get("ip"))}
        links = [s["ha"]["transit"]["net"] for s in ((self.wan or {}).get("sites") or {}).values() if s.get("ha")]
        return next((t for t in links if any(ipaddress.ip_network(t).overlaps(n) for n in nets)), None)

    @staticmethod
    def _ovs_items(items, results):
        """Các thao tác OVS của intent đã kiểm tra đạt -> [(id intent, thao tác)]"""
        return [(it["id"], it["ops"]) for it in items if results[it["id"]]["ok"]]

    @staticmethod
    def _segments(items, results):
        """VLAN -> id intent (phân đoạn của intent đang áp dụng được)."""
        return {o["vlan"]: it["id"] for it in items if results[it["id"]]["ok"] for o in it["ops"] if o["op"] == "set_access_vlan"}

    @staticmethod
    def _wanted_nodes(items, results):
        """Thiết bị do intent LAN tạo mà kế hoạch cần: tên -> (id intent, thao tác tạo)."""
        return {o["name"]: (it["id"], o) for it in items if results[it["id"]]["ok"]
                for o in it["ops"] if o["op"] in ("add_switch", "add_host")}

    def _ip_targets(self, items, results):
        """host -> (IP mong muốn dạng ip/prefix, id intent quy định IP đó hoặc None)"""
        want = {h: (ip, None) for h, ip in self.orig_ips.items()}
        for it in items:
            if results[it["id"]]["ok"]:
                for o in it["ops"]:
                    if o["op"] in ("set_ip", "add_host"):
                        want[o.get("host") or o["name"]] = (o["ip"], it["id"])
        return {h: v for h, v in want.items() if h in self.net}

    def _topo(self, targets):
        """Mô hình mạng hiện tại (cổng thật) với IP host SẼ mang: luật chặn tính theo IP đó"""
        topo = self.read_topology()
        for h, (ip, _) in targets.items():
            if h in topo["hosts"]:
                topo["hosts"][h]["ip"] = ip.split("/")[0]
        topo.setdefault("uplinks", mininet.uplink_ports(self.net, {h["port"] for h in topo["hosts"].values() if h["port"]}))
        if not self.trunks:
            for k in ("trunk_links", "trunk_attach"):
                topo.pop(k, None)
        return topo

    def _trunk_terms(self, items, results):
        """Điểm cuối của VLAN ngoài switch có host (trunk.py): router gateway với VLAN được định tuyến"""
        if not self.trunks:
            return None
        terms = {}
        if self.gw_switch:
            for it in items:
                if it["type"] == "route" and results[it["id"]]["ok"]:
                    for o in it["ops"]:
                        if o["op"] in ("add_gateway", "add_proxy_gateway"):
                            terms.setdefault(o["vlan"], set()).add(trunk.node_at(gateway.ROUTER, self.gw_switch))
        if self.wan:
            for name, vlans in self._dci_wanted(items, results)[0].items():
                for sw in mininet.attached_switches(self.net, name, self._lan_dev(name)):
                    for vlan in vlans:
                        terms.setdefault(vlan, set()).add(trunk.node_at(name, sw))
            for name, r in (self.seg_want or {}).items():
                for sw in mininet.attached_switches(self.net, name, r["dev"]):
                    for vlan, seg in r["segs"].items():
                        if not seg.get("bridge"):
                            terms.setdefault(vlan, set()).add(trunk.node_at(name, sw))
        return terms

    def _trunk_pass(self, ready, items, results, errors, targets):
        """Lượt trunk cuối của một lần áp dụng, theo sơ đồ MỚI NHẤT; ready: các intent đã cấu hình được lớp 2 (lỗi tuyến ở một máy không làm cả VLAN mất trunk)"""
        if not self.trunks:
            return []
        topo = self._topo(targets)
        want, _ = ovs.configured(ready, topo, self._trunk_terms(items, results))
        code, out = self._exec(ovs.trunk_read_argv())
        if code != 0:
            errors.append(f"Không đọc được cổng trunk ({_fmt(ovs.trunk_read_argv())}): {out or 'mã lỗi ' + str(code)}")
            return []
        try:
            trunks, marked = ovs.parse_trunks(out)
        except (ValueError, KeyError, TypeError, IndexError) as e:
            errors.append(f"Không hiểu kết quả đọc cổng trunk: {e}")
            return []
        before, after = ovs.fix_commands(ovs.trunk_drift(want, {"trunks": trunks, "trunk_marked": marked}))
        done = []
        for _, argv in before + after:
            e = self._run(argv)
            done.append(_fmt(argv))
            if e:
                errors.append(e)
        return done

    def _exec(self, argv):
        """Chạy một lệnh ovs-vsctl / ovs-ofctl / ONOS đã được phép, đổi tên cổng bond khi cần"""
        if argv[0] == "onos" and self.sdn:
            return self.sdn.run(argv)
        if argv[0] not in ("ovs-vsctl", "ovs-ofctl") or (
                self.sdn and argv[0] == "ovs-ofctl" and _ofctl_switch(argv) in self._devices()):
            return 1, "không được phép"
        bonds = mininet.bond_members(self.net) if argv[0] == "ovs-vsctl" else {}
        if bonds:
            code, out = self.exec(services.port_alias(argv, bonds))
            return code, (services.expand_bond_rows(out, bonds) if code == 0 and "Port" in argv else out)
        return self.exec(argv)

    def _run(self, argv):
        """Chạy một lệnh thay đổi cấu hình; trả về thông báo lỗi hoặc None."""
        code, msg = self._exec(argv)
        return None if code == 0 else f"{_fmt(argv)}: {msg or 'mã lỗi ' + str(code)}"

    def _observe(self, topo, want=None):
        """Đọc cấu hình đang có trên switch -> (cấu hình, None) hoặc (None, lỗi)."""
        devices = self._devices()
        plain = [s for s in topo["switches"] if s not in devices]
        reads = ovs.read_commands(plain) + ([onos.read_argv(), onos.meters_argv()] if self.sdn else [])
        outs = []
        for argv in reads:
            code, out = self._exec(argv)
            if code != 0:
                return None, f"Không đọc được cấu hình trên switch ({_fmt(argv)}): {out or 'mã lỗi ' + str(code)}"
            outs.append(out)
        try:
            n = ovs.STATE_READS
            have = ovs.observed(outs[:n], dict(zip(plain, outs[n:n + len(plain)])), topo)
            if not self.sdn:
                return have, None
            flows, meters = onos.parse_flows(outs[-2]), onos.parse_meters(outs[-1])
            switch_of = {d: s for s, d in devices.items()}
            have["flows"].update(onos.observed_flows(flows, switch_of, topo))
            have["qos"].update(onos.observed_qos(flows, meters, switch_of, topo,
                                                 onos.wanted_queues((want or {}).get("flows", {}))))
            missing = set(onos.base_missing(flows, list(devices.values())))
            have["base"] = sorted(s for s, d in devices.items() if d in missing)
            return have, None
        except (ValueError, KeyError, TypeError, IndexError) as e:
            return None, f"Không hiểu kết quả đọc cấu hình trên switch: {e}"

    def _devices(self):
        """{tên switch: mã thiết bị ONOS} của mọi switch đang nối ONOS (kể cả switch do intent LAN tạo)"""
        if not self.sdn:
            return {}
        return {s.name: onos.device_id(s.dpid) for s in self.net.switches
                if mininet.sdn_managed(s) and not mininet.is_foreign(s)}

    def _flow_cmd(self):
        """Chế độ onos: hàm tạo lệnh cài luật chặn qua ONOS cho ovs.render (None với switch tự học -> ovs-ofctl)"""
        if not self.sdn:
            return None
        devices = self._devices()
        return lambda sw, iid, match, act="drop": onos.add_flow(devices[sw], iid, match, act) if sw in devices else None

    def _qos_cmd(self):
        """Chế độ onos: hàm tạo lệnh giới hạn băng thông qua ONOS (meter) cho ovs.render"""
        if not self.sdn:
            return None
        devices = self._devices()
        return lambda h, rate, iid, queue: (onos.rate_limit(devices[h["switch"]], iid, h["ip"], rate, queue)
                                            if h["switch"] in devices else None)

    def _qos_fix(self, topo, want):
        """Chế độ onos: hàm tạo lệnh sửa lệch giới hạn băng thông qua ONOS cho ovs.fix_commands"""
        if not self.sdn:
            return None
        devices = self._devices()
        by_port = {h["port"]: h for h in topo["hosts"].values() if h.get("port")}
        queues = onos.wanted_queues(want.get("flows", {}))

        def fix(d):
            """Lệnh sửa QoS lệch trên ONOS cho một cổng (bỏ qua cổng không do ONOS quản lý)"""
            h = by_port.get(d["port"])
            if h is not None and h.get("switch") not in devices:
                return None
            return onos.fix_qos(d, devices, h, queues.get(h["ip"]) if h else None)
        return fix

    def _acl_fix(self, have):
        """Chế độ onos: hàm tạo lệnh sửa luật chặn qua ONOS cho ovs.fix_commands"""
        if not self.sdn:
            return None
        devices = self._devices()
        return lambda d: onos.fix_acl(d, have, devices) if d["switch"] in devices else None

    def _base_drift(self, have):
        """Chế độ onos: switch thiếu flow nền"""
        if not self.sdn or not have or not have.get("base"):
            return [], []
        devices = self._devices()
        drift = [{"kind": "sdn", "switch": s, "device": devices[s], "want": "NORMAL + ARP", "have": None, "intents": [],
                  "severity": ovs.HIGH} for s in have["base"]]
        return drift, [onos.base_flows([devices[s] for s in have["base"]])]

    def _sync_nodes(self, items, results):
        """Thiết bị do intent LAN tạo: xóa cái không còn trong kế hoạch (hoặc đổi thông số), tạo cái còn thiếu."""
        desired = self._wanted_nodes(items, results)
        errors, done = [], []
        stale = [n for n, (_, o) in self.dyn.items() if n not in desired or desired[n][1] != o]
        for n in sorted(stale, key=lambda n: self.dyn[n][1]["op"] != "add_host"):
            try:
                o = self.dyn[n][1]
                mininet.del_node(self.net, n)
                del self.dyn[n]
                done += mininet.steps([{"op": "del_node", "name": n}])
                if self.sdn and o["op"] == "add_switch":
                    self.sdn.purge([onos.device_id(o["dpid"])])
            except Exception as e:
                errors.append(f"Không xóa được {n}: {e}")
        for n, (iid, o) in desired.items():
            if n in self.dyn or not results[iid]["ok"]:
                continue
            try:
                mininet.add_node(self.net, o)
                self.dyn[n] = (iid, o)
                done += mininet.steps([o])
                if self.sdn and o["op"] == "add_switch" and mininet.sdn_managed(self.net.get(n)):
                    dev = onos.device_id(o["dpid"])
                    self.sdn.prepare([dev])
                    done.append(onos.fmt(onos.base_flows([dev])))
                    try:
                        self.sdn.set_names({dev: onos.display_name(n)})
                    except ValueError:
                        pass
            except Exception as e:
                results[iid].update(ok=False, error=f"Không tạo được {n}: {e}")
        return errors, done

    def _sync_ips(self, targets):
        """Đặt IP mong muốn cho host đang mang IP khác (so với IP thật đọc trong host)."""
        done = []
        for h, (ip, _) in targets.items():
            real = mininet.read_ip(self.net, h)
            if real is not None and real != ip:
                mininet.set_ip(self.net, h, ip)
                done += mininet.steps([{"op": "set_ip", "host": h, "ip": ip}])
        return done

    def _fresh_arp(self, ports):
        """Máy ở các cổng vừa đổi VLAN và máy cùng miền lớp 2 quên bảng ARP cũ (mục học được qua proxy ARP của router), như khi cắm lại dây mạng"""
        if not ports:
            return []
        hosts, dom = self.read_topology()["hosts"], self._l2_view()[0]
        hit = {dom.get(h["switch"]) for h in hosts.values() if h["port"] in ports} - {None}
        done = [n for n, h in sorted(hosts.items()) if dom.get(h["switch"]) in hit and n in self.net and self.net.get(n).defaultIntf()]
        for n in done:
            self.run_in(n, ["ip", "neigh", "flush", "dev", mininet.lan_dev(self.net.get(n))])
        return [f"# Xóa bảng ARP cũ của {len(done)} máy cùng nơi với máy vừa đổi VLAN"] if done else []

    def _l3_wanted(self, items, results, targets):
        """Cấu hình router gateway mong muốn: gws {VLAN: (ip/prefix hoặc None = proxy ARP, id intent)} routes"""
        gws, routes, gw_routes, acl = {}, {}, {}, {}
        skip = {v for r in (self.seg_want or {}).values() for v in r["segs"]}

        def ip_of(h):
            """IP (không kèm prefix) của máy trong danh sách đích"""
            return targets[h][0].split("/")[0] if h in targets else None

        for it in items:
            if not results[it["id"]]["ok"]:
                continue
            for o in it["ops"]:
                if o["op"] in ("add_gateway", "add_proxy_gateway", "add_gw_route") and o["vlan"] in skip:
                    continue
                if o["op"] == "add_gateway":
                    gws.setdefault(o["vlan"], (o["ip"], it["id"]))
                elif o["op"] == "add_proxy_gateway":
                    gws.setdefault(o["vlan"], (None, it["id"]))
                elif o["op"] == "add_route":
                    routes.setdefault(o["host"], {}).setdefault(o["dst"], (o["via"], it["id"]))
                elif o["op"] == "add_gw_route" and ip_of(o["host"]):
                    gw_routes.setdefault(f"{ip_of(o['host'])}/32", (o["vlan"], it["id"]))
                elif o["op"] == "gw_deny":
                    for k in planner_acl_keys(it["id"], o, ip_of):
                        acl.setdefault(k, it["id"])
        return gws, routes, gw_routes, acl

    def _l3_state(self, routes):
        """Đọc cấu hình đang có"""
        gw = {"gws": {}, "routes": {}, "acl": {"jump": False, "chain": False, "rules": {}}}
        if self.gw_switch:
            outs = []
            for argv in gateway.read_gateways_argv() + [gateway.read_netconf_argv(), gateway.read_routes_argv()]:
                code, out = self.run_in(gateway.ROUTER, argv)
                if code != 0:
                    return None, None, f"Không đọc được cấu hình router {gateway.ROUTER}: {out or 'mã lỗi ' + str(code)}"
                outs.append(out)
            gw["gws"] = gateway.parse_gateways(outs[0], outs[1])
            for vlan, on in gateway.parse_proxy(outs[2]).items():
                if vlan in gw["gws"]:
                    gw["gws"][vlan]["proxy"] = on
            gw["routes"] = gateway.parse_host_routes(outs[3])
            fwd, chain = gateway.acl_read_argv()
            code, ftext = self.run_in(gateway.ROUTER, fwd)
            if code != 0:
                return None, None, f"Không đọc được luật iptables trên {gateway.ROUTER}: {ftext or 'mã lỗi ' + str(code)}"
            code, ctext = self.run_in(gateway.ROUTER, chain)
            gw["acl"] = gateway.parse_acl(ftext, ctext if code == 0 else None)
        have = {}
        if routes or self.l3_used:
            hosts = sorted(set(self.read_topology()["hosts"]) | set(routes))
            for h in hosts:
                if h not in self.net:
                    continue
                code, out = self.run_in(h, gateway.read_routes_argv())
                if code != 0:
                    return None, None, f"Không đọc được bảng định tuyến của {h}: {out or 'mã lỗi ' + str(code)}"
                found = gateway.parse_routes(out)
                if found:
                    have[h] = found
        return gw, have, None

    def _seg_pair_commands(self, it):
        """Lệnh intent định tuyến chạy trên router site / switch lõi đang làm gateway của các phân đoạn: mở hai chiều giữa hai cổng con, trả lời ARP thay khi trùng dải"""
        vlans = sorted({o["vlan"] for o in it["ops"] if o["op"] in ("add_gateway", "add_proxy_gateway")})
        out = []
        for name, r in sorted((self.seg_want or {}).items()):
            mine = [v for v in vlans if v in r["segs"]]
            devs = {v: self._seg_dev(r["dev"], v, r["segs"][v]) for v in mine}
            out += [gateway.fmt(name, a) for i, x in enumerate(mine) for y in mine[i + 1:] for a in seggw.pair_rules(devs, (x, y))]
            out += [gateway.fmt(name, seggw.pneigh(ip, sub)) for ip, sub in sorted(self._core_proxies(r, mine))] if r.get("core") else []
        return out

    def _l3_commands(self, it, targets, gws):
        """Lệnh cấu hình đầy đủ của một intent định tuyến / ACL; gws: các VLAN đi qua router gateway riêng"""
        out = self._seg_pair_commands(it) if it["type"] == "route" else []
        for o in it["ops"]:
            if (o["op"] in ("add_gateway", "add_proxy_gateway", "add_gw_route") and o["vlan"] not in gws) or (o["op"] == "gw_deny" and not gws):
                continue
            if o["op"] == "add_gateway":
                out += [gateway.fmt(gateway.ROUTER, a) for a in gateway.gateway_add(o["vlan"], o["ip"])]
            elif o["op"] == "add_proxy_gateway":
                out += [gateway.fmt(gateway.ROUTER, a) for a in gateway.proxy_add(o["vlan"])]
            elif o["op"] == "add_gw_route" and o["host"] in targets:
                out.append(gateway.fmt(gateway.ROUTER, gateway.host_route_add(targets[o["host"]][0], o["vlan"])))
            elif o["op"] == "add_route":
                out.append(gateway.fmt(o["host"], gateway.route_add(o["dst"], o["via"])))
            elif o["op"] == "gw_deny":
                ip_of = lambda h: targets[h][0].split("/")[0] if h in targets else None  # noqa: E731
                out += [gateway.fmt(gateway.ROUTER, gateway.acl_rule(k)) for k in planner_acl_keys(it["id"], o, ip_of)]
        return out

    def _run_l3(self, node, argv, done):
        """Chạy một lệnh định tuyến trong namespace của node, ghi vào done; trả về thông báo lỗi hoặc None."""
        code, out = self.run_in(node, argv)
        done.append(gateway.fmt(node, argv))
        return None if code == 0 else f"{gateway.fmt(node, argv)}: {out or 'mã lỗi ' + str(code)}"

    def _host_off(self, name):
        """Máy đang rút dây hay không (cổng mạng của máy đang tắt nên kernel không nhận tuyến, nối lại dây mới đặt được)"""
        node = self.net.get(name)
        if node.defaultIntf() is None:
            return False
        dev = mininet.lan_dev(node)
        code, out = self.run_in(name, ["ip", "-o", "link", "show"])
        flags = re.search(rf"^\d+: {re.escape(dev)}(?:@\S+)?: <([^>]*)>", out, re.M) if code == 0 else None
        return bool(flags) and "UP" not in flags.group(1).split(",")

    def _run_host(self, h, argv, done):
        """Đặt tuyến trên máy h; máy đang rút dây thì bỏ qua, không tính là lỗi của intent"""
        return None if self._host_off(h) else self._run_l3(h, argv, done)

    @staticmethod
    def _gw_cmds(vlan, ip, cur):
        """Lệnh đưa một cổng con về đúng mong muốn (ip None = proxy ARP); cur = trạng thái đang có hoặc None."""
        if ip is None:
            return gateway.proxy_fix(vlan) if cur else gateway.proxy_add(vlan)
        if not cur:
            return gateway.gateway_add(vlan, ip)
        return (gateway.proxy_off(vlan) if cur.get("proxy") else []) + gateway.gateway_fix(vlan, ip)

    @staticmethod
    def _gw_ok(want_ip, cur):
        """Cổng con đang đúng mong muốn chưa (proxy None = kernel không báo trạng thái proxy ARP: không so phần đó)."""
        if not cur or not cur["up"]:
            return False
        if want_ip is None:
            return cur["ip"] is None and cur.get("proxy") is not False
        return cur["ip"] == want_ip and not cur.get("proxy")

    def _l2_view(self):
        """(miền lớp 2 của từng switch, tên campus của từng miền theo router biên SD-WAN nối vào miền đó)"""
        dom = mininet.l2_of_switches(self.net, set((self.fabric or {}).get("vteps", {})))
        site_of = {}
        for site, s in sorted((self.wan or {"sites": {}})["sites"].items()):
            sw = mininet.attached_switch(self.net, s["router"], s["lan_dev"])
            if sw in dom:
                site_of.setdefault(dom[sw], site)
        return dom, site_of

    def _gw_home(self, items, results, gws):
        """Miền lớp 2 cho router gateway: miền có máy của nhiều VLAN cần gateway nhất -> (switch lõi của miền, {id intent: lỗi})"""
        hosts = self.read_topology()["hosts"]
        dom, site_of = self._l2_view()
        reach, count = {}, {}
        for it in items:
            if it["type"] not in ("lan", "vlan") or not results[it["id"]]["ok"]:
                continue
            for o in it["ops"]:
                d = dom.get((hosts.get(o.get("host")) or {}).get("switch")) if o["op"] == "set_access_vlan" else None
                if d is not None and o["vlan"] in gws:
                    reach.setdefault(o["vlan"], set()).add(d)
                    count[d] = count.get(d, 0) + 1
        if not reach:
            return None, {}
        first = {}
        for it in items:
            if it["type"] == "route" and results[it["id"]]["ok"]:
                for o in it["ops"]:
                    for d in reach.get(o.get("vlan"), ()) if o["op"] in ("add_gateway", "add_proxy_gateway") else ():
                        first[d] = min(first.get(d, it["id"]), it["id"])
        cur = dom.get(self.gw_switch) if self.gw_switch else None
        home = max(sorted({d for ds in reach.values() for d in ds}),
                   key=lambda d: (sum(d in ds for ds in reach.values()), d == cur, -first.get(d, MAX_INTENT_ID), count.get(d, 0), -d))
        where = lambda d: site_of.get(d) or f"mạng lớp 2 #{d}"  # noqa: E731
        errs = {}
        for it in items:
            if it["type"] != "route" or not results[it["id"]]["ok"]:
                continue
            mine = [o["vlan"] for o in it["ops"] if o["op"] in ("add_gateway", "add_proxy_gateway") and o["vlan"] in reach]
            away = [v for v in mine if home not in reach[v]]
            if not away:
                continue
            sides = sorted({where(d) for v in mine for d in reach[v]})
            if len(sides) > 1 and not set.intersection(*(reach[v] for v in mine)):
                errs[it["id"]] = (f"Các LAN / VLAN của intent ở {', '.join(sides)}, không chung mạng lớp 2: định tuyến giữa các "
                                  f"campus đi qua router biên SD-WAN, router gateway {gateway.ROUTER} chỉ định tuyến trong một campus")
            else:
                errs[it["id"]] = (f"LAN / VLAN của intent ở {', '.join(sorted({where(d) for v in away for d in reach[v]}))}, còn router "
                                  f"gateway {gateway.ROUTER} đang phục vụ intent định tuyến ở {where(home)}: mạng có một router "
                                  "gateway nên hãy tắt hoặc xóa intent định tuyến ở đó trước")
        names = {sw for sw, d in dom.items() if d == home}
        wan_sw = {w["switch"] for site in (self.wan or {"sites": {}})["sites"].values() for w in site["wans"].values()}
        try:
            return mininet.core_switch(self.net, exclude=set(self.dyn) | wan_sw, within=names), errs
        except ValueError:
            return None, errs

    def _sync_l3(self, items, results, errors, targets):
        """Đưa router gateway về đúng kế hoạch: tạo router ở campus có các LAN cần định tuyến, dời router khi campus đổi"""
        done = []

        def fail(iid, msg):
            """Đánh dấu intent áp dụng lỗi, nối thêm thông báo lỗi"""
            r = results[iid]
            r.update(ok=False, error="; ".join(x for x in (r["error"], msg) if x))

        gws = self._l3_wanted(items, results, targets)[0]
        home = None
        if gws:
            home, away = self._gw_home(items, results, gws)
            for iid, msg in away.items():
                fail(iid, msg)
        gws, routes, gw_routes, acl = self._l3_wanted(items, results, targets)
        owners = [it for it in items if it["type"] in ("route", "acl") and results[it["id"]]["ok"]]
        routers = [it for it in owners if it["type"] == "route"]
        if gws and home and self.gw_switch:
            dom = self._l2_view()[0]
            if dom.get(home) != dom.get(self.gw_switch):
                try:
                    mininet.del_node(self.net, gateway.ROUTER)
                    done += mininet.steps([{"op": "del_node", "name": gateway.ROUTER}])
                    self.gw_switch = None
                except Exception as e:
                    errors.append(f"Không dời được {gateway.ROUTER} sang campus mới: {e}")
        if gws and not self.gw_switch:
            try:
                wan_sw = {w["switch"] for site in (self.wan or {"sites": {}})["sites"].values() for w in site["wans"].values()}
                sw = home or mininet.core_switch(self.net, exclude=set(self.dyn) | wan_sw)
                mininet.add_gateway(self.net, sw)
            except Exception as e:
                for it in routers:
                    fail(it["id"], f"Không tạo được router gateway: {e}")
                return done
            self.gw_switch = sw
            done += mininet.steps([{"op": "add_router", "name": gateway.ROUTER, "attach": sw}])
            if routers:
                results[routers[0]["id"]]["commands"] += mininet.steps([{"op": "add_router", "name": gateway.ROUTER, "attach": sw}])
        for it in owners:
            results[it["id"]]["commands"] += self._l3_commands(it, targets, gws)
            if it["type"] == "acl" and not gws and not self.seg_want:
                results[it["id"]]["commands"].insert(0, f"# Chưa có router {gateway.ROUTER} (chưa có intent định tuyến): "
                                                        "hai bên vốn đã cách ly, luật được cài khi có định tuyến")
        if routes:
            self.l3_used = True
        have, have_rt, err = self._l3_state(routes)
        if err:
            for it in owners:
                fail(it["id"], err)
            errors.append(err)
            return done
        if self.gw_switch:
            if not have["acl"]["chain"]:
                for argv in gateway.acl_setup():
                    e = self._run_l3(gateway.ROUTER, argv, done)
                    if e:
                        errors.append(e)
            elif not have["acl"]["jump"]:
                e = self._run_l3(gateway.ROUTER, gateway.acl_setup()[1], done)
                if e:
                    errors.append(e)
            for key, iid in sorted(acl.items(), key=lambda kv: str(kv[0])):
                if key not in have["acl"]["rules"]:
                    e = self._run_l3(gateway.ROUTER, gateway.acl_rule(key), done)
                    if e:
                        fail(iid, e)
        for vlan, (ip, iid) in sorted(gws.items()):
            cur = have["gws"].get(vlan)
            if self._gw_ok(ip, cur):
                continue
            for argv in self._gw_cmds(vlan, ip, cur):
                e = self._run_l3(gateway.ROUTER, argv, done)
                if e:
                    fail(iid, e)
                    break
        for dst, (vlan, iid) in sorted(gw_routes.items()):
            if have["routes"].get(dst) != vlan:
                e = self._run_l3(gateway.ROUTER, gateway.host_route_add(dst, vlan), done)
                if e:
                    fail(iid, e)
        for h, want in sorted(routes.items()):
            for dst, (via, iid) in sorted(want.items()):
                if have_rt.get(h, {}).get(dst) != via:
                    e = self._run_host(h, gateway.route_add(dst, via), done)
                    if e:
                        fail(iid, e)
        for h, cur in sorted(have_rt.items()):
            for dst in sorted(cur):
                if dst not in routes.get(h, {}):
                    e = self._run_l3(h, gateway.route_del(dst), done)
                    if e:
                        errors.append(e)
        for dst in sorted(d for d in have["routes"] if d not in gw_routes):
            e = self._run_l3(gateway.ROUTER, gateway.route_del(dst), done)
            if e:
                errors.append(e)
        for key in sorted((k for k in have["acl"]["rules"] if k not in acl), key=str):
            e = self._run_l3(gateway.ROUTER, have["acl"]["rules"][key], done)
            if e:
                errors.append(e)
        for vlan in sorted(v for v in have["gws"] if v not in gws):
            e = self._run_l3(gateway.ROUTER, gateway.gateway_del(vlan)[0], done)
            if e:
                errors.append(e)
        if not gws and self.gw_switch:
            try:
                mininet.del_node(self.net, gateway.ROUTER)
                self.gw_switch = None
                done += mininet.steps([{"op": "del_node", "name": gateway.ROUTER}])
            except Exception as e:
                errors.append(f"Không xóa được {gateway.ROUTER}: {e}")
        return done

    def _gw_ready(self, items, results, errors, targets):
        """Chờ router gateway ping được một máy của từng LAN nó làm gateway (tối đa GW_READY_S giây); quá hạn thì ghi lỗi chỉ rõ cổng để dò"""
        if not self.gw_switch or gateway.ROUTER not in self.net:
            return
        gws = self._l3_wanted(items, results, targets)[0]
        probe = {}
        for it in items:
            if it["type"] not in ("lan", "vlan") or not results[it["id"]]["ok"]:
                continue
            for o in it["ops"]:
                if (o["op"] == "set_access_vlan" and gws.get(o["vlan"], (None,))[0] and o["host"] in targets
                        and o["vlan"] not in probe and not self._host_off(o["host"])):
                    probe[o["vlan"]] = (o["host"], targets[o["host"]][0].split("/")[0])
        deadline = time.time() + GW_READY_S
        for vlan, (host, ip) in sorted(probe.items()):
            dev = gateway.subif(vlan)
            ok = mininet.ping_from(self.net, gateway.ROUTER, ip, dev)
            while not ok and time.time() < deadline:
                time.sleep(0.5)
                ok = mininet.ping_from(self.net, gateway.ROUTER, ip, dev)
            if not ok:
                errors.append(f"Router gateway {gateway.ROUTER} (nối {self.gw_switch}) chưa ping được {host} ({ip}) qua cổng {dev} sau "
                              f"{GW_READY_S} giây: kiểm tra VLAN {vlan} trên các cổng trunk từ {self.gw_switch} tới switch của {host}")

    @staticmethod
    def _static_vlans(site):
        """VLAN có sẵn trong sơ đồ ở router site (cổng con của các vùng): không do phân đoạn intent quản lý"""
        return {int(z["vlan"]) for z in site.get("zones") or () if z.get("vlan") is not None}

    @staticmethod
    def _seg_dev(dev, vlan, seg):
        """Cổng lớp 3 của phân đoạn trên router site: bridge dci (LAN trải nhiều campus) hoặc cổng con VLAN"""
        return dci.names(vlan, dev)[0] if seg.get("bridge") else seggw.subif(dev, vlan)

    def _seg_wanted(self, items, results, targets):
        """Phân đoạn của intent VLAN / LAN ở site có router biên -> {router: {site, dev, segs, pairs, acl}}"""
        if not self.wan or not self.wan.get("sites"):
            return {}
        hosts = self.read_topology()["hosts"]
        dom, site_of = self._l2_view()
        sites = self.wan["sites"]
        out = {}
        for it in items:
            if it["type"] not in ("vlan", "lan") or not results[it["id"]]["ok"]:
                continue
            codes = {}
            for o in it["ops"]:
                if o["op"] == "set_access_vlan":
                    codes.setdefault(site_of.get(dom.get((hosts.get(o["host"]) or {}).get("switch"))), []).append(o)
            if not codes or None in codes:
                continue
            home = sorted(codes)[0]
            site = sites[home]
            if len(codes) == 1 and firewall.core_segments(site) and l3core.cores_of(site):
                self._core_wanted(out, home, it, codes[home], targets)
                continue
            if any(sites[c].get("l3") or sites[c].get("ha") for c in codes):
                continue
            r = out.setdefault(site["router"], {"site": home, "dev": site["lan_dev"], "segs": {}, "pairs": set(), "acl": {}})
            for o in (o for ops in codes.values() for o in ops):
                if o["vlan"] in self._static_vlans(site):
                    continue
                seg = r["segs"].setdefault(o["vlan"], {"ip": None, "net": None, "hosts": {}, "members": [], "iid": it["id"],
                                                      "zone": None, "bridge": len(codes) > 1})
                seg["members"].append(o["host"])
                ip = (targets.get(o["host"]) or (None,))[0]
                if it["type"] == "lan" and ip and "/" in ip:
                    seg["ip"], seg["net"] = seggw.gateway_of(ip), str(ipaddress.ip_interface(ip).network)
                elif ip:
                    seg["hosts"][f"{ip.split('/')[0]}/32"] = o["host"]
                if seg["zone"] is None and site.get("zones"):
                    orig = self.orig_ips.get(o["host"])
                    zone = firewall.zone_of(site, orig.split("/")[0]) if orig else None
                    seg["zone"] = zone if zone and zone not in firewall.REMOTE else firewall.LAN

        def ip_of(h):
            """IP (không kèm prefix) của máy trong danh sách đích"""
            return targets[h][0].split("/")[0] if h in targets else None

        for it in items:
            if not results[it["id"]]["ok"]:
                continue
            if it["type"] == "route":
                vlans = sorted({o["vlan"] for o in it["ops"] if o["op"] in ("add_gateway", "add_proxy_gateway")})
                for r in out.values():
                    mine = [v for v in vlans if v in r["segs"]]
                    r["pairs"] |= {(a, b) for i, a in enumerate(mine) for b in mine[i + 1:]}
                    if r.get("core"):
                        r["proxy"] |= self._core_proxies(r, mine)
            elif it["type"] == "acl":
                for o in it["ops"]:
                    for k in planner_acl_keys(it["id"], o, ip_of) if o["op"] == "gw_deny" else ():
                        for r in out.values():
                            r["acl"].setdefault(k, it["id"])
        return out

    def _core_wanted(self, out, code, it, ops, targets):
        """Ghi vào out phân đoạn của một intent VLAN / LAN ở trụ sở cho từng switch lõi lớp 3; zones: vùng tường lửa gốc của các máy"""
        site = self.wan["sites"][code]
        for c in l3core.cores_of(site):
            r = out.setdefault(c["name"], {"site": code, "dev": c["dev"], "core": c, "segs": {}, "pairs": set(), "acl": {}, "proxy": set()})
            for o in ops:
                if o["vlan"] in self._static_vlans(site):
                    continue
                seg = r["segs"].setdefault(o["vlan"], {"ip": None, "net": None, "hosts": {}, "members": [], "iid": it["id"], "zone": None,
                                                      "bridge": False, "gw": None, "vips": [], "zones": {}})
                seg["members"].append(o["host"])
                ip, orig = (targets.get(o["host"]) or (None,))[0], self.orig_ips.get(o["host"])
                zone = firewall.zone_of(site, orig.split("/")[0]) if orig else None
                zone = zone if zone and zone not in firewall.REMOTE else firewall.LAN
                seg["zone"] = seg["zone"] or zone
                if it["type"] == "lan" and ip and "/" in ip:
                    gw, net = seggw.gateway_of(ip), str(ipaddress.ip_interface(ip).network)
                    seg.update(ip=l3core.seg_ip(c, net), net=net, gw=gw.split("/")[0], vips=[gw], zones={seg["zone"]: [None]})
                elif ip:
                    addr = ip.split("/")[0]
                    gw = l3core.seg_gateway(site, addr)
                    seg["hosts"][f"{addr}/32"] = o["host"]
                    seg["zones"].setdefault(zone, []).append(f"{addr}/32")
                    seg["vips"] = sorted({*seg["vips"], *([f"{gw}/32"] if gw else [])})

    def core_scopes(self):
        """Các LAN do intent tạo ở trụ sở theo kế hoạch vừa áp dụng, để cấp DHCP như VLAN dựng sẵn -> [{site, vlan, net, gw, zone}]"""
        out = {(r["site"], v): {"site": r["site"], "vlan": v, "net": seg["net"], "gw": seg["gw"], "zone": seg["zone"]}
               for r in (self.seg_want or {}).values() if r.get("core") for v, seg in r["segs"].items() if seg["net"]}
        return [out[k] for k in sorted(out)]

    def _core_proxies(self, r, vlans):
        """Địa chỉ mà cổng con của một VLAN trả lời ARP thay cho máy cùng dải IP ở VLAN kia -> {(địa chỉ, cổng con)}"""
        site = self.wan["sites"][r["site"]]
        gws = {v: {ip: l3core.seg_gateway(site, ip) for ip in (dst.split("/")[0] for dst in r["segs"][v]["hosts"])} for v in vlans}
        return {(ip, seggw.subif(r["dev"], b)) for a in vlans for b in vlans if a != b
                for ip, gw in gws[a].items() if gw and gw in gws[b].values()}

    def _seg_read(self, name, dev, static):
        """Đọc cổng con, gateway, proxy ARP, tuyến /32 của phân đoạn trên router site -> (trạng thái, lỗi hoặc None)"""
        outs = []
        for argv in seggw.read_argv():
            code, out = self.run_in(name, argv)
            if code != 0:
                return None, f"Không đọc được cấu hình phân đoạn trên {name}: {out or 'mã lỗi ' + str(code)}"
            outs.append(out)
        state = seggw.parse_state(dev, static, *outs)
        for v, seg in state["segs"].items():
            if seg["proxy"] is None:
                code, out = self.run_in(name, seggw.proxy_read_argv(dev, v))
                if code == 0 and out.strip() in ("0", "1"):
                    seg["proxy"] = out.strip() == "1"
        return state, None

    def _seg_cmds(self, dev, vlan, seg, cur, bridge_ip=None):
        """Lệnh đưa cổng lớp 3 của một phân đoạn về đúng (cur / bridge_ip: trạng thái đang có)"""
        if seg.get("bridge"):
            br = dci.names(vlan, dev)[0]
            if bridge_ip == seg["ip"] or not seg["ip"]:
                return []
            return ([["ip", "addr", "flush", "dev", br]] if bridge_ip else []) + [["ip", "addr", "add", seg["ip"], "dev", br]]
        return seggw.seg_commands(dev, vlan, seg["ip"], cur)

    def _seg_nets(self, code, nets, errors):
        """Dải LAN của intent ở site code: thêm / gỡ tuyến tới dải trên router các site khác, NAT ra Internet ở router site, nạp lại BIRD"""
        site = self.wan["sites"][code]
        cur = list(site.get("intent_nets") or [])
        if cur == nets:
            return []
        added, gone = [n for n in nets if n not in cur], [n for n in cur if n not in nets]
        done = []

        def part(ns):
            """Mô hình chỉ còn các dải ns ở site code (để sinh đúng tuyến của các dải này trên router khác)"""
            return {**self.wan, "sites": {**self.wan["sites"], code: {**site, "nets": ns, "intent_nets": []}}}

        for ns, add in ((gone, False), (added, True)):
            for name, cmds in sorted(router.routes_to(part(ns), code).items()) if ns else ():
                for argv in cmds:
                    if argv[:3] == ["ip", "route", "replace"] and argv[3] in ns:
                        e = self._run_l3(name, argv if add else router.unroute_argv(argv), done)
                        if e and (add or "No such process" not in e):
                            errors.append(e)
            if not add:
                site["intent_nets"] = [n for n in cur if n not in gone]
        site["intent_nets"] = list(nets)
        isp = self.wan.get("internet")
        for name, view in ha.views(site):
            devs = [view["wans"][w]["dev"] for w in router.DIA_WANS if isp and w in isp.get("gw", {}) and w in view["wans"]]
            for net in added:
                for d in devs:
                    if self.run_in(name, seggw.nat_rule("-C", net, d))[0] != 0:
                        e = self._run_l3(name, seggw.nat_rule("-A", net, d), done)
                        if e:
                            errors.append(e)
            for net in gone:
                for d in devs:
                    for _ in range(4):
                        if self.run_in(name, seggw.nat_rule("-C", net, d))[0] != 0:
                            break
                        if self._run_l3(name, seggw.nat_rule("-D", net, d), done):
                            break
            for net in added + gone if name != site["router"] else ():
                e = self._run_l3(name, router.backup_local(net, net in added), done)
                if e:
                    errors.append(e)
        if self.on_routing:
            try:
                done += [f"# BIRD: {w}" for w in self.on_routing() or ()]
            except Exception as e:
                errors.append(f"Nạp lại BIRD sau khi đổi dải LAN của intent: {e}")
        return done

    def _seg_routes(self, name, dev, segs, have, results, errors, fail, done):
        """Tuyến /32 trên router name tới từng máy của các VLAN intent: thêm tuyến thiếu, gỡ tuyến thừa"""
        routes = seggw.host_routes(segs)
        for dst, v in sorted(routes.items()):
            results[segs[v]["iid"]]["commands"].append(gateway.fmt(name, seggw.host_route(dst, dev, v)))
            if have["routes"].get(dst) != v:
                e = self._run_l3(name, seggw.host_route(dst, dev, v), done)
                if e:
                    fail(segs[v]["iid"], e)
        for dst in sorted(d for d in have["routes"] if d not in routes):
            e = self._run_l3(name, seggw.host_route_del(dst), done)
            if e:
                errors.append(e)

    def _seg_members(self, segs, results, fail, done):
        """Tuyến mặc định của máy trong các LAN intent trỏ về gateway của LAN"""
        for v, seg in sorted(segs.items()):
            gw = seg.get("gw") or (seg["ip"].split("/")[0] if seg["ip"] else None)
            for h in seg["members"] if gw else ():
                if h not in self.net:
                    continue
                results[seg["iid"]]["commands"].append(gateway.fmt(h, ["ip", "route", "replace", "default", "via", gw]))
                code, out = self.run_in(h, ["ip", "-4", "route", "show", "default"])
                if code != 0 or seggw.default_via(out) != gw:
                    e = self._run_host(h, ["ip", "route", "replace", "default", "via", gw], done)
                    if e:
                        fail(seg["iid"], e)

    def _seg_chain(self, name, rules, errors, done):
        """Chuỗi IBN_SEG trên router name về đúng bộ luật rules (rỗng thì gỡ chuỗi) -> đọc được tường lửa hay không"""
        fwd, chain = seggw.chain_read_argv()
        code, ftext = self.run_in(name, fwd)
        if code != 0:
            errors.append(f"Không đọc được tường lửa trên {name}: {ftext or 'mã lỗi ' + str(code)}")
            return False
        code, ctext = self.run_in(name, chain)
        sig = [tuple(x) for x in rules]
        for argv in seggw.chain_sync(rules, seggw.parse_chain(ftext, ctext if code == 0 else None), force=self.seg_sig.get(name) != sig):
            e = self._run_l3(name, argv, done)
            if e:
                errors.append(e)
                break
        self.seg_sig[name] = sig
        return True

    def _core_proxy(self, name, r, static, errors, done):
        """Địa chỉ trả lời ARP thay trên cổng con của switch lõi name về đúng r["proxy"]"""
        if not r["proxy"] and not (self.seg_have.get(name) or {}).get("proxy"):
            return
        code, text = self.run_in(name, seggw.pneigh_read_argv())
        have = seggw.parse_pneigh(r["dev"], static, text) if code == 0 else set()
        for ip, sub in sorted(r["proxy"] ^ have):
            e = self._run_l3(name, seggw.pneigh(ip, sub, (ip, sub) in r["proxy"]), done)
            if e:
                errors.append(e)

    def _core_held(self, parts):
        """Địa chỉ đang có trên từng switch lõi -> {lõi: {(địa chỉ, cổng)}}"""
        out = {}
        for name in parts:
            code, text = self.run_in(name, seggw.addr_read_argv())
            out[name] = seggw.parse_addrs(text) if code == 0 else set()
        return out

    def _core_lead(self, parts, held):
        """Switch lõi đang giữ gateway ảo của các VLAN dựng sẵn; None nếu không lõi nào trong parts giữ"""
        for name, r in parts.items():
            l3 = self.wan["sites"][r["site"]]["l3"]
            z = l3core.svis(r["core"], l3["segments"], l3["vip"])[0]
            if any(dev == z["dev"] and ip.split("/")[0] == z["vip"] for ip, dev in held[name]):
                return name
        return None

    def _core_missing(self, parts, held):
        """Gateway ảo của phân đoạn intent chưa nằm trên switch lõi đang giữ gateway ảo của các VLAN dựng sẵn -> [(VLAN, địa chỉ, id intent)]"""
        lead = self._core_lead(parts, held)
        want = {(v, ip): seg["iid"] for r in parts.values() for v, seg in r["segs"].items() for ip in seg["vips"]}
        return [(v, ip, iid) for (v, ip), iid in sorted(want.items())
                if not any((ip, seggw.subif(r["dev"], v)) in held[n] for n, r in parts.items() if lead in (None, n))]

    def _core_lost(self, parts, known=None):
        """Gateway ảo của phân đoạn intent chưa về đúng switch lõi sau VRRP_RECHECK_S giây; known: chỉ xét các (địa chỉ, cổng) này -> [(VLAN, địa chỉ, id intent)]"""
        deadline = time.time() + VRRP_RECHECK_S
        while True:
            miss = [x for x in self._core_missing(parts, self._core_held(parts))
                    if known is None or any((x[1], seggw.subif(r["dev"], x[0])) in known for r in parts.values())]
            if not miss or time.time() >= deadline:
                return miss
            time.sleep(0.5)

    def _core_vips(self, site, parts, results, errors, fail, done):
        """Cập nhật keepalived giữ gateway ảo của phân đoạn intent trên hai switch lõi; không chạy được thì đặt cố định trên lõi chính"""
        vips = {n: sorted((ip, seggw.subif(r["dev"], v)) for v, seg in r["segs"].items() for ip in seg["vips"]) for n, r in parts.items()}
        for name, r in parts.items():
            for v, seg in sorted(r["segs"].items()):
                results[seg["iid"]]["commands"] += [f"# {name}: keepalived giữ gateway ảo {ip} trên {seggw.subif(r['dev'], v)} (VRRP nhóm {l3core.SEG_VRID})"
                                                    for ip in seg["vips"]]
        had = {n: set((self.seg_have.get(n) or {}).get("vips") or ()) for n in parts}
        out = None
        if self.on_vrrp and len(l3core.cores_of(site)) > 1:
            restore = {n: [seggw.host_route(dst, r["dev"], v) for dst, v in sorted(seggw.host_routes(r["segs"]).items())]
                       + [seggw.pneigh(ip, sub) for ip, sub in sorted(r["proxy"])] for n, r in parts.items()}
            out = self.on_vrrp(site, vips, bool(self._core_lost(parts, set().union(*had.values()))), restore)
        if out is None:
            first = next(iter(parts))
            held = self._core_held([first])[first]
            for ip, dev in vips[first]:
                if (ip, dev) not in held:
                    e = self._run_l3(first, ["ip", "addr", "replace", ip, "dev", dev], done)
                    if e:
                        errors.append(e)
        else:
            errors += out["errors"]
            done += out["changes"]
        old = {n: had[n] - set(vips[n]) for n in parts} if out else {}
        start = time.time()
        while True:
            held = self._core_held(parts)
            miss, waited = self._core_missing(parts, held), time.time() - start
            if (not miss or waited >= VRRP_READY_S) and (waited >= VRRP_GONE_S or not any(items & held[n] for n, items in old.items())):
                break
            time.sleep(0.5)
        for v, ip, iid in miss:
            fail(iid, f"Gateway ảo {ip} của VLAN {v} chưa lên trên {' / '.join(parts)} sau {VRRP_READY_S} giây, xem "
                      f"{ha.paths(l3core.seg_name(next(iter(parts))))['keepalived']}.out trên máy ảo")
        return vips

    def _core_rules(self, site, r):
        """Luật chuỗi IBN_SEG của một switch lõi: phân đoạn chỉ tới được vùng dùng chung theo quyền của vùng gốc, cách ly khỏi các VLAN và phân đoạn khác"""
        if not r["segs"]:
            return []
        devs, ends = {v: seggw.subif(r["dev"], v) for v in r["segs"]}, {}
        for v, seg in sorted(r["segs"].items()):
            for zone, addrs in sorted(seg["zones"].items()):
                ends.setdefault(zone, []).extend((devs[v], a) for a in addrs)
        shared = seggw.shared_rules(l3core.firewall_view(site, r["core"]), self.wan, ends, firewall.SEG_SHARED)
        return seggw.core_rules(r["dev"], devs, r["pairs"], r["acl"], shared, {v for v, seg in r["segs"].items() if len(seg["vips"]) > 1})

    def _sync_cores(self, code, results, errors, fail):
        """Đưa phân đoạn intent ở trụ sở về đúng kế hoạch trên hai switch lõi và hai router biên, gỡ phần không còn intent nào cần"""
        site, want, done = self.wan["sites"][code], self.seg_want or {}, []
        static, live, lost = self._static_vlans(site), {}, []
        for c in l3core.cores_of(site):
            r = want.get(c["name"]) or {"site": code, "dev": c["dev"], "core": c, "segs": {}, "pairs": set(), "acl": {}, "proxy": set()}
            have, err = self._seg_read(c["name"], c["dev"], static) if c["name"] in self.net else (None, f"Mạng không còn {c['name']}")
            if err or not have["parent"]:
                lost.append(err or f"Switch lõi {c['name']} đang mất cổng lên {c['dev']}: chưa cập nhật LAN / VLAN của intent trên lõi này")
                continue
            live[c["name"]] = (r, have)
        errors += lost
        parts = {n: r for n, (r, _) in live.items()}
        iids = {seg["iid"] for n, r in want.items() if r.get("core") and r["site"] == code for seg in r["segs"].values()}
        if not parts:
            for iid in sorted(iids):
                fail(iid, "; ".join(lost))
            return done
        for name, (r, have) in live.items():
            for v, seg in sorted(r["segs"].items()):
                cur = have["segs"].get(v)
                results[seg["iid"]]["commands"] += [gateway.fmt(name, a) for a in seggw.core_commands(r["dev"], v, seg["ip"], None)]
                for argv in seggw.core_commands(r["dev"], v, seg["ip"], cur, (cur or {}).get("addrs") or ()):
                    e = self._run_l3(name, argv, done)
                    if e:
                        fail(seg["iid"], e)
                        break
            self._seg_routes(name, r["dev"], r["segs"], have, results, errors, fail, done)
            self._core_proxy(name, r, static, errors, done)
        vips = self._core_vips(site, parts, results, errors, fail, done)
        for name, r in parts.items():
            have, err = self._seg_read(name, r["dev"], static)
            if err:
                errors.append(err)
                continue
            changed = set()
            for v, seg in sorted(r["segs"].items()):
                for argv in seggw.core_commands(r["dev"], v, seg["ip"], have["segs"].get(v), seg["vips"]):
                    changed.add(v)
                    e = self._run_l3(name, argv, done)
                    if e:
                        errors.append(e)
            for dst, v in sorted(seggw.host_routes(r["segs"]).items()):
                e = self._run_l3(name, seggw.host_route(dst, r["dev"], v), done) if v in changed or have["routes"].get(dst) != v else None
                if e:
                    errors.append(e)
            self._core_proxy(name, r, static, errors, done)
            for key, iid in sorted(r["acl"].items(), key=lambda kv: str(kv[0])) if r["segs"] else ():
                if iid in results:
                    results[iid]["commands"].append(gateway.fmt(name, seggw.acl_rule(key)))
            self._seg_chain(name, self._core_rules(site, r), errors, done)
            for v in sorted(x for x in have["segs"] if x not in r["segs"]):
                e = self._run_l3(name, seggw.seg_del(r["dev"], v)[0], done)
                if e:
                    errors.append(e)
        first = next(iter(parts.values()))
        self._seg_members(first["segs"], results, fail, done)
        nets = {seg["net"]: seg for seg in first["segs"].values() if seg["net"]}
        done += self._seg_nets(code, sorted(nets), errors)
        self._sync_edges(code, nets, results, errors, done)
        for name, r in parts.items():
            if r["segs"]:
                self.seg_have[name] = {"site": code, "core": True, "vips": vips[name], "proxy": bool(r["proxy"])}
            else:
                self.seg_have.pop(name, None)
        return done

    def _sync_edges(self, code, nets, results, errors, done):
        """Đưa dải LAN của intent ở trụ sở lên hai router biên: tuyến dự phòng qua switch lõi chính và chuỗi IBN_SEG theo quyền của vùng gốc"""
        site = self.wan["sites"][code]
        gone = [n for n in self.edge_have.get(code) or () if n not in nets]
        for name, view in ha.views(site):
            if name not in self.net:
                continue
            for net in gone + sorted(nets):
                argv, on = l3core.seg_static_route(site, net, view["lan_dev"]), net in nets
                if on:
                    results[nets[net]["iid"]]["commands"].append(gateway.fmt(name, argv))
                rc, text = self.run_in(name, ["ip", "-4", "route", "show", net])
                if on != (rc == 0 and any(line.split()[-2:] == argv[-2:] for line in text.splitlines())):
                    e = self._run_l3(name, argv if on else router.unroute_argv(argv), done)
                    if e:
                        errors.append(e)
            self._seg_chain(name, seggw.edge_rules(view, self.wan, {n: seg["zone"] for n, seg in nets.items()}), errors, done)
        if nets:
            self.edge_have[code] = sorted(nets)
        else:
            self.edge_have.pop(code, None)

    def _sync_seg(self, items, results, errors, targets):
        """Đưa phân đoạn intent trên các router site về đúng kế hoạch: cổng con, tuyến, chuỗi cách ly IBN_SEG, DSCP và NAT ra Internet"""
        if not self.wan:
            return []
        want, done, cores = self.seg_want or {}, [], set()

        def fail(iid, msg):
            """Đánh dấu intent áp dụng lỗi, nối thêm thông báo lỗi"""
            res = results[iid]
            res.update(ok=False, error="; ".join(x for x in (res["error"], msg) if x))

        for name in sorted(set(want) | set(self.seg_have)):
            r = want.get(name) or {"site": self.seg_have[name]["site"], "segs": {}, "pairs": set(), "acl": {}}
            site = self.wan["sites"].get(r["site"])
            if not site or name not in self.net:
                self.seg_have.pop(name, None)
                continue
            if r.get("core") or (self.seg_have.get(name) or {}).get("core"):
                cores.add(r["site"])
                continue
            dev, segs = site["lan_dev"], r["segs"]
            have, err = self._seg_read(name, dev, self._static_vlans(site))
            if err:
                for seg in segs.values():
                    fail(seg["iid"], err)
                errors.append(err)
                continue
            for v, seg in sorted(segs.items()):
                results[seg["iid"]]["commands"] += [gateway.fmt(name, a) for a in self._seg_cmds(dev, v, seg, None)]
                for argv in self._seg_cmds(dev, v, seg, have["segs"].get(v), have["bridges"].get(v)):
                    e = self._run_l3(name, argv, done)
                    if e:
                        fail(seg["iid"], e)
                        break
            self._seg_routes(name, dev, segs, have, results, errors, fail, done)
            self._seg_members(segs, results, fail, done)
            devs = {v: self._seg_dev(dev, v, seg) for v, seg in segs.items()}
            zoned = []
            if devs and site.get("zones"):
                by_zone = {}
                for v, seg in segs.items():
                    by_zone.setdefault(seg["zone"] or firewall.LAN, []).append(devs[v])
                zoned = seggw.zone_rules(site, self.wan, by_zone)
            rules = seggw.chain_rules(dev, devs, r["pairs"], r["acl"], zoned, seggw.mixed_vlans(segs)) if devs else []
            for key, iid in sorted(r["acl"].items(), key=lambda kv: str(kv[0])) if devs else ():
                if iid in results:
                    results[iid]["commands"].append(gateway.fmt(name, seggw.acl_rule(key)))
            if not self._seg_chain(name, rules, errors, done):
                continue
            marked = set((self.seg_have.get(name) or {}).get("dscp") or ())
            for d in sorted(marked - set(devs.values())):
                for spec in seggw.dscp_rules(d):
                    for _ in range(4):
                        if self.run_in(name, seggw.mangle("-C", spec))[0] != 0 or self._run_l3(name, seggw.mangle("-D", spec), done):
                            break
            for d in sorted(devs.values()):
                for spec in seggw.dscp_rules(d):
                    if self.run_in(name, seggw.mangle("-C", spec))[0] != 0:
                        e = self._run_l3(name, seggw.mangle("-A", spec), done)
                        if e:
                            errors.append(e)
            for v in sorted(x for x in have["segs"] if x not in segs):
                e = self._run_l3(name, seggw.seg_del(dev, v)[0], done)
                if e:
                    errors.append(e)
            done += self._seg_nets(r["site"], sorted({seg["net"] for seg in segs.values() if seg["net"]}), errors)
            if segs:
                self.seg_have[name] = {"site": r["site"], "dscp": sorted(devs.values())}
            else:
                self.seg_have.pop(name, None)
        for code in sorted(cores):
            done += self._sync_cores(code, results, errors, fail)
        return done

    def restore_rules(self):
        """Đặt lại luật của LAN / VLAN intent và intent cho phép sau khi luật nền của router được dựng lại (bật lại dây) -> danh sách lỗi"""
        if not self.last:
            return []
        items, results, targets = self.last
        copy, errors = {iid: {**r, "commands": [], "error": None} for iid, r in results.items()}, []
        self._sync_seg(items, copy, errors, targets)
        self._sync_fw(items, copy, errors, targets)
        return errors + [r["error"] for r in copy.values() if r["error"]]

    def _seg_drift(self):
        """Điểm lệch phân đoạn intent trên router site hoặc switch lõi trụ sở (cổng lớp 3 / gateway, tuyến /32, gateway ảo) -> (điểm lệch, việc sẽ làm, lỗi hoặc None)"""
        drift, fix, cores = [], [], {}
        for name, r in sorted((self.seg_want or {}).items()):
            site = self.wan["sites"].get(r["site"])
            if not site or name not in self.net:
                continue
            dev, core = r["dev"], bool(r.get("core"))
            have, err = self._seg_read(name, dev, self._static_vlans(site))
            if err:
                return drift, fix, err
            if core:
                cores.setdefault(r["site"], {})[name] = r
                if not have["parent"]:
                    continue
            for v, seg in sorted(r["segs"].items()):
                cur = have["segs"].get(v)
                cmds = (seggw.core_commands(dev, v, seg["ip"], cur, seg["vips"]) if core
                        else self._seg_cmds(dev, v, seg, cur, have["bridges"].get(v)))
                if cmds:
                    now = have["bridges"].get(v) if seg.get("bridge") else ((cur or {}).get("ip") or ("proxy ARP" if (cur or {}).get("proxy") else None))
                    drift.append({"kind": "gateway", "router": name, "vlan": v, "want": seg["ip"] or ("cổng con VLAN" if core else "proxy ARP"),
                                  "have": now, "up": bool((cur or {}).get("up")), "intents": [seg["iid"]], "severity": ovs.MEDIUM})
                    fix += [gateway.fmt(name, a) for a in cmds]
                for dst in sorted(seg["hosts"]) if seg["ip"] is None and not seg.get("bridge") else ():
                    if have["routes"].get(dst) != v:
                        drift.append({"kind": "gwroute", "router": name, "dst": dst, "want": v, "have": have["routes"].get(dst),
                                      "intents": [seg["iid"]], "severity": ovs.MEDIUM})
                        fix.append(gateway.fmt(name, seggw.host_route(dst, dev, v)))
        for parts in cores.values():
            for v, ip, iid in self._core_lost(parts):
                drift.append({"kind": "gateway", "router": " / ".join(parts), "vlan": v, "want": f"gateway ảo {ip}", "have": None,
                              "intents": [iid], "severity": ovs.MEDIUM})
                fix.append(f"# {' / '.join(parts)}: chạy lại keepalived giữ gateway ảo {ip} của VLAN {v}")
        return drift, fix, None

    def _l3_drift(self, items, results, targets):
        """Điểm lệch của router gateway (cổng con, proxy ARP, tuyến, ACL) và tuyến trên host"""
        gws, routes, gw_routes, acl = self._l3_wanted(items, results, targets)
        drift, fix = [], []
        first = next((it["id"] for it in items if it["type"] == "route" and results[it["id"]]["ok"]), None)
        if gws and not self.gw_switch:
            drift.append({"kind": "node", "name": gateway.ROUTER, "want": True, "have": False,
                          "intents": [first] if first else [], "severity": ovs.MEDIUM})
            fix += mininet.steps([{"op": "add_router", "name": gateway.ROUTER, "attach": "<switch lõi>"}])
            fix += [gateway.fmt(gateway.ROUTER, a) for v, (ip, _) in sorted(gws.items()) for a in self._gw_cmds(v, ip, None)]
        elif self.gw_switch and not gws:
            drift.append({"kind": "node", "name": gateway.ROUTER, "want": False, "have": True, "intents": [], "severity": ovs.LOW})
            fix += mininet.steps([{"op": "del_node", "name": gateway.ROUTER}])
        have, have_rt, err = self._l3_state(routes)
        if err:
            return [], [], err
        if self.gw_switch:
            if not (have["acl"]["chain"] and have["acl"]["jump"]) and acl:
                drift.append({"kind": "aclchain", "router": gateway.ROUTER, "want": True, "have": False,
                              "intents": sorted(set(acl.values())), "severity": ovs.HIGH})
                fix += [gateway.fmt(gateway.ROUTER, a) for a in (gateway.acl_setup() if not have["acl"]["chain"] else gateway.acl_setup()[1:])]
            for key, iid in sorted(acl.items(), key=lambda kv: str(kv[0])):
                if key not in have["acl"]["rules"]:
                    drift.append({"kind": "gwacl", "router": gateway.ROUTER, "rule": gateway.describe_acl(key), "want": True,
                                  "have": False, "intents": [iid], "severity": ovs.HIGH})
                    fix.append(gateway.fmt(gateway.ROUTER, gateway.acl_rule(key)))
            for key in sorted((k for k in have["acl"]["rules"] if k not in acl), key=str):
                drift.append({"kind": "gwacl", "router": gateway.ROUTER, "rule": gateway.describe_acl(key), "want": False,
                              "have": True, "intents": [key[0]] if key[0] else [], "severity": ovs.MEDIUM})
                fix.append(gateway.fmt(gateway.ROUTER, have["acl"]["rules"][key]))
        for vlan, (ip, iid) in sorted(gws.items()):
            cur = have["gws"].get(vlan)
            if self.gw_switch and not self._gw_ok(ip, cur):
                drift.append({"kind": "gateway", "router": gateway.ROUTER, "vlan": vlan, "want": ip or "proxy ARP",
                              "have": (cur["ip"] or ("proxy ARP" if cur.get("proxy") else None)) if cur else None,
                              "up": bool(cur and cur["up"]), "intents": [iid], "severity": ovs.MEDIUM})
                fix += [gateway.fmt(gateway.ROUTER, a) for a in self._gw_cmds(vlan, ip, cur)]
        for vlan in sorted(v for v in have["gws"] if v not in gws):
            drift.append({"kind": "gateway", "router": gateway.ROUTER, "vlan": vlan, "want": None, "have": have["gws"][vlan]["ip"],
                          "intents": [], "severity": ovs.LOW})
            fix += [gateway.fmt(gateway.ROUTER, a) for a in gateway.gateway_del(vlan)]
        if self.gw_switch:
            for dst, (vlan, iid) in sorted(gw_routes.items()):
                if have["routes"].get(dst) != vlan:
                    drift.append({"kind": "gwroute", "router": gateway.ROUTER, "dst": dst, "want": vlan,
                                  "have": have["routes"].get(dst), "intents": [iid], "severity": ovs.MEDIUM})
                    fix.append(gateway.fmt(gateway.ROUTER, gateway.host_route_add(dst, vlan)))
            for dst in sorted(d for d in have["routes"] if d not in gw_routes):
                drift.append({"kind": "gwroute", "router": gateway.ROUTER, "dst": dst, "want": None,
                              "have": have["routes"][dst], "intents": [], "severity": ovs.HIGH})
                fix.append(gateway.fmt(gateway.ROUTER, gateway.route_del(dst)))
        for h, want in sorted(routes.items()):
            lost = {dst for dst, (via, _) in want.items() if have_rt.get(h, {}).get(dst) != via}
            if lost and self._host_off(h):
                continue
            for dst, (via, iid) in sorted(want.items()):
                cur = have_rt.get(h, {}).get(dst)
                if dst in lost:
                    drift.append({"kind": "hostroute", "host": h, "dst": dst, "want": via, "have": cur, "intents": [iid],
                                  "severity": ovs.MEDIUM})
                    fix.append(gateway.fmt(h, gateway.route_add(dst, via)))
        for h, cur in sorted(have_rt.items()):
            for dst in sorted(cur):
                if dst not in routes.get(h, {}):
                    drift.append({"kind": "hostroute", "host": h, "dst": dst, "want": None, "have": cur[dst], "intents": [],
                                  "severity": ovs.HIGH})
                    fix.append(gateway.fmt(h, gateway.route_del(dst)))
        return drift, fix, None

    def _dci_wanted(self, items, results):
        """({router: {VLAN: (cấu hình mong muốn dci.wanted, id intent)}}, {id intent: lỗi})"""
        if not self.wan:
            return {}, {}
        hosts = self.read_topology()["hosts"]
        dom = mininet.l2_of_switches(self.net, set((self.fabric or {}).get("vteps", {})))
        site_of = {}
        for site, s in self.wan["sites"].items():
            sw = mininet.attached_switch(self.net, s["router"], s["lan_dev"])
            if sw in dom:
                site_of.setdefault(dom[sw], site)
        want, errs = {}, {}
        for it in items:
            if it["type"] != "lan" or not results[it["id"]]["ok"]:
                continue
            members = [o for o in it["ops"] if o["op"] == "set_access_vlan"]
            doms = {dom.get((hosts.get(o["host"]) or {}).get("switch")) for o in members} - {None}
            if len(doms) < 2:
                continue
            vlan = members[0]["vlan"]
            if any(d not in site_of for d in doms):
                errs[it["id"]] = "LAN có host ở campus không có router biên SD-WAN nên không trải qua các campus được"
                continue
            sites = sorted(site_of[d] for d in doms)
            under = dci.underlay({s: self.wan["sites"][s]["wans"] for s in sites})
            if not under:
                errs[it["id"]] = f"Router biên của {', '.join(sites)} không có chung đường WAN nào để trải LAN bằng VXLAN"
                continue
            ips = {s: self.wan["sites"][s]["wans"][under]["ip"] for s in sites}
            for s in sites:
                want.setdefault(self.wan["sites"][s]["router"], {})[vlan] = (
                    dci.wanted(vlan, ips[s], [ips[x] for x in sites if x != s]), it["id"])
        return want, errs

    def _dci_state(self):
        """Cấu hình trải LAN đang có trên router biên -> ({router: dci.parse}, lỗi hoặc None)."""
        have = {}
        for s in sorted(self.wan["sites"].values(), key=lambda s: s["router"]):
            outs = []
            for argv in dci.read_argv():
                code, out = self.run_in(s["router"], argv)
                if code != 0:
                    return None, f"Không đọc được cấu hình VXLAN trên {s['router']}: {out or 'mã lỗi ' + str(code)}"
                outs.append(out)
            have[s["router"]] = dci.parse(*outs, s["lan_dev"])
        return have, None

    def _lan_dev(self, name):
        """Cổng LAN của router biên theo tên router"""
        return next(s["lan_dev"] for s in self.wan["sites"].values() if s["router"] == name)

    def _sync_dci(self, items, results, errors):
        """Trải / gỡ LAN nhiều campus trên router biên cho khớp kế hoạch."""
        if not self.wan:
            return []
        want, errs = self._dci_wanted(items, results)
        for iid, e in errs.items():
            results[iid].update(ok=False, error="; ".join(x for x in (results[iid]["error"], e) if x))
        for name, vlans in sorted(want.items()):
            for vlan, (w, iid) in sorted(vlans.items()):
                results[iid]["commands"] += [dci.fmt(name, a) for a in dci.add(vlan, self._lan_dev(name), w["local"], w["peers"])]
        if not want and not self.dci_used:
            return []
        self.dci_used = True
        have, err = self._dci_state()
        if err:
            for vlans in want.values():
                for _, iid in vlans.values():
                    results[iid].update(ok=False, error=err)
            errors.append(err)
            return []
        done = []
        for name in sorted(have):
            dev = self._lan_dev(name)
            for vlan, (w, iid) in sorted(want.get(name, {}).items()):
                cur = have[name].get(vlan)
                if cur == w:
                    continue
                for argv in (dci.remove(vlan, dev) if cur else []) + dci.add(vlan, dev, w["local"], w["peers"]):
                    code, out = self.run_in(name, argv)
                    done.append(dci.fmt(name, argv))
                    if code != 0 and not (cur and argv in dci.remove(vlan, dev)):
                        results[iid].update(ok=False, error="; ".join(x for x in (results[iid]["error"], f"{dci.fmt(name, argv)}: {out}") if x))
                        break
            for vlan in sorted(v for v in have[name] if v not in want.get(name, {})):
                for argv in dci.remove(vlan, dev):
                    code, out = self.run_in(name, argv)
                    done.append(dci.fmt(name, argv))
                    if code != 0:
                        errors.append(f"{dci.fmt(name, argv)}: {out}")
        return done

    def _dci_drift(self, items, results):
        """Điểm lệch của LAN trải nhiều campus -> (điểm lệch, việc sẽ làm, lỗi đọc hoặc None)."""
        if not self.wan or not (self.dci_used or self._dci_wanted(items, results)[0]):
            return [], [], None
        want, _ = self._dci_wanted(items, results)
        have, err = self._dci_state()
        if err:
            return [], [], err
        drift, fix = [], []
        for name in sorted(have):
            dev = self._lan_dev(name)
            for vlan, (w, iid) in sorted(want.get(name, {}).items()):
                cur = have[name].get(vlan)
                if cur != w:
                    drift.append({"kind": "dci", "router": name, "vlan": vlan, "want": w, "have": cur, "intents": [iid],
                                  "severity": ovs.MEDIUM})
                    fix += [dci.fmt(name, a) for a in (dci.remove(vlan, dev) if cur else []) + dci.add(vlan, dev, w["local"], w["peers"])]
            for vlan in sorted(v for v in have[name] if v not in want.get(name, {})):
                drift.append({"kind": "dci", "router": name, "vlan": vlan, "want": None, "have": have[name][vlan], "intents": [],
                              "severity": ovs.LOW})
                fix += [dci.fmt(name, a) for a in dci.remove(vlan, dev)]
        return drift, fix, None

    def _vni_wanted(self, items, results):
        """{VLAN: (VNI, id intent)} mà intent cần có trên fabric (gồm cả VLAN trong danh sách cố định)."""
        want = {}
        for it in items:
            if results[it["id"]]["ok"]:
                for o in it["ops"]:
                    if o["op"] == "map_vni":
                        want.setdefault(o["vlan"], (o["vni"], it["id"]))
        return want

    def _vni_state(self):
        """VNI đang có trên từng VTEP -> ({VTEP: {VLAN: VNI}}, lỗi hoặc None)."""
        have = {}
        for name in sorted(self.fabric["vteps"]):
            code, out = self.run_in(name, fabric.read_vnis_argv())
            if code != 0:
                return None, f"Không đọc được VNI trên {name}: {out or 'mã lỗi ' + str(code)}"
            have[name] = fabric.parse_vnis(out)
        return have, None

    def _sync_vnis(self, items, results, errors, phase):
        """phase "add": tạo VNI còn thiếu cho VLAN của intent trên mọi VTEP"""
        if not self.fabric:
            return []
        want = self._vni_wanted(items, results)
        static = set(fabric.static_vlans(self.fabric))
        if phase == "add":
            for vlan, (vni, iid) in sorted(want.items()):
                if vlan not in static:
                    results[iid]["commands"] += [fabric.fmt(n, a) for n in sorted(self.fabric["vteps"])
                                                 for a in fabric.vni_add(self.fabric, n, vlan, vni)]
        have, err = self._vni_state()
        if err:
            for _, iid in want.values():
                results[iid].update(ok=False, error=err)
            errors.append(err)
            return []
        done = []
        for name in sorted(have):
            if phase == "add":
                for vlan, (vni, iid) in sorted(want.items()):
                    if have[name].get(vlan) == vni:
                        continue
                    cmds = (fabric.vni_del(self.fabric, name, vlan)[:1] if vlan in have[name] else []) + fabric.vni_add(self.fabric, name, vlan, vni)
                    for argv in cmds:
                        code, out = self.run_in(name, argv)
                        done.append(fabric.fmt(name, argv))
                        if code != 0:
                            r = results[iid]
                            r.update(ok=False, error="; ".join(x for x in (r["error"], f"{fabric.fmt(name, argv)}: {out}") if x))
                            break
            else:
                for vlan in sorted(v for v in have[name] if v not in want and v not in static):
                    for argv in fabric.vni_del(self.fabric, name, vlan):
                        code, out = self.run_in(name, argv)
                        done.append(fabric.fmt(name, argv))
                        if code != 0:
                            errors.append(f"{fabric.fmt(name, argv)}: {out}")
        return done

    def _vni_drift(self, items, results):
        """Điểm lệch VNI trên các VTEP -> (điểm lệch, việc sẽ làm, lỗi đọc hoặc None)."""
        if not self.fabric:
            return [], [], None
        want = self._vni_wanted(items, results)
        static = set(fabric.static_vlans(self.fabric))
        have, err = self._vni_state()
        if err:
            return [], [], err
        drift, fix = [], []
        for name in sorted(have):
            for vlan, (vni, iid) in sorted(want.items()):
                if have[name].get(vlan) != vni:
                    drift.append({"kind": "vni", "vtep": name, "vlan": vlan, "want": vni, "have": have[name].get(vlan),
                                  "intents": [iid], "severity": ovs.MEDIUM})
                    fix += [fabric.fmt(name, a) for a in fabric.vni_add(self.fabric, name, vlan, vni)]
            for vlan in sorted(v for v in have[name] if v not in want and v not in static):
                drift.append({"kind": "vni", "vtep": name, "vlan": vlan, "want": None, "have": have[name][vlan],
                              "intents": [], "severity": ovs.LOW})
                fix += [fabric.fmt(name, a) for a in fabric.vni_del(self.fabric, name, vlan)]
        return drift, fix, None

    def _sdwan_error(self, it):
        """Lý do intent SD-WAN không áp dụng được trên mạng đang chạy (None nếu được)."""
        if not self.wan:
            return "Mạng đang chạy không có SD-WAN (router biên và đường WAN), ví dụ topos/enterprise6.py"
        if not it["ops"]:
            return "Không có chi nhánh nào có chung đường WAN với trụ sở để áp dụng"
        sites = self.wan["sites"]
        for o in it["ops"]:
            for s in (o["site"], o["peer"]):
                if s not in sites:
                    return f"Mạng đang chạy không có site {s}"
                for w in router.path_members(o["wan"]):
                    if w not in sites[s]["wans"]:
                        return f"Site {s} không có đường {router.WAN_LABELS[w]}"
        return None

    def _rule_state(self, items, results):
        """Luật ip rule SD-WAN mong muốn và đang có trên từng router biên"""
        if not self.wan:
            return {}, {}, None
        want = {s["router"]: {} for s in self.wan["sites"].values()}
        for it in items:
            if it["type"] != "sdwan" or not results[it["id"]]["ok"]:
                continue
            for o in it["ops"]:
                for name, rules in router.steer_rules(o, self.wan, it["id"]).items():
                    want[name].update({r: it["id"] for r in rules})
        have = {}
        for name in want:
            code, out = self.run_in(name, router.read_rules_argv())
            if code != 0:
                return want, None, f"Không đọc được luật định tuyến trên {name}: {out or 'mã lỗi ' + str(code)}"
            try:
                have[name] = router.parse_rules(out)
            except ValueError as e:
                return want, None, f"{name}: {e}"
        return want, have, None

    def _rule_drift(self, want, have):
        """Điểm lệch luật định tuyến: luật thiếu và luật thừa cùng bộ chọn lưu lượng gộp thành "đi sai đường"."""
        site_of = {s["router"]: name for name, s in self.wan["sites"].items()} if self.wan else {}
        drift, add, rm = [], [], []
        for name in sorted(want):
            missing = sorted((r for r in want[name] if r not in have[name]), key=router.rule_order)
            extra = sorted((r for r in have[name] if r not in want[name]), key=router.rule_order)
            by_sel = {r[:5]: r for r in extra}
            for r in missing:
                old = by_sel.pop(r[:5], None)
                drift.append({"kind": "route", "router": name, "site": site_of.get(name), "rule": router.describe_rule(r),
                              "want": router.wan_of_table(r[5]), "have": router.wan_of_table(old[5]) if old else None,
                              "intents": [want[name][r]], "severity": ovs.MEDIUM})
                add.append(router.fmt_rule(name, r))
                if old:
                    rm.append(router.fmt_rule(name, old, "del"))
            for r in by_sel.values():
                drift.append({"kind": "route", "router": name, "site": site_of.get(name), "rule": router.describe_rule(r),
                              "want": None, "have": router.wan_of_table(r[5]), "intents": [router.intent_of_rule(r)],
                              "severity": ovs.MEDIUM})
                rm.append(router.fmt_rule(name, r, "del"))
        return drift, add + rm

    def _fw_items(self, items, results):
        """Các intent cho phép áp được, dạng mục của firewall.allow_plan"""
        return [{"id": it["id"], "src": o["src"], "dst": o["dst"], "site": o["site"], "only": o["only"], "match": o["match"],
                 **({"deny": True} if o.get("deny") else {})}
                for it in items if it["type"] == "allow" and results[it["id"]]["ok"] for o in it["ops"] if o["op"] == "fw_allow"]

    def _fw_sites(self):
        """Router tường lửa vùng (chính và dự phòng) -> mã site, của mạng đang chạy"""
        sites = (self.wan or {}).get("sites") or {}
        return {r: code for code, s in sorted(sites.items()) if s.get("zones") for r in firewall.site_routers(s)}

    def _fw_sites_now(self, ips):
        """Các site kèm máy đã chuyển sang LAN của intent (giữ vùng gốc), để luật theo phòng ban tính cả các máy này"""
        sites = self.wan["sites"]
        return firewall.with_moved(sites, firewall.moved_hosts(sites, {h: ip.split("/")[0] for h, ip in self.orig_ips.items()}, ips))

    def _fw_state(self, items, results, targets):
        """Luật chuỗi IBN_FW mong muốn và đang có trên từng router tường lửa vùng: want {router: [luật]}, have {router: (luật | None, có luật nhảy, vị trí chèn)}"""
        routers = self._fw_sites()
        if not routers:
            return {}, {}, None
        ips = {h: ip.split("/")[0] for h, (ip, _) in targets.items()}
        plan = firewall.allow_plan(self._fw_items(items, results), self._fw_sites_now(ips), ips)
        want = {r: plan.get(r, []) for r in routers}
        have = {}
        for name in routers:
            code, out = self.run_in(name, ["iptables", "-w", "-S", firewall.IBN_CHAIN])
            cur = firewall.parse_ibn(out) if code == 0 else None
            code, fwd = self.run_in(name, ["iptables", "-w", "-S", "FORWARD"])
            if code != 0:
                return want, None, f"Không đọc được tường lửa trên {name}: {fwd or 'mã lỗi ' + str(code)}"
            have[name] = (cur, *firewall.ibn_jump(fwd))
        return want, have, None

    def _fw_drift(self, want, have):
        """Điểm lệch chuỗi IBN_FW: luật của intent cho phép bị thiếu, bị thêm, sai thứ tự hoặc mất luật nhảy từ FORWARD"""
        site_of = self._fw_sites()
        drift, fix = [], []
        for name in sorted(want):
            cur, jump, pos = have[name]
            argv = firewall.ibn_sync_argv(want[name], jump, cur, pos)
            if not argv:
                continue
            got = [r for r in cur or () if r != firewall.EST_RULE]
            base = {"kind": "firewall", "router": name, "site": site_of.get(name), "severity": ovs.MEDIUM}
            missing = [r for r in want[name] if r not in got]
            extra = [r for r in got if r not in want[name]]
            drift += [{**base, "rule": firewall.describe_rule(r), "want": True, "have": False, "intents": [r[6]]} for r in missing]
            drift += [{**base, "rule": firewall.describe_rule(r), "want": False, "have": True,
                       "intents": [r[6]] if r[6] else []} for r in extra]
            if not missing and not extra:
                what = ("mất luật nhảy từ FORWARD vào chuỗi intent cho phép (mọi intent cho phép mất tác dụng)"
                        if want[name] and jump is False else "luật intent cho phép sai thứ tự")
                drift.append({**base, "rule": what, "want": True, "have": None, "severity": ovs.LOW if jump is not False else ovs.MEDIUM,
                              "intents": sorted({r[6] for r in want[name]})})
            fix += [firewall.fmt_ibn(name, a) for a in argv]
        return drift, fix

    def _sync_fw(self, items, results, errors, targets):
        """Đưa chuỗi IBN_FW trên các router tường lửa vùng (chính và dự phòng) về đúng các intent cho phép"""
        want, have, err = self._fw_state(items, results, targets)
        allow = [it for it in items if it["type"] == "allow" and results[it["id"]]["ok"]]
        if err:
            for it in allow:
                results[it["id"]].update(ok=False, error=err)
            errors.append(err)
            return []
        ips = {h: ip.split("/")[0] for h, (ip, _) in targets.items()}
        sites = self._fw_sites_now(ips) if self.wan else {}
        for it in allow:
            mine = firewall.allow_plan(self._fw_items([it], results), sites, ips)
            results[it["id"]]["commands"] = [firewall.fmt_ibn(name, firewall.ibn_rule_argv(r))
                                             for name, rules in sorted(mine.items()) for r in rules]
            if not mine:
                results[it["id"]].update(ok=False, error="Mạng đang chạy không có tường lửa vùng nào chứa hai đầu của intent")
        done = []
        for name in sorted(want):
            cur, jump, pos = have[name]
            for argv in firewall.ibn_sync_argv(want[name], jump, cur, pos):
                code, out = self.run_in(name, argv)
                done.append(firewall.fmt_ibn(name, argv))
                if code != 0:
                    msg = f"{firewall.fmt_ibn(name, argv)}: {out or 'mã lỗi ' + str(code)}"
                    for iid in {r[6] for r in want[name]}:
                        if iid in results:
                            res = results[iid]
                            res.update(ok=False, error="; ".join(x for x in (res["error"], msg) if x))
                    errors.append(msg)
                    break
        return done

    def _sync_rules(self, items, results, errors):
        """Đưa luật ip rule trên các router biên về đúng kế hoạch: thêm luật thiếu trước, xóa luật thừa sau"""
        want, have, err = self._rule_state(items, results)
        sd = [it for it in items if it["type"] == "sdwan" and results[it["id"]]["ok"]]
        if err:
            for it in sd:
                results[it["id"]].update(ok=False, error=err)
            errors.append(err)
            return []
        for it in sd:
            results[it["id"]]["commands"] = [router.fmt_rule(name, r) for o in it["ops"]
                                             for name, rules in router.steer_rules(o, self.wan, it["id"]).items() for r in rules]
        done = []
        for name in sorted(want):
            for r in sorted((r for r in want[name] if r not in have[name]), key=router.rule_order):
                code, out = self.run_in(name, router.rule_argv(r))
                done.append(router.fmt_rule(name, r))
                if code != 0:
                    res = results[want[name][r]]
                    res.update(ok=False, error="; ".join(x for x in (res["error"], f"{router.fmt_rule(name, r)}: {out}") if x))
        for name in sorted(want):
            for r in sorted((r for r in have[name] if r not in want[name]), key=router.rule_order):
                code, out = self.run_in(name, router.rule_argv(r, "del"))
                done.append(router.fmt_rule(name, r, "del"))
                if code != 0:
                    errors.append(f"{router.fmt_rule(name, r, 'del')}: {out}")
        return done
