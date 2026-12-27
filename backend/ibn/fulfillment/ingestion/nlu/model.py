import hashlib
import importlib.util
import json
import pickle
import threading
import time
from collections import Counter
from importlib import metadata
from pathlib import Path

from .... import config
from . import dataset, features

CLASSIFIER_C = 10.0
CRF_PARAMS = {"c1": 0.05, "c2": 0.01, "max_iterations": 200, "feature.possible_transitions": True}
_SOURCES = ("nlu/dataset.py", "nlu/features.py", "nlu/model.py", "parser.py")

_lock = threading.Lock()
_state = {"model": None, "thread": None, "error": None, "libs": None}


def libs_ok():
    """Đã cài sklearn và pycrfsuite chưa"""
    if _state["libs"] is None:
        _state["libs"] = all(importlib.util.find_spec(m) for m in ("sklearn", "pycrfsuite"))
    return _state["libs"]


def _extra():
    """Dữ liệu thêm ngoài câu sinh từ mẫu, cho bộ phân loại loại intent: câu người dùng thật đã được duyệt"""
    items, sig = [], []
    try:
        from ....ai import settings as ai
        if ai.get("SL06", "train", True):
            from ....ssot import nlu_feedback
            items += nlu_feedback.training_data()
            sig.append("fb" + nlu_feedback.signature())
    except Exception:
        pass
    return items, "|".join(sig)


def _key(extra_sig=None):
    """Khóa mô hình từ mã nguồn, phiên bản thư viện và dữ liệu thêm"""
    h = hashlib.sha256()
    base = Path(__file__).resolve().parent.parent
    for name in _SOURCES:
        h.update((base / name).read_bytes())
    for dist in ("scikit-learn", "python-crfsuite"):
        try:
            h.update(metadata.version(dist).encode())
        except metadata.PackageNotFoundError:
            pass
    h.update((extra_sig if extra_sig is not None else _extra()[1]).encode())
    return h.hexdigest()[:16]


class Model:
    def __init__(self, clf, crf_path, meta):
        """Mô hình hiểu câu: bộ phân loại loại intent và CRF gán nhãn trường"""
        import pycrfsuite
        self.clf, self.meta = clf, meta
        self._tagger = pycrfsuite.Tagger()
        self._tagger.open(str(crf_path))
        self._tag_lock = threading.Lock()

    def predict(self, text):
        """Câu -> {"type", "confidence", "probs", "tokens": [(từ, đầu, cuối)], "tags": nhãn BIO từng từ}."""
        toks = features.tokenize(text)
        words = [t for t, _, _ in toks]
        probs = self.clf.predict_proba([features.class_text(words)])[0]
        i = int(probs.argmax())
        type_ = str(self.clf.classes_[i])
        tags = []
        if type_ != "khac" and words:
            with self._tag_lock:
                tags = list(self._tagger.tag(features.crf_features(words, type_)))
        return {"type": type_, "confidence": float(probs[i]), "tokens": toks, "tags": tags,
                "probs": {str(c): round(float(p), 4) for c, p in zip(self.clf.classes_, probs)}}


