import ipaddress
import re
import secrets

from . import services

RUN_DIR = "/run/netlab-mgmt"
KEY = f"{RUN_DIR}/agent_key"
AUTHORIZED = f"{RUN_DIR}/authorized_keys"
SNMP_USER = "netlab"
SYS_OIDS = {"descr": ".1.3.6.1.2.1.1.1.0", "uptime": ".1.3.6.1.2.1.1.3.0", "name": ".1.3.6.1.2.1.1.5.0",
            "location": ".1.3.6.1.2.1.1.6.0", "ifnumber": ".1.3.6.1.2.1.2.1.0"}
IF_OIDS = {"descr": ".1.3.6.1.2.1.2.2.1.2", "oper": ".1.3.6.1.2.1.2.2.1.8", "in": ".1.3.6.1.2.1.31.1.1.1.6",
           "out": ".1.3.6.1.2.1.31.1.1.1.10"}
SNMP_VIEW = (".1.3.6.1.2.1.1", ".1.3.6.1.2.1.2", ".1.3.6.1.2.1.4", ".1.3.6.1.2.1.31")
NOC_ALIAS = "noc"
SSH_TIMEOUT = 5
NO_SSHD = "Máy ảo chưa có OpenSSH server nên router chưa mở SSH quản trị: sudo apt install -y openssh-server"
NO_SNMPD = "Máy ảo chưa cài snmpd / snmp nên router chưa trả lời SNMP: sudo apt install -y snmpd snmp rồi sudo systemctl restart netlab-agent"
_LINE = re.compile(r"^(\.[\d.]+)\s+(.*)$")


def targets(model):
    """{router: {site, ip}} địa chỉ quản trị: router chính dùng IP của nó trên LAN chính, router dự phòng dùng địa chỉ của nó trong LAN chính"""
    out = {}
    for code, s in sorted((model or {}).get("sites", {}).items()):
        out[s["router"]] = {"site": code, "ip": s["gw"]}
        if s.get("ha"):
            out[s["ha"]["backup"]] = {"site": code, "ip": str(ipaddress.ip_network(s["lan"]).network_address + s["ha"]["host"])}
    return out


def node_dir(name):
    """Thư mục riêng của router name (khóa máy chủ SSH, cấu hình, dữ liệu SNMP)"""
    return f"{RUN_DIR}/{name}"


def secrets_new():
    """Mật khẩu xác thực / mã hóa SNMPv3 mới cho mỗi lần dựng mạng (chỉ chữ số hex, đủ dài)"""
    return {"auth": secrets.token_hex(12), "priv": secrets.token_hex(12)}


def keygen_argv(path, comment):
    """Lệnh tạo cặp khóa ed25519 không mật khẩu"""
    return ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", comment, "-f", path]


def authorized_line(pub, nets):
    """Dòng authorized_keys của agent, chỉ dùng được khi đăng nhập từ dải quản trị"""
    return (f'from="{",".join(nets)}" ' if nets else "") + pub.strip() + "\n"


def sshd_conf(name):
    """Cấu hình sshd của router name: chỉ đăng nhập bằng khóa, chỉ root, có biển cảnh báo, nhật ký ra stderr"""
    d = node_dir(name)
    return "\n".join([
        "Port 22", "ListenAddress 0.0.0.0", f"HostKey {d}/ssh_host_ed25519_key", f"PidFile {d}/sshd.pid",
        "PermitRootLogin prohibit-password", "PubkeyAuthentication yes", "PasswordAuthentication no",
        "KbdInteractiveAuthentication no", f"AuthorizedKeysFile {AUTHORIZED}", "StrictModes no", "UsePAM no", "AllowUsers root",
        "X11Forwarding no", "AllowTcpForwarding no", "PrintMotd no", f"Banner {d}/banner", "LogLevel INFO", "MaxAuthTries 3",
        "LoginGraceTime 20",
    ]) + "\n"


def banner(name, site):
    """Biển cảnh báo trước khi đăng nhập SSH"""
    return f"*** {name} ({site}) - thiết bị mạng enterprise6. Chỉ quản trị viên được phép truy cập, mọi phiên đều được ghi nhật ký. ***\n"


