import json
import time
from pathlib import Path

from . import lifecycle
from .adapters import agent
from .adapters.router import WAN_LABELS
from .errors import IBNError
from .intent import summarize
from .fulfillment.translation.policy import lan_new_hosts, lan_switch
from .nms import onboarding
from .ssot import store
from .ssot.audit import audit
from .ssot.network_model import network_label, read_live_state, running_network

FILE = Path(__file__).with_name("default_config.json")
SETTLE_S = 12


def load():
    """Bản cấu hình mặc định: mạng, phiên bản lúc lưu, giờ lưu, danh sách intent"""
    try:
        return json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise IBNError(500, f"Không đọc được bản cấu hình mặc định: {e}")


def _named(intent):
    """Intent kèm câu tóm tắt để hiển thị"""
    return {**intent, "summary": summarize(intent["type"], intent["params"])}


def _shape_text(p):
    """Mức làm xấu của một đường WAN viết thành câu ngắn"""
    parts = [f"{t} {p[k]}{u}" for k, t, u in (("delay", "trễ", ""), ("jitter", "jitter", ""), ("loss", "mất gói", "%")) if p.get(k)]
    return ", ".join(parts) or "không đổi"


def network_changes(doc, intents):
    """Mạng đang chạy khác lúc lưu bản mặc định ở đâu: dây đang ngắt, đường WAN đang bị làm xấu, thiết bị thêm sau"""
    st, key, why = running_network()
    live = read_live_state()
    if why or key != doc["network"] or not live:
        return {"running": False, "links": [], "wans": [], "extra": []}
    data = [(x["source"], x["target"]) for x in live.get("links", []) if x.get("kind") != "control" and not x.get("up", True)]
    now = agent.call_agent({"op": "wan_changed"}, timeout=30) if "wan_changed" in st.get("ops", []) else {}
    wans, cut = now.get("wans", []), {}
    for a, b in [*(tuple(x) for x in now.get("links", [])), *data]:
        cut.setdefault(frozenset((a, b)), (a, b))
    made = {n for i in intents if i["type"] == "lan" for n in [*lan_new_hosts(i["params"]), lan_switch(i["params"])]}
    extra = [n["id"] for n in live.get("nodes", []) if n.get("type") != "controller" and n["id"] not in {*doc["nodes"], *made}]
    waiting = [f"switch {x['serial']} (chờ duyệt, cắm vào {x['parent']})" for x in onboarding.waiting(key)]
    return {"running": True, "links": [{"a": a, "b": b} for a, b in cut.values()], "extra": sorted(extra) + waiting,
            "wans": [{"site": w["site"], "wan": w["wan"], "label": WAN_LABELS.get(w["wan"], w["wan"]), "text": _shape_text(w["shaping"])} for w in wans]}


def _repair(user, net):
    """Nối lại dây đang ngắt, trả đường WAN về thông số ban đầu -> (việc đã làm, lỗi)"""
    jobs = [(f"Nối lại dây {x['a']} ↔ {x['b']}", {"op": "link", "a": x["a"], "b": x["b"], "up": True}) for x in net["links"]]
    jobs += [(f"Trả đường {x['label']} của {x['site']} về như cũ", {"op": "wan_impair", "site": x["site"], "wan": x["wan"], "reset": True})
             for x in net["wans"]]
    done, errors = [], []
    for text, payload in jobs:
        try:
            agent.call_agent(payload)
        except IBNError as e:
            errors.append(f"{text}: {e.detail}")
            audit(user, "network", "Khôi phục mặc định", errors[-1], result="error")
            continue
        done.append(text)
        audit(user, "network", "Khôi phục mặc định", text)
    return done, errors


def preview():
    """So mạng đang chạy với bản mặc định: intent nào thêm lại, bỏ, đổi; dây nào đang ngắt; WAN nào bị làm xấu; thiết bị nào thêm sau"""
    doc = load()
    intents, rid = store.current_intents(doc["network"])
    d = store.diff(intents, doc["intents"])
    net = network_changes(doc, intents)
    return {
        "network": doc["network"],
        "label": network_label(doc["network"]),
        "revision": doc["revision"],
        "saved_at": doc["saved_at"],
        "total": len(doc["intents"]),
        "current": rid,
        "same": not any(d.values()) and not net["links"] and not net["wans"],
        "same_intents": not any(d.values()),
        "net": net,
        "diff": {"added": [_named(i) for i in d["added"]], "removed": [_named(i) for i in d["removed"]],
                 "changed": [{**c, "before": _named(c["before"]), "after": _named(c["after"])} for c in d["changed"]]},
    }


def restore(user, current):
    """Nối lại dây, xóa mức làm xấu WAN, đưa cấu hình intent về bản mặc định và áp dụng ngay; current: phiên bản lúc người dùng xem trước"""
    doc = load()
    intents, rid = store.current_intents(doc["network"])
    if rid != current:
        raise IBNError(409, f"Cấu hình vừa đổi sang phiên bản #{rid} sau khi bạn xem trước. Hãy xem lại rồi xác nhận.")
    changed = any(store.diff(intents, doc["intents"]).values())
    net = network_changes(doc, intents)
    if not changed and not net["links"] and not net["wans"]:
        raise IBNError(400, "Mạng đang giống bản mặc định, không có gì để khôi phục.")
    done, errors = _repair(user, net)
    out = {"summary": "Khôi phục mặc định"}
    if changed:
        if any(x.startswith("Nối lại") for x in done):
            time.sleep(SETTLE_S)
        out = lifecycle.restore(user, doc["network"], doc["intents"], f"Khôi phục mặc định (bản lưu từ phiên bản #{doc['revision']})")
    return {**out, "repaired": done, "repair_errors": errors, "extra": net["extra"]}
