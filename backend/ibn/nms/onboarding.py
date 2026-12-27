import ipaddress
import json
import os
import re
import secrets
import threading
import time

from ..adapters import agent
from ..errors import IBNError
from ..ssot import alerts, sites, store
from ..ssot.audit import SYSTEM, audit
from ..ssot.db import db
from ..ssot.network_model import check_key, network_label, read_live_state, running_network

INTERVAL = float(os.environ.get("ONBOARD_INTERVAL", "30"))
SERIAL_RE = re.compile(r"^[A-Z0-9][A-Z0-9-]{3,19}$")
NAME_RE = re.compile(r"^[a-z][a-z0-9]{1,9}$")
MAX_HOSTS = 4
HOST_POOL = (150, 199)
NO_DEFAULT_ZONES = ("server", "mgmt", "guest")
QUARANTINE_VLAN = 4000
STATUS_LABELS = {"planned": "Khai báo trước · chờ kết nối", "pending": "Chờ duyệt", "active": "Đang hoạt động",
                 "rejected": "Đã từ chối · đang cách ly", "removed": "Đã rút khỏi mạng"}
ORDER = {"pending": 0, "planned": 1, "rejected": 2, "active": 3, "removed": 4}
OPS = ("onboard_view", "onboard_plug", "onboard_adopt", "onboard_check", "onboard_quarantine", "onboard_reject", "onboard_unplug")
OLD_AGENT = ("Dịch vụ netlab-agent đang chạy code cũ (chưa có lệnh tiếp nhận thiết bị): chạy sudo systemctl restart "
             "netlab-agent trong máy ảo.")
NOT_RUNNING = "Mạng này không chạy: thiết bị mới chỉ phát hiện và duyệt được khi mạng đang chạy."
CUT_SHORT = "Lần duyệt trước bị ngắt giữa chừng, chưa ping thử được gateway: thiết bị đã trở lại VLAN cách ly, hãy duyệt lại."
LOCK = threading.RLock()
_state = {"last": 0.0}


def _nat(s):
    """Khóa sắp xếp tên thiết bị tự nhiên: c6acc2 trước c6acc10."""
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s or "")]


def check_serial(serial):
    """Số serial chuẩn hóa (chữ in hoa); sai dạng thì báo lỗi 400."""
    s = str(serial or "").strip().upper()
    if not SERIAL_RE.match(s):
        raise IBNError(400, "Số serial gồm 4–20 ký tự: chữ in hoa, chữ số hoặc dấu gạch ngang (vd. FOC2412X0AB)")
    return s


def _need_agent(st):
    """Chặn khi agent chưa có thao tác tiếp nhận (agent cũ)"""
    if not set(OPS) <= set(st.get("ops") or []):
        raise IBNError(503, OLD_AGENT)


def _running(key):
    """Trạng thái netlab-agent khi mạng key đang chạy và agent có lệnh tiếp nhận thiết bị."""
    st, run_key, why = running_network()
    if key != run_key:
        raise IBNError(409, why or NOT_RUNNING)
    _need_agent(st)
    return st


def _row(r):
    """Dòng bảng onboarding -> dict"""
    d = dict(r)
    d["hosts"] = json.loads(d["hosts"]) if d.get("hosts") else []
    d["auto"], d["sdn"] = bool(d.get("auto")), bool(d.get("sdn"))
    d["status_label"] = STATUS_LABELS.get(d["status"], d["status"])
    return d


def _rows(key):
    """Thiết bị tiếp nhận của mạng, sắp theo trạng thái rồi thời gian"""
    with db() as c:
        rows = c.execute("SELECT * FROM onboarding WHERE network = ?", (key,)).fetchall()
    return sorted((_row(r) for r in rows), key=lambda r: (ORDER.get(r["status"], 9), -(r["seen_at"] or r["created_at"])))


def waiting(key):
    """Switch đang cắm vào mạng nhưng chưa được đưa vào quản lý (chờ duyệt hoặc bị từ chối mà chưa rút)"""
    return [r for r in _rows(key) if r["status"] in ("pending", "rejected") and r["parent"]]


def _get(key, rid):
    """Một thiết bị tiếp nhận, không có thì 404"""
    with db() as c:
        r = c.execute("SELECT * FROM onboarding WHERE id = ? AND network = ?", (rid, key)).fetchone()
    if r is None:
        raise IBNError(404, f"Không có thiết bị #{rid} trong danh sách tiếp nhận")
    return _row(r)


def _by_serial(key, serial):
    """Thiết bị tiếp nhận theo số serial"""
    with db() as c:
        r = c.execute("SELECT * FROM onboarding WHERE network = ? AND serial = ?", (key, serial)).fetchone()
    return _row(r) if r else None


def _pack(fields):
    """Mã hóa các trường để ghi bảng onboarding"""
    out = dict(fields)
    if "hosts" in out:
        out["hosts"] = json.dumps(out["hosts"] or [], ensure_ascii=False)
    for k in ("auto", "sdn"):
        if k in out:
            out[k] = 1 if out[k] else 0
    return out


def _update(rid, **fields):
    """Cập nhật các trường của một thiết bị tiếp nhận"""
    f = _pack(fields)
    with db() as c:
        c.execute(f"UPDATE onboarding SET {', '.join(k + ' = ?' for k in f)} WHERE id = ?", (*f.values(), rid))


