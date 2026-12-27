import json
import time
from pathlib import Path

from .. import llm
from ..parser import IntentError, parse
from ..understand import understand
from . import decode, model

TEST_SET = Path(__file__).with_name("test_set.jsonl")


def load(path=None):
    """Đọc tập kiểm tra bộ hiểu câu (jsonl)"""
    return [json.loads(line) for line in Path(path or TEST_SET).read_text(encoding="utf-8").splitlines() if line.strip()]


def _pairs(params):
    """params -> tập cặp (tham số, giá trị) có nghĩa; số đổi về float để 100 và 100.0 là một."""
    out = set()
    for k, v in (params or {}).items():
        if isinstance(v, dict):
            out |= {(f"{k}.{kk}", float(vv)) for kk, vv in v.items() if vv is not None}
        elif isinstance(v, list):
            out |= {(k, x) for x in v}
        elif v not in (None, "", 0, False):
            out.add((k, float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v))
    return out


def _ml_only(text):
    """Chỉ mô hình học máy, không dự phòng bằng quy tắc."""
    pred = model.get(wait=True).predict(text)
    if pred["type"] == "khac":
        raise IntentError("Ngoài phạm vi.")
    return decode.build(pred["type"], pred["tokens"], pred["tags"], text)


def _llm_only(text):
    """Chỉ LLM, không dự phòng: gọi lỗi (mạng, khóa, quá giờ, trả lời sai định dạng) tính là câu sai."""
    try:
        return llm.understand(text)[:2]
    except llm.LLMError as e:
        raise IntentError(f"LLM lỗi: {e}") from None


def _screen_verdict(text):
    """SL01: thông báo từ chối của bộ lọc cho câu (None = cho qua) — giống interaction.analyze làm."""
    from ....ai import settings as ai
    from .. import screen
    from ..parser import OUT_OF_SCOPE
    from ..understand import SUPPORTED
    r = screen.screen(text)
    try:
        parse(text)
        parses, rule_msg = True, None
    except IntentError as e:
        parses, rule_msg = False, (str(e) if str(e) in OUT_OF_SCOPE else None)
    return screen.verdict(r, ai.get("SL01", "min_conf", 0.9), parses, rule_msg, SUPPORTED)


def screened(fn):
    """Bộ lọc SL01 chạy trước bộ hiểu câu: câu bị chặn tính là câu bị từ chối (đúng nếu đáp án là từ chối)."""
    def run(text):
        """Lọc câu ngoài phạm vi trước khi đưa vào bộ hiểu câu"""
        msg = _screen_verdict(text)
        if msg:
            raise IntentError(msg)
        return fn(text)
    return run


PARSERS = {
    "Quy tắc": parse,
    "Học máy": _ml_only,
    "Kết hợp": lambda text: understand(text, "ml")[:2],
    "Lọc+Kết hợp": screened(lambda text: understand(text, "ml")[:2]),
}


def screen_report(items):
    """SL01 trên tập kiểm tra: câu phải từ chối bị chặn sớm bao nhiêu, câu hợp lệ bị chặn nhầm bao nhiêu, ms/câu."""
    from .. import screen
    screen.model(wait=True)
    tp = fp = fn = tn = 0
    ms = 0.0
    wrong = []
    for it in items:
        t0 = time.perf_counter()
        blocked = bool(_screen_verdict(it["text"]))
        ms += (time.perf_counter() - t0) * 1000
        must = it["type"] is None
        if blocked and must:
            tp += 1
        elif blocked:
            fp += 1
            wrong.append(it["text"])
        elif must:
            fn += 1
        else:
            tn += 1
    return {"blocked_ok": tp, "blocked_wrong": fp, "missed": fn, "passed_ok": tn,
            "precision": round(tp / (tp + fp), 3) if tp + fp else None, "recall": round(tp / (tp + fn), 3) if tp + fn else None,
            "false_block_rate": round(fp / (fp + tn), 4) if fp + tn else None, "ms": round(ms / max(len(items), 1), 2),
            "llm_calls_saved": tp + fp, "wrongly_blocked": wrong[:20]}


def _outcome(it, fn):
    """Kết quả của một bộ hiểu câu trên một câu có đáp án."""
    t0 = time.perf_counter()
    try:
        got_type, got = fn(it["text"])
        why = None
    except IntentError as e:
        got_type, got, why = None, None, str(e)
    ms = (time.perf_counter() - t0) * 1000
    gp, ep = _pairs(got), _pairs(it["params"])
    ok_type = got_type == it["type"]
    exact = ok_type and gp == ep
    return {"type_ok": ok_type, "exact": exact, "tp": len(gp & ep), "fp": len(gp - ep), "fn": len(ep - gp), "ms": ms,
            "error": None if exact else {"text": it["text"], "expected": [it["type"], it["params"]],
                                         "got": [got_type, got] if why is None else why}}


def _aggregate(outcomes):
    """Gộp kết quả từng câu -> số đo của cả nhóm câu."""
    r = {"n": len(outcomes), "type_ok": 0, "exact": 0, "tp": 0, "fp": 0, "fn": 0, "ms": 0.0, "errors": []}
    for o in outcomes:
        for k in ("type_ok", "exact", "tp", "fp", "fn", "ms"):
            r[k] += o[k]
        if o["error"]:
            r["errors"].append(o["error"])
    p = r["tp"] / (r["tp"] + r["fp"]) if r["tp"] + r["fp"] else 1.0
    rc = r["tp"] / (r["tp"] + r["fn"]) if r["tp"] + r["fn"] else 1.0
    r.update(precision=p, recall=rc, f1=2 * p * rc / (p + rc) if p + rc else 0.0, ms=r["ms"] / max(r["n"], 1))
    return r


