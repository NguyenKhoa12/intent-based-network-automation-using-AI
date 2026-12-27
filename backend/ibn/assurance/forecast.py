import threading
import time

from .. import config
from ..ai import settings as ai
from ..ai.stats import holt_damped
from ..ssot import alerts, traffic

PERSIST = 2
_lock = threading.Lock()
_last = {}
_err = {}
_mape = {}
_naive = {}
_streak = {}


def _series(key, now):
    """Chuỗi mức dùng (%) của liên kết và cổng host trong 1 giờ qua"""
    out = {}
    for k, pts in traffic.link_series(key, now - 3600).items():
        known = [(t, min(u, 100.0)) for t, _, u in pts if u is not None]
        if known:
            out[k] = known
    cap = config.HEALTH_LINK_MBPS
    for h, pts in traffic.host_series(key, now - 3600).items() if cap else ():
        out[f"{h}|(cổng switch)"] = [(t, 100 * max(up, down) / cap) for t, up, down in pts]
    return out


def run(key, now=None):
    """Dự báo tải liên kết trong khoảng tới, cảnh báo nếu sẽ vượt ngưỡng (GS03)"""
    if not ai.on("GS03"):
        return {"done": False, "reason": "GS03 đang tắt"}
    now = now or time.time()
    horizon = ai.get("GS03", "horizon_min", 10)
    th = ai.get("GS03", "threshold", 80)
    step_s = max(config.TRAFFIC_INTERVAL, 1)
    steps = max(1, int(horizon * 60 / step_s))
    items, keep = [], set()
    prev = _err.get(key, {})
    errs = _mape.setdefault(key, [])
    naive = _naive.setdefault(key, [])
    streak = _streak.setdefault(key, {})
    nxt = {}
    for link, pts in _series(key, now).items():
        if len(pts) < 20:
            continue
        vals = [u for _, u in pts]
        waiting = []
        for due, guess, last in prev.get(link, ()):
            if pts[-1][0] < due:
                waiting.append((due, guess, last))
                continue
            t, real = min(pts, key=lambda x: abs(x[0] - due))
            if abs(t - due) <= 2 * step_s and real > 1:
                errs.append(abs(guess - real) / real * 100)
                naive.append(abs(last - real) / real * 100)
        fc, sds, par = holt_damped(vals[-120:], steps)
        if not fc:
            continue
        fc = [min(100.0, max(0.0, v)) for v in fc]
        nxt[link] = waiting + [(pts[-1][0] + horizon * 60, fc[-1], vals[-1])]
        cur, pred, sd = vals[-1], fc[-1], sds[-1]
        eta = next(((i + 1) * step_s / 60 for i, v in enumerate(fc) if v >= th), None)
        rising = cur > 1 and cur >= vals[-2]
        streak[link] = streak.get(link, 0) + 1 if cur < th and eta is not None and rising else 0
        item = {"link": link.replace("|", "–"), "now": round(cur, 1), "pred": round(pred, 1),
                "lo": round(max(0.0, pred - 1.96 * sd), 1), "hi": round(min(100.0, pred + 1.96 * sd), 1),
                "eta_min": round(eta, 1) if eta else None, "warn": streak[link] >= PERSIST,
                "alpha": par["alpha"], "beta": par["beta"], "phi": par["phi"]}
        items.append(item)
        if item["warn"]:
            akey = f"forecast:{key}:{link}"
            keep.add(akey)
            alerts.raise_alert(key, "forecast", "forecast",
                               f"Dự kiến liên kết {item['link']} vượt {th:g}% trong ~{item['eta_min']:g} phút (hiện {cur:.0f}%, "
                               f"dự báo {pred:.0f}% sau {horizon:g} phút) — cân nhắc QoS / giới hạn băng thông",
                               "warning", akey, link=link if "(" not in link else None)
    alerts.resolve_missing(f"forecast:{key}:", keep)
    for link in [x for x in streak if x not in nxt]:
        streak.pop(link, None)
    del errs[:-500]
    del naive[:-500]
    items.sort(key=lambda x: -x["pred"])
    res = {"time": now, "horizon_min": horizon, "threshold": th, "items": items[:15], "warnings": sum(i["warn"] for i in items),
           "mape": round(sum(errs) / len(errs), 1) if errs else None,
           "mape_naive": round(sum(naive) / len(naive), 1) if naive else None, "links": len(items),
           "method": "Holt tắt dần ETS(A,Ad,N), α β φ chọn theo SSE"}
    with _lock:
        _last[key] = res
        _err[key] = nxt
    return res


def view(key):
    """Kết quả dự báo tải gần nhất của mạng"""
    with _lock:
        return _last.get(key)
