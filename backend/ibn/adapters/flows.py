import concurrent.futures
import time

from . import firewall
from .services import _natural

TIMEOUT_S = 2
WORKERS = 32
TARGETS = (("erp", 3200, "ERP trụ sở"), ("web", 443, "Web Internet"))
BACKUP = ("rsync", 873)
DNS_PORT = 53


def _site(sites, ip):
    """Mã site chứa địa chỉ ip, None nếu ngoài mọi site hoặc không phải IPv4"""
    try:
        return firewall.site_of_ip(sites, ip)
    except ValueError:
        return None


def _segment(sites, code, ip, seg):
    """Tên phân đoạn của một máy: VLAN / LAN do intent tạo, không thì vùng tường lửa của site, không thì LAN"""
    if seg:
        return seg
    site = sites.get(code) or {}
    if not site.get("zones"):
        return "LAN"
    zone = firewall.zone_of(site, ip)
    z = next((z for z in site["zones"] if z["zone"] == zone), None)
    return (z or {}).get("label") or firewall.zone_label(zone)


def groups(hosts, sites, segs, skip=()):
    """{(site, phân đoạn): [máy]} của các máy người dùng (bỏ máy chủ ứng dụng và máy trong skip)"""
    out = {}
    for h, v in hosts.items():
        if h in skip or not v.get("ip"):
            continue
        code = _site(sites, v["ip"])
        if code:
            out.setdefault((code, _segment(sites, code, v["ip"], segs.get(h))), []).append(h)
    return {k: sorted(v, key=_natural) for k, v in out.items()}


def _server(servers, running, sites, app, code=None):
    """Máy chủ đang chạy app: ở site code, hoặc ngoài mọi site (Internet) khi code là None -> spec"""
    pick = [s for n, s in sorted(servers.items(), key=lambda x: _natural(x[0]))
            if n in running and app in s.get("apps", ()) and _site(sites, str(s.get("ip", "")).split("/")[0]) == code]
    return pick[0] if pick else None


def dns_targets(dns, sites, hub):
    """Máy chủ DNS đặt ngoài trụ sở (DNS dự phòng ở DR) -> [(spec, cổng, nhãn)]; dns: [{node, ip}] các máy chạy DNS"""
    out = []
    for d in sorted(dns or (), key=lambda x: _natural(x.get("node") or "")):
        ip = str(d.get("ip") or "").split("/")[0]
        code = _site(sites, ip) if ip else None
        if code and code != hub:
            out.append(({"node": d["node"], "ip": ip}, DNS_PORT, f"DNS dự phòng ({code})"))
    return out


def plan(hosts, servers, running, sites, hub, segs, skip=None, dns=()):
    """Các luồng nghiệp vụ cần thử: mỗi phân đoạn của mỗi site một máy mở kết nối tới ERP, web Internet, DNS dự phòng và máy sao lưu"""
    running = set(running)
    targets = [(spec, port, label) for spec, port, label in
               ((_server(servers, running, sites, app, hub if app != "web" else None), port, label) for app, port, label in TARGETS)
               if spec] + dns_targets(dns, sites, hub)
    out = []
    skip = set(servers) if skip is None else set(skip)
    for (code, seg), members in sorted(groups(hosts, sites, segs, skip).items(), key=lambda x: (_natural(x[0][0]), x[0][1])):
        for spec, port, label in targets:
            out.append({"kind": "tcp", "src": members[0], "dst": spec["node"], "ip": str(spec["ip"]).split("/")[0], "port": port,
                        "site": code, "segment": seg, "label": f"{seg} {code} → {label}"})
    homes = [s for n, s in sorted(servers.items(), key=lambda x: _natural(x[0]))
             if n in running and BACKUP[0] in s.get("apps", ()) and _site(sites, str(s.get("ip", "")).split("/")[0]) == hub]
    for src in homes:
        for n, s in sorted(servers.items(), key=lambda x: _natural(x[0])):
            code = _site(sites, str(s.get("ip", "")).split("/")[0])
            if n in running and BACKUP[0] in s.get("apps", ()) and code not in (hub, None):
                out.append({"kind": "tcp", "src": src["node"], "dst": n, "ip": str(s["ip"]).split("/")[0], "port": BACKUP[1],
                            "site": hub, "segment": "Sao lưu", "label": f"Sao lưu {hub} → {s.get('name') or n} ({code})"})
    return out


def argv(ip, port, timeout=TIMEOUT_S):
    """Lệnh mở thử một kết nối TCP (bash /dev/tcp, không cần công cụ ngoài): mã 0 là thông, 124 là hết giờ"""
    return ["timeout", str(timeout), "bash", "-c", 'exec 3<>"/dev/tcp/$0/$1"', str(ip), str(port)]


def run(items, node):
    """Chạy CÙNG LÚC các luồng TCP từ máy nguồn (node(tên) -> nút Mininet) -> từng luồng kèm ok, ms, lỗi"""
    def one(f):
        """Một luồng: mở kết nối TCP từ máy nguồn"""
        t0 = time.time()
        try:
            out, err, code = node(f["src"]).pexec(argv(f["ip"], f["port"]))
        except Exception as e:
            return {**f, "ok": False, "ms": None, "error": str(e)[:120]}
        ms = round((time.time() - t0) * 1000)
        if code == 0:
            return {**f, "ok": True, "ms": ms, "error": None}
        why = "hết giờ, không có trả lời" if code == 124 else ((err or out or "").strip().splitlines() or [f"mã lỗi {code}"])[-1]
        return {**f, "ok": False, "ms": ms, "error": why[:120]}

    if not items:
        return []
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(WORKERS, len(items))) as ex:
        return list(ex.map(one, items))


def dot1x(ports):
    """Trạng thái cổng 802.1X như một luồng: máy có chứng thư phải được cấp quyền, máy lạ phải bị chặn"""
    return [{"kind": "dot1x", "src": p["host"], "dst": port, "role": p.get("role"), "ok": not p.get("blocked"),
             "site": None, "segment": "802.1X",
             "label": f"802.1X {p['host']} ({'có chứng thư' if p.get('role') == 'trusted' else 'máy lạ'}) tại {port}"}
            for port, p in sorted(ports.items())]
