import json
import re
import threading
import time

from ..ai.text import TfidfIndex
from .db import db
from .network_model import network_label

_lock = threading.Lock()
_cache = {"key": None, "cases": [], "index": None}
FAIL_RE = re.compile(r"#(\d+) (.*?)(?=; #\d+ |\. Đọc lại|$)")


def _key(c):
    """Khóa bộ nhớ đệm từ id lớn nhất của các bảng lịch sử"""
    q = ("SELECT (SELECT MAX(id) FROM revisions), (SELECT MAX(id) FROM audit WHERE result = 'error'), "
         "(SELECT MAX(id) FROM change_requests), (SELECT MAX(id) FROM verify_runs)")
    return tuple(c.execute(q).fetchone())


def _when(t):
    """Thời điểm -> dd/mm hh:mm"""
    return time.strftime("%d/%m %H:%M", time.localtime(t)) if t else ""


def outcomes():
    """[{network, id, type, params, text, time, bad: [{kind, text, time, revision}]}] — chỉ intent có kết quả xấu."""
    with db() as c:
        revs = {r["id"]: dict(r) for r in c.execute("SELECT id, time, network, based_on, snapshot FROM revisions").fetchall()}
        errors = [dict(r) for r in c.execute(
            "SELECT time, action, detail, revision_id FROM audit WHERE result = 'error' AND category IN ('intent', 'assurance') "
            "AND (action = 'Kiểm chứng sau triển khai' OR action LIKE 'Áp dụng%') ORDER BY id").fetchall()]
        reqs = [dict(r) for r in c.execute(
            "SELECT time, network, status, summary, note, proposal, args FROM change_requests WHERE status IN ('rejected', 'failed')").fetchall()]
        runs = [dict(r) for r in c.execute(
            "SELECT time, network, revision_id, trigger, failed FROM verify_runs WHERE passed < total ORDER BY id DESC LIMIT 2000").fetchall()]
    snaps = {}

    def snap(rid):
        """Intent trong bản chụp của phiên bản (có bộ nhớ đệm)"""
        if rid not in snaps:
            r = revs.get(rid)
            snaps[rid] = {i["id"]: i for i in json.loads(r["snapshot"])["intents"]} if r else {}
        return snaps[rid]

    cases = {}

    def case(network, it, rid):
        """Bản ghi kết quả của một intent (tạo nếu chưa có)"""
        k = (network, it["id"], json.dumps([it["type"], it["params"]], sort_keys=True))
        if k not in cases:
            cases[k] = {"network": network, "id": it["id"], "type": it["type"], "params": it["params"],
                        "text": it.get("text") or "", "revision": rid, "time": revs.get(rid, {}).get("time"), "bad": []}
        return cases[k]

    for e in errors:
        rid = e["revision_id"]
        if not rid or rid not in revs:
            continue
        net = revs[rid]["network"]
        if e["action"] == "Kiểm chứng sau triển khai":
            before, after = snap(revs[rid]["based_on"]) if revs[rid]["based_on"] else {}, snap(rid)
            why = (e["detail"] or "").split("không đạt — ", 1)[-1].split(". Tự quay lại")[0]
            for iid, it in after.items():
                if iid not in before or before[iid].get("params") != it.get("params") or before[iid].get("enabled") != it.get("enabled"):
                    case(net, it, rid)["bad"].append({"kind": "rollback", "text": f"bị tự quay lui ({why})", "time": e["time"],
                                                     "revision": rid})
        else:
            for iid, msg in FAIL_RE.findall((e["detail"] or "").split("Không áp dụng được: ", 1)[-1]
                                            if "Không áp dụng được: " in (e["detail"] or "") else ""):
                it = snap(rid).get(int(iid))
                if it:
                    case(net, it, rid)["bad"].append({"kind": "apply", "text": f"áp dụng lỗi: {msg.strip()[:160]}",
                                                     "time": e["time"], "revision": rid})
    for q in reqs:
        try:
            prop = json.loads(q["proposal"] or "{}")
        except ValueError:
            continue
        d = prop.get("diff") or {}
        items = (d.get("added") or []) + [ch.get("after") for ch in d.get("changed") or [] if ch.get("after")]
        label = "bị từ chối khi duyệt" if q["status"] == "rejected" else "không duyệt được"
        for it in items:
            if it and it.get("type"):
                case(q["network"], it, None)["bad"].append({"kind": "rejected", "time": q["time"], "revision": None,
                                                            "text": f"{label}" + (f": {q['note'][:160]}" if q.get("note") else "")})
    seen_fail = set()
    for v in runs:
        rid = v["revision_id"]
        if not rid or rid not in revs:
            continue
        try:
            failed = json.loads(v["failed"] or "[]")
        except ValueError:
            continue
        per = {}
        for f in failed:
            per.setdefault(f.get("intent"), []).append(f.get("text") or "")
        for iid, texts in per.items():
            it = snap(rid).get(iid)
            if not it or (v["network"], iid, rid) in seen_fail:
                continue
            seen_fail.add((v["network"], iid, rid))
            case(v["network"], it, rid)["bad"].append({"kind": "verify", "time": v["time"], "revision": rid,
                                                       "text": f"kiểm chứng {v['trigger']} không đạt: {texts[0][:140]}"})
    return [x for x in cases.values() if x["bad"]]


