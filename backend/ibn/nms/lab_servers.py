PORTS = {"dns": ("udp/53", "tcp/53"), "dhcp": ("udp/67",)}
LABELS = {"dns": "DNS", "dhcp": "DHCP"}


def _ip(value):
    """Địa chỉ bỏ phần độ dài dải"""
    return str(value or "").split("/")[0]


def _roles(services):
    """{máy: {"dns": nhãn, "dhcp": nhãn}} các máy chủ DNS / DHCP khai báo trong mạng; máy DNS thứ hai trở đi là DNS dự phòng"""
    out = {}
    for k, d in enumerate((services or {}).get("dns") or ()):
        out.setdefault(d["node"], {})["dns"] = LABELS["dns"] if k == 0 else "DNS dự phòng"
    for site, d in sorted(((services or {}).get("dhcp") or {}).items()):
        if d.get("mode") == "relay" and d.get("server"):
            out.setdefault(d["server"], {})["dhcp"] = f"{LABELS['dhcp']} ({site})"
    return out


def merge(servers, live, services):
    """Danh sách máy chủ kèm IP đang dùng thật (máy đổi IP khi vào LAN do intent tạo) và dịch vụ DNS / DHCP"""
    now = {n["id"]: _ip(n.get("ip")) for n in (live or {}).get("nodes") or () if n.get("type") == "host" and n.get("ip")}
    running = {(r["node"], role) for r in (services or {}).get("running") or () for role in str(r.get("role") or "").split("+")}
    roles, out = _roles(services), []
    for s in servers or ():
        s = {**s, "ip": now.get(s["node"]) or _ip(s.get("ip"))}
        mine = roles.pop(s["node"], {})
        up = {k: v for k, v in mine.items() if (s["node"], k) in running}
        if up:
            s.update(apps=[*up, *s.get("apps", ())], labels=[*up.values(), *(s.get("labels") or s.get("apps", ()))],
                     ports=[*(p for k in up for p in PORTS[k]), *s.get("ports", ())])
        out.append(s)
    for node, mine in roles.items():
        out.append({"node": node, "name": node, "ip": now.get(node, ""), "apps": list(mine), "labels": list(mine.values()),
                    "ports": [p for k in mine for p in PORTS[k]], "tls": False, "running": all((node, k) in running for k in mine)})
    return out
