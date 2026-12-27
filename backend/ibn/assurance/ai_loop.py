import threading
import time

from .. import config
from ..ai import settings as ai
from ..ssot import alerts, traffic
from ..ssot.network_model import live_topo, network_title, read_live_state, running_network

_state = {"running": None, "last_ai": 0.0, "ticks": 0}


def monitor(key, run_id, state, now=None):
    """BL05: liên kết / thiết bị mất -> mở cảnh báo; lên lại -> đóng (thời gian gián đoạn = lúc đóng - lúc mở)."""
    now = now or time.time()
    keep = set()
    links = [l for l in state.get("links", []) if l.get("kind") != "control"]
    down_nodes = {}
    for l in links:
        if l.get("up") is False:
            k = traffic.link_key(l["source"], l["target"])
            akey = f"monitor:link:{key}:{k}"
            keep.add(akey)
            alerts.raise_alert(key, "monitor", "link_down", f"Liên kết {l['source']}–{l['target']} mất (" + (
                f"cổng {l['iface']} không ở trạng thái up)" if l.get("iface") else "dây đang bị ngắt)"), "critical", akey, link=k, run_id=run_id, t=now)
    has, up = {}, set()
    for l in links:
        for n in (l["source"], l["target"]):
            has[n] = True
            if l.get("up") is not False:
                up.add(n)
    for n in state.get("nodes", []):
        if n["type"] != "controller" and n["id"] in has and n["id"] not in up:
            akey = f"monitor:node:{key}:{n['id']}"
            keep.add(akey)
            down_nodes[n["id"]] = True
            alerts.raise_alert(key, "monitor", "node_down", f"Thiết bị {n['id']} mất mọi liên kết", "critical", akey,
                               device=n["id"], run_id=run_id, t=now)
    alerts.resolve_missing(f"monitor:link:{key}:", keep, now)
    alerts.resolve_missing(f"monitor:node:{key}:", keep, now)
    return {"links_down": sum(1 for k in keep if ":link:" in k), "nodes_down": len(down_nodes)}


def traffic_tick(now=None):
    """Một lượt giám sát lưu lượng: cảnh báo mạng dừng, liên kết / thiết bị xuống, vượt ngưỡng"""
    now = now or time.time()
    st, key, why = running_network()
    prev = _state["running"]
    if prev and prev != key:
        alerts.raise_alert(prev, "monitor", "net_stopped", f"{network_title(prev, True)} đã dừng", "info", f"monitor:net:{prev}", t=now)
        alerts.resolve_missing(f"monitor:link:{prev}:", set(), now)
        alerts.resolve_missing(f"monitor:node:{prev}:", set(), now)
        from ..nms import alert_rules
        alert_rules.clear(prev, now)
    if key and prev != key:
        alerts.resolve(f"monitor:net:{key}", now)
    _state["running"] = key
    if why:
        return {"done": False, "reason": why}
    state = read_live_state()
    if not state or not state.get("running"):
        return {"done": False, "reason": "chưa đọc được trạng thái mạng"}
    out = {"done": True}
    out["monitor"] = monitor(key, st.get("run_id"), state, now)
    avg = traffic.averaged(key, st.get("run_id"), state, now)
    try:
        from ..nms import alert_rules
        out["rules"] = alert_rules.evaluate(key, st.get("run_id"), avg, now)
    except Exception as e:
        print(f"[rules] {e}", flush=True)
    if any(ai.on(c) for c in ("GS03", "CD02", "DX02")):
        traffic.add(key, st.get("run_id"), avg, now)
        out["traffic"] = True
    return out


def ai_tick(now=None):
    """Một lượt chạy các chức năng AI định kỳ (dự báo, cấu hình lạ)"""
    now = now or time.time()
    st, key, why = running_network()
    out = {}
    if why:
        return {**out, "done": False, "reason": why}
    topo = live_topo()
    for name, fn in (("forecast", lambda: _forecast(key, now)), ("unmanaged", lambda: _unmanaged(st, key, topo))):
        try:
            out[name] = fn()
        except Exception as e:
            print(f"[ai] {name}: {e}", flush=True)
            out[name] = str(e)
    return {**out, "done": True}


def warm_tick():
    """LLM tại chỗ đọc sẵn ngữ cảnh của mạng đang chạy (lúc khởi động, khi danh sách máy / LAN / VLAN đổi, sau khi phân rã câu)"""
    from ..fulfillment.ingestion import understand
    from ..ssot import store
    st, key, why = running_network()
    topo = None if why else live_topo()
    if not topo:
        return False
    return understand.warm_llm(understand.llm.context_of(store.current_intents(key)[0], topo))


def _forecast(key, now):
    """Chạy dự báo tải"""
    from . import forecast
    return forecast.run(key, now)


def _unmanaged(st, key, topo):
    """Quét thiết bị chưa quản lý"""
    from . import unmanaged
    return unmanaged.scan(st, key, topo)


def start_loop():
    """Hai luồng nền: lấy mẫu lưu lượng + giám sát (TRAFFIC_INTERVAL) và các chức năng AI định kỳ (AI_INTERVAL)."""
    stop = threading.Event()

    def loop(name, interval, fn):
        """Tạo luồng chạy fn định kỳ"""
        def run():
            """Vòng chạy fn định kỳ đến khi dừng"""
            while not stop.wait(interval):
                try:
                    fn()
                except Exception as e:
                    print(f"[{name}] lỗi: {e}", flush=True)
        threading.Thread(target=run, name=name, daemon=True).start()

    started = False
    if config.TRAFFIC_INTERVAL > 0:
        loop("ai-traffic", config.TRAFFIC_INTERVAL, traffic_tick)
        started = True
    if config.AI_INTERVAL > 0:
        loop("ai", config.AI_INTERVAL, ai_tick)
        started = True
    if config.LLM_WARM_INTERVAL > 0:
        loop("llm-warm", config.LLM_WARM_INTERVAL, warm_tick)
        started = True
    return stop if started else None
