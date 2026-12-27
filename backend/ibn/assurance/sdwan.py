import threading
import time

from .. import config
from ..adapters import agent
from ..ai import models as ai_models
from ..ai import settings as ai
from ..errors import IBNError
from ..fulfillment.orchestration.orchestrator import LOCK, apply_revision, balance_ok
from ..fulfillment.translation import sdwan, sdwan_gate, sdwan_ml
from ..ssot import runtime, wan
from ..ssot.audit import audit
from ..ssot.db import db
from ..ssot.network_model import live_topo, network_label, read_live_state, running_key, running_network
from . import actions, compliance, monitoring

ACTION = "Chuyển đường SD-WAN"
OLD_AGENT = ("Dịch vụ netlab-agent đang chạy code cũ (chưa có lệnh SD-WAN). "
             "Khởi động lại: sudo systemctl restart netlab-agent")
NO_SDWAN = ("Mạng đang chạy không có SD-WAN (router biên các site và đường WAN): netlab-agent cần dựng mạng enterprise6 "
            "(topos/enterprise6.py, tham số --network enterprise6:enterprise6 trong netlab-agent.service).")
_alerts = {}
_cycles = [0]
_shadow_last = {}


def _with_mos(sample):
    """Bản ghi đo một đường kèm điểm MOS thoại ước lượng từ độ trễ, jitter, mất gói (khi đường thông)"""
    from .health import mos_of
    if not sample or not sample.get("up"):
        return sample
    return {**sample, "mos": mos_of(sample.get("latency"), sample.get("jitter"), sample.get("loss"))}


def _choose_args():
    """Tham số chống dao động khi chọn đường SD-WAN"""
    return {"confirm": config.SDWAN_CONFIRM, "recover": config.SDWAN_RECOVER, "hold": config.SDWAN_HOLD,
            "window": config.SDWAN_WINDOW}


def _recent(times, item, link):
    """Số lần chính sách này đổi đường gần đây ở một cặp site, không tính các lần trước khi người dùng sửa chính sách"""
    edited = item.get("updated_at") or 0
    return sum(t > edited for t in times.get((item["id"], link), ()))


def _damp(d, item, history, current, times, link):
    """Hãm chuyển qua lại cho quyết định của luật"""
    return sdwan.damp(d, item["params"], history, current, _recent(times, item, link), config.SDWAN_FLAP_MAX, config.SDWAN_FLAP_WINDOW,
                      config.SDWAN_WINDOW)


def _sdwan_network():
    """(trạng thái netlab-agent, khóa mạng, mô hình SD-WAN) của mạng đang chạy; không có -> IBNError kèm lý do."""
    st, key, why = running_network()
    if why:
        raise IBNError(400, why)
    if not st.get("sdwan"):
        raise IBNError(400, NO_SDWAN)
    if "measure_wan" not in st.get("ops", []) or "route_get" not in st.get("ops", []):
        raise IBNError(503, OLD_AGENT)
    model = (live_topo() or {}).get("sdwan")
    if not model:
        raise IBNError(503, "Chưa đọc được trạng thái mạng SD-WAN (runner.py chưa ghi trạng thái hoặc chạy code cũ).")
    return st, key, model


def _pairs(st, key, model):
    """Cặp hai chi nhánh cần đo thêm: cặp của các chính sách SD-WAN đang áp dụng"""
    if "sdwan_pairs" not in (st.get("features") or []):
        return []
    _, _, items = _deployed_policies(st, key)
    hub, out = model["hub"], []
    for i in items:
        for a, b in sdwan.target_links(i["params"], model):
            if hub not in (a, b) and [a, b] not in out:
                out.append([a, b])
    return out


