import json
import os
import re
import secrets
import subprocess
from pathlib import Path

PKI_DIR = "/var/lib/netlab-agent/pki"
CA_SUBJECT = "/O=NetLab/OU=PKI/CN=NetLab Enterprise Root CA"
DAYS_CA, DAYS_LEAF = 3650, 825
CURVE = "prime256v1"
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$")
NO_OPENSSL = "Máy ảo chưa có openssl nên chưa cấp chứng thư: sudo apt install -y openssl rồi sudo systemctl restart netlab-agent"
CNF = """[req]
distinguished_name = dn
prompt = no
[dn]
CN = netlab
[ca]
basicConstraints = critical, CA:TRUE, pathlen:0
keyUsage = critical, keyCertSign, cRLSign
subjectKeyIdentifier = hash
[leaf]
basicConstraints = critical, CA:FALSE
keyUsage = critical, digitalSignature, keyEncipherment
extendedKeyUsage = serverAuth, clientAuth
subjectKeyIdentifier = hash
authorityKeyIdentifier = keyid
subjectAltName = @alt
[alt]
"""


def _run(argv, run=subprocess.run):
    """Chạy một lệnh openssl, lỗi thì báo kèm thông báo của openssl"""
    p = run(argv, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"{' '.join(argv[:3])}: {(p.stderr or p.stdout or '').strip()[:300] or 'mã lỗi ' + str(p.returncode)}")
    return p.stdout


def paths(name, base=PKI_DIR):
    """Tệp khóa, chứng thư của một thiết bị (hoặc của CA khi name là "ca")"""
    b = Path(base)
    return {"key": str(b / f"{name}.key"), "cert": str(b / f"{name}.pem"), "cnf": str(b / f"{name}.cnf")}


def alt_lines(dns=(), ips=()):
    """Dòng subjectAltName của chứng thư: DNS.n = tên, IP.n = địa chỉ"""
    out = [f"DNS.{i} = {d}" for i, d in enumerate(dict.fromkeys(dns), 1)]
    return out + [f"IP.{i} = {a}" for i, a in enumerate(dict.fromkeys(ips), 1)]


def ensure_ca(base=PKI_DIR, run=subprocess.run):
    """Tạo CA nội bộ (khóa EC P-256, tự ký 10 năm) nếu chưa có -> đường dẫn chứng thư CA"""
    p = paths("ca", base)
    if os.path.exists(p["key"]) and os.path.exists(p["cert"]):
        return p["cert"]
    os.makedirs(base, mode=0o700, exist_ok=True)
    Path(p["cnf"]).write_text(CNF + "DNS.1 = ca.netlab\n")
    _run(["openssl", "ecparam", "-name", CURVE, "-genkey", "-noout", "-out", p["key"]], run)
    os.chmod(p["key"], 0o600)
    _run(["openssl", "req", "-new", "-x509", "-key", p["key"], "-sha256", "-days", str(DAYS_CA), "-subj", CA_SUBJECT,
          "-config", p["cnf"], "-extensions", "ca", "-out", p["cert"]], run)
    return p["cert"]


