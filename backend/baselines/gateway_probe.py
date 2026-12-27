#!/usr/bin/env python3
import argparse
import json
import os
import re
import select
import shutil
import signal
import socket
import struct
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
AGENT_SOCKET = os.environ.get("AGENT_SOCKET", "/run/netlab/agent.sock")
HA_DIR = Path("/run/netlab-ha")
WORK_DIR = Path("/run/netlab-probe")
CORES, EDGES = ("c6l3s1", "c6l3s2"), ("r6", "r6b")
PAIRS = (("h40", "h34"), ("h33", "h43"), ("h31", "h43"))
ARP_HOSTS = ("h32", "h35", "h37", "h38", "h41")
ARPING_HOSTS = ("h32", "h37")
GATE_CHECK = ("c6l3s1-eth0.30", "10.6.30.1")
PING_S, ARP_S, ARP_WAIT, SYNC_S, CHECK_S = 0.1, 0.5, 0.4, 2, 10
UDP_S, UDP_WAIT, SIP_PORT = 0.1, 1.5, 5060
STOP_FILE, STATE_FILE = "DUNG", "trang_thai.json"
ROLE_RE = re.compile(r"Entering|STATE|Stopp|Starting|terminat|shutdown", re.I)
PING_RE = re.compile(r"\[(\d+\.\d+)\] (?:\d+ bytes from .*?icmp_seq=(\d+).*?time=([\d.]+)|no answer yet for icmp_seq=(\d+))")
ADDR_RE = re.compile(r"\[([\dT:.\-]+)\]\s*(Deleted )?\d+: (\S+)\s+inet (\d+\.\d+\.\d+\.\d+/\d+)")
BOND_LOOP = 'while :; do echo "$(date +%s.%N) $(sed -n "s/^Currently Active Slave: //p" /proc/net/bonding/"$1")"; sleep 0.1; done'
ARPING_LOOP = ('while :; do g=$(ip -4 route show default | sed -n "s/.*via \\([0-9.]*\\).*/\\1/p" | head -n 1); '
               'echo "== $(date +%s.%N) $g"; [ -n "$g" ] && arping $2 -c 3 -w 3 -I "$1" "$g"; sleep 7; done')


def say(msg):
    """In một dòng tiến trình; cửa sổ lệnh đã đóng thì bỏ qua"""
    try:
        print(msg, flush=True)
    except OSError:
        pass


def run(argv, timeout=10):
    """Chạy một lệnh, trả chữ in ra (lỗi thì chuỗi rỗng)"""
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def in_ns(pid, *argv):
    """Lệnh chạy trong không gian mạng của tiến trình pid"""
    return ["nsenter", "-t", str(pid), "-n", *argv]


def agent(req, timeout=10):
    """Gửi một lệnh tới netlab-agent -> phản hồi; agent chưa chạy thì {}"""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(AGENT_SOCKET)
            s.sendall((json.dumps(req) + "\n").encode())
            return json.loads(s.makefile().readline())
    except (OSError, ValueError):
        return {}