def _measure(st, key, model, count=None):
    """Đo SLA mọi đường (chi nhánh – trụ sở và cặp chi nhánh của chính sách), lưu vào SSoT theo tên đường liên kết"""
    resp = monitoring.measure_wan(count or config.SDWAN_PROBES, _pairs(st, key, model))
    now = time.time()
    hub = model["hub"]
    rows = [{**r, "site": sdwan.link_id(r["site"], r.get("peer") or hub, hub)} for r in resp.get("results", [])]
    with db() as c:
        wan.add_samples(c, key, st.get("run_id"), now, rows)
        _cycles[0] += 1
        if _cycles[0] % 500 == 1:
            wan.prune(c, now)
    return resp, now


def measure(user, count=None):
    """Người dùng bấm "Đo ngay": đo, lưu, ghi nhật ký, rồi đánh giá chọn đường như một vòng tự động."""
    st, key, model = _sdwan_network()
    label = network_label(key)
    try:
        resp, now = _measure(st, key, model, count)
    except IBNError as e:
        audit(user, "sdwan", "Đo SLA đường WAN", f"[{label}] lỗi: {e.detail}", result="error")
        raise
    res = resp.get("results", [])
    up = sum(1 for r in res if r["up"])
    audit(user, "sdwan", "Đo SLA đường WAN", f"[{label}] {up}/{len(res)} đường hoạt động, {resp.get('duration_ms')} ms",
          result="ok" if up == len(res) else "error")
    return {**resp, "time": now, "evaluate": evaluate(st, key, model, now, user)}


def _deployed_policies(st, key):
    """(intent của phiên bản đã triển khai, id phiên bản, intent SD-WAN đang áp dụng trên lần chạy này)."""
    ref = compliance.deployed(st, key)
    if not ref:
        return [], None, []
    intents, rid = ref
    rt = runtime.runtime_all()
    run_id = st.get("run_id")
    items = [i for i in intents if i["enabled"] and i["type"] == "sdwan"
             and rt.get(i["id"], {}).get("run_id") == run_id and rt[i["id"]]["status"] == "applied"]
    return intents, rid, items


def _shadow(key, run_id, item, site, row, rule, ml, now):
    """SW01 chế độ bóng: mô hình học máy quyết định khác quy tắc -> ghi bảng sdwan_shadow"""
    k = (key, item["id"], site, ml["wan"], ml["switch"])
    if now - _shadow_last.get(k, 0) < 60:
        return
    _shadow_last[k] = now
    with db() as c:
        c.execute("INSERT INTO sdwan_shadow(time, network, run_id, intent_id, site, current, rule_wan, ml_wan, prob, reason) "
                  "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                  (now, key, run_id, item["id"], site, row["wan"], rule["wan"] if rule else None, ml["wan"],
                   (ml.get("probs") or {}).get(row["wan"]), ml["reason"]))


def decisions(st, key, model, now):
    """Các (intent, cặp site) cần đổi đường theo số đo hiện có -> (intent, phiên bản, [quyết định])."""
    intents, rid, items = _deployed_policies(st, key)
    if not items:
        return intents, rid, []
    run_id, hub = st.get("run_id"), model["hub"]
    cur, hist = wan.paths(key, run_id), wan.recent(key, run_id)
    mode = ai.get("SW01", "mode", "shadow")
    times = wan.switch_times(key, run_id, now - config.SDWAN_FLAP_WINDOW)
    out = []
    for i in items:
        for a, b in sdwan.target_links(i["params"], model):
            link = sdwan.link_id(a, b, hub)
            row = cur.get((i["id"], link))
            if not row:
                continue
            args = (i["params"], model, a, sdwan.history_of(hist, model, a, b), row["wan"], row["since"], now)
            if sdwan.is_balance(i["params"]) and balance_ok(st):
                d = sdwan.choose_balance(*args, **_choose_args(), peer=b)
            else:
                d = sdwan.choose(*args, **_choose_args(), peer=b)
                if mode in ("shadow", "ml"):
                    try:
                        limits = {**_choose_args(), "prob": ai.get("SW01", "prob", 0.7), "peer": b}
                        dm = sdwan_gate.choose(d, *args, **limits) if ai.get("SW01", "when", "flex") == "flex" else sdwan_ml.choose_ml(*args, **limits)
                    except Exception as e:
                        print(f"[ai] SW01: {e}", flush=True)
                        dm = None
                    if mode == "ml" and dm:
                        d = dm
                    elif mode == "shadow" and dm and dm.get("chooser") == "ml":
                        _shadow(key, run_id, i, link, row, d, dm, now)
            if d and d.get("chooser", "rule") == "rule":
                d = _damp(d, i, args[3], row["wan"], times, link)
            if d and d["switch"] and d["wan"] != row["wan"]:
                out.append({"intent": i, "site": link, "label": sdwan.link_label(link, hub), "from": row["wan"],
                            "to": d["wan"], "reason": d["reason"], "detected_at": d["detected_at"], "old": row,
                            "chooser": d.get("chooser", "rule")})
    return intents, rid, out


