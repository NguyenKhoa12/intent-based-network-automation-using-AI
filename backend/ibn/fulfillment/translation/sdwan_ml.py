import time

from ...ai import models
from . import sdwan

NAME = "sdwan_ml"
VERSION = 5
_CODE = models.key_of("fulfillment/translation/sdwan_ml.py", extra=VERSION)
K = 3
W = 8
FW = 3
NEAR = 24
MIN_ROWS = 300
MAX_ROWS = 60000
MIN_LEAF = 20
MAX_RATIO = 10
MAX_SAMPLES = 400000
LEARN_SCENARIO = "sw01_hoc"
DATA_STEP = 5000
PROBS = (0.5, 0.7, 0.9)
FEATURES = ["trễ/SLA (lần cuối)", "trễ/SLA (trung bình)", "độ dốc trễ", "độ lệch trễ", "jitter/SLA (lần cuối)",
            "jitter/SLA (trung bình)", "độ dốc jitter", "mất gói cửa sổ/SLA", "mất gói trung bình"]
SLA_GRID = [{"latency": a, "jitter": b, "loss": c} for a, b, c in
            ((40, 8, 2), (50, 10, 3), (60, 10, 5), (80, 15, 3), (120, 25, 3), (250, 60, 5))]


def _arrays(pts):
    """Mảng numpy (sống, trễ, jitter, mất gói, thời điểm) của chuỗi số đo một đường, cũ trước; nhận cả chuỗi đã là mảng"""
    import numpy as np
    if isinstance(pts, dict):
        return pts
    return {"up": np.array([bool(s["up"]) for s in pts], dtype=bool),
            "lat": np.array([float(s["latency"] or 0) for s in pts]),
            "jit": np.array([float(s["jitter"] or 0) for s in pts]),
            "loss": np.array([float(s["loss"] or 0) for s in pts]),
            "time": np.array([float(s["time"]) for s in pts])}


def _loss_low(a, span):
    """Cận dưới Wilson (%) của mất gói trong cửa sổ span lần đo tới từng lần đo, như sdwan.loss_low (chỉ tính lần đo đường còn sống)"""
    import numpy as np
    n = len(a["lat"])
    idx = np.arange(n)
    up = a["up"].astype(float)
    lost = np.concatenate(([0.0], np.cumsum(up * a["loss"] * sdwan.LOSS_PROBES / 100)))
    sent = np.concatenate(([0.0], np.cumsum(up * sdwan.LOSS_PROBES)))
    lo = np.maximum(0, idx - span + 1)
    k, m = lost[idx + 1] - lost[lo], sent[idx + 1] - sent[lo]
    z2 = sdwan.LOSS_Z ** 2
    safe = np.maximum(m, 1.0)
    q = k / safe
    centre = q + z2 / (2 * safe)
    margin = sdwan.LOSS_Z * np.sqrt(np.maximum(q * (1 - q), 0.0) / safe + z2 / (4 * safe * safe))
    return np.where(m > 0, np.maximum(0.0, (centre - margin) / (1 + z2 / safe)) * 100, 0.0)


def _scan(a, sla, span=sdwan.LOSS_SPAN):
    """Theo từng lần đo: có vi phạm SLA, đã đạt SLA suốt W lần gần nhất, còn mấy lần đo tới lần vi phạm kế tiếp (-1: không có)"""
    import numpy as np
    n = len(a["lat"])
    idx = np.arange(n)
    viol = ~a["up"] | (a["lat"] > sla["latency"]) | (a["jit"] > sla["jitter"]) | (_loss_low(a, span) > sla["loss"])
    cv = np.concatenate(([0], np.cumsum(viol)))
    stable = (idx >= W - 1) & (cv[idx + 1] == cv[np.maximum(idx + 1 - W, 0)])
    vi = np.flatnonzero(viol)
    if not len(vi):
        return viol, stable, np.full(n, -1)
    pos = np.searchsorted(vi, idx, side="right")
    gap = np.where(pos < len(vi), vi[np.minimum(pos, len(vi) - 1)] - idx, -1)
    return viol, stable, gap


