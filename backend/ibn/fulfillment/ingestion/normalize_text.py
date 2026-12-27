import math
import re
from collections import Counter, defaultdict

from ...ai import models
from ...ai.text import has_marks, levenshtein, plain

NAME = "normalize_text"
_SOURCES = ("fulfillment/ingestion/normalize_text.py", "fulfillment/ingestion/nlu/dataset.py",
            "fulfillment/ingestion/parser.py")
TOKEN_RE = re.compile(r"\s+|[\w./-]+|[^\w\s]")
PURE = re.compile(r"[^\W\d_]+")
SYLLABLE = re.compile(
    r"(?:ngh|ng|nh|ch|gh|gi|kh|ph|qu|th|tr|[bcdghklmnprstvx])?"
    r"(?:a(?:ch|ng|nh|[cimnoptuy])?|e(?:ch|ng|nh|[cmnoptu])?|i(?:e(?:ng|[cmnptu])|ch|nh|[acmnptu])?"
    r"|oa(?:ch|ng|nh|[cimnpty])?|oe[nt]?|o(?:ng|[cimnpt])?"
    r"|uy(?:e[nt]|ch|nh|[anptu])?|ua(?:ng|[nty])?|ue(?:ch|nh)?|uo(?:ng|[cimnptu])?|u(?:ng|[cimnptu])?"
    r"|y(?:e[mntu])?)|gi")


def _words(text):
    """Các từ thuần chữ trong câu"""
    return [t for t in TOKEN_RE.findall(text) if PURE.fullmatch(t)]
KEYWORDS = {"tao", "vlan", "lan", "chan", "truy", "cap", "gioi", "han", "bang", "thong", "dinh", "tuyen", "giua", "cho",
            "them", "xoa", "uu", "tien", "bao", "dam", "toi", "thieu", "mpls", "internet", "lte", "thoai", "web", "erp",
            "luu", "chi", "nhanh", "phong", "tre", "jitter", "mat", "goi", "switch", "host", "may", "moi", "noi", "vao",
            "ten", "dai", "subnet", "qos", "acl", "block", "create", "limit", "route", "routing", "mbps", "video", "hop",
            "sao", "backup", "duong", "di", "qua", "khong", "duoc", "cam", "ngan", "dich", "vu", "ssh", "ping", "dns",
            "ftp", "telnet", "tat", "ca", "nhung", "cac", "gom", "lap", "dua", "chuyen", "tang", "giam", "muc", "thap",
            "cao", "toc", "do", "lien", "lac", "ket", "huy", "bo", "go", "kinh", "doanh", "ke", "toan", "nhan", "su",
            "ky", "thuat", "phep", "allow", "deny", "priority", "guarantee", "minimum", "maximum", "fallback"}
WORDS = set("""access accounting admin application apps area bandwidth between both branch branches bronze business camera cameras
campus chat client clients control core cost critical data default department device devices dhcp dmz drop email enable
engineering enterprise every external farm file files finance for form from gateway gold group guest guests headquarters high
hosts http https human icmp imap important internal isolate latency link links local login loss low mail management manager
marketing maximum medium minimum monitor most move network networks node nodes normal only ospf other out over path peer port
ports primary print printer printers production protect put rate remote remove resources restrict router routers sales secure
security server servers service services share silver site sites smtp snmp some split staff storage subnets switches system
teams test through throughput traffic transfer trunk udp tcp upload user users vip vlans voice voip vpn wan wifi with zone
zones zoom kbps gbps kbit gbit kb gb""".split())
PHRASES = ("phòng kinh doanh", "phòng kế toán", "phòng nhân sự", "phòng kỹ thuật", "phòng giao dịch", "phòng máy chủ",
           "máy của khách", "máy in", "máy chủ", "giao dịch web", "quản trị", "bảo vệ", "kinh doanh truy cập kế toán",
           "kế toán truy cập kinh doanh", "nhân sự truy cập kỹ thuật", "mạng khách", "cho khách", "kế toán", "nhân sự", "kinh doanh",
           "bỏ giới hạn băng thông", "bỏ chặn", "bỏ intent", "ngừng chặn", "ngừng cho phép khách", "ngừng định tuyến")
PHRASE_WEIGHT = 40


def _corpus():
    """Kho câu để học dạng có dấu của từ"""
    from .nlu import dataset
    from .parser import EXAMPLES
    texts = [d["text"] for d in dataset.generate(3)]
    texts += list(EXAMPLES)
    for vals in dataset.SYN.values():
        texts += [v.strip() for v in vals]
    for temps in dataset.TEMPLATES.values():
        texts += [re.sub(r"\{\w+\}|\[\w+\]", " ", t) for t in temps]
    return texts + list(PHRASES) * PHRASE_WEIGHT


def _known(word):
    """Từ đã đúng, không phải gõ sai: từ khóa, âm tiết tiếng Việt không dấu hợp lệ, từ tiếng Anh thường dùng về mạng"""
    return word in KEYWORDS or word in WORDS or bool(SYLLABLE.fullmatch(word))


