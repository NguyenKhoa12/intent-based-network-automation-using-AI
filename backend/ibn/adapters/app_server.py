import base64
import json
import os
import re
import secrets
import socket
import ssl
import struct
import sys
import threading
import time
from pathlib import Path

NTP_EPOCH = 2208988800
MAX_LOG_LINES, KEEP_LINES = 5000, 4000
SEND_RATE = 50
MAX_MAIL = 10 * 1024 * 1024
_PRI = re.compile(r"^<(\d{1,3})>")
LOG_LEVELS = (("<FATAL>", 2), ("<BUG>", 2), ("<ERR>", 3), ("<WARN>", 4), ("<AUTH>", 5), ("<RMT>", 5), ("<INFO>", 6), ("<TRACE>", 7))
DOWN_WORDS = ("down", "Down", "removed", "FAULT", "BACKUP STATE", "error", "Error", "fault", "backup")
UP_WORDS = ("Established", "MASTER STATE", "Up", " up", "primary")


class LineIO:
    def __init__(self, sock):
        """Đọc / ghi theo dòng trên một kết nối TCP, chuyển được sang TLS giữa chừng (STARTTLS)"""
        self.sock, self.buf = sock, b""

    def readline(self, limit=16384):
        """Một dòng (kèm ký tự xuống dòng); None khi kết nối đóng hoặc dòng quá dài"""
        while b"\n" not in self.buf:
            if len(self.buf) > limit:
                return None
            data = self.sock.recv(4096)
            if not data:
                return None
            self.buf += data
        line, _, self.buf = self.buf.partition(b"\n")
        return (line + b"\n").decode("utf-8", "replace")

    def read_head(self, limit=16384):
        """Phần đầu của một yêu cầu HTTP / RTSP (tới dòng trống); None nếu không đọc được"""
        while b"\r\n\r\n" not in self.buf and b"\n\n" not in self.buf:
            if len(self.buf) > limit:
                return None
            data = self.sock.recv(4096)
            if not data:
                return None
            self.buf += data
        return self.buf.decode("latin-1")

    def send(self, data):
        """Gửi chuỗi hoặc byte"""
        self.sock.sendall(data.encode("utf-8") if isinstance(data, str) else data)

    def starttls(self, ctx):
        """Chuyển kết nối đang mở sang TLS (phía máy chủ)"""
        self.sock = ctx.wrap_socket(self.sock, server_side=True)
        self.buf = b""


class Sender:
    def __init__(self, target, host, port=514):
        """Gửi nhật ký kiểu syslog UDP (RFC 3164) tới máy chủ Syslog, giới hạn tốc độ"""
        self.target = (target, port) if target else None
        self.host = host
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM) if target else None
        self.tokens, self.last = float(SEND_RATE), time.time()
        self.lock = threading.Lock()

    def send(self, tag, msg, sev=6, fac=16):
        """Gửi một dòng nhật ký (bỏ qua khi vượt tốc độ hoặc không có máy chủ Syslog)"""
        if not self.target:
            return
        with self.lock:
            now = time.time()
            self.tokens = min(SEND_RATE, self.tokens + (now - self.last) * SEND_RATE)
            self.last = now
            if self.tokens < 1:
                return
            self.tokens -= 1
        stamp = time.strftime("%b %d %H:%M:%S", time.localtime())
        line = f"<{fac * 8 + sev}>{stamp} {self.host} {tag}: {msg}"
        try:
            self.sock.sendto(line.encode("utf-8", "replace")[:1400], self.target)
        except OSError:
            pass