def _matrix(a, sla, rows, window=3):
    """Ma trận đặc trưng tại các lần đo `rows` (chỉ số), mỗi hàng tính trên W lần đo tới lần đo đó"""
    import numpy as np
    r = np.asarray(rows, dtype=int)[:, None] + np.arange(W)[None, :] - (W - 1)
    x = np.arange(W) - (W - 1) / 2
    sxx = float(x @ x)
    L, J, P = sla["latency"] or 1, max(sla["jitter"], 0.1), max(sla["loss"], 0.5)
    lat, jit, loss = a["lat"][r], a["jit"][r], a["loss"][r]
    return np.column_stack([lat[:, -1] / L, lat.mean(axis=1) / L, lat @ x / sxx / L, lat.std(axis=1) / L,
                            jit[:, -1] / J, jit.mean(axis=1) / J, jit @ x / sxx / J,
                            loss[:, -window:].mean(axis=1) / P, loss.mean(axis=1) / P])


def features(samples, sla, window=sdwan.LOSS_SPAN):
    """Các lần đo của một đường (mới nhất trước) -> đặc trưng; None khi chưa đủ W lần đo hoặc đường chưa đạt SLA suốt W lần đo"""
    if len(samples) < W:
        return None
    a = _arrays(list(reversed(samples[:W + window - 1])))
    _, stable, _ = _scan(a, sla, window)
    if not stable[-1]:
        return None
    return _matrix(a, sla, [len(stable) - 1], FW)[0].tolist()


def _series(since, until=None, network=None, limit=MAX_SAMPLES):
    """Chuỗi số đo của từng đường (network, run_id, site, wan) trong [since, until] dạng mảng numpy, cũ trước; quá limit thì lấy phần mới nhất."""
    from array import array

    import numpy as np

    from ...ssot.db import db
    q = "SELECT network, run_id, site, wan, time, up, latency, jitter, loss FROM wan_samples WHERE time >= ?"
    args = [since]
    if until is not None:
        q += " AND time <= ?"
        args.append(until)
    if network:
        q += " AND network = ?"
        args.append(network)
    cols, last = {}, {}
    with db() as c:
        for i, r in enumerate(c.execute(q + " ORDER BY time DESC LIMIT ?", (*args, limit))):
            k = (r[0], r[1], r[2], r[3])
            last[k] = i
            v = cols.get(k)
            if v is None:
                v = cols[k] = (array("d"), array("b"), array("d"), array("d"), array("d"))
            v[0].append(r[4])
            v[1].append(1 if r[5] else 0)
            v[2].append(r[6] or 0.0)
            v[3].append(r[7] or 0.0)
            v[4].append(r[8] or 0.0)
    return {k: {"time": np.frombuffer(t, dtype=np.float64)[::-1].copy(),
                "up": np.frombuffer(up, dtype=np.int8)[::-1].astype(bool),
                "lat": np.frombuffer(lat, dtype=np.float64)[::-1].copy(),
                "jit": np.frombuffer(jit, dtype=np.float64)[::-1].copy(),
                "loss": np.frombuffer(loss, dtype=np.float64)[::-1].copy()}
            for k, (t, up, lat, jit, loss) in sorted(cols.items(), key=lambda kv: -last[kv[0]])}


def _scenarios(until):
    """Các khoảng [đầu, cuối] chạy kịch bản SW01 có nhãn trước until: (đường xấu dần để học, kịch bản thử không được học)"""
    from ...ssot import faults, wan
    learn, test = [], []
    for r in reversed(faults.query()):
        name = str(r["scenario"] or "")
        if not name.startswith(wan.KEEP_SCENARIO) or r["start"] >= until:
            continue
        box, pad = (learn, wan.KEEP_PAD) if name.startswith(LEARN_SCENARIO) else (test, 0)
        a, b = r["start"] - pad, min((r["end"] or r["start"] + 600) + pad, until)
        if box and a <= box[-1][1] + wan.KEEP_PAD:
            box[-1][1] = max(box[-1][1], b)
        else:
            box.append([a, b])
    return learn, test


