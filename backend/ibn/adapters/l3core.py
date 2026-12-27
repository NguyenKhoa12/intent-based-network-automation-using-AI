import ipaddress

from . import ha, vlans

SEG_VRID = 250
SEG_ANCHOR = "169.254.6.250/32"
SEG_ADVERT = "0.5"
VIP = 1
DEFAULT_METRIC = "100"
BACKUP_METRIC = 100
PRIORITY = (1, 254)
MAX_CORES = 2
NO_KEEPALIVED = ("Máy ảo chưa cài keepalived nên switch lõi lớp 3 chưa chạy VRRP (gateway ảo các VLAN đặt cố định trên switch lõi chính)")
NO_BIRD = ("Máy ảo chưa cài BIRD 2 nên switch lõi lớp 3 chưa chạy OSPF (router biên tới các VLAN trụ sở bằng tuyến tĩnh qua switch lõi chính)")


def check(node, value):
    """Khai báo nút định tuyến của switch lõi lớp 3 trong file topo l3core={'switch', 'edge', 'priority', 'host'} -> dict"""
    if not isinstance(value, dict):
        raise ValueError(f"{node}: l3core phải là dict {{'switch', 'edge', 'priority', 'host'}}")
    switch, edge, prio, host = value.get("switch"), value.get("edge"), value.get("priority"), value.get("host")
    if not isinstance(switch, str) or not switch or not isinstance(edge, str) or not edge:
        raise ValueError(f"{node}: l3core.switch (switch lõi) và l3core.edge (router biên có segments) là tên nút")
    if type(prio) is not int or not PRIORITY[0] <= prio <= PRIORITY[1]:
        raise ValueError(f"{node}: l3core.priority phải là số nguyên từ {PRIORITY[0]} đến {PRIORITY[1]}")
    if type(host) is not int or not 2 <= host <= 254 or host == VIP:
        raise ValueError(f"{node}: l3core.host (số thứ tự IP của SVI trong mỗi dải) phải từ 2 đến 254, khác {VIP}")
    return {"switch": switch, "edge": edge, "priority": prio, "host": host}


def link_cores(cores, routers, is_switch):
    """Gắn các nút định tuyến của switch lõi vào router biên; router nhận danh sách l3core theo ưu tiên giảm dần"""
    by_edge = {}
    for name, c in cores.items():
        r = routers.get(c["edge"])
        if r is None or not r.get("segments"):
            raise ValueError(f"{name}: l3core.edge {c['edge']} phải là router biên khai báo segments")
        if not is_switch(c["switch"]):
            raise ValueError(f"{name}: l3core.switch {c['switch']} không phải switch")
        by_edge.setdefault(c["edge"], []).append(name)
    for edge, names in by_edge.items():
        if len(names) > MAX_CORES:
            raise ValueError(f"{edge}: tối đa {MAX_CORES} switch lõi lớp 3")
        if len({cores[n]["priority"] for n in names}) != len(names) or len({cores[n]["host"] for n in names}) != len(names):
            raise ValueError(f"{edge}: các switch lõi lớp 3 phải khác priority và khác host")
        if len({cores[n]["switch"] for n in names}) != len(names):
            raise ValueError(f"{edge}: mỗi switch lõi chỉ có một nút định tuyến")
        routers[edge]["l3core"] = sorted(names, key=lambda n: -cores[n]["priority"])
        for n in names:
            cores[n]["site"] = routers[edge]["site"]


def routed_entries(lan, segments, vip=VIP):
    """VLAN dựng sẵn do switch lõi lớp 3 định tuyến, nhìn từ router biên: đi vào cổng LAN chính (khớp theo dải), gateway là gateway ảo của switch lõi"""
    out = []
    for s in segments:
        net = ipaddress.ip_network(s["net"])
        out.append({"dev": lan["dev"], "ip": f"{net.network_address + vip}/{net.prefixlen}", "switch": None, "zone": s["zone"],
                    "label": s["name"], "vlan": s["vlan"], "routed": True})
    return out


def site_part(cores, roles, net):
    """Phần switch lõi lớp 3 của một site trong mô hình: các nút định tuyến (cổng lên, IP, số SVI, ưu tiên) và VLAN chúng định tuyến"""
    out = []
    for name in cores:
        info, node = roles["cores"][name], net.get(name)
        intf = node.defaultIntf()
        if intf is None or not node.IP():
            raise ValueError(f"Nút định tuyến {name} của switch lõi phải nối switch {info['switch']} và có IP")
        out.append({"name": name, "switch": info["switch"], "dev": intf.name, "ip": node.IP(), "host": info["host"],
                    "priority": info["priority"]})
    return out