def node_pids():
    """Tiến trình shell của từng nút Mininet -> {tên: pid}"""
    out = {}
    for p in Path("/proc").iterdir():
        if not p.name.isdigit():
            continue
        try:
            last = (p / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")[-1]
        except OSError:
            continue
        if last.startswith(b"mininet:"):
            out.setdefault(last[8:].decode(), int(p.name))
    return out


def ip_of(pid):
    """Cổng mạng và IPv4 của nút -> (cổng, địa chỉ)"""
    m = re.search(r"^\d+: (\S+)\s+inet (\d+\.\d+\.\d+\.\d+)/", run(in_ns(pid, "ip", "-4", "-o", "addr", "show", "scope", "global")), re.M)
    return m.groups() if m else (None, None)


def parse_pairs(text):
    """Chuỗi "h13:h18,h16:203.0.113.10" -> các cặp (máy ping, máy hoặc địa chỉ đích)"""
    return tuple(tuple(p.strip().split(":", 1)) for p in text.split(",") if ":" in p)


def address(pids, target):
    """Địa chỉ IPv4 của một máy; target đã là địa chỉ thì giữ nguyên"""
    return ip_of(pids[target])[1] if target in pids else target


def parse_flows(text):
    """Chuỗi "h7:h47:8801,h16:h46:5060" -> các luồng UDP (máy gửi, máy hoặc địa chỉ đích, cổng)"""
    return tuple((a, b, int(port)) for a, b, port in (p.strip().split(":") for p in text.split(",") if p.strip()))


def bonds_of(pid):
    """Các cổng gộp (bonding) của một nút"""
    d = Path(f"/proc/{pid}/net/bonding")
    return sorted(f.name for f in d.iterdir()) if d.is_dir() else []


def wait_ready(limit, pairs, arp_hosts, flows=()):
    """Chờ mạng dựng xong: đủ nút, gateway ảo đã lên, cặp máy đầu tiên thông nhau -> (mã lần chạy, {nút: pid})"""
    need = {n for p in (*pairs, *(f[:2] for f in flows)) for n in p if n[:1].isalpha()} | set(arp_hosts) | set(CORES + EDGES)
    end, said = time.time() + limit, 0
    while time.time() < end:
        st = agent({"op": "status"})
        pids = node_pids() if st.get("running") else {}
        if need <= set(pids):
            dev, gw = GATE_CHECK
            a, b = pairs[0]
            if f" {gw}/" in run(in_ns(pids[CORES[0]], "ip", "-4", "-o", "addr", "show", "dev", dev)):
                if " 0% packet loss" in run(in_ns(pids[a], "ping", "-c", "2", "-i", "0.3", "-W", "1", address(pids, b) or "0.0.0.0")):
                    return st.get("run_id"), pids
        if time.time() - said > 15:
            say(f"[{time.strftime('%H:%M:%S')}] Đang chờ mạng dựng xong...")
            said = time.time()
        time.sleep(2)
    sys.exit("Chờ quá lâu mà mạng chưa sẵn sàng, xem: journalctl -u netlab-agent -e")


def start(pids, work, seconds, pairs, arp_hosts, flows=()):
    """Chạy mọi phép đo ở nền, mỗi phép một file -> {tên file: tiến trình}"""
    procs = {}

    def go(name, node, *argv):
        """Chạy một phép đo trong nút node"""
        with open(work / name, "ab") as f:
            procs[name] = subprocess.Popen(["timeout", "-s", "INT", str(seconds + 30), *in_ns(pids[node], *argv)],
                                           stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, start_new_session=True)

    for a, b in pairs:
        go(f"ping_{a}_{b}.txt", a, "ping", "-n", "-D", "-O", "-i", str(PING_S), address(pids, b))
    for a, b, port in flows:
        go(f"udp_{a}_{b}_{port}.txt", a, sys.executable, str(Path(__file__).resolve()), "--udp-client", f"{address(pids, b)}:{port}")
    for n, pid in sorted(pids.items()):
        for bond in bonds_of(pid):
            go(f"bond_{bond}.txt", n, "sh", "-c", BOND_LOOP, "sh", bond)
    for h in arp_hosts:
        go(f"arp_{h}.jsonl", h, sys.executable, str(Path(__file__).resolve()), "--arp", ip_of(pids[h])[0])
    if shutil.which("arping"):
        flag = "-b" if "iputils" in run(["sh", "-c", "arping -V 2>&1"]) else ""
        for h in ARPING_HOSTS if arp_hosts == ARP_HOSTS else ():
            go(f"arping_{h}.txt", h, "sh", "-c", ARPING_LOOP, "sh", ip_of(pids[h])[0], flag)
    for n in CORES + EDGES:
        go(f"addr_{n}.txt", n, "ip", "-ts", "monitor", "address")
    for n in (*CORES, EDGES[0]):
        go(f"route_{n}.txt", n, "ip", "-ts", "monitor", "route")
    return procs


def stop(procs):
    """Dừng các phép đo do script này chạy, để ping kịp in tổng kết"""
    for p in procs.values():
        if p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGINT)
            except OSError:
                pass
    end = time.time() + 5
    for p in procs.values():
        try:
            p.wait(timeout=max(0.1, end - time.time()))
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except OSError:
                pass


def own_ip(sock, dev):
    """IPv4 hiện tại của cổng dev (4 byte), None nếu chưa có"""
    import fcntl
    try:
        return fcntl.ioctl(sock.fileno(), 0x8915, struct.pack("256s", dev.encode()[:15]))[20:24]
    except OSError:
        return None


def default_gw():
    """Gateway mặc định trong không gian mạng hiện tại (4 byte), None nếu không có"""
    with open("/proc/net/route", encoding="ascii") as f:
        for row in (line.split() for line in f.readlines()[1:]):
            if row[1] == "00000000" and int(row[3], 16) & 2:
                return bytes.fromhex(row[2])[::-1]
    return None