class Ctx:
    def __init__(self, spec):
        """Cấu hình chung của một máy chủ ứng dụng: tên, chứng thư TLS, tài khoản mail, nơi gửi nhật ký"""
        self.spec = spec
        self.node = spec.get("node") or socket.gethostname()
        self.name = spec.get("name") or self.node
        self.title = spec.get("title") or self.name
        self.ip = spec.get("ip") or ""
        self.domain = spec.get("domain") or "congty.internal"
        self.users = spec.get("users") or {}
        self.mail_dir = spec.get("mail_dir") or "/run/netlab-apps/mail"
        self.log_dir = spec.get("log_dir") or "/run/netlab-apps/syslog"
        self.sender = Sender(spec.get("syslog"), self.node)
        self.tls = None
        if spec.get("cert") and spec.get("key"):
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(spec["cert"], spec["key"])
            self.tls = ctx
        self.log_lock = threading.Lock()
        self.log_lines = None

    def log(self, tag, msg, sev=6):
        """Ghi nhật ký của dịch vụ ra stdout và gửi về máy chủ Syslog"""
        print(f"{time.strftime('%H:%M:%S')} {tag}: {msg}", flush=True)
        self.sender.send(tag, msg, sev)

    def store_syslog(self, src, data):
        """Lưu một gói syslog nhận được thành một dòng JSON (giữ tối đa MAX_LOG_LINES dòng)"""
        text = data.decode("utf-8", "replace").strip()
        m = _PRI.match(text)
        pri = int(m.group(1)) if m else 13
        rec = {"t": round(time.time(), 3), "src": src, "pri": pri, "fac": pri // 8, "sev": pri % 8,
               "msg": text[m.end():] if m else text}
        path = Path(self.log_dir) / f"{self.node}.jsonl"
        with self.log_lock:
            os.makedirs(self.log_dir, exist_ok=True)
            if self.log_lines is None:
                self.log_lines = sum(1 for _ in open(path, "rb")) if path.exists() else 0
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self.log_lines += 1
            if self.log_lines > MAX_LOG_LINES:
                keep = path.read_text(encoding="utf-8").splitlines()[-KEEP_LINES:]
                path.write_text("\n".join(keep) + "\n", encoding="utf-8")
                self.log_lines = len(keep)


def serve_tcp(port, handler, tls=None):
    """Lắng nghe TCP trên cổng port, mỗi kết nối một luồng chạy handler(kết nối, IP máy khách); tls: bọc TLS ngay khi nhận"""
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("0.0.0.0", port))
    srv.listen(64)

    def one(conn, peer):
        """Phục vụ một kết nối rồi đóng"""
        conn.settimeout(20)
        try:
            if tls:
                conn = tls.wrap_socket(conn, server_side=True)
            handler(conn, peer)
        except (OSError, ssl.SSLError, ValueError, UnicodeError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def loop():
        """Nhận kết nối mới mãi mãi"""
        while True:
            conn, addr = srv.accept()
            threading.Thread(target=one, args=(conn, addr[0]), daemon=True).start()

    threading.Thread(target=loop, daemon=True).start()


def serve_udp(port, handler):
    """Lắng nghe UDP trên cổng port: handler(dữ liệu, IP máy gửi, thời điểm nhận) trả về gói trả lời hoặc None"""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("0.0.0.0", port))

    def loop():
        """Nhận gói và trả lời mãi mãi"""
        while True:
            data, addr = s.recvfrom(65535)
            try:
                reply = handler(data, addr[0], time.time())
            except (ValueError, OSError, struct.error):
                reply = None
            if reply:
                try:
                    s.sendto(reply, addr)
                except OSError:
                    pass

    threading.Thread(target=loop, daemon=True).start()


def http_response(status, body, ctype="text/html; charset=utf-8", extra=None):
    """Một phản hồi HTTP/1.1 đầy đủ (đóng kết nối sau khi gửi)"""
    reasons = {200: "OK", 301: "Moved Permanently", 404: "Not Found", 400: "Bad Request"}
    head = [f"HTTP/1.1 {status} {reasons.get(status, 'OK')}", "Server: NetLab-Web", f"Content-Type: {ctype}",
            f"Content-Length: {len(body)}", "Connection: close"] + [f"{k}: {v}" for k, v in (extra or {}).items()]
    return ("\r\n".join(head) + "\r\n\r\n").encode("latin-1") + body


