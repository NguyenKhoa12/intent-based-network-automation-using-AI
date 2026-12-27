import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import apps, dot1x, firewall, ha, ipsec, l2sec, l3core, mgmt, onos, pki, router, routing, services, wanqos
from . import mininet as mn_adapter

PROC = Path("/proc")
NF_LOG = Path("/proc/sys/net/netfilter/nf_log_all_netns")
SETTLE_S = 0.8
SEG_VRRP = "keepalived-seg"
REKEY_CHECK_S = 30
DOT1X_POLL_S = 2
VIP_CHECK_S = 5
VIP_TIMEOUT_S = 1
L2SEC_CHECK_S = 60
GUARD_POLL_S = 2
STORM_EVERY = 5
STORM_QUIET_S = 60
STORM_TEST_FRAMES = 3000
GUARD_LOG = 30
BPDU_GUARD = os.environ.get("NETLAB_BPDU_GUARD", "1") != "0"
BPDU_RECOVER_S = max(0.0, float(os.environ.get("NETLAB_BPDU_RECOVER_S", "300")))
MARKERS = (str(apps.SERVER), f"{ha.RUN_DIR}/conntrackd-", mgmt.RUN_DIR, dot1x.RUN_DIR)
SPOOF = Path(__file__).with_name("svc_probe.py")


def kill_stale():
    """Dừng tiến trình phần mở rộng còn sót từ lần chạy trước (agent dừng đột ngột): nhận ra qua đường dẫn cấu hình riêng trong dòng lệnh"""
    me = os.getpid()
    for d in PROC.glob("[0-9]*"):
        try:
            pid = int(d.name)
            cmd = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode("utf-8", "replace")
        except (OSError, ValueError):
            continue
        if pid != me and any(m in cmd for m in MARKERS):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                pass


def _root_run(argv, timeout=15):
    """Chạy một lệnh ở namespace gốc -> (mã, chữ)"""
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    return r.returncode, (r.stdout if r.returncode == 0 else (r.stderr or r.stdout)).strip()


def _tail(path, n=300):
    """Đoạn cuối một tệp nhật ký (để báo lỗi tiến trình dừng ngay)"""
    try:
        return Path(path).read_bytes()[-n:].decode("utf-8", "replace").strip()
    except OSError:
        return ""


