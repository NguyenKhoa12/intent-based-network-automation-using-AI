import os
import re

from . import ha, l3core, router, services

FALLBACK_METRIC = "1000"
KERNEL_METRIC = ha.OSPF_METRIC
BFD_RX_MS, BFD_MULT = 300, 3
WAN_PREF = {"mpls": 230, "internet": 220, "lte": 210}
TRANSIT_PREF, BACKUP_PREF = 205, 100
SITE_AS, ISP_AS = 65000, 64500
PROVIDER_AS = {"inet": 64510, "lte": 64520, "mpls": 64530}
LOCAL_PREF = {"internet": 200, "lte": 150, "mpls": 100}
BGP_TIMERS = ("hold time 9;", "keepalive time 3;", "connect retry time 5;")
LOG_CLASSES = "{ info, remote, warning, error, auth, fatal, bug }"
TRANSIT_PROTO = "wan_backup"
STEER_PREFIX = "steer_"
STEER_BFD = os.environ.get("NETLAB_STEER_BFD", "1") != "0"
PUBLIC_BLOCK = "203.0.113.0/24"
NO_BIRD = ("Máy ảo chưa cài BIRD 2 nên chưa chạy BFD / eBGP (định tuyến dùng tuyến tĩnh như cũ): "
           "sudo apt install -y bird2 rồi sudo systemctl restart netlab-agent")
_DIGITS = re.compile(r"(\d+)")
_PROTO_ROW = re.compile(r"^(\S+)\s+(\S+)\s+(\S+)\s+(up|down|start|stop)\s+(\d{4}-\d{2}-\d{2}\s+\S+|\S+)\s*(.*)$")
_BFD_ROW = re.compile(r"^(\d+\.\d+\.\d+\.\d+)\s+(\S+)\s+(Up|Down|Init|AdminDown)\s+(\S+(?:\s\S+)?)\s+([\d.]+)\s+([\d.]+)")


def site_as(site, index=0):
    """Số AS riêng của một site: 65000 + số trong tên router (r6 -> 65006), tên không có số thì 65100 + thứ tự"""
    m = _DIGITS.search(site["router"])
    return SITE_AS + int(m.group(1)) if m else SITE_AS + 100 + index


def provider_as(name, index=0):
    """Số AS của nhà mạng (inet 64510, lte 64520, mpls 64530, nhà mạng khác 64600 + thứ tự)"""
    return PROVIDER_AS.get(name, 64600 + index)


def _q(names):
    """Danh sách tên cổng / mẫu tên cổng trong ngoặc kép, cách nhau dấu phẩy (cú pháp BIRD)"""
    return ", ".join(f'"{n}"' for n in names)


def _set(nets):
    """Tập dải BIRD: [ a, b ]"""
    return "[ " + ", ".join(nets) + " ]"


def head(rid, name):
    """Phần đầu cấu hình BIRD: router id, tệp nhật ký, giao thức device"""
    return [f"router id {rid};", f'log "{ha.RUN_DIR}/bird-{name}.log" {LOG_CLASSES};', "protocol device { scan time 5; }"]


def bfd_block(patterns):
    """Giao thức BFD trên các cổng theo mẫu tên: gửi / nhận mỗi BFD_RX_MS ms, mất BFD_MULT gói liên tiếp thì báo hỏng"""
    return ["protocol bfd {",
            f"  interface {_q(patterns)} {{ min rx interval {BFD_RX_MS} ms; min tx interval {BFD_RX_MS} ms; multiplier {BFD_MULT}; }};",
            "}"]


def _site_index(model, code):
    """Thứ tự của site trong mô hình (dùng khi tên router không có số)"""
    return sorted(model["sites"]).index(code)


