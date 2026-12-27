import ipaddress

from . import router

SHARE = 0.95
DEFAULT_SHARE = 0.05
QUANTUM = "1514"
SITE_PREFIX = 16
TUNNEL_OVERHEAD = 74
CLASSES = (
    {"id": "10", "name": "Thoại (EF)", "dscp": (46,), "rate": 30, "ceil": 100, "prio": 0},
    {"id": "20", "name": "Video, báo hiệu, ERP (AF41, CS3, AF31)", "dscp": (34, 24, 26), "rate": 30, "ceil": 100, "prio": 1},
    {"id": "30", "name": "Mặc định", "dscp": (), "rate": 30, "ceil": 100, "prio": 2},
    {"id": "40", "name": "Sao lưu (CS1)", "dscp": (8,), "rate": 10, "ceil": 60, "prio": 3},
)
DEFAULT_CLASS = "30"


def _mbit(v):
    """Số Mbps -> chữ cho tc (tối thiểu 1 Mbit)"""
    return f"{max(1, int(v))}mbit"


def _kbit(v):
    """Số Mbps -> chữ kbit cho tc (giữ phần lẻ để tổng các lớp con không vượt lớp cha)"""
    return f"{max(8, int(v * 1000))}kbit"


def _over(overhead):
    """Tham số overhead của lớp HTB: số byte mỗi gói thêm khi ra dây (đầu IP ngoài, ESP, GRE, Ethernet) để giới hạn tính theo gói thật trên đường WAN"""
    return ["overhead", str(overhead)] if overhead else []


def _leaves(dev, parent, prefix, rate, ceil, overhead=0):
    """Bốn lớp DSCP dưới một lớp cha: lớp con mang mã prefix + mã lớp, bảo đảm theo phần trăm rate, tối đa theo phần trăm ceil, mỗi lớp một fq_codel"""
    cmds = []
    for c in CLASSES:
        cid = f"{prefix}{c['id']}"
        cmds += [["tc", "class", "add", "dev", dev, "parent", parent, "classid", f"1:{cid}", "htb", "rate", _kbit(rate * c["rate"] / 100),
                  "ceil", _kbit(ceil * c["ceil"] / 100), "prio", str(c["prio"]), "quantum", QUANTUM] + _over(overhead),
                 ["tc", "qdisc", "add", "dev", dev, "parent", f"1:{cid}", "handle", f"{cid}:", "fq_codel"]]
    return cmds


def _dscp_filters(dev, parent, prefix, base):
    """Bộ lọc DSCP gắn ở lớp parent đưa gói vào lớp con prefix + mã lớp; base: số ưu tiên của bộ lọc đầu tiên"""
    return [["tc", "filter", "add", "dev", dev, "parent", parent, "protocol", "ip", "prio", str(c["prio"] + base), "u32",
             "match", "ip", "dsfield", hex(d << 2), "0xfc", "flowid", f"1:{prefix}{c['id']}"] for c in CLASSES for d in c["dscp"]]


def site_limits(bw_mbit, peers):
    """Giới hạn băng thông từng site đích trên một đường hầm -> ([{site, nets, group, rate, ceil}], bảo đảm của nhóm mặc định)"""
    total = bw_mbit * SHARE
    rows = [{"site": code, "nets": list(nets), "ceil": min(bw_mbit, peer_bw) * SHARE} for code, nets, peer_bw in peers]
    room = total * (1 - DEFAULT_SHARE)
    scale = min(1.0, room / sum(r["ceil"] for r in rows)) if rows else 1.0
    for i, r in enumerate(rows, 1):
        r.update(group=f"{i:x}00", prefix=f"{i:x}", rate=r["ceil"] * scale)
    return rows, total - sum(r["rate"] for r in rows)


def commands(dev, bw_mbit, peers=(), overhead=TUNNEL_OVERHEAD):
    """Lệnh dựng hàng đợi ưu tiên HTB trên cổng đường hầm GRE; peers: [(site, [dải], Mbps)], overhead: byte đầu gói thêm khi ra dây"""
    total, over = bw_mbit * SHARE, _over(overhead)
    cmds = [["tc", "qdisc", "add", "dev", dev, "root", "handle", "1:", "htb", "default", DEFAULT_CLASS],
            ["tc", "class", "add", "dev", dev, "parent", "1:", "classid", "1:1", "htb", "rate", _mbit(total), "ceil", _mbit(total)] + over]
    if not peers:
        for c in CLASSES:
            cmds += [["tc", "class", "add", "dev", dev, "parent", "1:1", "classid", f"1:{c['id']}", "htb", "rate",
                      _mbit(total * c["rate"] / 100), "ceil", _mbit(total * c["ceil"] / 100), "prio", str(c["prio"])] + over,
                     ["tc", "qdisc", "add", "dev", dev, "parent", f"1:{c['id']}", "handle", f"{c['id']}:", "fq_codel"]]
            for d in c["dscp"]:
                cmds.append(["tc", "filter", "add", "dev", dev, "parent", "1:", "protocol", "ip", "prio", str(c["prio"] + 1), "u32",
                             "match", "ip", "dsfield", hex(d << 2), "0xfc", "flowid", f"1:{c['id']}"])
        return cmds
    rows, rest = site_limits(bw_mbit, peers)
    cmds += [["tc", "class", "add", "dev", dev, "parent", "1:1", "classid", "1:2", "htb", "rate", _kbit(rest), "ceil", _kbit(total)] + over]
    cmds += _leaves(dev, "1:2", "", rest, total, overhead)
    for r in rows:
        cmds += [["tc", "class", "add", "dev", dev, "parent", "1:1", "classid", f"1:{r['group']}", "htb", "rate", _kbit(r["rate"]),
                  "ceil", _kbit(r["ceil"])] + over]
        cmds += _leaves(dev, f"1:{r['group']}", r["prefix"], r["rate"], r["ceil"], overhead)
    for r in rows:
        cmds += [["tc", "filter", "add", "dev", dev, "parent", "1:", "protocol", "ip", "prio", "1", "u32", "match", "ip", "dst", n,
                  "flowid", f"1:{r['group']}"] for n in r["nets"]]
    cmds += _dscp_filters(dev, "1:", "", 2)
    for r in rows:
        cmds += _dscp_filters(dev, f"1:{r['group']}", r["prefix"], 1)
        cmds.append(["tc", "filter", "add", "dev", dev, "parent", f"1:{r['group']}", "protocol", "ip", "prio", "9", "u32",
                     "match", "u32", "0", "0", "flowid", f"1:{r['prefix']}{DEFAULT_CLASS}"])
    return cmds


