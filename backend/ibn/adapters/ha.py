import ipaddress

from . import router, vlans

OSPF_METRIC = 32
MAX_PRIORITY = 255
RUN_DIR = "/run/netlab-ha"
VRRP_PROTO, OSPF_PROTO = "112", "89"
NATIVE_VRID = 1
NO_KEEPALIVED = ("Máy ảo chưa cài keepalived nên chưa chạy VRRP (gateway ảo đặt cố định trên router chính): "
                 "sudo apt install -y keepalived bird2 rồi sudo systemctl restart netlab-agent")
NO_BIRD = ("Máy ảo chưa cài BIRD 2 nên chưa chạy OSPF (router dự phòng dùng tuyến tĩnh qua liên kết transit): "
           "sudo apt install -y keepalived bird2 rồi sudo systemctl restart netlab-agent")
OSPF_SOURCES = "(source = RTS_OSPF || source = RTS_OSPF_IA || source = RTS_OSPF_EXT1 || source = RTS_OSPF_EXT2)"
CONNTRACK_PORT = 3780
NO_CONNTRACKD = ("Máy ảo chưa cài conntrackd nên chưa đồng bộ phiên giữa hai router (phiên đang mở bị ngắt khi chuyển router): "
                 "sudo apt install -y conntrackd rồi sudo systemctl restart netlab-agent")


def supernet(nets):
    """Dải nhỏ nhất chứa mọi dải đã cho (nhận ra địa chỉ của site khác đi qua liên kết transit)"""
    items = [ipaddress.ip_network(n) for n in nets]
    out = items[0]
    while not all(n.subnet_of(out) for n in items):
        out = out.supernet()
    return str(out)


def vrid_of(vlan):
    """Số nhóm VRRP của một dải: LAN chính 1, VLAN V dùng chính số V (đưa về 2–255 nếu lớn hơn)"""
    if vlan is None:
        return NATIVE_VRID
    return vlan if 2 <= vlan <= 255 else (vlan - 2) % 254 + 2


def _port_vrid(net, used):
    """Số nhóm VRRP của vùng nối cổng riêng (như DMZ): theo byte thứ ba của dải, trùng thì lấy số trống kế tiếp"""
    v = vrid_of(int(ipaddress.ip_network(net).network_address.packed[2]) or 2)
    while v in used:
        v = v % 255 + 1 if v < 255 else 2
    return v


def ospf_cost(priority):
    """Cost OSPF của một nút theo ưu tiên VRRP: ưu tiên càng cao cost càng thấp, nên nút giữ gateway cũng là đường OSPF tốt nhất"""
    return MAX_PRIORITY - priority


def vrrp_zones(site):
    """Các dải có gateway ảo VRRP của site -> [{zone, label, vlan, net, vip, dev, backup_dev, backup_ip, backup_switch, vrid}]"""
    ha = site["ha"]
    zones = site.get("zones") or [{"zone": "lan", "label": "LAN", "net": site["lan"], "dev": site["lan_dev"]}]
    shared = ha.get("zone_devs") or {}
    out = []
    for z in zones:
        if z.get("routed"):
            continue
        if z.get("dev") == site["lan_dev"]:
            bdev, vlan, bsw = ha["lan_dev"], None, ha.get("switch")
        elif z.get("vlan") is not None:
            bdev, vlan, bsw = vlans.subif(ha["lan_dev"], z["vlan"]), z["vlan"], ha.get("switch")
        elif z.get("dev") in shared:
            bdev, vlan, bsw = shared[z["dev"]], None, z.get("switch")
        else:
            continue
        net = ipaddress.ip_network(z["net"])
        out.append({"zone": z["zone"], "label": z.get("label") or z["zone"], "vlan": vlan, "net": str(net),
                    "vip": str(net.network_address + ha["vip"]), "dev": z["dev"], "backup_dev": bdev,
                    "backup_ip": str(net.network_address + ha["host"]), "backup_switch": bsw,
                    "vrid": vrid_of(vlan) if z["dev"] not in shared else None})
    used = {z["vrid"] for z in out if z["vrid"] is not None}
    for z in out:
        if z["vrid"] is None:
            z["vrid"] = _port_vrid(z["net"], used)
            used.add(z["vrid"])
    return out


