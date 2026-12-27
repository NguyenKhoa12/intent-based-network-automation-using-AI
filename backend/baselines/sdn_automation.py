#!/usr/bin/env python3
import argparse
import base64
import csv
import getpass
import itertools
import json
import os
import select
import signal
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from faults import Api  # noqa: E402

APP = "org.netlab.sdnauto"
ACL_PRIORITY = 40000
LIVE_FILE = Path(os.environ.get("LIVE_STATE_FILE", "/tmp/mininet_live.json"))
ENV_FILE = os.environ.get("ONOS_ENV_FILE", "/etc/netlab/onos.env")
DEFAULT_URL = "http://127.0.0.1:8181/onos/v1"
ADDED_TIMEOUT = 15
GONE = ("PENDING_REMOVE", "REMOVED")
KEEP_MINUTES = 60
MODEL = "SDN Automation"
CSV_FIELDS = ["time", "model", "scenario", "network", "run", "deploy_ms", "commands", "errors", "passed", "total",
              "accuracy", "verify_ms"]


def say(msg):
    """In một dòng tiến trình; cửa sổ lệnh đã đóng thì bỏ qua để việc trả lại cấu hình không bị cắt ngang"""
    try:
        print(msg, flush=True)
    except OSError:
        pass


def load_scenario(path):
    """Đọc và kiểm tra hình thức file kịch bản (chỉ hình thức: mô hình này không kiểm tra nghiệp vụ)."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    vlans, blocks = data.get("vlans", []), data.get("blocks", [])
    if not isinstance(vlans, list) or not isinstance(blocks, list) or not (vlans or blocks):
        raise ValueError("Kịch bản cần danh sách vlans và/hoặc blocks")
    for v in vlans:
        if not isinstance(v.get("vlan"), int) or not isinstance(v.get("hosts"), list) or not v["hosts"]:
            raise ValueError(f"Mục VLAN sai dạng: {v}")
    for b in blocks:
        if not (isinstance(b, list) and len(b) == 2 and all(isinstance(x, str) for x in b)):
            raise ValueError(f"Mục chặn sai dạng (cần [nguồn, đích]): {b}")
    data.setdefault("name", Path(path).stem)
    return data


def hosts_of(sc):
    """Mọi host nhắc tới trong kịch bản, giữ thứ tự xuất hiện."""
    out = []
    for h in [h for v in sc.get("vlans", []) for h in v["hosts"]] + [h for b in sc.get("blocks", []) for h in b]:
        if h not in out:
            out.append(h)
    return out


def expected_pairs(sc):
    """[(nguồn, đích, mong đợi thông)] cho mọi cặp máy suy ra được từ kịch bản: thông khi cùng VLAN mới và không bị chặn"""
    vlan = {h: v["vlan"] for v in sc.get("vlans", []) for h in v["hosts"]}
    blocked = {frozenset(b) for b in sc.get("blocks", [])}
    out = []
    for a, b in itertools.permutations(hosts_of(sc), 2):
        stop = frozenset((a, b)) in blocked
        if stop or a in vlan or b in vlan:
            out.append((a, b, not stop and vlan.get(a) == vlan.get(b)))
    return out


def read_live(path=LIVE_FILE):
    """Trạng thái mạng do runner.py ghi mỗi giây -> {hosts: máy, switches: switch, links: liên kết giữa hai switch, state}"""
    try:
        state = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError(f"Không đọc được trạng thái mạng {path}: chưa có mạng nào đang chạy?")
    nodes = {n["id"]: n for n in state.get("nodes", [])}
    switches = {n["id"]: {"dpid": n.get("dpid"), "sdn": n.get("sdn") == "onos"} for n in nodes.values()
                if n["type"] == "switch"}
    hosts = {n["id"]: {"ip": (n.get("ip") or "").split("/")[0] or None, "switch": None, "port": None}
             for n in nodes.values() if n["type"] == "host"}
    links = []
    for l in state.get("links", []):
        if l.get("kind") == "control":
            continue
        a, b = l["source"], l["target"]
        if a in switches and b in switches and l.get("iface") and l.get("iface2") and l.get("up", True):
            links.append((a, l["iface"], b, l["iface2"]))
        for h, s in ((a, b), (b, a)):
            if h in hosts and s in switches and hosts[h]["port"] is None:
                hosts[h].update(switch=s, port=l.get("iface"))
    return {"hosts": hosts, "switches": switches, "links": links, "state": state}


def device_id(dpid):
    """DPID -> mã thiết bị ONOS (of:...)"""
    return "of:" + str(dpid).lower().rjust(16, "0")


def _env(name, default=None):
    """Đọc biến môi trường, không có thì đọc từ file env"""
    if os.environ.get(name):
        return os.environ[name]
    try:
        for line in Path(ENV_FILE).read_text(encoding="utf-8").splitlines():
            k, sep, v = line.strip().partition("=")
            if sep and not k.startswith("#") and k.strip() == name:
                return v.strip().strip('"').strip("'")
    except OSError:
        pass
    return default


class Onos:
    def __init__(self, url, user, password):
        """Kết nối REST ONOS bằng Basic Auth"""
        self.url = url.rstrip("/")
        self.auth = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()

    @classmethod
    def from_env(cls):
        """Tạo kết nối ONOS từ biến môi trường / file env"""
        user, password = _env("ONOS_USER"), _env("ONOS_PASSWORD")
        if not user or not password:
            raise ValueError(f"Thiếu ONOS_USER / ONOS_PASSWORD (biến môi trường hoặc {ENV_FILE})")
        return cls(_env("ONOS_URL", DEFAULT_URL), user, password)

    def __call__(self, method, path, body=None):
        """Gọi REST ONOS -> (mã HTTP, nội dung)"""
        req = urllib.request.Request(self.url + path, data=json.dumps(body).encode() if body is not None else None,
                                     method=method)
        req.add_header("Authorization", self.auth)
        req.add_header("Accept", "application/json")
        if body is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, r.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as e:
            return 0, f"không kết nối được ONOS: {getattr(e, 'reason', e)}"


def drop_flow(src_ip, dst_ip):
    """Flow ONOS chặn IPv4 từ src tới dst"""
    return {"priority": ACL_PRIORITY, "isPermanent": True, "timeout": 0,
            "selector": {"criteria": [{"type": "ETH_TYPE", "ethType": "0x800"},
                                      {"type": "IPV4_SRC", "ip": f"{src_ip}/32"},
                                      {"type": "IPV4_DST", "ip": f"{dst_ip}/32"}]},
            "treatment": {"instructions": []}}


def run_cmd(argv):
    """Chạy một lệnh trên máy (không qua shell) -> (mã thoát, kết quả hoặc lỗi)."""
    try:
        r = subprocess.run(argv, capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    return r.returncode, (r.stdout if r.returncode == 0 else (r.stderr or r.stdout)).strip()


def read_ports(run=run_cmd):
    """VLAN đang cấu hình trên mọi cổng OVS: {cổng: {tag: số hoặc None, trunks: [số], rỗng là mọi VLAN}}"""
    code, out = run(["ovs-vsctl", "--format=json", "--columns=name,tag,trunks", "list", "Port"])
    if code:
        raise ValueError(f"Không đọc được VLAN của các cổng: {out}")

    def nums(v):
        """Giá trị OVSDB (một số hoặc ["set", [...]]) -> danh sách số"""
        return sorted(v[1]) if isinstance(v, list) else [v]

    return {name: {"tag": next(iter(nums(tag)), None), "trunks": nums(trunks)} for name, tag, trunks in json.loads(out)["data"]}


def restore_cmd(port, old):
    """Lệnh đưa VLAN của một cổng về đúng như lúc đầu"""
    tag = ["set", "port", port, f"tag={old['tag']}"] if old["tag"] is not None else ["clear", "port", port, "tag"]
    trunks = ["set", "port", port, "trunks=" + ",".join(map(str, old["trunks"]))] if old["trunks"] else ["clear", "port", port, "trunks"]
    return ["ovs-vsctl", *tag, "--", *trunks]


def shielded(fn):
    """Chạy fn mà không để Ctrl+C hay việc đóng cửa sổ lệnh cắt ngang"""
    old = {s: signal.signal(s, signal.SIG_IGN) for s in (getattr(signal, n, None) for n in ("SIGINT", "SIGTERM", "SIGHUP")) if s}
    try:
        return fn()
    finally:
        for s, h in old.items():
            signal.signal(s, h)


def host_pid(name, proc=Path("/proc")):
    """PID shell của host Mininet"""
    for p in proc.iterdir():
        if not p.name.isdigit():
            continue
        try:
            args = (p / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        args = [a.decode(errors="replace") for a in args if a]
        if args and args[-1] == f"mininet:{name}" and "bash" in args[0]:
            return int(p.name)
    return None


def ping(src, dst_ip, tries, run=None, pid_of=None):
    """Ping một lần (thử lại tries lần) từ namespace của host src -> thông hay không."""
    run, pid_of = run or run_cmd, pid_of or host_pid
    pid = pid_of(src)
    if pid is None:
        return False
    for _ in range(tries):
        code, _out = run(["nsenter", "-t", str(pid), "-n", "ping", "-c", "1", "-W", "1", dst_ip])
        if code == 0:
            return True
    return False


class Run:
    def __init__(self, sc, net, onos, run=None, ping_fn=None, log=say):
        """Một lần đo: kịch bản, mạng (máy, switch, liên kết, VLAN ban đầu của cổng), ONOS, hàm chạy lệnh và ping"""
        self.sc, self.hosts, self.switches = sc, net["hosts"], net["switches"]
        self.links, self.ports = net["links"], net["ports"]
        self.onos, self.run, self.ping, self.log = onos, run or run_cmd, ping_fn or ping, log
        self.commands, self.errors, self.touched = [], [], []

    def _change(self, kind, what, call):
        """Một lệnh thay đổi cấu hình: ghi lại, đếm, lỗi thì đếm vào Configuration Errors"""
        self.commands.append(what)
        ok, msg = call()
        if not ok:
            self.errors.append(f"{what}: {msg}")
            self.log(f"  [lỗi] {what}: {msg}")
        return ok

    def check(self):
        """Điều kiện để số đo có nghĩa: máy trên switch nối ONOS, số VLAN chưa ai dùng, máy cùng VLAN thì cùng dải mạng"""
        problems = []
        for h in hosts_of(self.sc):
            info = self.hosts.get(h)
            if not info or not info["port"]:
                problems.append(f"không có host {h} trên mạng đang chạy")
            elif not self.switches.get(info["switch"], {}).get("sdn"):
                problems.append(f"{h} nằm trên switch tự học {info['switch']}, không nối ONOS")
        for v in self.sc.get("vlans", []):
            busy = next((p for p, x in sorted(self.ports.items()) if v["vlan"] == x["tag"] or v["vlan"] in x["trunks"]), None)
            if busy:
                problems.append(f"VLAN {v['vlan']} đang được dùng (cổng {busy}), chọn số khác trong file kịch bản")
            nets = {h: self.hosts[h]["ip"].rsplit(".", 1)[0] for h in v["hosts"] if (self.hosts.get(h) or {}).get("ip")}
            if len(set(nets.values())) > 1:
                problems.append(f"các máy của VLAN {v['vlan']} khác dải mạng nên không ping được nhau: "
                                + ", ".join(f"{h} {n}.x" for h, n in nets.items()))
        return problems

    def _trunks(self, v):
        """Cổng trunk trên đường ngắn nhất giữa các switch có máy của VLAN mà chưa cho VLAN này đi qua"""
        near = {}
        for a, _, b, _ in self.links:
            near.setdefault(a, set()).add(b)
            near.setdefault(b, set()).add(a)

        def hops(src):
            """Số chặng từ switch src tới mọi switch"""
            d, todo = {src: 0}, [src]
            for s in todo:
                for n in near.get(s, ()):
                    if n not in d:
                        d[n] = d[s] + 1
                        todo.append(n)
            return d

        ends = sorted({self.hosts[h]["switch"] for h in v["hosts"]})
        dist, far, out = {s: hops(s) for s in ends}, float("inf"), set()
        for s, t in itertools.combinations(ends, 2):
            for a, pa, b, pb in self.links:
                if any(dist[s].get(x, far) + 1 + dist[t].get(y, far) == dist[s].get(t) for x, y in ((a, b), (b, a))):
                    out |= {pa, pb}
        return sorted(p for p in out if self.ports.get(p, {}).get("trunks") and v["vlan"] not in self.ports[p]["trunks"])

    def _set_port(self, port, *args):
        """Một lệnh đổi VLAN của cổng; nhớ cổng để trả lại"""
        self.touched.append(port)
        argv = ["ovs-vsctl", *args]
        self._change("vsctl", " ".join(argv), lambda: self._vsctl(argv))

    def deploy(self):
        """Gắn VLAN cho cổng từng máy, mở VLAN trên trunk giữa các switch (OVSDB), cài luật chặn (ONOS REST), chờ flow ADDED."""
        t0 = time.time()
        for v in self.sc.get("vlans", []):
            for h in v["hosts"]:
                self._set_port(self.hosts[h]["port"], "set", "port", self.hosts[h]["port"], f"tag={v['vlan']}")
            for p in self._trunks(v):
                self._set_port(p, "add", "port", p, "trunks", str(v["vlan"]))
        posted = set()
        for src, dst in self.sc.get("blocks", []):
            s, d = self.hosts[src], self.hosts[dst]
            path = f"/flows/{device_id(self.switches[s['switch']]['dpid'])}?appId={APP}"
            if self._change("rest", f"POST {path} ({src} -> {dst})", lambda: self._rest("POST", path, drop_flow(s["ip"], d["ip"]))):
                posted.add((src, dst))
        if posted:
            flows = self._wait(lambda fs: sum(f.get("state") == "ADDED" for f in fs) >= len(posted))
            left = len(posted) - sum(f.get("state") == "ADDED" for f in flows or [])
            if left > 0:
                self.errors.append(f"{left} flow chưa lên switch sau {ADDED_TIMEOUT} giây")
                self.log(f"  [lỗi] {self.errors[-1]}")
        return round((time.time() - t0) * 1000)

    def _vsctl(self, argv):
        """Chạy ovs-vsctl -> (thành công, đầu ra)"""
        code, out = self.run(argv)
        return code == 0, out

    def _rest(self, method, path, body=None):
        """Gọi REST ONOS -> (thành công, mô tả)"""
        code, text = self.onos(method, path, body)
        return 200 <= code < 300, f"HTTP {code}: {text[:160]}" if code else text

    def _flows(self):
        """Flow của script trên ONOS; None nếu không đọc được"""
        code, text = self.onos("GET", "/flows")
        try:
            return [f for f in json.loads(text).get("flows", []) if f.get("appId") == APP] if code == 200 else None
        except ValueError:
            return None

    def _wait(self, done):
        """Đọc lại flow của script (lệnh đọc, không tính) tới khi done(flow) đúng hoặc hết giờ -> lần đọc cuối."""
        t0 = time.time()
        while True:
            flows = self._flows()
            if (flows is not None and done(flows)) or time.time() - t0 >= ADDED_TIMEOUT:
                return flows
            time.sleep(0.5)

    def clear_flows(self):
        """Xóa mọi flow của script trên ONOS -> số flow còn sót, None nếu không hỏi được ONOS"""
        flows = self._flows()
        if flows:
            self.onos("DELETE", "/flows", {"flows": [{"deviceId": f["deviceId"], "flowId": f["id"]} for f in flows]})
            flows = self._wait(lambda fs: not fs)
        return None if flows is None else sum(f.get("state") not in GONE for f in flows)

    def verify(self):
        """Ping mọi cặp host của kịch bản -> (đạt, tổng, cặp sai, ms)."""
        t0 = time.time()
        passed, wrong = 0, []
        for a, b, expect in expected_pairs(self.sc):
            got = self.ping(a, self.hosts[b]["ip"], 2 if expect else 1)
            if got == expect:
                passed += 1
            else:
                wrong.append(f"{a}->{b}: mong đợi {'thông' if expect else 'không thông'}")
        pairs = len(expected_pairs(self.sc))
        return passed, pairs, wrong, round((time.time() - t0) * 1000)

    def undo(self):
        """Trả cổng về đúng VLAN ban đầu, xóa flow của script (không tính vào số đo) -> những chỗ chưa trả lại được"""
        ports = list(dict.fromkeys(self.touched))
        for p in ports:
            self.run(restore_cmd(p, self.ports[p]))
        try:
            now = read_ports(self.run)
            left = [f"cổng {p}: đang là {now.get(p)}, ban đầu {self.ports[p]}" for p in ports if now.get(p) != self.ports[p]]
        except ValueError as e:
            left = [str(e)]
        flows = self.clear_flows()
        if flows is None or flows:
            left.append(f"{flows} luật chặn của script còn trên ONOS" if flows else "không hỏi được ONOS để xóa luật chặn của script")
        return left


def measure(sc, net, onos, runs=1, hold=None, run=None, ping_fn=None, log=say):
    """Đo runs lần, lần nào cũng trả mạng về như ban đầu kể cả khi bị dừng -> (các dòng CSV_FIELDS, chỗ chưa trả lại được)."""
    rows, left = [], []
    for i in range(1, runs + 1):
        r, stopped = Run(sc, net, onos, run, ping_fn, log), False
        try:
            log(f"Lần {i}/{runs}: triển khai...")
            ms = r.deploy()
            passed, total, wrong, vms = r.verify()
            for w in wrong:
                log(f"  [sai] {w}")
            rows.append({"time": time.strftime("%Y-%m-%d %H:%M:%S"), "model": MODEL, "scenario": sc["name"],
                         "network": sc.get("network", ""), "run": i, "deploy_ms": ms, "commands": len(r.commands),
                         "errors": len(r.errors), "passed": passed, "total": total,
                         "accuracy": round(100 * passed / total, 1) if total else None, "verify_ms": vms})
            log(f"  {ms} ms · {len(r.commands)} lệnh · {len(r.errors)} lỗi · ping {passed}/{total}")
            if hold and i == runs:
                hold()
        except (KeyboardInterrupt, SystemExit):
            stopped = True
            log("  Bị dừng giữa chừng, đang trả mạng về như cũ...")
        finally:
            left = shielded(r.undo)
            for x in left:
                log(f"  [chưa trả lại được] {x}")
        if left or stopped:
            break
    return rows, left


def hold_config():
    """Giữ cấu hình của lần đo cuối tới khi nhấn Enter hoặc hết KEEP_MINUTES phút"""
    say(f"Đang giữ cấu hình của lần đo cuối. Nhấn Enter để trả mạng về như cũ (tự trả lại sau {KEEP_MINUTES} phút).")
    select.select([sys.stdin], [], [], KEEP_MINUTES * 60)


def pause_fix(api, sc, minutes):
    """Mở lịch bảo trì để vòng tự khắc phục của hệ thống intent không sửa đè trong lúc đo -> mã lịch"""
    return api.call("POST", "/api/alerts/maintenance", {"network": sc.get("network"), "minutes": minutes, "mute": True, "pause_fix": True,
                                                        "reason": f"Đo mô hình {MODEL}: {sc['name']}"})["id"]


def resume_fix(api, mid):
    """Kết thúc lịch bảo trì đã mở để hệ thống intent tự khắc phục trở lại"""
    try:
        api.call("DELETE", f"/api/alerts/maintenance/{mid}")
        say(f"Đã kết thúc lịch bảo trì #{mid}, hệ thống tự khắc phục trở lại.")
    except RuntimeError as e:
        say(f"Chưa kết thúc được lịch bảo trì #{mid}: {e}. Kết thúc tay ở Quản lý thay đổi › Lịch bảo trì, hoặc chờ lịch tự hết giờ.")


def summary(rows):
    """Trung bình ± độ lệch chuẩn của các lần đo."""
    out = {}
    for k in ("deploy_ms", "commands", "errors", "accuracy"):
        vals = [r[k] for r in rows if r[k] is not None]
        if vals:
            out[k] = (round(statistics.mean(vals), 1), round(statistics.stdev(vals), 1) if len(vals) > 1 else 0.0)
    return out


def main(argv=None):
    """Dòng lệnh: chạy kịch bản SDN Automation nhiều lần, in và ghi CSV kết quả"""
    ap = argparse.ArgumentParser(description="Mô hình đối chứng SDN Automation: cấu hình thẳng qua ONOS REST + OVSDB")
    ap.add_argument("scenario", help="file kịch bản JSON (baselines/scenarios/...)")
    ap.add_argument("--repeat", type=int, default=1, help="số lần đo (mỗi lần triển khai, kiểm chứng, trả lại như cũ)")
    ap.add_argument("--keep", action="store_true", help="giữ cấu hình của lần đo cuối tới khi nhấn Enter rồi mới trả lại")
    ap.add_argument("--out", help="ghi thêm kết quả vào file CSV")
    ap.add_argument("--url", default=os.environ.get("BACKEND_URL", "http://127.0.0.1:8000"), help="backend, để tạm dừng tự khắc phục")
    ap.add_argument("--user", default=os.environ.get("ADMIN_USERNAME", "admin"))
    ap.add_argument("--password", default=os.environ.get("ADMIN_PASSWORD"))
    ap.add_argument("--no-pause", action="store_true", help="không tạm dừng tự khắc phục (chỉ khi backend đang tắt)")
    args = ap.parse_args(argv)
    if not 1 <= args.repeat <= 50:
        sys.exit("--repeat từ 1 tới 50")
    try:
        sc = load_scenario(args.scenario)
        net = read_live()
        if net["state"].get("switch") != "onos":
            raise ValueError("Mạng đang chạy không ở chế độ OVS + ONOS (switch SDN đang dự phòng: bật ONOS rồi khởi động "
                             "lại mạng bằng sudo systemctl restart netlab-agent)")
        net["ports"] = read_ports()
        onos = Onos.from_env()
    except ValueError as e:
        sys.exit(str(e))
    print(f"Kịch bản: {sc['name']} · mạng {net['state'].get('name')} · ONOS {onos.url}")
    first = Run(sc, net, onos)
    problems = first.check()
    if problems:
        sys.exit("Không chạy được kịch bản: " + "; ".join(problems))
    api = None
    if not args.no_pause:
        try:
            api = Api(args.url, args.user, args.password or getpass.getpass(f"Mật khẩu {args.user} trên web: "))
        except RuntimeError as e:
            sys.exit(f"Không đăng nhập được backend để tạm dừng tự khắc phục: {e}. Backend đang tắt thì thêm --no-pause.")
    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: sys.exit(1))
    mid = pause_fix(api, sc, 10 + 2 * args.repeat + (KEEP_MINUTES if args.keep else 0)) if api else None
    try:
        if first.clear_flows() != 0:
            sys.exit("ONOS không trả lời, hoặc còn luật chặn của lần chạy trước mà không xóa được.")
        rows, left = measure(sc, net, onos, args.repeat, hold_config if args.keep else None)
    finally:
        if mid is not None:
            shielded(lambda: resume_fix(api, mid))
    if rows:
        print("Tổng hợp (trung bình ± độ lệch chuẩn): " + ", ".join(f"{k} {m} ± {d}" for k, (m, d) in summary(rows).items()))
    if args.out and rows:
        new = not Path(args.out).exists()
        with open(args.out, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=CSV_FIELDS)
            if new:
                w.writeheader()
            w.writerows(rows)
        print(f"Đã ghi {len(rows)} dòng vào {args.out}")
    if left:
        sys.exit("Mạng chưa về như cũ, xem các dòng [chưa trả lại được] ở trên.")
    print("Mạng đã về đúng như trước khi đo.")


if __name__ == "__main__":
    if hasattr(os, "geteuid") and os.geteuid() != 0:
        sys.exit("Cần quyền root (ovs-vsctl, nsenter). Chạy lại bằng sudo.")
    main()
