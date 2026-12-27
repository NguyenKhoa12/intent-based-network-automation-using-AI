import random
import re

from ....ai import models
from . import dataset, features

NAME = "segment"
_SOURCES = ("fulfillment/ingestion/nlu/segment.py", "fulfillment/ingestion/nlu/dataset.py",
            "fulfillment/ingestion/nlu/features.py")
CONNECTORS = [" và ", ", ", " rồi ", ", đồng thời ", ", sau đó ", " đồng thời ", " sau đó ", " and ", " then ",
              ", tiếp theo ", ", thêm nữa ", " và sau đó ", ", và ", " cùng lúc ", ", ngoài ra "]
LEADS = {"tao", "lap", "thiet", "dung", "khoi", "create", "cau", "dinh", "chan", "block", "deny", "cam", "ngan", "khong",
         "gioi", "limit", "bao", "uu", "prioritize", "them", "add", "bo", "dua", "gan", "chuyen", "xoa", "go", "huy",
         "delete", "remove", "thoai", "web", "erp", "sao", "video", "hop", "voip", "backup", "qos", "vlan", "route",
         "acl", "assign", "put", "move", "allow", "dat", "cap", "gom", "nhom", "xep", "mo", "tang", "giam", "ha"}
CRF_PARAMS = {"c1": 0.1, "c2": 0.01, "max_iterations": 150, "feature.possible_transitions": True}


def _sentences(seed):
    """Câu đơn từ dữ liệu sinh (bỏ câu ngoài phạm vi)"""
    return [d["text"] for d in dataset.generate(seed) if d["type"] != "khac"]


def _example(parts, joins):
    """Ghép các câu -> (từ, nhãn)."""
    text, spans = "", []
    for k, p in enumerate(parts):
        if k:
            text += joins[k - 1]
        spans.append((len(text), len(text) + len(p)))
        text += p
    words, tags = [], []
    cur = None
    for tok, a, b in features.tokenize(text):
        k = next((i for i, (s0, s1) in enumerate(spans) if a >= s0 and b <= s1), None)
        words.append(tok)
        if k is None:
            tags.append("O")
            cur = None
        else:
            tags.append("I-SEG" if k == cur else "B-SEG")
            cur = k
    return words, tags


def generate(seed=11, n=4000):
    """Sinh câu ghép từ 1–3 câu đơn kèm nhãn ranh giới để huấn luyện tách câu"""
    r = random.Random(seed)
    sents = _sentences(seed)
    out = []
    for _ in range(n):
        k = r.choices([1, 2, 3], weights=[4, 5, 1])[0]
        parts = [s.rstrip(" .!") for s in r.sample(sents, k)]
        for i in range(1, k):
            if r.random() < 0.7:
                parts[i] = parts[i][:1].lower() + parts[i][1:]
        out.append(_example(parts, [r.choice(CONNECTORS) for _ in range(k - 1)]))
    return out


def crf_features(words):
    """Đặc trưng CRF của từng từ để tách câu"""
    ws = [features.norm(w) for w in words]
    ss = [features.shape(w) for w in words]
    n = len(words)
    out = []
    for i, w in enumerate(ws):
        f = ["bias", f"w={w}", f"s={ss[i]}", f"lead={w in LEADS}", f"pos={'dau' if i == 0 else 'giua'}"]
        for d in (-3, -2, -1, 1, 2):
            j = i + d
            if 0 <= j < n:
                f += [f"w{d:+d}={ws[j]}", f"s{d:+d}={ss[j]}", f"lead{d:+d}={ws[j] in LEADS}"]
            else:
                f.append(f"w{d:+d}=<bien>")
        prev = ws[i - 1] if i else "<bien>"
        nxt = ws[i + 1] if i + 1 < n else "<bien>"
        f += [f"w-1|w={prev}|{w}", f"w|w+1={w}|{nxt}", f"lead|w+1={w in LEADS}|{nxt in LEADS}"]
        out.append(f)
    return out


def _build():
    """Huấn luyện CRF tách câu"""
    import pycrfsuite

    data = generate()
    cut = int(len(data) * 0.9)
    trainer = pycrfsuite.Trainer(verbose=False)
    for words, tags in data[:cut]:
        trainer.append(crf_features(words), tags)
    trainer.set_params(CRF_PARAMS)
    models.AI_DIR.mkdir(parents=True, exist_ok=True)
    path = models.AI_DIR / "segment.crfsuite"
    trainer.train(str(path))
    tagger = pycrfsuite.Tagger()
    tagger.open(str(path))
    ok_count = total = 0
    for words, tags in data[cut:]:
        pred = tagger.tag(crf_features(words))
        total += 1
        ok_count += int(sum(t == "B-SEG" for t in pred) == sum(t == "B-SEG" for t in tags))
    model_bytes = path.read_bytes()
    meta = {"sentences": len(data), "holdout_count_accuracy": round(ok_count / max(total, 1), 4),
            "note": "đúng số intent trên câu ghép sinh tự động để dành (10%)"}
    return model_bytes, meta


_taggers = {}


def _tagger():
    """Bộ gán nhãn CRF tách câu (huấn luyện ở nền nếu chưa có)"""
    if not models.libs_ok("pycrfsuite"):
        return None
    key = models.key_of(*_SOURCES)
    blob = models.get(NAME, key, _build, background=True)
    if blob is None:
        return None
    if key not in _taggers:
        import pycrfsuite
        path = models.AI_DIR / f"segment-{key}.crfsuite"
        if not path.exists():
            models.AI_DIR.mkdir(parents=True, exist_ok=True)
            path.write_bytes(blob)
        t = pycrfsuite.Tagger()
        t.open(str(path))
        import threading
        _taggers.clear()
        _taggers[key] = (t, threading.Lock())
    return _taggers[key]


def warm_up():
    """Nạp sẵn mô hình tách câu"""
    _tagger()


def segments(text):
    """Câu -> [{"text", "start", "end", "confidence"}] theo mô hình (một đoạn = câu một intent)"""
    tg = _tagger()
    if tg is None:
        return None
    tagger, lock = tg
    toks = features.tokenize(text)
    if not toks:
        return []
    words = [t for t, _, _ in toks]
    with lock:
        tags = tagger.tag(crf_features(words))
        marg = [tagger.marginal("B-SEG", i) if t == "B-SEG" else 0.0 for i, t in enumerate(tags)]
    out, cur = [], None
    for i, ((tok, a, b), tag) in enumerate(zip(toks, tags)):
        if tag == "B-SEG" or (tag == "I-SEG" and cur is None):
            if cur:
                out.append(cur)
            cur = {"start": a, "end": b, "confidence": marg[i] if tag == "B-SEG" else 0.5}
        elif tag == "I-SEG" and cur:
            cur["end"] = b
        else:
            if cur:
                out.append(cur)
                cur = None
    if cur:
        out.append(cur)
    for s in out:
        s["text"] = re.sub(r"^[\s,;]+|[\s,;.]+$", "", text[s["start"]:s["end"]])
    return [s for s in out if s["text"]]


def split(text, min_conf=0.6):
    """Các câu con nếu mô hình chắc câu có từ hai intent trở lên (mọi ranh giới có xác suất >= min_conf)"""
    segs = segments(text)
    if not segs or len(segs) < 2:
        return []
    if any(s["confidence"] < min_conf for s in segs[1:]):
        return []
    return segs