def _ensure():
    """Kết quả các intent cũ và chỉ mục TF-IDF, tính lại khi lịch sử đổi"""
    with db() as c:
        key = _key(c)
    with _lock:
        if _cache["key"] == key:
            return _cache["cases"], _cache["index"]
    cases = outcomes()
    index = TfidfIndex([x["text"] or json.dumps(x["params"], ensure_ascii=False) for x in cases]) if cases else None
    with _lock:
        _cache.update(key=key, cases=cases, index=index)
    return cases, index


def _set(v):
    """Giá trị -> tập chuỗi thường để so sánh"""
    return {str(x).lower() for x in (v or [])} if isinstance(v, list) else ({str(v).lower()} if v not in (None, "") else set())


def param_sim(type_, a, b):
    """Độ giống tham số 0–1 của hai intent cùng loại."""
    if type_ in ("vlan", "lan", "qos"):
        ha, hb = _set(a.get("hosts")), _set(b.get("hosts"))
        j = len(ha & hb) / len(ha | hb) if ha | hb else 0.0
        same = [a.get(k) == b.get(k) for k in ("vlan_id", "name", "subnet", "rate", "min", "priority") if a.get(k) or b.get(k)]
        return 0.6 * j + 0.4 * (sum(same) / len(same) if same else 0.0)
    if type_ == "block":
        return len(_set([a.get("src"), a.get("dst")]) & _set([b.get("src"), b.get("dst")])) / 2
    if type_ == "sdwan":
        keys = ("app", "site", "preferred", "fallback")
        return sum(a.get(k) == b.get(k) for k in keys) / len(keys)
    if type_ == "route":
        sa, sb = _set(a.get("lans")) | _set(a.get("vlans")), _set(b.get("lans")) | _set(b.get("vlans"))
        return len(sa & sb) / len(sa | sb) if sa | sb else 0.0
    if type_ == "acl":
        keys = ("src", "dst", "src_vlan", "dst_vlan", "service")
        return sum(a.get(k) == b.get(k) for k in keys) / len(keys)
    if type_ == "allow":
        if bool(a.get("deny")) != bool(b.get("deny")):
            return 0.0
        keys = ("src", "dst", "site", "service", "only")
        return sum(a.get(k) == b.get(k) for k in keys) / len(keys)
    return 0.0


def similar(type_, params, text, k=3, min_sim=0.45, exclude=None):
    """Intent cũ cùng loại giống intent đang xem trước, có kết quả xấu -> [{score, network, network_label, id, ...}]."""
    cases, index = _ensure()
    if not cases:
        return []
    tsim = {i: s for i, s in index.query(text or "", len(cases))} if index and text else {}
    out = []
    for i, x in enumerate(cases):
        if x["type"] != type_ or (exclude and (x["network"], x["id"]) == exclude):
            continue
        s = 0.5 * tsim.get(i, 0.0) + 0.5 * param_sim(type_, params or {}, x["params"] or {})
        if s >= min_sim:
            out.append({**x, "score": round(s, 3), "network_label": network_label(x["network"])})
    out.sort(key=lambda x: -x["score"])
    return out[:k]


def warnings_for(items):
    """Câu cảnh báo cho website từ kết quả similar()."""
    out = []
    for x in items:
        bad = x["bad"][-1]
        sim = f"{x['score']:.2f}".replace(".", ",")
        out.append(f"Kinh nghiệm cũ: intent tương tự #{x['id']} ({x['network_label']}, {_when(bad['time'])}) từng "
                   f"{bad['text']} (độ giống {sim}).")
    return out