def arp_probe(dev):
    """Chạy bên trong một máy: hỏi ARP gateway mặc định đều đặn, in mọi MAC trả lời (mỗi lần một dòng JSON)"""
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(0x0806))
    s.bind((dev, 0x0806))
    mac = s.getsockname()[4]
    while True:
        t = time.time()
        while select.select([s], [], [], 0)[0]:
            s.recv(256)
        ip, gw, macs = own_ip(s, dev), default_gw(), []
        if ip and gw:
            s.send(b"\xff" * 6 + mac + struct.pack("!HHHBBH", 0x0806, 1, 0x0800, 6, 4, 1) + mac + ip + b"\0" * 6 + gw)
            while t + ARP_WAIT > time.time() and select.select([s], [], [], max(0, t + ARP_WAIT - time.time()))[0]:
                p = s.recv(256)
                if p[20:22] == b"\0\2" and p[28:32] == gw and p[22:28].hex(":") not in macs:
                    macs.append(p[22:28].hex(":"))
        say(json.dumps({"t": round(t, 3), "ip": ip and socket.inet_ntoa(ip), "gw": gw and socket.inet_ntoa(gw), "mac": macs}))
        time.sleep(max(0, t + ARP_S - time.time()))


def udp_payload(n, port):
    """Nội dung gói thứ n: SIP OPTIONS nếu là cổng SIP, còn lại là số thứ tự (máy chủ trả lại y nguyên)"""
    if port != SIP_PORT:
        return str(n).encode()
    return (f"OPTIONS sip:probe SIP/2.0\r\nVia: SIP/2.0/UDP probe;branch=z9hG4bK{n}\r\nFrom: <sip:probe>;tag=1\r\nTo: <sip:pbx>\r\n"
            f"Call-ID: {n}\r\nCSeq: {n} OPTIONS\r\nContent-Length: 0\r\n\r\n").encode()


def udp_seq(data):
    """Số thứ tự trong gói trả lời; không đọc được thì None"""
    m = re.search(rb"^(\d+)$|^Call-ID: (\d+)\r?$", data, re.M | re.I)
    return int(m.group(1) or m.group(2)) if m else None


def udp_probe(target):
    """Gửi gói UDP đều đặn tới ip:cổng, in "số thứ tự, lúc gửi, số giây khứ hồi" của từng gói (mất thì "-")"""
    ip, port = target.rsplit(":", 1)
    s, n, wait, begin = socket.socket(socket.AF_INET, socket.SOCK_DGRAM), 0, {}, time.time()
    while True:
        n += 1
        wait[n] = time.time()
        try:
            s.sendto(udp_payload(n, int(port)), (ip, int(port)))
        except OSError:
            pass
        while (left := begin + n * UDP_S - time.time()) > 0:
            if not select.select([s], [], [], left)[0]:
                break
            try:
                got = udp_seq(s.recvfrom(2048)[0])
            except OSError:
                continue
            if got in wait:
                t = wait.pop(got)
                say(f"{got} {t:.3f} {time.time() - t:.4f}")
        for k in [k for k, t in wait.items() if time.time() - t > UDP_WAIT]:
            say(f"{k} {wait.pop(k):.3f} -")


def read_udp(path):
    """Kết quả của udp_probe -> [(thời điểm gửi, số thứ tự, có trả lời)]"""
    rows = [x.split() for x in Path(path).read_text(encoding="utf-8", errors="replace").splitlines()]
    return sorted(((float(x[1]), int(x[0]), x[2] != "-") for x in rows if len(x) == 3 and x[0].isdigit()), key=lambda r: r[1])