def _insert(key, serial, status, **fields):
    """Thêm một thiết bị tiếp nhận -> id"""
    f = _pack({"network": key, "serial": serial, "status": status, "created_at": time.time(), **fields})
    with db() as c:
        return c.execute(f"INSERT INTO onboarding({', '.join(f)}) VALUES ({', '.join('?' for _ in f)})",
                         tuple(f.values())).lastrowid


def _who(user):
    """Tên người thao tác, không có thì tên hệ thống"""
    return (user or {}).get("username") or SYSTEM


def _l2_near(state, parent):
    """Các host / router nối vào vùng lớp 2 chứa switch cha (đi qua liên kết switch–switch, trừ switch nhà mạng)."""
    nodes = {n["id"]: n for n in state.get("nodes", [])}
    data = [l for l in state.get("links", []) if l.get("kind") != "control"]
    sws = {i for i, n in nodes.items() if n["type"] == "switch" and not n.get("wan")}
    adj = {}
    for l in data:
        a, b = l["source"], l["target"]
        if a in sws and b in sws:
            adj.setdefault(a, set()).add(b)
            adj.setdefault(b, set()).add(a)
    seen, todo = {parent}, [parent]
    while todo:
        for m in adj.get(todo.pop(), ()):
            if m not in seen:
                seen.add(m)
                todo.append(m)
    near = {y for l in data for x, y in ((l["source"], l["target"]), (l["target"], l["source"]))
            if x in seen and nodes.get(y, {}).get("type") in ("host", "router")}
    return nodes, near


def lan_for(state, parent):
    """(dải, gateway) cho máy cắm sau switch cha: dải của router cùng vùng lớp 2 chứa nhiều máy đang có nhất."""
    nodes, near = _l2_near(state, parent)
    ips = []
    for n in near:
        if nodes[n]["type"] == "host" and nodes[n].get("ip"):
            try:
                ips.append(ipaddress.ip_address(nodes[n]["ip"].split("/")[0]))
            except ValueError:
                pass
    cands = []
    for n in near:
        r = nodes[n]
        if r["type"] != "router":
            continue
        for z in r.get("zones") or ():
            if z.get("net") and z.get("gw"):
                cands.append((ipaddress.ip_network(z["net"]), z.get("vip") or z["gw"]))
        if r.get("lan"):
            itf = ipaddress.ip_interface(r["lan"])
            cands.append((itf.network, r.get("vip") or str(itf.ip)))
    best = max(cands, key=lambda c: sum(1 for ip in ips if ip in c[0]), default=None)
    if best and (not ips or any(ip in best[0] for ip in ips)):
        return best
    if ips:
        net = ipaddress.ip_network(f"{ips[0]}/24", strict=False)
        return net, str(net.network_address + 1)
    return best or (None, None)


def _live_ips(state):
    """IP các máy, router đang dùng trong sơ đồ"""
    return {str(n.get("ip")).split("/")[0] for n in state.get("nodes", []) if n.get("ip")}


def _free_ips(net, count, used):
    """Tối đa count địa chỉ trống đầu tiên trong khoảng .150–.199 của dải"""
    out = []
    for k in range(HOST_POOL[0], HOST_POOL[1] + 1):
        if len(out) >= count or k >= net.num_addresses - 1:
            break
        ip = str(net.network_address + k)
        if ip not in used:
            out.append(ip)
    return out


def _take_ips(net, count, used):
    """Đúng count địa chỉ trống trong khoảng .150–.199 của dải, không đủ thì báo lỗi"""
    out = _free_ips(net, count, used)
    if len(out) < count:
        raise IBNError(409, f"Dải {net} hết địa chỉ trống trong khoảng .{HOST_POOL[0]}–.{HOST_POOL[1]}")
    return out


def host_plan(state, parent, count, taken=()):
    """Địa chỉ cho count máy phía sau switch mới ở nơi không chia VLAN: lấy trong khoảng .150–.199 của dải, bỏ địa chỉ đang dùng."""
    net, gw = lan_for(state, parent)
    if net is None:
        raise IBNError(409, f"Không xác định được dải IP cho máy cắm sau {parent}")
    return [{"ip": f"{ip}/{net.prefixlen}", "gw": gw, "label": f"PC mới {k}"}
            for k, ip in enumerate(_take_ips(net, count, _live_ips(state) | set(taken)), 1)]


def vlan_zones(state, parent):
    """VLAN phòng ban có gateway cùng vùng lớp 2 với switch cha -> [{vlan, label, zone, net, gw}]; rỗng: nơi không chia VLAN."""
    nodes, near = _l2_near(state, parent)
    out = {}
    for n in sorted(near, key=_nat):
        for z in nodes[n].get("zones") or () if nodes[n]["type"] == "router" else ():
            gw = z.get("vip") or z.get("gw")
            if z.get("vlan") is not None and z.get("net") and gw and not z.get("routed"):
                out.setdefault(z["vlan"], {"vlan": z["vlan"], "label": z.get("label") or f"VLAN {z['vlan']}", "zone": z.get("zone"),
                                           "net": z["net"], "gw": gw})
    return [out[v] for v in sorted(out)]


