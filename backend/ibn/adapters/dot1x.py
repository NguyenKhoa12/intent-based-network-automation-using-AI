import json
import re

RUN_DIR = "/run/netlab-dot1x"
CTRL = f"{RUN_DIR}/hostapd"
APP = "org.netlab.dot1x"
COOKIE = "0x8021"
BLOCK_PRIORITY = 45001
PAE_PRIORITY = 45002
PAE_COOKIE = "0x8022"
EAPOL = "0x888e"
ROLES = ("trusted", "rogue")
NO_HOSTAPD = ("Máy ảo chưa cài hostapd / wpasupplicant nên chưa chạy 802.1X (cổng để mở như thường): "
              "sudo apt install -y hostapd wpasupplicant rồi sudo systemctl restart netlab-agent")
_STA = re.compile(r"^([0-9a-f]{2}(?::[0-9a-f]{2}){5})$", re.I)
_PAE_LINK = re.compile(r"^\d+:\s+(dxp\d+s)(?:@\S+)?:")
_PAE_PORT = re.compile(r"^dxp\d+[sh]$")


def hostapd_conf(port, ca, cert, key):
    """Cấu hình hostapd (driver wired, máy chủ EAP nội bộ, EAP-TLS) cho một cổng switch"""
    return "\n".join([
        f"interface={port}", "driver=wired", "logger_stdout=-1", "logger_stdout_level=1", f"ctrl_interface={CTRL}",
        "ieee8021x=1", "eapol_version=2", "eap_reauth_period=3600", "use_pae_group_addr=1", "eap_server=1",
        f"eap_user_file={RUN_DIR}/eap_users", f"ca_cert={ca}", f"server_cert={cert}", f"private_key={key}",
    ]) + "\n"


def eap_users():
    """Tệp người dùng EAP: mọi danh tính đều phải xác thực bằng chứng thư (EAP-TLS)"""
    return '* TLS\n'


def supplicant_conf(host, identity, ca, cert, key):
    """Cấu hình wpa_supplicant (driver wired) của một máy: xác thực EAP-TLS bằng chứng thư do CA nội bộ cấp"""
    return "\n".join([
        f"ctrl_interface={RUN_DIR}/wpa-{host}", "ap_scan=0", "network={", "  key_mgmt=IEEE8021X", "  eap=TLS",
        f'  identity="{identity}"', f'  ca_cert="{ca}"', f'  client_cert="{cert}"', f'  private_key="{key}"', "  eapol_flags=0", "}",
    ]) + "\n"


def hostapd_argv(port):
    """Lệnh chạy hostapd cho một cổng switch"""
    return ["hostapd", f"{RUN_DIR}/hostapd-{port}.conf"]


def supplicant_argv(host, iface):
    """Lệnh chạy wpa_supplicant (driver wired) trong namespace của máy"""
    return ["wpa_supplicant", "-D", "wired", "-i", iface, "-c", f"{RUN_DIR}/wpa-{host}.conf"]


def sta_argv(port):
    """Lệnh hỏi hostapd danh sách máy trên cổng và trạng thái xác thực"""
    return ["hostapd_cli", "-p", CTRL, "-i", port, "all_sta"]


def wpa_cli_argv(host, iface, action):
    """Lệnh điều khiển wpa_supplicant của máy (logoff / logon / status)"""
    return ["wpa_cli", "-p", f"{RUN_DIR}/wpa-{host}", "-i", iface, action]


def parse_sta(text):
    """Kết quả hostapd_cli all_sta -> {MAC: {authorized, identity, method}}"""
    out, cur = {}, None
    for line in (text or "").splitlines():
        line = line.strip()
        m = _STA.match(line)
        if m:
            cur = m.group(1).lower()
            out[cur] = {"authorized": False}
            continue
        if cur is None or "=" not in line:
            continue
        k, _, v = line.partition("=")
        if k == "flags":
            out[cur]["authorized"] = "[AUTHORIZED]" in v
        elif k == "dot1xAuthSessionUserName":
            out[cur]["identity"] = v
        elif k == "dot1xAuthSessionAuthenticMethod" or k == "dot1xAuthSessionMethod":
            out[cur]["method"] = v
    return out


def pae_names(i):
    """Cặp veth của cổng 802.1X thứ i: (đầu gắn vào switch, đầu hostapd nghe ngoài OVS)"""
    return f"dxp{i}s", f"dxp{i}h"


def pae_add(switch, i, opts=()):
    """Lệnh tạo cặp veth cho hostapd và gắn một đầu vào switch để nhận gói EAPOL; opts: tùy chọn cổng biên STP / RSTP"""
    a, b = pae_names(i)
    return [["ip", "link", "add", a, "type", "veth", "peer", "name", b], *pae_quiet(i), ["ip", "link", "set", a, "up"],
            ["ip", "link", "set", b, "up"],
            ["ovs-vsctl", "--may-exist", "add-port", switch, a] + (["--", "set", "Port", a, *opts] if opts else [])]


