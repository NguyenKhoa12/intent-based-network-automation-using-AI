import re
import threading
import time

from ..adapters import agent, dot1x, l2sec
from ..ai import settings as ai
from ..ssot import alerts
from ..ssot.db import state_get, state_set

COOKIE_INTENT = 0x1B
SYSTEM_COOKIES = {int(l2sec.COOKIE, 16), int(dot1x.COOKIE, 16), int(dot1x.PAE_COOKIE, 16)}
SYSTEM_APPS = {l2sec.APP, dot1x.APP}
MIN_SNAPSHOTS = 3
_lock = threading.Lock()
_last = {}
_cycle = [0]


def _cookie(v):
    """Cookie hex -> số, sai thì 0"""
    try:
        return int(str(v), 16)
    except ValueError:
        return 0


def _action_kind(actions):
    """Phân loại hành động của flow (drop, output, normal...)"""
    a = actions.lower()
    if not a or a == "drop":
        return "drop"
    kinds = [k for k in ("controller", "normal", "set_queue", "meter", "mod_vlan", "strip_vlan", "output") if k in a]
    return "+".join(kinds) or "khac"


def _fields(match):
    """Tên các trường trong điều kiện match của flow"""
    return ",".join(sorted({x.partition("=")[0].strip() for x in match.split(",") if x.strip()}))


def flows_of(ovs, sdn):
    """Gom flow từ hai nguồn -> [{switch, owner, priority, match, actions, sig, features, text}]."""
    out = []
    managed = {d.get("switch") for d in (sdn or {}).get("devices", [])}
    for f in (ovs or {}).get("flows", []):
        if f["switch"] in managed:
            continue
        ck = _cookie(f.get("cookie"))
        owner = "intent" if ck >> 56 == COOKIE_INTENT else "nen" if ck in SYSTEM_COOKIES else "khong_ro"
        out.append(_item("ovs", f["switch"], owner, f["priority"], f.get("match") or "", f.get("actions") or "", ck))
    for f in (sdn or {}).get("flows", []):
        owner = {"base": "nen", "intent": "intent", "onos": "onos"}.get(f.get("owner"), "khong_ro")
        app = f.get("app") or ""
        if app in SYSTEM_APPS:
            owner = "nen"
        elif owner == "onos" and app and not app.startswith("org.onosproject.core") and not re.match(r"org\.onosproject\.(lldp|arp|net|provider)", app):
            owner = "onos_app:" + app
        out.append(_item("onos", f.get("switch"), owner, f.get("priority") or 0, f.get("match") or "", f.get("actions") or "", None))
    return out


def _item(src, sw, owner, prio, match, actions, ck):
    """Mô tả một flow để phát hiện flow lạ: chữ ký, đặc trưng, chuỗi hiển thị"""
    act = _action_kind(actions)
    sig = f"{src}|{owner}|{prio}|{_fields(match)}|{act}"
    feats = [float(prio) / 65535, float(len([x for x in match.split(",") if x.strip()])), float(act == "drop"),
             float("output" in act), float("controller" in act), float("normal" in act), float(ck == 0) if ck is not None else 0.5]
    return {"source": src, "switch": sw, "owner": owner, "priority": prio, "match": match, "actions": actions, "sig": sig,
            "features": feats, "text": f"{sw}: priority={prio}, {match or 'mọi gói'} → {actions or 'drop'}"}


def ports_of(ovs, host_ports):
    """Cổng KHÔNG nối host mà có tag VLAN (cổng giữa các switch thường là trunk, không tag); bỏ cổng hệ thống tự cách ly vì thiết bị cắm vào chờ duyệt."""
    out = []
    for p in (ovs or {}).get("ports", []):
        if p.get("tag") is not None and not p.get("host") and not p.get("held") and p["port"] not in host_ports and "-eth" in p["port"]:
            out.append({"port": p["port"], "tag": p["tag"], "sig": f"porttag|{p['port']}|{p['tag']}",
                        "text": f"Cổng {p['port']} (nối giữa các switch) bị gắn tag VLAN {p['tag']}"})
    return out