def http_handler(ctx, tls_on, redirect):
    """Máy chủ web: cổng thường chuyển hướng sang HTTPS (redirect), trang chủ, /whoami trả IP máy khách, /health"""
    def handle(conn, peer):
        """Phục vụ một yêu cầu HTTP"""
        io = LineIO(conn)
        head = io.read_head()
        if head is None:
            return
        lines = head.replace("\r\n", "\n").split("\n")
        parts = lines[0].split()
        if len(parts) < 2:
            io.send(http_response(400, b"bad request\n", "text/plain"))
            return
        method, path = parts[0], parts[1]
        headers = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:] if ":" in ln)}
        host = headers.get("host", ctx.name).split(":")[0] or ctx.name
        extra, ctype = None, "text/html; charset=utf-8"
        if redirect and not tls_on:
            status, body, extra = 301, b"", {"Location": f"https://{host}{path}"}
        elif path.startswith("/whoami"):
            status, body, ctype = 200, f"{peer}\n".encode(), "text/plain; charset=utf-8"
        elif path.startswith("/health"):
            status, body, ctype = 200, b"ok\n", "text/plain"
        elif path in ("/", "/index.html"):
            page = (f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{ctx.title}</title></head><body>"
                    f"<h1>{ctx.title}</h1><p>Máy chủ {ctx.node} ({ctx.ip}), {'HTTPS' if tls_on else 'HTTP'}</p>"
                    f"<p>Bạn truy cập từ {peer} lúc {time.strftime('%H:%M:%S %d/%m/%Y')}</p></body></html>")
            status, body = 200, page.encode("utf-8")
        else:
            status, body = 404, b"<h1>404</h1>"
        io.send(http_response(status, body if method != "HEAD" else b"", ctype, extra))
        ctx.log("web", f'{peer} "{method} {path}" {status} host={host} {"https" if tls_on else "http"}')

    return handle


def _addr_of(arg):
    """Địa chỉ mail trong tham số MAIL FROM:<...> / RCPT TO:<...>"""
    m = re.search(r"<([^>]*)>", arg)
    return (m.group(1) if m else arg.split(":", 1)[-1]).strip().lower()


def check_login(users, user, password):
    """Tài khoản mail có đúng mật khẩu không (so sánh an toàn thời gian)"""
    want = users.get(user)
    return bool(want) and secrets.compare_digest(str(want), str(password))


def smtp_auth(ctx, io, arg):
    """Lệnh AUTH PLAIN / LOGIN -> tên tài khoản khi đăng nhập đúng, None khi sai"""
    parts = arg.split()
    mech = parts[0].upper() if parts else ""
    if mech == "PLAIN":
        blob = parts[1] if len(parts) > 1 else None
        if blob is None:
            io.send("334 \r\n")
            blob = (io.readline() or "").strip()
        raw = base64.b64decode(blob + "===", validate=False).decode("utf-8", "replace").split("\x00")
        user, password = (raw[1], raw[2]) if len(raw) >= 3 else ("", "")
    elif mech == "LOGIN":
        io.send("334 VXNlcm5hbWU6\r\n")
        user = base64.b64decode((io.readline() or "").strip() + "===").decode("utf-8", "replace")
        io.send("334 UGFzc3dvcmQ6\r\n")
        password = base64.b64decode((io.readline() or "").strip() + "===").decode("utf-8", "replace")
    else:
        return None
    user = user.split("@")[0].lower()
    return user if check_login(ctx.users, user, password) else None


def store_mail(ctx, user, sender, data):
    """Lưu một thư vào hộp thư của user (mỗi thư một tệp .eml)"""
    box = Path(ctx.mail_dir) / user
    os.makedirs(box, exist_ok=True)
    path = box / f"{time.time():.6f}-{secrets.token_hex(3)}.eml"
    path.write_text(f"Return-Path: <{sender}>\r\n" + data, encoding="utf-8")


