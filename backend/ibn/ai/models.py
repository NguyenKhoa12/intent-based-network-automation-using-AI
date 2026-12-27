import hashlib
import json
import os
import pickle
import threading
import time
from importlib import metadata
from pathlib import Path

from .. import config

AI_DIR = Path(os.environ.get("AI_DIR", config.NLU_DIR.parent / "ai")).expanduser()
_BASE = Path(__file__).resolve().parent.parent

_lock = threading.Lock()
_mem = {}
_jobs = {}
_errors = {}
_failed = {}
RETRY_S = 300
LOCKS = {"sdwan_ml": "SW01"}


def libs_ok(*mods):
    """Có đủ thư viện không (mặc định scikit-learn + numpy)."""
    import importlib.util
    return all(importlib.util.find_spec(m) for m in (mods or ("sklearn", "numpy")))


def key_of(*sources, extra=""):
    """Khóa mô hình: băm các file nguồn (đường dẫn tính từ ibn/) + phiên bản thư viện + phần thêm."""
    h = hashlib.sha256()
    for name in sources:
        try:
            h.update((_BASE / name).read_bytes())
        except OSError:
            h.update(name.encode())
    for dist in ("scikit-learn", "numpy", "python-crfsuite"):
        try:
            h.update(metadata.version(dist).encode())
        except metadata.PackageNotFoundError:
            pass
    h.update(str(extra).encode())
    return h.hexdigest()[:16]


def _path(name):
    """Đường dẫn file pickle của mô hình"""
    return AI_DIR / f"{name}.pkl"


def _read(name):
    """Dữ liệu mô hình đã lưu trên đĩa (khóa nào cũng được), lỗi thì None"""
    try:
        with open(_path(name), "rb") as f:
            return pickle.load(f)
    except Exception:
        return None


def load(name, key):
    """Mô hình đã lưu nếu đúng khóa, không thì None."""
    data = _read(name)
    return data if data and data.get("key") == key else None


def _same_code(a, b):
    """Hai khóa dạng <mã nguồn>:<dữ liệu> có cùng phần mã nguồn không"""
    return ":" in a and ":" in b and a.split(":", 1)[0] == b.split(":", 1)[0]


def save(name, key, obj, meta=None):
    """Lưu mô hình kèm khóa dữ liệu và thông tin huấn luyện ra file"""
    AI_DIR.mkdir(parents=True, exist_ok=True)
    data = {"key": key, "obj": obj, "meta": {**(meta or {}), "trained_at": round(time.time()), "name": name}}
    tmp = _path(name).with_suffix(".tmp")
    with open(tmp, "wb") as f:
        pickle.dump(data, f)
    tmp.replace(_path(name))
    (AI_DIR / f"{name}.json").write_text(json.dumps(data["meta"], ensure_ascii=False, default=str), encoding="utf-8")
    return data


def _train(name, key, build):
    """Huấn luyện một mô hình ở nền rồi lưu vào bộ nhớ và file"""
    try:
        t0 = time.time()
        obj, meta = build()
        meta = {**(meta or {}), "seconds": round(time.time() - t0, 2)}
        data = save(name, key, obj, meta)
        with _lock:
            _mem[name] = data
            _errors.pop(name, None)
            _failed.pop(name, None)
        print(f"[ai] Đã huấn luyện mô hình {name} ({meta['seconds']} s).", flush=True)
    except Exception as e:
        with _lock:
            _errors[name] = f"{type(e).__name__}: {e}"
            _failed[name] = (key, time.time())
        print(f"[ai] Không huấn luyện được mô hình {name}: {_errors[name]}", flush=True)
    finally:
        with _lock:
            _jobs.pop(name, None)


def _locked(name):
    """Mô hình đang bị khóa tự học lại (cài đặt lock của chức năng dùng nó)"""
    from . import settings
    code = LOCKS.get(name)
    return bool(code and settings.get(code, "lock", False))


def _held(name, key):
    """Mô hình đang dùng (bộ nhớ, rồi đĩa) nếu cùng mã nguồn, bất kể dữ liệu mới; None nếu chưa có"""
    with _lock:
        cur = _mem.get(name)
    data = cur or _read(name)
    if not data or not (data.get("key") == key or _same_code(data.get("key", ""), key)):
        return None
    with _lock:
        _mem[name] = data
    return data["obj"]


def get(name, key, build, background=True, wait=False, stale=False):
    """Lấy mô hình `name` đúng khóa `key` từ bộ nhớ, đĩa hoặc huấn luyện bằng build(); stale: dùng tạm mô hình cũ trong lúc học lại"""
    if _locked(name):
        held = _held(name, key)
        if held is not None:
            return held
    with _lock:
        cur = _mem.get(name)
        if cur and cur["key"] == key:
            return cur["obj"]
        old = cur if stale and cur and _same_code(cur["key"], key) else None
    if old is None:
        data = _read(name)
        if data and data.get("key") == key:
            with _lock:
                _mem[name] = data
            return data["obj"]
        if stale and data and _same_code(data.get("key", ""), key):
            with _lock:
                _mem[name] = data
            old = data
    fallback = old["obj"] if old else None
    if not background:
        _train(name, key, build)
        with _lock:
            cur = _mem.get(name)
        return cur["obj"] if cur and cur["key"] == key else fallback
    with _lock:
        th = _jobs.get(name)
        failed = _failed.get(name)
        if th is None and not (stale and failed and failed[0] == key and time.time() - failed[1] < RETRY_S):
            th = threading.Thread(target=_train, args=(name, key, build), name=f"ai-{name}", daemon=True)
            _jobs[name] = th
            th.start()
    if wait and th is not None:
        th.join()
        with _lock:
            cur = _mem.get(name)
        if cur and cur["key"] == key:
            return cur["obj"]
    return fallback


def meta(name):
    """Thông tin mô hình đã nạp / đã lưu (thời điểm huấn luyện, số mẫu, số đo) — cho trang Chức năng hệ thống."""
    with _lock:
        cur = _mem.get(name)
        if cur:
            return {**cur["meta"], "state": "ready"}
        if name in _jobs:
            return {"state": "training"}
        if name in _errors:
            return {"state": "error", "error": _errors[name]}
    try:
        return {**json.loads((AI_DIR / f"{name}.json").read_text(encoding="utf-8")), "state": "saved"}
    except (OSError, ValueError):
        return {"state": "none"}


def forget(name):
    """Bỏ mô hình trong bộ nhớ (lần sau nạp / học lại theo khóa mới)."""
    with _lock:
        _mem.pop(name, None)
