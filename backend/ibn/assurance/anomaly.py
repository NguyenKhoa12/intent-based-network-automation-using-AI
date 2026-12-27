import threading

from ..ai import settings as ai
from ..ai.stats import Ewma, median
from ..ssot.db import state_get, state_set

HIST = 120
MIN_N = 20
VEC_KEYS = ["devices", "links", "reachability", "latency", "jitter", "loss", "utilization", "port_errors"]
HIGH_BETTER = {"devices", "links", "reachability", "controller", "stp", "mos", "wan_sla", "flows"}
FLOOR = {"latency": (0.5, 0.1), "jitter": (0.3, 0.2), "loss": (0.5, 0.0), "utilization": (2.0, 0.1), "port_errors": (0.05, 0.0),
         "devices": (1.0, 0.0), "links": (1.0, 0.0), "reachability": (2.0, 0.0), "pair": (0.5, 0.1), "link": (2.0, 0.1),
         "controller": (1.0, 0.0), "stp": (1.0, 0.0), "mos": (0.1, 0.0), "flaps": (2.0, 0.0), "wan_sla": (2.0, 0.0), "flows": (2.0, 0.0)}
_forest = {}
_lock = threading.Lock()


def _kind(key):
    """Loại chỉ số từ khóa (phần trước dấu :)"""
    return key.split(":")[0] if ":" in key else key


def _label(key, labels):
    """Nhãn tiếng Việt của chỉ số bất thường"""
    if key.startswith("pair:"):
        return f"Độ trễ {key[5:].replace('>', '→')}"
    if key.startswith("link:"):
        return f"Tải liên kết {key[5:].replace('|', '–')}"
    return labels.get(key, key)


def values_of(sample):
    """Các chuỗi số đo trong một lần đo: tiêu chí, độ trễ từng cặp host, tải từng liên kết."""
    out = {c["key"]: c["value"] for c in sample.get("criteria", []) if c.get("value") is not None}
    for p in sample.get("pairs") or []:
        if p.get("latency") is not None:
            out[f"pair:{p['src']}>{p['dst']}"] = p["latency"]
    for l in sample.get("links") or []:
        if l.get("util") is not None:
            out[f"link:{l['source']}|{l['target']}"] = l["util"]
    return out


def _std(e, kind):
    """Độ lệch chuẩn có sàn tuyệt đối / tương đối để tránh báo động giả"""
    floor_abs, floor_rel = FLOOR.get(kind, (0.1, 0.0))
    return max(e.std, floor_abs, abs(e.mean or 0.0) * floor_rel)


def update(sample, labels=None):
    """Chấm bất thường cho một lần đo, cập nhật mức bình thường -> {flags, criteria, vector, learned}."""
    if not ai.on("GS01"):
        return None
    key = sample.get("network_key")
    st = state_get(f"anomaly:{key}", {}) or {}
    ewma, hist, streak = st.get("ewma", {}), st.get("hist", {}), st.get("streak", {})
    zth, persist = ai.get("GS01", "z", 4.0), int(ai.get("GS01", "persist", 3))
    labels = labels or {}
    flags, per = [], {}
    for k, x in values_of(sample).items():
        kind = _kind(k)
        e = Ewma.from_dict(ewma.get(k)) if ewma.get(k) else Ewma(0.05)
        h = hist.get(k, [])
        z = None
        if e.n >= MIN_N:
            zs = (x - e.mean) / _std(e, kind)
            zr = zs
            if len(h) >= MIN_N:
                floor_abs, floor_rel = FLOOR.get(kind, (0.1, 0.0))
                med = median(h)
                spread = max(1.4826 * (median([abs(v - med) for v in h]) or 0.0), floor_abs, abs(med) * floor_rel)
                zr = (x - med) / spread
            z = min(zs, zr) if kind not in HIGH_BETTER else max(zs, zr)
            bad = -z if kind in HIGH_BETTER else z
            band = [round(e.mean - 2 * _std(e, kind), 3), round(e.mean + 2 * _std(e, kind), 3)]
            anomalous = bad >= zth
            per[k] = {"z": round(bad, 2), "mean": round(e.mean, 3), "band": band, "anomalous": anomalous}
            streak[k] = streak.get(k, 0) + 1 if anomalous else 0
            if anomalous:
                flags.append({"key": k, "label": _label(k, labels), "value": x, "mean": round(e.mean, 3), "z": round(bad, 2),
                              "streak": streak[k], "persistent": streak[k] >= persist})
        if z is None or (-z if kind in HIGH_BETTER else z) < zth:
            e.update(x)
            h = (h + [x])[-HIST:]
        ewma[k], hist[k] = e.to_dict(), h
    vec = _vector(key, st, sample)
    st.update(ewma=ewma, hist=hist, streak=streak, n=st.get("n", 0) + 1)
    seen = set(values_of(sample))
    for k in list(ewma):
        if k not in seen and _kind(k) in ("pair", "link") and streak.get(k, 0) == 0 and len(ewma) > 80:
            ewma.pop(k, None)
            hist.pop(k, None)
            streak.pop(k, None)
    state_set(f"anomaly:{key}", st)
    _alerts(key, flags, sample)
    return {"flags": flags, "criteria": {k: v for k, v in per.items() if ":" not in k}, "series": per, "vector": vec,
            "learned": st["n"], "z": zth}


