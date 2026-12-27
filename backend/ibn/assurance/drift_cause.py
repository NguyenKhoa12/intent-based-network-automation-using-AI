import hashlib
import json
import random
import threading
import time

from ..ssot.db import db

CAUSES = {"onos_restart": "ONOS khởi động lại / switch mất flow nền", "manual_edit": "Có người sửa tay cấu hình (lặp lại)",
          "host_reset": "Host khởi động lại / mất IP", "link_flap": "Liên kết / STP vừa đổi trạng thái",
          "startup": "Mạng vừa chạy, cấu hình chưa ổn định", "partial_apply": "Lần áp dụng trước chưa xong / lỗi",
          "unknown": "Chưa rõ"}
ACTIONS = {"fix_now": "sửa ngay", "wait": "chờ ổn định", "alert": "báo người quản trị (không sửa đè)"}
DEFAULT_ACTION = {"onos_restart": "fix_now", "manual_edit": "alert", "host_reset": "fix_now", "link_flap": "wait",
                  "startup": "wait", "partial_apply": "fix_now", "unknown": "fix_now"}
STARTUP_S = 300
KINDS = ["vlan", "acl", "ip", "qos", "sdn", "node", "route", "gateway", "other"]
FEATS = [f"k_{k}" for k in KINDS] + ["n", "devices", "sdn_frac", "repeat", "only_ip", "young", "link_change", "apply_failed"]
_lock = threading.Lock()
_model = {"clf": None}


def signature(drift):
    """Chữ ký của tập lệch cấu hình để nhận ra lệch lặp lại"""
    keys = sorted(json.dumps({k: d.get(k) for k in ("kind", "switch", "port", "host", "match", "want", "router", "rule")},
                             sort_keys=True, default=str) for d in drift)
    return hashlib.sha1("|".join(keys).encode()).hexdigest()[:16]


def _kind(d):
    """Nhóm loại lệch cấu hình"""
    k = d.get("kind")
    if k in ("gateway", "gwacl", "aclchain", "gwroute", "hostroute"):
        return "gateway"
    if k in ("uplinkqos",):
        return "qos"
    if k == "trunk":
        return "vlan"
    return k if k in KINDS else "other"


def _episode(c, key, run_id):
    """Mã đợt lệch đang kéo dài của lần chạy mạng này; None khi lệch mới xuất hiện hoặc quay lại sau lúc đã hết"""
    last = c.execute("SELECT time, episode FROM drift_events WHERE network = ? AND run_id IS ? ORDER BY id DESC LIMIT 1",
                     (key, run_id)).fetchone()
    state = c.execute("SELECT clean_at FROM assurance WHERE network = ?", (key,)).fetchone()
    if not last or (state and state["clean_at"] and state["clean_at"] >= last["time"]):
        return None
    return last["episode"]


def _starting(st, now):
    """Mạng còn trong 5 phút đầu sau khi dựng: lệch lúc này không tính là sửa tay"""
    started = (st or {}).get("started_at")
    return bool(started) and now - started < STARTUP_S


def features(drift, key, st=None, now=None):
    """Đặc trưng đoán nguyên nhân lệch cấu hình: loại lệch, số thiết bị, lặp lại..."""
    now = now or time.time()
    counts = {k: 0 for k in KINDS}
    devs = set()
    for d in drift:
        counts[_kind(d)] += 1
        devs.add(d.get("switch") or d.get("host") or d.get("router") or d.get("name") or d.get("vtep"))
    sig = signature(drift)
    run_id = (st or {}).get("run_id")
    settled = ((st or {}).get("started_at") or 0) + STARTUP_S
    with db() as c:
        repeat = c.execute("SELECT COUNT(DISTINCT e.episode) FROM drift_events e JOIN drift_events f ON f.id = e.episode "
                           "WHERE e.network = ? AND e.run_id IS ? AND e.signature = ? AND e.time > ? AND f.time >= ? AND e.episode IS NOT ?",
                           (key, run_id, sig, now - 3600, settled, _episode(c, key, run_id))).fetchone()[0]
        links = c.execute("SELECT COUNT(*) FROM alerts WHERE network = ? AND kind IN ('link_down', 'node_down') AND "
                          "(time > ? OR (resolved_at IS NOT NULL AND resolved_at > ?))", (key, now - 120, now - 120)).fetchone()[0]
        failed = c.execute("SELECT COUNT(*) FROM audit WHERE category IN ('intent', 'assurance') AND action LIKE 'Áp dụng%' "
                           "AND result = 'error' AND time > ?", (now - 300,)).fetchone()[0]
    sdn_sw = {d.get("switch") for d in drift if d.get("kind") == "sdn"}
    managed = (st or {}).get("sdn_switches") or None
    started = (st or {}).get("started_at")
    n = len(drift)
    return {**{f"k_{k}": min(v / 5, 1.0) for k, v in counts.items()}, "n": min(n / 10, 1.0), "devices": min(len(devs) / 5, 1.0),
            "sdn_frac": (len(sdn_sw) / max(len(managed), 1)) if managed else min(len(sdn_sw) / 3, 1.0),
            "repeat": min(repeat / 3, 1.0), "only_ip": float(n > 0 and counts["ip"] == n),
            "young": float(bool(started) and now - started < 90), "link_change": float(links > 0),
            "apply_failed": float(failed > 0)}, sig, repeat