def master_view(site):
    """Site nhìn từ router chính: đường WAN của nó và liên kết transit dẫn tới các đường do router dự phòng giữ"""
    if not site.get("ha"):
        return site
    tr = site["ha"]["transit"]
    extra = {"sdwan": [(tr["dev"], ("remote", supernet(router.site_nets(site))))]}
    if any(w in router.DIA_WANS for w in router.own_wans(site, site["ha"]["backup"])):
        extra["internet"] = [(tr["dev"], "public")]
    for z in vrrp_zones(site):
        extra.setdefault(z["zone"], []).append((tr["dev"], z["net"]))
    for z in site.get("zones") or ():
        if z.get("routed"):
            extra.setdefault(z["zone"], []).append((tr["dev"], z["net"]))
    return {**site, "wans": router.own_wans(site, site["router"]), "extra_ends": extra, "transit": {"dev": tr["dev"]},
            "vrrp": [z["dev"] for z in vrrp_zones(site)], **({"ospf_lan": site["lan_dev"]} if site.get("l3") else {})}


def backup_view(site):
    """Site nhìn từ router dự phòng: các dải VRRP, đường WAN và VIP của nó, các vùng của router chính qua liên kết transit"""
    ha, tr = site["ha"], site["ha"]["transit"]
    zones = [{"zone": z["zone"], "label": z["label"], "dev": z["backup_dev"], "net": z["net"], "gw": z["backup_ip"],
              "vip": z["vip"], "switch": z["backup_switch"], **({"vlan": z["vlan"]} if z["vlan"] is not None else {})}
             for z in vrrp_zones(site)]
    vrrp = [z["dev"] for z in zones]
    zones += [{"zone": z["zone"], "label": z.get("label") or z["zone"], "dev": ha["lan_dev"], "net": z["net"], "gw": z["gw"],
               "vip": z.get("vip"), "switch": None, "vlan": z.get("vlan"), "routed": True}
              for z in site.get("zones") or () if z.get("routed")]
    extra = {"sdwan": [(tr["peer_dev"], ("remote", supernet(router.site_nets(site))))]}
    for z in site.get("zones") or ():
        extra.setdefault(z["zone"], []).append((tr["peer_dev"], z["net"]))
    native = next((z for z in zones if z["dev"] == ha["lan_dev"]), None)
    wans = router.own_wans(site, ha["backup"])
    return {"router": ha["backup"], "hub": site["hub"], "lan": site["lan"], "gw": native["gw"] if native else site["gw"],
            "vip": site.get("vip"), "lan_dev": ha["lan_dev"], "nets": router.site_nets(site),
            "wans": wans, "zones": zones, "vips": [dict(v) for v in site.get("vips") or ()],
            "extra_ends": extra, "urpf": 2, "vip_return": vip_return(site, zones[:len(vrrp)], wans),
            "transit": {"dev": tr["peer_dev"]}, "vrrp": vrrp, "label": site.get("label"),
            **({"ospf_lan": ha["lan_dev"]} if site.get("l3") else {})}


def vip_return(site, zones, wans):
    """Vùng có máy chủ VIP nối thẳng vào router dự phòng và đường Internet của router đó -> [{dev, net, src, wans}]"""
    targets = [ipaddress.ip_address(v["ip"]) for v in site.get("vips") or ()]
    dia = [v["dev"] for w, v in wans.items() if w in router.DIA_WANS]
    if not targets or not dia:
        return []
    return [{"dev": z["dev"], "net": z["net"], "src": z["gw"], "wans": dia} for z in zones
            if z["dev"] != site["ha"]["lan_dev"] and z.get("vlan") is None and any(t in ipaddress.ip_network(z["net"]) for t in targets)]


def with_port_vips(zones, switches, vip):
    """Gắn gateway ảo cho vùng nối cổng riêng mà router dự phòng cũng nối vào cùng switch (như DMZ)"""
    out = []
    for z in zones or ():
        if z.get("switch") in switches and not z.get("vip") and not z.get("routed") and z.get("vlan") is None:
            z = {**z, "vip": str(ipaddress.ip_network(z["net"]).network_address + vip)}
        out.append(z)
    return out


def with_vips(zones, lan_dev, lan, vip):
    """Gắn gateway ảo (số vip trong dải) cho các vùng trên cổng LAN và cổng con VLAN của nó -> (gateway ảo LAN, danh sách vùng mới)"""
    out = []
    for z in zones or ():
        dev = z.get("dev") or ""
        if dev == lan_dev or dev.startswith(f"{lan_dev}."):
            z = {**z, "vip": str(ipaddress.ip_network(z["net"]).network_address + vip)}
        out.append(z)
    return str(ipaddress.ip_network(lan, strict=False).network_address + vip), out


