import json
import threading
import time

SETTINGS_KEY = "ai_settings"

B = "bool"
FEATURES = {
    "SL01": {"name": "Lọc câu ngoài phạm vi / chỉ thị lạ trước khi gọi LLM", "group": "Sàng lọc & hiểu ý định",
             "where": "fulfillment/ingestion/screen.py", "tech": "TF-IDF + Logistic Regression (4 lớp) + mẫu chỉ thị lạ",
             "settings": {"on": (True, B), "min_conf": (0.9, (0.5, 0.999))}},
    "SL02": {"name": "Tách câu chứa nhiều intent (mô hình ranh giới)", "group": "Sàng lọc & hiểu ý định",
             "where": "fulfillment/ingestion/nlu/segment.py", "tech": "CRF gán nhãn B-SEG / I-SEG",
             "settings": {"on": (True, B), "min_conf": (0.6, (0.3, 0.99))}},
    "SL03": {"name": "Độ tin cậy bản dịch LLM (bỏ phiếu + ý kiến thứ hai)", "group": "Sàng lọc & hiểu ý định",
             "where": "fulfillment/ingestion/llm.py, understand.py", "tech": "Self-consistency của LLM; so với học máy",
             "settings": {"second_opinion": (True, B), "votes": (1, (1, 5)), "min_conf": (0.6, (0.3, 0.99))}},
    "SL04": {"name": "Kiểm tra nghĩa bằng dịch ngược", "group": "Sàng lọc & hiểu ý định",
             "where": "fulfillment/ingestion/backcheck.py", "tech": "Đặc trưng phủ định / chiều / trường + Logistic Regression",
             "settings": {"on": (True, B), "min_score": (0.5, (0.1, 0.95))}},
    "SL05": {"name": "Liên kết thực thể mờ (phòng kế toán → LAN KeToan)", "group": "Sàng lọc & hiểu ý định",
             "where": "fulfillment/ingestion/entities.py", "tech": "TF-IDF n-gram ký tự, Jaro-Winkler, từ điển phòng ban",
             "settings": {"on": (True, B), "min_score": (0.75, (0.5, 0.99))}},
    "SL06": {"name": "Học từ phản hồi người dùng (học chủ động, few-shot động)", "group": "Sàng lọc & hiểu ý định",
             "where": "ssot/nlu_feedback.py, llm.user_prompt", "tech": "Uncertainty sampling; kNN TF-IDF chọn ví dụ",
             "settings": {"on": (True, B), "fewshot": (3, (0, 5)), "train": (True, B)}},
    "SL07": {"name": "Cảnh báo theo intent tương tự trong lịch sử", "group": "Sàng lọc & hiểu ý định",
             "where": "ssot/history.py", "tech": "TF-IDF cosine + độ giống tham số (kNN)",
             "settings": {"on": (True, B), "min_sim": (0.45, (0.2, 0.95))}},
    "SL08": {"name": "Khôi phục dấu, sửa lỗi gõ trước khi gửi LLM", "group": "Sàng lọc & hiểu ý định",
             "where": "fulfillment/ingestion/normalize_text.py", "tech": "Mô hình bigram + Viterbi; khoảng cách sửa",
             "settings": {"on": (True, B)}},
    "SL09": {"name": "Nhập intent bằng giọng nói", "group": "Sàng lọc & hiểu ý định",
             "where": "frontend: IntentComposer (Web Speech API)", "tech": "Nhận dạng tiếng nói của trình duyệt",
             "settings": {"on": (True, B)}},
    "KT01": {"name": "Điểm rủi ro của yêu cầu thay đổi, phân cấp phê duyệt", "group": "Sàng lọc trước triển khai",
             "where": "risk.py, lifecycle._proposal, approval.approve", "tech": "Hồi quy logistic Bayes (tiên nghiệm chuyên gia, MAP + Laplace)",
             "settings": {"on": (True, B), "low": (0.3, (0.05, 0.9)), "high": (0.6, (0.1, 0.99)),
                          "auto_approve_low": (False, B), "high_needs_other": (False, B)}},
    "BL01": {"name": "Đề xuất cách sửa intent lỗi / xung đột", "group": "Báo lỗi & giải thích",
             "where": "fulfillment/translation/repair.py", "tech": "Quy tắc sinh phương án + Logistic Regression xếp hạng",
             "settings": {"on": (True, B)}},
    "BL02": {"name": "Giải thích lỗi kỹ thuật (kho tri thức lỗi)", "group": "Báo lỗi & giải thích",
             "where": "errkb.py, errkb.jsonl", "tech": "Che giá trị + TF-IDF kNN + mẫu",
             "settings": {"on": (True, B)}},
    "BL05": {"name": "Gom cảnh báo thành sự cố", "group": "Báo lỗi & giải thích",
             "where": "ssot/alerts.py, assurance/incidents.py", "tech": "Gom cụm thời gian + khoảng cách topo; luật kết hợp",
             "settings": {"on": (True, B), "window": (300, (30, 3600))}},
    "DX02": {"name": "Gợi ý con số (ngưỡng SLA, băng thông QoS, cỡ dải IP)", "group": "Đề xuất",
             "where": "fulfillment/translation/suggest.py", "tech": "Ước lượng phân vị p95",
             "settings": {"on": (True, B)}},
    "DX03": {"name": "Gợi ý intent tiếp theo, hoàn thành câu", "group": "Đề xuất",
             "where": "fulfillment/ingestion/autocomplete.py", "tech": "Chuỗi Markov loại intent; n-gram",
             "settings": {"on": (True, B)}},
    "CD01": {"name": "Phân rã intent nghiệp vụ thành nhiều intent", "group": "Chuyển đổi & mô hình mạng",
             "where": "llm.decompose, interaction.analyze_many", "tech": "LLM đầu ra có cấu trúc (danh sách)",
             "settings": {"on": (True, B)}},
    "CD02": {"name": "Dự đoán hiệu năng trước khi triển khai (what-if)", "group": "Chuyển đổi & mô hình mạng",
             "where": "assurance/twin.py", "tech": "Mô hình hàng đợi M/M/1 khớp từ số đo (trễ nền + thời gian chờ)",
             "settings": {"on": (True, B)}},
    "CD03": {"name": "Suy luận vai trò thiết bị và vùng mạng", "group": "Chuyển đổi & mô hình mạng",
             "where": "ssot/roles.py", "tech": "Đặc trưng đồ thị + cây quyết định; Louvain",
             "settings": {"on": (True, B), "min_conf": (0.7, (0.5, 0.99))}},
    "CD04": {"name": "Gợi ý phương án theo mục tiêu (câu trừu tượng)", "group": "Chuyển đổi & mô hình mạng",
             "where": "ingestion/goal_ml.py, ingestion/goals.py, planning/goal_plan.py",
             "tech": "TF-IDF + hồi quy logistic (loại mục tiêu, vai trò từng phòng / ứng dụng), LLM khi chưa chắc; mô phỏng để lập phương án",
             "settings": {"on": (True, B), "guess": (True, B)}},
    "GS01": {"name": "Ngưỡng động, phát hiện bất thường cho Sức khỏe mạng", "group": "Giám sát & bất thường",
             "where": "assurance/anomaly.py", "tech": "EWMA + z-score / MAD; Isolation Forest",
             "settings": {"on": (True, B), "z": (4.0, (2.0, 10.0)), "persist": (3, (1, 20))}},
    "GS02": {"name": "Giám sát thích nghi (đo dày khi có thay đổi, chọn cặp đo)", "group": "Giám sát & bất thường",
             "where": "assurance/adaptive.py, health.pick_pairs", "tech": "CUSUM; phủ tập hợp + UCB",
             "settings": {"on": (True, B), "fast_interval": (10, (5, 60)), "boost_seconds": (300, (60, 3600))}},
    "GS03": {"name": "Dự báo tải liên kết, cảnh báo trước khi nghẽn", "group": "Giám sát & bất thường",
             "where": "assurance/forecast.py", "tech": "Holt xu hướng tắt dần ETS(A,Ad,N), α β φ chọn theo SSE",
             "settings": {"on": (True, B), "horizon_min": (10, (1, 60)), "threshold": (80, (30, 100))}},
    "GS04": {"name": "Phát hiện cấu hình lạ ngoài phạm vi intent", "group": "Giám sát & bất thường",
             "where": "assurance/unmanaged.py", "tech": "Tần suất mẫu flow + Isolation Forest",
             "settings": {"on": (True, B), "every": (4, (1, 60))}},
    "SW01": {"name": "Dự báo vi phạm SLA, chọn đường SD-WAN chủ động", "group": "SD-WAN thông minh",
             "where": "fulfillment/translation/sdwan_ml.py",
             "tech": "Gradient Boosting trên xu hướng số đo của đường: đoán vi phạm do trễ, jitter, không đoán mất gói hay đứt đường; "
                     "chỉ đoán khi đường đã đạt SLA suốt W lần đo",
             "settings": {"mode": ("shadow", ("rule", "shadow", "ml")), "prob": (0.7, (0.5, 0.99)), "when": ("flex", ("flex", "now")),
                          "lock": (False, B)}},
    "KP01": {"name": "Chẩn đoán nguyên nhân khi kiểm chứng không đạt", "group": "Chẩn đoán & khắc phục",
             "where": "assurance/diagnose.py", "tech": "Network tomography Boolean + cây quyết định",
             "settings": {"on": (True, B)}},
    "KP02": {"name": "Phân loại nguồn gốc lệch cấu hình", "group": "Chẩn đoán & khắc phục",
             "where": "assurance/drift_cause.py", "tech": "Cây quyết định trên đặc trưng lệch",
             "settings": {"on": (True, B)}},
    "DT02": {"name": "Bộ sinh kịch bản sự cố có nhãn", "group": "Dữ liệu & đánh giá",
             "where": "baselines/faults.py, ssot/faults.py", "tech": "Không phải AI: tạo dữ liệu có nhãn",
             "settings": {}},
}