def svis(core, segments, vip=VIP):
    """SVI của một switch lõi lớp 3: mỗi VLAN dựng sẵn một cổng con mang IP riêng, gateway ảo VRRP chung -> [{zone, label, vlan, net, dev, gw, ip, vip, switch}]"""
    out = []
    for s in segments:
        net = ipaddress.ip_network(s["net"])
        out.append({"zone": s["zone"], "label": s.get("name") or s.get("label"), "vlan": s["vlan"], "net": str(net),
                    "dev": vlans.subif(core["dev"], s["vlan"]), "gw": str(net.network_address + core["host"]),
                    "ip": f"{net.network_address + core['host']}/{net.prefixlen}", "vip": str(net.network_address + vip),
                    "switch": core["switch"]})
    return out


def svi_commands(dev, host, segments):
    """Lệnh tạo (hoặc đặt lại) SVI của switch lõi lớp 3 trên cổng lên dev, chạy được nhiều lần"""
    cmds = []
    for s in segments:
        net = ipaddress.ip_network(s["net"])
        sub = vlans.subif(dev, s["vlan"])
        cmds += [["ip", "link", "add", "link", dev, "name", sub, "type", "vlan", "id", str(s["vlan"])],
                 ["ip", "addr", "replace", f"{net.network_address + host}/{net.prefixlen}", "dev", sub],
                 ["ip", "link", "set", "dev", sub, "up"]]
    return cmds


def cores_of(site):
    """Các nút định tuyến switch lõi lớp 3 của site (ưu tiên giảm dần); [] nếu site không có"""
    return list((site.get("l3") or {}).get("cores") or ())


def core_of(site, name):
    """Nút định tuyến switch lõi name của site; None nếu không có"""
    return next((c for c in cores_of(site) if c["name"] == name), None)


def find(model, name):
    """(mã site, site, nút định tuyến) của switch lõi lớp 3 name trong mô hình; (None, None, None) nếu không có"""
    for code, s in sorted(((model or {}).get("sites") or {}).items()):
        c = core_of(s, name)
        if c:
            return code, s, c
    return None, None, None


def is_master(site, name):
    """Switch lõi name có ưu tiên VRRP cao nhất của site không"""
    cores = cores_of(site)
    return bool(cores) and cores[0]["name"] == name


def base_commands(site, core):
    """Lệnh nền của nút định tuyến switch lõi: chuyển tiếp IP, trả lời ARP đúng cổng, uRPF chặt, tuyến mặc định qua router biên"""
    l3 = site["l3"]
    cmds = [["sysctl", "-qw", "net.ipv4.ip_forward=1"], ["sysctl", "-qw", "net.ipv4.conf.all.arp_ignore=1"],
            ["sysctl", "-qw", "net.ipv4.conf.all.rp_filter=0"], ["sysctl", "-qw", f"net.ipv4.conf.{core['dev']}.rp_filter=0"]]
    cmds += [["sysctl", "-qw", f"net.ipv4.conf.{z['dev'].replace('.', '/')}.rp_filter=1"] for z in svis(core, l3["segments"], l3["vip"])]
    cmds.append(["ip", "route", "replace", "default", "via", l3["edge_gw"], "dev", core["dev"], "metric", DEFAULT_METRIC])
    return cmds


def firewall_view(site, core):
    """Site nhìn từ switch lõi lớp 3 cho tường lửa vùng: mỗi SVI là một vùng, cổng lên router biên cho qua (tường lửa biên lo lưu lượng ra chi nhánh, Internet, DMZ)"""
    l3 = site["l3"]
    zones = [{"zone": z["zone"], "label": z["label"], "dev": z["dev"], "net": z["net"], "gw": z["gw"], "vip": z["vip"],
              "switch": z["switch"], "vlan": z["vlan"]} for z in svis(core, l3["segments"], l3["vip"])]
    return {"router": core["name"], "hub": site["hub"], "lan": site["lan"], "gw": core["ip"], "lan_dev": core["dev"],
            "nets": [z["net"] for z in zones], "wans": {}, "zones": zones, "vips": [], "uplink": core["dev"],
            "label": site.get("label")}