def _history(until):
    """Số đo để học tới until: MAX_SAMPLES số đo mới nhất trong 7 ngày, thêm các lần xấu dần có nhãn đã cũ hơn phần đó, cắt bỏ lúc chạy kịch bản thử"""
    import numpy as np
    series = _series(until - 7 * 86400, until)
    learn, test = _scenarios(until)
    first = min((a["time"][0] for a in series.values()), default=until)
    for i, (a, b) in enumerate(learn):
        if a < first:
            old = _series(a, min(b, first - 0.001))
            series.update({(k[0], f"{k[1]}#{i}", *k[2:]): v for k, v in old.items()})
    out = {}
    for k, v in series.items():
        part = sum(((v["time"] >= a).astype(int) + (v["time"] > b) for a, b in test), np.zeros(len(v["time"]), dtype=int))
        for j in range(0, 2 * len(test) + 1, 2):
            if (part == j).any():
                out[(k[0], f"{k[1]}/{j}", *k[2:])] = {f: x[part == j] for f, x in v.items()}
    return out


def _slas(grid=True):
    """Các hồ sơ SLA: SLA của từng ứng dụng, thêm lưới SLA khi học"""
    apps = [v["sla"] for k, v in sdwan.APPS.items() if k != "all"]
    return apps + SLA_GRID if grid else apps


def _next_slow(a, sla, gap):
    """Theo từng lần đo: lần vi phạm kế tiếp có phải do trễ / jitter không (mất gói ngẫu nhiên và đứt đột ngột không đoán trước được)"""
    import numpy as np
    slow = a["up"] & ((a["lat"] > sla["latency"]) | (a["jit"] > sla["jitter"]))
    return slow[np.minimum(np.arange(len(gap)) + np.maximum(gap, 0), len(gap) - 1)]


