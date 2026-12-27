#!/usr/bin/env python3
import argparse
import csv
import getpass
import json
import os
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

LOCAL_FAULTS = {"port_tag", "flow_delete", "onos_restart", "host_ip"}
LABEL_FIELDS = ["scenario", "fault", "component", "start", "end", "params"]


class Api:
    def __init__(self, url, user, password):
        """Đăng nhập backend và giữ token"""
        self.url = url.rstrip("/")
        self.token = None
        self.token = self.call("POST", "/api/auth/login", {"username": user, "password": password})["token"]

    def call(self, method, path, body=None, timeout=120, tries=3):
        """Gọi API backend -> JSON; lỗi HTTP hoặc mất kết nối (sau `tries` lần thử) thì ném RuntimeError"""
        req = urllib.request.Request(self.url + path, method=method,
                                     data=json.dumps(body).encode() if body is not None else None)
        req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        for attempt in range(tries):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    return json.loads(r.read().decode() or "{}")
            except urllib.error.HTTPError as e:
                raise RuntimeError(f"{method} {path}: HTTP {e.code} {e.read().decode(errors='replace')[:300]}") from None
            except OSError as e:
                if attempt == tries - 1:
                    raise RuntimeError(f"{method} {path}: {e}") from None
                time.sleep(5)


def sh(argv):
    """Chạy lệnh, lỗi thì ném RuntimeError kèm thông báo"""
    r = subprocess.run(argv, capture_output=True, text=True, timeout=120)
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(argv)}: {(r.stderr or r.stdout).strip()[:300]}")
    return r.stdout


def host_pid(name):
    """PID của tiến trình bash của host Mininet (để nsenter vào namespace)."""
    out = sh(["pgrep", "-f", f"mininet:{name}$"]).split()
    if not out:
        raise RuntimeError(f"không tìm thấy namespace của {name}")
    return out[0]


def start_fault(api, step, local):
    """Gây một sự cố theo bước kịch bản -> (hàm hoàn tác, mô tả)"""
    f = step["fault"]
    if f in LOCAL_FAULTS and not local:
        raise RuntimeError(f"sự cố {f} cần chạy bằng root trong máy ảo với --local")
    if f == "link_down":
        api.call("POST", "/api/control/link", {"a": step["a"], "b": step["b"], "up": False})
        return lambda: api.call("POST", "/api/control/link", {"a": step["a"], "b": step["b"], "up": True}), f"{step['a']}–{step['b']}"
    if f == "wan_down":
        router, sw = step.get("router"), step.get("switch")
        if not (router and sw):
            raise RuntimeError("wan_down cần router và switch nhà mạng (vd. r2, mpls)")
        api.call("POST", "/api/control/link", {"a": router, "b": sw, "up": False})
        return lambda: api.call("POST", "/api/control/link", {"a": router, "b": sw, "up": True}), f"{step.get('site')} {step.get('wan')}"
    if f == "wan_degrade":
        levels = step.get("levels") or [[step.get("delay", 50), step.get("jitter", 5), step.get("loss", 1)]]
        first = levels[0]
        api.call("POST", "/api/control/wan/impair", {"site": step["site"], "wan": step["wan"], "delay": first[0],
                                                      "jitter": first[1], "loss": first[2]})
        step["_levels"] = levels[1:]
        return lambda: api.call("POST", "/api/control/wan/impair", {"site": step["site"], "wan": step["wan"], "reset": True}), \
            f"{step['site']} {step['wan']}"
    if f == "iperf_load":
        return (lambda: None), f"{step['src']}→{step['dst']}"
    if f == "port_tag":
        old = sh(["ovs-vsctl", "get", "Port", step["port"], "tag"]).strip()
        sh(["ovs-vsctl", "set", "Port", step["port"], f"tag={int(step['tag'])}"])
        undo = (lambda: sh(["ovs-vsctl", "remove", "Port", step["port"], "tag", str(int(step["tag"]))])) if old == "[]" else \
            (lambda: sh(["ovs-vsctl", "set", "Port", step["port"], f"tag={old}"]))
        return undo, step["port"]
    if f == "flow_delete":
        sh(["ovs-ofctl", "-O", "OpenFlow13", "del-flows", step["switch"], step.get("match", "")])
        return (lambda: None), step["switch"]
    if f == "onos_restart":
        sh(["docker", "restart", step.get("container", "onos")])
        return (lambda: None), "onos"
    if f == "host_ip":
        pid = host_pid(step["host"])
        dev = step.get("dev") or f"{step['host']}-eth0"
        old = sh(["nsenter", "-t", pid, "-n", "ip", "-4", "-o", "addr", "show", "dev", dev]).split()
        old_ip = next((old[i + 1] for i, x in enumerate(old) if x == "inet"), None)
        sh(["nsenter", "-t", pid, "-n", "ip", "addr", "flush", "dev", dev])
        sh(["nsenter", "-t", pid, "-n", "ip", "addr", "add", step["ip"], "dev", dev])

        def undo():
            """Trả lại địa chỉ IP cũ cho cổng của máy"""
            sh(["nsenter", "-t", pid, "-n", "ip", "addr", "flush", "dev", dev])
            if old_ip:
                sh(["nsenter", "-t", pid, "-n", "ip", "addr", "add", old_ip, "dev", dev])
        return undo, step["host"]
    raise RuntimeError(f"loại sự cố không hỗ trợ: {f}")