def views(site):
    """[(router, site nhìn từ router đó)] của một site: một router, hoặc router chính và router dự phòng"""
    if not site.get("ha"):
        return [(site["router"], site)]
    return [(site["router"], master_view(site)), (site["ha"]["backup"], backup_view(site))]


def router_view(model, name):
    """(mã site, site nhìn từ router name) cho router chính hoặc router dự phòng; (None, None) nếu không phải router biên"""
    for code, s in (model or {}).get("sites", {}).items():
        for r, view in views(s):
            if r == name:
                return code, view
    return None, None


def backup_subifs(dev, host, segments):
    """Lệnh tạo cổng con VLAN của router dự phòng: địa chỉ /32 (số host trong dải), gateway ảo /24 chỉ có khi nó giữ VRRP"""
    cmds = []
    for seg in segments:
        net = ipaddress.ip_network(seg["net"])
        sub = vlans.subif(dev, seg["vlan"])
        cmds += [["ip", "link", "add", "link", dev, "name", sub, "type", "vlan", "id", str(seg["vlan"])],
                 ["ip", "addr", "replace", f"{net.network_address + host}/32", "dev", sub],
                 ["ip", "link", "set", "dev", sub, "up"]]
    return cmds


def host_index(ip, lan):
    """Số thứ tự của địa chỉ ip trong dải lan (10.6.0.3 trong 10.6.0.0/24 -> 3)"""
    return int(ipaddress.ip_address(ip)) - int(ipaddress.ip_network(lan, strict=False).network_address)


def uplink_path(name):
    """Kịch bản keepalived kiểm tra đường từ cổng LAN của router name lên các switch lõi lớp 3"""
    return f"{RUN_DIR}/uplink-{name}.sh"


def uplink_script(site, name):
    """Kịch bản kiểm tra đường lên lõi của router chính bằng ping; None nếu site không có lõi lớp 3 hoặc name là router dự phòng"""
    cores = [c["ip"] for c in (site.get("l3") or {}).get("cores") or () if c.get("ip")]
    if not cores or not site.get("ha") or name != site["router"]:
        return None
    return "\n".join(["#!/bin/sh", "PATH=/usr/sbin:/usr/bin:/sbin:/bin"]
                     + [f"ping -n -q -c 1 -W 1 -I {site['lan_dev']} {ip} >/dev/null 2>&1 && exit 0" for ip in cores] + ["exit 1"]) + "\n"


def sh_command(path, *args):
    """Lệnh để keepalived chạy một kịch bản qua /bin/sh: chạy được cả khi thư mục chứa kịch bản (/run) gắn noexec"""
    return " ".join(["/bin/sh", path, *args])


def keepalived_conf(site, name, sync=False):
    """Cấu hình keepalived của một router trong cặp dự phòng: mỗi dải VRRP một instance, gom chung một sync group; sync: kịch bản đồng bộ phiên"""
    ha = site["ha"]
    master = name == site["router"]
    prio = ha["priority"] if master else ha["backup_priority"]
    zs = vrrp_zones(site)
    script = conntrackd_paths(name)["script"]
    notify = [f'  notify_{k} "{sh_command(script, v)}"' for k, v in (("master", "primary"), ("backup", "backup"), ("fault", "fault"))] if sync else []
    track = uplink_script(site, name) is not None
    lines = ["global_defs {", f"  router_id {name}", "  vrrp_garp_master_delay 1", "}"]
    if track:
        lines += ["vrrp_script uplink {", f'  script "{sh_command(uplink_path(name))}"', "  interval 2", "  timeout 3", "  fall 2",
                  "  rise 2", "}"]
    lines += ["vrrp_sync_group gateways {", "  group {"] + [f"    v{z['vrid']}" for z in zs] + ["  }"] + notify + ["}"]
    for z in zs:
        dev = z["dev"] if master else z["backup_dev"]
        plen = ipaddress.ip_network(z["net"]).prefixlen
        lines += [f"vrrp_instance v{z['vrid']} {{", f"  state {'MASTER' if master else 'BACKUP'}", f"  interface {dev}",
                  f"  virtual_router_id {z['vrid']}", f"  priority {prio}", "  advert_int 1",
                  "  virtual_ipaddress {", f"    {z['vip']}/{plen} dev {dev}", "  }"]
        if track and z["dev"] == site["lan_dev"]:
            lines += ["  track_script {", "    uplink", "  }"]
        lines.append("}")
    return "\n".join(lines) + "\n"


def _prefix_set(nets):
    """Tập dải dạng BIRD: [ 10.6.0.0/17+, ... ]"""
    return "[ " + ", ".join(f"{n}+" for n in nets) + " ]"


