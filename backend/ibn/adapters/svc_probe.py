import imaplib
import json
import os
import random
import smtplib
import socket
import ssl
import struct
import sys
import time

DHCP_MAGIC = b"\x63\x82\x53\x63"
SO_BINDTODEVICE = 25
RCODES = {0: "NOERROR", 1: "FORMERR", 2: "SERVFAIL", 3: "NXDOMAIN", 4: "NOTIMP", 5: "REFUSED"}
DHCP_TYPES = {1: "DISCOVER", 2: "OFFER", 3: "REQUEST", 4: "DECLINE", 5: "ACK", 6: "NAK", 7: "RELEASE", 8: "INFORM"}
NTP_EPOCH = 2208988800
SIOCGIFHWADDR = 0x8927
ETH_P_ARP = 0x0806
ETH_P_STORM = 0x88B5
STP_DST = b"\x01\x80\xc2\x00\x00\x00"


def dns_query(name, qid):
    """Gói hỏi DNS bản ghi A (IPv4) của một tên miền."""
    labels = [p for p in str(name).strip(".").split(".") if p]
    if not labels or any(len(p) > 63 for p in labels):
        raise ValueError("Tên miền không hợp lệ")
    qname = b"".join(bytes([len(p)]) + p.encode("ascii") for p in labels) + b"\x00"
    return struct.pack("!HHHHHH", qid, 0x0100, 1, 0, 0, 0) + qname + struct.pack("!HH", 1, 1)


def _skip_name(buf, i):
    """Vị trí ngay sau một tên miền trong gói DNS (tên đầy đủ hoặc con trỏ nén)."""
    while True:
        n = buf[i]
        if n == 0:
            return i + 1
        if n & 0xC0 == 0xC0:
            return i + 2
        i += n + 1


def parse_dns(buf, qid):
    """Gói trả lời DNS -> {rcode, answers: [IPv4]}."""
    if len(buf) < 12:
        raise ValueError("Gói trả lời DNS quá ngắn")
    rid, flags, qd, an, _, _ = struct.unpack("!HHHHHH", buf[:12])
    if rid != qid:
        raise ValueError("Mã gói trả lời DNS không khớp")
    i = 12
    for _ in range(qd):
        i = _skip_name(buf, i) + 4
    answers = []
    for _ in range(an):
        i = _skip_name(buf, i)
        rtype, _, _, rdlen = struct.unpack("!HHIH", buf[i:i + 10])
        i += 10
        if rtype == 1 and rdlen == 4:
            answers.append(socket.inet_ntoa(buf[i:i + 4]))
        i += rdlen
    return {"rcode": RCODES.get(flags & 0xF, str(flags & 0xF)), "answers": answers}


def dhcp_discover(mac, xid):
    """Gói DHCPDISCOVER của máy có MAC mac, cờ broadcast để máy chủ / relay trả lời bằng broadcast."""
    hw = bytes.fromhex(str(mac).replace(":", "").replace("-", ""))
    if len(hw) != 6:
        raise ValueError("MAC không hợp lệ")
    zero = b"\x00" * 4
    head = struct.pack("!BBBBIHH4s4s4s4s", 1, 1, 6, 0, xid, 0, 0x8000, zero, zero, zero, zero)
    return head + hw + b"\x00" * 10 + b"\x00" * 192 + DHCP_MAGIC + bytes([53, 1, 1, 55, 6, 1, 3, 6, 15, 51, 54, 255])


def _ips(data):
    """Chuỗi byte -> danh sách địa chỉ IPv4"""
    return [socket.inet_ntoa(data[i:i + 4]) for i in range(0, len(data) - 3, 4)]