def save_role_log(path):
    """Chép các dòng đổi vai trong nhật ký keepalived (gồm cả các lần chạy trước) ra một file"""
    lines = []
    for f in sorted(HA_DIR.glob("keepalived-*.out")):
        who = f.stem.replace("keepalived-", "", 1)
        lines += [f"{who} | {x.strip()}" for x in f.read_text(encoding="utf-8", errors="replace").splitlines() if ROLE_RE.search(x)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def sync(work, out, done):
    """Chép phần mới ghi của từng file kết quả sang thư mục chia sẻ"""
    for f in work.iterdir():
        with open(f, "rb") as src:
            src.seek(done.get(f.name, 0))
            data = src.read()
        if data:
            with open(out / f.name, "ab") as dst:
                dst.write(data)
            done[f.name] = done.get(f.name, 0) + len(data)


def read_pings(path):
    """Kết quả ping -D -O -> [(thời điểm gửi, số thứ tự, có trả lời)], bỏ hai gói cuối còn đang chờ"""
    got, miss = {}, {}
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        m = PING_RE.match(line)
        if m and m.group(2):
            got.setdefault(int(m.group(2)), float(m.group(1)) - float(m.group(3)) / 1000)
        elif m:
            miss.setdefault(int(m.group(4)), float(m.group(1)) - PING_S)
    rows = []
    for n in range(1, max([0, *got, *miss]) - 1):
        t = got.get(n) or miss.get(n) or (rows[-1][0] + PING_S if rows else min([*got.values(), *miss.values()]))
        rows.append((t, n, n in got))
    return rows


def outages(rows):
    """Các đoạn mất gói liên tiếp -> [(lúc bắt đầu, số giây, số gói)]"""
    out, first = [], None
    for i, (t, _, ok) in enumerate(rows):
        if not ok and first is None:
            first = i
        elif ok and first is not None:
            out.append((rows[first][0], t - rows[first][0], i - first))
            first = None
    if first is not None:
        out.append((rows[first][0], rows[-1][0] - rows[first][0] + PING_S, len(rows) - first))
    return out


def read_arp(path):
    """Kết quả hỏi ARP của một máy -> [{t, ip, gw, mac}]"""
    out = []
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return [r for r in out if isinstance(r, dict) and "mac" in r]


def read_addr(path):
    """Địa chỉ được thêm / bớt trên một thiết bị -> [(thời điểm, '+' hoặc '-', địa chỉ, cổng)]"""
    return [(datetime.fromisoformat(m.group(1)).timestamp(), "-" if m.group(2) else "+", m.group(4), m.group(3).split("@")[0])
            for m in map(ADDR_RE.search, Path(path).read_text(encoding="utf-8", errors="replace").splitlines()) if m]


def read_bond(path):
    """Các lần cổng gộp đổi dây đang dùng -> [(thời điểm, tên cổng)]"""
    out = []
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        t, _, port = line.partition(" ")
        if port and (not out or out[-1][1] != port):
            out.append((float(t), port))
    return out


def clock(t):
    """Thời điểm -> giờ:phút:giây.phần mười"""
    return time.strftime("%H:%M:%S", time.localtime(t)) + f".{int(t * 10 % 10)}"


def summary(out):
    """In tổng kết của một thư mục kết quả"""
    out = Path(out)
    macs = json.loads((out / "mac.json").read_text(encoding="utf-8"))
    for f in sorted([*out.glob("ping_*.txt"), *out.glob("udp_*.txt")]):
        rows = read_udp(f) if f.stem.startswith("udp") else read_pings(f)
        lost = sum(not ok for _, _, ok in rows)
        say(f"{f.stem.replace('_', ' ')}: gửi {len(rows)}, mất {lost} gói; đoạn mất: "
            + (", ".join(f"{clock(t)} {s:.1f} giây ({n} gói)" for t, s, n in outages(rows)) or "không"))
    for f in sorted(out.glob("arp_*.jsonl")):
        rows = [r for r in read_arp(f) if r["gw"]]
        for gw in sorted({r["gw"] for r in rows}):
            n = [len(r["mac"]) for r in rows if r["gw"] == gw]
            who = sorted({macs.get(m, m) for r in rows if r["gw"] == gw for m in r["mac"]})
            say(f"{f.stem.replace('_', ' ')} hỏi {gw}: {len(n)} lần, một nơi trả lời {n.count(1)}, không ai {n.count(0)}, "
                f"từ hai nơi {sum(x > 1 for x in n)} | {', '.join(who)}")
    for f in sorted(out.glob("bond_*.txt")):
        say(f"{f.stem.replace('_', ' ')} dùng dây: " + ", ".join(f"{clock(t)} {port}" for t, port in read_bond(f)))
    for f in sorted(out.glob("addr_*.txt")):
        rows = read_addr(f)
        say(f"{f.stem.replace('_', ' ')}: {len(rows)} lần đổi địa chỉ" + "".join(f"\n    {clock(t)} {s} {ip} {dev}" for t, s, ip, dev in rows[:60]))


def measure(args):
    """Chờ mạng sẵn sàng, đo tới khi có file dừng / hết giờ / mạng chạy lại, rồi in tổng kết"""
    if os.geteuid() != 0:
        sys.exit("Cần chạy bằng sudo")
    for s in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(s, signal.default_int_handler)
    pairs, arp_hosts = parse_pairs(args.pairs) or PAIRS, tuple(args.arp_hosts.split(",")) if args.arp_hosts else ARP_HOSTS
    flows = parse_flows(args.udp)
    run_id, pids = wait_ready(args.wait, pairs, arp_hosts, flows)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    work, out = WORK_DIR / stamp, Path(args.out) / stamp
    work.mkdir(parents=True)
    out.mkdir(parents=True)
    links = {n: run(in_ns(pids[n], "ip", "-o", "link", "show", f"{n}-eth0")) for n in sorted(pids) if n in CORES or re.fullmatch(r"r\d+", n)}
    macs = {m.group(1): n for n, text in links.items() if (m := re.search(r"link/ether (\S+)", text))}
    (out / "mac.json").write_text(json.dumps(macs), encoding="utf-8")
    save_role_log(out / "vai_truoc_khi_do.txt")
    begin, done, checked, why = time.time(), {}, time.time(), "hết giờ"
    procs = start(pids, work, args.minutes * 60, pairs, arp_hosts, flows)
    say(f"[{time.strftime('%H:%M:%S')}] Đang đo, tối đa {args.minutes} phút. Để cửa sổ này mở, đo xong sẽ tự dừng.")

    def state(running, why=None):
        """Ghi trạng thái để nơi khác đọc được tiến độ"""
        (out / STATE_FILE).write_text(json.dumps({
            "dang_do": running, "bat_dau": begin, "cap_nhat": time.time(), "run_id": run_id, "ly_do_dung": why,
            "arping": bool(shutil.which("arping")), "phep_do": {n: p.poll() for n, p in procs.items()}}), encoding="utf-8")

    try:
        while time.time() < begin + args.minutes * 60:
            sync(work, out, done)
            state(True)
            if (out / STOP_FILE).exists():
                why = "đã đủ số liệu"
                break
            if time.time() - checked > CHECK_S:
                checked, now = time.time(), agent({"op": "status"}).get("run_id")
                if now and now != run_id:
                    why = "mạng vừa chạy lại"
                    break
            time.sleep(SYNC_S)
    except KeyboardInterrupt:
        why = "dừng bằng tay"
    finally:
        stop(procs)
        sync(work, out, done)
        save_role_log(out / "vai_sau_khi_do.txt")
        state(False, why)
        shutil.rmtree(work, ignore_errors=True)
    say(f"[{time.strftime('%H:%M:%S')}] Đã dừng ({why}). Kết quả: {out}")
    summary(out)


def main():
    """Đọc tham số dòng lệnh"""
    ap = argparse.ArgumentParser(description="Đo gián đoạn của gateway bằng số (mặc định ở trụ sở): ping liên tục, hỏi ARP, theo dõi địa chỉ và cổng gộp đổi chỗ")
    ap.add_argument("--minutes", type=int, default=40, help="đo tối đa bao nhiêu phút (mặc định 40)")
    ap.add_argument("--wait", type=int, default=900, help="chờ mạng dựng xong tối đa bao nhiêu giây (mặc định 900)")
    ap.add_argument("--pairs", default="", help="các cặp ping, ví dụ h13:h18,h16:203.0.113.10 (mặc định: các cặp ở trụ sở)")
    ap.add_argument("--arp-hosts", default="", help="các máy hỏi ARP gateway, ví dụ h13,h18")
    ap.add_argument("--out", default=str(HERE / "ket_qua_gateway"), help="thư mục ghi kết quả")
    ap.add_argument("--read", metavar="THƯ_MỤC", help="chỉ in lại tổng kết của một lần đo")
    ap.add_argument("--udp", default="", help="các luồng UDP theo ứng dụng, ví dụ h7:h47:8801 (họp video), h16:h46:5060 (thoại)")
    ap.add_argument("--arp", help=argparse.SUPPRESS)
    ap.add_argument("--udp-client", help=argparse.SUPPRESS)
    args = ap.parse_args()
    if args.arp or args.udp_client:
        try:
            arp_probe(args.arp) if args.arp else udp_probe(args.udp_client)
        except KeyboardInterrupt:
            pass
    elif args.read:
        summary(args.read)
    else:
        measure(args)


if __name__ == "__main__":
    main()