def ospf_parts(site, name, statics=False):
    """Phần OSPF trong cấu hình BIRD của một router trong cặp dự phòng -> {rid, master, direct, ospf}; statics: quảng bá cả tuyến static"""
    ha, tr = site["ha"], site["ha"]["transit"]
    master = name == site["router"]
    rid, dev = (tr["ip"], tr["dev"]) if master else (tr["peer_ip"], tr["peer_dev"])
    lan_dev = site["lan_dev"] if master else ha["lan_dev"]
    direct = [f"{lan_dev}*"] + ([z["dev"] for z in site.get("zones") or () if z.get("dev") and not z["dev"].startswith(lan_dev)]
                                if master else sorted((ha.get("zone_devs") or {}).values()))
    local = [supernet(router.site_nets(site))] + sorted({str(ipaddress.ip_interface(v["overlay_cidr"]).network)
                                                         for v in site["wans"].values() if v.get("overlay_cidr")})
    learned = '(source = RTS_INHERIT || (source = RTS_STATIC && proto != "wan_backup"))' if statics else "source = RTS_INHERIT"
    lan_if = ([f'    interface "{lan_dev}" {{ type broadcast; hello 1; dead 4; cost {ospf_cost(ha["priority"] if master else ha["backup_priority"])}; }};']
              if site.get("l3") else [])
    if master:
        export = (f"(source = RTS_DEVICE && net.len <= 24) || ({learned} && net ~ [ 10.0.0.0/8{{8,24}} ] "
                  f"&& !(net ~ {_prefix_set(local)}))")
    else:
        export = "source = RTS_DEVICE && net.len <= 24"
    return {"rid": rid, "master": master,
            "direct": "protocol direct { ipv4; check link yes; interface " + ", ".join(f'"{d}"' for d in direct) + "; }",
            "ospf": ["protocol ospf v2 backbone {", f"  ipv4 {{ import all; export where {export}; }};", "  area 0 {",
                     f'    interface "{dev}" {{ type ptp; hello 1; dead 4; }};', *lan_if, "  };", "}"]}


def bird_conf(site, name):
    """Cấu hình BIRD 2 (OSPF vùng 0 trên liên kết transit) của một router trong cặp dự phòng"""
    p = ospf_parts(site, name)
    return "\n".join([
        f"router id {p['rid']};",
        f'log "{RUN_DIR}/bird-{name}.log" all;',
        "protocol device { scan time 5; }",
        p["direct"],
        "protocol kernel {",
        f"  metric {OSPF_METRIC};",
        "  scan time 10;",
        *(["  learn;"] if p["master"] else []),
        f"  ipv4 {{ import {'all' if p['master'] else 'none'}; export where {OSPF_SOURCES}; }};",
        "}",
        *p["ospf"],
    ]) + "\n"


def conntrackd_paths(name):
    """Tệp cấu hình, socket điều khiển, khóa, sổ ghi của conntrackd và kịch bản đổi vai của router name"""
    base = f"{RUN_DIR}/conntrackd-{name}"
    return {"conf": f"{base}.conf", "sock": f"{base}.ctl", "lock": f"{base}.lock", "log": f"{base}.log",
            "script": f"{RUN_DIR}/ct-{name}.sh", "events": f"{RUN_DIR}/ct-{name}.events"}


def conntrackd_conf(site, name):
    """Cấu hình conntrackd (chế độ FTFW, gửi qua liên kết transit) để router dự phòng giữ sẵn bảng phiên của tường lửa router chính"""
    tr = site["ha"]["transit"]
    master = name == site["router"]
    me, peer, dev = (tr["ip"], tr["peer_ip"], tr["dev"]) if master else (tr["peer_ip"], tr["ip"], tr["peer_dev"])
    p = conntrackd_paths(name)
    return "\n".join([
        "Sync {", "  Mode FTFW {", "    ResendQueueSize 131072", "    PurgeTimeout 60", "    ACKWindowSize 300",
        "    DisableExternalCache Off", "  }", "  UDP {", f"    IPv4_address {me}", f"    IPv4_Destination_Address {peer}",
        f"    Port {CONNTRACK_PORT}", f"    Interface {dev}", "    SndSocketBuffer 1249280", "    RcvSocketBuffer 1249280",
        "    Checksum on", "  }", "}",
        "General {", "  HashSize 8192", "  HashLimit 65536", f"  LogFile {p['log']}", "  Syslog off", f"  LockFile {p['lock']}",
        "  UNIX {", f"    Path {p['sock']}", "    Backlog 20", "  }", "  NetlinkBufferSize 2097152",
        "  NetlinkBufferSizeMaxGrowth 8388608", "  Filter From Userspace {", "    Protocol Accept {", "      TCP", "      UDP",
        "      ICMP", "    }", "    Address Ignore {", "      IPv4_address 127.0.0.1", f"      IPv4_address {tr['net']}", "    }",
        "  }", "}",
    ]) + "\n"