def overlay_routes(model, code, name):
    """{loại WAN: [(dải đích, IP overlay của site kia)]} các tuyến qua đường hầm GRE của router name tới mọi site khác"""
    me = model["sites"][code]
    out = {}
    for other_code, other in sorted(model["sites"].items()):
        if other_code == code:
            continue
        for w in router.common_wans(me, other):
            if router.owner(me, w) == name and router.tunneled(me, other, w):
                out[w] = out.get(w, []) + [(d, other["wans"][w]["overlay"]) for d in router.site_nets(other)]
    return out


def transit_routes(model, code, name):
    """Tuyến của router chính sang router dự phòng (qua liên kết transit) tới các site mà chỉ router dự phòng có đường WAN chung"""
    me = model["sites"][code]
    if not me.get("ha") or name != me["router"]:
        return []
    peer, out = me["ha"]["transit"]["peer_ip"], []
    for other_code, other in sorted(model["sites"].items()):
        if other_code != code and any(router.owner(me, w) != name for w in router.common_wans(me, other)):
            out += [(d, peer) for d in router.site_nets(other)]
    return out


def statics(model, code, name):
    """Các giao thức static của router, mỗi loại WAN một giao thức theo dõi bằng BFD, ưu tiên MPLS > Internet > LTE"""
    site = model["sites"][code]
    backup = bool(site.get("ha")) and name != site["router"]
    lines = []
    for w, routes in sorted(overlay_routes(model, code, name).items(), key=lambda kv: router.PREFERENCE.index(kv[0])):
        lines += [f"protocol static wan_{w} {{", f"  ipv4 {{ preference {BACKUP_PREF if backup else WAN_PREF[w]}; }};"]
        lines += [f"  route {d} via {via} bfd on;" for d, via in routes]
        lines.append("}")
    extra = transit_routes(model, code, name)
    if extra:
        lines += [f"protocol static {TRANSIT_PROTO} {{", f"  ipv4 {{ preference {TRANSIT_PREF}; }};"]
        lines += [f"  route {d} via {via};" for d, via in extra]
        lines.append("}")
    return lines


def steer_tables(model, code, name):
    """{bảng chọn đường của intent SD-WAN: [(dải đích, [(bước kế tiếp, trọng số, có theo dõi BFD)])]} do BIRD giữ trên router chính name"""
    me = model["sites"][code]
    if not STEER_BFD or name != me["router"]:
        return {}
    out = {}
    for group in [[w] for w in router.PREFERENCE] + router.combos():
        rows, watched = [], False
        for other_code, other in sorted(model["sites"].items()):
            wans = [w for w in router.common_wans(me, other) if w in group] if other_code != code else []
            if not wans:
                continue
            hops = [(router.hop(me, other, w)[0], router._weight(me, other, w), router.owner(me, w) == name and router.tunneled(me, other, w))
                    for w in wans]
            watched = watched or any(live for _, _, live in hops)
            rows += [(d, hops) for d in router.site_nets(other)]
        if watched:
            out[router.table_of(router.path_value(group))] = rows
    return out


def steer_conf(model, code, name):
    """Phần cấu hình BIRD giữ các bảng chọn đường: đường hầm mất BFD thì tuyến tự rút khỏi bảng, gói đi tiếp bảng định tuyến chính"""
    lines = []
    for table, rows in sorted(steer_tables(model, code, name).items()):
        t = f"{STEER_PREFIX}{table}"
        lines += [f"ipv4 table {t};", f"protocol static {t}_routes {{", f"  ipv4 {{ table {t}; }};"]
        for dst, hops in rows:
            vias = (f"via {via}" + (f" weight {weight}" if len(hops) > 1 else "") + (" bfd on" if live else "") for via, weight, live in hops)
            lines.append(f"  route {dst} {' '.join(vias)};")
        lines += ["}", f"protocol kernel {t}_kernel {{", f"  kernel table {table};", f"  metric {KERNEL_METRIC};", "  scan time 10;",
                  f"  ipv4 {{ table {t}; import none; export all; }};", "}"]
    return lines