class Lab:
    def __init__(self, net, roles, wan, labels, sdn=None, run=None, python=sys.executable):
        """Phần tái hiện mạng doanh nghiệp đầy đủ chạy kèm mạng Mininet: định tuyến động, dịch vụ thật, nhật ký tập trung, IPsec, QoS WAN, quản trị, an ninh lớp 2, 802.1X"""
        self.net, self.roles, self.wan, self.labels, self.sdn = net, roles or {}, wan or {}, labels or {}, sdn
        self.run = run or _root_run
        self.python = python
        self.procs, self.threads = [], []
        self.info = {}
        self.overlay = None
        self.mail, self.snmp, self.syslog, self.servers = {}, None, None, {}
        self.bird_nodes, self.steer_nodes = set(), set()
        self.l2_applied, self.l2_ovs, self.l2_guests = None, set(), 0
        self.storm, self.storm_clean, self.storm_prev, self.storm_hits = {}, False, {}, {}
        self.bpdu_seen, self.err_disabled, self.guard_log = {}, {}, []
        self.guard_lock = threading.Lock()
        self.ports = {}
        self.events = []
        self.nf_prev = None
        self.stop_evt = threading.Event()
        self.lock = threading.Lock()

    def has(self, name):
        """Mạng đang chạy có nút name"""
        return bool(name) and name in self.net

    def node_run(self, name, argv):
        """Chạy một lệnh (không qua shell) trong namespace của nút -> (mã, chữ)"""
        if not self.has(name):
            return 1, f"{name}: không còn trong mạng"
        out, err, code = self.net.get(name).pexec(argv)
        return code, (out if code == 0 else (err or out)).strip()

    def spawn(self, kind, node, argv, log_path, env=None):
        """Chạy nền một chương trình trong namespace của nút (node None: namespace gốc), đầu ra ghi vào log_path -> tiến trình"""
        log = open(log_path, "ab")
        extra = {"env": {**os.environ, **env}} if env else {}
        try:
            if node is None:
                proc = subprocess.Popen(argv, stdout=log, stderr=subprocess.STDOUT, **extra)
            else:
                proc = self.net.get(node).popen(argv, stdout=log, stderr=subprocess.STDOUT, **extra)
        finally:
            log.close()
        proc.netlab_kind, proc.netlab_node, proc.netlab_log = kind, node, log_path
        self.procs.append(proc)
        return proc

    def settle(self, procs, info):
        """Chờ một chút rồi ghi lỗi của tiến trình dừng ngay khi chạy -> các tiến trình còn sống"""
        if not procs:
            return []
        time.sleep(SETTLE_S)
        alive = []
        for p in procs:
            if p.poll() is None:
                alive.append(p)
            else:
                info.setdefault("errors", []).append(f"{p.netlab_node or 'máy ảo'}: {p.netlab_kind} dừng ngay khi chạy (mã {p.returncode}): "
                                                     f"{_tail(p.netlab_log) or 'xem ' + p.netlab_log}")
        return alive

    def thread(self, fn):
        """Chạy fn ở luồng nền đến khi dừng mạng"""
        t = threading.Thread(target=fn, daemon=True)
        t.start()
        self.threads.append(t)

    def sites(self):
        """Các site SD-WAN của mạng đang chạy"""
        return self.wan.get("sites") or {}

    def start_routing(self):
        """BIRD 2 cho router biên, router nhà mạng, nút Internet (BFD, tuyến overlay theo BFD, eBGP, OSPF cặp dự phòng) -> tập nút đã chạy BIRD"""
        info = {"bird": shutil.which("bird") is not None, "nodes": {}, "errors": []}
        self.info["routing"] = info
        if not self.sites():
            return set()
        if not info["bird"]:
            info["errors"].append(routing.NO_BIRD)
            return set()
        os.makedirs(ha.RUN_DIR, exist_ok=True)
        plan = self.bird_plan()
        started = []
        for node, item in plan.items():
            if not self.has(node):
                continue
            base = ha.paths(node)["bird"]
            wrong = self.write_bird(node, item, info["errors"])
            if wrong is not None:
                info["errors"].append(f"{node}: cấu hình BIRD sai, giữ tuyến tĩnh: {wrong[-300:]}")
                continue
            started.append(self.spawn("bird", node, ha.bird_argv(node), f"{base}.out"))
        alive = self.settle(started, info)
        self.bird_nodes = {p.netlab_node for p in alive}
        info["nodes"] = {n: plan[n]["kind"] for n in routing.sort_nodes(self.bird_nodes)}
        info["bfd_ms"], info["bfd_mult"] = routing.BFD_RX_MS, routing.BFD_MULT
        self.demote_dia()
        self.hand_over_steering()
        return self.bird_nodes

    def write_bird(self, node, item, errors):
        """Ghi cấu hình BIRD của nút và kiểm tra cú pháp; phần giữ bảng chọn đường sai thì bỏ phần đó (ghi vào errors) -> None hoặc lỗi"""
        path, text = f"{ha.paths(node)['bird']}.conf", ""
        self.steer_nodes.discard(node)
        for conf, steer in ((item["conf"], "plain" in item), (item.get("plain"), False)):
            if conf is None:
                continue
            if text:
                errors.append(f"{node}: BIRD không giữ được bảng chọn đường, dùng tuyến tĩnh cho các bảng này: {text[-200:]}")
            Path(path).write_text(conf)
            code, text = self.run(routing.check_argv(path))
            if code == 0:
                if steer:
                    self.steer_nodes.add(node)
                return None
        return text

    def hand_over_steering(self):
        """Router đã chạy BIRD: gỡ tuyến tĩnh khỏi các bảng chọn đường để chỉ còn tuyến theo BFD do BIRD giữ -> {router: số bảng}"""
        info = self.info.setdefault("routing", {})
        out = {}
        for code, s in self.sites().items():
            name = s["router"]
            if name not in self.steer_nodes or name not in self.bird_nodes or not self.has(name):
                continue
            tables = routing.steer_tables(self.wan, code, name)
            errs = [t for table in tables for c, t in [self.node_run(name, ["ip", "route", "flush", "table", str(table), "proto", "boot"])] if c != 0]
            if errs:
                info.setdefault("errors", []).append(f"{name}: không gỡ được tuyến tĩnh ở bảng chọn đường: {errs[0][:200]}")
            out[name] = len(tables)
        info["steer"] = out
        return out

    def bird_plan(self):
        """Cấu hình BIRD của mọi nút: router biên, lõi lớp 3, nhà mạng, Internet và spine / VTEP của VXLAN Fabric"""
        plan = routing.plan(self.wan)
        try:
            plan.update(routing.fabric_plan(mn_adapter.fabric_model(self.net, self.roles)))
        except (ValueError, KeyError) as e:
            self.info.setdefault("routing", {}).setdefault("errors", []).append(f"VXLAN Fabric: không dựng được OSPF: {e}")
        return plan

    def demote_dia(self):
        """Hạ tuyến mặc định tĩnh của router chính xuống metric dự phòng khi đường Internet dự phòng nằm ở router kia -> {router: metric}"""
        info = self.info.setdefault("routing", {})
        out = {}
        for code, s in self.sites().items():
            name = s["router"]
            cmds = router.dia_demote(self.wan, code)
            if not cmds or name not in self.bird_nodes or not self.has(name):
                continue
            errs = [t for a in cmds for c, t in [self.node_run(name, a)] if c != 0 and a[:3] != ["ip", "route", "del"]]
            if errs:
                info.setdefault("errors", []).append(f"{name}: không hạ được tuyến mặc định tĩnh: {errs[0][:200]}")
            else:
                out[name] = int(router.FALLBACK_METRIC)
        info["dia_fallback"] = out
        return out

    def start_conntrackd(self):
        """conntrackd cho mỗi cặp router dự phòng: bảng phiên tường lửa của router chính đồng bộ sang router dự phòng qua liên kết transit -> chạy được ở mọi router"""
        pairs = {c: s for c, s in self.sites().items() if s.get("ha")}
        info = {"sites": {}, "errors": []}
        self.info["conntrack"] = info
        if not pairs:
            return False
        if shutil.which("conntrackd") is None:
            info["errors"].append(ha.NO_CONNTRACKD)
            return False
        os.makedirs(ha.RUN_DIR, exist_ok=True)
        started = []
        for code, s in sorted(pairs.items()):
            for name, _ in ha.views(s):
                p = ha.conntrackd_paths(name)
                for f in (p["lock"], p["sock"]):
                    try:
                        os.remove(f)
                    except OSError:
                        pass
                Path(p["conf"]).write_text(ha.conntrackd_conf(s, name))
                Path(p["script"]).write_text(ha.conntrackd_script(name))
                os.chmod(p["script"], 0o755)
                started.append(self.spawn("conntrackd", name, ha.conntrackd_argv(name), f"{p['log']}.out"))
            info["sites"][code] = [n for n, _ in ha.views(s)]
        alive = self.settle(started, info)
        return len(alive) == len(started)

    def start_apps(self, hosts):
        """Máy chủ ứng dụng thật trên các host (web HTTPS, mail, NTP, Syslog, AD, tệp, ERP, tổng đài, camera, in ấn) và web công cộng trên nút Internet"""
        isp = (self.wan.get("internet") or {}).get("node")
        self.mail = apps.mail_users()
        plan = apps.plan(hosts, self.labels, internet=isp if self.has(isp) else None, users=self.mail)
        info = {"syslog": plan["syslog"], "mail_users": list(apps.MAIL_USERS), "running": [], "errors": list(plan["errors"])}
        self.info["apps"] = info
        self.syslog = plan.get("syslog")
        self.servers = {n: {k: v for k, v in spec.items() if k != "users"} for n, spec in plan["servers"].items()}
        for d in (apps.RUN_DIR, apps.LOG_DIR, apps.MAIL_DIR):
            os.makedirs(d, exist_ok=True)
        shutil.rmtree(apps.LOG_DIR, ignore_errors=True)
        shutil.rmtree(apps.MAIL_DIR, ignore_errors=True)
        os.makedirs(apps.LOG_DIR, exist_ok=True)
        tls = shutil.which("openssl") is not None
        if tls:
            try:
                pki.ensure_ca()
            except Exception as e:
                tls = False
                info["errors"].append(f"Không tạo được CA nội bộ, máy chủ chạy không TLS: {e}")
        else:
            info["errors"].append(pki.NO_OPENSSL)
        started = []
        for node, spec in plan["servers"].items():
            if not self.has(node):
                continue
            if tls and spec.get("tls_names"):
                try:
                    spec = apps.with_certs(spec)
                    self.servers[node]["cert"] = spec.get("cert")
                except Exception as e:
                    info["errors"].append(f"{node}: không cấp được chứng thư TLS: {e}")
            path = apps.write_spec(spec)
            started.append(self.spawn("app", node, apps.server_argv(self.python, "serve", path), f"{apps.RUN_DIR}/{node}.out"))
        alive = self.settle(started, info)
        info["running"] = sorted({p.netlab_node for p in alive}, key=services._natural)
        info["ca"] = pki.paths("ca")["cert"] if tls else None

    def start_shippers(self):
        """Mỗi router gửi nhật ký (gói bị tường lửa chặn, BIRD, keepalived, conntrackd, đổi vai) về máy chủ Syslog"""
        info = {"collector": self.syslog, "routers": [], "errors": []}
        self.info["logs"] = info
        if not self.syslog:
            return
        try:
            self.nf_prev = NF_LOG.read_text().strip()
            NF_LOG.write_text("1")
        except OSError as e:
            info["errors"].append(f"Không bật được nhật ký tường lửa trong namespace router (net.netfilter.nf_log_all_netns): {e}")
        tails = {}
        for s in self.sites().values():
            for name, _ in ha.views(s):
                t = [("bird", f"{ha.RUN_DIR}/bird-{name}.log")]
                if s.get("ha"):
                    t += [("vrrp", f"{ha.paths(name)['keepalived']}.out"), ("conntrackd", ha.conntrackd_paths(name)["log"]),
                          ("ha", ha.conntrackd_paths(name)["events"])]
                tails[name] = t
            for c in l3core.cores_of(s):
                tails[c["name"]] = [("bird", f"{ha.RUN_DIR}/bird-{c['name']}.log"),
                                    ("vrrp", f"{ha.paths(c['name'])['keepalived']}.out")]
        started = []
        for name, spec in apps.ship_specs(self.wan, self.syslog["ip"], tails).items():
            if not self.has(name):
                continue
            path = apps.write_spec(spec, f"ship-{name}")
            started.append(self.spawn("ship", name, apps.server_argv(self.python, "ship", path), f"{apps.RUN_DIR}/ship-{name}.out"))
        alive = self.settle(started, info)
        info["routers"] = routing.sort_nodes({p.netlab_node for p in alive})

    def start_ipsec(self):
        """Mã hóa overlay: CA nội bộ cấp chứng thư cho router, bộ điều khiển phát khóa ESP cho từng cặp đường hầm, đổi khóa định kỳ"""
        info = {"errors": []}
        self.info["ipsec"] = info
        if not ipsec.pairs(self.wan):
            return
        if shutil.which("openssl") is None:
            info["errors"].append(pki.NO_OPENSSL)
            return
        self.overlay = ipsec.Overlay(self.wan, self.node_run)
        n = self.overlay.start()
        info.update(pairs=len(ipsec.pairs(self.wan)), encrypted=n, rekey_s=self.overlay.rekey_s, errors=self.overlay.errors[-5:])
        self.thread(self._rekey_loop)

    def _rekey_loop(self):
        """Đổi khóa các cặp đến hạn"""
        while not self.stop_evt.wait(REKEY_CHECK_S):
            try:
                if self.overlay:
                    self.overlay.rekey()
            except Exception as e:
                self.info.setdefault("ipsec", {}).setdefault("errors", []).append(f"Đổi khóa lỗi: {e}")

    def start_wanqos(self, bandwidth):
        """Dựng hàng đợi ưu tiên HTB trên đường hầm GRE của từng đường WAN, mỗi site đích một lớp có trần băng thông riêng"""
        info = {"tunnels": [], "classes": [{k: c[k] for k in ("id", "name", "rate", "ceil")} for c in wanqos.CLASSES], "errors": [],
                "default_share": wanqos.DEFAULT_SHARE}
        self.info["qos"] = info
        for name, items in wanqos.plan(self.wan, bandwidth).items():
            if not self.has(name):
                continue
            for dev, w, bw, peers in items:
                for over in (wanqos.TUNNEL_OVERHEAD, 0):
                    self.node_run(name, wanqos.clear_argv(dev))
                    errs = [t for c, t in (self.node_run(name, a) for a in wanqos.commands(dev, bw, peers, over)) if c != 0]
                    if not errs:
                        break
                if errs:
                    info["errors"].append(f"{name} {dev}: {errs[0][:200]}")
                    self.node_run(name, wanqos.clear_argv(dev))
                rows, rest = wanqos.site_limits(bw, peers)
                info["tunnels"].append({"router": name, "dev": dev, "wan": w, "bw": bw, "rate": round(bw * wanqos.SHARE, 2),
                                        "ok": not errs, "default_rate": round(rest, 2), "overhead": None if errs else over,
                                        "sites": [{"site": r["site"], "prefix": r["prefix"], "rate": round(r["rate"], 2),
                                                   "ceil": round(r["ceil"], 2), "nets": r["nets"]} for r in rows]})

    def start_mgmt(self):
        """Mặt phẳng quản trị của router: sshd (chỉ khóa, có biển cảnh báo) và snmpd (SNMPv3 authPriv), chỉ mở cho VLAN quản trị"""
        targets = mgmt.targets(self.wan)
        info = {"routers": {}, "ssh": False, "snmp": False, "errors": []}
        self.info["mgmt"] = info
        if not targets:
            return
        os.makedirs(mgmt.RUN_DIR, mode=0o700, exist_ok=True)
        has_ssh = os.path.exists("/usr/sbin/sshd") and shutil.which("ssh-keygen") and shutil.which("ssh")
        has_snmp = shutil.which("snmpd") and shutil.which("snmpget")
        if not has_ssh:
            info["errors"].append(mgmt.NO_SSHD)
        if not has_snmp:
            info["errors"].append(mgmt.NO_SNMPD)
        if has_ssh:
            os.makedirs("/run/sshd", mode=0o755, exist_ok=True)
            if not os.path.exists(mgmt.KEY):
                code, text = self.run(mgmt.keygen_argv(mgmt.KEY, "netlab-agent"))
                if code != 0:
                    info["errors"].append(f"Không tạo được khóa SSH của agent: {text}")
                    has_ssh = False
        if has_ssh:
            Path(mgmt.AUTHORIZED).write_text(mgmt.authorized_line(Path(mgmt.KEY + ".pub").read_text(), services.mgmt_nets(self.wan)))
            os.chmod(mgmt.AUTHORIZED, 0o600)
        self.snmp = mgmt.secrets_new() if has_snmp else None
        started = []
        for name, t in targets.items():
            if not self.has(name):
                continue
            d = mgmt.node_dir(name)
            os.makedirs(d, mode=0o700, exist_ok=True)
            info["routers"][name] = {"site": t["site"], "ip": t["ip"], "ssh": False, "snmp": False}
            if has_ssh:
                key = f"{d}/ssh_host_ed25519_key"
                if not os.path.exists(key):
                    self.run(mgmt.keygen_argv(key, name))
                Path(f"{d}/sshd_config").write_text(mgmt.sshd_conf(name))
                Path(f"{d}/banner").write_text(mgmt.banner(name, t["site"]))
                code, text = self.run(["/usr/sbin/sshd", "-t", "-f", f"{d}/sshd_config"])
                if code == 0:
                    started.append(self.spawn("sshd", name, mgmt.sshd_argv(name), f"{d}/sshd.out"))
                else:
                    info["errors"].append(f"{name}: cấu hình sshd sai: {text[:200]}")
            if has_snmp:
                shutil.rmtree(f"{d}/snmp", ignore_errors=True)
                os.makedirs(f"{d}/snmp", mode=0o700, exist_ok=True)
                Path(f"{d}/snmpd.conf").write_text(mgmt.snmpd_conf(name, t["site"], self.snmp))
                os.chmod(f"{d}/snmpd.conf", 0o600)
                started.append(self.spawn("snmpd", name, mgmt.snmpd_argv(name), f"{d}/snmpd.out", env=mgmt.snmp_env(name)))
        for p in self.settle(started, info):
            info["routers"][p.netlab_node][{"sshd": "ssh", "snmpd": "snmp"}[p.netlab_kind]] = True
        info["ssh"], info["snmp"] = bool(has_ssh), bool(has_snmp)
        info["noc"] = next((h for h, a in (self.roles.get("aliases") or {}).items() if a == mgmt.NOC_ALIAS), None)

    def _edge_of(self, h):
        """(switch, cổng phía switch) nối cổng h["iface"] của máy h; None nếu cổng không nối gì"""
        node = self.net.get(h["name"])
        intf = next((i for i in node.intfList() if i.name == h["iface"]), None)
        link = getattr(intf, "link", None)
        if link is None:
            return None
        peer = link.intf2 if link.intf1 is intf else link.intf1
        return peer.node, peer

    def bindings(self, hosts):
        """Bảng gắn kết IP / MAC / cổng (như bảng DHCP Snooping) của máy người dùng trên cổng access được bảo vệ"""
        out = []
        switches = {s.name for s in self.net.switches}
        for h in hosts:
            vlan = (self.roles.get("vlans") or {}).get(h["name"])
            edge = self._edge_of(h)
            if edge is None or not h.get("mac"):
                continue
            sw, peer = edge
            if sw.name not in switches or not l2sec.eligible(sw.name, vlan) or peer not in sw.ports:
                continue
            out.append({"host": h["name"], "label": self.labels.get(h["name"]), "ip": h["ip"], "mac": h["mac"].lower(),
                        "switch": sw.name, "port": sw.ports[peer], "iface": peer.name, "vlan": vlan,
                        "sdn": self.sdn is not None and mn_adapter.sdn_managed(sw), "source": "Đặt trước theo MAC (DHCP)"})
        return sorted(out, key=lambda b: (services._natural(b["switch"]), b["port"]))

    def apply_l2sec(self, binds):
        """Cài luật DHCP Snooping / DAI / IP Source Guard, Storm Control, cách ly VLAN khách cho các cổng trong bảng gắn kết (cài lại toàn bộ khi bảng đổi) -> lỗi"""
        errors = []
        on_sdn = [b for b in binds if b["sdn"]]
        peers = l2sec.guest_peers(binds)
        if self.sdn is not None:
            err = self.onos_clear(l2sec.APP)
            if err:
                errors.append(f"ONOS: không gỡ được luật lớp 2 cũ: {err[:200]}")
        meters = self._storm_meters(binds, errors) if l2sec.STORM_PPS > 0 else {}
        if self.sdn is not None and on_sdn:
            flows = [f for b in on_sdn for f in l2sec.onos_flows(b, onos.device_id(self.net.get(b["switch"]).dpid),
                                                                 meters.get((b["switch"], b["port"])), peers.get((b["switch"], b["port"]), ()))]
            code, text = self.sdn.run(l2sec.onos_post(flows))
            if code:
                errors.append(f"ONOS: {text[:200]}")
        ovs = {}
        for b in binds:
            if not b["sdn"]:
                ovs.setdefault(b["switch"], []).append(b)
        for sw in sorted(set(ovs) | self.l2_ovs, key=services._natural):
            self.run(l2sec.ovs_clear(sw))
            for b in ovs.get(sw, ()):
                meter = meters.get((sw, b["port"]))
                for f in l2sec.ovs_flows(b, meter, peers.get((sw, b["port"]), ())):
                    code, text = self.run(l2sec.ofctl(meter is not None) + ["add-flow", sw, f])
                    if code:
                        errors.append(f"{sw}: {text[:200]}")
        self.l2_ovs = set(ovs)
        self.l2_guests = len(peers)
        self.l2_applied = [{k: b[k] for k in ("host", "ip", "mac", "switch", "port")} for b in binds]
        return errors

    def _drop_storm_meters(self):
        """Gỡ mọi meter Storm Control trên ONOS (kể cả meter sót lại của lần chạy trước) -> lỗi hoặc None"""
        code, text = self.sdn.run(onos.meters_argv())
        if code:
            return text
        for (dev, mid), m in onos.parse_meters(text).items():
            if mid and l2sec.is_storm_meter(m):
                self.sdn.run(onos.del_meter(dev, mid))
        return None

    def _storm_meters(self, binds, errors):
        """Meter Storm Control cho từng cổng được bảo vệ (tạo một lần, giữ qua các lần cài lại luật) -> {(switch, cổng): mã meter}"""
        if self.sdn is not None and not self.storm_clean:
            err = self._drop_storm_meters()
            if err:
                errors.append(f"ONOS: không gỡ được meter Storm Control cũ: {err[:200]}")
            self.storm_clean = True
        failed, made = set(), []
        for b in binds:
            k = (b["switch"], b["port"])
            meta = {"host": b["host"], "iface": b["iface"], "label": b.get("label"), "sdn": b["sdn"]}
            if k in self.storm:
                self.storm[k].update(meta)
                continue
            if (b["sdn"] and self.sdn is None) or b["sdn"] in failed:
                continue
            if b["sdn"]:
                dev = onos.device_id(self.net.get(b["switch"]).dpid)
                ref = l2sec.storm_ref(dev, b["port"])
                code, text = self.sdn.run(l2sec.onos_meter(dev, ref, l2sec.STORM_PPS))
                if code == 0:
                    made.append((k, ref, meta))
                    continue
            else:
                mid = l2sec.STORM_METER_BASE + int(b["port"])
                code, text = self.run(l2sec.ovs_meter_add(b["switch"], mid, l2sec.STORM_PPS))
                if code == 0:
                    self.storm[k] = {"meter": mid, **meta}
                    continue
            failed.add(b["sdn"])
            errors.append(f"Storm Control tắt trên switch {'ONOS' if b['sdn'] else 'OVS tự học'}: tạo meter cho {b['switch']} cổng {b['port']} lỗi: {text[:200]}")
        for k, ref, meta in made:
            try:
                self.storm[k] = {"meter": int(self.sdn.meter_id(ref)), **meta}
            except ValueError as e:
                errors.append(f"Storm Control tắt trên switch ONOS: {str(e)[:200]}")
                break
        return {k: v["meter"] for k, v in self.storm.items()}

    def start_l2sec(self, hosts):
        """An ninh lớp 2 trên cổng người dùng ở trụ sở và CN3"""
        binds = self.bindings(hosts)
        info = {"ports": len(binds), "errors": []}
        self.info["l2sec"] = info
        if binds:
            info["errors"] = self.apply_l2sec(binds)

    def resync_l2sec(self, hosts):
        """Cài lại luật lớp 2 khi IP / MAC / cổng của máy đổi (intent đổi IP, mở / đóng chi nhánh) -> có cài lại không"""
        with self.lock:
            binds = self.bindings(hosts)
            if [{k: b[k] for k in ("host", "ip", "mac", "switch", "port")} for b in binds] == self.l2_applied:
                return False
            errs = self.apply_l2sec(binds)
            self.info.setdefault("l2sec", {}).update(ports=len(binds), errors=errs, resynced=time.time())
            return True

    def onos_clear(self, app):
        """Gỡ mọi flow ONOS của ứng dụng app (đọc /flows rồi xóa theo mã) -> lỗi hoặc None"""
        code, text = self.sdn.run(l2sec.onos_read())
        if code:
            return text
        argv = l2sec.onos_delete(text, app)
        if argv:
            code, text = self.sdn.run(argv)
            return text if code else None
        return None

    def l2_counters(self):
        """{(switch, cổng): {loại luật: số gói}} đọc từ ONOS và OVS"""
        out = {}
        if self.sdn is not None:
            code, text = self.sdn.run(l2sec.onos_read())
            if code == 0:
                device_of = {onos.device_id(s.dpid): s.name for s in self.net.switches}
                for sw, port, kind, n in l2sec.parse_onos(text, device_of):
                    out.setdefault((sw, port), {})[kind] = n
        for sw in self.l2_ovs:
            code, text = self.run(l2sec.ovs_read(sw, any(k[0] == sw for k in self.storm)))
            if code == 0:
                for port, kind, n in l2sec.parse_ovs(text):
                    out.setdefault((sw, port), {})[kind] = n
        return out

    def _port_of(self, host):
        """(switch, cổng OpenFlow, tên cổng phía switch, cổng của host) nối với host"""
        node = self.net.get(host)
        intf = node.defaultIntf()
        link = intf.link
        peer = link.intf2 if link.intf1 is intf else link.intf1
        return peer.node, peer.node.ports[peer], peer.name, intf.name

    def _dot1x_block(self, port, on):
        """Chặn (on) / mở cổng 802.1X: flow drop ưu tiên cao nhất qua ONOS hoặc ovs-ofctl -> lỗi hoặc None"""
        p = self.ports[port]
        sw = self.net.get(p["switch"])
        if p["sdn"]:
            dev = onos.device_id(sw.dpid)
            if on:
                code, text = self.sdn.run(dot1x.onos_block(dev, p["ofport"]))
                return None if code == 0 else text
            code, text = self.sdn.run(dot1x.onos_read(dev))
            if code:
                return text
            for fid in dot1x.onos_flow_ids(text, dev, p["ofport"]):
                self.sdn.run(dot1x.onos_unblock(dev, fid))
            return None
        code, text = self.run(dot1x.ovs_block(sw.name, p["ofport"]) if on else dot1x.ovs_unblock(sw.name, p["ofport"]))
        return None if code == 0 else text

    def _dot1x_pae(self, port, i):
        """Cặp veth thứ i cho hostapd của cổng 802.1X port, flow chuyển gói EAPOL hai chiều giữa cổng máy và veth, flow bỏ gói khác từ veth -> lỗi hoặc None"""
        p = self.ports[port]
        sw = self.net.get(p["switch"])
        a, b = dot1x.pae_names(i)
        self.run(["ip", "link", "del", a])
        for argv in dot1x.pae_add(sw.name, i, mn_adapter.edge_opts()):
            code, text = self.run(argv)
            if code and argv[0] != "sysctl":
                return text or f"lỗi {argv[0]}"
        code, text = self.run(dot1x.ofport_argv(a))
        if code or not text.strip().isdigit() or int(text) <= 0:
            return text or "không đọc được số cổng OpenFlow của veth"
        p.update(pae=b, pae_dev=a, pae_index=i, pae_ofport=int(text))
        for src, dst in ((p["ofport"], p["pae_ofport"]), (p["pae_ofport"], p["ofport"])):
            if p["sdn"]:
                code, text = self.sdn.run(dot1x.onos_pae(onos.device_id(sw.dpid), src, dst))
            else:
                code, text = self.run(dot1x.ovs_pae(sw.name, src, dst))
            if code:
                return text
        if p["sdn"]:
            code, text = self.sdn.run(dot1x.onos_pae_guard(onos.device_id(sw.dpid), p["pae_ofport"]))
        else:
            code, text = self.run(dot1x.ovs_pae_guard(sw.name, p["pae_ofport"]))
        return text if code else None

    def start_dot1x(self):
        """802.1X có dây: hostapd (EAP-TLS, chứng thư do CA nội bộ cấp) trên cổng switch nối máy khai báo dot1x; cổng bị chặn đến khi máy xác thực được"""
        hosts = sorted(((h.name, h.params.get("dot1x")) for h in self.net.hosts if h.params.get("dot1x") in dot1x.ROLES),
                       key=lambda x: services._natural(x[0]))
        info = {"ports": [], "errors": []}
        self.info["dot1x"] = info
        if not hosts:
            return
        if not all(shutil.which(b) for b in ("hostapd", "hostapd_cli", "wpa_supplicant", "wpa_cli", "openssl")):
            info["errors"].append(dot1x.NO_HOSTAPD)
            return
        os.makedirs(dot1x.RUN_DIR, mode=0o700, exist_ok=True)
        os.makedirs(dot1x.CTRL, mode=0o700, exist_ok=True)
        if self.sdn is not None:
            err = self.onos_clear(dot1x.APP)
            if err:
                info["errors"].append(f"ONOS: không gỡ được flow 802.1X cũ: {err[:200]}")
        try:
            ca = pki.ensure_ca()
            srv = pki.issue("radius", "server", dns=[f"radius.{services.DOMAIN}"])
        except Exception as e:
            info["errors"].append(f"Không cấp được chứng thư cho máy chủ xác thực: {e}")
            return
        Path(f"{dot1x.RUN_DIR}/eap_users").write_text(dot1x.eap_users())
        code, text = self.run(["ip", "-o", "link", "show"])
        for old in dot1x.stale_pae(text if code == 0 else ""):
            self.run(["ip", "link", "del", old])
        started = []
        for name, role in hosts:
            try:
                sw, port_no, port, iface = self._port_of(name)
                ident = f"{name}.{services.DOMAIN}"
                cert = pki.issue(name, "client", dns=[ident]) if role == "trusted" else pki.self_signed(name)
            except Exception as e:
                info["errors"].append(f"{name}: {e}")
                continue
            self.ports[port] = {"host": name, "role": role, "switch": sw.name, "ofport": port_no, "iface": iface, "identity": ident,
                                "sdn": self.sdn is not None and mn_adapter.sdn_managed(sw), "blocked": False, "since": time.time()}
            err = self._dot1x_pae(port, len(started))
            if err:
                info["errors"].append(f"{port}: không đưa được gói EAPOL tới hostapd: {err[:200]}")
                del self.ports[port]
                continue
            err = self._dot1x_block(port, True)
            if err:
                info["errors"].append(f"{port}: không chặn được cổng trước khi xác thực: {err[:200]}")
                del self.ports[port]
                continue
            self.ports[port]["blocked"] = True
            Path(f"{dot1x.RUN_DIR}/hostapd-{port}.conf").write_text(dot1x.hostapd_conf(self.ports[port]["pae"], ca, srv["cert"], srv["key"]))
            Path(f"{dot1x.RUN_DIR}/wpa-{name}.conf").write_text(dot1x.supplicant_conf(name, ident, ca, cert["cert"], cert["key"]))
            started.append(self.spawn("hostapd", None, dot1x.hostapd_argv(port), f"{dot1x.RUN_DIR}/hostapd-{port}.out"))
        self.settle(started, info)
        time.sleep(0.5)
        sup = [self.spawn("wpa_supplicant", p["host"], dot1x.supplicant_argv(p["host"], p["iface"]), f"{dot1x.RUN_DIR}/wpa-{p['host']}.out")
               for p in self.ports.values()]
        self.settle(sup, info)
        self.thread(self._dot1x_loop)

    def dot1x_poll(self):
        """Đọc trạng thái xác thực từ hostapd, mở cổng đã xác thực, chặn lại cổng mất xác thực"""
        for port, p in list(self.ports.items()):
            code, text = self.run(dot1x.sta_argv(p.get("pae") or port))
            stas = dot1x.parse_sta(text) if code == 0 else {}
            ok = any(v.get("authorized") for v in stas.values())
            p["stations"] = stas
            if ok == p["blocked"]:
                if not self._dot1x_block(port, not ok):
                    p["blocked"] = not ok
                    p["since"] = time.time()
                    self.events = (self.events + [{"time": p["since"], "port": port, "host": p["host"],
                                                   "event": "authorized" if ok else "unauthorized"}])[-50:]

    def _dot1x_loop(self):
        """Theo dõi xác thực 802.1X đến khi dừng mạng"""
        while not self.stop_evt.wait(DOT1X_POLL_S):
            try:
                with self.lock:
                    self.dot1x_poll()
            except Exception as e:
                self.info.setdefault("dot1x", {}).setdefault("errors", []).append(f"Theo dõi 802.1X lỗi: {e}")

    def _alive(self, name, ip, port):
        """Máy chủ ip còn nhận kết nối TCP tới cổng port không (thử từ namespace của router name)"""
        code, _ = self.node_run(name, [self.python, "-c", "import socket,sys;socket.create_connection((sys.argv[1],int(sys.argv[2])),"
                                       f"{VIP_TIMEOUT_S}).close()", ip, str(port)])
        return code == 0

    def _holds_gateway(self, name, view, targets):
        """Router dự phòng name đang giữ gateway ảo VRRP của vùng có máy chủ VIP không (chỉ khi đó mới tới thẳng máy chủ)"""
        vips = {z["dev"]: z.get("vip") for z in view.get("zones") or () if z.get("vip")}
        for dev in sorted({t["dev"] for t in targets}):
            if not vips.get(dev):
                return False
            code, text = self.node_run(name, ["ip", "-o", "-4", "addr", "show", "dev", dev])
            if code or f" {vips[dev]}/" not in text:
                return False
        return True

    def vip_check(self):
        """Kiểm tra máy chủ sau VIP (DMZ): máy không nhận kết nối thì bỏ khỏi luật DNAT, sống lại thì đưa vào lại"""
        state = self.info.setdefault("vip", {"routers": {}, "errors": []})
        for s in self.sites().values():
            for name, view in ha.views(s):
                targets = firewall.vip_targets(view)
                if not targets or not self.has(name):
                    continue
                cur = state["routers"].get(name)
                if name != s["router"] and not self._holds_gateway(name, view, targets):
                    state["routers"][name] = {"healthy": [], "down": [], "standby": True, "checked": time.time(),
                                              "changed": (cur or {}).get("changed")}
                    continue
                healthy = {t["ip"] for t in targets if self._alive(name, t["ip"], t["ports"][0])}
                every = {t["ip"] for t in targets}
                if (cur is not None and set(cur["healthy"]) == healthy) or (cur is None and healthy == every):
                    state["routers"][name] = {**(cur or {"changed": None}), "healthy": sorted(healthy),
                                              "down": sorted(every - healthy), "checked": time.time()}
                    continue
                errs = []
                for argv in [["iptables", "-w", "-t", "nat", "-F", "PREROUTING"]] + firewall.vip_nat(view, self.wan, healthy):
                    code, text = self.node_run(name, argv)
                    if code:
                        errs.append(text[:200])
                state["routers"][name] = {"healthy": sorted(healthy), "down": sorted(every - healthy),
                                          "checked": time.time(), "changed": time.time()}
                if errs:
                    state["errors"] = (state["errors"] + errs)[-10:]

    def start_vip_check(self):
        """Kiểm tra máy chủ sau VIP định kỳ đến khi dừng mạng"""
        def loop():
            """Vòng kiểm tra"""
            while not self.stop_evt.wait(VIP_CHECK_S):
                try:
                    with self.lock:
                        self.vip_check()
                except Exception as e:
                    self.info.setdefault("vip", {"routers": {}, "errors": []})["errors"].append(f"Kiểm tra máy chủ VIP lỗi: {e}")
        self.thread(loop)

    def start_l2sec_loop(self, hosts_fn):
        """Định kỳ kiểm tra bảng gắn kết lớp 2 còn khớp với IP / MAC thật của máy"""
        def loop():
            """Vòng kiểm tra"""
            while not self.stop_evt.wait(L2SEC_CHECK_S):
                try:
                    self.resync_l2sec(hosts_fn())
                except Exception as e:
                    self.info.setdefault("l2sec", {}).setdefault("errors", []).append(f"Kiểm tra lại bảng gắn kết lỗi: {e}")
        self.thread(loop)

    def _end(self, proc):
        """Dừng một tiến trình phần mở rộng và bỏ khỏi danh sách theo dõi"""
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except (OSError, subprocess.TimeoutExpired):
                proc.kill()
        self.procs.remove(proc)

    def forget(self, name):
        """Dừng mọi tiến trình phần mở rộng chạy trên nút name (chi nhánh vừa đóng)"""
        for p in [p for p in self.procs if p.netlab_node == name]:
            self._end(p)
        self.bird_nodes.discard(name)
        self.steer_nodes.discard(name)

    def forget_switch(self, name):
        """Switch tiếp nhận sắp gỡ khỏi mạng: xóa meter Storm Control của nó, lần áp dụng sau cài lại toàn bộ luật lớp 2"""
        with self.lock:
            mine = [k for k in self.storm if k[0] == name]
            for k in mine:
                v = self.storm.pop(k)
                if v.get("sdn") and self.sdn is not None and name in self.net:
                    self.sdn.run(onos.del_meter(onos.device_id(self.net.get(name).dpid), v["meter"]))
            self.l2_ovs.discard(name)
            if any(b["switch"] == name for b in self.l2_applied or ()):
                self.l2_applied = None
        with self.guard_lock:
            for seen in (self.storm_prev, self.storm_hits):
                for k in [k for k in seen if k[0] == name]:
                    del seen[k]

    def segment_vrrp(self, site, vips, restart=False, restore=None):
        """Chạy, nạp lại hoặc dừng keepalived giữ gateway ảo của LAN / VLAN do intent tạo trên các switch lõi -> {errors, changes}; None nếu chưa cài keepalived"""
        if shutil.which("keepalived") is None:
            return None
        out, live = {"errors": [], "changes": []}, {}
        os.makedirs(ha.RUN_DIR, exist_ok=True)
        order = sorted(vips, key=lambda n: not l3core.is_master(site, n))
        for name in reversed(order):
            proc = next((p for p in self.procs if p.netlab_kind == SEG_VRRP and p.netlab_node == name), None)
            if proc is not None and (restart or not vips[name] or proc.poll() is not None):
                self._end(proc)
                proc = None
                out["changes"].append(f"# {name}: dừng keepalived của gateway ảo do intent tạo")
            live[name] = proc
        for name in (n for n in order if vips[n]):
            seg, proc, items = l3core.seg_name(name), live[name], vips[name]
            base = ha.paths(seg)["keepalived"]
            conf, what = l3core.seg_keepalived_conf(site, name, items), ", ".join(ip for ip, _ in items)
            Path(l3core.restore_path(name)).write_text(l3core.restore_script((restore or {}).get(name) or ()))
            if proc is not None and proc.netlab_conf == conf:
                continue
            script = l3core.follow_script(site, name)
            if script:
                Path(l3core.follow_path(name)).write_text(script)
                os.chmod(l3core.follow_path(name), 0o755)
            Path(f"{base}.conf").write_text(conf)
            if proc is not None:
                proc.send_signal(signal.SIGHUP)
                out["changes"].append(f"# {name}: nạp lại keepalived của gateway ảo do intent tạo ({what})")
            else:
                proc = self.spawn(SEG_VRRP, name, ha.keepalived_argv(seg), f"{base}.out")
                self.settle([proc], out)
                out["changes"].append(f"# {name}: chạy keepalived của gateway ảo do intent tạo ({what})")
            proc.netlab_conf = conf
        return out

    def refresh_routing(self, gone=(), overlay=True):
        """Viết lại và nạp lại cấu hình BIRD, IPsec khi mở / đóng chi nhánh hoặc đổi dải LAN của intent lúc mạng đang chạy -> cảnh báo"""
        warnings = []
        for name in gone:
            self.forget(name)
        info = self.info.get("routing") or {}
        if info.get("bird"):
            pair_nodes = ({n for s in self.sites().values() if s.get("ha") for n, _ in ha.views(s)}
                          | {c["name"] for s in self.sites().values() for c in l3core.cores_of(s)})
            plan = self.bird_plan()
            new = []
            for node, item in plan.items():
                if not self.has(node) or (node in pair_nodes and node not in self.bird_nodes):
                    continue
                base = ha.paths(node)["bird"]
                wrong = self.write_bird(node, item, warnings)
                if wrong is not None:
                    warnings.append(f"{node}: cấu hình BIRD mới sai, giữ cấu hình cũ: {wrong[-200:]}")
                    continue
                if node in self.bird_nodes:
                    code, text = self.node_run(node, ha.birdc_argv(node, "configure"))
                    if code != 0:
                        warnings.append(f"{node}: birdc configure lỗi: {text[-200:]}")
                else:
                    new.append(self.spawn("bird", node, ha.bird_argv(node), f"{base}.out"))
            box = {"errors": []}
            self.bird_nodes |= {p.netlab_node for p in self.settle(new, box)}
            warnings += box["errors"]
            info["nodes"] = {n: plan[n]["kind"] for n in routing.sort_nodes(self.bird_nodes) if n in plan}
            self.hand_over_steering()
        if self.overlay and overlay:
            try:
                n = self.overlay.refresh()
                self.info.setdefault("ipsec", {}).update(pairs=len(ipsec.pairs(self.wan)), encrypted=n)
            except Exception as e:
                warnings.append(f"IPsec: {e}")
        return warnings

    def stop(self):
        """Dừng mọi tiến trình và luồng của phần mở rộng, gỡ flow lớp 2 / 802.1X và meter Storm Control trên ONOS, trả lại cài đặt nhật ký của kernel"""
        self.stop_evt.set()
        if self.sdn is not None:
            for app in (l2sec.APP, dot1x.APP):
                try:
                    self.onos_clear(app)
                except Exception:
                    pass
            if self.storm_clean:
                try:
                    self._drop_storm_meters()
                except Exception:
                    pass
        for p in self.procs:
            if p.poll() is None:
                try:
                    p.terminate()
                except OSError:
                    pass
        deadline = time.time() + 3
        for p in self.procs:
            try:
                p.wait(timeout=max(0.1, deadline - time.time()))
            except subprocess.TimeoutExpired:
                p.kill()
        self.procs = []
        for p in self.ports.values():
            if p.get("pae_index") is not None:
                for argv in dot1x.pae_del(p["pae_index"]):
                    try:
                        self.run(argv)
                    except Exception:
                        pass
        if self.nf_prev is not None:
            try:
                NF_LOG.write_text(self.nf_prev)
            except OSError:
                pass

    def routing_view(self):
        """Trạng thái BFD / BGP / OSPF của từng nút chạy BIRD và số tuyến BIRD đưa vào bảng định tuyến"""
        out = []
        for name in routing.sort_nodes(self.bird_nodes):
            if not self.has(name):
                continue
            kind = self.info.get("routing", {}).get("nodes", {}).get(name)
            _, prot = self.node_run(name, ha.birdc_argv(name, "show", "protocols"))
            _, bfd = self.node_run(name, ha.birdc_argv(name, "show", "bfd", "sessions"))
            _, routes = self.node_run(name, ["ip", "-4", "route", "show", "proto", "bird"])
            out.append(routing.describe(name, kind, routing.parse_protocols(prot), routing.parse_bfd(bfd),
                                        [r for r in routes.splitlines() if r.strip()]))
        return {"nodes": out, "info": self.info.get("routing")}

    def ipsec_view(self):
        """Trạng thái mã hóa overlay"""
        if not self.overlay:
            return {"enabled": False, "info": self.info.get("ipsec")}
        return {"enabled": True, **self.overlay.view()}

    def syslog_view(self, limit=200, query=None, src=None, min_sev=None):
        """Các dòng nhật ký mới nhất máy chủ Syslog đã nhận"""
        if not self.syslog:
            return {"collector": None, "rows": []}
        rows = apps.read_syslog(self.syslog["node"], limit=limit, query=query, src=src, min_sev=min_sev)
        names = {t["ip"]: n for n, t in mgmt.targets(self.wan).items()}
        return {"collector": self.syslog, "rows": rows, "names": names}

    def guard_ports(self, hosts):
        """Cổng access nối máy trạm trên switch chạy RSTP, nơi BPDU Guard canh: {tên cổng phía switch: {switch, port, iface, host, label}}"""
        stp = {s.name for s in mn_adapter.stp_switches(self.net)}
        out = {}
        for h in hosts:
            edge = self._edge_of(h)
            if edge is None:
                continue
            sw, peer = edge
            if sw.name in stp and peer in sw.ports:
                out[peer.name] = {"switch": sw.name, "port": sw.ports[peer], "iface": peer.name, "host": h["name"],
                                  "label": self.labels.get(h["name"])}
        return out

    def _guard_event(self, event, d, text):
        """Ghi một sự kiện BPDU Guard / Storm Control vào nhật ký ngắn của trang Bảo mật cổng"""
        self.guard_log.append({"time": time.time(), "event": event, "switch": d.get("switch"), "iface": d.get("iface"),
                               "host": d.get("host"), "text": text})
        del self.guard_log[:-GUARD_LOG]

    def bpdu_poll(self, hosts):
        """Một vòng BPDU Guard: cổng biên nhận thêm BPDU thì khóa cổng (err-disable), hết thời gian khóa thì tự mở lại -> các cổng vừa khóa"""
        ports = self.guard_ports(hosts)
        if not ports and not self.err_disabled:
            return []
        code, text = self.run(["ovs-vsctl", "--format=json", "--columns=name,rstp_statistics", "list", "Port"])
        if code:
            raise ValueError(f"không đọc được bộ đếm BPDU: {text[:200]}")
        rx, now, hit = l2sec.rstp_rx(text), time.time(), []
        with self.guard_lock:
            for name, p in ports.items():
                n = rx.get(name)
                if n is None:
                    continue
                last = self.bpdu_seen.get(name)
                self.bpdu_seen[name] = n
                if last is not None and n > last and name not in self.err_disabled:
                    code, text = self.run(["ip", "link", "set", "dev", name, "down"])
                    d = {**p, "since": now, "until": now + BPDU_RECOVER_S if BPDU_RECOVER_S else None, "bpdus": n - last,
                         "error": text[:200] if code else None}
                    self.err_disabled[name] = d
                    self._guard_event("bpdu", d, f"nhận {n - last} BPDU trên cổng biên, khóa cổng"
                                      + (f" (lỗi tắt cổng: {text[:120]})" if code else ""))
                    hit.append(name)
            due = [name for name, d in self.err_disabled.items() if d.get("until") and now >= d["until"]]
        for name in due:
            self.reopen_port(name, auto=True)
        self.info.setdefault("guard", {})["ports"] = len(ports)
        return hit

    def reopen_port(self, name, auto=False):
        """Mở lại cổng BPDU Guard đã khóa (bằng tay hoặc tự mở khi hết thời gian khóa) -> trạng thái cổng"""
        with self.guard_lock:
            d = self.err_disabled.get(name)
            if d is None:
                raise ValueError(f"Cổng {name} không bị BPDU Guard khóa")
            code, text = self.run(["ip", "link", "set", "dev", name, "up"])
            if code:
                raise ValueError(f"Không mở lại được cổng {name}: {text[:200]}")
            del self.err_disabled[name]
            self._guard_event("reopen", d, f"tự mở lại sau {int(BPDU_RECOVER_S)} giây khóa" if auto else "mở lại bằng tay")
        return {"port": name, "switch": d["switch"], "host": d["host"], "reopened": True}

    def storm_stats(self):
        """{(switch, cổng): {meter, seen, dropped}} bộ đếm meter Storm Control, đọc thẳng từ switch; switch ONOS không đọc được thì hỏi ONOS"""
        out = {}
        for sw in sorted({k[0] for k in self.storm}, key=services._natural):
            code, text = self.run(l2sec.ovs_meter_stats(sw))
            st = l2sec.parse_meter_stats(text) if code == 0 else {}
            for (s, port), v in self.storm.items():
                if s == sw and v["meter"] in st:
                    out[(s, port)] = {"meter": v["meter"], "seen": st[v["meter"]][0], "dropped": st[v["meter"]][1]}
        sdn = {k: v for k, v in self.storm.items() if v.get("sdn") and k not in out}
        if sdn and self.sdn is not None:
            code, text = self.sdn.run(onos.meters_argv())
            meters = onos.parse_meters(text) if code == 0 else {}
            for (sw, port), v in sdn.items():
                m = meters.get((onos.device_id(self.net.get(sw).dpid), str(v["meter"]))) if sw in self.net else None
                if m:
                    seen, dropped = l2sec.onos_meter_counts(m)
                    out[(sw, port)] = {"meter": v["meter"], "seen": seen, "dropped": dropped}
        return out

    def storm_poll(self):
        """Một vòng theo dõi bão: cổng có thêm gói bị meter hủy thì ghi nhận đang có bão, yên STORM_QUIET_S giây thì coi là hết"""
        stats, now = self.storm_stats(), time.time()
        with self.guard_lock:
            for k, st in stats.items():
                prev = self.storm_prev.get(k)
                self.storm_prev[k] = st["dropped"]
                if prev is None or st["dropped"] <= prev:
                    continue
                hit = self.storm_hits.get(k)
                if hit is None:
                    meta = self.storm.get(k, {})
                    hit = self.storm_hits[k] = {"switch": k[0], "port": k[1], "iface": meta.get("iface"), "host": meta.get("host"),
                                                "label": meta.get("label"), "since": now, "dropped": 0}
                    self._guard_event("storm", hit, f"bão broadcast: meter hủy gói vượt {l2sec.STORM_PPS} gói/giây")
                hit["dropped"] += st["dropped"] - prev
                hit["last"] = now
            for k, hit in list(self.storm_hits.items()):
                if now - hit["last"] >= STORM_QUIET_S:
                    del self.storm_hits[k]
                    self._guard_event("storm_end", hit, f"hết bão, meter đã hủy {hit['dropped']} gói")

    def start_guard_loop(self, hosts_fn):
        """BPDU Guard (GUARD_POLL_S giây một lần) và theo dõi bão broadcast (STORM_EVERY vòng một lần) ở luồng nền"""
        info = self.info.setdefault("guard", {"ports": 0, "error": None})
        errs = {}

        def loop():
            """Vòng canh cổng"""
            n = 0
            while not self.stop_evt.wait(GUARD_POLL_S):
                n += 1
                for name, on, fn in (("BPDU Guard", BPDU_GUARD, lambda: self.bpdu_poll(hosts_fn())),
                                     ("Storm Control", bool(self.storm) and n % STORM_EVERY == 0, self.storm_poll)):
                    if not on:
                        continue
                    try:
                        fn()
                        errs.pop(name, None)
                    except Exception as e:
                        errs[name] = f"{name}: {e}"[:300]
                info["error"] = "; ".join(errs.values()) or None
        self.thread(loop)

    def guard_view(self):
        """Trạng thái BPDU Guard, Storm Control, cách ly VLAN khách (không gọi ONOS) cho trang Bảo mật cổng và vòng cảnh báo"""
        with self.guard_lock:
            disabled = [dict(d) for d in self.err_disabled.values()]
            storms = [dict(h) for h in self.storm_hits.values()]
            events = [dict(e) for e in reversed(self.guard_log)]
        info = self.info.get("guard") or {}
        return {"bpdu": {"enabled": BPDU_GUARD, "ports": info.get("ports", 0), "recover_s": BPDU_RECOVER_S, "disabled": disabled},
                "storm": {"enabled": bool(self.storm), "pps": l2sec.STORM_PPS, "ports": len(self.storm), "active": storms},
                "isolation": {"enabled": l2sec.ISOLATE, "vlan": l2sec.GUEST_VLAN, "ports": self.l2_guests},
                "events": events, "error": info.get("error")}

    def l2sec_view(self, hosts):
        """Bảng gắn kết lớp 2 kèm số gói hợp lệ / giả mạo bị chặn trên từng cổng, trạng thái BPDU Guard / Storm Control / cách ly khách"""
        binds = self.bindings(hosts)
        off = set(() if self.storm else l2sec.STORM_KINDS) | (set() if l2sec.ISOLATE else {"isolate"})
        return {"rules": [{"kind": k, "name": n, "priority": l2sec.PRIO[k]} for k, n in l2sec.RULES if k not in off],
                "bindings": l2sec.summarize(binds, self.l2_counters(), self.storm_stats()), "info": self.info.get("l2sec"),
                "guard": self.guard_view()}

    def _probe(self, host, argv):
        """Chạy svc_probe.py trên máy host -> kết quả JSON, lỗi thì ValueError"""
        out, err, _ = self.net.get(host).pexec([self.python, "-I", str(SPOOF)] + argv)
        try:
            res = json.loads((out or "").strip().splitlines()[-1])
        except (ValueError, IndexError):
            raise ValueError(f"Không chạy được phép thử trên {host}: {(err or out or '').strip()[:300]}") from None
        if res.get("error"):
            raise ValueError(f"{host}: {res['error']}")
        return res

    def _test_bpdu(self, host, hosts):
        """Máy host gửi BPDU như một switch lạ cắm vào cổng; chờ BPDU Guard khóa cổng"""
        if not BPDU_GUARD:
            raise ValueError("BPDU Guard đang tắt (NETLAB_BPDU_GUARD=0)")
        p = next((v for v in self.guard_ports(hosts).values() if v["host"] == host), None)
        if p is None:
            raise ValueError(f"{host} không nối cổng access của switch chạy RSTP (BPDU Guard canh cổng máy trạm ở trụ sở và CN3)")
        if p["iface"] in self.err_disabled:
            raise ValueError(f"Cổng {p['iface']} đang bị BPDU Guard khóa; mở lại cổng trước khi thử")
        before = self.bpdu_seen.get(p["iface"], 0)
        res = self._probe(host, ["bpdu", self.net.get(host).defaultIntf().name, "3"])
        waited = 0.0
        while waited < 20 and p["iface"] not in self.err_disabled:
            time.sleep(1)
            waited += 1
        d = self.err_disabled.get(p["iface"])
        return {"host": host, "kind": "bpdu", "switch": p["switch"], "port": p["port"], "iface": p["iface"], "before": before,
                "after": self.bpdu_seen.get(p["iface"], before), "blocked": d is not None, "sent": res.get("sent", 0),
                "waited_s": waited, "until": d.get("until") if d else None}

    def _test_storm(self, host, hosts):
        """Máy host phát dồn dập khung broadcast như khi mạng có vòng lặp; xem meter Storm Control hủy phần vượt ngưỡng"""
        b = next((x for x in self.bindings(hosts) if x["host"] == host), None)
        if not b:
            raise ValueError(f"{host} không nằm trên cổng được bảo vệ lớp 2")
        k = (b["switch"], b["port"])
        if k not in self.storm:
            raise ValueError("Storm Control chưa bật trên cổng này" + ("" if l2sec.STORM_PPS else " (NETLAB_STORM_PPS=0)"))
        before = (self.storm_stats().get(k) or {}).get("dropped", 0)
        res = self._probe(host, ["storm", self.net.get(host).defaultIntf().name, str(STORM_TEST_FRAMES)])
        after, waited = before, 0.0
        while waited < (25 if b["sdn"] else 3):
            time.sleep(1)
            waited += 1
            after = (self.storm_stats().get(k) or {}).get("dropped", 0)
            if after > before:
                break
        return {"host": host, "kind": "storm", "switch": b["switch"], "port": b["port"], "before": before, "after": after,
                "blocked": after > before, "sent": res.get("sent", 0), "waited_s": waited, "pps": l2sec.STORM_PPS}

    def _test_guest(self, host, hosts):
        """Máy khách host ping một máy khách khác cùng VLAN khách; cách ly đúng thì không thông và bộ đếm luật cách ly tăng"""
        binds = self.bindings(hosts)
        b = next((x for x in binds if x["host"] == host), None)
        if not b or b.get("vlan") != l2sec.GUEST_VLAN:
            raise ValueError(f"{host} không phải máy trong VLAN khách {l2sec.GUEST_VLAN}")
        macs = l2sec.guest_peers(binds).get((b["switch"], b["port"]))
        if not macs:
            raise ValueError("Cách ly VLAN khách đang tắt (NETLAB_GUEST_ISOLATION=0)" if not l2sec.ISOLATE
                             else "Không có máy khách khác cùng campus để thử")
        other = next(x for x in binds if x["mac"] == macs[0])
        keys = ((b["switch"], b["port"]), (other["switch"], other["port"]))

        def count():
            """Tổng số gói luật cách ly đã chặn ở cổng hai máy"""
            c = self.l2_counters()
            return sum(c.get(k, {}).get("isolate", 0) for k in keys)

        before = count()
        node = self.net.get(host)
        node.pexec(["ip", "neigh", "flush", "to", other["ip"]])
        out, _, _ = node.pexec(["ping", "-c", "3", "-W", "1", other["ip"]])
        m = re.search(r"(\d+)% packet loss", out or "")
        loss = int(m.group(1)) if m else None
        after, waited = before, 0.0
        while waited < (12 if b["sdn"] else 2):
            time.sleep(1)
            waited += 1
            after = count()
            if after > before:
                break
        return {"host": host, "kind": "guest", "target": other["host"], "target_ip": other["ip"], "switch": b["switch"],
                "port": b["port"], "before": before, "after": after, "loss": loss, "blocked": loss == 100 and after > before,
                "sent": 3, "waited_s": waited}

    def l2sec_test(self, host, kind, hosts):
        """Thử an ninh lớp 2 từ host: gói giả mạo (ARP, IP nguồn giả, máy chủ DHCP giả), BPDU, bão broadcast, gọi máy khách khác"""
        extra = {"bpdu": self._test_bpdu, "storm": self._test_storm, "guest": self._test_guest}
        if kind in extra:
            return extra[kind](host, hosts)
        binds = {b["host"]: b for b in self.bindings(hosts)}
        b = binds.get(host)
        if not b:
            raise ValueError(f"{host} không nằm trên cổng được bảo vệ lớp 2")
        key = {"arp": "arp_drop", "ip": "ip_drop", "dhcp": "dhcp_guard"}.get(kind)
        if not key:
            raise ValueError("Loại thử phải là arp, ip, dhcp, bpdu, storm hoặc guest")
        before = self.l2_counters().get((b["switch"], b["port"]), {}).get(key, 0)
        iface = self.net.get(host).defaultIntf().name
        argv = {"arp": ["spoof-arp", iface, "10.6.255.250"], "ip": ["spoof-ip", iface, "10.6.255.251", "10.6.10.101"],
                "dhcp": ["rogue-dhcp", iface]}[kind]
        res = self._probe(host, argv)
        after, waited = before, 0.0
        while waited < (12 if b["sdn"] else 2):
            time.sleep(1)
            waited += 1
            after = self.l2_counters().get((b["switch"], b["port"]), {}).get(key, 0)
            if after > before:
                break
        return {"host": host, "kind": kind, "switch": b["switch"], "port": b["port"], "before": before, "after": after,
                "blocked": after > before, "sent": res.get("sent", 0), "waited_s": waited}

    def dot1x_view(self):
        """Trạng thái 802.1X từng cổng và các lần đổi trạng thái gần nhất"""
        rows = [{**p, "port": port} for port, p in sorted(self.ports.items())]
        return {"ports": rows, "events": list(reversed(self.events)), "info": self.info.get("dot1x")}

    def dot1x_action(self, host, action):
        """Đăng xuất / đăng nhập lại 802.1X trên máy (wpa_cli logoff / logon)"""
        p = next((p for p in self.ports.values() if p["host"] == host), None)
        if not p:
            raise ValueError(f"{host} không chạy 802.1X")
        if action not in ("logoff", "logon", "reauthenticate"):
            raise ValueError("Thao tác phải là logoff, logon hoặc reauthenticate")
        code, text = self.node_run(host, dot1x.wpa_cli_argv(host, p["iface"], action))
        time.sleep(DOT1X_POLL_S + 1)
        with self.lock:
            self.dot1x_poll()
        return {"host": host, "action": action, "success": code == 0, "output": text[-300:], "blocked": p["blocked"]}

    def snmp_poll(self, rname, src=None):
        """Máy quản trị (NOC) đọc SNMPv3 của router: thông tin hệ thống và bảng cổng"""
        if not self.snmp:
            raise ValueError(mgmt.NO_SNMPD)
        t = mgmt.targets(self.wan).get(rname)
        if not t:
            raise ValueError(f"{rname} không phải router biên")
        src = src or self.info.get("mgmt", {}).get("noc")
        if not self.has(src):
            raise ValueError("Mạng không có máy quản trị (NOC) để hỏi SNMP")
        t0 = time.time()
        code, text = self.node_run(src, mgmt.snmpget_argv(t["ip"], self.snmp))
        if code != 0:
            return {"router": rname, "ip": t["ip"], "src": src, "success": False, "error": text[-300:]}
        tables = {}
        for col, oid in mgmt.IF_OIDS.items():
            c, out = self.node_run(src, mgmt.snmpwalk_argv(t["ip"], self.snmp, oid))
            tables[col] = mgmt.parse_values(out) if c == 0 else {}
        return {"router": rname, "ip": t["ip"], "src": src, "success": True, "ms": round((time.time() - t0) * 1000),
                "system": mgmt.system_view(mgmt.parse_values(text)), "interfaces": mgmt.interfaces_view(tables)}

    def ssh_check(self, rname, src):
        """Thử SSH vào router từ một máy (máy quản trị được vào, máy thường bị CoPP chặn)"""
        t = mgmt.targets(self.wan).get(rname)
        if not t:
            raise ValueError(f"{rname} không phải router biên")
        if not self.has(src):
            raise ValueError(f"Không có máy {src}")
        if not os.path.exists(mgmt.KEY):
            raise ValueError(mgmt.NO_SSHD)
        t0 = time.time()
        code, text = self.node_run(src, mgmt.ssh_argv(t["ip"], "ip -br -4 addr"))
        return {"router": rname, "ip": t["ip"], "src": src, "success": code == 0, "ms": round((time.time() - t0) * 1000),
                "output": text[-800:]}

    def qos_view(self):
        """Thống kê từng lớp hàng đợi HTB trên đường hầm GRE"""
        rows = []
        for t in (self.info.get("qos") or {}).get("tunnels", []):
            if not self.has(t["router"]):
                continue
            code, text = self.node_run(t["router"], wanqos.stats_argv(t["dev"]))
            stats = wanqos.parse_stats(text) if code == 0 else {}
            rows.append({**t, "classes": wanqos.by_class(stats), "sites": wanqos.by_site(stats, t.get("sites"))})
        q = self.info.get("qos") or {}
        return {"tunnels": rows, "classes": q.get("classes", []), "errors": q.get("errors", [])}

    def server_for(self, app):
        """Máy chủ chạy ứng dụng app (web, mail, ntp...), ưu tiên máy ở site trung tâm -> spec (không có mật khẩu)"""
        hub = next((r.get("site") for r in (self.roles.get("routers") or {}).values() if r.get("hub")), None)
        running = (self.info.get("apps") or {}).get("running", ())

        def rank(item):
            """Máy ở site trung tâm trước, rồi theo tên máy"""
            n, spec = item
            try:
                away = firewall.site_of_ip(self.sites(), str(spec.get("ip", "")).split("/")[0]) != hub
            except ValueError:
                away = True
            return away, services._natural(n)
        return next((spec for n, spec in sorted(self.servers.items(), key=rank) if app in spec.get("apps", ()) and n in running), None)

    def servers_view(self):
        """Danh sách máy chủ ứng dụng: máy, tên, IP, ứng dụng, cổng, có TLS không, đang chạy không"""
        running = set((self.info.get("apps") or {}).get("running", ()))
        return [{"node": n, "name": s["name"], "title": s.get("title"), "ip": s["ip"], "apps": s.get("apps", []),
                 "labels": [apps.APP_LABELS.get(a, a) for a in s.get("apps", [])],
                 "ports": [f"{proto}/{port}" for proto, port in apps.ports_of(s.get("apps", []))],
                 "tls": bool(s.get("cert")), "running": n in running}
                for n, s in sorted(self.servers.items(), key=lambda x: services._natural(x[0]))]

    def mail_login(self):
        """Một tài khoản hộp thư thử nghiệm (cho phép thử SMTP / IMAP từ trang Kiểm tra kết nối)"""
        user = next(iter(sorted(self.mail)), None)
        return (user, self.mail[user]) if user else (None, None)

    def conntrack_stats(self, name):
        """Số phiên trong bảng của conntrackd trên router name"""
        if not self.has(name) or not shutil.which("conntrackd"):
            return None
        code, text = self.node_run(name, ha.conntrackd_stats_argv(name))
        return ha.parse_conntrackd_stats(text) if code == 0 else None

    def summary(self):
        """Toàn bộ thông tin các phần mở rộng (cho trang xem chi tiết)"""
        return json.loads(json.dumps(self.info, default=str))

    def brief(self):
        """Tóm tắt ngắn các phần mở rộng cho trạng thái agent: phần nào chạy, bao nhiêu, lỗi đầu tiên"""
        i = self.info
        out = {"bird": len(self.bird_nodes), "conntrackd": bool((i.get("conntrack") or {}).get("sites")),
               "apps": len((i.get("apps") or {}).get("running") or ()), "syslog": (self.syslog or {}).get("ip"),
               "shippers": len((i.get("logs") or {}).get("routers") or ()), "ipsec": (i.get("ipsec") or {}).get("encrypted", 0),
               "ipsec_pairs": (i.get("ipsec") or {}).get("pairs", 0), "qos": len((i.get("qos") or {}).get("tunnels") or ()),
               "ssh": sum(r.get("ssh", False) for r in ((i.get("mgmt") or {}).get("routers") or {}).values()),
               "snmp": sum(r.get("snmp", False) for r in ((i.get("mgmt") or {}).get("routers") or {}).values()),
               "l2sec": (i.get("l2sec") or {}).get("ports", 0), "dot1x": len(self.ports)}
        out["errors"] = {k: v["errors"][0] for k, v in i.items() if isinstance(v, dict) and v.get("errors")}
        return out