def shadow_summary(key, limit=300):
    """So quyết định của mô hình (chế độ bóng) với các lần quy tắc thật sự chuyển đường"""
    with db() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM sdwan_shadow WHERE network = ? ORDER BY time DESC LIMIT ?",
                                           (key, limit)).fetchall()]
    evs = wan.events(key, 1000)
    matched, recent = 0, []
    for r in rows:
        e = next((e for e in evs if e["intent_id"] == r["intent_id"] and e["site"] == r["site"] and e["to_wan"] == r["ml_wan"]
                  and r["time"] <= e["time"] <= r["time"] + 300), None)
        if e:
            matched += 1
        if len(recent) < 10:
            recent.append({**r, "rule_switched_after_s": round(e["time"] - r["time"], 1) if e else None})
    return {"decisions": len(rows), "matched": matched, "unmatched": len(rows) - matched, "recent": recent,
            "from": rows[-1]["time"] if rows else None, "to": rows[0]["time"] if rows else None}


def ml_switches(key, hub, limit=20):
    """Các lần SW01 thật sự đổi đường (chế độ học máy quyết định): tổng số, lần đầu, các lần gần nhất"""
    evs = [e for e in wan.events(key, 5000) if e.get("chooser") == "ml"]
    return {"total": len(evs), "ok": sum(e["result"] == "ok" for e in evs), "since": evs[-1]["time"] if evs else None,
            "recent": [{**e, "label": sdwan.link_label(e["site"], hub) if e.get("site") else None} for e in evs[:limit]]}


def _brief(d):
    """Chuỗi tóm tắt một lần chuyển đường SD-WAN"""
    return (f"#{d['intent']['id']} {sdwan.app_label(d['intent']['params']['app'])} {d.get('label') or d['site']}: "
            f"{sdwan.wan_label(d['from'])} → {sdwan.wan_label(d['to'])}")


def _alert(key, message):
    """Mở / đổi (message) hoặc đóng (None) cảnh báo SD-WAN của mạng; ghi nhật ký khi nội dung đổi."""
    if key in _alerts and _alerts[key] == message:
        return
    from ..ssot import alerts
    if message:
        audit(None, "sdwan", "Cần người quản trị xử lý", f"[{network_label(key)}] {message}", result="error")
        alerts.raise_alert(key, "sdwan", "sdwan", message, "warning", f"sdwan:{key}")
    else:
        alerts.resolve(f"sdwan:{key}")
    _alerts[key] = message


def evaluate(st, key, model, now, user=None):
    """Đánh giá chọn đường và chuyển đường nếu cần (xem đầu file)."""
    intents, rid, todo = decisions(st, key, model, now)
    if not todo:
        _alert(key, None)
        return {"switched": 0}
    if not actions.auto_fix_enabled():
        _alert(key, "Cần chuyển đường nhưng tự khắc phục đang tắt: " + "; ".join(f"{_brief(d)} ({d['reason']})" for d in todo))
        return {"switched": 0, "pending": [_brief(d) for d in todo]}
    if not LOCK.acquire(blocking=False):
        return {"switched": 0, "busy": True}
    try:
        return _switch(user, st, key, intents, rid, todo, now)
    finally:
        LOCK.release()