def _direct_hosts(state, sw):
    """Tên các máy nối thẳng vào switch"""
    kind = {n["id"]: n.get("type") for n in state.get("nodes", [])}
    return {y for l in state.get("links", []) if l.get("kind") != "control"
            for x, y in ((l["source"], l["target"]), (l["target"], l["source"])) if x == sw and kind.get(y) == "host"}


def suggest_vlan(state, parent, zones):
    """VLAN điền sẵn cho máy phía sau: VLAN có nhiều máy nối thẳng vào switch cha nhất -> (VLAN hoặc None, giải thích)."""
    label, count = {z["vlan"]: z for z in zones}, {}
    vlan_of = {n["id"]: n.get("vlan") for n in state.get("nodes", [])}
    for h in _direct_hosts(state, parent):
        if vlan_of.get(h) in label:
            count[vlan_of[h]] = count.get(vlan_of[h], 0) + 1
    if not count:
        return None, f"{parent} chưa có máy nào nối vào nên hệ thống không điền sẵn"
    top = max(count.values())
    best = sorted(v for v, k in count.items() if k == top)
    if len(best) > 1:
        return None, f"{parent} có số máy bằng nhau ở VLAN {', '.join(map(str, best))} nên hệ thống không điền sẵn"
    z = label[best[0]]
    if z["zone"] in NO_DEFAULT_ZONES:
        return None, f"{parent} chủ yếu nối máy thuộc {z['label']} (VLAN {z['vlan']}), VLAN này không điền sẵn"
    return z["vlan"], f"Điền sẵn VLAN {z['vlan']} vì {parent} đang có {top} máy thuộc VLAN này"


def _vlan_info(state, parent, used):
    """Phần chọn VLAN của một switch cha: các VLAN (kèm IP trống sẽ cấp), VLAN điền sẵn và giải thích"""
    zones = vlan_zones(state, parent)
    best, note = suggest_vlan(state, parent, zones) if zones else (None, None)
    return {"vlans": [{**{k: z[k] for k in ("vlan", "label", "net", "gw")},
                       "ips": _free_ips(ipaddress.ip_network(z["net"]), MAX_HOSTS, used)} for z in zones],
            "vlan": best, "vlan_note": note}


def _check_vlan(zones, parent, vlan):
    """VLAN được chọn cho máy phía sau switch cắm vào parent, phải là VLAN có gateway ở nơi đó -> VLAN phòng ban"""
    names = ", ".join(f"{z['vlan']} ({z['label']})" for z in zones)
    if vlan is None:
        raise IBNError(400, f"Chưa chọn VLAN cho máy phía sau: {parent} ở nơi có chia VLAN, chọn một trong {names}")
    zone = next((z for z in zones if z["vlan"] == vlan), None)
    if zone is None:
        raise IBNError(400, f"VLAN {vlan} không có gateway ở nơi cắm {parent}: " + (f"chọn một trong {names}" if zones else
                                                                                   "nơi này không chia VLAN"))
    return zone


def _zone_of(state, r, vlan):
    """VLAN cho các máy phía sau thiết bị r; None khi không có máy hoặc nơi cắm không chia VLAN (giữ địa chỉ đã cấp lúc cắm)."""
    if not r["hosts"]:
        return None
    zones = vlan_zones(state, r["parent"])
    if zones:
        return _check_vlan(zones, r["parent"], vlan if vlan is not None else r.get("vlan"))
    if not all(h.get("ip") for h in r["hosts"]):
        raise IBNError(409, f"Chưa đọc được VLAN ở nơi cắm {r['parent']} (sơ đồ mạng chưa sẵn sàng): thử lại sau ít giây")
    if vlan is not None:
        _check_vlan(zones, r["parent"], vlan)
    return None


def _reserved():
    """IP gốc của mọi máy theo netlab-agent: máy đang bị intent LAN đổi IP sẽ lấy lại IP này nên không cấp cho máy mới."""
    try:
        return set(agent.call_agent({"op": "onboard_view"}, timeout=20).get("reserved") or ())
    except IBNError:
        return set()


def suggest_name(state, parent, taken=()):
    """Tên gợi ý theo quy ước sơ đồ: c<campus>acc<số> nối tiếp các switch truy cập đang có (vd. c6acc5)."""
    m = re.match(r"^c(\d+)", parent or "")
    prefix = f"c{m.group(1)}acc" if m else "acc"
    names = {n["id"] for n in state.get("nodes", [])} | set(taken)
    k = 1
    while f"{prefix}{k}" in names:
        k += 1
    return f"{prefix}{k}"


def _taken_names(key, skip=None):
    """Tên switch đã được dùng / đặt trước"""
    return {r["name"] for r in _rows(key) if r.get("name") and r["status"] in ("planned", "active") and r["id"] != skip}


def _taken_ips(key, skip=None):
    """IP máy đã cấp cho thiết bị tiếp nhận (trừ thiết bị skip)"""
    return {h["ip"].split("/")[0] for r in _rows(key) if r["status"] != "removed" and r["id"] != skip for h in r["hosts"] if h.get("ip")}