def clear_argv(dev):
    """Lệnh gỡ hàng đợi HTB trên cổng (lỗi nếu chưa có thì bỏ qua)"""
    return ["tc", "qdisc", "del", "dev", dev, "root"]


def site_nets(site):
    """Dải để nhận ra gói tới một site: cả khối 10.<site>.0.0/16 chứa LAN chính (gồm dải intent tạo sau này) và các dải nằm ngoài khối đó"""
    block = ipaddress.ip_network(site["lan"], strict=False).supernet(new_prefix=SITE_PREFIX)
    rest = [n for n in router.site_nets(site) if not ipaddress.ip_network(n, strict=False).subnet_of(block)]
    return [str(block)] + rest


def peers(model, code, w, bandwidth):
    """Các site cùng có đường hầm loại w với site code và có khai báo băng thông -> [(mã site, [dải + IP overlay /32], băng thông Mbps)]"""
    me, out = model["sites"][code], []
    for other_code, other in sorted(model["sites"].items()):
        if other_code == code or w not in other["wans"] or not router.tunneled(me, other, w):
            continue
        bw = bandwidth(other_code, w)
        if bw:
            out.append((other_code, site_nets(other) + [f"{other['wans'][w]['overlay']}/32"], float(bw)))
    return out


def plan(model, bandwidth):
    """{router: [(cổng GRE, loại WAN, băng thông Mbps, các site đích)]} các đường hầm cần dựng hàng đợi; bandwidth(mã site, loại WAN) -> Mbps hoặc None"""
    out = {}
    for code, s in sorted((model or {}).get("sites", {}).items()):
        for w in router.PREFERENCE:
            v = s["wans"].get(w)
            bw = bandwidth(code, w) if v and v.get("tun") else None
            if bw:
                out.setdefault(router.owner(s, w), []).append((v["tun"], w, float(bw), peers(model, code, w, bandwidth)))
    return out


def stats_argv(dev):
    """Lệnh đọc thống kê từng lớp HTB của cổng"""
    return ["tc", "-s", "class", "show", "dev", dev]


def parse_stats(text):
    """Kết quả tc -s class show -> {mã lớp: {bytes, packets, dropped}}"""
    out, cur = {}, None
    for line in (text or "").splitlines():
        words = line.replace("(", " ").split()
        if words[:2] == ["class", "htb"] and len(words) > 2:
            cur = words[2].split(":")[-1]
            out[cur] = {}
        elif cur and words[:1] == ["Sent"] and len(words) >= 4:
            try:
                out[cur].update(bytes=int(words[1]), packets=int(words[3]))
                if "dropped" in words:
                    out[cur]["dropped"] = int(words[words.index("dropped") + 1].rstrip(","))
            except ValueError:
                pass
    return out


def by_class(stats):
    """Thống kê theo lớp HTB -> {mã lớp DSCP: tổng gói / byte / gói bị bỏ của lớp đó ở mọi site đích}"""
    ids = {c["id"] for c in CLASSES}
    out = {}
    for cid, v in (stats or {}).items():
        key = cid if cid in ids else (cid[-2:] if len(cid) > 2 and cid[-2:] in ids else None)
        if key:
            cur = out.setdefault(key, {"bytes": 0, "packets": 0, "dropped": 0})
            for k in cur:
                cur[k] += int(v.get(k) or 0)
    return out


def by_site(stats, sites):
    """Thống kê theo lớp HTB -> từng site đích (cộng bốn lớp DSCP của site) kèm bảo đảm / tối đa"""
    out = []
    for r in sites or ():
        cur = {"bytes": 0, "packets": 0, "dropped": 0}
        for c in CLASSES:
            v = (stats or {}).get(f"{r['prefix']}{c['id']}") or {}
            for k in cur:
                cur[k] += int(v.get(k) or 0)
        out.append({"site": r["site"], "rate": r["rate"], "ceil": r["ceil"], **cur})
    return out