def keepalived_conf(site, name):
    """Cấu hình keepalived của một switch lõi lớp 3: mỗi VLAN một instance VRRP trên SVI, gom một sync group để mọi gateway ảo cùng chuyển sang switch lõi còn lại"""
    l3 = site["l3"]
    core = core_of(site, name)
    master = is_master(site, name)
    zs = svis(core, l3["segments"], l3["vip"])
    lines = ["global_defs {", f"  router_id {name}", "  vrrp_garp_master_delay 1", "}",
             "vrrp_sync_group svis {", "  group {"] + [f"    v{ha.vrid_of(z['vlan'])}" for z in zs] + ["  }", "}"]
    for z in zs:
        vrid = ha.vrid_of(z["vlan"])
        plen = ipaddress.ip_network(z["net"]).prefixlen
        lines += [f"vrrp_instance v{vrid} {{", f"  state {'MASTER' if master else 'BACKUP'}", f"  interface {z['dev']}",
                  f"  virtual_router_id {vrid}", f"  priority {core['priority']}", "  advert_int 1",
                  "  virtual_ipaddress {", f"    {z['vip']}/{plen} dev {z['dev']}", "  }", "}"]
    return "\n".join(lines) + "\n"


def seg_name(name):
    """Tên tiến trình keepalived riêng của phân đoạn intent trên switch lõi name (tách khỏi keepalived của các VLAN dựng sẵn)"""
    return f"seg-{name}"


def seg_ip(core, net):
    """IP riêng của switch lõi trong dải LAN do intent tạo (cùng số thứ tự với SVI của các VLAN dựng sẵn): 10.6.150.0/24 -> 10.6.150.2/24"""
    net = ipaddress.ip_network(net)
    return f"{net.network_address + core['host']}/{net.prefixlen}"


def seg_gateway(site, ip):
    """Gateway ảo của VLAN dựng sẵn chứa địa chỉ ip (VLAN do switch lõi định tuyến); None nếu ip không thuộc VLAN nào như vậy"""
    l3, addr = site["l3"], ipaddress.ip_address(ip)
    net = next((n for n in (ipaddress.ip_network(s["net"]) for s in l3["segments"]) if addr in n), None)
    return str(net.network_address + l3["vip"]) if net else None


def follow_path(name):
    """Kịch bản để gateway ảo của intent trên switch lõi name đi theo gateway ảo của các VLAN dựng sẵn"""
    return f"{ha.RUN_DIR}/follow-{name}.sh"


def follow_script(site, name):
    """Kịch bản kiểm tra switch lõi chính đang giữ gateway ảo của các VLAN dựng sẵn; None với lõi dự phòng"""
    if len(cores_of(site)) < 2 or not is_master(site, name):
        return None
    z = svis(core_of(site, name), site["l3"]["segments"], site["l3"]["vip"])[0]
    return "\n".join(["#!/bin/sh", "PATH=/usr/sbin:/usr/bin:/sbin:/bin", f"ip -4 -o addr show dev {z['dev']} | grep -q ' {z['vip']}/'"]) + "\n"


def restore_path(name):
    """Kịch bản đặt lại tuyến tới từng máy của các VLAN do intent tạo trên switch lõi name"""
    return f"{ha.RUN_DIR}/restore-{name}.sh"


def restore_script(cmds):
    """Kịch bản keepalived chạy sau mỗi lần đổi vai để đặt lại tuyến và địa chỉ trả lời ARP (cmds)"""
    return "\n".join(["#!/bin/sh", "PATH=/usr/sbin:/usr/bin:/sbin:/bin", *(" ".join(argv) for argv in cmds), "exit 0"]) + "\n"


def seg_keepalived_conf(site, name, vips):
    """Cấu hình keepalived thứ hai của switch lõi, chỉ giữ gateway ảo của LAN / VLAN do intent tạo"""
    core, cores = core_of(site, name), cores_of(site)
    lines, track = ["global_defs {", f"  router_id {seg_name(name)}", "  vrrp_version 3", "  vrrp_garp_master_delay 1", "}"], []
    if follow_script(site, name) is not None:
        lines += ["vrrp_script follow {", f'  script "{ha.sh_command(follow_path(name))}"', "  interval 1", "  timeout 2", "  fall 2",
                  "  rise 1", f"  weight -{cores[0]['priority'] - cores[1]['priority'] + 1}", "}"]
        track = ["  track_script {", "    follow", "  }"]
    lines += ["vrrp_instance ibn {", f"  state {'MASTER' if is_master(site, name) else 'BACKUP'}", f"  interface {core['dev']}",
              f"  virtual_router_id {SEG_VRID}", f"  priority {core['priority']}", f"  advert_int {SEG_ADVERT}",
              *(f'  notify_{role} "{ha.sh_command(restore_path(name))}"' for role in ("master", "backup", "fault")),
              "  virtual_ipaddress {", f"    {SEG_ANCHOR} dev lo scope host", "  }", "  virtual_ipaddress_excluded {"]
    return "\n".join(lines + [f"    {ip} dev {dev}" for ip, dev in vips] + ["  }", *track, "}"]) + "\n"