def parse_dhcp(buf, xid):
    """Gói trả lời DHCP -> {type, ip, relay, server, mask, router, dns, domain, lease}; None nếu không phải trả lời cho xid."""
    if len(buf) < 240 or buf[0] != 2 or buf[236:240] != DHCP_MAGIC:
        return None
    if struct.unpack("!I", buf[4:8])[0] != xid:
        return None
    out = {"ip": socket.inet_ntoa(buf[16:20]), "relay": socket.inet_ntoa(buf[24:28])}
    i = 240
    while i < len(buf):
        code = buf[i]
        if code == 255:
            break
        if code == 0:
            i += 1
            continue
        if i + 1 >= len(buf):
            break
        size = buf[i + 1]
        data = buf[i + 2:i + 2 + size]
        i += 2 + size
        if code == 53 and data:
            out["type"] = DHCP_TYPES.get(data[0], str(data[0]))
        elif code == 1 and size == 4:
            out["mask"] = socket.inet_ntoa(data)
        elif code == 3:
            out["router"] = _ips(data)
        elif code == 6:
            out["dns"] = _ips(data)
        elif code == 15:
            out["domain"] = data.decode("ascii", "replace").strip("\x00")
        elif code == 51 and size == 4:
            out["lease"] = struct.unpack("!I", data)[0]
        elif code == 54 and size == 4:
            out["server"] = socket.inet_ntoa(data)
    if out["relay"] == "0.0.0.0":
        out["relay"] = None
    return out


def probe_dns(server, name, timeout=2.0, tries=2):
    """Hỏi máy chủ DNS server tên name, đo thời gian trả lời."""
    qid = random.randint(1, 0xFFFF)
    pkt = dns_query(name, qid)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        for _ in range(tries):
            t0 = time.time()
            s.sendto(pkt, (server, 53))
            try:
                while True:
                    buf, _ = s.recvfrom(2048)
                    try:
                        res = parse_dns(buf, qid)
                    except ValueError:
                        continue
                    return {"server": server, "name": name, **res, "ms": round((time.time() - t0) * 1000, 1)}
            except socket.timeout:
                continue
        return {"server": server, "name": name, "error": f"Máy chủ DNS {server} không trả lời sau {tries} lần hỏi"}
    finally:
        s.close()


def probe_dhcp(iface, mac, timeout=6.0):
    """Gửi DHCPDISCOVER ra cổng iface và chờ DHCPOFFER (không xin cấp thật nên không tạo lease)."""
    xid = random.randint(1, 0xFFFFFFFF)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.setsockopt(socket.SOL_SOCKET, SO_BINDTODEVICE, iface.encode())
        s.bind(("", 68))
        t0 = time.time()
        s.sendto(dhcp_discover(mac, xid), ("255.255.255.255", 67))
        while time.time() - t0 < timeout:
            s.settimeout(max(0.1, timeout - (time.time() - t0)))
            try:
                buf, src = s.recvfrom(4096)
            except socket.timeout:
                break
            res = parse_dhcp(buf, xid)
            if res and res.get("type") == "OFFER":
                return {"iface": iface, "mac": mac, **res, "from": src[0], "ms": round((time.time() - t0) * 1000, 1)}
        return {"iface": iface, "mac": mac, "error": f"Không nhận được DHCPOFFER sau {timeout:g} giây"}
    finally:
        s.close()


def resolve(dns, name):
    """Hỏi DNS nội bộ địa chỉ của name (máy trong Mininet không dùng resolv.conf của máy ảo) -> IP hoặc ValueError"""
    try:
        socket.inet_aton(name)
        return name
    except OSError:
        pass
    res = probe_dns(dns, name)
    if res.get("error") or not res.get("answers"):
        raise ValueError(f"DNS {dns} không phân giải được {name}: {res.get('error') or res.get('rcode')}")
    return res["answers"][0]


def tls_context(ca):
    """Ngữ cảnh TLS kiểm tra chứng thư theo CA nội bộ"""
    ctx = ssl.create_default_context(cafile=ca)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def probe_tcp(host, port, timeout=4.0):
    """Mở kết nối TCP tới host:port, đọc lời chào nếu có"""
    t0 = time.time()
    with socket.create_connection((host, int(port)), timeout=timeout) as s:
        ms = round((time.time() - t0) * 1000, 1)
        s.settimeout(1.0)
        try:
            banner = s.recv(200).decode("utf-8", "replace").strip()
        except (socket.timeout, OSError):
            banner = ""
    return {"host": host, "port": int(port), "ms": ms, "banner": banner[:120]}


