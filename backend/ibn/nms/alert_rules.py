import json
import time

from .. import config
from ..ssot import alerts, runtime
from ..ssot import health as store_health
from ..ssot import wan as store_wan
from ..ssot.traffic import link_key

SETTINGS_KEY = "alert_rules"
HYSTERESIS = 0.1
CLEAR_FOR = 3
SEVERITIES = ("critical", "warning", "info")
RULES = {
    "link_mbps": {"label": "Lưu lượng một liên kết vượt", "unit": "Mbps", "worse": "high",
                  "default": {"on": True, "value": 50.0, "for": 1, "severity": "warning"}, "range": (0.1, 100000)},
    "link_util": {"label": "Mức dùng dung lượng liên kết vượt", "unit": "%", "worse": "high",
                  "default": {"on": True, "value": 80.0, "for": 2, "severity": "warning"}, "range": (1, 100)},
    "host_mbps": {"label": "Một máy dùng băng thông vượt", "unit": "Mbps", "worse": "high",
                  "default": {"on": False, "value": 50.0, "for": 2, "severity": "info"}, "range": (0.1, 100000)},
    "port_errors": {"label": "Lỗi / rớt gói trên cổng switch vượt", "unit": "%", "worse": "high",
                    "default": {"on": False, "value": 2.0, "for": 2, "severity": "warning"}, "range": (0.01, 100)},
    "health_score": {"label": "Điểm sức khỏe mạng dưới", "unit": "điểm", "worse": "low",
                     "default": {"on": True, "value": 50.0, "for": 2, "severity": "warning"}, "range": (1, 100)},
    "health_latency": {"label": "Độ trễ trung bình giữa các host vượt", "unit": "ms", "worse": "high",
                       "default": {"on": False, "value": 100.0, "for": 2, "severity": "warning"}, "range": (1, 10000)},
    "health_loss": {"label": "Mất gói giữa các host vượt", "unit": "%", "worse": "high",
                    "default": {"on": True, "value": 5.0, "for": 2, "severity": "warning"}, "range": (0.1, 100)},
    "health_mos": {"label": "Chất lượng thoại (MOS) của cặp host kém nhất dưới", "unit": "MOS", "worse": "low",
                   "default": {"on": False, "value": 3.6, "for": 2, "severity": "warning"}, "range": (1, 4.5)},
    "health_controller": {"label": "Số switch mất kết nối controller vượt", "unit": "switch", "worse": "high",
                          "default": {"on": True, "value": 0.0, "for": 1, "severity": "critical"}, "range": (0, 1000)},
    "health_cpu": {"label": "CPU máy chạy mạng vượt", "unit": "%", "worse": "high",
                   "default": {"on": True, "value": 90.0, "for": 2, "severity": "warning"}, "range": (1, 100)},
    "health_memory": {"label": "RAM máy chạy mạng vượt", "unit": "%", "worse": "high",
                      "default": {"on": True, "value": 90.0, "for": 2, "severity": "warning"}, "range": (1, 100)},
    "wan_latency": {"label": "Độ trễ một đường WAN vượt", "unit": "ms", "worse": "high",
                    "default": {"on": False, "value": 150.0, "for": 2, "severity": "warning"}, "range": (1, 10000)},
    "wan_loss": {"label": "Mất gói một đường WAN vượt", "unit": "%", "worse": "high",
                 "default": {"on": False, "value": 5.0, "for": 2, "severity": "warning"}, "range": (0.1, 100)},
}
_streak = {}
_calm = {}
_prev_counters = {}


def settings():
    """Ngưỡng cảnh báo hiện tại (mặc định gộp với giá trị đã lưu)"""
    try:
        saved = json.loads(runtime.setting(SETTINGS_KEY, "{}") or "{}")
    except (ValueError, TypeError):
        saved = {}
    out = {}
    for k, r in RULES.items():
        v = dict(r["default"])
        if isinstance(saved.get(k), dict):
            v.update({f: saved[k][f] for f in ("on", "value", "for", "severity") if f in saved[k]})
        out[k] = v
    return out


def describe():
    """Mô tả ngưỡng cảnh báo để hiện trên giao diện"""
    cur = settings()
    return [{"key": k, "label": r["label"], "unit": r["unit"], "worse": r["worse"], "min": r["range"][0], "max": r["range"][1],
             "default": r["default"], **cur[k]} for k, r in RULES.items()]