def _parents(state, smap, taken, used=()):
    """Switch có thể cắm thêm thiết bị: switch của sơ đồ trừ switch nhà mạng WAN, kèm VLAN chọn được cho máy phía sau."""
    out = [{"id": n["id"], "label": n.get("label") or n["id"], "site": smap.get(n["id"])} for n in state.get("nodes", [])
           if n.get("type") == "switch" and not n.get("wan")]
    for p in out:
        p["suggest"] = suggest_name(state, p["id"], taken)
        p.update(_vlan_info(state, p["id"], used))
    return sorted(out, key=lambda p: (p["site"] is None, _nat(p["site"] or ""), _nat(p["id"])))


def _check_name(key, state, name, skip=None):
    """Tên đặt cho thiết bị: đúng quy ước và chưa có trong sơ đồ / danh sách tiếp nhận."""
    name = str(name or "").strip()
    if not NAME_RE.match(name):
        raise IBNError(400, "Tên thiết bị gồm 2–10 chữ thường hoặc chữ số, bắt đầu bằng chữ (vd. c6acc5)")
    if name in {n["id"] for n in state.get("nodes", [])} or name in _taken_names(key, skip):
        raise IBNError(409, f"Đã có thiết bị tên {name}")
    return name


def _check_parent(state, parent):
    """Kiểm tra switch cha có trong sơ đồ (trừ switch nhà mạng WAN)"""
    ok = {n["id"] for n in state.get("nodes", []) if n.get("type") == "switch" and not n.get("wan")}
    if parent not in ok:
        raise IBNError(400, f"Không có switch {parent} để cắm thiết bị (chọn switch của sơ đồ, trừ switch nhà mạng WAN)")
    return parent


def message(d, note=None):
    """Nội dung cảnh báo khi có thiết bị mới chờ duyệt."""
    how = f"ONOS thấy switch lạ {d.get('device')} kết nối" if d.get("sdn") else f"{d['parent']} thấy hàng xóm LLDP mới"
    return (f"Thiết bị mới chờ duyệt: {d.get('model')}, serial {d['serial']}, cắm vào cổng {d['port']} của {d['parent']} "
            f"({how}). Cổng đang ở VLAN cách ly {QUARANTINE_VLAN} nên chưa ra được mạng — duyệt hoặc từ chối ở Hạ tầng › "
            "Tiếp nhận thiết bị" + (f". {note}" if note else ""))


def _seen_fields(d, smap, now):
    """Các trường cập nhật khi thấy thiết bị cắm vào mạng"""
    return {"parent": d["parent"], "port": d["port"], "sdn": d["sdn"], "model": d.get("model"), "hosts": d.get("hosts") or [],
            "site": smap.get(d["parent"]), "seen_at": now}


def _sync(st, key, now=None):
    """Đọc bảng thiết bị mới từ netlab-agent, ghi CSDL; khớp khai báo trước thì tự cấu hình (ZTP) -> số thiết bị chờ duyệt."""
    now = now or time.time()
    with LOCK:
        data = agent.call_agent({"op": "onboard_view"}, timeout=20)
        seen = {d["serial"]: d for d in data.get("devices") or []}
        smap = sites.site_map(key)["nodes"]
        prefix = f"onboard:{key}:"
        keep, gone = set(), []
        for serial, d in seen.items():
            r = _by_serial(key, serial)
            if d["state"] == "trial":
                d = _end_cut_trial(key, serial, r)
                r = _by_serial(key, serial)
            f = _seen_fields(d, smap, now)
            if d["state"] in ("active", "rejected"):
                if r is None:
                    _insert(key, serial, d["state"], name=d["name"] if d["state"] == "active" else None, **f)
                else:
                    _update(r["id"], status=d["state"], **({"name": d["name"]} if d["state"] == "active" else {}), **f)
                continue
            note = None
            if r is not None and r["status"] == "planned":
                if r.get("plan_parent") in (None, "", d["parent"]):
                    _update(r["id"], **f)
                    try:
                        _approve(st, key, _get(key, r["id"]), None, auto=True)
                        continue
                    except IBNError as e:
                        note = f"Tự cấu hình (ZTP) không được: {e.detail}"
                else:
                    note = (f"Khai báo trước cắm vào {r['plan_parent']} nhưng thực tế cắm vào {d['parent']} — kiểm tra "
                            "lại trước khi duyệt")
                _update(r["id"], status="pending", note=note, **f)
            elif r is None:
                _insert(key, serial, "pending", **f)
            elif r["status"] != "pending":
                _update(r["id"], status="pending", note=None, decided_by=None, decided_at=None, auto=False, vlan=None, **f)
            else:
                _update(r["id"], **f)
                note = r.get("note")
            akey = prefix + serial
            keep.add(akey)
            alerts.raise_alert(key, "discovery", "onboard", message(d, note), "warning", akey, device=d["parent"],
                               detail=d, run_id=st.get("run_id"), t=now)
        for r in _rows(key):
            if r["serial"] in seen:
                continue
            if r["status"] in ("pending", "rejected"):
                _update(r["id"], status="removed", note="Thiết bị đã rút khỏi mạng (hoặc mạng vừa dựng lại)")
            elif r["status"] == "active":
                gone.append(r)
        alerts.resolve_missing(prefix, keep, now)
        if gone:
            done, _ = restore(st, key, gone)
            if done:
                _reapply(None)
        return len(keep)


