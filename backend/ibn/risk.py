import json
import math
import time

from .ai import settings as ai

PRIOR_SD = 1.0
FEATURES = [
    ("op_delete", "xóa intent"), ("op_rollback", "quay lại phiên bản / hoàn tác"), ("op_copy", "sao chép / chuyển / nhập cả bộ cấu hình"),
    ("n_intents", "nhiều intent thay đổi cùng lúc"), ("n_hosts", "nhiều host bị ảnh hưởng"),
    ("devices", "tạo / xóa thiết bị (switch, host mới)"), ("block", "chặn truy cập / ACL"),
    ("gateway", "đụng router gateway (định tuyến / ACL)"), ("wan", "đổi đường WAN (SD-WAN)"),
    ("all_branches", "áp cho mọi chi nhánh"), ("reach", "đổi trạng thái liên lạc của nhiều cặp host"),
    ("night", "làm ngoài giờ hành chính"), ("incidents", "mạng vừa có sự cố / tự quay lui gần đây"),
    ("user_fail", "người gửi có nhiều thay đổi lỗi trước đây"),
]
NAMES = [k for k, _ in FEATURES]
TEXT = dict(FEATURES)
PRIOR = {"bias": -2.6, "op_delete": 0.7, "op_rollback": 0.8, "op_copy": 1.0, "n_intents": 0.6, "n_hosts": 0.8,
         "devices": 0.8, "block": 0.6, "gateway": 0.6, "wan": 0.5, "all_branches": 0.8, "reach": 1.8, "night": 0.6,
         "incidents": 0.9, "user_fail": 1.2}
LEVEL_LABELS = {"low": "Thấp", "medium": "Trung bình", "high": "Cao"}
_cache = {"key": None, "model": None}
_feat = {}
TRAIN_LIMIT = 600


def _hosts_of(it):
    """Các máy mà intent tác động"""
    p = it.get("params") or {}
    return set(p.get("hosts") or []) | {p.get(k) for k in ("src", "dst") if it.get("type") == "block" and p.get(k)}


def _reach_changed(before, after, extra_hosts=(), limit=18):
    """Số cặp host (trong các host liên quan + vài host khác) đổi mong đợi liên lạc giữa cấu hình trước và sau."""
    from .assurance.compliance import expect_check
    b_on = [i for i in before if i.get("enabled", True)]
    a_on = [i for i in after if i.get("enabled", True)]
    hosts = set(extra_hosts)
    for i in b_on + a_on:
        hosts |= _hosts_of(i)
    hosts = sorted(h for h in hosts if isinstance(h, str))[:limit]
    n = 0
    for x in range(len(hosts)):
        for y in range(x + 1, len(hosts)):
            try:
                if expect_check(b_on, hosts[x], hosts[y])["expect"] != expect_check(a_on, hosts[x], hosts[y])["expect"]:
                    n += 1
            except (ValueError, KeyError, TypeError):
                continue
    return n


def features(op, before, after, when=None, network_incidents=0, user_fail=0.0):
    """Vectơ đặc trưng (0–1) của một thay đổi từ cấu hình trước / sau -> (dict giá trị thô, dict đã chuẩn hóa)."""
    from .ssot.store import diff
    d = diff(before, after)
    touched = d["added"] + d["removed"] + [ch["after"] for ch in d["changed"]] + [ch["before"] for ch in d["changed"]]
    types = {i["type"] for i in touched}
    hosts = set()
    for i in touched:
        hosts |= _hosts_of(i)
    devices = any(i["type"] == "lan" and ((i["params"].get("new_hosts") or 0) > 0 or i["params"].get("new_switch"))
                  for i in d["added"] + d["removed"])
    raw = {
        "op_delete": op == "delete" or bool(d["removed"] and not d["added"] and not d["changed"]),
        "op_rollback": op in ("rollback", "restore"), "op_copy": op in ("copy", "import", "goal"),
        "n_intents": len(d["added"]) + len(d["removed"]) + len(d["changed"]), "n_hosts": len(hosts),
        "devices": devices, "block": bool(types & {"block", "acl", "allow"}), "gateway": bool(types & {"route", "acl"}),
        "wan": "sdwan" in types,
        "all_branches": any(i["type"] == "sdwan" and not i["params"].get("site") for i in touched),
        "reach": _reach_changed(before, after, hosts),
        "night": _night(when), "incidents": network_incidents, "user_fail": user_fail,
    }
    x = {
        "op_delete": float(raw["op_delete"]), "op_rollback": float(raw["op_rollback"]), "op_copy": float(raw["op_copy"]),
        "n_intents": min(raw["n_intents"] / 5, 1.0), "n_hosts": min(raw["n_hosts"] / 10, 1.0), "devices": float(devices),
        "block": float(raw["block"]), "gateway": float(raw["gateway"]), "wan": float(raw["wan"]),
        "all_branches": float(raw["all_branches"]), "reach": min(raw["reach"] / 20, 1.0), "night": float(raw["night"]),
        "incidents": min(network_incidents / 3, 1.0), "user_fail": min(max(user_fail, 0.0), 1.0),
    }
    return raw, x