def save(changes):
    """{loại: {on?, value?, for?, severity?}} -> mô tả đầy đủ; sai -> ValueError."""
    if not isinstance(changes, dict):
        raise ValueError("Cài đặt ngưỡng không hợp lệ")
    cur = settings()
    for k, v in changes.items():
        if k not in RULES or not isinstance(v, dict):
            raise ValueError(f"Không có ngưỡng {k}")
        lo, hi = RULES[k]["range"]
        if "on" in v:
            if not isinstance(v["on"], bool):
                raise ValueError(f"{RULES[k]['label']}: bật / tắt không hợp lệ")
            cur[k]["on"] = v["on"]
        if "value" in v:
            x = v["value"]
            if isinstance(x, bool) or not isinstance(x, (int, float)) or not lo <= x <= hi:
                raise ValueError(f"{RULES[k]['label']}: ngưỡng phải từ {lo:g} đến {hi:g} {RULES[k]['unit']}")
            cur[k]["value"] = float(x)
        if "for" in v:
            x = v["for"]
            if isinstance(x, bool) or not isinstance(x, int) or not 1 <= x <= 20:
                raise ValueError(f"{RULES[k]['label']}: số lần đo liên tiếp phải từ 1 đến 20")
            cur[k]["for"] = x
        if "severity" in v:
            if v["severity"] not in SEVERITIES:
                raise ValueError("Mức độ phải là critical, warning hoặc info")
            cur[k]["severity"] = v["severity"]
    runtime.set_setting(SETTINGS_KEY, json.dumps(cur))
    return describe()


def _values(state, key, run_id, now):
    """{loại: {đối tượng: (giá trị, mô tả, thiết bị, liên kết)}} của lần đánh giá này."""
    types = {n["id"]: n["type"] for n in state.get("nodes", [])}
    out = {k: {} for k in RULES}
    for l in state.get("links", []):
        if l.get("kind") == "control" or l.get("up") is False:
            continue
        a, b = l["source"], l["target"]
        k = link_key(a, b)
        rx, tx = l.get("rx_mbps"), l.get("tx_mbps")
        if rx is None and tx is None:
            rx = tx = (l.get("mbps") or 0) / 2
        busy = max(rx or 0, tx or 0)
        host = a if types.get(a) == "host" else b if types.get(b) == "host" else None
        if host:
            out["host_mbps"][host] = (round((rx or 0) + (tx or 0), 2), f"Máy {host} dùng", host, None)
        out["link_mbps"][k] = (round(l.get("mbps") or 0, 2), f"Liên kết {a}–{b}", None, k)
        cap = l.get("capacity") or config.HEALTH_LINK_MBPS
        if cap:
            out["link_util"][k] = (round(100 * busy / cap, 1), f"Liên kết {a}–{b} ({cap:g} Mbps)", None, k)
        if l.get("iface") and l.get("pkts") is not None:
            cur = (l.get("pkts") or 0, l.get("errs") or 0, l.get("drops") or 0)
            prev = _prev_counters.get((key, l["iface"]))
            _prev_counters[(key, l["iface"])] = cur
            if prev and cur[0] > prev[0]:
                bad = (cur[1] - prev[1]) + (cur[2] - prev[2])
                if bad >= 0:
                    out["port_errors"][l["iface"]] = (round(100 * bad / (cur[0] - prev[0]), 2), f"Cổng {l['iface']}", None, k)
    sample = store_health.latest(key, run_id)
    if sample and now - sample.get("time", 0) <= max(3 * config.HEALTH_INTERVAL, 120):
        if sample.get("score") is not None:
            out["health_score"]["net"] = (sample["score"], "Điểm sức khỏe mạng", None, None)
        crit = {c["key"]: c for c in sample.get("criteria", [])}
        if crit.get("latency", {}).get("value") is not None:
            out["health_latency"]["net"] = (crit["latency"]["value"], "Độ trễ trung bình giữa các host", None, None)
        if crit.get("loss", {}).get("value") is not None:
            out["health_loss"]["net"] = (crit["loss"]["value"], "Mất gói giữa các host", None, None)
        if crit.get("mos", {}).get("value") is not None:
            out["health_mos"]["net"] = (crit["mos"]["value"], "Chất lượng thoại (MOS) của cặp host kém nhất", None, None)
        system = sample.get("system") or {}
        if system.get("cpu") is not None:
            out["health_cpu"]["net"] = (system["cpu"], "CPU máy chạy mạng", None, None)
        if system.get("mem") is not None:
            out["health_memory"]["net"] = (system["mem"], "RAM máy chạy mạng", None, None)
        ctrl = sample.get("controller") or {}
        if ctrl.get("measured"):
            lost = ctrl.get("down") or []
            names = f" ({', '.join(lost[:5])}{' …' if len(lost) > 5 else ''})" if lost else ""
            out["health_controller"]["net"] = (len(lost), f"Số switch mất kết nối controller{names}",
                                               lost[0] if len(lost) == 1 else None, None)
    try:
        recent = store_wan.recent(key, run_id, per_link=1)
    except Exception:
        recent = {}
    def where(link):
        """Chuỗi hiển thị liên kết"""
        return link.replace("~", " ↔ ")

    for (site, wan), samples in recent.items():
        s = samples[0] if samples else None
        if not s or now - s["time"] > 60 or not s["up"]:
            continue
        if s.get("latency") is not None:
            out["wan_latency"][f"{site}:{wan}"] = (round(s["latency"], 1), f"Đường {wan.upper()} của {where(site)}", site, None)
        out["wan_loss"][f"{site}:{wan}"] = (round(s["loss"], 1), f"Đường {wan.upper()} của {where(site)}", site, None)
    return out


