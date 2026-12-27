#!/usr/bin/env python3
import argparse
import contextlib
import importlib.util
import inspect
import io
import ipaddress
import json
import logging
import os
import re
import secrets
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from functools import partial
from pathlib import Path

from ibn.adapters import fabric as fabric_adapter
from ibn.adapters import inventory
from ibn.adapters import mininet as mn_adapter
from ibn.adapters import branch, firewall, flows, ha, l3core, onboard, onos, ovs, pki, router, services, wanqos
from ibn.adapters.lab import Lab
from ibn.adapters.lab import kill_stale as kill_stale_lab
from ibn.adapters.executor import PlanExecutor
from ibn.adapters.mininet import check_loops, settle_stp, stp_switches, take_labels, take_roles, topo_from_live

STATE_FILE = Path(os.environ.get("LIVE_STATE_FILE", "/tmp/mininet_live.json"))
SYSFS = Path(os.environ.get("SYSFS_NET", "/sys/class/net"))
PROC = Path(os.environ.get("PROC_DIR", "/proc"))
OVS_RUNDIR = Path(os.environ.get("OVS_RUNDIR", "/run/openvswitch"))
SYS_WINDOW = 600.0
SOCKET_PATH = Path(os.environ.get("AGENT_SOCKET", "/run/netlab/agent.sock"))
TOPO_DIR = Path(os.environ.get("TOPO_DIR", Path(__file__).resolve().parent / "topos"))
INTERVAL = 1.0
STALE = 5.0
ONOS_WAIT = float(os.environ.get("ONOS_WAIT", "600"))
CLI_TIMEOUT = float(os.environ.get("CLI_TIMEOUT", "30"))
FEATURES = ("sdwan_pairs", "sdwan_balance", "trunks", "switch_auto", "always_on", "cli", "lacp", "netflow", "services",
            "copp", "onboarding", "branches", "lab")
SVC_KINDS = ("dns", "dhcp", "web", "mail", "ntp", "syslog", "tcp")
OFCTL_META = {"cookie", "duration", "table", "n_packets", "n_bytes", "idle_age", "hard_age", "priority", "reset_counts",
              "send_flow_rem", "importance", "check_overlap", "no_packet_counts", "no_byte_counts", "idle_timeout", "hard_timeout"}
PROBE = Path(__file__).resolve().parent / "ibn" / "adapters" / "svc_probe.py"
NO_NET = "Mạng chưa chạy: netlab-agent đang dựng mạng hoặc dựng lỗi (xem Hệ thống › Mạng mô phỏng)."
SETTLING = "Mạng đang dựng hoặc đang dừng (dịch vụ, định tuyến, VRRP chưa ổn định) nên chưa đọc cấu hình; thử lại sau ít phút."
NO_SDN = ("Mạng đang chạy không nối ONOS (file topo không có switch sdn=\"onos\", hoặc lúc dựng mạng ONOS chưa sẵn "
          "sàng): bật ONOS rồi khởi động lại mạng bằng sudo systemctl restart netlab-agent.")


def read_iface(iface):
    """Đọc byte vào/ra và trạng thái của một card mạng ảo."""
    base = SYSFS / iface
    try:
        rx = int((base / "statistics" / "rx_bytes").read_text())
        tx = int((base / "statistics" / "tx_bytes").read_text())
        oper = (base / "operstate").read_text().strip()
    except (OSError, ValueError):
        return None
    return rx, tx, oper


def read_node_ifaces(node):
    """Byte nhận / gửi của mọi cổng trong namespace của một nút: {cổng: (rx, tx)}, đọc /proc/<pid>/net/dev nên không phải chạy lệnh"""
    out = {}
    try:
        lines = Path(f"/proc/{int(node.pid)}/net/dev").read_text().splitlines()
    except (OSError, TypeError, ValueError, AttributeError):
        return out
    for line in lines:
        name, sep, rest = line.partition(":")
        cols = rest.split()
        if sep and len(cols) >= 9 and cols[0].isdigit() and cols[8].isdigit():
            out[name.strip()] = (int(cols[0]), int(cols[8]))
    return out


def read_counters(iface):
    """Bộ đếm của card mạng (tính từ lúc tạo card) cho trang Sức khỏe mạng: {pkts, errs, drops, flaps}."""
    base = SYSFS / iface / "statistics"
    try:
        def get(name):
            """Đọc một bộ đếm của cổng"""
            return int((base / name).read_text())
        out = {"pkts": get("rx_packets") + get("tx_packets"),
               "errs": get("rx_errors") + get("tx_errors"),
               "drops": get("rx_dropped") + get("tx_dropped")}
    except (OSError, ValueError):
        return None
    try:
        out["flaps"] = int((SYSFS / iface / "carrier_changes").read_text())
    except (OSError, ValueError):
        pass
    return out


def _ovs_ticks():
    """Tick CPU (user + system) của tiến trình ovs-vswitchd, None nếu không đọc được."""
    try:
        pid = int((OVS_RUNDIR / "ovs-vswitchd.pid").read_text().strip())
        rest = (PROC / str(pid) / "stat").read_text().rsplit(")", 1)[1].split()
        return int(rest[11]) + int(rest[12])
    except (OSError, ValueError, IndexError):
        return None


def read_system():
    """Ảnh chụp tài nguyên máy chạy mạng: tick CPU (/proc/stat), RAM (/proc/meminfo), tick của ovs-vswitchd."""
    try:
        cpu = [int(x) for x in (PROC / "stat").read_text().splitlines()[0].split()[1:9]]
        mem = {}
        for line in (PROC / "meminfo").read_text().splitlines():
            name, _, rest = line.partition(":")
            if rest.split():
                mem[name] = int(rest.split()[0])
    except (OSError, ValueError, IndexError):
        return None
    if len(cpu) < 4 or not mem.get("MemTotal") or "MemAvailable" not in mem:
        return None
    return {"t": time.time(), "total": sum(cpu), "idle": cpu[3] + (cpu[4] if len(cpu) > 4 else 0), "ovs": _ovs_ticks(),
            "mem_total": mem["MemTotal"], "mem_avail": mem["MemAvailable"], "cpus": os.cpu_count() or 1}


def system_usage(prev, cur):
    """% CPU (cả máy và ovs-vswitchd) giữa hai ảnh chụp read_system, % RAM đang dùng ở ảnh sau."""
    if not cur:
        return None
    used = cur["mem_total"] - cur["mem_avail"]
    out = {"cpus": cur["cpus"], "mem": round(100 * used / cur["mem_total"], 1),
           "mem_used_mb": round(used / 1024), "mem_total_mb": round(cur["mem_total"] / 1024)}
    dt = cur["total"] - prev["total"] if prev else 0
    if dt > 0:
        out["cpu"] = round(min(100.0, max(0.0, 100 * (dt - (cur["idle"] - prev["idle"])) / dt)), 1)
        out["window"] = round(cur["t"] - prev["t"], 1)
        if cur.get("ovs") is not None and prev.get("ovs") is not None and cur["ovs"] >= prev["ovs"]:
            out["ovs_cpu"] = round(min(100.0, 100 * (cur["ovs"] - prev["ovs"]) / dt), 1)
    return out


def is_gateway(node):
    """Router gateway do netlab-agent tạo cho intent định tuyến giữa VLAN (tham số role="gateway")."""
    return getattr(node, "params", {}).get("role") == "gateway"


def _safe(fn, default=None):
    """Gọi fn, lỗi thì trả giá trị mặc định"""
    try:
        return fn()
    except Exception:
        return default


class StateBuilder:
    def __init__(self, name, source, labels=None, roles=None, mode=None, onos_info=None, wan=None, cut=None):
        """Bộ dựng trạng thái mạng (nút, liên kết, lưu lượng) cho website; cut: tập dây đang bị ngắt bằng lệnh"""
        self.cut = cut if cut is not None else set()
        self.name = name
        self.source = source
        self.mode = mode
        self.wan = wan
        self.onos = onos_info or {}
        self.labels = labels or {}
        self.roles = roles or {"routers": {}, "wans": {}, "fabric": {}, "internet": None}
        self.started_at = time.time()
        self._prev = {}

    def _wan_traffic(self, item, end, dev, now):
        """Lưu lượng và băng thông khai báo của dây router biên - nhà mạng, đọc ở cổng WAN của router; rx / tx ghi theo phía nhà mạng cho giống dây đo ở switch"""
        item["node_iface"] = end.name
        bw = _safe(lambda: end.params.get("bw"))
        if isinstance(bw, (int, float)) and bw > 0:
            item["capacity"] = bw
        node = end.node.name
        if node not in dev:
            dev[node] = read_node_ifaces(end.node)
        cur = dev[node].get(end.name)
        if not cur:
            return
        tx, rx = cur
        item["rx_bytes"], item["tx_bytes"] = rx, tx
        prev = self._prev.get(end.name)
        if prev and now > prev[0] and rx >= prev[1] and tx >= prev[2]:
            item["rx_mbps"] = round((rx - prev[1]) * 8 / 1e6 / (now - prev[0]), 3)
            item["tx_mbps"] = round((tx - prev[2]) * 8 / 1e6 / (now - prev[0]), 3)
            item["mbps"] = round(item["rx_mbps"] + item["tx_mbps"], 3)
        self._prev[end.name] = (now, rx, tx)

    def build(self, net, now=None):
        """Trạng thái hiện tại của mạng: switch, host, router, liên kết, bộ đếm lưu lượng"""
        now = now if now is not None else time.time()
        switches = [s for s in list(net.switches) if not mn_adapter.is_foreign(s)]
        hosts = [h for h in list(net.hosts) if not mn_adapter.is_foreign(h)]
        controllers = list(net.controllers)
        links = [l for l in list(net.links) if not mn_adapter.is_foreign(l.intf1.node) and not mn_adapter.is_foreign(l.intf2.node)]
        switch_names = {s.name for s in switches}

        labels, routers, wans = self.labels, self.roles["routers"], self.roles["wans"]
        fab = self.roles.get("fabric") or {}
        nodes = [{"id": s.name, "label": labels.get(s.name, s.name), "type": "switch", "dpid": getattr(s, "dpid", None)} for s in switches]
        for n, s in zip(nodes, switches):
            if n["id"] in wans:
                n["wan"] = wans[n["id"]]
            if self.mode == "onos" and mn_adapter.sdn_managed(s):
                n["sdn"] = "onos"
        for h in hosts:
            item = {"id": h.name, "label": labels.get(h.name, h.name), "type": "host"}
            if (getattr(h, "params", None) or {}).get("dot1x"):
                item["dot1x"] = h.params["dot1x"]
            if is_gateway(h):
                item.update(type="router", gateway=True, label="Gateway liên VLAN")
            if h.name in routers:
                item.update(type="router", site=routers[h.name]["site"], hub=routers[h.name]["hub"])
                lan = _safe(lambda: f"{h.IP()}/{h.defaultIntf().prefixLen}")
                if lan:
                    item["lan"] = lan
                item.update(_safe(lambda: mn_adapter.router_zones(h, self.roles), None) or {})
                site = ((self.wan or {}).get("sites") or {}).get(routers[h.name]["site"])
                if site and site.get("ha") and site["router"] == h.name:
                    item.update(vip=site["vip"], zones=[dict(z) for z in site.get("zones") or item.get("zones") or ()])
            if h.name in fab:
                item.update(type="router", fabric=fab[h.name]["role"])
            if h.name == self.roles.get("internet"):
                item.update(type="router", internet=True)
            if h.name in wans:
                item.update(type="router", wan=wans[h.name])
            if h.name in (self.roles.get("cores") or {}):
                c = self.roles["cores"][h.name]
                _code, csite, core = l3core.find(self.wan, h.name)
                item.update(type="router", **(l3core.node_info(csite, core) if core else {"l3core": c["switch"], "l3edge": c["edge"]}))
            if h.name in (self.roles.get("backups") or {}):
                b = self.roles["backups"][h.name]
                item.update(type="router", site=b["site"], hub=bool((routers.get(b["peer"]) or {}).get("hub")), ha="backup")
                site = ((self.wan or {}).get("sites") or {}).get(b["site"])
                if site and site.get("ha"):
                    view = ha.backup_view(site)
                    item.update(nets=list(view["nets"]), zones=[dict(z) for z in view["zones"]], vip=site.get("vip"))
            elif (routers.get(h.name) or {}).get("ha"):
                item["ha"] = "master"
            svc = (self.roles.get("services") or {}).get(h.name)
            if svc:
                item["services"] = svc["services"]
            if (self.roles.get("aliases") or {}).get(h.name):
                item["dns"] = f"{self.roles['aliases'][h.name]}.{services.DOMAIN}"
            if (self.roles.get("dhcp") or {}).get(h.name):
                item["dhcp"] = self.roles["dhcp"][h.name]
            if (self.roles.get("vlans") or {}).get(h.name) is not None:
                item["vlan"] = self.roles["vlans"][h.name]
            ip = _safe(h.IP)
            mac = _safe(h.MAC)
            if ip:
                item["ip"] = ip
            if mac:
                item["mac"] = mac
            nodes.append(item)
        nodes += [controller_node(c, self.onos) for c in controllers]

        out_links = []
        seen, dev = set(), {}
        edges = {*routers, *(self.roles.get("backups") or {})}
        for link in links:
            a, b = link.intf1, link.intf2
            an, bn = a.node.name, b.node.name
            sw_intf = a if an in switch_names else (b if bn in switch_names else None)
            item = {"source": an, "target": bn, "kind": "data", "up": not self.cut & {(an, bn), (bn, an)}, "mbps": 0.0}
            if sw_intf is not None:
                item["iface"] = sw_intf.name
                if an in switch_names and bn in switch_names:
                    item["iface2"] = b.name
                cur = read_iface(sw_intf.name)
                seen.add(sw_intf.name)
                if cur is None:
                    item["up"] = False
                else:
                    rx, tx, oper = cur
                    item["up"] = oper in ("up", "unknown")
                    item["rx_bytes"], item["tx_bytes"] = rx, tx
                    prev = self._prev.get(sw_intf.name)
                    if prev and now > prev[0]:
                        delta = (rx - prev[1]) + (tx - prev[2])
                        if delta >= 0:
                            item["mbps"] = round(delta * 8 / 1e6 / (now - prev[0]), 3)
                            if rx >= prev[1] and tx >= prev[2]:
                                item["rx_mbps"] = round((rx - prev[1]) * 8 / 1e6 / (now - prev[0]), 3)
                                item["tx_mbps"] = round((tx - prev[2]) * 8 / 1e6 / (now - prev[0]), 3)
                    self._prev[sw_intf.name] = (now, rx, tx)
                    counters = read_counters(sw_intf.name)
                    if counters:
                        item.update(counters)
                bw = _safe(lambda: sw_intf.params.get("bw"))
                if isinstance(bw, (int, float)) and bw > 0:
                    item["capacity"] = bw
            else:
                end = a if an in edges and bn in wans else b if bn in edges and an in wans else None
                if end is not None:
                    self._wan_traffic(item, end, dev, now)
                    seen.add(end.name)
            out_links.append(item)
        for name in list(self._prev):
            if name not in seen:
                del self._prev[name]

        for c in controllers:
            for s in switches:
                if mn_adapter.sdn_managed(s):
                    out_links.append({"source": c.name, "target": s.name, "kind": "control", "up": True, "mbps": 0.0})

        return {
            "running": True,
            "name": self.name,
            "source": self.source,
            "switch": self.mode,
            "pid": os.getpid(),
            "started_at": self.started_at,
            "updated_at": now,
            "nodes": nodes,
            "links": out_links,
        }


def controller_node(c, onos_info=None):
    """Nút controller trên sơ đồ: địa chỉ, cổng OpenFlow, REST API (ONOS) và kênh điều khiển ngoài băng"""
    item = {"id": c.name, "label": "ONOS (SDN controller)" if onos_info else c.name, "type": "controller",
            "mgmt": "out-of-band"}
    ip, port = _safe(lambda: c.ip), _safe(lambda: c.port)
    if ip:
        item["ip"] = ip
    if isinstance(port, int):
        item["of_port"] = port
    url = (onos_info or {}).get("url")
    if url:
        item["rest"] = url
    return item