_lock = threading.Lock()
_cache = {"at": 0.0, "value": None}
CACHE_SECONDS = 2.0


def defaults():
    """Giá trị mặc định của mọi cài đặt chức năng AI"""
    return {code: {k: v for k, (v, _) in f["settings"].items()} for code, f in FEATURES.items()}


def _read_saved():
    """Cài đặt chức năng AI đã lưu trong cơ sở dữ liệu"""
    from ..ssot import runtime
    try:
        return json.loads(runtime.setting(SETTINGS_KEY, "{}") or "{}")
    except Exception:
        return {}


def settings():
    """Cài đặt đầy đủ {mã: {tên: giá trị}} (mặc định + phần đã lưu)."""
    now = time.time()
    with _lock:
        if _cache["value"] is not None and now - _cache["at"] < CACHE_SECONDS:
            return _cache["value"]
    out = defaults()
    for code, vals in (_read_saved() or {}).items():
        if code in out and isinstance(vals, dict):
            for k, v in vals.items():
                if k in out[code]:
                    out[code][k] = v
    with _lock:
        _cache.update(at=now, value=out)
    return out


def get(code, key="on", default=None):
    """Một cài đặt của một chức năng; chức năng không có cài đặt đó -> default."""
    return settings().get(code, {}).get(key, default)