def smtp_handler(ctx, submission):
    """Máy chủ SMTP: cổng nhận thư (25) chỉ nhận thư cho miền nội bộ, cổng gửi thư (submission, 587) bắt buộc STARTTLS và đăng nhập"""

    def handle(conn, peer):
        """Phục vụ một phiên SMTP"""
        io = LineIO(conn)
        tls_on, user, sender, rcpts = False, None, None, []
        io.send(f"220 {ctx.name} ESMTP NetLab\r\n")
        while True:
            line = io.readline()
            if line is None:
                return
            cmd = line.strip()
            verb = cmd.split(" ", 1)[0].upper()
            arg = cmd[len(verb):].strip()
            if verb == "EHLO":
                caps = ["SIZE 10485760", "8BITMIME"] + (["STARTTLS"] if ctx.tls and not tls_on else []) + (
                    ["AUTH PLAIN LOGIN"] if tls_on else [])
                io.send(f"250-{ctx.name}\r\n" + "".join(f"250-{c}\r\n" for c in caps[:-1]) + f"250 {caps[-1]}\r\n")
            elif verb == "HELO":
                io.send(f"250 {ctx.name}\r\n")
            elif verb == "STARTTLS":
                if not ctx.tls or tls_on:
                    io.send("454 4.7.0 TLS not available\r\n")
                    continue
                io.send("220 2.0.0 Ready to start TLS\r\n")
                io.starttls(ctx.tls)
                tls_on, user, sender, rcpts = True, None, None, []
            elif verb == "AUTH":
                if not tls_on:
                    io.send("538 5.7.11 Encryption required for requested authentication mechanism\r\n")
                    continue
                user = smtp_auth(ctx, io, arg)
                io.send("235 2.7.0 Authentication successful\r\n" if user else "535 5.7.8 Authentication credentials invalid\r\n")
                ctx.log("mail", f"{peer} AUTH {'ok user=' + user if user else 'failed'}", 6 if user else 4)
            elif verb == "MAIL":
                if submission and not tls_on:
                    io.send("530 5.7.0 Must issue a STARTTLS command first\r\n")
                elif submission and not user:
                    io.send("530 5.7.0 Authentication required\r\n")
                else:
                    sender, rcpts = _addr_of(arg), []
                    io.send("250 2.1.0 Ok\r\n")
            elif verb == "RCPT":
                addr = _addr_of(arg)
                local = addr.endswith("@" + ctx.domain)
                if sender is None:
                    io.send("503 5.5.1 Error: need MAIL command\r\n")
                elif not local and not user:
                    io.send("554 5.7.1 Relay access denied\r\n")
                    ctx.log("mail", f"{peer} relay denied to={addr}", 4)
                elif local and addr.split("@")[0] not in ctx.users:
                    io.send("550 5.1.1 Recipient address rejected: user unknown\r\n")
                else:
                    rcpts.append(addr)
                    io.send("250 2.1.5 Ok\r\n")
            elif verb == "DATA":
                if not rcpts:
                    io.send("503 5.5.1 Error: need RCPT command\r\n")
                    continue
                io.send("354 End data with <CR><LF>.<CR><LF>\r\n")
                body, size = [], 0
                while True:
                    ln = io.readline()
                    if ln is None:
                        return
                    if ln.rstrip("\r\n") == ".":
                        break
                    size += len(ln)
                    if size > MAX_MAIL:
                        io.send("552 5.3.4 Message too big\r\n")
                        return
                    body.append(ln[1:] if ln.startswith("..") else ln)
                data = "".join(body)
                for r in rcpts:
                    if r.endswith("@" + ctx.domain):
                        store_mail(ctx, r.split("@")[0], sender, data)
                io.send("250 2.0.0 Ok: queued\r\n")
                ctx.log("mail", f"{peer} from={sender} to={','.join(rcpts)} size={size} {'tls' if tls_on else 'plain'}"
                        + (f" user={user}" if user else ""))
                sender, rcpts = None, []
            elif verb == "RSET":
                sender, rcpts = None, []
                io.send("250 2.0.0 Ok\r\n")
            elif verb == "NOOP":
                io.send("250 2.0.0 Ok\r\n")
            elif verb == "QUIT":
                io.send("221 2.0.0 Bye\r\n")
                return
            else:
                io.send("502 5.5.2 Error: command not recognized\r\n")

    return handle