def run(items, fn):
    """Chạy một bộ hiểu câu trên cả tập -> số đo + danh sách câu sai."""
    return _aggregate([_outcome(it, fn) for it in items])


def groups_of(items):
    """Nhóm câu để báo số đo: toàn bộ, rồi từng nguồn câu khi có từ hai nguồn trở lên"""
    sources = sorted({it.get("nguon", "") for it in items})
    out = {"toan_bo": list(range(len(items)))}
    if len(sources) > 1:
        out.update({s or "khong_ghi": [i for i, it in enumerate(items) if it.get("nguon", "") == s] for s in sources})
    return out


def compare(items, parsers, progress=None):
    """Mỗi bộ hiểu câu chạy MỘT lần trên mỗi câu (LLM tốn thời gian / tiền: không gọi lại cho từng nhóm)"""
    total, done = len(items) * len(parsers), 0
    per = {}
    for name, fn in parsers.items():
        per[name] = []
        for it in items:
            per[name].append(_outcome(it, fn))
            done += 1
            if progress:
                progress(done, total)
    return {g: {name: _aggregate([per[name][i] for i in idx]) for name in parsers} for g, idx in groups_of(items).items()}


def parsers_for(use_llm):
    """Các bộ hiểu câu đem so -> (bảng tên: hàm, thông tin LLM hoặc None)."""
    parsers = dict(PARSERS)
    llm_info = None
    if use_llm:
        try:
            cfg = llm.provider_config()
        except llm.LLMError as e:
            raise ValueError(f"Không dùng được LLM: {e}.") from None
        if not cfg["model"]:
            raise ValueError(f"Chưa chọn model của {cfg['label']} (trang Hệ thống › Mô hình ngôn ngữ (LLM)).")
        parsers["LLM"] = _llm_only
        parsers["Lọc+LLM"] = screened(_llm_only)
        llm_info = {"provider": cfg["name"], "model": cfg["model"], "label": cfg["label"]}
    if model.get(wait=True) is None:
        raise ValueError(f"Không dùng được mô hình học máy: {model.unavailable_reason()}.")
    from .. import screen
    screen.model(wait=True)
    return parsers, llm_info


def _pct(a, n):
    """Chuỗi tỉ lệ a/n (phần trăm)"""
    return f"{a}/{n} ({100 * a / n:.1f}%)".replace(".", ",") if n else "-"


def _row(name, r):
    """Một dòng bảng kết quả chấm của một bộ hiểu câu"""
    prf = f"{r['precision']:.2f} / {r['recall']:.2f} / {r['f1']:.2f}".replace(".", ",")
    ms = f"{r['ms']:.2f}".replace(".", ",")
    return f"{name:<14}{_pct(r['type_ok'], r['n']):<19}{_pct(r['exact'], r['n']):<19}{prf:<22}{ms}"


def evaluate(path=None, show_errors=False, use_llm=False, extra=None):
    """In bảng so sánh các bộ hiểu câu -> kết quả đầy đủ (dict)"""
    items = load(path) + list(extra or [])
    try:
        parsers, llm_info = parsers_for(use_llm)
    except ValueError as e:
        raise SystemExit(str(e)) from None
    m = model.get(wait=True)
    sources = sorted({it.get("nguon", "") for it in items})
    print(f"Tập kiểm tra: {Path(path or TEST_SET).name}{' + câu nhập trên website' if extra else ''} — {len(items)} câu ("
          + ", ".join(f"{s or 'không ghi nguồn'}: {sum(it.get('nguon', '') == s for it in items)}" for s in sources) + ")")
    print(f"Mô hình: {m.meta['sentences']} câu huấn luyện sinh tự động; huấn luyện "
          f"{m.meta['seconds']['classifier'] + m.meta['seconds']['crf']:.1f} s".replace(".", ","))
    if llm_info:
        print(f"LLM: {llm_info['label']} — {llm_info['model']}")
    results = compare(items, parsers)
    for group, rows in results.items():
        n = next(iter(rows.values()))["n"]
        print(f"\n{'Toàn bộ' if group == 'toan_bo' else 'Nguồn: ' + group} ({n} câu)")
        print(f"{'Bộ hiểu câu':<14}{'Đúng loại':<19}{'Đúng hoàn toàn':<19}{'Tham số P / R / F1':<22}ms/câu")
        for name, r in rows.items():
            print(_row(name, r))
    if show_errors:
        for name, r in results["toan_bo"].items():
            print(f"\n--- {name}: {len(r['errors'])} câu chưa đúng hoàn toàn")
            for e in r["errors"]:
                print(f"  {e['text']}\n     cần: {e['expected']}\n     ra : {e['got']}")
    sr = screen_report(items)
    print(f"\nBộ lọc SL01 (trước khi gọi bộ hiểu câu): chặn đúng {sr['blocked_ok']}, chặn nhầm {sr['blocked_wrong']}, "
          f"lọt {sr['missed']} câu phải từ chối; tỷ lệ chặn nhầm câu hợp lệ {sr['false_block_rate']}; "
          f"{sr['ms']} ms/câu; tiết kiệm {sr['llm_calls_saved']} lần gọi LLM".replace(".", ","))
    return {"test_set": str(Path(path or TEST_SET)), "model": m.meta, "llm": llm_info, "results": results, "screen": sr}