def _reapply(user):
    """Sơ đồ vừa đổi (thêm / gỡ thiết bị): áp dụng lại cấu hình intent để trunk, VLAN, chính sách tính cả thiết bị mới."""
    from ..fulfillment.orchestration.orchestrator import apply_all
    try:
        res = apply_all(user)
    except IBNError as e:
        return {"applied": False, "reason": e.detail}
    return {k: res.get(k) for k in ("applied", "ok", "total", "reason") if k in res}


def _adopt_call(r, name, label, trial=False):
    """Nhờ agent nhận thiết bị: đặt tên, nạp cấu hình, bỏ cách ly; trial: còn chờ ping thử gateway mới tính là đã duyệt"""
    return agent.call_agent({"op": "onboard_adopt", "serial": r["serial"], "name": name, "label": label, "trial": trial,
                             "parent": r["parent"], "hosts": r["hosts"], "model": r.get("model")}, timeout=180)


def _neighbor(state, key, parent, zone):
    """Một máy sẵn có của VLAN (không bị intent LAN / VLAN chuyển đi) để so sánh khi máy mới không tới được gateway, ưu tiên máy cùng switch cha."""
    nodes, near = _l2_near(state, parent)
    moved = {h for i in store.current_intents(key)[0] if i.get("enabled") and i.get("type") in ("lan", "vlan")
             for h in (i.get("params") or {}).get("hosts") or ()}
    net, direct = ipaddress.ip_network(zone["net"]), _direct_hosts(state, parent)
    ok = [n for n in near if nodes[n]["type"] == "host" and nodes[n].get("vlan") == zone["vlan"] and n not in moved
          and nodes[n].get("ip") and ipaddress.ip_address(str(nodes[n]["ip"]).split("/")[0]) in net]
    return min(ok, key=lambda n: (n not in direct, _nat(n)), default=None)


def _why_unreachable(r, zone, res, apply):
    """Câu giải thích vì sao máy phía sau thiết bị chưa ping được gateway của VLAN"""
    ip_of = {h["name"]: str(h.get("ip") or "").split("/")[0] for h in r["hosts"]}
    bad = [x for x in res.get("rows") or () if not x["ok"]]
    text = (f"{', '.join(x['host'] + ' (' + ip_of.get(x['host'], '?') + ')' for x in bad)} không ping được gateway {zone['gw']} của "
            f"VLAN {zone['vlan']} ({zone['label']}) sau {res.get('seconds', 0):.0f} giây: gateway "
            + ("có trả lời ARP nhưng không trả lời ping" if bad and all(x.get("arp") for x in bad) else "không trả lời ARP"))
    fine, nb = [x["host"] for x in res.get("rows") or () if x["ok"]], res.get("neighbor")
    if fine:
        text += f". {', '.join(fine)} sau cùng switch vẫn ping được, nên lỗi ở riêng {', '.join(x['host'] for x in bad)} hoặc cổng nối máy này trên switch mới"
    elif nb:
        text += (f". {nb['host']} cùng VLAN vẫn ping được gateway, nên lỗi ở đoạn mới: cổng {r['port']} của {r['parent']} hoặc switch vừa cắm"
                 if nb["ok"] else f". {nb['host']} cùng VLAN cũng không ping được, nên lỗi ở gateway hoặc đường lên gateway, không phải ở "
                                  "thiết bị mới")
    if apply and apply.get("applied") is False:
        text += f". Bước áp dụng lại cấu hình intent cũng lỗi: {apply.get('reason')}"
    return text


def _isolate_again(st, key, r, user, name, why):
    """Duyệt thử không đạt: đưa thiết bị về VLAN cách ly, giữ trạng thái chờ duyệt kèm lý do, rồi báo lỗi cho người duyệt."""
    dev = {"device": "mới"}
    try:
        back = agent.call_agent({"op": "onboard_quarantine", "serial": r["serial"]}, timeout=90)
        dev = back.get("device") or dev
        if back.get("changed"):
            _reapply(user)
        tail = "Thiết bị đã trở lại VLAN cách ly và vẫn chờ duyệt"
    except IBNError as e:
        tail = f"Chưa đưa lại được thiết bị vào VLAN cách ly ({e.detail}), hệ thống thử lại ở lượt dò sau"
    now, why = time.time(), why.rstrip(". ")
    _update(r["id"], status="pending", note=f"Duyệt chưa đạt: {why}", seen_at=now)
    audit(user, "network", "Duyệt thiết bị mới", f"[{network_label(key)}] serial {r['serial']} → {name} chưa đạt: {why}. {tail}",
          result="error")
    alerts.raise_alert(key, "discovery", "onboard", message({**r, **dev}, f"Duyệt chưa đạt: {why}"), "warning",
                       f"onboard:{key}:{r['serial']}", device=r["parent"], detail=dev, run_id=st.get("run_id"), t=now)
    raise IBNError(409, f"{why}. {tail}.")


def _end_cut_trial(key, serial, r):
    """Thiết bị còn ở trạng thái duyệt thử (backend dừng giữa chừng): đưa về VLAN cách ly để duyệt lại -> thông tin thiết bị."""
    back = agent.call_agent({"op": "onboard_quarantine", "serial": serial}, timeout=90)
    if r is not None and r["status"] == "pending":
        _update(r["id"], note=CUT_SHORT)
    audit(None, "network", "Duyệt thiết bị mới", f"[{network_label(key)}] serial {serial}: {CUT_SHORT}", result="error")
    _reapply(None)
    return back["device"]