def sshd_argv(name):
    """Lệnh chạy sshd nổi, nhật ký ra stderr"""
    return ["/usr/sbin/sshd", "-D", "-e", "-f", f"{node_dir(name)}/sshd_config"]


def snmpd_conf(name, site, sec):
    """Cấu hình snmpd của router name: chỉ SNMPv3 (SHA + AES, mức authPriv), chỉ đọc nhóm system / interfaces / ip"""
    lines = ["agentAddress udp:161", f"createUser {SNMP_USER} SHA {sec['auth']} AES {sec['priv']}"]
    lines += [f"view netlab included {o}" for o in SNMP_VIEW]
    lines += [f"rouser {SNMP_USER} priv -V netlab", f"sysName {name}", f"sysLocation {site} enterprise6",
              f"sysContact noc@{services.DOMAIN}", "dontLogTCPWrappersConnects yes"]
    return "\n".join(lines) + "\n"


def snmpd_argv(name):
    """Lệnh chạy snmpd nổi, chỉ đọc cấu hình riêng, nhật ký ra stdout"""
    d = node_dir(name)
    return ["snmpd", "-f", "-Lo", "-C", "-c", f"{d}/snmpd.conf", "-p", f"{d}/snmpd.pid"]


def snmp_env(name):
    """Biến môi trường của snmpd: thư mục dữ liệu riêng từng router (các namespace dùng chung ổ đĩa)"""
    return {"SNMP_PERSISTENT_DIR": f"{node_dir(name)}/snmp", "MIBS": ""}


def _auth(sec):
    """Tham số xác thực SNMPv3 cho snmpget / snmpbulkwalk"""
    return ["-v3", "-l", "authPriv", "-u", SNMP_USER, "-a", "SHA", "-A", sec["auth"], "-x", "AES", "-X", sec["priv"], "-Onqte",
            "-t", "2", "-r", "1"]


def snmpget_argv(ip, sec):
    """Lệnh đọc thông tin hệ thống của router qua SNMPv3"""
    return ["snmpget"] + _auth(sec) + [ip] + list(SYS_OIDS.values())


def snmpwalk_argv(ip, sec, oid):
    """Lệnh đọc một bảng SNMP (bulk walk)"""
    return ["snmpbulkwalk"] + _auth(sec) + [ip, oid]


def _value(text):
    """Giá trị SNMP dạng chữ -> chuỗi bỏ ngoặc kép"""
    text = text.strip()
    return text[1:-1] if len(text) >= 2 and text[0] == text[-1] == '"' else text


def parse_values(text):
    """Kết quả snmpget / snmpbulkwalk (-Onq) -> {OID: giá trị}"""
    out = {}
    for line in (text or "").splitlines():
        m = _LINE.match(line.strip())
        if m:
            out[m.group(1)] = _value(m.group(2))
    return out


def system_view(values):
    """{OID: giá trị} -> thông tin hệ thống (tên, mô tả, thời gian chạy theo giây, số cổng)"""
    out = {k: values.get(o) for k, o in SYS_OIDS.items()}
    try:
        out["uptime_s"] = int(out.pop("uptime")) // 100
    except (TypeError, ValueError):
        out["uptime_s"] = None
    return out


def interfaces_view(tables):
    """{tên cột: {OID: giá trị}} các bảng cổng -> [{index, descr, oper, in, out}] sắp theo chỉ số"""
    rows = {}
    for col, values in tables.items():
        base = IF_OIDS[col] + "."
        for oid, v in values.items():
            if oid.startswith(base) and oid[len(base):].isdigit():
                rows.setdefault(int(oid[len(base):]), {"index": int(oid[len(base):])})[col] = v
    out = []
    for i in sorted(rows):
        r = rows[i]
        r["oper"] = {"1": "up", "2": "down"}.get(str(r.get("oper")), r.get("oper"))
        for k in ("in", "out"):
            r[k] = int(r[k]) if str(r.get(k, "")).isdigit() else None
        out.append(r)
    return out


def ssh_argv(ip, command):
    """Lệnh ssh không hỏi (khóa agent, không lưu khóa máy chủ, hết giờ sau SSH_TIMEOUT giây)"""
    return ["ssh", "-i", KEY, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", f"ConnectTimeout={SSH_TIMEOUT}", "-o", "LogLevel=ERROR", f"root@{ip}", command]