def ce_sessions(model, code, name):
    """[(loại WAN, nhà mạng, IP của router, IP nhà mạng)] các phiên eBGP của router name với router nhà mạng (PE)"""
    site, providers = model["sites"][code], model.get("providers") or {}
    out = []
    for w in router.PREFERENCE:
        v = site["wans"].get(w)
        if v and router.owner(site, w) == name and v.get("nh") and v.get("switch") in providers:
            out.append((w, v["switch"], v["ip"], v["nh"]))
    return out


def ce_bgp(model, code, name):
    """Phiên eBGP của router biên với từng nhà mạng: chỉ nhận IP WAN của site khác (/32) và tuyến mặc định (đặt local-pref theo loại WAN), không quảng bá gì"""
    providers = model.get("providers") or {}
    asn, names = site_as(model["sites"][code], _site_index(model, code)), sorted(providers)
    lines = []
    for w, pname, ip, nh in ce_sessions(model, code, name):
        p = providers[pname]
        accept = (["0.0.0.0/0"] if p.get("uplink") else []) + [f"{b}{{32,32}}" for b in p.get("blocks") or ()]
        lines += [f"protocol bgp pe_{w} {{", f'  description "eBGP {w} ({pname})";', f"  local {ip} as {asn};",
                  f"  neighbor {nh} as {provider_as(pname, names.index(pname))};", *(f"  {t}" for t in BGP_TIMERS), "  bfd on;",
                  f"  ipv4 {{ import filter {{ if net ~ {_set(accept)} then {{ bgp_local_pref = {LOCAL_PREF.get(w, 100)}; accept; }} reject; }}; "
                  "export none; };", "}"]
    return lines


def ce_conf(model, code, name, steer=True):
    """Cấu hình BIRD 2 của một router biên: BFD, tuyến overlay, eBGP với nhà mạng, OSPF nếu thuộc cặp dự phòng; steer: giữ bảng chọn đường của intent"""
    site = model["sites"][code]
    sessions = ce_sessions(model, code, name)
    tuns = [v["tun"] for w, v in site["wans"].items() if v.get("tun") and router.owner(site, w) == name]
    ospf = ha.ospf_parts(site, name, statics=True) if site.get("ha") else None
    own = [v["ip"] for w, v in sorted(site["wans"].items()) if router.owner(site, w) == name]
    rid = ospf["rid"] if ospf else (own[0] if own else site["gw"])
    sources = ["source = RTS_STATIC", "source = RTS_BGP"] + ([ha.OSPF_SOURCES] if ospf else [])
    learn = bool(ospf and ospf["master"])
    lines = head(rid, name) + bfd_block(tuns + [site["wans"][w]["dev"] for w, *_ in sessions])
    if ospf:
        lines.append(ospf["direct"])
    lines += ["protocol kernel {", f"  metric {KERNEL_METRIC};", "  scan time 10;", *(["  learn;"] if learn else []),
              f"  ipv4 {{ import {'all' if learn else 'none'}; export where {' || '.join(sources)}; }};", "}"]
    lines += statics(model, code, name) + ce_bgp(model, code, name)
    if ospf:
        lines += ospf["ospf"]
    if steer:
        lines += steer_conf(model, code, name)
    return "\n".join(lines) + "\n"


def customers(model, pname):
    """[(mã site, router, IP router, IP nhà mạng)] các router biên nối vào nhà mạng pname"""
    out = []
    for code, s in sorted(model["sites"].items()):
        for w in router.PREFERENCE:
            v = s["wans"].get(w)
            if v and v.get("switch") == pname and v.get("nh"):
                out.append((code, router.owner(s, w), v["ip"], v["nh"]))
    return out