def _vector(key, st, sample):
    """Isolation Forest trên vectơ 8 tiêu chí cơ bản VEC_KEYS (tổ hợp lạ)."""
    vals = {c["key"]: c["value"] for c in sample.get("criteria", [])}
    if any(vals.get(k) is None for k in VEC_KEYS):
        return None
    v = [float(vals[k]) for k in VEC_KEYS]
    vecs = (st.get("vectors") or []) + [v]
    st["vectors"] = vecs[-500:]
    if len(vecs) < 60:
        return {"ready": False, "samples": len(vecs)}
    try:
        from sklearn.ensemble import IsolationForest
    except ImportError:
        return None
    with _lock:
        f = _forest.get(key)
        if f is None or f["n"] + 50 <= len(vecs):
            model = IsolationForest(n_estimators=100, contamination="auto", random_state=0).fit(vecs[:-1])
            train = sorted(float(x) for x in model.score_samples(vecs[:-1]))
            f = {"model": model, "n": len(vecs), "cut": train[max(0, int(len(train) * 0.02) - 1)]}
            _forest[key] = f
    s = float(f["model"].score_samples([v])[0])
    return {"ready": True, "score": round(s, 4), "cut": round(f["cut"], 4), "anomalous": bool(s < f["cut"])}


def _alerts(key, flags, sample):
    """Mở cảnh báo cho bất thường kéo dài, đóng cảnh báo đã hết"""
    try:
        from ..ssot import alerts
        persistent = [f for f in flags if f["persistent"]]
        keep = set()
        for f in persistent:
            k = f"anomaly:{key}:{f['key']}"
            keep.add(k)
            alerts.raise_alert(key, "anomaly", "anomaly",
                               f"Bất thường so với bình thường: {f['label']} = {f['value']:g} (bình thường ~{f['mean']:g}, "
                               f"z = {f['z']:.1f}, {f['streak']} lần đo liên tiếp)", "warning", k, run_id=sample.get("run_id"))
        alerts.resolve_missing(f"anomaly:{key}:", keep)
    except Exception as e:
        print(f"[ai] GS01 cảnh báo: {e}", flush=True)


def bands(key):
    """Dải bình thường (trung bình ± 2 độ lệch chuẩn) của từng tiêu chí — vẽ trên biểu đồ xu hướng."""
    st = state_get(f"anomaly:{key}", {}) or {}
    out = {}
    for k, d in (st.get("ewma") or {}).items():
        if ":" in k:
            continue
        e = Ewma.from_dict(d)
        if e.n >= MIN_N and e.mean is not None:
            s = _std(e, k)
            out[k] = [round(e.mean - 2 * s, 3), round(e.mean + 2 * s, 3)]
    return out


def reset(key):
    """Xóa trạng thái phát hiện bất thường của mạng"""
    state_set(f"anomaly:{key}", {})
    with _lock:
        _forest.pop(key, None)