def conntrackd_script(name):
    """Kịch bản keepalived gọi khi router đổi vai: lên chính thì nạp bảng phiên đã đồng bộ vào kernel, xuống dự phòng thì xin đồng bộ lại"""
    p = conntrackd_paths(name)
    ct = f"conntrackd -C {p['conf']}"
    return "\n".join([
        "#!/bin/sh", 'case "$1" in', f"  primary) {ct} -c; {ct} -f; {ct} -R; {ct} -B ;;", f"  backup) {ct} -n ;;",
        f"  fault) {ct} -t ;;", "esac", f"echo \"$(date +%s) $1\" >> {p['events']}", "exit 0",
    ]) + "\n"


def conntrackd_argv(name):
    """Lệnh chạy conntrackd chạy nổi với cấu hình riêng của router name"""
    return ["conntrackd", "-C", conntrackd_paths(name)["conf"]]


def conntrackd_stats_argv(name):
    """Lệnh hỏi conntrackd số phiên trong bảng của mình (internal) và bảng nhận từ router kia (external)"""
    return ["conntrackd", "-C", conntrackd_paths(name)["conf"], "-s"]


def parse_conntrackd_stats(text):
    """Kết quả conntrackd -s -> {"internal": số phiên, "external": số phiên}"""
    out, cache = {}, None
    for line in (text or "").splitlines():
        low = line.strip().lower()
        if low.startswith("cache "):
            cache = low.split()[1].rstrip(":")
        elif cache in ("internal", "external") and low.startswith("current active connections"):
            try:
                out[cache] = int(low.split()[-1])
            except ValueError:
                pass
    return out


def read_events(name, limit=20):
    """Các lần đổi vai gần nhất của router name -> [(thời điểm, vai)]"""
    try:
        lines = open(conntrackd_paths(name)["events"], encoding="utf-8").read().splitlines()
    except OSError:
        return []
    out = []
    for line in lines[-limit:]:
        t, _, role = line.partition(" ")
        if t.isdigit() and role:
            out.append((int(t), role))
    return out


def paths(name):
    """Tệp cấu hình, pid, sổ ghi, socket điều khiển của keepalived / BIRD trên router name"""
    base = f"{RUN_DIR}/%s-{name}"
    return {"keepalived": base % "keepalived", "bird": base % "bird"}


def keepalived_argv(name):
    """Lệnh chạy keepalived chỉ phần VRRP, chạy nổi (agent giữ tiến trình), pid riêng cho từng router"""
    base = paths(name)["keepalived"]
    return ["keepalived", "--dont-fork", "--vrrp", "--log-console", "--log-detail", "-f", f"{base}.conf",
            "-p", f"{base}.pid", "-r", f"{base}-vrrp.pid"]


def bird_argv(name):
    """Lệnh chạy BIRD 2 chạy nổi với cấu hình, socket điều khiển, pid riêng cho từng router"""
    base = paths(name)["bird"]
    return ["bird", "-f", "-c", f"{base}.conf", "-s", f"{base}.ctl", "-P", f"{base}.pid"]


def birdc_argv(name, *cmd):
    """Lệnh birdc hỏi BIRD của router name (vd. show ospf neighbors)"""
    return ["birdc", "-s", f"{paths(name)['bird']}.ctl", *cmd]


def static_vips(site):
    """Không có keepalived: gắn cố định gateway ảo lên router chính -> [argv]"""
    out = []
    for z in vrrp_zones(site):
        plen = ipaddress.ip_network(z["net"]).prefixlen
        out.append(["ip", "addr", "replace", f"{z['vip']}/{plen}", "dev", z["dev"]])
    return out


def static_routes(site):
    """Không có BIRD: router dự phòng tới các dải của router chính qua liên kết transit bằng tuyến tĩnh -> [argv]"""
    tr = site["ha"]["transit"]
    nets = list(dict.fromkeys(router.site_nets(site)))
    return [["ip", "route", "replace", n, "via", tr["ip"], "dev", tr["peer_dev"], "metric", str(OSPF_METRIC)] for n in nets]