def train(directory=None, seed=0):
    """Sinh dữ liệu, huấn luyện cả hai mô hình, ghi vào directory (mặc định NLU_DIR) -> Model."""
    import pycrfsuite
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import FeatureUnion, Pipeline

    directory = Path(directory or config.NLU_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    data = dataset.generate(seed)
    extra, extra_sig = _extra()
    known = {d["type"] for d in data}
    extra = [(t, y) for t, y in extra if y in known]
    t1 = time.time()
    clf = Pipeline([
        ("tfidf", FeatureUnion([
            ("ky_tu", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True, min_df=2)),
            ("tu", TfidfVectorizer(analyzer="word", ngram_range=(1, 2), token_pattern=r"\S+", sublinear_tf=True)),
        ])),
        ("lr", LogisticRegression(C=CLASSIFIER_C, max_iter=3000)),
    ])
    X = [features.class_text(d["tokens"]) for d in data]
    y = [d["type"] for d in data]
    for text, typ in extra:
        X += [features.class_text([t for t, _, _ in features.tokenize(text)])] * 3
        y += [typ] * 3
    clf.fit(X, y)
    t2 = time.time()
    trainer = pycrfsuite.Trainer(verbose=False)
    for d in data:
        if d["type"] != "khac":
            trainer.append(features.crf_features(d["tokens"], d["type"]), d["tags"])
    trainer.set_params(CRF_PARAMS)
    trainer.train(str(directory / "slots.crfsuite.tmp"))
    t3 = time.time()

    meta = {
        "key": _key(extra_sig), "trained_at": round(time.time()), "seed": seed, "sentences": len(data),
        "extra_sentences": len(extra),
        "per_type": dict(Counter(d["type"] for d in data)),
        "seconds": {"data": round(t1 - t0, 2), "classifier": round(t2 - t1, 2), "crf": round(t3 - t2, 2)},
        "crf_params": CRF_PARAMS, "classifier_c": CLASSIFIER_C,
    }
    (directory / "slots.crfsuite.tmp").replace(directory / "slots.crfsuite")
    with open(directory / "classifier.pkl.tmp", "wb") as f:
        pickle.dump(clf, f)
    (directory / "classifier.pkl.tmp").replace(directory / "classifier.pkl")
    (directory / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    return Model(clf, directory / "slots.crfsuite", meta)


def load(directory=None):
    """Mô hình đã lưu, nếu khớp khóa với mã nguồn hiện tại; không có / cũ / hỏng -> None."""
    directory = Path(directory or config.NLU_DIR)
    try:
        meta = json.loads((directory / "meta.json").read_text(encoding="utf-8"))
        if meta.get("key") != _key():
            return None
        with open(directory / "classifier.pkl", "rb") as f:
            clf = pickle.load(f)
        return Model(clf, directory / "slots.crfsuite", meta)
    except Exception:
        return None


def _prepare():
    """Nạp hoặc huấn luyện bộ hiểu câu học máy ở nền"""
    try:
        m, how = load(), "nạp từ"
        if m is None:
            m, how = train(), "huấn luyện, lưu ở"
        _state["model"] = m
        print(f"[nlu] Bộ hiểu câu học máy sẵn sàng ({how} {config.NLU_DIR}; {m.meta['sentences']} câu huấn luyện).",
              flush=True)
    except Exception as e:
        _state["error"] = f"{type(e).__name__}: {e}"
        print(f"[nlu] Không dùng được bộ hiểu câu học máy: {_state['error']}", flush=True)


def get(wait=False):
    """Mô hình đã sẵn sàng, hoặc None."""
    if _state["model"] is not None or not libs_ok():
        return _state["model"]
    with _lock:
        if _state["thread"] is None:
            _state["thread"] = threading.Thread(target=_prepare, name="nlu-train", daemon=True)
            _state["thread"].start()
        th = _state["thread"]
    if wait:
        th.join()
    return _state["model"]


def retrain_async():
    """Dữ liệu thêm đã đổi (người quản trị vừa duyệt câu phản hồi, bật dữ liệu tăng cường): học lại ở luồng nền"""
    if not libs_ok():
        return False
    cur = _state["model"]
    if cur is not None and cur.meta.get("key") == _key():
        return False

    def run():
        """Huấn luyện lại bộ hiểu câu ở nền"""
        try:
            _state["model"] = train()
            print("[nlu] Đã học lại bộ hiểu câu học máy với dữ liệu thêm.", flush=True)
        except Exception as e:
            print(f"[nlu] Học lại lỗi: {e}", flush=True)

    threading.Thread(target=run, name="nlu-retrain", daemon=True).start()
    return True


def unavailable_reason():
    """Vì sao chưa dùng được mô hình (hiện cho người dùng khi phải dùng parser quy tắc)."""
    if not libs_ok():
        return "chưa cài scikit-learn / python-crfsuite"
    if _state["error"]:
        return f"mô hình lỗi: {_state['error']}"
    return "mô hình đang huấn luyện lần đầu"