def _switch(user, st, key, intents, rid, todo, now):
    """Ghi đường mới, áp dụng lại phiên bản đã triển khai (chỉ phần luật thay đổi), kiểm chứng, ghi sự kiện."""
    run_id = st.get("run_id")
    with db() as c:
        for d in todo:
            wan.set_path(c, key, run_id, d["intent"]["id"], d["site"], d["to"], d["reason"], now)
    note = "; ".join(f"{_brief(d)} ({d['reason']})" for d in todo)
    ids = {d["intent"]["id"] for d in todo}
    res = apply_revision(user, st, key, rid, intents, action=ACTION, note=note, category="sdwan", moved=ids)
    bad = [f for f in res.get("failed", []) if f["id"] in ids]
    ok = bool(res.get("applied")) and not bad
    detail = None if ok else (res.get("reason") or "; ".join(f"#{f['id']}: {f['error']}" for f in bad))
    done = time.time()
    with db() as c:
        for d in todo:
            if not ok:
                o = d["old"]
                wan.set_path(c, key, run_id, d["intent"]["id"], d["site"], o["wan"], o["reason"], o["since"])
            wan.add_event(c, time=done, network=key, run_id=run_id, intent_id=d["intent"]["id"],
                          app=d["intent"]["params"]["app"], site=d["site"], from_wan=d["from"], to_wan=d["to"],
                          reason=d["reason"], detected_at=d["detected_at"], apply_ms=res.get("duration_ms"),
                          result="ok" if ok else "error", detail=detail, chooser=d.get("chooser", "rule"))
    verify = None
    if ok:
        _alert(key, None)
        try:
            verify = compliance.verify(user, sorted(ids), trigger="sdwan")
        except IBNError as e:
            verify = {"error": e.detail}
    else:
        _alert(key, f"Không chuyển đường được — {detail}")
    return {"switched": len(todo) if ok else 0, "changes": [_brief(d) for d in todo], "ok": ok, "error": detail,
            "apply_ms": res.get("duration_ms"), "verify": verify}


def cycle():
    """Một vòng SD-WAN tự động (luồng nền)."""
    try:
        st, key, model = _sdwan_network()
    except IBNError as e:
        return {"done": False, "reason": e.detail}
    try:
        resp, now = _measure(st, key, model)
    except IBNError as e:
        return {"done": False, "reason": e.detail}
    return {"done": True, "measured": len(resp.get("results", [])), **evaluate(st, key, model, now)}


def start_loop():
    """Chạy vòng SD-WAN trong luồng nền (backend gọi một lần khi khởi động)."""
    if config.SDWAN_INTERVAL <= 0:
        return None
    stop = threading.Event()

    def run():
        """Vòng đo WAN và chọn đường SD-WAN định kỳ"""
        while not stop.wait(config.SDWAN_INTERVAL):
            try:
                cycle()
            except Exception as e:
                print(f"[sdwan] lỗi: {e}")

    threading.Thread(target=run, name="sdwan", daemon=True).start()
    return stop