def http_get(ip, name, path, port, ctx=None, timeout=5.0):
    """Một yêu cầu HTTP(S) GET tới ip (SNI / Host là name) -> (mã trạng thái, header, thân, thông tin TLS)"""
    raw = socket.create_connection((ip, port), timeout=timeout)
    tls = None
    try:
        sock = ctx.wrap_socket(raw, server_hostname=name) if ctx else raw
        if ctx:
            cert = sock.getpeercert() or {}
            issuer = dict(x[0] for x in cert.get("issuer", ()))
            tls = {"version": sock.version(), "cipher": (sock.cipher() or [None])[0], "issuer": issuer.get("commonName"),
                   "not_after": cert.get("notAfter")}
        sock.sendall(f"GET {path} HTTP/1.1\r\nHost: {name}\r\nUser-Agent: netlab-probe\r\nConnection: close\r\n\r\n".encode())
        data = b""
        while len(data) < 65536:
            chunk = sock.recv(8192)
            if not chunk:
                break
            data += chunk
    finally:
        raw.close()
    head, _, body = data.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    status = int(lines[0].split()[1]) if lines and len(lines[0].split()) > 1 else 0
    headers = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:])}
    return status, headers, body, tls


def probe_web(dns, name, ca, path="/whoami"):
    """Mở http://name rồi theo chuyển hướng sang https:// (kiểm tra chứng thư theo CA nội bộ), đọc trang path"""
    ip = resolve(dns, name)
    t0 = time.time()
    status, headers, _, _ = http_get(ip, name, path, 80)
    out = {"name": name, "ip": ip, "http_status": status, "redirect": headers.get("location")}
    if status in (301, 302) and str(headers.get("location", "")).startswith("https://"):
        status, _, body, tls = http_get(ip, name, path, 443, tls_context(ca))
        out.update(https_status=status, tls=tls, body=body.decode("utf-8", "replace").strip()[:200])
    out["ms"] = round((time.time() - t0) * 1000, 1)
    return out


def probe_mail(dns, name, ca, user, domain):
    """Gửi thư qua SMTP 587 (STARTTLS, đăng nhập bằng mật khẩu trong biến NETLAB_PROBE_PASS) rồi đọc lại qua IMAPS 993; thử cả gửi khi chưa mã hóa (phải bị từ chối)"""
    password = os.environ.get("NETLAB_PROBE_PASS", "")
    ip = resolve(dns, name)
    ctx = tls_context(ca)
    out = {"name": name, "ip": ip}
    t0 = time.time()
    plain = smtplib.SMTP(ip, 587, timeout=8)
    try:
        plain.ehlo("netlab-probe")
        code, msg = plain.mail(f"{user}@{domain}")
        out["plain_rejected"] = code >= 500
    finally:
        plain.close()
    subject = f"netlab-probe {int(time.time())}"
    s = smtplib.SMTP(ip, 587, timeout=8)
    try:
        s.ehlo("netlab-probe")
        s._host = name
        s.starttls(context=ctx)
        s.ehlo("netlab-probe")
        s.login(user, password)
        s.sendmail(f"{user}@{domain}", [f"{user}@{domain}"], f"From: {user}@{domain}\r\nTo: {user}@{domain}\r\nSubject: {subject}\r\n\r\nthu nghiem\r\n")
        out["smtp"] = "đã gửi (STARTTLS + đăng nhập)"
    finally:
        s.close()
    m = imaplib.IMAP4_SSL(ip, 993, ssl_context=ctx)
    try:
        m.login(user, password)
        m.select("INBOX")
        _, data = m.search(None, "ALL")
        ids = (data[0] or b"").split()
        found = False
        if ids:
            _, msg = m.fetch(ids[-1], "(RFC822)")
            found = any(isinstance(x, tuple) and subject.encode() in x[1] for x in msg)
        out.update(imap_messages=len(ids), delivered=found)
        m.logout()
    except imaplib.IMAP4.error as e:
        out["imap_error"] = str(e)
    out["ms"] = round((time.time() - t0) * 1000, 1)
    return out