def scan(st, key, topo=None, force=False):
    """Một lượt: đọc flow / cổng, học mẫu, chấm điểm lạ -> {items, snapshots, flows}."""
    if not ai.on("GS04"):
        return {"done": False, "reason": "GS04 đang tắt"}
    _cycle[0] += 1
    if not force and (_cycle[0] - 1) % max(1, int(ai.get("GS04", "every", 4))) != 0:
        return {"done": False, "reason": "chưa tới lượt"}
    if "flow_dump" not in st.get("ops", []):
        return {"done": False, "reason": "netlab-agent chạy code cũ (chưa có lệnh flow_dump): sudo systemctl restart netlab-agent"}
    hosts = (topo or {}).get("hosts", {})
    host_ports = {h.get("port") for h in hosts.values() if h.get("port")}
    if not hosts or len(host_ports) < 0.9 * len(hosts):
        return {"done": False, "reason": "Chưa đọc được sơ đồ mạng đang chạy (cổng nối máy) nên chưa phân biệt được cổng access với cổng nối switch"}
    ovs = agent.call_agent({"op": "flow_dump"}, timeout=60)
    sdn = None
    if st.get("switch") == "onos" and "sdn_view" in st.get("ops", []):
        try:
            sdn = agent.call_agent({"op": "sdn_view"}, timeout=30)
        except Exception:
            sdn = None
    flows = flows_of(ovs, sdn)
    ports = ports_of(ovs, host_ports)
    mem = state_get(f"unmanaged:{key}", {}) or {}
    counts, n = mem.get("counts", {}), mem.get("n", 0)
    base = mem.get("base", [])
    items = []
    forest = None
    if n >= MIN_SNAPSHOTS and len(base) >= 20:
        try:
            from sklearn.ensemble import IsolationForest
            forest = IsolationForest(n_estimators=60, random_state=0).fit(base[-1000:])
            ref = sorted(forest.score_samples(base[-1000:]))
            lo, med = ref[0], ref[len(ref) // 2]
        except Exception:
            forest = None
    seen_now = set()
    for f in flows + ports:
        seen_now.add(f["sig"])
        if f.get("owner") in ("intent", "nen") or n < MIN_SNAPSHOTS:
            continue
        rarity = 1.0 - min(counts.get(f["sig"], 0) / max(n, 1), 1.0)
        iso = 0.5
        if forest is not None and "features" in f:
            s = float(forest.score_samples([f["features"]])[0])
            iso = min(1.0, max(0.0, (med - s) / max(med - lo, 1e-6)))
        score = 0.6 * rarity + 0.4 * iso
        if rarity >= 0.8 and score >= 0.6:
            sev = "medium" if ("drop" in (f.get("actions") or "drop").lower() and "features" in f) or f.get("priority", 0) >= 30000 \
                or "tag" in f else "low"
            items.append({"text": f["text"], "severity": sev, "score": round(score, 2), "rarity": round(rarity, 2),
                          "owner": f.get("owner", "port"), "sig": f["sig"], "switch": f.get("switch") or f.get("port")})
    for sig in seen_now:
        counts[sig] = counts.get(sig, 0) + 1
    base = (base + [f["features"] for f in flows if counts.get(f["sig"], 0) / (n + 1) >= 0.5])[-2000:]
    state_set(f"unmanaged:{key}", {"counts": counts, "n": n + 1, "base": base})
    keep = set()
    for it in items:
        k = f"unmanaged:{key}:{it['sig']}"
        keep.add(k)
        alerts.raise_alert(key, "unmanaged", "unmanaged", f"Cấu hình lạ ngoài phạm vi intent (không tự xóa): {it['text']}",
                           "warning" if it["severity"] == "medium" else "info", k, device=it.get("switch"))
    alerts.resolve_missing(f"unmanaged:{key}:", keep)
    res = {"done": True, "time": time.time(), "items": items[:30], "snapshots": n + 1, "flows": len(flows), "ports": len(ports),
           "learning": n + 1 < MIN_SNAPSHOTS}
    with _lock:
        _last[key] = res
    return res


def view(key):
    """Kết quả quét flow lạ gần nhất của mạng"""
    with _lock:
        return _last.get(key)
