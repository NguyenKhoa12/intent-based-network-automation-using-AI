import time

from .. import config
from ..adapters import agent, fabric
from ..fulfillment.ingestion.parser import SHOWN_EXAMPLES
from ..fulfillment.translation.policy import lan_addresses, lan_members, lan_new_hosts, lan_switch
from ..intent import TYPE_LABELS, natural_key, summarize
from ..ssot import requests, runtime, store
from ..ssot.network_model import LEGACY, file_examples, file_gone, file_network_ids, network_label, running_key
from . import actions, compliance
from . import sdwan as sdwan_assurance

_ORDER = ["violated", "degraded", "unknown", "unverified", "compliant"]


def _count(intents):
    """Đếm intent theo loại"""
    by = {"lan": 0, "vlan": 0, "block": 0, "sdwan": 0, "qos": 0, "route": 0, "acl": 0, "allow": 0}
    for i in intents:
        by[i["type"]] = by.get(i["type"], 0) + 1
    return by


def network_list(st):
    """Mọi mạng có thể có cấu hình: mạng từ file, mạng đã có intent, mạng đang chạy — kèm số intent."""
    rkey = running_key(st)
    keys = file_network_ids()
    stored = store.network_summaries()
    keys += [k for k in stored if k not in keys and not file_gone(k)]
    if rkey and rkey not in keys:
        keys.append(rkey)
    out = []
    for k in keys:
        s = stored.get(k, {"revision": None, "intents": []})
        if k == LEGACY and not s["intents"]:
            continue
        out.append({
            "key": k,
            "label": network_label(k),
            "running": k == rkey,
            "revision": s["revision"],
            "total": len(s["intents"]),
            "enabled": sum(1 for i in s["intents"] if i["enabled"]),
            "types": _count(s["intents"]),
        })
    return out


def _differs(a, b):
    """Intent trong phiên bản hiện tại khác bản đang chạy trên mạng (chưa áp dụng thay đổi)?"""
    return b is None or any(a.get(f) != b.get(f) for f in ("type", "params", "enabled"))


def _last_verify(key, run_id):
    """Lần kiểm chứng gần nhất (mọi nguồn) trên lần chạy mạng hiện tại."""
    last = runtime.verify_runs(key, limit=1)
    return last[0] if last and last[0]["run_id"] == run_id else None


def _assurance(ns, ref, rid, items, net_drift, last_verify=None):
    """Khối tóm tắt Assurance của mạng đang chạy."""
    checked = bool(ns and ns["drift"] is not None)
    states = [i["compliance"]["state"] for i in items if i["compliance"]]
    if any(d["severity"] == "high" for d in net_drift):
        states.append("violated")
    elif net_drift:
        states.append("degraded")
    if checked:
        states.append("compliant")
    overall = min(states, key=_ORDER.index) if states else "unknown"
    now = time.time()
    return {
        "interval": config.ASSURANCE_INTERVAL,
        "auto_fix": actions.auto_fix_enabled(),
        "auto_rollback": config.AUTO_ROLLBACK,
        "confirm": config.ASSURANCE_CONFIRM,
        "max_fixes": config.ASSURANCE_MAX_FIXES,
        "window": config.ASSURANCE_WINDOW,
        "deployed": ref[1] if ref else None,
        "pending": bool(ref) and ref[1] != rid,
        "checked_at": ns["checked_at"] if ns else None,
        "error": ns["error"] if ns else None,
        "drift": net_drift,
        "drift_total": len(ns["drift"] or []) if ns else 0,
        "state": overall,
        "state_label": compliance.STATES[overall],
        "fixes": [t for t in (ns["fixes"] if ns else []) if now - t < config.ASSURANCE_WINDOW],
        "alert": ns["alert"] if ns else None,
        "alert_at": ns["alert_at"] if ns else None,
        "verify_interval": config.ASSURANCE_VERIFY_INTERVAL,
        "verified_at": ns["verified_at"] if ns else None,
        "last_verify": last_verify,
        "verify_alert": ns["verify_alert"] if ns else None,
        "verify_alert_at": ns["verify_alert_at"] if ns else None,
        "ai": _ai_assurance(ns["network"] if ns else None),
    }


def _ai_assurance(key):
    """Phần AI của khối Assurance: chẩn đoán nguyên nhân khi kiểm chứng không đạt (KP01), nguồn gốc lệch gần nhất"""
    if not key:
        return None
    out = {}
    try:
        from . import diagnose, drift_cause, unmanaged
        out["diagnosis"] = diagnose.last(key)
        last = drift_cause.recent(key, 1)
        out["drift_cause"] = last[0] if last else None
        out["unmanaged"] = unmanaged.view(key)
    except Exception as e:
        out["error"] = str(e)
    return out


def _add_paths(st, key, items):
    """Intent SD-WAN đang áp dụng: thêm đường đang dùng từng chi nhánh, gộp trạng thái SLA vào trạng thái tuân thủ."""
    applied = [i for i in items if i["type"] == "sdwan" and i["status"] == "applied"]
    if not applied:
        return
    views = sdwan_assurance.paths_view(st, key, applied)
    for i in applied:
        i["paths"] = views.get(i["id"], [])
        state, reasons = sdwan_assurance.sla_state(i["paths"])
        c = i["compliance"]
        if state and (c["state"] == "unknown" or _ORDER.index(state) < _ORDER.index(c["state"])):
            c.update(state=state, label=compliance.STATES[state])
        c["reasons"] = c["reasons"] + reasons