def probe_ntp(server, timeout=3.0):
    """Hỏi giờ máy chủ NTP: độ lệch giờ và độ trễ khứ hồi"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        t1 = time.time()
        sec = int(t1) + NTP_EPOCH
        s.sendto(b"\x23" + b"\x00" * 39 + struct.pack("!II", sec, int((t1 % 1) * 2 ** 32)), (server, 123))
        data, _ = s.recvfrom(512)
        t4 = time.time()
    except socket.timeout:
        return {"server": server, "error": f"Máy chủ NTP {server} không trả lời"}
    finally:
        s.close()

    def ts(b):
        """Mốc thời gian NTP 64 bit -> giây Unix"""
        a, f = struct.unpack("!II", b)
        return a - NTP_EPOCH + f / 2 ** 32

    t2, t3 = ts(data[32:40]), ts(data[40:48])
    return {"server": server, "stratum": data[1], "offset_ms": round(((t2 - t1) + (t3 - t4)) / 2 * 1000, 2),
            "delay_ms": round(((t4 - t1) - (t3 - t2)) * 1000, 2)}


def probe_syslog(server, tag):
    """Gửi một dòng syslog UDP (để agent tìm lại trong kho nhật ký)"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.sendto(f"<14>{time.strftime('%b %d %H:%M:%S')} probe netlab: {tag}".encode(), (server, 514))
    finally:
        s.close()
    return {"server": server, "tag": tag, "sent": True}


def _mac(iface):
    """MAC của cổng iface"""
    import fcntl
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        info = fcntl.ioctl(s.fileno(), SIOCGIFHWADDR, struct.pack("256s", iface.encode()[:15]))
    finally:
        s.close()
    return info[18:24]


def spoof_arp(iface, fake_ip):
    """Gửi ARP trả lời không ai hỏi (gratuitous) nhận IP không phải của mình (thử DAI)"""
    mac = _mac(iface)
    ip = socket.inet_aton(fake_ip)
    arp = struct.pack("!HHBBH6s4s6s4s", 1, 0x0800, 6, 4, 2, mac, ip, b"\xff" * 6, ip)
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW)
    try:
        s.bind((iface, 0))
        for _ in range(3):
            s.send(b"\xff" * 6 + mac + struct.pack("!H", ETH_P_ARP) + arp)
            time.sleep(0.1)
    finally:
        s.close()
    return {"iface": iface, "claimed_ip": fake_ip, "sent": 3}


def _checksum(data):
    """Tổng kiểm tra Internet (RFC 1071)"""
    if len(data) % 2:
        data += b"\x00"
    total = sum(struct.unpack(f"!{len(data) // 2}H", data))
    total = (total >> 16) + (total & 0xFFFF)
    return ~(total + (total >> 16)) & 0xFFFF


def spoof_ip(iface, fake_src, dst):
    """Gửi gói ICMP echo mang IP nguồn giả (thử IP Source Guard)"""
    icmp = struct.pack("!BBHHH", 8, 0, 0, 0x4E4C, 1) + b"netlab-spoof"
    icmp = icmp[:2] + struct.pack("!H", _checksum(icmp)) + icmp[4:]
    hdr = struct.pack("!BBHHHBBH4s4s", 0x45, 0, 20 + len(icmp), random.randint(0, 0xFFFF), 0, 64, 1, 0,
                      socket.inet_aton(fake_src), socket.inet_aton(dst))
    hdr = hdr[:10] + struct.pack("!H", _checksum(hdr)) + hdr[12:]
    s = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_RAW)
    try:
        s.setsockopt(socket.SOL_SOCKET, SO_BINDTODEVICE, iface.encode())
        for _ in range(3):
            s.sendto(hdr + icmp, (dst, 0))
            time.sleep(0.1)
    finally:
        s.close()
    return {"iface": iface, "fake_src": fake_src, "dst": dst, "sent": 3}