def on(code):
    """Chức năng có đang bật không (chức năng không có công tắc "on" coi như bật)."""
    v = settings().get(code, {})
    return bool(v.get("on", True))


def _check(code, key, value):
    """Kiểm tra và ép kiểu một giá trị cài đặt chức năng AI"""
    if code not in FEATURES or key not in FEATURES[code]["settings"]:
        raise ValueError(f"Không có cài đặt {code}.{key}")
    _, rule = FEATURES[code]["settings"][key]
    if rule == B:
        if not isinstance(value, bool):
            raise ValueError(f"{code}.{key} phải là bật / tắt")
        return value
    if isinstance(rule, tuple) and rule and all(isinstance(x, str) for x in rule):
        if value not in rule:
            raise ValueError(f"{code}.{key} phải là một trong: {', '.join(rule)}")
        return value
    lo, hi = rule
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{code}.{key} phải là số")
    if not lo <= value <= hi:
        raise ValueError(f"{code}.{key} phải từ {lo:g} đến {hi:g}")
    default = FEATURES[code]["settings"][key][0]
    return int(value) if isinstance(default, int) and not isinstance(default, bool) else float(value)


def save(changes):
    """Lưu thay đổi {mã: {tên: giá trị}} (chỉ phần gửi lên); sai -> ValueError."""
    from ..ssot import runtime
    if not isinstance(changes, dict):
        raise ValueError("Cài đặt không hợp lệ")
    saved = _read_saved() or {}
    for code, vals in changes.items():
        if not isinstance(vals, dict):
            raise ValueError(f"Cài đặt của {code} không hợp lệ")
        for k, v in vals.items():
            saved.setdefault(code, {})[k] = _check(code, k, v)
    k1 = saved.get("KT01", {})
    low = k1.get("low", FEATURES["KT01"]["settings"]["low"][0])
    high = k1.get("high", FEATURES["KT01"]["settings"]["high"][0])
    if low >= high:
        raise ValueError("KT01: ngưỡng rủi ro Thấp phải nhỏ hơn ngưỡng Cao")
    runtime.set_setting(SETTINGS_KEY, json.dumps(saved))
    with _lock:
        _cache.update(at=0.0, value=None)
    return settings()


def describe():
    """Danh mục chức năng cho website: mã, tên, nhóm, chỗ gắn, kỹ thuật, cài đặt hiện tại kèm ràng buộc."""
    cur = settings()
    out = []
    for code, f in FEATURES.items():
        rules = {}
        for k, (dv, rule) in f["settings"].items():
            if rule == B:
                rules[k] = {"kind": "bool", "default": dv}
            elif isinstance(rule, tuple) and rule and all(isinstance(x, str) for x in rule):
                rules[k] = {"kind": "choice", "choices": list(rule), "default": dv}
            else:
                rules[k] = {"kind": "number", "min": rule[0], "max": rule[1], "default": dv}
        out.append({"code": code, "name": f["name"], "group": f["group"], "where": f["where"], "tech": f["tech"],
                    "settings": cur.get(code, {}), "rules": rules})
    return out