def state_view(network=None):
    """Trạng thái intent của một mạng (bỏ trống = mạng đang chạy, không có thì mạng đầu tiên)."""
    st = agent.status()
    rkey = running_key(st)
    networks = network_list(st)
    key = network or rkey or (networks[0]["key"] if networks else None)
    intents, rid = store.current_intents(key) if key else ([], None)
    rt = runtime.runtime_all()
    waiting = {}
    for q in requests.query(key, "pending") if key else []:
        if q["op"] in ("update", "delete") and q["args"].get("id"):
            waiting.setdefault(q["args"]["id"], {"id": q["id"], "op": q["op"], "summary": q["summary"], "username": q["username"]})
    running = bool(key and key == rkey)
    run_id = st.get("run_id") if running else None
    ref = compliance.deployed(st, key) if running else None
    on_net_by_id = {i["id"]: i for i in ref[0]} if ref else None
    ns = runtime.network_state(key) if ref else None
    checked = bool(ns and ns["drift"] is not None)
    per, net_drift = compliance.attribute(compliance.describe_all(ns["drift"] if checked else [], ref[0] if ref else []),
                                          ref[0] if ref else [])
    try:
        from ..ssot import sites as site_store
        smap = site_store.site_map(key) if key else None
        site_codes = site_store.intent_codes(intents, smap) if smap and smap["codes"] else {}
    except Exception as e:
        print(f"[sites] intent: {e}", flush=True)
        site_codes = {}
    gaps = compliance.live_gaps(intents) if running else {}
    items = []
    for i in intents:
        r = rt.get(i["id"])
        on_net = bool(run_id and r and r["run_id"] == run_id)
        pending = bool(on_net and i["enabled"] and on_net_by_id is not None and _differs(i, on_net_by_id.get(i["id"])))
        status = "disabled" if not i["enabled"] else (r["status"] if on_net and not pending else "not_applied")
        items.append({
            **i,
            "type_label": TYPE_LABELS.get(i["type"], i["type"]),
            "summary": summarize(i["type"], i["params"]),
            "status": status,
            "pending": pending,
            "sites": site_codes.get(i["id"]),
            "request": waiting.get(i["id"]),
            "message": r["message"] if on_net else None,
            "commands": r["commands"] if on_net else [],
            "applied_at": r["applied_at"] if on_net else None,
            "verify": r["verify"] if on_net else None,
            "compliance": compliance.intent_state(status, r["message"], per.get(i["id"], []), r["verify"], checked,
                                                  gaps.get(i["id"], ((), ()))[0])
            if status in ("applied", "failed") else None,
        })
        if items[-1]["compliance"]:
            items[-1]["compliance"]["reasons"] += gaps.get(i["id"], ((), ()))[1]
    if running:
        _add_paths(st, key, items)

    vlans = {}
    for i in items:
        if i["type"] not in ("vlan", "lan") or not i["enabled"]:
            continue
        p = i["params"]
        v = vlans.setdefault(p["vlan_id"], {"vlanId": p["vlan_id"], "kind": i["type"], "name": "", "members": [], "intentIds": [], "statuses": []})
        v["name"] = v["name"] or p.get("name", "")
        members = p["hosts"] if i["type"] == "vlan" else lan_members(p)
        v["members"] = sorted(set(v["members"]) | set(members), key=natural_key)
        v["intentIds"].append(i["id"])
        v["statuses"].append(i["status"])
        if running and st.get("fabric"):
            v["vni"] = fabric.vni_of(p["vlan_id"])
        if i["type"] == "lan":
            v.update(
                subnet=p["subnet"],
                addresses=lan_addresses(p),
                newHosts=lan_new_hosts(p),
                newSwitch=lan_switch(p),
                switch=p["switch"],
            )
    return {
        "network_key": key,
        "network_label": network_label(key) if key else None,
        "is_running": running,
        "revision": rid,
        "network": {
            "available": st.get("available", False),
            "running": bool(rkey),
            "key": rkey,
            "name": st.get("name"),
            "label": network_label(rkey) if rkey else None,
            "switch": st.get("switch"),
            "reason": st.get("reason"),
        },
        "networks": networks,
        "intents": items,
        "vlans": [vlans[k] for k in sorted(vlans)],
        "types": TYPE_LABELS,
        "examples": (file_examples(key) if key else []) or SHOWN_EXAMPLES,
        "assurance": _assurance(ns, ref, rid, items, net_drift, _last_verify(key, run_id)) if running else None,
        "approval": {"required": requests.required(config.APPROVAL_REQUIRED),
                     "pending": requests.count_pending(key) if key else 0},
    }


def assurance_summary():
    """Tóm tắt Assurance của mạng đang chạy cho chuông cảnh báo (gọn, hỏi thường xuyên được)."""
    st = agent.status()
    key = running_key(st)
    ns = runtime.network_state(key) if key else None
    on = bool(ns and ns["run_id"] == st.get("run_id"))
    return {
        "running": bool(key),
        "network_key": key,
        "network_label": network_label(key) if key else None,
        "interval": config.ASSURANCE_INTERVAL,
        "auto_fix": actions.auto_fix_enabled(),
        "checked_at": ns["checked_at"] if on else None,
        "drift_total": len(ns["drift"] or []) if on else 0,
        "alert": ns["alert"] if on else None,
        "alert_at": ns["alert_at"] if on else None,
        "verify_interval": config.ASSURANCE_VERIFY_INTERVAL,
        "verified_at": ns["verified_at"] if on else None,
        "verify_alert": ns["verify_alert"] if on else None,
        "verify_alert_at": ns["verify_alert_at"] if on else None,
        "approval_pending": requests.count_pending(),
    }
