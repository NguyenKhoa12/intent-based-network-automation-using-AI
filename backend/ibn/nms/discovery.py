import json
import os
import time

from ..adapters import agent
from ..errors import IBNError
from ..ssot import alerts, sites
from ..ssot.db import db
from ..ssot.network_model import check_key, running_network

INTERVAL = float(os.environ.get("DISCOVERY_INTERVAL", "30"))
CACHE_SECONDS = 15
LOST_SECONDS = 24 * 3600
KEEP_DAYS = 30
KINDS = {"SWITCH": "Switch", "ROUTER": "Router"}
NOT_SDN = ("Mạng đang chạy không dùng controller SDN: chỉ phát hiện được switch chưa khai báo khi switch nối vào "
           "controller ONOS.")
_cache = {"key": None, "run": None, "time": 0.0, "data": None}
_state = {"last": 0.0}


def _inventory(st, key, fresh=False):
    """Kết quả op sdn_inventory của mạng đang chạy (giữ CACHE_SECONDS giây)."""
    if "sdn_inventory" not in (st.get("ops") or []):
        raise IBNError(503, "Dịch vụ netlab-agent đang chạy code cũ (chưa có lệnh sdn_inventory): chạy "
                            "sudo systemctl restart netlab-agent trong máy ảo.")
    now = time.time()
    if (not fresh and _cache["data"] is not None and _cache["key"] == key and _cache["run"] == st.get("run_id")
            and now - _cache["time"] < CACHE_SECONDS):
        return _cache["data"]
    data = agent.call_agent({"op": "sdn_inventory"}, timeout=30)
    _cache.update(key=key, run=st.get("run_id"), time=now, data=data)
    return data


def _save(key, devices, now):
    """Ghi lần đầu / lần cuối thấy các thiết bị đang nối controller, bỏ bản ghi quá KEEP_DAYS -> {mã: bản ghi}."""
    with db() as c:
        for d in devices:
            if d.get("available") and d.get("id"):
                c.execute("INSERT INTO unregistered_devices(network, device, info, first_seen, last_seen) VALUES (?, ?, ?, ?, ?) "
                          "ON CONFLICT(network, device) DO UPDATE SET info = excluded.info, last_seen = excluded.last_seen",
                          (key, d["id"], json.dumps(d, ensure_ascii=False), now, now))
        c.execute("DELETE FROM unregistered_devices WHERE last_seen < ?", (now - KEEP_DAYS * 86400,))
        rows = c.execute("SELECT * FROM unregistered_devices WHERE network = ?", (key,)).fetchall()
    return {r["device"]: dict(r) for r in rows}


def _links_of(row):
    """Liên kết lần cuối thấy của một bản ghi lịch sử."""
    try:
        return (json.loads(row.get("info") or "{}") or {}).get("links") or []
    except (ValueError, AttributeError):
        return []


def _items(key, data, hist, now):
    """Ghép kết quả ONOS với lịch sử -> thiết bị đang nối controller và thiết bị mất kết nối trong LOST_SECONDS."""
    try:
        nodes = sites.site_map(key)["nodes"]
    except Exception:
        nodes = {}
    out = []
    for d in data.get("devices") or []:
        h = hist.get(d.get("id")) or {}
        if d.get("available"):
            status, last = "connected", now
        elif h and now - h["last_seen"] <= LOST_SECONDS:
            status, last = "lost", h["last_seen"]
        else:
            continue
        links = d.get("links") or (_links_of(h) if status == "lost" else []) or []
        at = next((x for x in links if x.get("direct")), links[0] if links else None)
        switch = at["switch"] if at else None
        out.append({**{k: d.get(k) for k in ("id", "type", "mfr", "hw", "sw", "serial", "driver", "address", "protocol", "desc")},
                    "kind_label": KINDS.get(d.get("type"), "Thiết bị"), "status": status, "links": links, "switch": switch,
                    "site": nodes.get(switch) if switch else None, "first_seen": h.get("first_seen", now), "last_seen": last})
    return out


def _collect(st, key, fresh=False, now=None):
    """Đọc ONOS qua netlab-agent, ghi lịch sử -> (kết quả agent, thiết bị chưa khai báo)."""
    data = _inventory(st, key, fresh)
    now = now or time.time()
    hist = _save(key, data.get("devices") or [], now)
    return data, _items(key, data, hist, now)


def _where(link):
    """Vị trí cắm theo liên kết ONOS dò được (LLDP)."""
    if link.get("direct"):
        return f"cắm vào cổng {link['iface']} của {link['switch']}"
    return f"thông tới cổng {link['iface']} của {link['switch']} qua switch khác"


def message(it):
    """Nội dung cảnh báo của một thiết bị chưa khai báo đang nối controller."""
    facts = [x for x in (it.get("desc"), " ".join(x for x in (it.get("hw"), it.get("sw")) if x),
                         f"địa chỉ {it['address']}" if it.get("address") else None) if x]
    where = "; ".join(_where(x) for x in it["links"][:3]) or "chưa thấy nối với switch nào của mạng"
    return (f"{it['kind_label']} chưa khai báo nối vào controller ONOS: {it['id']}"
            + (f" ({', '.join(facts)})" if facts else "") + f", {where} — không có trong sơ đồ mạng nên hệ thống không "
            "cấu hình; hợp lệ thì khai báo vào sơ đồ, không thì ngắt khỏi mạng")


def view(key, fresh=False, user=None):
    """Thiết bị chưa khai báo của mạng key trong phạm vi tài khoản được xem (Hạ tầng › Thiết bị)."""
    key = check_key(key)
    out = {"network": key, "running": False, "items": [], "note": None, "time": None}
    st, run_key, why = running_network()
    if key != run_key:
        out["note"] = why or "Mạng này không chạy."
        return out
    out["running"] = True
    if st.get("switch") != "onos":
        out["note"] = NOT_SDN
        return out
    try:
        data, items = _collect(st, key, fresh)
    except IBNError as e:
        out["note"] = e.detail
        return out
    codes = sites.view_scope(user) if user else None
    out.update(time=data.get("time"), items=[it for it in items if codes is None or it["site"] in codes])
    return out


def scan(now=None):
    """Vòng nền: thiết bị nối vào controller mà không có trong sơ đồ -> mở cảnh báo; rời đi hoặc đã khai báo -> đóng"""
    now = now or time.time()
    if INTERVAL <= 0 or now - _state["last"] < INTERVAL:
        return None
    _state["last"] = now
    st, key, why = running_network()
    if why:
        return {"skipped": why}
    prefix = f"discovery:{key}:"
    if st.get("switch") != "onos":
        alerts.resolve_missing(prefix, set(), now)
        return {"skipped": NOT_SDN}
    if "sdn_inventory" not in (st.get("ops") or []):
        return {"skipped": "netlab-agent chưa có lệnh sdn_inventory"}
    try:
        _, items = _collect(st, key, fresh=True, now=now)
    except IBNError as e:
        return {"skipped": e.detail}
    keep = set()
    for it in items:
        if it["status"] == "connected":
            akey = prefix + it["id"]
            keep.add(akey)
            alerts.raise_alert(key, "discovery", "rogue", message(it), "warning", akey, device=it["switch"], detail=it,
                               run_id=st.get("run_id"), t=now)
            alerts.attach_device(akey, key, it["switch"])
    alerts.resolve_missing(prefix, keep, now)
    return {"unregistered": len(keep), "lost": sum(1 for it in items if it["status"] == "lost")}
