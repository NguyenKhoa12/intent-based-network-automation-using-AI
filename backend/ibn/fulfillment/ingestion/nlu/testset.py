import json
import secrets
import threading
import time

from ....config import NLU_DIR
from . import evaluate

FILE_NAME = "test_set_nguoi.jsonl"
SOURCE = "người viết"
MAX_ITEMS = 2000
MAX_TEXT = 300
MAX_PARAMS = 2000
TYPES = ("vlan", "block", "lan", "lan_add", "lan_delete", "sdwan", "qos", "route", "acl")

_lock = threading.Lock()
_job = {"state": "idle"}


def path():
    """Đường dẫn file tập kiểm tra người viết"""
    return NLU_DIR / FILE_NAME


def load():
    """Mọi câu người viết đã nhập (file chưa có -> [])."""
    p = path()
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def _write(items):
    """Ghi lại toàn bộ tập kiểm tra (ghi file tạm rồi thay)"""
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(it, ensure_ascii=False) + "\n" for it in items), encoding="utf-8")
    tmp.replace(p)


def _clean_value(v, depth=0):
    """Giá trị tham số đáp án: chỉ kiểu JSON đơn giản (số, chữ, đúng/sai, null, danh sách, bảng một tầng)."""
    if v is None or isinstance(v, (bool, int, float, str)):
        return v
    if isinstance(v, list) and depth < 2:
        return [_clean_value(x, depth + 1) for x in v]
    if isinstance(v, dict) and depth < 1:
        return {str(k): _clean_value(x, depth + 1) for k, x in v.items()}
    raise ValueError("Tham số đáp án chỉ gồm số, chữ, danh sách hoặc bảng một tầng.")


def clean(text, type_, params):
    """Câu + đáp án từ website -> (text, type, params) đã kiểm tra."""
    text = (text or "").strip()
    if not text or len(text) > MAX_TEXT:
        raise ValueError(f"Câu phải có từ 1 đến {MAX_TEXT} ký tự.")
    if type_ is None:
        return text, None, None
    if type_ not in TYPES:
        raise ValueError("Loại intent của đáp án không hợp lệ.")
    if not isinstance(params, dict) or not params:
        raise ValueError("Đáp án cần tham số (bảng tên tham số: giá trị).")
    params = _clean_value(params)
    if len(json.dumps(params, ensure_ascii=False)) > MAX_PARAMS:
        raise ValueError("Tham số đáp án quá dài.")
    return text, type_, params


def add(text, type_, params, author):
    """Thêm một câu; trùng nguyên văn câu đã có -> ValueError."""
    text, type_, params = clean(text, type_, params)
    with _lock:
        items = load()
        if len(items) >= MAX_ITEMS:
            raise ValueError(f"Tập câu đã đủ {MAX_ITEMS} câu.")
        if any(it["text"].casefold() == text.casefold() for it in items):
            raise ValueError("Câu này đã có trong tập.")
        it = {"id": secrets.token_hex(4), "nguon": SOURCE, "text": text, "type": type_, "params": params,
              "tac_gia": author, "luc": round(time.time())}
        _write(items + [it])
    return it


def remove(item_id):
    """Xóa một câu theo mã -> câu đã xóa; không có -> KeyError."""
    with _lock:
        items = load()
        hit = next((it for it in items if it.get("id") == item_id), None)
        if hit is None:
            raise KeyError(item_id)
        _write([it for it in items if it is not hit])
    return hit


def status():
    """Trạng thái lượt đánh giá gần nhất: {state, done, total, started, finished, use_llm, llm, results, error}."""
    with _lock:
        return json.loads(json.dumps(_job))


def start(use_llm, by):
    """Chạy đánh giá trong luồng nền."""
    with _lock:
        if _job.get("state") == "running":
            raise ValueError("Đang có một lượt đánh giá chạy, đợi xong rồi chạy lại.")
    parsers, llm_info = evaluate.parsers_for(use_llm)
    base, human = evaluate.load(), load()
    items = base + human
    with _lock:
        _job.clear()
        _job.update(state="running", done=0, total=len(items) * len(parsers), started=time.time(), finished=None,
                    use_llm=bool(use_llm), llm=llm_info, by=by, results=None, error=None,
                    sizes={"co_san": len(base), "nguoi": len(human)})

    def progress(done, total):
        """Cập nhật tiến độ chấm"""
        with _lock:
            _job.update(done=done, total=total)

    def work():
        """Chấm tập kiểm tra ở nền và lưu kết quả"""
        try:
            res = evaluate.compare(items, parsers, progress)
            with _lock:
                _job.update(state="done", results=res, finished=time.time())
        except Exception as e:
            with _lock:
                _job.update(state="error", error=str(e) or type(e).__name__, finished=time.time())

    threading.Thread(target=work, name="nlu-eval", daemon=True).start()
    return status()