def imap_tokens(line):
    """Tách dòng lệnh IMAP thành các từ (giữ nguyên chuỗi trong ngoặc kép)"""
    out, cur, quoted, esc, had = [], [], False, False, False
    for ch in line.rstrip("\r\n"):
        if quoted:
            if esc:
                cur.append(ch)
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                quoted = False
            else:
                cur.append(ch)
        elif ch == '"':
            quoted, had = True, True
        elif ch == " ":
            if cur or had:
                out.append("".join(cur))
                cur, had = [], False
        else:
            cur.append(ch)
    if cur or had:
        out.append("".join(cur))
    return out


def seq_set(spec, count):
    """Tập số thứ tự thư IMAP ("1", "2:4", "1:*", "1,3") -> danh sách số hợp lệ"""
    out = []
    for part in str(spec).split(","):
        lo, _, hi = part.partition(":")
        lo = count if lo == "*" else int(lo)
        hi = lo if not hi else (count if hi == "*" else int(hi))
        out += [n for n in range(min(lo, hi), max(lo, hi) + 1) if 1 <= n <= count]
    return out


def imap_handler(ctx):
    """Máy chủ IMAP trên TLS (993): đăng nhập, mở INBOX, tìm, đọc thư"""
    def handle(conn, peer):
        """Phục vụ một phiên IMAP"""
        io = LineIO(conn)
        user, msgs = None, []
        io.send("* OK [CAPABILITY IMAP4rev1 AUTH=PLAIN] NetLab IMAP4rev1 ready\r\n")
        while True:
            line = io.readline()
            if line is None:
                return
            parts = imap_tokens(line)
            if len(parts) < 2:
                io.send("* BAD missing tag or command\r\n")
                continue
            tag, cmd, args = parts[0], parts[1].upper(), parts[2:]
            if cmd == "CAPABILITY":
                io.send(f"* CAPABILITY IMAP4rev1 AUTH=PLAIN\r\n{tag} OK CAPABILITY completed\r\n")
            elif cmd == "NOOP":
                io.send(f"{tag} OK NOOP completed\r\n")
            elif cmd == "LOGOUT":
                io.send(f"* BYE NetLab IMAP server logging out\r\n{tag} OK LOGOUT completed\r\n")
                return
            elif cmd == "LOGIN":
                name = (args[0] if args else "").split("@")[0].lower()
                ok = len(args) >= 2 and check_login(ctx.users, name, args[1])
                user = name if ok else None
                io.send(f"{tag} OK LOGIN completed\r\n" if ok else f"{tag} NO [AUTHENTICATIONFAILED] Invalid credentials\r\n")
                ctx.log("mail", f"{peer} imap login {'ok user=' + name if ok else 'failed user=' + name}", 6 if ok else 4)
            elif user is None:
                io.send(f"{tag} NO Please log in first\r\n")
            elif cmd in ("SELECT", "EXAMINE"):
                box = Path(ctx.mail_dir) / user
                msgs = sorted(box.glob("*.eml")) if box.is_dir() else []
                io.send(f"* FLAGS (\\Seen)\r\n* {len(msgs)} EXISTS\r\n* 0 RECENT\r\n* OK [UIDVALIDITY 1] UIDs valid\r\n"
                        f"{tag} OK [{'READ-ONLY' if cmd == 'EXAMINE' else 'READ-WRITE'}] {cmd} completed\r\n")
            elif cmd == "SEARCH":
                io.send("* SEARCH" + "".join(f" {i}" for i in range(1, len(msgs) + 1)) + f"\r\n{tag} OK SEARCH completed\r\n")
            elif cmd == "FETCH" and args:
                items = " ".join(args[1:]).upper()
                try:
                    nums = seq_set(args[0], len(msgs))
                except ValueError:
                    io.send(f"{tag} BAD invalid sequence set\r\n")
                    continue
                for n in nums:
                    data = msgs[n - 1].read_bytes()
                    if "RFC822.SIZE" in items and "RFC822 " not in items + " " and "BODY" not in items:
                        io.send(f"* {n} FETCH (RFC822.SIZE {len(data)})\r\n")
                    else:
                        io.send(f"* {n} FETCH (RFC822 {{{len(data)}}}\r\n".encode() + data + b")\r\n")
                io.send(f"{tag} OK FETCH completed\r\n")
            else:
                io.send(f"{tag} BAD command not supported\r\n")

    return handle