def dataset(series, step=None):
    """Tập huấn luyện -> [(thời điểm, đặc trưng, nhãn, trọng số)]; nhãn 1: trong K lần đo tới vi phạm do trễ / jitter"""
    import numpy as np
    parts, n = [], {"pos": 0, "near": 0, "far": 0}
    for pts in series.values():
        a = _arrays(pts)
        if len(a["time"]) <= W + K:
            continue
        for sla in _slas():
            _, stable, gap = _scan(a, sla)
            stable[len(stable) - K:] = False
            soon = stable & (gap > 0) & (gap <= NEAR) & _next_slow(a, sla, gap)
            pos, near, far = soon & (gap <= K), soon & (gap > K), stable & ~soon
            groups = {"pos": np.flatnonzero(pos), "near": np.flatnonzero(near), "far": np.flatnonzero(far)}
            parts.append((a, sla, groups))
            for g, v in groups.items():
                n[g] += len(v)
    stride = {g: max(1, -(-c // (MAX_ROWS // 3))) for g, c in n.items()}
    if step:
        stride["far"] = step
    out = []
    for a, sla, groups in parts:
        picked = {g: v[::stride[g]] for g, v in groups.items()}
        rows = np.concatenate([picked["pos"], picked["near"], picked["far"]]).astype(int)
        if not len(rows):
            continue
        y = [1] * len(picked["pos"]) + [0] * (len(picked["near"]) + len(picked["far"]))
        w = [stride["pos"]] * len(picked["pos"]) + [stride["near"]] * len(picked["near"]) + [stride["far"]] * len(picked["far"])
        out.extend(zip(a["time"][rows].tolist(), _matrix(a, sla, rows).tolist(), y, w))
    return out


def _check(data):
    """Báo lỗi khi chưa đủ dữ liệu học"""
    pos = sum(d[2] for d in data)
    if len(data) < MIN_ROWS:
        raise ValueError(f"chưa đủ số đo SD-WAN để học ({len(data)} mẫu, cần >= {MIN_ROWS}) — chạy mạng enterprise6 lâu hơn "
                         "hoặc chạy kịch bản WAN xấu dần (baselines/faults.py)")
    if pos < 20 or len(data) - pos < 20:
        raise ValueError(f"dữ liệu chưa có đủ cả hai loại nhãn (sắp vi phạm {pos}, đạt {len(data) - pos}) — "
                         "cần kịch bản WAN xấu dần (baselines/faults/sw01_train.json)")


def _weights(data):
    """Trọng số lúc học: hạ nhóm không vi phạm nặng nhất để cả lớp đó tối đa MAX_RATIO lần lớp sắp vi phạm (lệch hơn thì giá trị lá cây nổ)"""
    pos = sum(d[3] for d in data if d[2])
    top = max(d[3] for d in data if not d[2])
    heavy = sum(d[3] for d in data if not d[2] and d[3] == top)
    rest = sum(d[3] for d in data if not d[2]) - heavy
    k = min(1.0, max(MAX_RATIO * pos - rest, pos) / heavy)
    return [d[3] * k if not d[2] and d[3] == top else d[3] for d in data]


def _fit(data):
    """Học Gradient Boosting có trọng số trên [(thời điểm, đặc trưng, nhãn, trọng số)]; mỗi lá cây ít nhất MIN_LEAF mẫu"""
    from sklearn.ensemble import GradientBoostingClassifier
    return GradientBoostingClassifier(n_estimators=150, max_depth=3, learning_rate=0.1, min_samples_leaf=MIN_LEAF,
                                      random_state=0).fit(
        [d[1] for d in data], [d[2] for d in data], sample_weight=_weights(data))


def _mean(v):
    """Trung bình làm tròn một chữ số thập phân (None khi rỗng)"""
    return round(sum(v) / len(v), 1) if v else None


CAUSES = {"delay": "trễ / jitter vượt ngưỡng", "loss": "mất gói vượt ngưỡng", "down": "mất kết nối"}


def _acc():
    """Bộ đếm rỗng khi chấm một hồ sơ SLA"""
    return {"onsets": 0, "detected": 0, "leads": [], "rule_leads": [], "false": 0,
            "cause": {c: {"onsets": 0, "detected": 0, "rule_leads": []} for c in CAUSES}}


def _summary(r, watch_s, blips, label):
    """Gộp kết quả chấm của một hồ sơ SLA"""
    hours = watch_s / 3600
    return {"label": label, "onsets": r["onsets"], "detected": r["detected"],
            "detect_rate": round(r["detected"] / r["onsets"], 3) if r["onsets"] else None,
            "lead_s": _mean(r["leads"]), "lead_rule_s": _mean(r["rule_leads"]),
            "lead_rule_min_s": round(min(r["rule_leads"]), 1) if r["rule_leads"] else None,
            "false_alarms": r["false"], "watch_h": round(hours, 2),
            "false_per_h": round(r["false"] / hours, 2) if hours else None, "blips": blips,
            "by_cause": {c: {"label": CAUSES[c], "onsets": v["onsets"], "detected": v["detected"],
                             "lead_rule_s": _mean(v["rule_leads"])} for c, v in r["cause"].items()}}


def evaluate(clf, series, since=None, until=None, probs=PROBS, confirm=2, window=sdwan.LOSS_SPAN, main=0.7):
    """Chấm theo từng lần đường bắt đầu vi phạm SLA đủ lâu để luật chuyển đường: bắt được không, báo trước bao lâu, báo nhầm mỗi giờ."""
    import numpy as np
    apps = {k: v for k, v in sdwan.APPS.items() if k != "all"}
    cls = list(clf.classes_).index(1)
    acc = {p: {k: _acc() for k in apps} for p in probs}
    watch, blips, events, steps = {k: 0.0 for k in apps}, {k: 0 for k in apps}, [], []
    for key, pts in series.items():
        a = _arrays(pts)
        if len(a["time"]) <= W:
            continue
        t, n = a["time"], len(a["time"])
        inside = np.ones(n, dtype=bool)
        if since is not None:
            inside &= t >= since
        if until is not None:
            inside &= t <= until
        dt = float(np.median(np.diff(t)))
        steps.append(dt)
        for app, spec in apps.items():
            viol, stable, _ = _scan(a, spec["sla"], window)
            rows = np.flatnonzero(stable & inside)
            p = np.zeros(n)
            if len(rows):
                p[rows] = clf.predict_proba(_matrix(a, spec["sla"], rows, FW))[:, cls]
            watch[app] += len(rows) * dt
            onsets = []
            for j in (np.flatnonzero(viol[1:] & stable[:-1]) + 1).tolist():
                if not inside[j]:
                    continue
                m = j
                while m is not None and a["up"][m] and m - j + 1 < confirm:
                    m = m + 1 if m + 1 < n and viol[m + 1] else None
                if m is None:
                    blips[app] += 1
                else:
                    cause = "down" if not a["up"][j] else "delay" if (a["lat"][j] > spec["sla"]["latency"] or
                                                                      a["jit"][j] > spec["sla"]["jitter"]) else "loss"
                    onsets.append((j, m, cause))
            for pr in probs:
                alarm = stable & inside & (p >= pr)
                r, matched = acc[pr][app], set()
                for j, m, cause in onsets:
                    lo = max(0, j - K)
                    hit = np.flatnonzero(alarm[lo:j])
                    r["onsets"] += 1
                    r["cause"][cause]["onsets"] += 1
                    ev = {"time": round(float(t[j]), 1), "link": f"{key[2]} {key[3]}", "app": app, "cause": cause,
                          "detected": bool(len(hit)), "rule_at": round(float(t[m]), 1), "lead_s": None, "lead_rule_s": None}
                    if len(hit):
                        e = lo + int(hit[-1])
                        f = e
                        while f > 0 and alarm[f - 1]:
                            f -= 1
                        matched.add(e)
                        r["detected"] += 1
                        r["leads"].append(float(t[j] - t[f]))
                        r["rule_leads"].append(float(t[m] - t[f]))
                        r["cause"][cause]["detected"] += 1
                        r["cause"][cause]["rule_leads"].append(float(t[m] - t[f]))
                        ev.update(lead_s=round(float(t[j] - t[f]), 1), lead_rule_s=round(float(t[m] - t[f]), 1))
                    if pr == main:
                        events.append(ev)
                edges = np.diff(np.concatenate(([0], alarm.astype(np.int8), [0])))
                r["false"] += sum(1 for e in (np.flatnonzero(edges == -1) - 1).tolist() if e not in matched)
    out = {"horizon_s": round(K * float(np.median(steps)), 1) if steps else None, "confirm": confirm, "window_W": W,
           "probs": {}}
    for pr in probs:
        tot = _acc()
        rows = {}
        for app, r in acc[pr].items():
            rows[app] = _summary(r, watch[app], blips[app], apps[app]["label"])
            for k in ("onsets", "detected", "leads", "rule_leads", "false"):
                tot[k] += r[k]
            for c, v in r["cause"].items():
                for k in v:
                    tot["cause"][c][k] += v[k]
        out["probs"][str(pr)] = {"apps": rows, "total": _summary(tot, sum(watch.values()), sum(blips.values()),
                                                                 "Mọi hồ sơ SLA")}
    out["events"] = sorted(events, key=lambda e: e["time"])[:400]
    return out


def evaluate_window(since, until, train_until=None, network=None, site=None, wan=None, probs=PROBS):
    """Học trên số đo trước train_until (mặc định since) rồi chấm từng lần vi phạm trong [since, until] — dùng cho đo thực nghiệm."""
    t0 = train_until or since
    data = dataset(_history(t0))
    _check(data)
    clf = _fit(data)
    series = _series(since - 120, until, network)
    if site or wan:
        series = {k: v for k, v in series.items() if (not site or site in k[2].split("~")) and (not wan or k[3] == wan)}
    out = evaluate(clf, series, since, until, probs)
    out["train"] = {"until": t0, "samples": len(data), "positive": sum(d[2] for d in data)}
    out["window"] = {"since": since, "until": until, "links": sorted({f"{k[2]} {k[3]}" for k in series})}
    return out


def _build():
    """Học mô hình dự đoán đường WAN sắp vi phạm SLA; chấm trên 20 % thời gian mới nhất và trên kịch bản thử đã chạy"""
    from sklearn.metrics import precision_score, recall_score, roc_auc_score
    now = time.time()
    series = _history(now)
    data = sorted(dataset(series), key=lambda x: x[0])
    _check(data)
    meta = {"version": VERSION, "samples": len(data), "positive": sum(d[2] for d in data), "features": FEATURES, "K": K,
            "W": W}
    cut = int(len(data) * 0.8)
    y = [d[2] for d in data]
    if 0 < sum(y[cut:]) < len(y) - cut and 0 < sum(y[:cut]) < cut:
        clf = _fit(data[:cut])
        p = clf.predict_proba([d[1] for d in data[cut:]])[:, list(clf.classes_).index(1)]
        w = [d[3] for d in data[cut:]]
        pred = [int(v >= 0.7) for v in p]
        meta.update(holdout=len(y) - cut, auc=round(float(roc_auc_score(y[cut:], p, sample_weight=w)), 3),
                    precision_at_0_7=round(float(precision_score(y[cut:], pred, sample_weight=w, zero_division=0)), 3),
                    recall_at_0_7=round(float(recall_score(y[cut:], pred, sample_weight=w, zero_division=0)), 3))
        meta["onset"] = evaluate(clf, series, since=data[cut][0], probs=(0.7,))["probs"]["0.7"]["total"]
    final = _fit(data)
    meta["importance"] = {FEATURES[i]: round(float(v), 3) for i, v in enumerate(final.feature_importances_)}
    learn, test = _scenarios(now)
    trial = {(k[0], f"{k[1]}#{i}", *k[2:]): v for i, (a, b) in enumerate(test) for k, v in _series(a, b).items()}
    meta.update(learn_runs=len(learn), trial=evaluate(final, trial, probs=(0.7,))["probs"]["0.7"]["total"] if trial else None)
    return final, meta


def _data_key():
    """Khóa dữ liệu theo mã số đo WAN mới nhất (chỉ tăng, không lùi khi xóa số đo cũ), để biết khi nào cần học lại"""
    from ...ssot.db import db
    with db() as c:
        n = c.execute("SELECT MAX(id) FROM wan_samples").fetchone()[0]
    return (n or 0) // DATA_STEP


def model():
    """Mô hình dự đoán vi phạm SLA (huấn luyện ở nền khi đủ dữ liệu; lúc đang học lại vẫn dùng mô hình trước)"""
    if not models.libs_ok():
        return None
    try:
        return models.get(NAME, f"{_CODE}:{_data_key()}", _build, background=True, stale=True)
    except Exception:
        return None


def predict(clf, samples, sla, window=sdwan.LOSS_SPAN):
    """Xác suất đường vi phạm SLA trong K lần đo tới (None: chưa đủ số đo hoặc đường chưa đạt SLA suốt W lần đo)."""
    f = features(samples, sla, window)
    if f is None or clf is None:
        return None
    return float(clf.predict_proba([f])[0][list(clf.classes_).index(1)])


def choose_ml(p, model_, site, history, current=None, since=None, now=0.0, confirm=2, recover=3, hold=60.0, window=sdwan.LOSS_SPAN,
              prob=0.7, clf=None, peer=None):
    """Như sdwan.choose(); thêm chooser (rule / ml) và xác suất vi phạm của từng đường."""
    rule = sdwan.choose(p, model_, site, history, current, since, now, confirm, recover, hold, window, peer=peer)
    if rule is None:
        return None
    clf = clf if clf is not None else model()
    if clf is None or current is None:
        return {**rule, "chooser": "rule", "probs": None}
    wans = sdwan.common_wans(model_, site, peer)
    probs = {w: predict(clf, history.get(w, []), p["sla"], window) for w in wans}
    probs = {w: (round(v, 3) if v is not None else None) for w, v in probs.items()}
    if rule["switch"] and rule.get("detected_at") is not None:
        return {**rule, "chooser": "rule", "probs": probs}
    st = {w: sdwan.link_state(p["sla"], history.get(w, []), window) for w in wans}
    pc = probs.get(current)
    if not rule["switch"] and pc is not None and pc >= prob and st.get(current, {}).get("ok"):
        order = sdwan.ranked(p, model_, site, peer)
        alt = next((w for w in order if w != current and probs.get(w) is not None and probs[w] <= 0.3 and st[w]["ok"]), None)
        if alt:
            return {"wan": alt, "switch": True, "detected_at": now, "chooser": "ml", "probs": probs,
                    "reason": f"dự báo {sdwan.wan_label(current)} vi phạm SLA trong ~{K} lần đo tới (xác suất {pc:.0%}) "
                              f"→ {sdwan.wan_label(alt)} (xác suất vi phạm {probs[alt]:.0%})"}
    if rule["switch"] and rule.get("detected_at") is None:
        pt = probs.get(rule["wan"])
        if pt is not None and pt >= 0.5:
            return {"wan": current, "switch": False, "detected_at": None, "chooser": "ml", "probs": probs,
                    "reason": f"giữ {sdwan.wan_label(current)}: dự báo {sdwan.wan_label(rule['wan'])} chưa ổn định "
                              f"(xác suất vi phạm {pt:.0%})"}
    return {**rule, "chooser": "rule", "probs": probs}