def issue(name, role, dns=(), ips=(), base=PKI_DIR, run=subprocess.run):
    """Cấp (hoặc dùng lại nếu SAN không đổi) chứng thư cho thiết bị name do CA nội bộ ký -> đường dẫn khóa, chứng thư"""
    if not NAME_RE.match(str(name)) or name == "ca":
        raise ValueError(f"Tên thiết bị không hợp lệ cho chứng thư: {name}")
    ca = paths("ca", base)
    p = paths(name, base)
    alt = "\n".join(alt_lines(dns or [f"{name}.netlab"], ips)) + "\n"
    if (os.path.exists(p["cert"]) and os.path.exists(p["key"]) and os.path.exists(p["cnf"]) and Path(p["cnf"]).read_text() == CNF + alt
            and verify(p["cert"], base, run)[0]):
        return p
    Path(p["cnf"]).write_text(CNF + alt)
    csr = str(Path(base) / f"{name}.csr")
    _run(["openssl", "ecparam", "-name", CURVE, "-genkey", "-noout", "-out", p["key"]], run)
    os.chmod(p["key"], 0o600)
    subject = f"/O=NetLab/OU={re.sub(r'[^A-Za-z0-9 _.-]', '', role) or 'device'}/CN={name}"
    _run(["openssl", "req", "-new", "-key", p["key"], "-subj", subject, "-config", p["cnf"], "-out", csr], run)
    _run(["openssl", "x509", "-req", "-in", csr, "-CA", ca["cert"], "-CAkey", ca["key"], "-set_serial",
          "0x" + secrets.token_hex(8), "-days", str(DAYS_LEAF), "-sha256", "-extfile", p["cnf"], "-extensions", "leaf",
          "-out", p["cert"]], run)
    os.remove(csr)
    return p


def self_signed(name, base=PKI_DIR, run=subprocess.run):
    """Chứng thư tự ký (không do CA nội bộ cấp) của một thiết bị lạ, dùng để thử chặn 802.1X -> đường dẫn khóa, chứng thư"""
    p = paths(f"rogue-{name}", base)
    if os.path.exists(p["cert"]) and os.path.exists(p["key"]):
        return p
    os.makedirs(base, mode=0o700, exist_ok=True)
    Path(p["cnf"]).write_text(CNF + f"DNS.1 = {name}.unknown\n")
    _run(["openssl", "ecparam", "-name", CURVE, "-genkey", "-noout", "-out", p["key"]], run)
    os.chmod(p["key"], 0o600)
    _run(["openssl", "req", "-new", "-x509", "-key", p["key"], "-sha256", "-days", str(DAYS_LEAF), "-subj", f"/O=Unknown/CN={name}",
          "-config", p["cnf"], "-extensions", "leaf", "-out", p["cert"]], run)
    return p


def describe(cert, run=subprocess.run):
    """Thông tin chứng thư: chủ thể, số sê-ri, hạn dùng, vân tay SHA-256"""
    text = _run(["openssl", "x509", "-in", cert, "-noout", "-subject", "-serial", "-enddate", "-fingerprint", "-sha256",
                 "-nameopt", "RFC2253"], run)
    out = {}
    for line in text.splitlines():
        key, _, value = line.partition("=")
        key = key.strip().lower()
        if key == "subject":
            out["subject"] = value.strip()
            cn = re.search(r"CN=([^,]+)", value)
            out["cn"] = cn.group(1) if cn else None
        elif key == "serial":
            out["serial"] = value.strip().upper()
        elif key == "notafter":
            out["not_after"] = value.strip()
        elif "fingerprint" in key:
            out["fingerprint"] = value.strip()
    return out


def verify(cert, base=PKI_DIR, run=subprocess.run):
    """Chứng thư có do CA nội bộ ký và còn hạn không -> (đạt, thông báo của openssl)"""
    ca = paths("ca", base)["cert"]
    p = run(["openssl", "verify", "-CAfile", ca, cert], capture_output=True, text=True)
    text = (p.stdout or p.stderr or "").strip()
    return p.returncode == 0 and text.endswith("OK"), text[-300:]


def revoked_path(base=PKI_DIR):
    """Tệp danh sách số sê-ri đã thu hồi (giữ qua các lần dựng mạng)"""
    return str(Path(base) / "revoked.json")


def load_revoked(base=PKI_DIR):
    """Danh sách thu hồi {sê-ri: {name, time}}"""
    try:
        data = json.loads(Path(revoked_path(base)).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_revoked(data, base=PKI_DIR):
    """Ghi danh sách thu hồi"""
    os.makedirs(base, mode=0o700, exist_ok=True)
    Path(revoked_path(base)).write_text(json.dumps(data, ensure_ascii=False, indent=1))