def _exceeds(rule, value, threshold, open_now):
    """Giá trị đo có vượt ngưỡng không"""
    if RULES[rule]["worse"] == "high":
        return value > (threshold * (1 - HYSTERESIS) if open_now else threshold)
    return value < (threshold * (1 + HYSTERESIS) if open_now else threshold)


def evaluate(key, run_id, state, now=None):
    """Một lượt đánh giá mọi ngưỡng đang bật cho mạng đang chạy -> {mở, đang mở, đóng}."""
    now = now or time.time()
    cfg = settings()
    vals = _values(state, key, run_id, now)
    opened, active = 0, 0
    for rule, r in RULES.items():
        prefix = f"rule:{rule}:{key}:"
        c = cfg[rule]
        keep = set()
        if c["on"]:
            open_keys = {a["akey"] for a in alerts.query(key, status="active", source="rule", limit=500)
                         if a["akey"].startswith(prefix)}
            for obj, (value, what, device, link) in vals[rule].items():
                akey = prefix + obj
                sk = (rule, key, obj)
                if _exceeds(rule, value, c["value"], akey in open_keys):
                    _calm.pop(sk, None)
                    _streak[sk] = _streak.get(sk, 0) + 1
                    if _streak[sk] >= c["for"] or akey in open_keys:
                        keep.add(akey)
                        cmp = "vượt" if r["worse"] == "high" else "dưới"
                        msg = f"{what}: {value:g} {r['unit']} — {cmp} ngưỡng {c['value']:g} {r['unit']}"
                        if akey not in open_keys:
                            opened += 1
                        alerts.raise_alert(key, "rule", "threshold", msg, c["severity"], akey, device=device, link=link,
                                           detail={"rule": rule, "value": value, "threshold": c["value"], "unit": r["unit"]},
                                           run_id=run_id, t=now)
                else:
                    _streak.pop(sk, None)
            for akey in open_keys - keep:
                sk = (rule, key, akey[len(prefix):])
                _calm[sk] = _calm.get(sk, 0) + 1
                if _calm[sk] < CLEAR_FOR:
                    keep.add(akey)
                else:
                    _calm.pop(sk, None)
        active += len(keep)
        alerts.resolve_missing(prefix, keep, now)
    return {"opened": opened, "active": active}


def clear(key, now=None):
    """Mạng dừng: đóng mọi cảnh báo ngưỡng của mạng đó."""
    for rule in RULES:
        alerts.resolve_missing(f"rule:{rule}:{key}:", set(), now)
    for d in (_streak, _calm):
        for sk in [k for k in d if k[1] == key]:
            d.pop(sk, None)
