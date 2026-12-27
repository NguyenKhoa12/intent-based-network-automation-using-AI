from . import sdwan_ml

SURE = 0.95
STEP_LATENCY = 0.01
STEP_JITTER = 0.03


def rising(samples, sla):
    """Trễ (hoặc jitter khi jitter gần ngưỡng hơn) ở lần đo mới nhất còn tăng so với lần trước không"""
    if len(samples) < 2 or not (samples[0]["up"] and samples[1]["up"]):
        return False
    (lat, jit), (lat0, jit0) = (((s["latency"] or 0) / sla["latency"], (s["jitter"] or 0) / sla["jitter"]) for s in samples[:2])
    return lat - lat0 >= STEP_LATENCY if lat >= jit else jit - jit0 >= STEP_JITTER


def confirmed(samples, sla, now_prob, prob, clf):
    """SW01 có được chuyển đường ở lần đo này không: chắc chắn thì chuyển ngay, lưng chừng thì lần đo trước cũng phải báo và số đo còn đang xấu đi"""
    if now_prob is None:
        return False
    if now_prob >= SURE:
        return True
    before = sdwan_ml.predict(clf, samples[1:], sla)
    return before is not None and before >= prob and rising(samples, sla)


def choose(rule, p, model_, site, history, current, since, now, prob=0.7, clf=None, peer=None, **limits):
    """Quyết định của SW01 theo cách linh hoạt; chưa đủ chắc thì trả lại quyết định của luật (rule)"""
    clf = clf if clf is not None else sdwan_ml.model()
    d = sdwan_ml.choose_ml(p, model_, site, history, current, since, now, prob=prob, clf=clf, peer=peer, **limits)
    if not d or d.get("chooser") != "ml" or not d["switch"]:
        return d
    if confirmed(history.get(current) or [], p["sla"], (d.get("probs") or {}).get(current), prob, clf):
        return d
    return {**rule, "chooser": "rule", "probs": d["probs"], "waiting": True} if rule else None