def _synthetic(n=700, seed=1):
    """Sinh dữ liệu giả cho từng nguyên nhân lệch cấu hình"""
    r = random.Random(seed)
    out = []
    causes = list(CAUSES)
    for i in range(n):
        c = causes[i % len(causes)]
        f = {k: 0.0 for k in FEATS}
        if c == "onos_restart":
            f["k_sdn"] = r.uniform(0.4, 1)
            f["sdn_frac"] = r.uniform(0.6, 1)
            f["devices"] = r.uniform(0.4, 1)
        elif c == "manual_edit":
            f[r.choice(["k_vlan", "k_acl", "k_qos", "k_gateway"])] = 0.2
            f["devices"] = 0.2
            f["repeat"] = r.uniform(0.34, 1)
        elif c == "host_reset":
            f["k_ip"] = r.uniform(0.2, 0.6)
            f["only_ip"] = 1.0
            f["devices"] = r.uniform(0.2, 0.4)
        elif c == "link_flap":
            f[r.choice(["k_vlan", "k_node", "k_sdn"])] = r.uniform(0.2, 0.6)
            f["link_change"] = 1.0
        elif c == "startup":
            f["young"] = 1.0
            for k in r.sample(["k_vlan", "k_acl", "k_sdn", "k_ip", "k_qos"], 2):
                f[k] = r.uniform(0.2, 1)
        elif c == "partial_apply":
            f["apply_failed"] = 1.0
            f[r.choice(["k_vlan", "k_acl", "k_node", "k_route"])] = r.uniform(0.2, 0.8)
        else:
            f[r.choice(["k_other", "k_node", "k_route", "k_vlan"])] = r.uniform(0.2, 0.6)
        f["n"] = min(1.0, sum(v for k, v in f.items() if k.startswith("k_")))
        if c != "link_flap" and r.random() < 0.3:
            f["link_change"] = 1.0
        if c not in ("partial_apply",) and r.random() < 0.1:
            f["apply_failed"] = 1.0
        for k in f:
            if r.random() < 0.08:
                f[k] = min(1.0, f[k] + r.uniform(0, 0.3))
        out.append(([f[k] for k in FEATS], c))
    return out


def model():
    """Cây quyết định đoán nguyên nhân lệch cấu hình (huấn luyện trên dữ liệu giả)"""
    with _lock:
        if _model["clf"] is not None:
            return _model["clf"]
    try:
        from sklearn.tree import DecisionTreeClassifier
        data = _synthetic()
        clf = DecisionTreeClassifier(max_depth=6, random_state=0).fit([d[0] for d in data], [d[1] for d in data])
    except Exception:
        clf = False
    with _lock:
        _model["clf"] = clf
    return clf


def _rules(f):
    """Luật đoán nguyên nhân lệch cấu hình khi không có mô hình"""
    if f["sdn_frac"] >= 0.5 or f["k_sdn"] >= 0.4:
        return "onos_restart"
    if f["young"]:
        return "startup"
    if f["repeat"] >= 0.34:
        return "manual_edit"
    if f["only_ip"]:
        return "host_reset"
    if f["link_change"]:
        return "link_flap"
    if f["apply_failed"]:
        return "partial_apply"
    return "unknown"


def classify(drift, key, st=None, now=None):
    """-> {cause, label, action, action_label, confidence, how, repeat, features, signature}."""
    f, sig, repeat = features(drift, key, st, now)
    clf = model()
    vec = [f[k] for k in FEATS]
    if clf:
        probs = dict(zip(clf.classes_, clf.predict_proba([vec])[0]))
        cause = max(probs, key=probs.get)
        conf, how = round(float(probs[cause]), 2), "cây quyết định"
        if conf < 0.5:
            cause, conf, how = _rules(f), 0.5, "quy tắc (mô hình phân vân)"
    else:
        cause, conf, how = _rules(f), 0.6, "quy tắc"
    if cause == "manual_edit" and _starting(st, now or time.time()):
        cause = "startup"
    action = DEFAULT_ACTION[cause]
    if cause == "manual_edit" and repeat < 2:
        action = "fix_now"
    return {"cause": cause, "label": CAUSES[cause], "action": action, "action_label": ACTIONS[action], "confidence": conf,
            "how": how, "repeat": repeat, "features": f, "signature": sig}


def record(key, run_id, revision, drift, result):
    """Ghi một lần thấy lệch vào lịch sử drift_events, kèm mã đợt lệch"""
    sw = sorted({str(d.get("switch") or d.get("host") or d.get("router") or "") for d in drift} - {""})
    kinds = {}
    for d in drift:
        kinds[d.get("kind")] = kinds.get(d.get("kind"), 0) + 1
    with db() as c:
        ep = _episode(c, key, run_id)
        rid = c.execute("INSERT INTO drift_events(time, network, run_id, revision, n, signature, kinds, switches, sample, cause, "
                        "action, confidence, episode) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (time.time(), key, run_id, revision, len(drift), result["signature"], json.dumps(kinds), json.dumps(sw[:30]),
                         json.dumps(drift[:10], ensure_ascii=False, default=str), result["cause"], result["action"],
                         result["confidence"], ep)).lastrowid
        if ep is None:
            c.execute("UPDATE drift_events SET episode = ? WHERE id = ?", (rid, rid))
        c.execute("DELETE FROM drift_events WHERE time < ?", (time.time() - 30 * 86400,))


def recent(key, limit=20):
    """Các lần lệch cấu hình gần đây của mạng kèm nguyên nhân và cách xử lý"""
    with db() as c:
        rows = [dict(r) for r in c.execute("SELECT time, n, kinds, switches, cause, action, confidence FROM drift_events "
                                           "WHERE network = ? ORDER BY id DESC LIMIT ?", (key, limit)).fetchall()]
    for r in rows:
        r["kinds"] = json.loads(r["kinds"] or "{}")
        r["switches"] = json.loads(r["switches"] or "[]")
        r["cause_label"] = CAUSES.get(r["cause"], r["cause"])
    return rows