def _approve_on_trial(st, state, key, r, user, name, label, zone):
    """Duyệt ở nơi có chia VLAN: gán VLAN, cấp IP theo VLAN, nạp cấu hình rồi cho từng máy ping gateway; không đạt thì cách ly lại và báo lý do."""
    used = _live_ips(state) | _taken_ips(key, r["id"]) | _reserved()
    net = ipaddress.ip_network(zone["net"])
    ips = _take_ips(net, len(r["hosts"]), used)
    r = {**r, "hosts": [{**h, "ip": f"{ip}/{net.prefixlen}", "gw": zone["gw"], "vlan": zone["vlan"]} for h, ip in zip(r["hosts"], ips)]}
    audit(user, "network", "Nạp cấu hình thiết bị mới", f"[{network_label(key)}] serial {r['serial']} → {name}: gán VLAN {zone['vlan']} "
                                                        f"({zone['label']}), cấp IP {', '.join(ips)}, rồi ping thử gateway {zone['gw']}")
    try:
        resp = _adopt_call(r, name, label, trial=True)
        apply = _reapply(user)
        res = agent.call_agent({"op": "onboard_check", "serial": r["serial"], "neighbor": _neighbor(state, key, r["parent"], zone)},
                               timeout=90)
    except IBNError as e:
        _isolate_again(st, key, r, user, name, str(e.detail))
    if not res.get("reached"):
        _isolate_again(st, key, r, user, name, _why_unreachable(r, zone, res, apply))
    return {**resp, "device": res.get("device") or resp.get("device")}, apply, res


def _approve(st, key, r, user, name=None, label=None, vlan=None, auto=False):
    """Đưa thiết bị đang chờ duyệt vào mạng, thử ping gateway, rồi ghi CSDL, nhật ký và đóng cảnh báo"""
    state = read_live_state() or {}
    name = _check_name(key, state, name or r.get("name"), skip=r["id"])
    label = str(label or r.get("label") or name).strip()[:60]
    zone, apply, check = _zone_of(state, r, vlan), None, None
    if zone:
        resp, apply, check = _approve_on_trial(st, state, key, r, user, name, label, zone)
    else:
        resp = _adopt_call(r, name, label)
    dev, now = resp.get("device") or {}, time.time()
    _update(r["id"], status="active", name=name, label=label, parent=dev.get("parent") or r["parent"],
            port=dev.get("port") or r["port"], hosts=dev.get("hosts") or r["hosts"], sdn=dev.get("sdn", r["sdn"]),
            vlan=zone["vlan"] if zone else None, auto=auto, decided_by=_who(user), decided_at=now, note=None, seen_at=now)
    alerts.resolve(f"onboard:{key}:{r['serial']}", now)
    hosts = dev.get("hosts") or r["hosts"]
    action = "Tự cấu hình thiết bị mới (ZTP)" if auto else "Duyệt thiết bị mới"
    audit(user, "network", action, f"[{network_label(key)}] serial {r['serial']} → {name} ({label}), cắm vào cổng "
                                   f"{dev.get('port') or r['port']} của {r['parent']}; {len(hosts)} máy phía sau"
                                   + (f" ở VLAN {zone['vlan']} ({zone['label']}): "
                                      + ", ".join(f"{h['name']} {str(h['ip']).split('/')[0]}" for h in hosts)
                                      + f", đều ping được gateway {zone['gw']}" if zone else "")
                                   + f"; {len(resp.get('steps') or [])} bước cấu hình")
    try:
        from . import config_backup
        config_backup.request("onboard")
    except Exception as e:
        print(f"[onboarding] sao lưu: {e}", flush=True)
    return {"device": dev, "steps": resp.get("steps") or [], "apply": apply if zone else _reapply(user), "check": check}


def approve(key, rid, body, user):
    """Người có quyền duyệt thiết bị chờ duyệt (hoặc đã từ chối), đặt tên, nhãn và chọn VLAN cho máy phía sau."""
    key = check_key(key)
    with LOCK:
        st = _running(key)
        r = _get(key, rid)
        if r["status"] not in ("pending", "rejected"):
            raise IBNError(409, f"Thiết bị {r['serial']} đang ở trạng thái {r['status_label']}, không duyệt được")
        sites.check_nodes(user, [r["parent"]], "duyệt thiết bị mới", key)
        out = _approve(st, key, r, user, body.get("name"), body.get("label"), body.get("vlan"))
    return {**out, "item": _get(key, rid)}


