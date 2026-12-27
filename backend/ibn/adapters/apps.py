import json
import os
import re
import secrets
from pathlib import Path

from . import ha, l3core, pki, router, services

RUN_DIR = "/run/netlab-apps"
SPEC_DIR = f"{RUN_DIR}/specs"
LOG_DIR = f"{RUN_DIR}/syslog"
MAIL_DIR = f"{RUN_DIR}/mail"
SERVER = Path(__file__).with_name("app_server.py")
SYSLOG_ALIAS = "syslog"
_HEADER = re.compile(r"^[A-Z][a-z]{2} [ \d]\d \d\d:\d\d:\d\d (\S+) ")
SYSLOG_PORT = 514
MAIL_USERS = ("admin", "nhanvien", "ketoan")
PUBLIC_WEB = ("web.internet.test", router.PUBLIC_ADDRS[0].split("/")[0])
LISTENERS = {
    "web": [{"kind": "http", "port": 80, "redirect": True}, {"kind": "https", "port": 443}],
    "web_plain": [{"kind": "http", "port": 80}],
    "mail": [{"kind": "smtp", "port": 25}, {"kind": "smtp", "port": 587, "submission": True}, {"kind": "imaps", "port": 993}],
    "ntp": [{"kind": "ntp", "port": 123}],
    "ad": [{"kind": "banner", "port": 88}, {"kind": "echo", "port": 88}, {"kind": "banner", "port": 389},
           {"kind": "echo", "port": 389}, {"kind": "banner", "port": 636}],
    "smb": [{"kind": "banner", "port": 445}],
    "erp": [{"kind": "banner", "port": 3200, "banner": "NetLab ERP gateway ready\r\n", "reply": "OK\r\n"}],
    "sip": [{"kind": "sip", "port": 5060}],
    "video": [{"kind": "echo", "port": 8801}],
    "rsync": [{"kind": "banner", "port": 873, "banner": "@RSYNCD: 31.0\n", "reply": "@RSYNCD: EXIT\n"}],
    "rtsp": [{"kind": "rtsp", "port": 554}, {"kind": "echo", "port": 554}],
    "print": [{"kind": "banner", "port": 9100}, {"kind": "http", "port": 631}, {"kind": "banner", "port": 515, "reply": "\x00"}],
    "syslog": [{"kind": "syslog", "port": SYSLOG_PORT}],
}
APP_LABELS = {"web": "Web HTTP→HTTPS", "web_plain": "Web HTTP", "mail": "Mail SMTP 25/587, IMAPS 993", "ntp": "NTP",
              "ad": "Kerberos, LDAP", "smb": "SMB", "erp": "ERP 3200", "sip": "SIP 5060", "video": "Họp video 8801",
              "rsync": "rsync 873", "rtsp": "RTSP 554", "print": "In ấn 9100/631/515", "syslog": "Syslog UDP 514"}
BY_ALIAS = {"www": ("web",), "www2": ("web",), "dr-web": ("web",), "mail": ("mail",), "ad": ("ntp", "ad"),
            "dr-ad": ("ntp", "ad"), "files": ("smb",), "dr-files": ("smb",), "erp": ("erp", "web_plain"), "dr-erp": ("erp",),
            "pbx": ("sip",), "meet": ("video",), "backup": ("rsync",), "dr-backup1": ("rsync",), "dr-backup2": ("rsync",),
            "nvr": ("rtsp",), SYSLOG_ALIAS: ("syslog",)}
BY_LABEL = (("Máy in", ("print",)), ("Camera", ("rtsp",)), ("Điện thoại IP", ("sip",)))
TLS_APPS = ("web", "mail")


def apps_of(host, label):
    """Các nhóm dịch vụ chạy trên một host: theo tên gọi DNS (alias), không có thì theo nhãn thiết bị"""
    if host.get("alias") in BY_ALIAS:
        return BY_ALIAS[host["alias"]]
    return next((apps for prefix, apps in BY_LABEL if (label or "").startswith(prefix)), ())


def mail_users():
    """Tài khoản hộp thư thử nghiệm với mật khẩu ngẫu nhiên mới cho mỗi lần dựng mạng"""
    return {u: secrets.token_urlsafe(12) for u in MAIL_USERS}


def listeners(apps):
    """Danh sách cổng lắng nghe của các nhóm dịch vụ (bỏ trùng giao thức / cổng)"""
    out, seen = [], set()
    for a in apps:
        for item in LISTENERS[a]:
            key = ("udp" if item["kind"] in ("echo", "ntp", "sip", "syslog") else "tcp", item["port"])
            if key not in seen:
                seen.add(key)
                out.append(dict(item))
    return out


def ports_of(apps):
    """Các cặp (giao thức, cổng) mở của host, để hiển thị"""
    return [("udp" if i["kind"] in ("echo", "ntp", "sip", "syslog") else "tcp", i["port"]) for i in listeners(apps)]