def rogue_dhcp(iface):
    """Gửi một gói DHCPOFFER giả từ cổng 67 (thử DHCP Snooping)"""
    xid = random.randint(1, 0xFFFFFFFF)
    offer = bytearray(dhcp_discover("02:00:00:00:00:01", xid))
    offer[0] = 2
    offer[16:20] = socket.inet_aton("10.6.40.99")
    offer[-12:] = bytes([53, 1, 2, 54, 4]) + socket.inet_aton("10.6.40.66") + bytes([255, 0])
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        s.setsockopt(socket.SOL_SOCKET, SO_BINDTODEVICE, iface.encode())
        s.bind(("", 67))
        for _ in range(3):
            s.sendto(bytes(offer), ("255.255.255.255", 68))
            time.sleep(0.1)
    finally:
        s.close()
    return {"iface": iface, "sent": 3}


def send_bpdu(iface, count):
    """Gửi BPDU RSTP như một switch lạ cắm vào cổng (thử BPDU Guard); mã cầu nối ưu tiên thấp nhất nên không giành được root"""
    mac = _mac(iface)
    bid = struct.pack("!H", 0xF000) + mac
    bpdu = struct.pack("!HBBB8sI8sHHHHHB", 0, 2, 2, 0x0C, bid, 0, bid, 0x8001, 0, 20 * 256, 2 * 256, 15 * 256, 0)
    frame = STP_DST + mac + struct.pack("!H", 3 + len(bpdu)) + b"\x42\x42\x03" + bpdu
    n = max(1, min(int(count), 10))
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW)
    try:
        s.bind((iface, 0))
        for _ in range(n):
            s.send(frame)
            time.sleep(0.5)
    finally:
        s.close()
    return {"iface": iface, "sent": n, "bridge_id": "f000." + mac.hex()}


def storm(iface, count):
    """Phát dồn dập khung broadcast như khi mạng có vòng lặp (thử Storm Control)"""
    mac = _mac(iface)
    frame = b"\xff" * 6 + mac + struct.pack("!H", ETH_P_STORM) + b"netlab-storm".ljust(46, b"\x00")
    n = max(1, min(int(count), 20000))
    t0 = time.time()
    s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW)
    try:
        s.bind((iface, 0))
        for _ in range(n):
            s.send(frame)
    finally:
        s.close()
    return {"iface": iface, "sent": n, "seconds": round(time.time() - t0, 3)}


USAGE = ("Cách dùng: dns <máy chủ> <tên> | dhcp <cổng> <MAC> | tcp <IP> <cổng> | web <DNS> <tên> <CA> | "
         "mail <DNS> <tên> <CA> <tài khoản> <miền> (mật khẩu: biến NETLAB_PROBE_PASS) | ntp <IP> | syslog <IP> <nhãn> | spoof-arp <cổng> <IP> | "
         "spoof-ip <cổng> <IP nguồn giả> <IP đích> | rogue-dhcp <cổng> | bpdu <cổng> <số gói> | storm <cổng> <số khung>")


def main(argv):
    """svc_probe.py <phép thử> <tham số...>: in một dòng JSON (xem USAGE)."""
    cmds = {("dns", 3): probe_dns, ("dhcp", 3): probe_dhcp, ("tcp", 3): probe_tcp, ("web", 4): probe_web, ("mail", 6): probe_mail,
            ("ntp", 2): probe_ntp, ("syslog", 3): probe_syslog, ("spoof-arp", 3): spoof_arp, ("spoof-ip", 4): spoof_ip,
            ("rogue-dhcp", 2): rogue_dhcp, ("bpdu", 3): send_bpdu, ("storm", 3): storm}
    fn = cmds.get((argv[0] if argv else "", len(argv)))
    try:
        res = fn(*argv[1:]) if fn else {"error": USAGE}
    except (OSError, ValueError, ssl.SSLError, smtplib.SMTPException, imaplib.IMAP4.error) as e:
        res = {"error": f"{type(e).__name__}: {e}"}
    print(json.dumps(res, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