def pae_quiet(i):
    """Lệnh tắt IPv6 trên cặp veth của cổng 802.1X thứ i để nhân Linux không tự gửi gói dò router / dò trùng địa chỉ vào switch (-e: máy tắt hẳn IPv6 thì bỏ qua)"""
    return [["sysctl", "-q", "-e", "-w", f"net.ipv6.conf.{d}.disable_ipv6=1"] for d in pae_names(i)]


def pae_del(i):
    """Lệnh gỡ cặp veth của cổng 802.1X thứ i"""
    a, _ = pae_names(i)
    return [["ovs-vsctl", "--if-exists", "del-port", a], ["ip", "link", "del", a]]


def stale_pae(text):
    """Đầu veth gắn switch còn sót từ lần chạy trước trong kết quả 'ip -o link show'"""
    return [m.group(1) for m in (_PAE_LINK.match(l.strip()) for l in (text or "").splitlines()) if m]


def ofport_argv(name):
    """Lệnh đọc số cổng OpenFlow của một cổng OVS"""
    return ["ovs-vsctl", "get", "Interface", name, "ofport"]


def onos_pae(device, src, dst):
    """Lệnh REST chuyển gói EAPOL vào từ cổng src sang cổng dst (ưu tiên cao hơn flow chặn nên vẫn xác thực được khi cổng bị chặn)"""
    body = {"priority": PAE_PRIORITY, "isPermanent": True, "timeout": 0, "deviceId": device,
            "selector": {"criteria": [{"type": "IN_PORT", "port": str(src)}, {"type": "ETH_TYPE", "ethType": EAPOL}]},
            "treatment": {"instructions": [{"type": "OUTPUT", "port": str(dst)}]}}
    return ["onos", "POST", f"/flows/{device}?appId={APP}", json.dumps(body, separators=(",", ":"))]


def ovs_pae(switch, src, dst):
    """Lệnh chuyển gói EAPOL vào từ cổng src sang cổng dst trên switch OVS"""
    return ["ovs-ofctl", "add-flow", switch,
            f"cookie={PAE_COOKIE},priority={PAE_PRIORITY},in_port={src},dl_type={EAPOL},actions=output:{dst}"]


def ovs_pae_guard(switch, src):
    """Lệnh bỏ mọi gói không phải EAPOL vào từ veth của hostapd trên switch OVS (thấp hơn flow EAPOL) để gói của veth không lọt ra mạng"""
    return ["ovs-ofctl", "add-flow", switch, f"cookie={PAE_COOKIE},priority={BLOCK_PRIORITY},in_port={src},actions=drop"]


def onos_pae_guard(device, src):
    """Lệnh REST bỏ mọi gói không phải EAPOL vào từ veth của hostapd (thấp hơn flow EAPOL) để gói của veth không lọt ra mạng"""
    body = {"priority": BLOCK_PRIORITY, "isPermanent": True, "timeout": 0, "deviceId": device,
            "selector": {"criteria": [{"type": "IN_PORT", "port": str(src)}]}, "treatment": {"instructions": []}}
    return ["onos", "POST", f"/flows/{device}?appId={APP}", json.dumps(body, separators=(",", ":"))]


def onos_block(device, port):
    """Lệnh REST chặn mọi gói vào từ cổng chưa xác thực"""
    body = {"priority": BLOCK_PRIORITY, "isPermanent": True, "timeout": 0, "deviceId": device,
            "selector": {"criteria": [{"type": "IN_PORT", "port": str(port)}]}, "treatment": {"instructions": []}}
    return ["onos", "POST", f"/flows/{device}?appId={APP}", json.dumps(body, separators=(",", ":"))]


def onos_read(device):
    """Lệnh REST đọc flow của một thiết bị (lọc flow chặn 802.1X khi phân tích)"""
    return ["onos", "GET", f"/flows/{device}", ""]


def onos_unblock(device, flow_id):
    """Lệnh REST mở lại cổng (xóa flow chặn)"""
    return ["onos", "DELETE", f"/flows/{device}/{flow_id}", ""]


def onos_flow_ids(text, device, port):
    """Mã các flow chặn 802.1X của cổng port trên thiết bị device trong kết quả GET /flows/<thiết bị>"""
    out = []
    for f in (json.loads(text or "{}").get("flows") or []):
        crit = f.get("selector", {}).get("criteria", [])
        if f.get("appId") == APP and f.get("deviceId") == device and int(f.get("priority") or 0) == BLOCK_PRIORITY and any(
                c.get("type") == "IN_PORT" and str(c.get("port")) == str(port) for c in crit):
            out.append(f.get("id"))
    return out


def ovs_block(switch, port):
    """Lệnh chặn mọi gói vào từ cổng chưa xác thực trên switch OVS"""
    return ["ovs-ofctl", "add-flow", switch, f"cookie={COOKIE},priority={BLOCK_PRIORITY},in_port={port},actions=drop"]


def ovs_unblock(switch, port):
    """Lệnh mở lại cổng trên switch OVS"""
    return ["ovs-ofctl", "del-flows", switch, f"cookie={COOKIE}/-1,in_port={port}"]


def is_pae_port(name):
    """Cổng veth nối hostapd của 802.1X (phía switch hoặc phía hostapd): không phải cổng của thiết bị đầu cuối"""
    return bool(_PAE_PORT.match(name or ""))