def hold(api, step, seconds, log):
    """Giữ sự cố: WAN xấu dần theo từng bậc; iperf gọi lặp lại suốt thời gian giữ."""
    end = time.time() + seconds
    levels = list(step.get("_levels") or [])
    step_s = step.get("step_s", 30)
    next_level = time.time() + step_s
    while time.time() < end:
        if step["fault"] == "iperf_load":
            try:
                api.call("POST", "/api/control/iperf", {"src": step["src"], "dst": step["dst"]}, timeout=60)
            except RuntimeError as e:
                log(f"  iperf lỗi: {e}")
                time.sleep(2)
            continue
        if levels and time.time() >= next_level:
            lv = levels.pop(0)
            try:
                api.call("POST", "/api/control/wan/impair", {"site": step["site"], "wan": step["wan"], "delay": lv[0],
                                                              "jitter": lv[1], "loss": lv[2]})
                log(f"  WAN {step['site']} {step['wan']} xấu thêm: trễ {lv[0]} ms, jitter {lv[1]} ms, mất gói {lv[2]}%")
            except RuntimeError as e:
                log(f"  đặt mức WAN lỗi: {e}")
            next_level = time.time() + step_s
        time.sleep(1)


def run(path, api, local=False, labels_csv=None, log=print):
    """Chạy kịch bản sự cố có nhãn: gây, chờ, hoàn tác từng bước và ghi nhãn"""
    sc = json.loads(Path(path).read_text(encoding="utf-8"))
    name, net = sc.get("name") or Path(path).stem, sc.get("network")
    t0 = time.time()
    rows = []
    for step in sorted(sc["steps"], key=lambda s: s.get("at", 0)):
        wait = t0 + step.get("at", 0) - time.time()
        if wait > 0:
            log(f"Chờ {wait:.0f} giây tới sự cố tiếp theo...")
            time.sleep(wait)
        start = time.time()
        try:
            undo, comp = start_fault(api, step, local)
        except RuntimeError as e:
            log(f"BỎ QUA {step['fault']}: {e}")
            continue
        params = {k: v for k, v in step.items() if not k.startswith("_") and k not in ("at", "fault", "duration")}
        fid = None
        try:
            fid = api.call("POST", "/api/ai/faults", {"network": net, "fault": step["fault"], "component": comp, "start": start,
                                                      "params": params, "scenario": name})["id"]
        except RuntimeError as e:
            log(f"  (không ghi được nhãn vào backend: {e})")
        log(f"[{time.strftime('%H:%M:%S')}] Sự cố {step['fault']} tại {comp}, giữ {step.get('duration', 60)} giây")
        try:
            hold(api, step, step.get("duration", 60), log)
        finally:
            try:
                undo()
            except RuntimeError as e:
                log(f"  gỡ sự cố lỗi: {e}")
        end = time.time()
        if fid:
            try:
                api.call("PUT", f"/api/ai/faults/{fid}", {"end": end})
            except RuntimeError:
                pass
        rows.append({"scenario": name, "fault": step["fault"], "component": comp, "start": round(start, 1), "end": round(end, 1),
                     "params": json.dumps(params, ensure_ascii=False)})
        log(f"[{time.strftime('%H:%M:%S')}] Gỡ {step['fault']} ({end - start:.0f} giây)")
        time.sleep(step.get("cooldown", 30))
    if labels_csv:
        new = not Path(labels_csv).exists()
        with open(labels_csv, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=LABEL_FIELDS)
            if new:
                w.writeheader()
            w.writerows(rows)
    return rows