def banner_handler(banner=b"", reply=b""):
    """Cổng dịch vụ chỉ cần trả lời được (AD, SMB, ERP, rsync, in ấn): gửi lời chào, đọc yêu cầu, gửi trả lời rồi đóng"""
    def handle(conn, peer):
        """Phục vụ một kết nối"""
        if banner:
            conn.sendall(banner)
        conn.settimeout(3)
        try:
            data = conn.recv(4096)
        except socket.timeout:
            data = b""
        if data and reply:
            conn.sendall(reply)

    return handle


def rtsp_handler(ctx):
    """Máy chủ RTSP tối giản (camera, máy ghi hình): trả 200 OK cho mọi yêu cầu"""
    def handle(conn, peer):
        """Phục vụ một yêu cầu RTSP"""
        io = LineIO(conn)
        head = io.read_head()
        if head is None:
            return
        cseq = re.search(r"(?im)^cseq:\s*(\d+)", head)
        io.send(f"RTSP/1.0 200 OK\r\nCSeq: {cseq.group(1) if cseq else 1}\r\nServer: NetLab-RTSP ({ctx.title})\r\n"
                "Public: OPTIONS, DESCRIBE, SETUP, PLAY, TEARDOWN\r\n\r\n")
        ctx.log("rtsp", f"{peer} {head.splitlines()[0][:80]}")

    return handle


def ntp_reply(req, received):
    """Trả lời NTP (mode 4, stratum 2) cho gói hỏi mode 3; None nếu không phải gói hỏi"""
    if len(req) < 48 or req[0] & 7 != 3:
        return None
    vn = (req[0] >> 3) & 7

    def stamp(t):
        """Mốc thời gian NTP 64 bit"""
        return struct.pack("!II", int(t) + NTP_EPOCH, int((t % 1) * 2 ** 32))

    head = struct.pack("!BBbb", (vn << 3) | 4, 2, req[2], -20) + struct.pack("!II", 0, 0x100) + b"LOCL"
    return head + stamp(received - 1) + req[40:48] + stamp(received) + stamp(time.time())


def sip_reply(data, ctx):
    """Trả lời SIP: OPTIONS -> 200 OK (giữ Via, From, To, Call-ID, CSeq), yêu cầu khác -> 501"""
    text = data.decode("utf-8", "replace")
    lines = text.split("\r\n")
    if not lines or not lines[0].strip() or lines[0].startswith("SIP/2.0"):
        return None
    method = lines[0].split()[0].upper()
    keep = [ln for ln in lines[1:] if ln.split(":", 1)[0].strip().lower() in ("via", "v", "from", "f", "to", "t", "call-id", "i",
                                                                             "cseq")]
    status = "200 OK" if method == "OPTIONS" else "501 Not Implemented"
    return ("\r\n".join([f"SIP/2.0 {status}"] + keep + [f"Server: NetLab-PBX ({ctx.title})", "Allow: INVITE, ACK, CANCEL, BYE, OPTIONS",
                                                       "Content-Length: 0", "", ""])).encode()