def reject(key, rid, body, user):
    """Từ chối thiết bị: tắt cổng phía switch cha để cách ly hẳn, chờ kỹ thuật viên rút ra."""
    key = check_key(key)
    with LOCK:
        _running(key)
        r = _get(key, rid)
        if r["status"] != "pending":
            raise IBNError(409, f"Thiết bị {r['serial']} đang ở trạng thái {r['status_label']}, không từ chối được")
        sites.check_nodes(user, [r["parent"]], "từ chối thiết bị mới", key)
        resp = agent.call_agent({"op": "onboard_reject", "serial": r["serial"]}, timeout=30)
        note = str(body.get("note") or "").strip()[:300] or None
        now = time.time()
        _update(r["id"], status="rejected", decided_by=_who(user), decided_at=now, note=note)
        alerts.resolve(f"onboard:{key}:{r['serial']}", now)
        audit(user, "network", "Từ chối thiết bị mới", f"[{network_label(key)}] serial {r['serial']} cắm vào cổng {r['port']} "
                                                       f"của {r['parent']}: đã tắt cổng" + (f". Lý do: {note}" if note else ""))
    return {"steps": resp.get("steps") or [], "item": _get(key, rid)}


def plan(key, body, user):
    """Khai báo trước một thiết bị sắp lắp (serial, tên, switch cha, VLAN cho máy phía sau): cắm vào đúng chỗ thì hệ thống tự cấu hình (ZTP)."""
    key = check_key(key)
    with LOCK:
        st, run_key, why = running_network()
        if key != run_key:
            raise IBNError(409, why or NOT_RUNNING)
        state = read_live_state() or {}
        serial = check_serial(body.get("serial"))
        parent = _check_parent(state, body.get("parent"))
        sites.check_nodes(user, [parent], "khai báo thiết bị mới", key)
        r = _by_serial(key, serial)
        if r is not None and r["status"] != "removed":
            hint = " — thiết bị đã cắm vào mạng, bấm Xem & duyệt" if r["status"] == "pending" else ""
            raise IBNError(409, f"Serial {serial} đã có trong danh sách ({r['status_label']}){hint}")
        name = _check_name(key, state, body.get("name"), skip=r["id"] if r else None)
        label = str(body.get("label") or "").strip()[:60] or name
        site = sites.site_map(key)["nodes"].get(parent)
        zones, vlan = vlan_zones(state, parent), body.get("vlan")
        zone = _check_vlan(zones, parent, vlan) if zones or vlan is not None else None
        fields = {"name": name, "label": label, "plan_parent": parent, "parent": None, "port": None, "site": site,
                  "vlan": zone["vlan"] if zone else None,
                  "hosts": [], "note": None, "auto": False, "created_by": _who(user), "created_at": time.time(),
                  "seen_at": None, "decided_by": None, "decided_at": None}
        if r is None:
            rid = _insert(key, serial, "planned", **fields)
        else:
            rid = r["id"]
            _update(rid, status="planned", **fields)
        audit(user, "network", "Khai báo trước thiết bị", f"[{network_label(key)}] serial {serial} → {name} ({label}), sẽ cắm "
                                                          f"vào {parent}"
                                                          + (f", máy phía sau ở VLAN {zone['vlan']} ({zone['label']})" if zone else "")
                                                          + "; cắm đúng chỗ thì hệ thống tự cấu hình")
    return {"item": _get(key, rid)}


def cancel(key, rid, user):
    """Bỏ một dòng khai báo trước (chưa cắm) hoặc xóa dòng thiết bị đã rút khỏi mạng."""
    key = check_key(key)
    with LOCK:
        r = _get(key, rid)
        if r["status"] not in ("planned", "removed"):
            raise IBNError(409, "Chỉ xóa được khai báo trước chưa cắm hoặc thiết bị đã rút khỏi mạng")
        sites.check_nodes(user, [r["plan_parent"] or r["parent"]], "xóa thiết bị khỏi danh sách tiếp nhận", key)
        with db() as c:
            c.execute("DELETE FROM onboarding WHERE id = ?", (rid,))
        audit(user, "network", "Xóa khỏi danh sách tiếp nhận", f"[{network_label(key)}] serial {r['serial']} "
                                                              f"({r['status_label']})")
    return {"deleted": rid}


def simulate(key, body, user):
    """Mạng mô phỏng: kỹ thuật viên cắm một switch mới (chưa cấu hình) kèm vài máy vào cổng trống của switch cha."""
    key = check_key(key)
    with LOCK:
        st = _running(key)
        state = read_live_state() or {}
        parent = _check_parent(state, body.get("parent"))
        sites.check_nodes(user, [parent], "cắm thiết bị mới", key)
        serial = check_serial(body.get("serial")) if body.get("serial") else "SW" + secrets.token_hex(4).upper()
        r = _by_serial(key, serial)
        if r is not None and r["status"] in ("pending", "rejected", "active"):
            raise IBNError(409, f"Thiết bị {serial} đang cắm trong mạng")
        count = body.get("hosts", 2)
        if type(count) is not int or not 0 <= count <= MAX_HOSTS:
            raise IBNError(400, f"Số máy phía sau từ 0 đến {MAX_HOSTS}")
        later = bool(count and vlan_zones(state, parent))
        hosts = ([{"ip": None, "gw": None, "label": f"PC mới {k}"} for k in range(1, count + 1)] if later
                 else host_plan(state, parent, count, _taken_ips(key)))
        resp = agent.call_agent({"op": "onboard_plug", "serial": serial, "parent": parent, "hosts": hosts}, timeout=60)
        dev = resp.get("device") or {}
        audit(user, "network", "Mô phỏng cắm thiết bị mới", f"[{network_label(key)}] serial {serial} cắm vào cổng "
                                                            f"{dev.get('port')} của {parent}, {count} máy phía sau"
                                                            + (" (cấp IP khi duyệt, sau khi chọn VLAN)" if later else ""))
        try:
            pending = _sync(st, key)
        except IBNError as e:
            pending = None
            print(f"[onboarding] dò thiết bị mới: {e.detail}", flush=True)
    return {"serial": serial, "device": dev, "pending": pending, "item": _by_serial(key, serial)}