def _label_at(labels, net, t):
    """Nhãn sự cố tại thời điểm t -> (loại sự cố, thành phần)"""
    for lab in labels:
        if (not net or lab["network"] in (None, net)) and lab["start"] <= t <= (lab["end"] or lab["start"] + 600):
            return lab["fault"], lab["component"]
    return "none", ""


def export(db_path, since, out, network=None):
    """Xuất mẫu sức khỏe / WAN kèm nhãn sự cố ra CSV để huấn luyện"""
    con = sqlite3.connect(os.path.expanduser(db_path))
    con.row_factory = sqlite3.Row
    labels = [dict(r) for r in con.execute("SELECT * FROM fault_labels WHERE start >= ? ORDER BY start", (since,))]
    n = {}
    with open(f"{out}_health.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        keys = ["devices", "links", "reachability", "latency", "jitter", "loss", "utilization", "port_errors"]
        w.writerow(["time", "network", "score", *keys, "fault", "component"])
        rows = con.execute("SELECT time, network, score, metrics FROM health_samples WHERE time >= ? ORDER BY time", (since,))
        n["health"] = 0
        for r in rows:
            if network and r["network"] != network:
                continue
            m = json.loads(r["metrics"])
            w.writerow([r["time"], r["network"], r["score"], *[(m.get(k) or [None])[0] for k in keys], *_label_at(labels, r["network"], r["time"])])
            n["health"] += 1
    with open(f"{out}_wan.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["time", "network", "site", "wan", "up", "latency", "jitter", "loss", "shaping", "fault", "component"])
        n["wan"] = 0
        for r in con.execute("SELECT * FROM wan_samples WHERE time >= ? ORDER BY time", (since,)):
            if network and r["network"] != network:
                continue
            w.writerow([r["time"], r["network"], r["site"], r["wan"], r["up"], r["latency"], r["jitter"], r["loss"], r["shaping"],
                        *_label_at(labels, r["network"], r["time"])])
            n["wan"] += 1
    with open(f"{out}_alerts.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["time", "network", "kind", "severity", "device", "link", "message", "resolved_at", "fault", "component"])
        n["alerts"] = 0
        for r in con.execute("SELECT * FROM alerts WHERE time >= ? ORDER BY time", (since,)):
            w.writerow([r["time"], r["network"], r["kind"], r["severity"], r["device"], r["link"], r["message"], r["resolved_at"],
                        *_label_at(labels, r["network"], r["time"])])
            n["alerts"] += 1
    return {"labels": len(labels), **n}


def _since(v):
    """Mốc thời gian từ số giây epoch hoặc ngày YYYY-MM-DD"""
    try:
        return float(v)
    except ValueError:
        return time.mktime(time.strptime(v, "%Y-%m-%d"))


def main(argv=None):
    """Dòng lệnh: run (chạy kịch bản sự cố) / export (xuất dữ liệu có nhãn)"""
    ap = argparse.ArgumentParser(description="DT02: kịch bản sự cố có nhãn")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("scenario")
    p.add_argument("--url", default=os.environ.get("BACKEND_URL", "http://127.0.0.1:8000"))
    p.add_argument("--user", default=os.environ.get("ADMIN_USERNAME", "admin"))
    p.add_argument("--password", default=os.environ.get("ADMIN_PASSWORD"))
    p.add_argument("--local", action="store_true", help="cho phép sự cố cần root (gắn tag, xóa flow, ONOS, đổi IP)")
    p.add_argument("--labels", default="fault_labels.csv", help="file CSV ghi thêm nhãn")
    p = sub.add_parser("export")
    p.add_argument("--db", default="~/.netadmin/netadmin.db")
    p.add_argument("--since", default="0")
    p.add_argument("--network")
    p.add_argument("--out", default="du-lieu")
    args = ap.parse_args(argv)
    if args.cmd == "export":
        print(export(args.db, _since(args.since), args.out, args.network))
        return 0
    pw = args.password or getpass.getpass(f"Mật khẩu {args.user}: ")
    rows = run(args.scenario, Api(args.url, args.user, pw), args.local, args.labels)
    print(f"Xong {len(rows)} sự cố; nhãn ghi thêm vào {args.labels}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