def _night(when):
    """Thời điểm ngoài giờ hành chính (tối, cuối tuần)"""
    t = time.localtime(when or time.time())
    return t.tm_hour < 7 or t.tm_hour >= 20 or t.tm_wday >= 5


def history(limit=2000):
    """Các thay đổi đã triển khai có nhãn kết quả: [(op, before, after, time, network, username, nhãn 0/1)]."""
    from .ssot.db import db
    with db() as c:
        revs = [dict(r) for r in c.execute("SELECT id, time, network, username, action, based_on, snapshot FROM revisions "
                                           "ORDER BY id DESC LIMIT ?", (limit,)).fetchall()]
        audits = c.execute("SELECT revision_id, action, result FROM audit WHERE revision_id IS NOT NULL AND "
                           "category IN ('intent', 'assurance')").fetchall()
        deploys = c.execute("SELECT revision_id, passed, total FROM verify_runs WHERE trigger = 'deploy'").fetchall()
        faults = c.execute("SELECT start, end, network FROM fault_labels").fetchall()
    ok, bad = set(), set()
    for a in audits:
        if a["action"].startswith("Áp dụng"):
            (bad if a["result"] == "error" else ok).add(a["revision_id"])
        if a["action"] == "Kiểm chứng sau triển khai" and a["result"] == "error":
            bad.add(a["revision_id"])
    for v in deploys:
        if v["passed"] < v["total"]:
            bad.add(v["revision_id"])
    snaps = {r["id"]: r for r in revs}
    out = []
    for r in revs:
        if r["username"] in ("hệ thống",) or r["id"] not in ok | bad:
            continue
        if any(f["network"] == r["network"] and f["start"] <= r["time"] <= (f["end"] or f["start"] + 600) for f in faults):
            continue
        prev = snaps.get(r["based_on"])
        before = json.loads(prev["snapshot"])["intents"] if prev else []
        after = json.loads(r["snapshot"])["intents"]
        out.append((r["action"], before, after, r["time"], r["network"], r["username"], 1 if r["id"] in bad else 0))
    return out


def fit_map(X, y, prior=None, sd=PRIOR_SD):
    """Hồi quy logistic Bayes: cực đại hậu nghiệm với tiên nghiệm chuẩn N(hệ số chuyên gia, sd²) bằng Newton -> (hệ số [bias, ...], hiệp phương sai Laplace)"""
    import numpy as np
    prior = prior or PRIOR
    w0 = np.array([prior["bias"]] + [prior[k] for k in NAMES], dtype=float)
    lam = np.full(len(w0), 1.0 / sd ** 2)
    X = np.column_stack([np.ones(len(X)), np.asarray(X, dtype=float).reshape(len(X), len(NAMES))])
    y = np.asarray(y, dtype=float)
    w = w0.copy()
    for _ in range(100):
        p = 1 / (1 + np.exp(-(X @ w)))
        g = X.T @ (p - y) + lam * (w - w0)
        H = (X * (p * (1 - p))[:, None]).T @ X + np.diag(lam)
        step = np.linalg.solve(H, g)
        big = float(np.max(np.abs(step)))
        w -= step if big <= 2 else step * (2 / big)
        if big < 1e-8:
            break
    p = 1 / (1 + np.exp(-(X @ w)))
    H = (X * (p * (1 - p))[:, None]).T @ X + np.diag(lam)
    return w, np.linalg.inv(H)