def paths_view(st, key, items, model=None):
    """Đường đang dùng của từng intent SD-WAN trên lần chạy mạng, kèm SLA đo được so với SLA của intent"""
    items = [i for i in items if i["type"] == "sdwan"]
    model = model if model is not None else (live_topo() or {}).get("sdwan")
    if not items or not model:
        return {}
    run_id, hub = st.get("run_id"), model["hub"]
    cur, hist = wan.paths(key, run_id), wan.recent(key, run_id, per_link=config.SDWAN_WINDOW + config.SDWAN_RECOVER)
    times = wan.switch_times(key, run_id, time.time() - config.SDWAN_FLAP_WINDOW)
    out = {}
    for i in items:
        rows = []
        for a, b in sdwan.target_links(i["params"], model):
            link = sdwan.link_id(a, b, hub)
            row = cur.get((i["id"], link))
            if not row:
                continue
            history = sdwan.history_of(hist, model, a, b)
            state = sdwan.path_state(i["params"], row["wan"], history, config.SDWAN_WINDOW)
            rows.append({"site": link, "a": a, "b": b, "label": sdwan.link_label(link, hub), "wan": row["wan"],
                         "wan_label": sdwan.wan_label(row["wan"]), "balance": "+" in row["wan"],
                         "reason": _kept_reason(i, model, a, b, history, row, state, times, link) or row["reason"],
                         "since": row["since"], "sla": state})
        out[i["id"]] = rows
    return out


def _kept_reason(item, model, a, b, history, row, state, times, link):
    """Vì sao vẫn ở đường đang dùng: đường kém nhưng không có đường nào hơn hẳn, hoặc đang hãm chuyển qua lại; None nếu đường đang đạt hoặc sắp chuyển"""
    held = 0 < config.SDWAN_FLAP_MAX <= _recent(times, item, link)
    if not state["measured"] or not held and (state["ok"] or state["bad"] < config.SDWAN_CONFIRM):
        return None
    p = item["params"]
    d = sdwan.decide(p, model, a, history, row["wan"], row["since"], time.time(), **_choose_args(), peer=b)
    d = _damp(d, item, history, row["wan"], times, link)
    return d["reason"] if d and not d["switch"] else None


def sla_state(paths):
    """Trạng thái tuân thủ theo SLA đo được của các đường đang dùng: (violated | degraded | compliant | None, lý do)."""
    measured = [p for p in paths if p["sla"]["measured"]]
    if not measured:
        return None, []
    down = [p for p in measured if not p["sla"]["up"]]
    bad = [p for p in measured if p["sla"]["up"] and not p["sla"]["ok"]]
    reasons = [f"{p.get('label') or p['site']} đi {p['wan_label']}: {p['sla']['why']}" for p in down + bad]
    return ("violated" if down else "degraded" if bad else "compliant"), reasons


def _link_switches():
    """{(router, loại WAN): (switch nhà mạng, liên kết đang lên?)} đọc từ trạng thái mạng đang chạy."""
    state = read_live_state() or {}
    wans = {n["id"]: n["wan"] for n in state.get("nodes", []) if n.get("wan")}
    out = {}
    for l in state.get("links", []):
        for r, sw in ((l["source"], l["target"]), (l["target"], l["source"])):
            if sw in wans:
                out[(r, wans[sw])] = (sw, l.get("up", True))
    return out