def _build():
    """Học bảng dạng có dấu và bigram để thêm dấu / sửa lỗi gõ"""
    forms = defaultdict(Counter)
    uni, bi = Counter(), Counter()
    for text in _corpus():
        words = [w.lower() for w in _words(text)]
        prev = "<s>"
        for w in words:
            forms[plain(w)][w] += 1
            uni[w] += 1
            bi[(prev, w)] += 1
            prev = w
    model = {"forms": {k: dict(v) for k, v in forms.items()}, "uni": dict(uni), "bi": {f"{a}|{b}": n for (a, b), n in bi.items()},
             "total": sum(uni.values())}
    return model, {"words": len(uni), "plain_words": len(forms), "bigrams": len(bi)}


def model():
    """Mô hình chuẩn hóa câu (huấn luyện ở nền nếu chưa có)"""
    return models.get(NAME, models.key_of(*_SOURCES), _build, background=True)


def warm_up():
    """Nạp sẵn mô hình chuẩn hóa câu"""
    model()


def _protected(tok):
    """Không sửa: có số, viết liền / viết hoa ngoài chữ đầu (KeToan, MPLS), host, đã có dấu."""
    return (any(c.isdigit() for c in tok) or any(c.isupper() for c in tok[1:]) or has_marks(tok)
            or not re.fullmatch(r"[A-Za-z]+", tok))


def _typo(word, m):
    """Từ khóa gần nhất với từ gõ sai (khoảng cách sửa 1–2)"""
    p = word.lower()
    if p in m["forms"] or len(p) < 3 or _known(p):
        return None
    limit = 1 if len(p) <= 5 else 2
    best = None
    for k in KEYWORDS:
        if abs(len(k) - len(p)) > limit or k == p:
            continue
        d = levenshtein(p, k, limit)
        if d <= limit and (best is None or d < best[0] or (d == best[0] and m["uni"].get(k, 0) > m["uni"].get(best[1], 0))):
            best = (d, k)
    return best[1] if best else None


def _viterbi(cands, m):
    """cands: [[(dạng có dấu, log P(dạng | không dấu))]] -> chuỗi dạng có dấu có xác suất cao nhất"""
    V = len(m["uni"]) or 1
    bi, uni = m["bi"], m["uni"]

    def lp(a, b):
        """Log xác suất bigram có làm trơn"""
        return math.log((bi.get(f"{a}|{b}", 0) + 0.1) / (uni.get(a, 0) + 0.1 * V)) if a != "<s>" else \
            math.log((bi.get(f"<s>|{b}", 0) + 0.1) / (m["total"] / 10 + 0.1 * V))

    best = {"<s>": (0.0, [])}
    for options in cands:
        nxt = {}
        for w, emit in options:
            score, path = max(((s + lp(prev, w) + emit, p) for prev, (s, p) in best.items()), key=lambda x: x[0])
            nxt[w] = (score, path + [w])
        best = nxt
    return max(best.values(), key=lambda x: x[0])[1]


def restore(text):
    """Câu -> (câu đã chuẩn hóa, [{from, to}])."""
    m = model()
    if m is None or not text:
        return text, []
    toks = TOKEN_RE.findall(text)
    words = [(i, t) for i, t in enumerate(toks) if PURE.fullmatch(t)]
    if not words:
        return text, []
    marked = sum(1 for _, t in words if has_marks(t))
    restore_marks = marked / len(words) < 0.15
    out = list(toks)
    changes = []
    fixed = {}
    for i, t in words:
        if _protected(t) or t.lower() in m["forms"]:
            continue
        k = _typo(t, m)
        if k:
            fixed[i] = k
    if restore_marks:
        cands, idx = [], []
        for i, t in words:
            p = fixed.get(i, t.lower())
            if _protected(t) and i not in fixed:
                cands.append([(f"<{t.lower()}>", 0.0)])
            else:
                opts = m["forms"].get(plain(p))
                if opts:
                    tot = sum(opts.values())
                    cands.append([(w, math.log(n / tot)) for w, n in sorted(opts.items(), key=lambda x: -x[1])[:6]])
                else:
                    cands.append([(p, 0.0)])
            idx.append(i)
        path = _viterbi(cands, m)
        for i, w in zip(idx, path):
            if w.startswith("<") and w.endswith(">"):
                continue
            orig = toks[i]
            new = w[:1].upper() + w[1:] if orig[:1].isupper() else w
            if new != orig:
                out[i] = new
    else:
        for i, k in fixed.items():
            orig = toks[i]
            out[i] = k[:1].upper() + k[1:] if orig[:1].isupper() else k
    for i, t in words:
        if out[i] != t:
            changes.append({"from": t, "to": out[i]})
    if not changes:
        return text, []
    return "".join(out), changes