def _model():
    """Hệ số tiên nghiệm cập nhật bằng các thay đổi đã có kết quả (Bayes, MAP + xấp xỉ Laplace); chưa có dữ liệu -> None (dùng tiên nghiệm)."""
    from .ssot.db import db
    with db() as c:
        key = c.execute("SELECT (SELECT MAX(id) FROM revisions), (SELECT COUNT(*) FROM audit WHERE revision_id IS NOT NULL)").fetchone()
    key = tuple(key)
    if _cache["key"] == key:
        return _cache["model"]
    model = None
    try:
        rows = history(TRAIN_LIMIT)
        if rows:
            X = []
            for op, b, a, t, net, *_ in rows:
                k = (net, t)
                if k not in _feat:
                    _feat[k] = [features(op, b, a, t)[1][n] for n in NAMES]
                X.append(_feat[k])
            y = [r[-1] for r in rows]
            w, cov = fit_map(X, y)
            model = {"bias": float(w[0]), **{k: float(v) for k, v in zip(NAMES, w[1:])}, "_cov": cov.tolist(),
                     "_n": len(rows), "_pos": sum(y)}
    except Exception as e:
        print(f"[ai] KT01 không học được từ lịch sử: {e}", flush=True)
    _cache.update(key=key, model=model)
    return model


def _interval(w, x, cov, z=1.645):
    """Khoảng tin cậy 90 % của xác suất lỗi từ hiệp phương sai hậu nghiệm (xấp xỉ Laplace)"""
    v = [1.0] + [x[k] for k in NAMES]
    mu = w["bias"] + sum(w[k] * x[k] for k in NAMES)
    var = sum(v[i] * cov[i][j] * v[j] for i in range(len(v)) for j in range(len(v)))
    half = z * math.sqrt(max(var, 0.0))
    return [round(1 / (1 + math.exp(-(mu - half))), 3), round(1 / (1 + math.exp(-(mu + half))), 3)]


def _context(network, username):
    """Sự cố gần đây của mạng (24 giờ), tỷ lệ thay đổi lỗi của người gửi."""
    from .ssot.db import db
    from .ssot.network_model import network_file, network_label
    now = time.time()
    with db() as c:
        inc = c.execute("SELECT COUNT(*) FROM audit WHERE time > ? AND result = 'error' AND category IN ('assurance', 'intent') "
                        "AND (detail LIKE ? OR detail LIKE ?)",
                        (now - 86400, f"%[{network_label(network)}]%", f"%[{network_file(network)}]%")).fetchone()[0] if network else 0
    fail = 0.0
    try:
        mine = [r for r in history(500) if r[5] == username]
        fail = sum(r[-1] for r in mine) / len(mine) if len(mine) >= 3 else 0.0
    except Exception:
        pass
    return inc, fail


def score(op, before, after, user=None, network=None):
    """-> {score 0–1, interval (90 %), level, level_label, reasons: [3 lý do], features (giá trị thô), model: prior | bayes}."""
    u = user or {}
    inc, fail = _context(network, u.get("username"))
    from .ssot.network_model import network_label
    raw, x = features(op, before, after, time.time(), inc, fail)
    m = _model()
    w = m or PRIOR
    cov = (m or {}).get("_cov") or [[(PRIOR_SD ** 2 if i == j else 0.0) for j in range(len(NAMES) + 1)] for i in range(len(NAMES) + 1)]
    z = w["bias"] + sum(w[k] * x[k] for k in NAMES)
    p = 1 / (1 + math.exp(-z))
    low, high = ai.get("KT01", "low", 0.3), ai.get("KT01", "high", 0.6)
    level = "low" if p < low else "medium" if p < high else "high"
    contrib = sorted(((w[k] * x[k], k) for k in NAMES if x[k] > 0 and w[k] > 0), reverse=True)[:3]
    reasons = []
    for _, k in contrib:
        detail = {"reach": f" ({raw['reach']} cặp)", "n_hosts": f" ({raw['n_hosts']} host)",
                  "n_intents": f" ({raw['n_intents']} intent)", "incidents": f" ({raw['incidents']} lỗi / cảnh báo trong 24 giờ)",
                  "user_fail": f" ({raw['user_fail']:.0%})"}.get(k, "")
        reasons.append(TEXT[k] + detail)
    return {"score": round(p, 3), "level": level, "level_label": LEVEL_LABELS[level], "reasons": reasons or ["thay đổi nhỏ"],
            "features": {k: (v if not isinstance(v, bool) else int(v)) for k, v in raw.items()},
            "model": "bayes" if m else "prior", "trained_on": (m or {}).get("_n"), "failed_on": (m or {}).get("_pos"),
            "interval": _interval(w, x, cov),
            "network": network_label(network) if network else None}