def unplug(key, rid, user):
    """Mạng mô phỏng: kỹ thuật viên rút thiết bị ra (thiết bị đã duyệt thì gỡ khỏi sơ đồ, áp dụng lại intent)."""
    key = check_key(key)
    with LOCK:
        _running(key)
        r = _get(key, rid)
        if r["status"] not in ("pending", "rejected", "active"):
            raise IBNError(409, f"Thiết bị {r['serial']} không còn cắm trong mạng")
        sites.check_nodes(user, [r["parent"]], "rút thiết bị khỏi mạng", key)
        try:
            resp = agent.call_agent({"op": "onboard_unplug", "serial": r["serial"]}, timeout=60)
        except IBNError as e:
            if "Không có thiết bị" not in str(e.detail):
                raise
            resp = {"removed": []}
        now = time.time()
        _update(r["id"], status="removed", note="Đã rút khỏi mạng", seen_at=now)
        alerts.resolve(f"onboard:{key}:{r['serial']}", now)
        audit(user, "network", "Mô phỏng rút thiết bị", f"[{network_label(key)}] serial {r['serial']}"
                                                        + (f" ({r['name']})" if r.get("name") else "")
                                                        + f" rút khỏi cổng {r['port']} của {r['parent']}")
        out = {"removed": resp.get("removed") or [], "item": _get(key, rid)}
        if r["status"] == "active":
            out["apply"] = _reapply(user)
    return out


def restore(st=None, key=None, rows=None):
    """Mạng vừa dựng lại: đưa lại các thiết bị đã duyệt vào mạng theo CSDL (nguồn dữ liệu chuẩn) -> (số đã đưa lại, lỗi)."""
    if st is None:
        st, key, why = running_network()
        if why:
            return 0, []
    if not set(OPS) <= set(st.get("ops") or []):
        return 0, []
    with LOCK:
        rows = rows if rows is not None else [r for r in _rows(key) if r["status"] == "active"]
        done, errors = 0, []
        for r in rows:
            try:
                resp = _adopt_call(r, r["name"], r.get("label") or r["name"])
            except IBNError as e:
                errors.append(f"{r['name']} ({r['serial']}): {e.detail}")
                _update(r["id"], note=f"Không đưa lại được vào mạng: {e.detail}")
                continue
            dev = resp.get("device") or {}
            if resp.get("changed"):
                done += 1
            _update(r["id"], port=dev.get("port") or r["port"], hosts=dev.get("hosts") or r["hosts"],
                    sdn=dev.get("sdn", r["sdn"]), seen_at=time.time(), note=None)
        if done or errors:
            audit(None, "network", "Khôi phục thiết bị đã tiếp nhận",
                  f"[{network_label(key)}] đưa lại {done} thiết bị vào mạng vừa dựng"
                  + (f". Lỗi: {'; '.join(errors[:3])}" if errors else ""), result="error" if errors else "ok")
    return done, errors


def view(key, user=None, fresh=False):
    """Hạ tầng › Tiếp nhận thiết bị: danh sách (chờ duyệt, khai báo trước, đang hoạt động...) và switch có thể cắm thêm."""
    key = check_key(key)
    st, run_key, why = running_network()
    out = {"network": key, "network_label": network_label(key), "running": key == run_key, "note": None,
           "time": time.time(), "items": [], "parents": [], "quarantine_vlan": QUARANTINE_VLAN, "max_hosts": MAX_HOSTS}
    if key == run_key:
        try:
            _need_agent(st)
            if fresh:
                _sync(st, key)
        except IBNError as e:
            out["note"] = e.detail
        state = read_live_state() or {}
        out["parents"] = _parents(state, sites.site_map(key)["nodes"], _taken_names(key),
                                  _live_ips(state) | _taken_ips(key) | _reserved())
    else:
        out["note"] = why or NOT_RUNNING
    codes = sites.view_scope(user) if user else None
    out["items"] = [r for r in _rows(key) if codes is None or (r.get("site") in codes)]
    out["parents"] = [p for p in out["parents"] if codes is None or p["site"] in codes]
    out["counts"] = {s: sum(1 for r in out["items"] if r["status"] == s) for s in STATUS_LABELS}
    return out


def scan(now=None):
    """Vòng nền: dò thiết bị mới mỗi INTERVAL giây, mở / đóng cảnh báo, tự cấu hình thiết bị khớp khai báo trước."""
    now = now or time.time()
    if INTERVAL <= 0 or now - _state["last"] < INTERVAL:
        return None
    _state["last"] = now
    st, key, why = running_network()
    if why:
        return {"skipped": why}
    if not set(OPS) <= set(st.get("ops") or []):
        return {"skipped": "netlab-agent chưa có lệnh tiếp nhận thiết bị"}
    try:
        return {"pending": _sync(st, key, now)}
    except IBNError as e:
        return {"skipped": e.detail}