def plan(hosts, labels, internet=None, users=None):
    """Kế hoạch máy chủ ứng dụng -> {"servers": {node: spec}, "syslog": {node, ip} | None, "errors": []}"""
    domain = services.DOMAIN
    syslog = next(({"node": h["name"], "ip": h["ip"]} for h in hosts if h.get("alias") == SYSLOG_ALIAS), None)
    out = {"servers": {}, "syslog": syslog, "errors": []}
    for h in hosts:
        apps = apps_of(h, labels.get(h["name"]))
        if not apps:
            continue
        alias = h.get("alias")
        names = ([f"{alias}.{domain}", alias] if alias else []) + [f"{h['name']}.{domain}", h["name"]]
        spec = {"node": h["name"], "name": names[0], "title": labels.get(h["name"]) or names[0], "ip": h["ip"],
                "domain": domain, "apps": list(apps), "listeners": listeners(apps), "log_dir": LOG_DIR, "mail_dir": MAIL_DIR,
                "tls_names": names if any(a in TLS_APPS for a in apps) else [],
                "syslog": syslog["ip"] if syslog and syslog["node"] != h["name"] else None}
        if "mail" in apps:
            spec["users"] = dict(users or {})
        out["servers"][h["name"]] = spec
    if internet:
        out["servers"][internet] = {"node": internet, "name": PUBLIC_WEB[0], "title": f"{PUBLIC_WEB[0]} (Internet)",
                                    "ip": PUBLIC_WEB[1], "domain": "internet.test", "apps": ["web"],
                                    "listeners": listeners(("web",)), "log_dir": LOG_DIR, "mail_dir": MAIL_DIR,
                                    "tls_names": [PUBLIC_WEB[0], "internet.test"], "syslog": None}
    return out


def with_certs(spec, base=pki.PKI_DIR):
    """Cấp chứng thư TLS do CA nội bộ ký cho máy chủ cần HTTPS / STARTTLS / IMAPS rồi ghi đường dẫn vào spec"""
    if not spec.get("tls_names"):
        return spec
    p = pki.issue(spec["node"], "server", dns=spec["tls_names"], ips=[spec["ip"]] if spec.get("ip") else [], base=base)
    return {**spec, "cert": p["cert"], "key": p["key"]}


def write_spec(spec, name=None):
    """Ghi spec của một máy chủ (hoặc của bộ gửi nhật ký, tên tệp name) ra tệp JSON chỉ root đọc được vì có mật khẩu hộp thư -> đường dẫn"""
    os.makedirs(SPEC_DIR, mode=0o700, exist_ok=True)
    path = Path(SPEC_DIR) / f"{name or spec['node']}.json"
    path.write_text(json.dumps(spec, ensure_ascii=False))
    os.chmod(path, 0o600)
    return str(path)


def server_argv(python, mode, spec_path):
    """Lệnh chạy app_server.py (serve: dịch vụ của host, ship: gửi nhật ký của router)"""
    return [python, "-I", str(SERVER), mode, spec_path]


def ship_specs(model, syslog_ip, tails=None):
    """Spec gửi nhật ký của mọi router biên (chính và dự phòng): dòng tường lửa trong nhật ký kernel và tệp nhật ký dịch vụ định tuyến"""
    out = {}
    for s in (model or {}).get("sites", {}).values():
        names = [name for name, _view in ha.views(s)] + [c["name"] for c in l3core.cores_of(s)]
        for name in names:
            files = [list(t) for t in (tails or {}).get(name, ())]
            out[name] = {"node": name, "prefix": log_prefix(name), "syslog": syslog_ip, "tails": files}
    return out


def log_prefix(name):
    """Tiền tố dòng nhật ký kernel của tường lửa router name (LOG --log-prefix, tối đa 29 ký tự)"""
    return f"nlfw {name} "


def host_of(msg):
    """Tên máy gửi trong phần đầu RFC 3164 của dòng syslog (sau mốc thời gian) -> tên hoặc None"""
    m = _HEADER.match(msg or "")
    return m.group(1) if m else None


def read_syslog(node, limit=200, query=None, src=None, min_sev=None):
    """Đọc các dòng syslog mới nhất máy chủ Syslog đã lưu (mới nhất trước), lọc theo chữ, máy gửi (IP hoặc tên), mức độ"""
    path = Path(LOG_DIR) / f"{node}.jsonl"
    if not path.exists():
        return []
    rows = []
    q = (query or "").lower()
    for line in reversed(path.read_text(encoding="utf-8", errors="replace").splitlines()):
        try:
            r = json.loads(line)
        except ValueError:
            continue
        r["host"] = host_of(r.get("msg"))
        if q and q not in r.get("msg", "").lower() and q not in r.get("src", ""):
            continue
        if src and src not in (r.get("src"), r["host"]):
            continue
        if min_sev is not None and r.get("sev", 7) > min_sev:
            continue
        rows.append(r)
        if len(rows) >= limit:
            break
    return rows