def serve(spec):
    """Chạy mọi dịch vụ khai báo trong spec["listeners"] rồi chờ mãi"""
    ctx = Ctx(spec)
    started = []
    for item in spec.get("listeners") or ():
        kind, port = item["kind"], int(item["port"])
        if kind in ("http", "https"):
            tls = ctx.tls if kind == "https" else None
            if kind == "https" and not tls:
                continue
            serve_tcp(port, http_handler(ctx, kind == "https", bool(item.get("redirect"))), tls)
        elif kind == "smtp":
            serve_tcp(port, smtp_handler(ctx, bool(item.get("submission", port == 587))))
        elif kind == "imaps":
            if not ctx.tls:
                continue
            serve_tcp(port, imap_handler(ctx), ctx.tls)
        elif kind == "banner":
            serve_tcp(port, banner_handler(item.get("banner", "").encode(), item.get("reply", "").encode()))
        elif kind == "rtsp":
            serve_tcp(port, rtsp_handler(ctx))
        elif kind == "syslog":
            serve_udp(port, lambda data, src, _t: ctx.store_syslog(src, data))
        elif kind == "ntp":
            serve_udp(port, lambda data, _src, t: ntp_reply(data, t))
        elif kind == "sip":
            serve_udp(port, lambda data, _src, _t: sip_reply(data, ctx))
        elif kind == "echo":
            serve_udp(port, lambda data, _src, _t: data[:512])
        else:
            continue
        started.append(f"{kind}/{port}")
    print(f"[app] {ctx.node}: {', '.join(started) or 'không có dịch vụ'}", flush=True)
    ctx.log("app", f"started {' '.join(started)}")
    while True:
        time.sleep(3600)


def kmsg_loop(prefix, sender):
    """Đọc nhật ký kernel (/dev/kmsg), gửi các dòng của tường lửa router này (bắt đầu bằng prefix) về Syslog"""
    fd = os.open("/dev/kmsg", os.O_RDONLY)
    os.lseek(fd, 0, os.SEEK_END)
    while True:
        try:
            rec = os.read(fd, 8192)
        except BrokenPipeError:
            continue
        except OSError:
            time.sleep(1)
            continue
        msg = rec.decode("utf-8", "replace").partition(";")[2].split("\n", 1)[0]
        if msg.startswith(prefix):
            body = msg[len(prefix):].strip()
            pid, _, rest = body.partition(" ")
            sender.send("fw", f"deny policy={pid.lstrip('p') or '0'} {rest}", 4)


def level_of(line):
    """Mức nghiêm trọng syslog của một dòng nhật ký BIRD / keepalived / conntrackd: mất phiên, đổi sang dự phòng là cảnh báo"""
    lvl = next((v for k, v in LOG_LEVELS if k in line), 6)
    if lvl > 4 and any(w in line for w in DOWN_WORDS):
        return 4
    if lvl > 5 and any(w in line for w in UP_WORDS):
        return 5
    return lvl


def tail_loop(tag, path, sender):
    """Theo dõi một tệp nhật ký (BIRD, keepalived, conntrackd), gửi dòng mới về Syslog"""
    pos = None
    while True:
        try:
            size = os.path.getsize(path)
            if pos is None or size < pos:
                pos = size if pos is None else 0
            if size > pos:
                with open(path, "rb") as f:
                    f.seek(pos)
                    chunk = f.read(65536)
                pos += len(chunk)
                for line in chunk.decode("utf-8", "replace").splitlines():
                    if line.strip():
                        sender.send(tag, line.strip()[:400], level_of(line))
        except OSError:
            pass
        time.sleep(0.5)


def ship(spec):
    """Gửi nhật ký của router (tường lửa, BIRD, keepalived, conntrackd) về máy chủ Syslog"""
    sender = Sender(spec.get("syslog"), spec.get("node") or socket.gethostname())
    if spec.get("prefix"):
        threading.Thread(target=kmsg_loop, args=(spec["prefix"], sender), daemon=True).start()
    for tag, path in spec.get("tails") or ():
        threading.Thread(target=tail_loop, args=(tag, path, sender), daemon=True).start()
    sender.send("netlab", "log shipping started", 6)
    while True:
        time.sleep(3600)


def main(argv):
    """app_server.py serve <spec.json> | ship <spec.json>"""
    if len(argv) != 2 or argv[0] not in ("serve", "ship"):
        print("Cách dùng: app_server.py serve|ship <spec.json>", file=sys.stderr)
        return 2
    spec = json.loads(Path(argv[1]).read_text(encoding="utf-8"))
    (serve if argv[0] == "serve" else ship)(spec)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