def pe_conf(model, pname):
    """Cấu hình BIRD 2 của router nhà mạng (PE): trao đổi tuyến eBGP với khách hàng và với Internet"""
    p, names = model["providers"][pname], sorted(model.get("providers") or {})
    asn, cs, up = provider_as(pname, names.index(pname)), customers(model, pname), p.get("uplink")
    if not cs:
        return None
    blocks = list(p.get("blocks") or ())
    lines = head(cs[0][3], pname) + bfd_block(["*"])
    lines += ["protocol static customers {", "  ipv4;"] + [f"  route {ip}/32 via {ip};" for _, _, ip, _ in cs]
    lines += [f"  route {b} blackhole;" for b in blocks] + ["}"]
    for code, rname, ip, nh in cs:
        s = model["sites"][code]
        default = " || (source = RTS_BGP && net = 0.0.0.0/0)" if up else ""
        lines += [f"protocol bgp ce_{rname} {{", f'  description "eBGP khách hàng {code} ({rname})";', f"  local {nh} as {asn};",
                  f"  neighbor {ip} as {site_as(s, _site_index(model, code))};", *(f"  {t}" for t in BGP_TIMERS), "  bfd on;",
                  f"  ipv4 {{ import none; export where (source = RTS_STATIC && net.len = 32 && !(net ~ [ {ip}/32 ])){default}; }};",
                  "}"]
    if up and blocks:
        lines += ["protocol bgp internet {", '  description "eBGP lên Internet";', f"  local {up['ip']} as {asn};",
                  f"  neighbor {up['via']} as {ISP_AS};", *(f"  {t}" for t in BGP_TIMERS), "  bfd on;",
                  f"  ipv4 {{ import where net = 0.0.0.0/0; export where source = RTS_STATIC && net ~ {_set(blocks)}; }};", "}"]
    return "\n".join(lines) + "\n"


def isp_conf(model):
    """Cấu hình BIRD 2 của nút Internet: quảng bá tuyến mặc định và dải công cộng cho nhà mạng, học dải của nhà mạng và đưa vào bảng định tuyến"""
    isp, providers = model.get("internet"), model.get("providers") or {}
    ups = [(n, p) for n, p in sorted(providers.items()) if p.get("uplink") and p.get("blocks")]
    if not isp or not ups:
        return None
    names = sorted(providers)
    lines = head(ups[0][1]["uplink"]["via"], isp["node"]) + bfd_block(["*"])
    lines += ["protocol static origin {", "  ipv4;", "  route 0.0.0.0/0 blackhole;", f"  route {PUBLIC_BLOCK} blackhole;", "}",
              "protocol kernel {", f"  metric {KERNEL_METRIC};", "  scan time 10;",
              "  ipv4 { import none; export where source = RTS_BGP; };", "}"]
    for n, p in ups:
        lines += [f"protocol bgp pe_{n} {{", f'  description "eBGP nhà mạng {n}";', f"  local {p['uplink']['via']} as {ISP_AS};",
                  f"  neighbor {p['uplink']['ip']} as {provider_as(n, names.index(n))};", *(f"  {t}" for t in BGP_TIMERS), "  bfd on;",
                  f"  ipv4 {{ import where net ~ {_set(p['blocks'])}; export where source = RTS_STATIC; }};", "}"]
    return "\n".join(lines) + "\n"


def fabric_conf(fab, name):
    """Cấu hình BIRD 2 của spine / VTEP trong VXLAN Fabric: OSPF vùng 0 có BFD, VTEP quảng bá loopback"""
    vt = fab["vteps"].get(name)
    links = [u["dev"] for u in vt["uplinks"]] if vt else [l["dev"] for l in fab["spines"][name]["links"]]
    rid = vt["loopback"] if vt else fab["spines"][name]["links"][0]["ip"]
    lines = head(rid, name) + bfd_block(links)
    lines += ["protocol kernel {", f"  metric {KERNEL_METRIC};", "  scan time 10;", f"  ipv4 {{ import none; export where {ha.OSPF_SOURCES}; }};", "}",
              "protocol ospf v2 fabric {", "  ipv4 { import all; export none; };", "  area 0 {",
              *([f"    stubnet {vt['loopback']}/32;"] if vt else []),
              f"    interface {_q(links)} {{ type ptp; hello 1; dead 4; cost 10; bfd on; }};", "  };", "}"]
    return "\n".join(lines) + "\n"