def overview():
    """Dữ liệu trang SD-WAN: các site, từng đường WAN (trạng thái liên kết, số đo gần nhất, thông số đang giả lập)"""
    st = agent.status()
    key = running_key(st)
    out = {
        "available": st.get("available", False), "running": bool(key), "network_key": key,
        "network_label": network_label(key) if key else None, "reason": st.get("reason"), "sdwan": False,
        "settings": {"interval": config.SDWAN_INTERVAL, "probes": config.SDWAN_PROBES, "confirm": config.SDWAN_CONFIRM,
                     "recover": config.SDWAN_RECOVER, "hold": config.SDWAN_HOLD, "window": config.SDWAN_WINDOW,
                     "auto_fix": actions.auto_fix_enabled()},
        "apps": {k: {"label": v["label"], "sla": v["sla"],
                     "match": ", ".join(f"{m['proto']} {m.get('port', '')}".strip() for m in v["match"]) or "mọi gói"}
                 for k, v in sdwan.APPS.items()},
    }
    model = (live_topo() or {}).get("sdwan") if key and st.get("sdwan") else None
    if not model:
        return {**out, "reason": out["reason"] or (NO_SDWAN if key else "Chưa có mạng nào đang chạy.")}
    run_id = st.get("run_id")
    hist = wan.recent(key, run_id, per_link=1)
    sw = _link_switches()
    sites = []
    for name, s in sorted(model["sites"].items(), key=lambda x: (not x[1]["hub"], x[0])):
        links = []
        for w in s["wans"]:
            rname = s["router"] if (s["router"], w) in sw or not s.get("backup") else s["backup"]
            switch, up = sw.get((rname, w), (None, None))
            samples = hist.get((name, w), [])
            last = _with_mos(samples[0]) if samples else None
            links.append({"wan": w, "label": sdwan.wan_label(w), "router": rname, "switch": switch, "link_up": up,
                          "last": last})
        sites.append({"site": name, "label": s["label"], "router": s["router"], "backup": s.get("backup"), "hub": s["hub"], "lan": s["lan"],
                      "nets": list(s.get("nets") or [s["lan"]]), "links": links})
    times = [x["time"] for v in hist.values() for x in v[:1]]
    pairs = [{"link": link, "a": sdwan.link_pair(link, model["hub"])[0], "b": sdwan.link_pair(link, model["hub"])[1],
              "label": sdwan.link_label(link, model["hub"]), "wan": w, "wan_label": sdwan.wan_label(w), "last": _with_mos(v[0])}
             for (link, w), v in sorted(hist.items()) if sdwan.LINK_SEP in link and v]
    ml = None
    try:
        ml = {"mode": ai.get("SW01", "mode", "shadow"), "model": ai_models.meta(sdwan_ml.NAME), "shadow": shadow_summary(key),
              "locked": ai.get("SW01", "lock", False), "when": ai.get("SW01", "when", "flex"), "switches": ml_switches(key, model["hub"])}
    except Exception as e:
        print(f"[ai] SW01 tổng quan: {e}", flush=True)
    events = [{**e, "label": sdwan.link_label(e["site"], model["hub"]) if e.get("site") else None}
              for e in wan.events(key, 50)]
    return {**out, "sdwan": True, "hub": model["hub"], "sites": sites, "pairs": pairs,
            "last_measure": max(times) if times else None, "alert": _alerts.get(key), "events": events, "ml": ml,
            "internet": model.get("internet"),
            "features": [f for f in ("sdwan_pairs", "sdwan_balance") if f in (st.get("features") or [])]}


def dia_check():
    """Ra Internet trực tiếp (DIA) của mọi site trên mạng đang chạy (chỉ đọc, không lưu)"""
    st, key, model = _sdwan_network()
    if not model.get("internet"):
        raise IBNError(400, "Mạng đang chạy không có nút Internet (addHost(..., internet=True) trong file topo) nên "
                            "router biên không có đường ra Internet trực tiếp.")
    if "dia_check" not in st.get("ops", []):
        raise IBNError(503, "Dịch vụ netlab-agent đang chạy code cũ (chưa có lệnh dia_check). "
                            "Khởi động lại: sudo systemctl restart netlab-agent")
    resp = monitoring.dia_check()
    return {"network_key": key, **resp}


def events(limit=200):
    """Lịch sử chuyển đường SD-WAN của mạng đang chạy"""
    st = agent.status()
    key = running_key(st)
    model = (live_topo() or {}).get("sdwan") if key else None
    hub = (model or {}).get("hub")
    rows = wan.events(key, limit) if key else []
    return {"network_key": key,
            "events": [{**e, "label": sdwan.link_label(e["site"], hub) if hub and e.get("site") else e.get("site")} for e in rows]}


def history(site, wan_type, minutes=30):
    """Số đo của một đường trong `minutes` phút gần nhất trên mạng đang chạy (biểu đồ, xuất số liệu)."""
    st = agent.status()
    key = running_key(st)
    if not key:
        raise IBNError(400, "Chưa có mạng nào đang chạy.")
    return {"site": site, "wan": wan_type, "samples": wan.series(key, site, wan_type, time.time() - minutes * 60)}
