import time

from . import models
from . import settings as ai

MODEL_OF = {"SL01": "screen", "SL02": "segment", "SL04": "backcheck", "SL08": "normalize_text",
            "SW01": "sdwan_ml", "CD03": "roles", "CD04": "goals"}


def _count(c, sql, args=()):
    """Chạy câu SQL đếm, lỗi thì None"""
    try:
        return c.execute(sql, args).fetchone()[0]
    except Exception:
        return None


def data_counts():
    """Số bản ghi dữ liệu mà các chức năng AI đang dùng"""
    from ..ssot.db import db
    with db() as c:
        return {
            "nlu_feedback": _count(c, "SELECT COUNT(*) FROM nlu_feedback"),
            "fix_choices": _count(c, "SELECT COUNT(*) FROM fix_choices"),
            "alerts": _count(c, "SELECT COUNT(*) FROM alerts"),
            "alerts_open": _count(c, "SELECT COUNT(*) FROM alerts WHERE resolved_at IS NULL"),
            "traffic_samples": _count(c, "SELECT COUNT(*) FROM traffic_samples"),
            "drift_events": _count(c, "SELECT COUNT(*) FROM drift_events"),
            "sdwan_shadow": _count(c, "SELECT COUNT(*) FROM sdwan_shadow"),
            "fault_labels": _count(c, "SELECT COUNT(*) FROM fault_labels"),
            "errkb_unknown": _count(c, "SELECT COUNT(*) FROM errkb_unknown"),
            "wan_samples": _count(c, "SELECT COUNT(*) FROM wan_samples"),
            "health_samples": _count(c, "SELECT COUNT(*) FROM health_samples"),
            "revisions": _count(c, "SELECT COUNT(*) FROM revisions"),
            "change_requests": _count(c, "SELECT COUNT(*) FROM change_requests"),
            "sessions": _count(c, "SELECT COUNT(*) FROM sessions"),
        }


def _extra(code):
    """Số đo riêng của từng chức năng (nhẹ, không gọi mạng)."""
    if code == "SL06":
        from ..ssot import nlu_feedback
        return nlu_feedback.stats()
    if code == "BL01":
        from ..fulfillment.translation import repair
        from ..ssot import fixes
        return {"choices": fixes.count(), "min_choices": repair.MIN_CHOICES}
    if code == "BL02":
        from .. import errkb
        return {"entries": len(errkb.load()), "unknown": len(errkb.unknown(1000))}
    if code == "SL03":
        from ..fulfillment.ingestion.nlu import model
        m = model._state["model"]
        return {"ml_ready": m is not None, "ml_sentences": m.meta.get("sentences") if m else None,
                "ml_extra": m.meta.get("extra_sentences") if m else None}
    if code == "KT01":
        from .. import risk
        m = risk._cache.get("model")
        return {"model": "bayes" if m else "prior", "trained_on": (m or {}).get("_n"), "failed_on": (m or {}).get("_pos")}
    return None


def overview():
    """[{code, name, group, where, tech, settings, rules, model, extra}] + dữ liệu đã thu."""
    t0 = time.time()
    feats = ai.describe()
    for f in feats:
        name = MODEL_OF.get(f["code"])
        f["model"] = models.meta(name) if name else None
        try:
            f["extra"] = _extra(f["code"])
        except Exception as e:
            f["extra"] = {"error": str(e)}
    try:
        counts = data_counts()
    except Exception as e:
        counts = {"error": str(e)}
    return {"features": feats, "data": counts, "libs": {"sklearn": models.libs_ok("sklearn"), "numpy": models.libs_ok("numpy"),
                                                       "pycrfsuite": models.libs_ok("pycrfsuite")},
            "ai_dir": str(models.AI_DIR), "ms": round((time.time() - t0) * 1000)}