def fabric_plan(fab):
    """{nút: {"kind": "fabric", "site": None, "conf"}} cho mọi spine và VTEP có liên kết underlay"""
    out = {}
    for name in sorted((fab or {}).get("spines") or {}):
        if fab["spines"][name]["links"]:
            out[name] = {"kind": "fabric", "site": None, "conf": fabric_conf(fab, name)}
    for name in sorted((fab or {}).get("vteps") or {}):
        if fab["vteps"][name]["uplinks"]:
            out[name] = {"kind": "fabric", "site": None, "conf": fabric_conf(fab, name)}
    return out


def plan(model):
    """{nút: {"kind": ce|core|pe|isp, "site": mã site, "conf": cấu hình BIRD}} cho mọi router biên, switch lõi lớp 3, router nhà mạng, nút Internet"""
    out = {}
    for code, s in sorted((model or {}).get("sites", {}).items()):
        for name, _ in ha.views(s):
            out[name] = {"kind": "ce", "site": code, "conf": ce_conf(model, code, name)}
            if steer_tables(model, code, name):
                out[name]["plain"] = ce_conf(model, code, name, steer=False)
        for c in l3core.cores_of(s):
            out[c["name"]] = {"kind": "core", "site": code, "conf": l3core.bird_conf(s, c["name"])}
    for pname in sorted((model or {}).get("providers") or {}):
        conf = pe_conf(model, pname)
        if conf:
            out[pname] = {"kind": "pe", "site": None, "conf": conf}
    conf = isp_conf(model or {})
    if conf:
        out[model["internet"]["node"]] = {"kind": "isp", "site": None, "conf": conf}
    return out


def check_argv(conf_path):
    """Lệnh kiểm tra cú pháp cấu hình BIRD mà không chạy"""
    return ["bird", "-p", "-c", conf_path]


def parse_protocols(text):
    """Kết quả `birdc show protocols` -> [{name, proto, table, state, since, info}] (bỏ dòng tiêu đề)"""
    out = []
    for line in (text or "").splitlines():
        m = _PROTO_ROW.match(line.strip())
        if m and m.group(1) not in ("Name", "BIRD"):
            out.append({"name": m.group(1), "proto": m.group(2), "table": m.group(3), "state": m.group(4),
                        "since": m.group(5), "info": m.group(6).strip()})
    return out


def parse_bfd(text):
    """Kết quả `birdc show bfd sessions` -> [{peer, dev, state, since, interval, timeout}]"""
    out = []
    for line in (text or "").splitlines():
        m = _BFD_ROW.match(line.strip())
        if m:
            out.append({"peer": m.group(1), "dev": m.group(2), "state": m.group(3), "since": m.group(4),
                        "interval": float(m.group(5)), "timeout": float(m.group(6))})
    return out


def describe(name, kind, protocols, bfd, routes):
    """Tóm tắt định tuyến động của một nút cho giao diện"""
    protocols = [p for p in protocols if not p["name"].startswith(STEER_PREFIX)]
    bgp = [p for p in protocols if p["proto"] == "BGP"]
    return {"node": name, "kind": kind, "protocols": protocols, "bfd": bfd, "kernel_routes": routes,
            "bgp_up": sum(p["info"].startswith("Established") for p in bgp), "bgp_total": len(bgp),
            "bfd_up": sum(s["state"] == "Up" for s in bfd), "bfd_total": len(bfd)}


def sort_nodes(names):
    """Sắp tên nút theo số (r2 trước r10)"""
    return sorted(names, key=services._natural)
