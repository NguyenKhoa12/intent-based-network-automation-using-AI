import math
import re
import unicodedata
from collections import Counter


def plain(s):
    """Bỏ dấu tiếng Việt, chữ thường: "Chặn" -> "chan"."""
    s = unicodedata.normalize("NFD", str(s or ""))
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return s.replace("đ", "d").replace("Đ", "D").lower()


def squash(s):
    """Chỉ còn chữ không dấu và số: "Kế toán" -> "ketoan"."""
    return re.sub(r"[^a-z0-9]", "", plain(s))


def has_marks(s):
    """Câu có dấu tiếng Việt không (ít nhất một ký tự có dấu / đ)."""
    return any(unicodedata.category(c) == "Mn" for c in unicodedata.normalize("NFD", str(s or ""))) or "đ" in str(s).lower()


_MASKS = [
    (re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I), " <uuid> "),
    (re.compile(r"\bof:[0-9a-f]{16}\b", re.I), " <dev> "),
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}(?:/\d{1,2})?(?::\d+)?\b"), " <ip> "),
    (re.compile(r"\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b", re.I), " <mac> "),
    (re.compile(r"\b0x[0-9a-f]+\b", re.I), " <hex> "),
    (re.compile(r"\b[0-9a-f]{12,}\b", re.I), " <hex> "),
    (re.compile(r"#\d+"), " <id> "),
    (re.compile(r"\bh\d{1,6}\b", re.I), " <host> "),
    (re.compile(r"(?<![a-z])(?:/[\w.\-]+){2,}"), " <path> "),
    (re.compile(r"\b\d+(?:[.,]\d+)?\b"), " <so> "),
]


def mask(text):
    """Che giá trị cụ thể (IP, MAC, id, host hN, đường dẫn, số) để hai thông báo cùng dạng trông giống nhau."""
    s = plain(text)
    for rx, rep in _MASKS:
        s = rx.sub(rep, s)
    return re.sub(r"\s+", " ", s).strip()


def words(text):
    """Tách từ (chữ thường, không dấu)"""
    return re.findall(r"[a-z0-9<>_]+", plain(text))


def levenshtein(a, b, limit=None):
    """Khoảng cách sửa (Damerau: tính cả đảo hai ký tự kề nhau)."""
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if limit is not None and abs(la - lb) > limit:
        return limit + 1
    prev2, prev = None, list(range(lb + 1))
    for i in range(1, la + 1):
        cur = [i] + [0] * lb
        for j in range(1, lb + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if prev2 is not None and i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                cur[j] = min(cur[j], prev2[j - 2] + 1)
        if limit is not None and min(cur) > limit:
            return limit + 1
        prev2, prev = prev, cur
    return prev[lb]


def jaro_winkler(a, b, p=0.1):
    """Độ giống Jaro-Winkler 0–1 (hợp với tên ngắn, gõ sai / viết tắt)."""
    if a == b:
        return 1.0 if a else 0.0
    la, lb = len(a), len(b)
    if not la or not lb:
        return 0.0
    rng = max(max(la, lb) // 2 - 1, 0)
    ma, mb = [False] * la, [False] * lb
    m = 0
    for i in range(la):
        for j in range(max(0, i - rng), min(i + rng + 1, lb)):
            if not mb[j] and a[i] == b[j]:
                ma[i] = mb[j] = True
                m += 1
                break
    if not m:
        return 0.0
    t, k = 0, 0
    for i in range(la):
        if ma[i]:
            while not mb[k]:
                k += 1
            if a[i] != b[k]:
                t += 1
            k += 1
    jaro = (m / la + m / lb + (m - t / 2) / m) / 3
    prefix = 0
    for x, y in zip(a[:4], b[:4]):
        if x != y:
            break
        prefix += 1
    return jaro + prefix * p * (1 - jaro)


def ngrams(s, n=3):
    """Đếm n-gram ký tự của chuỗi"""
    s = f" {s} "
    return Counter(s[i:i + n] for i in range(max(len(s) - n + 1, 1)))


def ngram_sim(a, b, n=3):
    """Cosine trên n-gram ký tự (không cần scikit-learn) — dùng cho tên ngắn."""
    ca, cb = ngrams(a, n), ngrams(b, n)
    dot = sum(v * cb.get(k, 0) for k, v in ca.items())
    na = math.sqrt(sum(v * v for v in ca.values()))
    nb = math.sqrt(sum(v * v for v in cb.values()))
    return dot / (na * nb) if na and nb else 0.0


class TfidfIndex:
    def __init__(self, texts, prep=None):
        """Chỉ mục TF-IDF để tìm câu gần nhất (sklearn, thiếu thì dùng n-gram)"""
        self.prep = prep or (lambda t: plain(t))
        self.texts = list(texts)
        docs = [self.prep(t) for t in self.texts]
        self._sk = None
        try:
            from sklearn.feature_extraction.text import TfidfVectorizer
            from sklearn.pipeline import FeatureUnion
            if docs:
                self._sk = FeatureUnion([
                    ("c", TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), sublinear_tf=True)),
                    ("w", TfidfVectorizer(analyzer="word", token_pattern=r"[^\s]+", sublinear_tf=True)),
                ])
                self._m = self._sk.fit_transform(docs)
        except ImportError:
            self._sk = None
        if self._sk is None:
            self._docs = [ngrams(d, 3) for d in docs]

    def query(self, text, k=5):
        """[(vị trí, độ giống 0–1)] tốt nhất trước."""
        if not self.texts:
            return []
        q = self.prep(text)
        if self._sk is not None:
            v = self._sk.transform([q])
            sims = (self._m @ v.T).toarray().ravel() / 2.0
        else:
            cq = ngrams(q, 3)
            nq = math.sqrt(sum(x * x for x in cq.values())) or 1.0
            sims = []
            for d in self._docs:
                dot = sum(val * d.get(g, 0) for g, val in cq.items())
                nd = math.sqrt(sum(x * x for x in d.values())) or 1.0
                sims.append(dot / (nq * nd))
        order = sorted(range(len(self.texts)), key=lambda i: -sims[i])[:k]
        return [(i, float(sims[i])) for i in order]