def static_vips(site):
    """Không có keepalived (hoặc chỉ một switch lõi): gắn cố định gateway ảo các VLAN lên switch lõi chính -> (tên, [argv])"""
    l3 = site["l3"]
    core = cores_of(site)[0]
    cmds = []
    for z in svis(core, l3["segments"], l3["vip"]):
        plen = ipaddress.ip_network(z["net"]).prefixlen
        cmds.append(["ip", "addr", "replace", f"{z['vip']}/{plen}", "dev", z["dev"]])
    return core["name"], cmds


def bird_conf(site, name):
    """Cấu hình BIRD 2 của switch lõi lớp 3: OSPF vùng 0 với router biên, quảng bá các dải VLAN và học tuyến chi nhánh"""
    core = core_of(site, name)
    cost = ha.ospf_cost(core["priority"])
    uplink = ha.ospf_cost(cores_of(site)[0]["priority"])
    return "\n".join([
        f"router id {core['ip']};",
        f'log "{ha.RUN_DIR}/bird-{name}.log" {{ info, remote, warning, error, auth, fatal, bug }};',
        "protocol device { scan time 5; }",
        "protocol kernel {",
        f"  metric {ha.OSPF_METRIC};",
        "  scan time 10;",
        f"  ipv4 {{ import none; export where {ha.OSPF_SOURCES}; }};",
        "}",
        "protocol ospf v2 backbone {",
        "  ipv4 { import all; export none; };",
        "  area 0 {",
        f'    interface "{core["dev"]}" {{ type broadcast; hello 1; dead 4; cost {uplink}; }};',
        f'    interface "{core["dev"]}.*" {{ stub yes; cost {cost}; }};',
        "  };",
        "}",
    ]) + "\n"


def edge_static_routes(site, lan_dev, backup=False):
    """Không có BIRD: router biên tới các VLAN trụ sở qua switch lõi chính bằng tuyến tĩnh; backup: router dự phòng, metric cao hơn tuyến qua transit -> [argv]"""
    cores = cores_of(site)
    if not cores:
        return []
    metric = ha.OSPF_METRIC + (BACKUP_METRIC if backup else 0)
    return [["ip", "route", "replace", s["net"], "via", cores[0]["ip"], "dev", lan_dev, "metric", str(metric)]
            for s in site["l3"]["segments"]]


def seg_static_route(site, net, lan_dev):
    """Tuyến tĩnh dự phòng từ router biên tới dải LAN của intent qua switch lõi chính, metric cao hơn OSPF (dùng khi OSPF chưa mang tuyến tới)"""
    return ["ip", "route", "replace", net, "via", cores_of(site)[0]["ip"], "dev", lan_dev, "metric", str(ha.OSPF_METRIC + BACKUP_METRIC)]


def relay_conf(site, core, server_ip, segs=()):
    """Dòng cấu hình dnsmasq để switch lõi lớp 3 chuyển yêu cầu DHCP tới máy chủ; segs: các LAN do intent tạo"""
    zs = [(z["dev"], z["gw"]) for z in svis(core, site["l3"]["segments"], site["l3"]["vip"])]
    zs += [(vlans.subif(core["dev"], g["vlan"]), seg_ip(core, g["net"]).split("/")[0]) for g in segs]
    return (["port=0"] + [f"interface={dev}" for dev, _ in zs] + [f"dhcp-relay={ip},{server_ip}" for _, ip in zs]
            + ["log-dhcp"])


def node_info(site, core):
    """Thông tin hiển thị của nút định tuyến switch lõi cho trạng thái mạng: switch lõi, router biên, SVI"""
    l3 = site["l3"]
    return {"l3core": core["switch"], "l3edge": site["router"], "l3master": is_master(site, core["name"]),
            "zones": [dict(z) for z in svis(core, l3["segments"], l3["vip"])]}