def write_state(state):
    """Ghi file trạng thái mạng cho backend đọc (ghi file tạm rồi thay)"""
    tmp = STATE_FILE.with_name(STATE_FILE.name + ".tmp")
    tmp.write_text(json.dumps(state))
    os.chmod(tmp, 0o644)
    os.replace(tmp, STATE_FILE)


def another_runner_active():
    """Có tiến trình KHÁC (không phải chính mình) đang chạy mạng không?"""
    try:
        st = json.loads(STATE_FILE.read_text())
        if time.time() - st.get("updated_at", 0) > STALE or st.get("pid") == os.getpid():
            return False
        os.kill(st["pid"], 0)
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def remove_state():
    """Xóa file trạng thái mạng"""
    try:
        STATE_FILE.unlink()
    except OSError:
        pass


def start_state_loop(net, builder):
    """Luồng nền ghi trạng thái mỗi giây."""
    stop = threading.Event()

    def write_once():
        """Ghi trạng thái mạng một lần"""
        try:
            write_state(builder.build(net))
        except Exception as e:
            print(f"[runner] lỗi ghi trạng thái: {e}", file=sys.stderr)

    def loop():
        """Vòng ghi trạng thái mạng định kỳ"""
        while not stop.wait(INTERVAL):
            write_once()

    write_once()
    threading.Thread(target=loop, daemon=True).start()
    return stop


def load_topo(custom, topo_arg):
    """Trả về (topo, tên, nguồn)."""
    from mininet.topo import LinearTopo, SingleSwitchTopo, Topo
    from mininet.topolib import TreeTopo

    if custom:
        spec = importlib.util.spec_from_file_location("_custom_topo", custom)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        declared = getattr(module, "topos", None)
        if isinstance(declared, dict):
            factories = dict(declared)
        else:
            factories = {
                n: c for n, c in inspect.getmembers(module, inspect.isclass)
                if issubclass(c, Topo) and c is not Topo and c.__module__ == module.__name__
            }
        if topo_arg not in factories:
            raise ValueError(f"Không có mạng '{topo_arg}' trong {custom}. Có: {', '.join(factories) or '(không có)'}")
        return factories[topo_arg](), topo_arg, f"file {Path(custom).name}"

    kind, *nums = topo_arg.split(",")
    builtin = {"single": SingleSwitchTopo, "linear": LinearTopo, "tree": TreeTopo}
    if kind not in builtin:
        raise ValueError(f"Topo '{kind}' không hỗ trợ. Dùng: {', '.join(builtin)} hoặc --custom file.py")
    try:
        return builtin[kind](*[int(n) for n in nums]), topo_arg, "CLI"
    except (TypeError, ValueError):
        raise ValueError(f"Tham số topo không hợp lệ: {topo_arg} (ví dụ tree,2,2 hoặc single,3)")


def open_sdn(topo, requested):
    """Chế độ switch thực tế lúc chạy mạng"""
    kind = requested
    if requested == "auto":
        kind = "onos" if any(topo.nodeInfo(n).get("sdn") for n in topo.switches()) else "bridge"
    if kind != "onos":
        return kind, None, None
    try:
        sdn = onos.Client.from_env()
        sdn.check_apps()
        sdn.purge()
        return "onos", sdn, None
    except ValueError as e:
        if requested != "auto":
            raise
        return "bridge", None, str(e)


def build_net(topo, switch_kind="ovs", controller_addr=None, datapath="kernel"):
    """Tạo đối tượng Mininet theo kiểu switch và controller"""
    from mininet.net import Mininet as PlainMininet
    from mininet.node import DefaultController, OVSBridge, OVSSwitch, RemoteController

    Mininet = mn_adapter.fixed_mac_net(PlainMininet)
    managed = mn_adapter.sdn_switches(topo)
    check_loops(topo, switch_kind == "bridge", bool(controller_addr), onos=switch_kind == "onos")
    if switch_kind == "onos":
        for s in topo.switches():
            if s not in managed:
                topo.nodeInfo(s)["cls"] = partial(mn_adapter.stp_switch_cls(OVSBridge), datapath=datapath)
        net = Mininet(topo=topo, switch=partial(mn_adapter.stp_switch_cls(OVSSwitch), datapath=datapath, protocols="OpenFlow13"),
                      controller=None, build=False)
        ip, port = onos.of_address(controller_addr)
        net.addController("onos", controller=RemoteController, ip=ip, port=port)
        net.build()
        return net
    switch_cls = OVSBridge if switch_kind == "bridge" else OVSSwitch
    switch = partial(mn_adapter.stp_switch_cls(switch_cls), datapath=datapath)
    if controller_addr:
        ip, _, port = controller_addr.partition(":")
        controller = partial(RemoteController, ip=ip, port=int(port or 6653))
    elif switch_kind == "bridge":
        controller = None
    else:
        controller = DefaultController
    return Mininet(topo=topo, switch=switch, controller=controller)


def onos_names(net, labels=None):
    """Tên hiển thị và vị trí trên sơ đồ ONOS của switch nối ONOS và máy / router cắm vào chúng -> ({mã thiết bị: tên}, {MAC: tên}, {mã thiết bị / MAC: (x, y)})"""
    labels = labels or {}
    managed = {s.name: s for s in net.switches if mn_adapter.sdn_managed(s)}
    devices = {onos.device_id(s.dpid): onos.display_name(n, labels.get(n)) for n, s in managed.items()}
    hosts, under, sw_links = {}, {}, []
    for link in net.links:
        if link.intf1.node.name in managed and link.intf2.node.name in managed:
            sw_links.append((link.intf1.node.name, link.intf2.node.name))
            continue
        for here, there in ((link.intf1, link.intf2), (link.intf2, link.intf1)):
            if there.node.name in managed and here.node.name not in managed and here.node not in net.switches:
                mac = _safe(here.MAC) or here.mac
                if mac:
                    hosts[mac] = onos.display_name(here.node.name, labels.get(here.node.name))
                    under.setdefault(there.node.name, []).append((here.node.name, mac))
    places = onos.grid_layout(list(managed), sw_links, under)
    grid = {(onos.device_id(managed[k].dpid) if k in managed else k): xy for k, xy in places.items()}
    return devices, hosts, grid


def node_macs(net):
    """MAC của mọi cổng máy / router trong mạng (để dọn host cũ trên ONOS)"""
    return {m for h in net.hosts for i in h.intfList() if i.name != "lo" for m in [i.mac or _safe(i.MAC)] if m}


def setup_onos(net, client, labels=None):
    """Chế độ onos: chờ ONOS thấy mọi switch, cài flow nền (NORMAL + ARP) qua REST rồi chờ flow lên switch"""
    t0 = time.time()
    devices = [onos.device_id(s.dpid) for s in net.switches if mn_adapter.sdn_managed(s)]
    count = client.prepare(devices)
    try:
        tidy = client.tidy(node_macs(net), devices)
        print(f"[runner] ONOS: đã dọn {tidy['hosts']} host cũ, {tidy['devices']} switch cũ"
              + (f" ({'; '.join(tidy['errors'][:3])})" if tidy["errors"] else ""))
    except ValueError as e:
        print(f"[runner] ONOS: không dọn được host cũ: {e}", file=sys.stderr)
    try:
        client.set_names(*onos_names(net, labels))
    except ValueError as e:
        print(f"[runner] ONOS: {e}", file=sys.stderr)
    info = {"url": client.url, "switches": len(devices), "commands": count, "setup_ms": round((time.time() - t0) * 1000)}
    print(f"[runner] ONOS: {len(devices)} switch đã nối, flow nền đã cài ({info['setup_ms']} ms)")
    return info


def setup_lan_bonds(net):
    """Gộp dây LAN chính và dây dự phòng của router (mininet.setup_lan_bonds), ghi kết quả ra nhật ký"""
    out = mn_adapter.setup_lan_bonds(net)
    for name, b in sorted(out.items()):
        if b.get("error"):
            print(f"[runner] {name}: không gộp được dây LAN dự phòng, chạy bằng dây chính: {b['error']}", file=sys.stderr)
        else:
            print(f"[runner] {name}: cổng LAN {b['dev']} dùng dây tới {b['switches'][0]}, dự phòng {b['switches'][1]}")
    return out


def setup_sdwan(net, roles):
    """Mạng có router SD-WAN: đọc mô hình site / đường WAN và dựng định tuyến nền."""
    model = mn_adapter.wan_model(net, roles)
    if model is None:
        return None
    errors = mn_adapter.setup_routers(net, model)
    if errors:
        raise ValueError("Không dựng được định tuyến SD-WAN: " + "; ".join(errors[:3]))
    print(f"[runner] SD-WAN: {len(model['sites'])} site, hub {model['hub']}")
    return model


def setup_fabric(net, roles):
    """Mạng VXLAN Fabric: đọc mô hình spine / VTEP và dựng underlay + overlay tĩnh."""
    model = mn_adapter.fabric_model(net, roles)
    if model is None:
        return None, None
    t0 = time.time()
    errors, count = mn_adapter.setup_fabric(net, model)
    if errors:
        raise ValueError("Không dựng được VXLAN Fabric: " + "; ".join(errors[:3]))
    info = {**fabric_adapter.summary(model), "commands": count, "setup_ms": round((time.time() - t0) * 1000)}
    print(f"[runner] VXLAN Fabric: {len(model['spines'])} spine, {len(model['vteps'])} VTEP, "
          f"{len(info['vlans'])} VLAN/VNI, {count} lệnh trong {info['setup_ms']} ms")
    return model, info


def setup_switch_features(net, roles, exec_fn):
    """IGMP Snooping và xuất NetFlow v5 trên mọi switch phía doanh nghiệp (bỏ switch mô phỏng nhà mạng) -> ({engine_id: switch}, lỗi)"""
    wans = roles.get("wans") or {}
    names = [s.name for s in net.switches if s.name not in wans]
    if not names:
        return {}, None
    argv, engines = services.switch_argv(names)
    code, out = exec_fn(argv)
    if code != 0:
        return {}, f"Không bật được IGMP Snooping / NetFlow: {out or 'mã lỗi ' + str(code)}"
    print(f"[runner] IGMP Snooping + NetFlow v5 ({services.NETFLOW_ADDR[0]}:{services.NETFLOW_ADDR[1]}) trên {len(engines)} switch")
    return engines, None


def offload_hosts(net, roles):
    """Tắt TSO / GSO trên cổng mọi host đầu cuối để giới hạn băng thông TCP sát mức đặt như trên dây thật; thiếu ethtool thì chỉ cảnh báo"""
    errors = [e for h in end_hosts(net, roles) if (e := mn_adapter.offload_off(net.get(h["name"])))]
    if errors:
        print(f"[runner] Không tắt được TSO / GSO trên {len(errors)} host (cần gói ethtool), giới hạn băng thông với TCP sẽ thấp hơn mức đặt: "
              + errors[0], file=sys.stderr)


def end_hosts(net, roles):
    """Host đầu cuối có IP -> [{name, ip, mac, iface, alias}] (bỏ router biên, gateway, fabric, nút Internet)."""
    skip = (set(roles.get("routers") or {}) | set(roles.get("fabric") or {}) | set(roles.get("wans") or {})
            | set(roles.get("backups") or {}) | set(roles.get("cores") or {}) | {roles.get("internet")})
    aliases = roles.get("aliases") or {}
    out = []
    for h in list(net.hosts):
        if h.name in skip or is_gateway(h) or mn_adapter.is_foreign(h):
            continue
        intf, ip = _safe(h.defaultIntf), _safe(h.IP)
        if intf is None or not ip:
            continue
        out.append({"name": h.name, "ip": ip, "mac": _safe(intf.MAC), "iface": intf.name, "alias": aliases.get(h.name)})
    return out


def kill_stale_services():
    """Dừng dnsmasq còn sót từ lần chạy trước (agent bị dừng đột ngột): đọc tệp pid, chỉ dừng đúng tiến trình dnsmasq."""
    for pidfile in Path("/").glob(services.PID_GLOB.lstrip("/")):
        try:
            pid = int(pidfile.read_text().strip())
            if (PROC / str(pid) / "comm").read_text().strip() == "dnsmasq":
                os.kill(pid, signal.SIGTERM)
        except (OSError, ValueError):
            pass


def kill_stale_ha():
    """Dừng keepalived / BIRD còn sót từ lần chạy trước: đọc tệp pid trong thư mục của agent, chỉ dừng đúng hai chương trình này."""
    for pidfile in Path(ha.RUN_DIR).glob("*.pid") if Path(ha.RUN_DIR).is_dir() else ():
        try:
            pid = int(pidfile.read_text().strip())
            if (PROC / str(pid) / "comm").read_text().strip() in ("keepalived", "bird"):
                os.kill(pid, signal.SIGTERM)
        except (OSError, ValueError):
            pass


def start_ha(net, wan, skip_bird=(), sync=False):
    """Chạy keepalived và BIRD cho cặp router biên dự phòng, thiếu chương trình thì dùng cấu hình tĩnh -> (thông tin, tiến trình)"""
    sites = {code: s for code, s in ((wan or {}).get("sites") or {}).items() if s.get("ha")}
    cores = {code: s for code, s in ((wan or {}).get("sites") or {}).items() if l3core.cores_of(s)}
    if not sites and not cores:
        return None, []
    os.makedirs(ha.RUN_DIR, exist_ok=True)
    info, procs = {"sites": {}, "errors": []}, []
    has_vrrp, has_bird = shutil.which("keepalived") is not None, shutil.which("bird") is not None
    for code, s in sorted(sites.items()):
        pair = [s["router"], s["ha"]["backup"]]
        item = {"routers": pair, "vip": s.get("vip"), "vrrp": "keepalived" if has_vrrp else "static",
                "ospf": "bird" if has_bird else "static", "zones": len(ha.vrrp_zones(s)), "session_sync": bool(sync)}
        if not has_vrrp:
            errs = [e for e in (mn_adapter._run_in(net.get(s["router"]), a) for a in ha.static_vips(s)) if e]
            info["errors"] += errs
        if not has_bird:
            node = net.get(s["ha"]["backup"])
            info["errors"] += [e for e in (mn_adapter._run_in(node, a) for a in ha.static_routes(s)) if e]
            for name, view in ha.views(s):
                info["errors"] += [e for e in (mn_adapter._run_in(net.get(name), a)
                                               for a in l3core.edge_static_routes(s, view["lan_dev"], name != s["router"])) if e]
        for name in pair:
            for kind, ok, conf, argv in (("keepalived", has_vrrp, partial(ha.keepalived_conf, sync=sync), ha.keepalived_argv),
                                         ("bird", has_bird and name not in skip_bird, ha.bird_conf, ha.bird_argv)):
                if not ok:
                    continue
                base = ha.paths(name)[kind]
                check = ha.uplink_script(s, name) if kind == "keepalived" else None
                if check:
                    Path(ha.uplink_path(name)).write_text(check)
                    os.chmod(ha.uplink_path(name), 0o755)
                    item["uplink_check"] = True
                Path(f"{base}.conf").write_text(conf(s, name))
                log = open(f"{base}.out", "ab")
                proc = net.get(name).popen(argv(name), stdout=log, stderr=subprocess.STDOUT)
                log.close()
                proc.netlab_node, proc.netlab_kind = name, kind
                procs.append(proc)
        info["sites"][code] = item
    for code, s in sorted(cores.items()):
        group = l3core.cores_of(s)
        vrrp = has_vrrp and len(group) > 1
        info.setdefault("cores", {})[code] = {"routers": [c["name"] for c in group], "vrrp": "keepalived" if vrrp else "static",
                                              "ospf": "bird" if has_bird else "static", "vlans": len(s["l3"]["segments"])}
        if not vrrp:
            name, argvs = l3core.static_vips(s)
            info["errors"] += [e for e in (mn_adapter._run_in(net.get(name), a) for a in argvs) if e]
        if not has_bird and s.get("l3") and not s.get("ha"):
            info["errors"] += [e for e in (mn_adapter._run_in(net.get(s["router"]), a)
                                           for a in l3core.edge_static_routes(s, s["lan_dev"])) if e]
        for c in group:
            for kind, ok, conf, argv in (("keepalived", vrrp, l3core.keepalived_conf, ha.keepalived_argv),
                                         ("bird", has_bird and c["name"] not in skip_bird, l3core.bird_conf, ha.bird_argv)):
                if not ok or c["name"] not in net:
                    continue
                base = ha.paths(c["name"])[kind]
                Path(f"{base}.conf").write_text(conf(s, c["name"]))
                log = open(f"{base}.out", "ab")
                proc = net.get(c["name"]).popen(argv(c["name"]), stdout=log, stderr=subprocess.STDOUT)
                log.close()
                proc.netlab_node, proc.netlab_kind = c["name"], kind
                procs.append(proc)
    if cores and not has_vrrp:
        info["errors"].append(l3core.NO_KEEPALIVED)
    if cores and not has_bird:
        info["errors"].append(l3core.NO_BIRD)
    if not has_vrrp and sites:
        info["errors"].append(ha.NO_KEEPALIVED)
    if not has_bird and sites:
        info["errors"].append(ha.NO_BIRD)
    time.sleep(0.5)
    for proc in procs:
        if proc.poll() is not None:
            info["errors"].append(f"{proc.netlab_node}: {proc.netlab_kind} dừng ngay khi chạy (mã {proc.returncode}), xem "
                                  f"{ha.paths(proc.netlab_node)[proc.netlab_kind]}.out")
    for e in info["errors"]:
        print(f"[runner] Dự phòng router: {e}", file=sys.stderr)
    print(f"[runner] Dự phòng router: {len(sites)} site, {sum(p.poll() is None for p in procs)}/{len(procs)} tiến trình")
    return info, [p for p in procs if p.poll() is None]


def start_services(net, roles, wan):
    """DNS / DHCP theo khai báo trong file topo: dnsmasq chạy trong namespace của máy chủ và router -> (thông tin, tiến trình)"""
    svc, dhcp = roles.get("services") or {}, roles.get("dhcp") or {}
    if not svc and not dhcp:
        return None, []
    p = services.plan(end_hosts(net, roles), wan, svc, dhcp)
    info = {"domain": p["domain"], "dns": p["dns"], "dhcp": p["dhcp"], "running": [], "errors": list(p["errors"])}
    kill_stale_services()
    if shutil.which("dnsmasq") is None:
        info["errors"].append(services.NO_DNSMASQ)
        print(f"[runner] {services.NO_DNSMASQ}", file=sys.stderr)
        return info, []
    started = []
    for node, inst in p["instances"].items():
        proc = net.get(node).popen(services.daemon_argv(inst["conf"]), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        proc.netlab_node, proc.netlab_conf = node, inst["conf"]
        started.append((node, inst["role"], proc))
    time.sleep(0.5)
    alive = []
    for node, role, proc in started:
        if proc.poll() is None:
            info["running"].append({"node": node, "role": role})
            alive.append(proc)
            continue
        err = (proc.stderr.read() or b"").decode(errors="replace").strip()
        info["errors"].append(f"{node}: dnsmasq dừng ngay khi chạy: {err or 'mã lỗi ' + str(proc.returncode)}")
    for e in info["errors"]:
        print(f"[runner] Dịch vụ mạng: {e}", file=sys.stderr)
    print(f"[runner] DNS / DHCP: {len(info['running'])}/{len(started)} tiến trình dnsmasq đang chạy, miền {p['domain']}")
    return info, alive


def stop_services(procs):
    """Dừng các dnsmasq do agent chạy (trước khi dừng mạng)."""
    for p in procs:
        _safe(p.terminate)
    for p in procs:
        try:
            p.wait(timeout=3)
        except Exception:
            _safe(p.kill)


def wait_stp(net, sdn=False):
    """Mạng có STP (topo có đường dự phòng) chưa chuyển tiếp gói nào cho tới khi STP hội tụ"""
    if sdn:
        early = [s.name for s in net.switches if mn_adapter.sdn_managed(s) and getattr(s, "stp_live", False)]
        if early:
            print(f"[runner] STP đã chạy từ lúc tạo bridge trên {len(early)} switch nối ONOS")
        on = mn_adapter.enable_stp(net)
        if on:
            print(f"[runner] Bật STP cho {len(on)} switch nối ONOS")
    if not stp_switches(net):
        return
    print(f"[runner] Mạng có đường dự phòng: chờ {mn_adapter.STP_PROTO.upper()} hội tụ...")
    waited = settle_stp(net)
    if waited is None:
        print("[runner] STP chưa hội tụ xong, ping có thể chưa thông ngay", file=sys.stderr)
    else:
        print(f"[runner] STP đã hội tụ sau {waited} giây")


FILE_RE = re.compile(r"^[A-Za-z0-9_\-]{1,64}\.py$")
NAME_RE = re.compile(r"^[A-Za-z0-9_\-]{1,32}$")
BUILTIN_RE = re.compile(r"^(single|linear|tree)(,\d{1,2}){1,2}$")
CONTROLLER_RE = re.compile(r"^\d{1,3}(\.\d{1,3}){3}(:\d{1,5})?$")


class _Capture(logging.Handler):
    def __init__(self):
        """Bộ gom log Mininet"""
        super().__init__()
        self.parts = []

    def emit(self, record):
        """Lưu một dòng log"""
        self.parts.append(record.getMessage())


def captured(fn):
    """Chạy fn và lấy đầu ra log của Mininet"""
    from mininet.log import lg

    h = _Capture()
    lg.addHandler(h)
    try:
        result = fn()
    finally:
        lg.removeHandler(h)
    return result, "".join(h.parts).strip()


def run_command(argv):
    """Chạy một lệnh (không qua shell)."""
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    return r.returncode, (r.stdout if r.returncode == 0 else (r.stderr or r.stdout)).strip()


ROUTE_FLAGS = {"linkdown", "dead", "offload", "trap", "rt_offload", "rt_trap", "rt_offload_failed"}


def edge_names(roles, names):
    """Các nút trong names là router biên, cả router chính lẫn router dự phòng: phần mà setup_routers dựng định tuyến"""
    edge = set(roles.get("routers") or {}) | set(roles.get("backups") or {})
    return [n for n in names if n in edge]


def routes_via(text, dev):
    """Tuyến trong kết quả ip route show đi ra cổng dev (bỏ tuyến kernel tự tạo), dạng tham số cho ip route replace"""
    out = []
    for line in text.splitlines():
        words = line.split()
        if not words or line[:1].isspace() or " proto kernel " in f" {line} ":
            continue
        k = words.index("dev") if "dev" in words else -1
        if k < 0 or words[k + 1:k + 2] != [dev]:
            continue
        out.append([w for w in words if w not in ROUTE_FLAGS])
    return out


class Agent:
    def __init__(self, topo_dir, exec_fn=run_command):
        """Agent giữ mạng Mininet chạy nền, nhận lệnh từ backend qua socket"""
        self.topo_dir = Path(topo_dir).resolve()
        self.net = None
        self.ready = False
        self.stop_loop = None
        self.builder = None
        self.info = None
        self.executor = None
        self.roles = {"routers": {}, "wans": {}, "fabric": {}, "internet": None}
        self.wan = None
        self.fabric = None
        self.sdn = None
        self.wan_base = {}
        self.wan_bad = {}
        self.cut = set()
        self.host_routes = {}
        self.exec = exec_fn
        self.lock = threading.Lock()
        self.booting = None
        self.cli_proc = None
        self.cli_stopped = False
        self._sys_prev = None
        self.svc_procs = []
        self.ha_procs = []
        self.lab = None
        self.branches = {}
        self.flows = services.FlowStore()
        self.collector = services.Collector(self.flows)
        self.ops = {
            "netflow": self.netflow,
            "svc_check": self.svc_check,
            "status": self.status,
            "cli": self.cli,
            "cli_interrupt": self.cli_interrupt,
            "pingall": self.pingall,
            "ping": self.ping,
            "iperf": self.iperf,
            "link": self.link,
            "apply_plan": self.apply_plan,
            "observe": self.observe,
            "verify": self.verify,
            "measure_wan": self.measure_wan,
            "wan_impair": self.wan_impair,
            "wan_changed": self.wan_changed,
            "route_get": self.route_get,
            "bandwidth": self.bandwidth,
            "uplink_queues": self.uplink_queues,
            "sdn_view": self.sdn_view,
            "sdn_inventory": self.sdn_inventory,
            "onboard_view": self.onboard_view,
            "onboard_plug": self.onboard_plug,
            "onboard_adopt": self.onboard_adopt,
            "onboard_check": self.onboard_check,
            "onboard_quarantine": self.onboard_quarantine,
            "onboard_reject": self.onboard_reject,
            "onboard_unplug": self.onboard_unplug,
            "branch_view": self.branch_view,
            "branch_preview": self.branch_preview,
            "branch_add": self.branch_add,
            "branch_remove": self.branch_remove,
            "health_probe": self.health_probe,
            "flow_dump": self.flow_dump,
            "switch_stats": self.switch_stats,
            "dia_check": self.dia_check,
            "config_dump": self.config_dump,
            "addr_dump": self.addr_dump,
            "fw_counters": self.fw_counters,
            "ha_status": self.ha_status,
            "lab_view": self.lab_view,
            "routing_view": self.routing_view,
            "ipsec_view": self.ipsec_view,
            "ipsec_revoke": self.ipsec_revoke,
            "ipsec_restore": self.ipsec_restore,
            "ipsec_rekey": self.ipsec_rekey,
            "syslog_tail": self.syslog_tail,
            "l2sec_view": self.l2sec_view,
            "l2sec_test": self.l2sec_test,
            "l2guard_view": self.l2guard_view,
            "l2guard_reopen": self.l2guard_reopen,
            "dot1x_view": self.dot1x_view,
            "dot1x_action": self.dot1x_action,
            "snmp_poll": self.snmp_poll,
            "ssh_check": self.ssh_check,
            "qos_view": self.qos_view,
        }
        self.lab_ops = {self.lab_view, self.routing_view, self.ipsec_view, self.ipsec_revoke, self.ipsec_restore, self.ipsec_rekey,
                        self.syslog_tail, self.l2sec_view, self.l2sec_test, self.l2guard_view, self.l2guard_reopen, self.dot1x_view, self.dot1x_action, self.snmp_poll,
                        self.ssh_check, self.qos_view}

    def handle(self, req, uid=None):
        """Chạy một lệnh agent, kiểm tra quyền và khóa theo loại lệnh"""
        op = self.ops.get(req.get("op"))
        if op is None:
            raise ValueError("Lệnh không hỗ trợ")
        if op in (self.cli, self.cli_interrupt) and uid != 0:
            raise ValueError("Lệnh mininet> chỉ gõ được từ netlab-cli trong máy ảo (sudo netlab-cli)")
        if op in (self.status, self.sdn_view, self.sdn_inventory, self.flow_dump, self.switch_stats, self.dia_check,
                  self.config_dump, self.addr_dump, self.fw_counters, self.cli_interrupt, self.netflow, self.onboard_view, self.onboard_check,
                  self.branch_view, self.branch_preview, self.ha_status, self.uplink_queues) or op in self.lab_ops:
            return op(req)
        with self.lock:
            return op(req)

    def _need_net(self):
        """Chặn khi chưa có mạng chạy"""
        if self.net is None:
            raise ValueError(NO_NET)

    def _host(self, name):
        """Host theo tên, không có thì ValueError"""
        if not isinstance(name, str) or not NAME_RE.match(name) or name not in self.net or name not in [h.name for h in self.net.hosts]:
            raise ValueError(f"Không có host '{name}'")
        return self.net.get(name)

    def status(self, _req):
        """Trạng thái agent và mạng đang chạy"""
        st = {"running": self.net is not None, **(self.info or {}), "ops": sorted(self.ops), "features": list(FEATURES)}
        if self.lab:
            st["lab"] = self.lab.brief()
        if self.booting:
            st["booting"] = dict(self.booting)
        return st

    def _source(self, req):
        """Mạng cần dựng theo yêu cầu -> (file topo hoặc None, tên mạng / mạng có sẵn, mã mạng)"""
        if req.get("builtin"):
            if not BUILTIN_RE.match(req["builtin"]):
                raise ValueError("Mạng có sẵn phải có dạng single,N | linear,N | tree,D,F")
            return None, req["builtin"], f"builtin:{req['builtin']}"
        file, topo_arg = req.get("file", ""), req.get("topo", "")
        if not FILE_RE.match(file) or not NAME_RE.match(topo_arg):
            raise ValueError("Tên file hoặc tên mạng không hợp lệ")
        path = (self.topo_dir / file).resolve()
        if path.parent != self.topo_dir or not path.is_file():
            raise ValueError(f"Không có file {file} trong thư mục topo")
        return str(path), topo_arg, f"{path.stem}:{topo_arg}"

    def boot(self, network, wait=ONOS_WAIT, wait_onos=None):
        """Dựng mạng khi dịch vụ khởi động (mạng chạy sẵn như mạng thật); mạng có switch SDN thì chờ ONOS tối đa wait giây"""
        file, topo_arg = network
        self.booting = {"network_id": f"{Path(file).stem}:{topo_arg}", "phase": "loading", "since": time.time()}
        try:
            custom, topo_arg, _ = self._source({"file": file, "topo": topo_arg})
            topo, _, _ = load_topo(custom, topo_arg)
            if any(topo.nodeInfo(n).get("sdn") for n in topo.switches()):
                self.booting.update(phase="onos", wait=wait, onos_since=time.time())
                reason = (wait_onos or onos_wait)(wait)
                if reason:
                    self.booting["onos_error"] = reason
            self.booting["phase"] = "building"
            with self.lock:
                st = self.start({"file": file, "topo": topo_arg, "switch": "auto"})
            print(f"[agent] Đã dựng mạng {st.get('network_id')} ({st.get('switch')})", flush=True)
            self.booting = None
        except Exception as e:
            self.booting = {**(self.booting or {}), "phase": "error", "error": str(e)}
            print(f"[agent] Dựng mạng lỗi: {e}", file=sys.stderr, flush=True)

    def start(self, req):
        """Dựng và chạy mạng từ file sơ đồ"""
        if self.net is not None:
            raise ValueError(f"Đang chạy mạng '{self.info['name']}'.")
        if another_runner_active():
            raise ValueError("Đang có mạng chạy bằng tay (runner.py ở dòng lệnh): gõ exit ở mininet> rồi "
                             "sudo systemctl restart netlab-agent.")

        requested = req.get("switch", "bridge")
        if requested not in ("auto", "bridge", "ovs", "onos"):
            raise ValueError("switch phải là auto, bridge, ovs hoặc onos")
        ctl = req.get("controller") or None
        if ctl is not None and not CONTROLLER_RE.match(ctl):
            raise ValueError("Địa chỉ controller không hợp lệ (dạng IP:PORT)")

        custom, topo_arg, network_id = self._source(req)
        topo, name, source = load_topo(custom, topo_arg)
        labels = take_labels(topo)
        roles = take_roles(topo)
        planned = requested
        if requested == "auto":
            planned = "onos" if any(topo.nodeInfo(n).get("sdn") for n in topo.switches()) else "bridge"
        switch_kind, sdn, fallback = open_sdn(topo, requested)
        net = build_net(topo, switch_kind, ctl)
        try:
            net.start()
            mn_adapter.fix_host32(net)
            offload_hosts(net, roles)
            bonds = mn_adapter.setup_bonds(net)
            lan_bonds = setup_lan_bonds(net)
            vlan_info = mn_adapter.setup_vlans(net, roles, self.exec)
            onos_info = setup_onos(net, sdn, labels) if sdn else None
            wait_stp(net, sdn=bool(sdn))
            wan = setup_sdwan(net, roles)
            fab, fab_info = setup_fabric(net, roles)
        except Exception:
            if sdn:
                _safe(sdn.purge)
            _safe(net.stop)
            from mininet.clean import cleanup

            _safe(cleanup)
            raise
        self.net = net
        for node, kind in roles["wans"].items():
            net.get(node).wan = kind
        self.host_routes = {}
        self.branches = {}
        self.sdn = sdn
        self.roles, self.wan, self.fabric = roles, wan, fab
        self.wan_bad = {}
        self.cut = set()
        self.wan_base = {(site, w): mn_adapter.tc_params(mn_adapter.wan_links(net, wan, site, w)[0])
                         for site, s in (wan or {"sites": {}})["sites"].items() for w in s["wans"]}
        self.executor = PlanExecutor(net, switch_kind, self.exec, self._topo, wan=wan, fabric_model=fab, sdn=sdn)
        self.info = {"name": name, "source": source, "switch": switch_kind, "architecture": planned,
                     "controller": "%s:%d" % onos.of_address(ctl) if sdn else ctl,
                     "network_id": network_id, "run_id": "%x" % int(time.time() * 1000)}
        if onos_info:
            self.info["onos"] = onos_info
        if fallback:
            self.info["fallback"] = fallback
        if wan:
            self.info["sdwan"] = {"hub": wan["hub"], "sites": {s: sorted(v["wans"]) for s, v in wan["sites"].items()}}
            if wan.get("internet"):
                self.info["sdwan"]["internet"] = wan["internet"]["node"]
        if fab_info:
            self.info["fabric"] = fab_info
        if bonds:
            self.info["lacp"] = bonds
        if lan_bonds:
            self.info["lan_bonds"] = lan_bonds
        if vlan_info["access"] or vlan_info["segments"]:
            self.info["vlans"] = vlan_info
        self._start_extras(net, roles, wan, labels)
        self.builder = StateBuilder(name, source, labels, roles, switch_kind, onos_info, wan, self.cut)
        self.stop_loop = start_state_loop(net, self.builder)
        self.ready = True
        return self.status(req)

    def _shaping_now(self, code, w):
        """Thông số đang đặt trên đường WAN w của site code: số khai báo gốc, hoặc số giả lập kèm impaired khi đường đang bị giả lập kém"""
        bad = self.wan_bad.get((code, w))
        if bad is not None:
            return {**bad, "impaired": True}
        return dict(self.wan_base.get((code, w)) or mn_adapter.tc_params(mn_adapter.wan_links(self.net, self.wan, code, w)[0]))

    def _wan_bw(self, code, w):
        """Băng thông (Mbps) khai báo của đường WAN w ở site code; None nếu không giới hạn"""
        return (self.wan_base.get((code, w)) or {}).get("bw")

    def _start_extras(self, net, roles, wan, labels=None):
        """Dựng các phần nền (DNS / DHCP, định tuyến động, dự phòng router, IPsec, QoS WAN, an ninh lớp 2...); lỗi thì ghi vào trạng thái agent"""
        try:
            engines, err = setup_switch_features(net, roles, self.exec)
            self.flows.reset(engines)
            err = err or (self.collector.start() if engines else None)
            self.info["netflow"] = {"collector": "%s:%d" % services.NETFLOW_ADDR, "exporters": len(engines), "error": err}
        except Exception as e:
            self.info["netflow"] = {"collector": None, "exporters": 0, "error": str(e)}
        try:
            svc, self.svc_procs = start_services(net, roles, wan)
            if svc:
                self.info["services"] = svc
        except Exception as e:
            self.info["services"] = {"running": [], "errors": [f"Không chạy được DNS / DHCP: {e}"]}
            print(f"[runner] Không chạy được DNS / DHCP: {e}", file=sys.stderr)
        kill_stale_ha()
        kill_stale_lab()
        self.lab = Lab(net, roles, wan, labels, sdn=self.sdn, run=self.exec)
        if self.executor:
            self.executor.on_routing = lambda: self.lab.refresh_routing(overlay=False) if self.lab else []
            self.executor.on_vrrp = lambda site, vips, restart=False, restore=None: self.lab.segment_vrrp(site, vips, restart, restore) if self.lab else None
        bird, sync = set(), False
        for name, step in (("routing", self.lab.start_routing), ("conntrack", self.lab.start_conntrackd)):
            try:
                got = step()
                bird, sync = (got, sync) if name == "routing" else (bird, got)
            except Exception as e:
                self.lab.info.setdefault(name, {}).setdefault("errors", []).append(str(e))
                print(f"[runner] {name}: {e}", file=sys.stderr)
        try:
            hinfo, self.ha_procs = start_ha(net, wan, skip_bird=bird, sync=sync)
            if hinfo:
                self.info["ha"] = hinfo
        except Exception as e:
            self.info["ha"] = {"sites": {}, "errors": [f"Không chạy được VRRP / OSPF: {e}"]}
            print(f"[runner] Không chạy được VRRP / OSPF: {e}", file=sys.stderr)
        hosts = end_hosts(net, roles)
        for name, step, args in (("apps", self.lab.start_apps, (hosts,)), ("logs", self.lab.start_shippers, ()),
                                 ("ipsec", self.lab.start_ipsec, ()), ("qos", self.lab.start_wanqos, (self._wan_bw,)),
                                 ("mgmt", self.lab.start_mgmt, ()), ("l2sec", self.lab.start_l2sec, (hosts,)),
                                 ("dot1x", self.lab.start_dot1x, ())):
            try:
                step(*args)
            except Exception as e:
                self.lab.info.setdefault(name, {}).setdefault("errors", []).append(str(e))
                print(f"[runner] {name}: {e}", file=sys.stderr)
        self.lab.start_l2sec_loop(lambda: end_hosts(self.net, self.roles) if self.net is not None else [])
        self.lab.start_guard_loop(lambda: end_hosts(self.net, self.roles) if self.net is not None else [])
        self.lab.start_vip_check()
        for name, part in self.lab.info.items():
            for e in (part or {}).get("errors") or ():
                print(f"[runner] {name}: {e}", file=sys.stderr)

    def stop(self, _req=None):
        """Dừng mạng và dọn flow, dịch vụ, trạng thái"""
        if self.net is None:
            return {"running": False}
        self.ready = False
        self.stop_loop.set()
        if self.lab:
            _safe(self.lab.stop)
            self.lab = None
        if self.sdn:
            _safe(self.sdn.purge)
        stop_services(self.svc_procs)
        self.svc_procs = []
        stop_services(self.ha_procs)
        self.ha_procs = []
        self.flows.reset({})
        try:
            self.net.stop()
        finally:
            self.net = None
            self.sdn = None
            self.info = None
            self.executor = None
            self.builder = None
            self.roles, self.wan, self.wan_base = {"routers": {}, "wans": {}, "fabric": {}, "internet": None}, None, {}
            self.fabric = None
            self.host_routes = {}
            self.branches = {}
            remove_state()
        return {"running": False}

    def pingall(self, _req):
        """Ping mọi cặp máy (bỏ router, gateway, VTEP)"""
        self._need_net()
        fab = self.roles.get("fabric") or {}
        hosts = [h for h in self.net.hosts if h.name not in fab and not is_gateway(h) and h.name != self.roles.get("internet")
                 and h.name not in (self.roles.get("wans") or {}) and h.name not in (self.roles.get("backups") or {})
                 and not mn_adapter.is_foreign(h)]
        loss, out = self._unlocked(lambda: mn_adapter.ping_all(hosts))
        return {"loss": loss, "output": out}

    def ping(self, req):
        """Ping giữa hai máy"""
        self._need_net()
        a, b = self._host(req.get("src")), self._host(req.get("dst"))
        loss, out = captured(lambda: self.net.ping([a, b], timeout="1"))
        return {"loss": loss, "output": out}

    def iperf(self, req):
        """Đo băng thông giữa hai máy bằng iperf"""
        self._need_net()
        a, b = self._host(req.get("src")), self._host(req.get("dst"))
        mbps = self._unlocked(lambda: mn_adapter.measure_bandwidth(a, b, 5))
        if mbps is None:
            raise ValueError(f"Không đo được băng thông {a.name} → {b.name}: không mở được kết nối TCP (tường lửa hoặc intent chặn, hay mất liên lạc)")
        return {"mbps": mbps, "output": f"iperf TCP {a.name} → {b.name}, 5 giây: {mbps} Mbit/s (đo ở máy nhận)"}

    def link(self, req):
        """Bật / tắt một liên kết, dựng lại tuyến khi bật lại"""
        self._need_net()
        a, b = req.get("a"), req.get("b")
        names = {n.name for n in self.net.hosts + self.net.switches}
        if a not in names or b not in names or not self.net.linksBetween(self.net.get(a), self.net.get(b)):
            raise ValueError(f"Không có liên kết {a} - {b}")
        state = "up" if req.get("up") else "down"
        ends = self._host_ends(a, b)
        if state == "down":
            for intf in ends:
                self._save_routes(intf)
        self.net.configLinkStatus(a, b, state)
        self.cut.discard((b, a))
        (self.cut.discard if state == "up" else self.cut.add)((a, b))
        out = {"a": a, "b": b, "up": state == "up"}
        host_errors = [e for intf in ends for e in self._restore_routes(intf)] if state == "up" else []
        routers = edge_names(self.roles, (a, b))
        if state == "up" and self.wan and routers:
            out["route_errors"] = mn_adapter.setup_routers(self.net, self.wan, only=routers)
            if self.lab:
                self.lab.demote_dia()
                self.lab.hand_over_steering()
            if self.executor:
                out["route_errors"] += self.executor.restore_rules()
        fab_nodes = [n for n in (a, b) if n in (self.roles.get("fabric") or {})]
        if state == "up" and self.fabric and fab_nodes:
            out["route_errors"] = mn_adapter.setup_fabric(self.net, self.fabric, only=fab_nodes, overlay=False)[0]
        if host_errors:
            out["route_errors"] = list(out.get("route_errors") or []) + host_errors
        return out

    def _host_ends(self, a, b):
        """Cổng của liên kết a - b nằm ở host thường (không phải router, fabric): kernel xóa tuyến của cổng khi tắt"""
        names = {h.name for h in self.net.hosts}
        hosts = names - set(edge_names(self.roles, names)) - set(self.roles.get("fabric") or {})
        return [i for ln in self.net.linksBetween(self.net.get(a), self.net.get(b)) for i in (ln.intf1, ln.intf2)
                if i.node.name in hosts]

    def _save_routes(self, intf):
        """Ghi lại tuyến của host đi ra cổng intf trước khi tắt (cổng đang tắt thì giữ bản đã ghi)"""
        if not intf.isUp():
            return
        code, text = mn_adapter.run_in(self.net, intf.node.name, ["ip", "-4", "route", "show"])
        if code == 0:
            self.host_routes.setdefault(intf.node.name, {})[intf.name] = routes_via(text, intf.name)

    def _restore_routes(self, intf):
        """Trả lại tuyến đã ghi lúc tắt cổng; không có bản ghi và host mất tuyến mặc định thì dùng defaultRoute của file topo"""
        h = intf.node
        saved = self.host_routes.get(h.name, {}).pop(intf.name, None)
        if not self.host_routes.get(h.name):
            self.host_routes.pop(h.name, None)
        cmds = [["ip", "route", "replace"] + r for r in saved or []]
        dr = str(h.params.get("defaultRoute") or "").split()
        if saved is None and dr:
            code, text = mn_adapter.run_in(self.net, h.name, ["ip", "-4", "route", "show", "default"])
            if code == 0 and not text:
                cmds.append(["ip", "route", "replace", "default"] + dr)
        errors = []
        for argv in cmds:
            code, text = mn_adapter.run_in(self.net, h.name, argv)
            if code != 0:
                errors.append(f"{h.name}: {' '.join(argv)}: {text or 'mã lỗi ' + str(code)}")
        return errors

    def sdn_view(self, _req):
        """Tab Controller của website: switch, liên kết"""
        net, sdn = self.net, self.sdn
        if net is None:
            raise ValueError(NO_NET)
        if sdn is None:
            raise ValueError(NO_SDN)
        switch_of = {onos.device_id(s.dpid): s.name for s in list(net.switches)
                     if mn_adapter.sdn_managed(s) and not mn_adapter.is_foreign(s)}
        return sdn.view(switch_of)

    def sdn_inventory(self, _req):
        """Thiết bị ONOS biết mà không có trong mạng đang chạy (switch chưa khai báo), kèm cổng nối với switch của mạng"""
        net, sdn = self.net, self.sdn
        if net is None:
            raise ValueError(NO_NET)
        if sdn is None:
            raise ValueError(NO_SDN)
        known, ports = {}, {}
        for s in list(net.switches):
            if getattr(s, "dpid", None):
                did = onos.device_id(s.dpid)
                known[did] = s.name
                ports[did] = {str(no): intf.name for intf, no in list(s.ports.items())}
        return {"time": time.time(), "known": len(known), "devices": sdn.inventory(known, ports)}

    def onboard_view(self, _req):
        """Tiếp nhận thiết bị (chỉ đọc, không lấy khóa): switch mới cắm vào mạng như switch cha (LLDP) hoặc ONOS thấy"""
        net = self.net
        if net is None:
            raise ValueError(NO_NET)
        ex = self.executor
        return {**onboard.view(net), "reserved": sorted({ip.split("/")[0] for ip in dict(ex.orig_ips).values() if ip}) if ex else []}

    def onboard_plug(self, req):
        """Mô phỏng cắm một switch mới chưa cấu hình (kèm vài máy phía sau) vào cổng trống của switch cha"""
        self._need_net()
        return onboard.plug(self.net, req, set(self.executor.dyn) if self.executor else ())

    def onboard_adopt(self, req):
        """Thiết bị đã được duyệt (hoặc khôi phục sau khi dựng lại mạng): đặt tên, nạp cấu hình, gán VLAN và IP cho máy phía sau, đưa vào sơ đồ"""
        self._need_net()
        out = onboard.adopt(self.net, req, self.sdn, self.builder.labels if self.builder else None, self.roles.setdefault("vlans", {}))
        if self.executor:
            for h in out["device"]["hosts"]:
                self.executor.orig_ips[h["name"]] = h["ip"]
        return out

    def onboard_check(self, req):
        """Thiết bị đang duyệt thử (không lấy khóa vì ping có thể lâu): từng máy phía sau ping gateway, đều tới được thì thiết bị thành đang hoạt động"""
        net = self.net
        if net is None:
            raise ValueError(NO_NET)
        return onboard.check(net, req.get("serial"), req.get("neighbor"))

    def onboard_quarantine(self, req):
        """Duyệt thử không đạt: gỡ cấu hình vừa nạp, đưa thiết bị về chờ duyệt trong VLAN cách ly"""
        self._need_net()
        self._forget_switch(req.get("serial"))
        out = onboard.quarantine(self.net, req.get("serial"), self.sdn, self.builder.labels if self.builder else None,
                                 self.roles.setdefault("vlans", {}))
        if self.executor:
            for name in out["gone"]:
                self.executor.orig_ips.pop(name, None)
        return out

    def _forget_switch(self, serial):
        """Switch tiếp nhận sắp gỡ: bỏ meter và luật lớp 2 đã cài cho cổng của nó"""
        sw = onboard.find(self.net, onboard.check_serial(serial))
        if self.lab is not None and sw is not None:
            self.lab.forget_switch(sw.name)

    def onboard_reject(self, req):
        """Từ chối thiết bị: tắt cổng phía switch cha"""
        self._need_net()
        return onboard.reject(self.net, req.get("serial"))

    def onboard_unplug(self, req):
        """Rút thiết bị khỏi mạng"""
        self._need_net()
        self._forget_switch(req.get("serial"))
        out = onboard.unplug(self.net, req.get("serial"), self.sdn, self.roles.setdefault("vlans", {}))
        if self.executor:
            for name in out["removed"]:
                self.executor.orig_ips.pop(name, None)
        return out

    def branch_view(self, _req):
        """Chi nhánh mở thêm khi mạng đang chạy (chỉ đọc, không lấy khóa): bố trí thiết bị, địa chỉ, MAC từng máy"""
        net = self.net
        if net is None:
            raise ValueError(NO_NET)
        return {"time": time.time(), "branches": {c: branch.describe(net, lay) for c, lay in list(self.branches.items())}}

    def branch_preview(self, req):
        """Xem trước chi nhánh mới (chỉ đọc, không lấy khóa): bố trí thiết bị, địa chỉ, số tuyến thêm trên router các site khác"""
        self._need_wan()
        model = self.wan
        spec = branch.check_spec(req.get("spec"))
        lay = branch.plan(self.net, model, spec, reserved=set(self.executor.dyn) if self.executor else ())
        hub = model["sites"][model["hub"]]
        isp_gw = (model.get("internet") or {}).get("gw") or {}
        return {"layout": lay, "routes": branch.route_summary(branch.preview_model(model, lay), spec["code"]),
                "shared": [w for w in router.PREFERENCE if w in lay["wans"] and w in hub["wans"]],
                "dia": [w for w in router.DIA_WANS if w in lay["wans"] and w in isp_gw],
                "sdn": self.sdn is not None, "dnsmasq": shutil.which("dnsmasq") is not None}

    def branch_add(self, req):
        """Mở chi nhánh khi mạng đang chạy, không dừng mạng (layout: dựng lại đúng bố trí đã lưu sau khi mạng dựng lại)"""
        self._need_wan()
        spec = branch.check_spec(req.get("spec"))
        code = spec["code"]
        saved = req.get("layout")
        if code in self.branches:
            if saved and set(branch.node_names(self.branches[code])) == set(branch.node_names(saved)):
                return {"changed": False, "branch": branch.describe(self.net, self.branches[code]), "steps": [], "warnings": []}
            raise ValueError(f"Chi nhánh {code} đã mở trong mạng đang chạy")
        lay = branch.plan(self.net, self.wan, spec, saved, set(self.executor.dyn) if self.executor else ())
        rname = lay["router"]["name"]
        branch.build(self.net, lay, self.wan, self.sdn)
        steps = [f"Dựng router {rname}, {len(lay['switches'])} switch, {len(lay['hosts'])} máy, "
                 f"{len(lay['wans'])} đường WAN ({', '.join(router.WAN_LABELS[w] for w in lay['wans'])})"]
        warnings, routed, devs = [], {}, []
        stp = {s["name"] for s in lay["switches"] if s["stp"]}
        if stp:
            net = self.net
            waited = self._unlocked(lambda: settle_stp(net, only=stp))
            if self.net is not net:
                raise ValueError(f"Mạng đã dừng trong lúc chờ STP của chi nhánh {code} hội tụ")
            if waited is None:
                branch.teardown(self.net, lay)
                raise ValueError(f"STP của chi nhánh {code} chưa hội tụ sau {mn_adapter.STP_TIMEOUT} giây, đã gỡ phần vừa dựng")
            steps.append(f"STP hội tụ trên {len(stp)} switch sau {waited} giây")
        try:
            self.roles["routers"][rname] = {"site": code, "hub": False}
            if lay["dhcp"]:
                self.roles.setdefault("dhcp", {})[rname] = "local"
            self.wan["sites"][code] = mn_adapter.wan_site(self.net, self.roles, rname)
            devs = branch.sdn_devices(self.net, lay, self.sdn)
            if devs:
                self.sdn.prepare(devs)
                steps.append(f"ONOS: {len(devs)} switch đã nối controller, flow nền đã cài")
                try:
                    self.sdn.set_names(*branch.onos_names(self.net, lay))
                except ValueError as e:
                    warnings.append(f"ONOS: {e}")
            errors = mn_adapter.setup_routers(self.net, self.wan, only=[rname])
            if errors:
                raise ValueError(f"Không cấu hình được router {rname}: " + "; ".join(errors[:3]))
            steps.append(f"{rname}: định tuyến SD-WAN tới {len(self.wan['sites']) - 1} site, Internet trực tiếp, uRPF, CoPP, DSCP")
            for name, cmds in sorted(router.routes_to(self.wan, code).items()):
                node = self.net.get(name)
                for argv in cmds:
                    e = mn_adapter._run_in(node, argv)
                    if e:
                        raise ValueError(e)
                    routed.setdefault(name, []).append(argv)
            steps.append(f"Thêm {sum(len(v) for v in routed.values())} tuyến tới {lay['lan']} trên {len(routed)} router "
                         f"({', '.join(sorted(routed))}), không đổi tuyến cũ")
        except Exception:
            self._branch_unroute(routed)
            self.wan["sites"].pop(code, None)
            self.roles["routers"].pop(rname, None)
            (self.roles.get("dhcp") or {}).pop(rname, None)
            if devs:
                _safe(lambda: self.sdn.purge(devs))
            branch.teardown(self.net, lay)
            for d in devs:
                _safe(lambda d=d: self.sdn.run(["onos", "DELETE", f"/devices/{d}"]))
            raise
        site = self.wan["sites"][code]
        self.wan_base.update({(code, w): mn_adapter.tc_params(mn_adapter.wan_links(self.net, self.wan, code, w)[0])
                              for w in site["wans"]})
        if (self.info or {}).get("sdwan"):
            self.info["sdwan"]["sites"][code] = sorted(site["wans"])
        if self.builder:
            self.builder.labels.update(branch.labels(lay))
        if self.executor:
            for h in lay["hosts"]:
                self.executor.orig_ips.setdefault(h["name"], h["ip"])
        branch.reveal(self.net, lay)
        warnings += self._branch_netflow([s["name"] for s in lay["switches"]], steps)
        warnings += self._branch_dhcp(rname, code, steps)
        warnings += self._refresh_dns(steps)
        warnings += self._branch_lab(steps)
        self.branches[code] = branch.describe(self.net, lay)
        return {"changed": True, "branch": self.branches[code], "steps": steps, "warnings": warnings}

    def _branch_lab(self, steps, gone=()):
        """Cập nhật định tuyến động (BIRD) và mã hóa overlay sau khi mở / đóng chi nhánh -> cảnh báo"""
        if not self.lab:
            return []
        try:
            warnings = self.lab.refresh_routing(gone=gone)
        except Exception as e:
            return [f"Định tuyến động / IPsec: {e}"]
        r = self.lab.info.get("routing") or {}
        if r.get("nodes"):
            steps.append(f"BIRD: cập nhật cấu hình trên {len(r['nodes'])} nút (BFD, eBGP)")
        sec = self.lab.info.get("ipsec") or {}
        if sec.get("pairs"):
            steps.append(f"IPsec: {sec.get('encrypted', 0)}/{sec['pairs']} cặp đường hầm mã hóa")
        return warnings

    def branch_remove(self, req):
        """Đóng chi nhánh đã mở lúc chạy: gỡ tuyến tới chi nhánh trên router các site khác, DHCP, flow ONOS, rồi gỡ thiết bị"""
        self._need_wan()
        code = req.get("code")
        lay = self.branches.get(code) if isinstance(code, str) else None
        if lay is None:
            if isinstance(code, str) and code in self.wan["sites"]:
                raise ValueError(f"Chi nhánh {code} khai báo trong file sơ đồ, không đóng được từ hệ thống")
            raise ValueError(f"Mạng đang chạy không có chi nhánh {code} mở thêm")
        others = branch.foreign_peers(self.net, lay)
        if others:
            raise ValueError(f"Còn thiết bị nối vào chi nhánh {code}: {', '.join(others[:5])} — gỡ các thiết bị này trước")
        rname = lay["router"]["name"]
        for name in branch.node_names(lay):
            if name in self.net:
                self.net.get(name).building = True
        steps, warnings = [], []
        routes = router.routes_to(self.wan, code) if code in self.wan["sites"] else {}
        warnings += self._branch_unroute(routes)
        steps.append(f"Gỡ {sum(len(v) for v in routes.values())} tuyến tới {lay['lan']} trên {len(routes)} router")
        for proc in [p for p in self.svc_procs if getattr(p, "netlab_node", None) == rname]:
            stop_services([proc])
            self.svc_procs.remove(proc)
        svc = (self.info or {}).get("services")
        if svc:
            svc["running"] = [x for x in svc.get("running") or () if x.get("node") != rname]
            (svc.get("dhcp") or {}).pop(code, None)
        devs = branch.sdn_devices(self.net, lay, self.sdn)
        if devs:
            try:
                self.sdn.purge(devs)
            except ValueError as e:
                warnings.append(f"ONOS: {e}")
        self.wan["sites"].pop(code, None)
        warnings += self._branch_lab(steps, gone=[rname])
        self.roles["routers"].pop(rname, None)
        (self.roles.get("dhcp") or {}).pop(rname, None)
        for w in router.WAN_TYPES:
            self.wan_base.pop((code, w), None)
            self.wan_bad.pop((code, w), None)
        if (self.info or {}).get("sdwan"):
            self.info["sdwan"]["sites"].pop(code, None)
        names = [s["name"] for s in lay["switches"]]
        self.flows.drop(names)
        nf = (self.info or {}).get("netflow")
        if nf and nf.get("exporters"):
            nf["exporters"] = len(self.flows.engines)
        branch.teardown(self.net, lay)
        for d in devs:
            code_, out = self.sdn.run(["onos", "DELETE", f"/devices/{d}"])
            if code_ and not out.startswith("HTTP 404"):
                warnings.append(f"ONOS: không xóa được {d}: {out}")
        steps.append(f"Gỡ router {rname}, {len(names)} switch, {len(lay['hosts'])} máy")
        if self.executor:
            for h in lay["hosts"]:
                self.executor.orig_ips.pop(h["name"], None)
        if self.builder:
            for name in branch.node_names(lay):
                self.builder.labels.pop(name, None)
        del self.branches[code]
        warnings += self._refresh_dns(steps)
        return {"removed": branch.node_names(lay), "steps": steps, "warnings": warnings}

    def _unlocked(self, fn):
        """Chạy fn (chờ lâu, như STP của chi nhánh mới hội tụ) khi tạm nhả khóa của agent để lệnh khác không phải chờ"""
        held = self.lock.locked()
        if held:
            self.lock.release()
        try:
            return fn()
        finally:
            if held:
                self.lock.acquire()

    def _branch_unroute(self, routes):
        """Gỡ các tuyến tới chi nhánh (routes = {router: [lệnh ip route replace]}) -> lỗi (tuyến không còn thì bỏ qua)"""
        errors = []
        for name, cmds in routes.items():
            if name not in self.net:
                continue
            node = self.net.get(name)
            for argv in cmds:
                e = mn_adapter._run_in(node, router.unroute_argv(argv))
                if e and not any(x in e for x in ("No such process", "No such file or directory", "Cannot find device")):
                    errors.append(e)
        return errors

    def _branch_netflow(self, names, steps):
        """IGMP Snooping + NetFlow v5 trên switch của chi nhánh vừa mở (nếu mạng đang xuất NetFlow) -> cảnh báo"""
        nf = (self.info or {}).get("netflow") or {}
        if not nf.get("exporters") or nf.get("error"):
            return []
        argv, engines = services.switch_argv(names, start=self.flows.next_engine())
        if not engines:
            return [f"Hết engine_id NetFlow ({services.MAX_ENGINES}), switch chi nhánh không xuất NetFlow"]
        code, out = self.exec(argv)
        if code != 0:
            return [f"Không bật được IGMP Snooping / NetFlow cho switch chi nhánh: {out or 'mã lỗi ' + str(code)}"]
        self.flows.extend(engines)
        nf["exporters"] = len(self.flows.engines)
        steps.append(f"IGMP Snooping + NetFlow v5 trên {len(engines)} switch")
        return []

    def _launch(self, node, conf):
        """Chạy một dnsmasq trong namespace của nút -> (tiến trình, lỗi)"""
        proc = self.net.get(node).popen(services.daemon_argv(conf), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        time.sleep(0.5)
        if proc.poll() is not None:
            err = (proc.stderr.read() or b"").decode(errors="replace").strip()
            return None, err or f"mã lỗi {proc.returncode}"
        proc.netlab_node, proc.netlab_conf = node, conf
        return proc, None

    def _branch_dhcp(self, rname, code, steps):
        """DHCP tại chỗ của chi nhánh vừa mở (dnsmasq trên router chi nhánh) -> cảnh báo"""
        if rname not in (self.roles.get("dhcp") or {}):
            return []
        if shutil.which("dnsmasq") is None:
            return [services.NO_DNSMASQ]
        svc = self.roles.get("services") or {}
        p = services.plan(end_hosts(self.net, self.roles), self.wan, svc, self.roles["dhcp"])
        inst = p["instances"].get(rname)
        if inst is None:
            return [f"{rname}: không lập được cấu hình DHCP"] + list(p["errors"][:2])
        proc, err = self._launch(rname, inst["conf"])
        if proc is None:
            return [f"{rname}: dnsmasq dừng ngay khi chạy: {err}"]
        self.svc_procs.append(proc)
        info = (self.info or {}).get("services") or {"running": [], "errors": [], "dhcp": {}}
        if self.info is not None:
            self.info["services"] = info
        info.setdefault("running", []).append({"node": rname, "role": inst["role"]})
        info.setdefault("dhcp", {})[code] = p["dhcp"].get(code)
        steps.append(f"DHCP tại chỗ trên {rname}")
        return []

    def _refresh_dns(self, steps):
        """Chạy lại DNS / DHCP nội bộ và relay DHCP khi máy hoặc LAN của intent ở trụ sở thay đổi -> cảnh báo"""
        svc = self.roles.get("services") or {}
        if not svc or not self.svc_procs:
            return []
        p = services.plan(end_hosts(self.net, self.roles), self.wan, svc, self.roles.get("dhcp") or {},
                          self.executor.core_scopes() if self.executor else ())
        warnings, done = [], []
        for proc in list(self.svc_procs):
            node = getattr(proc, "netlab_node", None)
            inst = p["instances"].get(node)
            if not node or inst is None or inst["role"] not in ("dns", "dns+dhcp", "relay") or inst["conf"] == proc.netlab_conf:
                continue
            old = proc.netlab_conf
            stop_services([proc])
            self.svc_procs.remove(proc)
            new, err = self._launch(node, inst["conf"])
            if new is None:
                back, _ = self._launch(node, old)
                if back is not None:
                    self.svc_procs.append(back)
                    warnings.append(f"{node}: không nạp được cấu hình DNS / DHCP mới ({err}), giữ cấu hình cũ")
                else:
                    warnings.append(f"{node}: DNS / DHCP nội bộ dừng: {err}")
                continue
            self.svc_procs.append(new)
            done.append(node)
        if done:
            steps.append(f"Nạp lại DNS / DHCP nội bộ trên {', '.join(done)}")
        return warnings

    def flow_dump(self, _req):
        """GS04 (chỉ đọc): MỌI flow trên các switch OVS của mạng đang chạy"""
        net = self.net
        if net is None:
            raise ValueError(NO_NET)
        switches = [s.name for s in list(net.switches) if not mn_adapter.is_foreign(s)][:120]
        flows = []
        for sw in switches:
            code, out = self.exec(["ovs-ofctl", "-O", "OpenFlow13", "dump-flows", sw])
            if code != 0:
                code, out = self.exec(["ovs-ofctl", "dump-flows", sw])
            if code != 0:
                continue
            for line in out.splitlines():
                head, sep, actions = line.strip().partition(" actions=")
                if not sep or not head.startswith("cookie="):
                    continue
                parts = [f for f in re.split(r"[,\s]+", head) if f]
                fields = dict(f.partition("=")[::2] for f in parts)
                flows.append({"switch": sw, "cookie": fields.get("cookie", "0x0"), "table": fields.get("table", "0"),
                              "priority": int(fields.get("priority", "32768") or 32768),
                              "n_packets": int(fields.get("n_packets", "0") or 0),
                              "match": ",".join(f for f in parts if f.partition("=")[0] not in OFCTL_META),
                              "actions": actions.strip()})
        code, out = self.exec(["ovs-vsctl", "--format=json", "--columns=name,tag,trunks", "list", "Port"])
        far = [mn_adapter._peer_intf(i) for h in list(net.hosts) if self._node_kind(h)[0] == "host" for i in h.intfList()]
        edges = {p.name for p in far if p is not None}
        held = onboard.held_ports(net)
        ports = []
        if code == 0:
            try:
                data = json.loads(out or "{}")
                for row in data.get("data", []):
                    name = row[0]
                    tag = row[1] if isinstance(row[1], int) else None
                    trunks = row[2][1] if isinstance(row[2], list) and row[2] and row[2][0] == "set" else []
                    ports.append({"port": name, "tag": tag, "trunks": trunks if isinstance(trunks, list) else [], "host": name in edges,
                                  "held": name in held and tag == onboard.QUARANTINE_VLAN})
            except (ValueError, IndexError, TypeError):
                ports = []
        return {"switches": switches, "flows": flows, "ports": ports}

    def switch_stats(self, _req):
        """Hạ tầng › Thiết bị (chỉ đọc): số flow OpenFlow (ovs-ofctl dump-aggregate), byte nhận / gửi cộng dồn và cổng đang lên của từng switch"""
        net = self.net
        if net is None:
            raise ValueError(NO_NET)
        out = {}
        for s in [s for s in list(net.switches) if not mn_adapter.is_foreign(s)][:120]:
            row = {"flows": None, "rx_bytes": 0, "tx_bytes": 0, "ports": 0, "ports_up": 0}
            for intf in _safe(s.intfList, []) or []:
                if intf.name == "lo":
                    continue
                cur = read_iface(intf.name)
                if cur is None:
                    continue
                row["ports"] += 1
                row["ports_up"] += cur[2] in ("up", "unknown")
                row["rx_bytes"] += cur[0]
                row["tx_bytes"] += cur[1]
            code, text = self.exec(["ovs-ofctl", "-O", "OpenFlow13", "dump-aggregate", s.name])
            if code != 0:
                code, text = self.exec(["ovs-ofctl", "dump-aggregate", s.name])
            m = re.search(r"flow_count=(\d+)", text or "") if code == 0 else None
            if m:
                row["flows"] = int(m.group(1))
            out[s.name] = row
        return {"switches": out, "time": time.time()}

    def dia_check(self, req):
        """Ra Internet trực tiếp (DIA, chỉ đọc): với mỗi site"""
        self._need_wan()
        if not self.wan.get("internet"):
            raise ValueError("Mạng đang chạy không có nút Internet (addHost(..., internet=True) trong file topo).")
        count = req.get("count", 3)
        if type(count) is not int or not 1 <= count <= 10:
            raise ValueError("count phải từ 1 đến 10")
        t0 = time.time()
        results = mn_adapter.dia_check(self.net, self.wan, count)
        return {"node": self.wan["internet"]["node"], "target": router.DIA_TARGET, "results": results,
                "duration_ms": round((time.time() - t0) * 1000)}

    def ha_status(self, _req):
        """Trạng thái cặp router biên: router nào đang giữ gateway ảo (VRRP), láng giềng và tuyến OSPF"""
        self._need_net()
        out = []
        for code, s in sorted(((self.wan or {}).get("sites") or {}).items()):
            if not s.get("ha"):
                continue
            rows = []
            for name, view in ha.views(s):
                code_, text = mn_adapter.run_in(self.net, name, ["ip", "-4", "-o", "addr", "show", "dev", view["lan_dev"]])
                holds = code_ == 0 and f" {s['vip']}/" in f" {text}"
                row = {"router": name, "role": "master" if name == s["router"] else "backup", "holds_vip": holds,
                       "priority": s["ha"]["priority"] if name == s["router"] else s["ha"]["backup_priority"]}
                if shutil.which("birdc"):
                    out_, err, rc = self.net.get(name).pexec(ha.birdc_argv(name, "show", "ospf", "neighbors"))
                    row["ospf"] = (out_ if rc == 0 else err or out_).strip()[-1500:]
                if self.lab:
                    row["sessions"] = self.lab.conntrack_stats(name)
                    row["events"] = [{"time": t, "state": st} for t, st in ha.read_events(name, limit=10)]
                rows.append(row)
            out.append({"site": code, "vip": s.get("vip"), "routers": rows,
                        "active": next((r["router"] for r in rows if r["holds_vip"]), None)})
        for code, s in sorted(((self.wan or {}).get("sites") or {}).items()):
            group = l3core.cores_of(s)
            if not group:
                continue
            rows, first = [], None
            for c in group:
                if c["name"] not in self.net:
                    continue
                svi = l3core.svis(c, s["l3"]["segments"], s["l3"]["vip"])[0]
                first = first or svi
                code_, text = mn_adapter.run_in(self.net, c["name"], ["ip", "-4", "-o", "addr", "show", "dev", svi["dev"]])
                row = {"router": c["name"], "switch": c["switch"], "role": "master" if l3core.is_master(s, c["name"]) else "backup",
                       "holds_vip": code_ == 0 and f" {svi['vip']}/" in f" {text}", "priority": c["priority"]}
                if shutil.which("birdc"):
                    out_, err, rc = self.net.get(c["name"]).pexec(ha.birdc_argv(c["name"], "show", "ospf", "neighbors"))
                    row["ospf"] = (out_ if rc == 0 else err or out_).strip()[-1500:]
                rows.append(row)
            out.append({"site": f"{code} L3", "code": code, "kind": "l3core", "vip": first and first["vip"],
                        "vlans": len(s["l3"]["segments"]), "routers": rows,
                        "active": next((r["router"] for r in rows if r["holds_vip"]), None)})
        return {"sites": out, "info": (self.info or {}).get("ha")}

    def _node_kind(self, h):
        """host / router (router biên SD-WAN, gateway liên VLAN, spine / VTEP của fabric, nút Internet) + nhãn."""
        roles = self.roles or {}
        if h.name in (roles.get("routers") or {}):
            return "router", f"router biên {roles['routers'][h.name].get('site', '')}".strip()
        if is_gateway(h):
            return "router", "gateway liên VLAN"
        if h.name in (roles.get("fabric") or {}):
            return "router", f"{roles['fabric'][h.name].get('role', 'fabric')} VXLAN Fabric"
        if h.name == roles.get("internet"):
            return "router", "Internet mô phỏng"
        if h.name in (roles.get("wans") or {}):
            return "router", f"router nhà mạng {router.WAN_LABELS.get(roles['wans'][h.name], '')}".strip()
        if h.name in (roles.get("backups") or {}):
            return "router", f"router dự phòng {roles['backups'][h.name].get('site', '')}".strip()
        if h.name in (roles.get("cores") or {}):
            return "router", f"định tuyến lớp 3 của switch lõi {roles['cores'][h.name]['switch']}"
        return "host", None

    def config_dump(self, req):
        """Sao lưu cấu hình (chỉ đọc, không lấy khóa): cấu hình chạy thật đã chuẩn hóa của mọi switch OVS; stable: từ chối khi mạng đang dựng / dừng"""
        net, run_id, stable = self.net, (self.info or {}).get("run_id"), bool(req.get("stable"))
        if net is None:
            raise ValueError(NO_NET)
        if stable and not self.ready:
            raise ValueError(SETTLING)
        t0 = time.time()
        want = {str(d) for d in (req.get("devices") or [])[:50]}
        switches = [s.name for s in list(net.switches) if (not want or s.name in want) and not mn_adapter.is_foreign(s)][:200]
        devices = [{"name": n, "kind": "switch", "config": text}
                   for n, text in (inventory.switch_configs(switches, self.exec).items() if switches else [])]
        for h in [h for h in list(net.hosts) if (not want or h.name in want) and not mn_adapter.is_foreign(h)][:300]:
            kind, label = self._node_kind(h)
            if kind == "host" and req.get("hosts") is False:
                continue
            out, _, _ = _safe(lambda: h.pexec(["sh", "-c", inventory.NODE_CONFIG]), ("", "", 1))
            devices.append({"name": h.name, "kind": kind, "label": label, "config": inventory.render_node(h.name, kind, label, out)})
        if stable and (not self.ready or self.net is not net or (self.info or {}).get("run_id") != run_id):
            raise ValueError(SETTLING)
        return {"time": time.time(), "run_id": run_id, "devices": devices, "duration_ms": round((time.time() - t0) * 1000)}

    def addr_dump(self, _req):
        """IPAM / thiết bị đầu cuối (chỉ đọc, không lấy khóa): cổng, MAC, IPv4"""
        net = self.net
        if net is None:
            raise ValueError(NO_NET)
        t0 = time.time()
        nodes = []
        for h in [h for h in list(net.hosts) if not mn_adapter.is_foreign(h)][:300]:
            kind, label = self._node_kind(h)
            out, _, _ = _safe(lambda: h.pexec(["sh", "-c", inventory.NODE_ADDR]), ("", "", 1))
            nodes.append({"name": h.name, "kind": kind, "label": label, **inventory.node_addresses(out)})
        switches = [s.name for s in list(net.switches) if not mn_adapter.is_foreign(s)][:200]
        fdb, switch_macs = inventory.fdb_tables(switches, self.exec)
        fdb = mn_adapter.live_fdb(fdb)
        links = [[l.intf1.name, l.intf1.node.name, l.intf2.name, l.intf2.node.name] for l in list(net.links)
                 if not mn_adapter.is_foreign(l.intf1.node) and not mn_adapter.is_foreign(l.intf2.node)][:2000]
        return {"time": time.time(), "nodes": nodes, "fdb": fdb, "switch_macs": switch_macs, "links": links,
                "switches": switches, "duration_ms": round((time.time() - t0) * 1000)}

    def fw_counters(self, req):
        """Bộ đếm tường lửa vùng của một router biên (chỉ đọc, không lấy khóa): iptables-save -c gom theo chính sách"""
        net = self.net
        if net is None:
            raise ValueError(NO_NET)
        name = req.get("device")
        known = (set((self.roles or {}).get("routers", {})) | set((self.roles or {}).get("backups") or {})
                 | set((self.roles or {}).get("cores") or {}))
        if not isinstance(name, str) or name not in known or name not in net:
            raise ValueError(f"Không có router biên '{name}'")
        out, err, code = net.get(name).pexec(["iptables-save", "-c", "-t", "filter"])
        if code != 0:
            raise ValueError(f"{name}: không đọc được bộ đếm iptables: {(err or out).strip() or 'mã lỗi ' + str(code)}")
        return {"device": name, "time": time.time(), **firewall.parse_counters(out)}

    def netflow(self, req):
        """Giám sát › Luồng lưu lượng: luồng NetFlow v5 các switch gửi về bộ thu trong agent (chỉ đọc, không lấy khóa)"""
        if self.net is None:
            raise ValueError(NO_NET)
        limit = req.get("limit", 50)
        if type(limit) is not int or not 1 <= limit <= 500:
            raise ValueError("limit phải từ 1 đến 500")
        nf = (self.info or {}).get("netflow") or {}
        return {"time": time.time(), "collector": nf.get("collector"), "error": nf.get("error") or self.collector.error,
                **self.flows.summary(limit)}

    def _dns_of(self, h, svc):
        """DNS mà máy h dùng (máy vùng khách, DMZ: DNS công cộng); None nếu mạng không có máy chủ DNS"""
        ips = [d["ip"] for d in svc.get("dns") or ()]
        return next(iter(services.resolvers(self.wan, h.IP(), ips)), None) if ips else None

    def _lab_probe(self, kind, req, dns):
        """Lệnh thử dịch vụ ứng dụng (web, mail, NTP, Syslog, cổng TCP) -> (argv, biến môi trường, thẻ nhật ký)"""
        if not self.lab:
            raise ValueError("Mạng đang chạy chưa có máy chủ ứng dụng")
        base = [sys.executable, "-I", str(PROBE)]
        if kind == "tcp":
            try:
                ip, port = str(ipaddress.IPv4Address(str(req.get("server") or ""))), int(req.get("port") or 0)
            except ValueError:
                raise ValueError("Cần địa chỉ IPv4 và cổng của máy đích") from None
            if not 0 < port < 65536:
                raise ValueError("Cổng TCP phải từ 1 đến 65535")
            return base + ["tcp", ip, str(port)], None, None
        if kind == "ntp":
            ip = req.get("server") or (self.lab.server_for("ntp") or {}).get("ip")
            try:
                ip = str(ipaddress.IPv4Address(str(ip or "")))
            except ValueError:
                raise ValueError("Mạng đang chạy không có máy chủ NTP (host bí danh ad)") from None
            return base + ["ntp", ip], None, None
        if kind == "syslog":
            if not self.lab.syslog:
                raise ValueError("Mạng đang chạy không có máy chủ Syslog (host bí danh syslog)")
            tag = f"probe-{secrets.token_hex(4)}"
            return base + ["syslog", self.lab.syslog["ip"], tag], None, tag
        if not dns:
            raise ValueError("Mạng đang chạy không có máy chủ DNS để phân giải tên máy chủ")
        ca = pki.paths("ca")["cert"]
        if kind == "web":
            name = str(req.get("name") or (self.lab.server_for("web") or {}).get("name") or "").strip()
            if not services.FQDN_RE.match(name):
                raise ValueError("Tên máy chủ web không hợp lệ")
            return base + ["web", dns, name, ca], None, None
        spec = self.lab.server_for("mail")
        user, password = self.lab.mail_login()
        if not spec or not user:
            raise ValueError("Mạng đang chạy không có máy chủ mail (host bí danh mail)")
        return base + ["mail", dns, spec["name"], ca, user, services.DOMAIN], {"NETLAB_PROBE_PASS": password}, None

    def svc_check(self, req):
        """Giám sát › Kiểm tra kết nối: thử DNS, DHCP (xin IP thử, không nhận cấp), web HTTPS, mail, NTP, Syslog, cổng TCP từ một host"""
        self._need_net()
        h = self._host(req.get("src"))
        kind = req.get("kind")
        svc = (self.info or {}).get("services") or {}
        env, tag = None, None
        if kind in ("web", "mail", "ntp", "syslog", "tcp"):
            argv, env, tag = self._lab_probe(kind, req, self._dns_of(h, svc))
        elif kind == "dns":
            name = str(req.get("name") or "").strip()
            if not services.FQDN_RE.match(name):
                raise ValueError("Tên miền không hợp lệ")
            server = req.get("server") or self._dns_of(h, svc)
            if not server:
                raise ValueError("Mạng đang chạy không có máy chủ DNS (file topo chưa khai báo services=\"dns\")")
            try:
                server = str(ipaddress.IPv4Address(str(server)))
            except ValueError:
                raise ValueError("Địa chỉ máy chủ DNS không hợp lệ") from None
            argv = [sys.executable, "-I", str(PROBE), "dns", server, name]
        elif kind == "dhcp":
            intf = _safe(h.defaultIntf)
            if intf is None:
                raise ValueError(f"{h.name} không có cổng mạng")
            argv = [sys.executable, "-I", str(PROBE), "dhcp", intf.name, intf.MAC()]
        else:
            raise ValueError(f"Loại phép thử phải là một trong: {', '.join(SVC_KINDS)}")
        out, err, _ = h.pexec(argv, env={**os.environ, **env}) if env else h.pexec(argv)
        try:
            res = json.loads((out or "").strip().splitlines()[-1])
        except (ValueError, IndexError):
            raise ValueError(f"Không chạy được phép thử trên {h.name}: {(err or out or '').strip()[:300]}") from None
        if tag and not res.get("error"):
            res["delivered"] = False
            for _ in range(6):
                time.sleep(0.5)
                rows = self.lab.syslog_view(limit=5, query=tag)["rows"]
                if rows:
                    res.update(delivered=True, stored=rows[0])
                    break
        return {"kind": kind, "src": h.name, **res}

    def _need_lab(self):
        """Mạng đang chạy có phần mở rộng (định tuyến động, dịch vụ, an ninh) -> Lab"""
        self._need_net()
        if not self.lab:
            raise ValueError("Mạng đang chạy chưa có phần mở rộng (cần khởi động lại netlab-agent)")
        return self.lab

    def lab_view(self, _req):
        """Tóm tắt các phần mở rộng: định tuyến động, đồng bộ phiên, dịch vụ, nhật ký, IPsec, QoS WAN, quản trị, an ninh lớp 2, 802.1X"""
        lab = self._need_lab()
        out = lab.summary()
        out["servers"] = lab.servers_view()
        return out

    def routing_view(self, _req):
        """BFD / BGP / OSPF của từng nút chạy BIRD"""
        return self._need_lab().routing_view()

    def ipsec_view(self, _req):
        """Mã hóa overlay: chứng thư, SA, bộ đếm gói từng cặp đường hầm"""
        return self._need_lab().ipsec_view()

    def _overlay(self):
        """Bộ điều khiển IPsec của mạng đang chạy"""
        lab = self._need_lab()
        if not lab.overlay:
            raise ValueError("Mạng đang chạy chưa mã hóa overlay (xem lỗi IPsec ở trạng thái agent)")
        return lab.overlay

    def ipsec_revoke(self, req):
        """Thu hồi chứng thư của một router: gỡ SA của router đó, đường hầm tới nó bị chặn đến khi khôi phục"""
        ov, name = self._overlay(), str(req.get("router") or "")
        n = ov.revoke(name)
        v = ov.view()
        return {**v, "router": name, "encrypted": n,
                "blocked": [f"{p['a']}↔{p['b']} ({p['wan']})" for p in v["pairs"] if name in (p.get("blocked_by") or ())]}

    def ipsec_restore(self, req):
        """Khôi phục chứng thư đã thu hồi: cấp lại và cài SA mới"""
        ov, name = self._overlay(), str(req.get("router") or "")
        n = ov.restore(name)
        v = ov.view()
        return {**v, "router": name, "encrypted": n,
                "restored": [f"{p['a']}↔{p['b']} ({p['wan']})" for p in v["pairs"] if name in (p["a"], p["b"]) and p["encrypted"]]}

    def ipsec_rekey(self, _req):
        """Đổi khóa ngay mọi cặp đường hầm"""
        ov = self._overlay()
        return {"rekeyed": ov.rekey(force=True), **ov.view()}

    def syslog_tail(self, req):
        """Nhật ký tập trung: lọc theo chữ, nguồn, mức nghiêm trọng"""
        lab = self._need_lab()
        try:
            limit = max(1, min(int(req.get("limit") or 200), 1000))
            sev = None if req.get("min_sev") in (None, "") else int(req.get("min_sev"))
        except (TypeError, ValueError):
            raise ValueError("Số dòng / mức nghiêm trọng không hợp lệ") from None
        q = req.get("query")
        return lab.syslog_view(limit=limit, query=str(q)[:100] if q else None, src=req.get("src") or None, min_sev=sev)

    def l2sec_view(self, _req):
        """Bảng gắn kết DHCP Snooping / DAI / IP Source Guard và số gói bị chặn"""
        return self._need_lab().l2sec_view(end_hosts(self.net, self.roles))

    def l2sec_test(self, req):
        """Gửi gói giả mạo từ một máy (arp / ip / dhcp) và xem switch có chặn không"""
        lab = self._need_lab()
        return lab.l2sec_test(self._host(req.get("host")).name, req.get("kind"), end_hosts(self.net, self.roles))

    def l2guard_view(self, _req):
        """Trạng thái BPDU Guard / Storm Control / cách ly VLAN khách (nhẹ, cho vòng cảnh báo của backend)"""
        return self._need_lab().guard_view()

    def l2guard_reopen(self, req):
        """Mở lại cổng access mà BPDU Guard đã khóa"""
        return self._need_lab().reopen_port(str(req.get("port") or ""))

    def dot1x_view(self, _req):
        """Trạng thái xác thực 802.1X từng cổng"""
        return self._need_lab().dot1x_view()

    def dot1x_action(self, req):
        """Đăng xuất / đăng nhập lại 802.1X trên một máy"""
        return self._need_lab().dot1x_action(str(req.get("host") or ""), req.get("action"))

    def snmp_poll(self, req):
        """Máy quản trị hỏi SNMPv3 một router biên"""
        lab = self._need_lab()
        src = req.get("src")
        return lab.snmp_poll(str(req.get("router") or ""), self._host(src).name if src else None)

    def ssh_check(self, req):
        """Thử SSH vào router biên từ một máy"""
        return self._need_lab().ssh_check(str(req.get("router") or ""), self._host(req.get("src")).name)

    def qos_view(self, _req):
        """Hàng đợi ưu tiên trên đường hầm WAN"""
        return self._need_lab().qos_view()

    def _topo(self):
        """Host -> ip, switch, cổng phía switch, vùng / VLAN của router chính và router dự phòng (cùng dạng backend đọc từ /api/live)."""
        return topo_from_live(StateBuilder("", "", roles=self.roles, wan=self.wan, cut=self.cut).build(self.net))

    def apply_plan(self, req):
        """Đưa mạng về đúng kế hoạch intent backend gửi, chỉ đổi phần chênh lệch"""
        self._need_net()
        result = self.executor.apply(req.get("plan"))
        if self.lab is not None:
            try:
                self.lab.resync_l2sec(end_hosts(self.net, self.roles))
            except Exception as e:
                self.lab.info.setdefault("l2sec", {}).setdefault("errors", []).append(f"Cài lại luật lớp 2 sau khi áp dụng intent lỗi: {e}")
        steps = []
        try:
            result["reset_errors"] += self._refresh_dns(steps)
        except Exception as e:
            result["reset_errors"].append(f"Nạp lại DNS / DHCP sau khi áp dụng intent lỗi: {e}")
        result["changes"] += [f"# {s}" for s in steps]
        return result

    def observe(self, req):
        """Đối chiếu cấu hình thật"""
        self._need_net()
        return self.executor.check(req.get("plan"))

    def _reachable(self, a, b, tries):
        """Hai máy có ping được nhau trong số lần thử không"""
        for _ in range(tries):
            out = a.cmd(f"ping -c 1 -W 1 {b.IP()}")
            m = re.search(r"(\d+) (?:packets )?received", out)
            if m and int(m.group(1)) > 0:
                return True
        return False

    def verify(self, req):
        """Ping thật từng cặp [nguồn, đích, mong_đợi]."""
        self._need_net()
        pairs = req.get("pairs")
        if not isinstance(pairs, list) or len(pairs) > 100:
            raise ValueError("Danh sách cặp host không hợp lệ")
        out = []
        for pair in pairs:
            if not isinstance(pair, list) or len(pair) != 3:
                raise ValueError("Cặp host không hợp lệ")
            src, dst, expect = pair
            a, b = self._host(src), self._host(dst)
            out.append({"src": src, "dst": dst, "reachable": self._reachable(a, b, 2 if expect else 1)})
        return {"results": out}

    def bandwidth(self, req):
        """Kiểm chứng intent QoS: đo băng thông thật nguồn -> đích bằng iperf"""
        self._need_net()
        pairs = req.get("pairs")
        seconds = req.get("seconds", 3)
        if not isinstance(pairs, list) or len(pairs) > 8 or type(seconds) is not int or not 1 <= seconds <= 10:
            raise ValueError("Danh sách cặp host hoặc thời gian đo không hợp lệ")
        out = []
        for pair in pairs:
            if not isinstance(pair, list) or len(pair) != 2:
                raise ValueError("Cặp host không hợp lệ")
            a, b = self._host(pair[0]), self._host(pair[1])
            out.append({"src": a.name, "dst": b.name, "mbps": mn_adapter.measure_bandwidth(a, b, seconds)})
        return {"results": out}

    def uplink_queues(self, _req):
        """Byte đã gửi và gói bị bỏ của từng hàng đợi ưu tiên trên cổng đường lên của switch (queue khác 0 là số intent)"""
        self._need_net()
        outs = []
        for argv in ovs.read_commands([]):
            code, text = self.exec(argv)
            if code != 0:
                raise ValueError(f"Không đọc được cấu hình QoS trên switch: {text or 'mã lỗi ' + str(code)}")
            outs.append(text)
        ports = []
        for port, queues in sorted(ovs.uplink_queues(outs).items()):
            code, text = self.exec(wanqos.stats_argv(port))
            stats = wanqos.parse_stats(text) if code == 0 else {}
            ports.append({"port": port, "switch": port.rsplit("-", 1)[0], "error": None if code == 0 else text,
                          "queues": [{"queue": q, "intent": q or None, "min": low, "priority": prio,
                                      **{k: stats.get(ovs.queue_class(q), {}).get(k) for k in ("bytes", "packets", "dropped")}}
                                     for q, (low, prio) in sorted(queues.items())]})
        return {"time": time.time(), "max_mbps": ovs.UPLINK_MBPS, "ports": ports}

    def health_probe(self, req):
        """Trang Sức khỏe mạng: ping thật từng cặp [nguồn, đích], kèm CPU / RAM máy chạy mạng và trạng thái STP"""
        self._need_net()
        pairs = req.get("pairs")
        count = req.get("count", 5)
        if not isinstance(pairs, list) or len(pairs) > 30 or type(count) is not int or not 3 <= count <= 20:
            raise ValueError("Danh sách cặp host hoặc số gói không hợp lệ")
        nodes = []
        for pair in pairs:
            if not isinstance(pair, list) or len(pair) != 2:
                raise ValueError("Cặp host không hợp lệ")
            nodes.append((self._host(pair[0]), self._host(pair[1])))
        start = read_system()
        t0 = time.time()
        results = mn_adapter.ping_pairs(nodes, count) if nodes else []
        checks = _safe(self._flows) if req.get("flows") else None
        end = read_system()
        prev = self._sys_prev if self._sys_prev and end and 0 < end["t"] - self._sys_prev["t"] <= SYS_WINDOW else start
        self._sys_prev = end or self._sys_prev
        out = {"results": results, "duration_ms": round((time.time() - t0) * 1000), "system": system_usage(prev, end),
               "stp": _safe(lambda: mn_adapter.stp_view(self.net))}
        if req.get("flows"):
            out["flows"] = checks if checks is not None else []
        return out

    def _flows(self):
        """Luồng nghiệp vụ thật: mỗi phân đoạn của mỗi site mở kết nối tới ERP trụ sở, web Internet và DNS dự phòng, sao lưu trụ sở sang site dự phòng, trạng thái 802.1X"""
        if not self.lab or not self.wan:
            return []
        segs = {}
        for r in ((self.executor.seg_want if self.executor else None) or {}).values():
            for vlan, seg in r["segs"].items():
                for h in seg["members"]:
                    segs[h] = f"VLAN {vlan}" if seg.get("ip") is None or seg.get("net") is None else f"LAN {seg['net']}"
        running = (self.lab.info.get("apps") or {}).get("running", ())
        items = flows.plan(self._topo()["hosts"], self.lab.servers, running, self.lab.sites(), self.wan.get("hub"), segs,
                           skip=set((self.roles or {}).get("aliases") or {}), dns=(self.info.get("services") or {}).get("dns"))
        return flows.run(items, self.net.get) + flows.dot1x(self.lab.ports)

    def _need_wan(self):
        """Chặn khi mạng đang chạy không có SD-WAN"""
        self._need_net()
        if not self.wan:
            raise ValueError("Mạng đang chạy không có SD-WAN (router biên và đường WAN), ví dụ topos/enterprise6.py.")

    def measure_wan(self, req):
        """Đo SLA (độ trễ, jitter, mất gói) của mọi đường WAN bằng ping thật từ router chi nhánh tới hub"""
        self._need_wan()
        count = req.get("count", 10)
        if type(count) is not int or not 3 <= count <= 50:
            raise ValueError("count phải từ 3 đến 50")
        pairs = req.get("pairs") or []
        sites = self.wan["sites"]
        if not isinstance(pairs, list) or len(pairs) > router.MAX_PAIRS or any(
                not isinstance(p, list) or len(p) != 2 or p[0] not in sites or p[1] not in sites for p in pairs):
            raise ValueError("Danh sách cặp site cần đo không hợp lệ")
        t0 = time.time()
        results = mn_adapter.measure_wan(self.net, self.wan, count, pairs=[tuple(p) for p in pairs])
        for r in results:
            r["shaping"] = self._shaping_now(r["site"], r["wan"])
            if r.get("peer"):
                r["peer_shaping"] = self._shaping_now(r["peer"], r["wan"])
        return {"hub": self.wan["hub"], "results": results, "duration_ms": round((time.time() - t0) * 1000)}

    def wan_impair(self, req):
        """Giả lập đường WAN kém (độ trễ ms, jitter ms, mất gói %) mà đường vẫn sống"""
        self._need_wan()
        site, wan = req.get("site"), req.get("wan")
        if not isinstance(site, str) or not NAME_RE.match(site) or wan not in router.WAN_TYPES:
            raise ValueError("Site hoặc loại đường WAN không hợp lệ")
        links = mn_adapter.wan_links(self.net, self.wan, site, wan)
        base = self.wan_base.get((site, wan), {})
        params = dict(base) if req.get("reset") else {**mn_adapter.tc_params(links[0]),
                                                       **router.impair_params(req.get("delay"), req.get("jitter"), req.get("loss"))}
        if params.get("jitter") and not params.get("delay"):
            params["delay"] = "0ms"
        for link in links:
            mn_adapter.shape_link(link, params)
        if req.get("reset"):
            self.wan_bad.pop((site, wan), None)
        else:
            self.wan_bad[(site, wan)] = params
        return {"site": site, "wan": wan, "shaping": params, "reset": bool(req.get("reset"))}

    def wan_changed(self, _req):
        """Các đường WAN đang bị giả lập kém và các dây đang ngắt, chưa trả về như ban đầu"""
        self._need_wan()
        names = {n.name for n in self.net.hosts + self.net.switches}
        return {"links": [list(x) for x in sorted(self.cut) if names.issuperset(x)],
                "wans": [{"site": s, "wan": w, "shaping": p} for (s, w), p in sorted(self.wan_bad.items())]}

    def route_get(self, req):
        """Kiểm chứng intent SD-WAN: với mỗi truy vấn {site, peer, proto?, port?} hỏi kernel router của site"""
        self._need_wan()
        queries = req.get("queries")
        if not isinstance(queries, list) or len(queries) > 100:
            raise ValueError("Danh sách truy vấn không hợp lệ")
        clean = []
        for q in queries:
            if not isinstance(q, dict) or q.get("site") not in self.wan["sites"] or q.get("peer") not in self.wan["sites"]:
                raise ValueError("Truy vấn đường đi không hợp lệ")
            m = router.check_match({"proto": q["proto"], **({"port": q["port"]} if q.get("port") else {})}) if q.get("proto") else {}
            clean.append({"site": q["site"], "peer": q["peer"], **m})
        return {"results": mn_adapter.route_paths(self.net, self.wan, clean)}

    def cli(self, req):
        """Một dòng lệnh mininet> gõ từ netlab-cli, chạy trên mạng đang giữ -> chữ in ra như ở mininet>"""
        self._need_net()
        line = str(req.get("line") or "").strip()
        if not line:
            return {"output": ""}
        self.cli_stopped = False
        shell = agent_cli(self)(self.net)
        _, out = captured(lambda: shell.onecmd(line))
        return {"output": out}

    def cli_interrupt(self, _req):
        """Ctrl+C ở netlab-cli: ngắt lệnh đang chạy trên node (lệnh của Mininet như pingall thì phải chờ xong)"""
        proc = self.cli_proc
        if proc is None:
            return {"interrupted": False}
        self.cli_stopped = True
        signal_group(proc, signal.SIGINT)
        return {"interrupted": True}

    def cli_run(self, proc, timeout=CLI_TIMEOUT):
        """Đợi lệnh của netlab-cli chạy xong, quá timeout giây thì ngắt -> chữ in ra (kèm ghi chú nếu bị ngắt)"""
        self.cli_proc = proc
        note = ""
        try:
            try:
                out, _ = proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                signal_group(proc, signal.SIGINT)
                try:
                    out, _ = proc.communicate(timeout=2)
                except subprocess.TimeoutExpired:
                    signal_group(proc, getattr(signal, "SIGKILL", signal.SIGTERM))
                    out, _ = proc.communicate()
                note = f"*** Tự ngắt sau {timeout:g} giây: lệnh chạy lâu thì thêm giới hạn (vd. ping -c 3)\n"
        finally:
            self.cli_proc = None
        if self.cli_stopped:
            note = "*** Đã ngắt (Ctrl+C)\n"
        text = out.decode("utf-8", "replace") if isinstance(out, bytes) else (out or "")
        if note and text and not text.endswith("\n"):
            text += "\n"
        return text + note


def stdout_of(fn):
    """Chạy fn, gom chữ fn in ra stdout (print trong lệnh py / px của netlab-cli)"""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        fn()
    return buf.getvalue()


def signal_group(proc, sig):
    """Gửi tín hiệu cho cả nhóm tiến trình của lệnh netlab-cli (lệnh và các tiến trình con của nó)"""
    try:
        os.killpg(proc.pid, sig)
    except (AttributeError, OSError):
        _safe(proc.kill)


class _CliOut:
    def write(self, text):
        """Ghi đầu ra của dấu nhắc mininet>"""
        from mininet.log import output

        output(text)

    def flush(self):
        """Không làm gì (luồng ghi giả)"""
        pass


def agent_cli(agent):
    """Lớp mininet> chạy từng dòng trên mạng của netlab-agent: lệnh trên node có giới hạn giờ, link up dựng lại định tuyến"""
    from cmd import Cmd

    from mininet.cli import CLI
    from mininet.log import error, output

    class AgentCLI(CLI):
        def __init__(self, net):
            """Dấu nhắc mininet> chạy trong agent"""
            self.mn = net
            self.locals = {"net": net}
            self.inputFile = None
            Cmd.__init__(self, stdout=_CliOut())

        def default(self, line):
            """Chạy lệnh trên một host, thay tên host trong tham số bằng IP"""
            first, args, line = self.parseline(line)
            if first not in self.mn or not args:
                return super().default(line)
            rest = " ".join(self.mn[a].defaultIntf().updateIP() or a if a in self.mn else a for a in args.split(" "))
            proc = self.mn[first].popen(["sh", "-c", rest], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            output(agent.cli_run(proc))

        def do_sh(self, line):
            """Chạy lệnh shell trên máy ảo"""
            proc = subprocess.Popen(["sh", "-c", line], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
            output(agent.cli_run(proc))

        def do_py(self, line):
            """Chạy lệnh Python, lấy đầu ra"""
            output(stdout_of(lambda: CLI.do_py(self, line)))

        def do_px(self, line):
            """Chạy biểu thức Python, lấy đầu ra"""
            output(stdout_of(lambda: CLI.do_px(self, line)))

        def do_pingall(self, line):
            """Ping mọi cặp máy, mặc định timeout 1 giây"""
            super().do_pingall(line or "1")

        def do_link(self, line):
            """Bật / tắt liên kết qua agent để dựng lại tuyến"""
            args = line.split()
            if len(args) != 3 or args[2] not in ("up", "down"):
                return super().do_link(line)
            res = agent.link({"a": args[0], "b": args[1], "up": args[2] == "up"})
            for e in res.get("route_errors") or []:
                error(f"*** {e}\n")

        def do_exit(self, _line):
            """Nhắc cách thoát dấu nhắc mà mạng vẫn chạy"""
            output("Gõ exit ở netlab-cli để thoát dấu nhắc; mạng vẫn chạy.\n")

        do_quit = do_EOF = do_exit

    return AgentCLI


def onos_wait(timeout, poll=5.0, clock=time.time, sleep=time.sleep):
    """Chờ ONOS nhận switch (app openflow bật, không bật fwd) tối đa timeout giây -> None nếu sẵn sàng, không thì lý do"""
    try:
        client = onos.Client.from_env()
    except ValueError as e:
        return str(e)
    end = clock() + timeout
    while True:
        try:
            client.check_apps()
            return None
        except Exception as e:
            reason = str(e)
        if "org.onosproject.fwd" in reason or clock() >= end:
            return reason
        sleep(poll)


def pick_network(arg, topo_dir):
    """Mạng netlab-agent dựng khi khởi động: --network <file>:<mạng>, bỏ trống thì mạng duy nhất trong thư mục topo"""
    if arg:
        stem, sep, topo = arg.partition(":")
        if not sep or not FILE_RE.match(stem + ".py") or not NAME_RE.match(topo):
            raise ValueError(f"--network phải có dạng <file>:<mạng>, vd. enterprise6:enterprise6 (đang là: {arg})")
        return stem + ".py", topo
    networks, _ = mn_adapter.scan_topo_dir(topo_dir)
    ok = [n for n in networks if not n["error"]]
    if len(ok) != 1:
        raise ValueError(f"Thư mục topo có {len(ok)} mạng: chọn mạng cần dựng bằng --network <file>:<mạng> "
                         "trong netlab-agent.service")
    return ok[0]["file"], ok[0]["name"]


def peer_uid(conn):
    """uid của tiến trình ở đầu kia Unix socket (Linux SO_PEERCRED), None nếu không đọc được"""
    try:
        raw = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    except (AttributeError, OSError):
        return None
    return struct.unpack("3i", raw)[1]


def _serve_conn(agent, conn):
    """Xử lý một kết nối tới socket của agent: đọc yêu cầu JSON, trả kết quả"""
    with conn:
        conn.settimeout(10)
        try:
            buf = b""
            while not buf.endswith(b"\n") and len(buf) < 262144:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                buf += chunk
            req = json.loads(buf or b"{}")
            if req.get("op") != "status":
                print(f"[agent] lệnh: {req.get('op')}" + (f" {str(req.get('line'))[:200]}" if req.get("op") == "cli" else ""))
            resp = {**(agent.handle(req, peer_uid(conn)) or {}), "ok": True}
        except Exception as e:
            resp = {"ok": False, "error": str(e)}
        try:
            conn.settimeout(None)
            conn.sendall((json.dumps(resp) + "\n").encode())
        except OSError:
            pass


def serve(owner, network=None, wait=ONOS_WAIT):
    """Dựng mạng rồi giữ mạng chạy; nhận lệnh JSON (mỗi kết nối một dòng) qua Unix socket, chỉ owner và root gọi được."""
    import pwd

    from mininet.log import setLogLevel

    setLogLevel("info")
    try:
        pw = pwd.getpwnam(owner)
    except KeyError:
        sys.exit(f"Không có tài khoản '{owner}' (dùng tài khoản chạy backend)")

    agent = Agent(TOPO_DIR)
    SOCKET_PATH.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(SOCKET_PATH.parent, 0o755)
    try:
        SOCKET_PATH.unlink()
    except OSError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(SOCKET_PATH))
    os.chown(SOCKET_PATH, pw.pw_uid, pw.pw_gid)
    os.chmod(SOCKET_PATH, 0o600)
    srv.listen(64)

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    print(f"[agent] Đang chờ lệnh tại {SOCKET_PATH} (chỉ tài khoản {owner}), thư mục topo: {agent.topo_dir}")
    try:
        target = pick_network(network, agent.topo_dir)
    except ValueError as e:
        agent.booting = {"phase": "error", "error": str(e), "since": time.time()}
        print(f"[agent] {e}", file=sys.stderr, flush=True)
    else:
        threading.Thread(target=agent.boot, args=(target, wait), name="boot", daemon=True).start()
    try:
        while True:
            conn, _ = srv.accept()
            threading.Thread(target=_serve_conn, args=(agent, conn), daemon=True).start()
    finally:
        _safe(agent.stop)
        srv.close()
        _safe(SOCKET_PATH.unlink)


def relink_cli(cli_cls, rebuild):
    """CLI mininet> cho mạng có định tuyến tĩnh (router SD-WAN, underlay của fabric)"""

    class RelinkCLI(cli_cls):
        def do_link(self, line):
            """Bật liên kết rồi dựng lại router / fabric"""
            super().do_link(line)
            args = line.split()
            if len(args) == 3 and args[2] == "up":
                for e in rebuild(args[:2]):
                    print(f"[runner] {e}", file=sys.stderr)

    return RelinkCLI


def agent_call(req, timeout=None, path=SOCKET_PATH):
    """Gửi một lệnh JSON tới netlab-agent qua Unix socket -> phản hồi (dict)"""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.settimeout(timeout)
        s.connect(str(path))
        s.sendall((json.dumps(req) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            chunk = s.recv(65536)
            if not chunk:
                break
            buf += chunk
    return json.loads(buf or b"{}")


def cli_ask(line, path=SOCKET_PATH):
    """Gửi một dòng lệnh mininet> cho netlab-agent; Ctrl+C trong lúc chờ thì xin agent ngắt lệnh đang chạy"""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        s.connect(str(path))
        s.sendall((json.dumps({"op": "cli", "line": line}) + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            try:
                chunk = s.recv(65536)
            except KeyboardInterrupt:
                _safe(lambda: agent_call({"op": "cli_interrupt"}, timeout=5, path=path))
                continue
            if not chunk:
                break
            buf += chunk
    return json.loads(buf or b"{}")


BOOT_TEXT = {"loading": "đang đọc file topo", "onos": "đang chờ ONOS sẵn sàng", "building": "đang dựng mạng",
             "error": "dựng lỗi"}


def cli_client(path=SOCKET_PATH, read=input):
    """netlab-cli: dấu nhắc mininet> cho mạng do netlab-agent giữ; exit chỉ thoát dấu nhắc, mạng vẫn chạy"""
    try:
        import readline  # noqa: F401
    except ImportError:
        pass
    try:
        st = agent_call({"op": "status"}, timeout=5, path=path)
    except OSError as e:
        sys.exit(f"Không kết nối được netlab-agent ({path}): {e}. Xem: systemctl status netlab-agent")
    if "cli" not in st.get("ops", []):
        sys.exit("netlab-agent đang chạy code cũ (chưa có netlab-cli): sudo systemctl restart netlab-agent")
    if not st.get("running"):
        b = st.get("booting") or {}
        sys.exit(f"Mạng chưa chạy ({BOOT_TEXT.get(b.get('phase'), 'chưa dựng')})" + (f": {b['error']}" if b.get("error") else "")
                 + ". Xem: journalctl -u netlab-agent -b")
    print(f"netlab-cli — mạng {st.get('name')} ({st.get('switch')}). Gõ lệnh như ở mininet>: help, nodes, net, "
          "h1 ping -c 3 h2, link s1 s2 down, py net.hosts ...")
    print(f"Lệnh trên host tự ngắt sau {CLI_TIMEOUT:g} giây; Ctrl+C ngắt sớm; exit hoặc Ctrl+D để thoát (mạng vẫn chạy).")
    while True:
        try:
            line = read("mininet> ").strip()
        except EOFError:
            print()
            return
        except KeyboardInterrupt:
            print()
            continue
        if not line:
            continue
        if line in ("exit", "quit", "EOF"):
            return
        try:
            r = cli_ask(line, path)
        except OSError as e:
            sys.exit(f"Mất kết nối netlab-agent: {e}")
        if r.get("ok") is False:
            print(f"*** {r.get('error')}")
        elif r.get("output"):
            print(r["output"])


def main():
    """Dòng lệnh runner: chạy mạng tay hoặc làm agent (--serve)"""
    ap = argparse.ArgumentParser(description="Chạy mạng Mininet thật và cho website xem trực tiếp")
    ap.add_argument("--custom", help="file topo .py (giống mn --custom)")
    ap.add_argument("--topo", default="single,3", help="tên mạng trong file, hoặc single,N | linear,N | tree,D,F")
    ap.add_argument("--switch", choices=["auto", "ovs", "bridge", "onos"], default="auto",
                    help="auto (mặc định): theo kiến trúc trong file topo — có switch khai báo sdn=\"onos\" thì nối ONOS "
                         "(ONOS không kết nối được thì switch đó chạy dự phòng như switch thường), không thì switch tự "
                         "học; bridge: mọi switch tự học; onos: bắt buộc ONOS, cài flow nền qua REST (tài khoản ở "
                         "/etc/netlab/onos.env); ovs: cần controller ngoài (giống mn)")
    ap.add_argument("--controller", metavar="IP[:PORT]",
                    help="dùng controller ngoài (ONOS...); với --switch onos là địa chỉ OpenFlow của ONOS (mặc định 127.0.0.1:6653)")
    ap.add_argument("--datapath", choices=["kernel", "user"], default="kernel",
                    help="user: OVS chạy ở userspace, dùng khi máy không có module kernel")
    ap.add_argument("--serve", action="store_true",
                    help="chạy dịch vụ netlab-agent: dựng mạng lúc khởi động, giữ mạng chạy để website quản trị")
    ap.add_argument("--owner", help="(dùng với --serve) tài khoản chạy backend, được phép gửi lệnh")
    ap.add_argument("--network", metavar="FILE:TOPO",
                    help="(dùng với --serve) mạng cần dựng, vd. enterprise6:enterprise6; bỏ trống = mạng duy nhất trong topos/")
    ap.add_argument("--onos-wait", type=float, default=ONOS_WAIT, metavar="GIÂY",
                    help="(dùng với --serve) chờ ONOS sẵn sàng tối đa bao lâu trước khi dựng mạng có switch SDN "
                         "(quá giờ thì switch SDN chạy dự phòng)")
    ap.add_argument("--cli", action="store_true",
                    help="netlab-cli: dấu nhắc mininet> vào mạng do netlab-agent đang giữ (thoát không dừng mạng)")
    args = ap.parse_args()

    if os.geteuid() != 0:
        sys.exit("netlab-cli cần quyền root: sudo netlab-cli" if args.cli
                 else "Mininet cần quyền root. Chạy lại bằng: sudo python3 runner.py ...")
    if args.cli:
        return cli_client()
    if args.serve:
        if not args.owner:
            sys.exit("Dùng --serve thì phải có --owner <tài khoản chạy backend>")
        return serve(args.owner, args.network, args.onos_wait)
    if another_runner_active():
        sys.exit("Đã có một mạng đang chạy trên máy này (netlab-agent giữ mạng: dùng sudo netlab-cli để gõ lệnh mininet>).")

    from mininet.cli import CLI
    from mininet.log import setLogLevel

    setLogLevel("info")
    sdn = None
    try:
        topo, name, source = load_topo(args.custom, args.topo)
        labels = take_labels(topo)
        roles = take_roles(topo)
        switch_kind, sdn, fallback = open_sdn(topo, args.switch)
        if fallback:
            print(f"[runner] Không kết nối được ONOS ({fallback}) — switch SDN chạy chế độ dự phòng (tự học).",
                  file=sys.stderr)
        net = build_net(topo, switch_kind, args.controller, args.datapath)
    except ValueError as e:
        sys.exit(str(e))

    net.start()
    mn_adapter.fix_host32(net)
    offload_hosts(net, roles)
    try:
        mn_adapter.setup_bonds(net)
        setup_lan_bonds(net)
        mn_adapter.setup_vlans(net, roles, run_command)
    except ValueError as e:
        print(f"[runner] {e}", file=sys.stderr)
    stop = start_state_loop(net, StateBuilder(name, source, labels, roles, switch_kind))
    procs = []
    try:
        if sdn:
            try:
                setup_onos(net, sdn, labels)
            except ValueError as e:
                print(f"[runner] {e}", file=sys.stderr)
        wait_stp(net, sdn=bool(sdn))
        wan = fab = None
        try:
            wan = setup_sdwan(net, roles)
            fab, _ = setup_fabric(net, roles)
        except ValueError as e:
            print(f"[runner] {e}", file=sys.stderr)
        setup_switch_features(net, roles, run_command)
        _, procs = start_services(net, roles, wan)

        def rebuild(names):
            """Dựng lại router biên và VTEP sau khi bật liên kết"""
            errors = []
            if wan:
                errors += mn_adapter.setup_routers(net, wan, only=edge_names(roles, names))
            if fab:
                errors += mn_adapter.setup_fabric(net, fab, only=[n for n in names if n in roles["fabric"]], overlay=False)[0]
            return errors

        print(f"\n[runner] Mạng '{name}' đang chạy. Website đọc trạng thái từ {STATE_FILE}")
        (relink_cli(CLI, rebuild) if wan or fab else CLI)(net)
    finally:
        stop.set()
        if sdn:
            _safe(sdn.purge)
        stop_services(procs)
        net.stop()
        remove_state()


if __name__ == "__main__":
    main()
