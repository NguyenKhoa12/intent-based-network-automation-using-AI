import re

from ..parser import plain

TOKEN_RE = re.compile(
    r"\d{1,3}(?:\.\d{1,3}){3}(?:\s*/\s*\d{1,2})?"
    r"|\d+(?:[.,]\d+)?[^\W\d_]*"
    r"|[^\W\d_][\w-]*"
    r"|[^\w\s]"
)
WINDOW = 3


def tokenize(text):
    """Câu -> [(từ gốc, vị trí đầu, vị trí cuối)]."""
    return [(m.group(), m.start(), m.end()) for m in TOKEN_RE.finditer(text)]


def shape(tok):
    """Dạng của từ: host | ip | so | thapphan | so_donvi (60ms) | chu_so (core1, cn2) | chu | dau."""
    p = plain(tok)
    if re.fullmatch(r"h\d{1,6}", p):
        return "host"
    if re.fullmatch(r"\d{1,3}(?:\.\d{1,3}){3}(?:\s*/\s*\d{1,2})?", p):
        return "ip"
    if p.isdigit():
        return "so"
    if re.fullmatch(r"\d+[.,]\d+", p):
        return "thapphan"
    if re.fullmatch(r"\d+(?:[.,]\d+)?[a-z]+", p):
        return "so_donvi"
    if re.fullmatch(r"[a-z][a-z_-]*\d+", p):
        return "chu_so"
    if re.fullmatch(r"[a-z][\w-]*", p):
        return "chu"
    return "dau"


def norm(tok):
    """Dạng chuẩn của một từ cho cả hai mô hình (bỏ dấu, chữ thường, giá trị cụ thể thay bằng dạng chung)."""
    s = shape(tok)
    if s in ("host", "ip", "so", "thapphan"):
        return f"<{s}>"
    p = plain(tok)
    if s == "so_donvi":
        return "<so>" + re.sub(r"[\d.,]+", "", p)
    if s == "chu_so":
        return re.sub(r"\d+", "0", p)
    return p


def class_text(words):
    """Câu (danh sách từ gốc) -> chuỗi đưa vào bộ phân loại loại intent."""
    return " ".join(norm(w) for w in words)


def crf_features(words, intent_type):
    """Đặc trưng từng từ cho CRF."""
    ws = [norm(w) for w in words]
    ss = [shape(w) for w in words]
    n = len(words)
    clause, k = [], 0
    for w in ws:
        clause.append(min(k, 3))
        k += w in (",", ";")
    out = []
    for i, w in enumerate(ws):
        t = intent_type
        f = ["bias", f"w={w}", f"s={ss[i]}", f"t={t}", f"t|s={t}|{ss[i]}", f"t|w={t}|{w}",
             f"p3={w[:3]}", f"x3={w[-3:]}", f"c={clause[i]}"]
        if words[i][:1].isupper():
            f.append("hoa")
        if any(a.islower() and b.isupper() for a, b in zip(words[i], words[i][1:])):
            f.append("camel")
        for d in range(-WINDOW, WINDOW + 1):
            if d == 0:
                continue
            j = i + d
            if 0 <= j < n:
                f += [f"w{d:+d}={ws[j]}", f"s{d:+d}={ss[j]}"]
            else:
                f.append(f"w{d:+d}=<bien>")
        prev = ws[i - 1] if i > 0 else "<bien>"
        prev2 = ws[i - 2] if i > 1 else "<bien>"
        nxt = ws[i + 1] if i + 1 < n else "<bien>"
        f += [f"w-1|w={prev}|{w}", f"w-2|w-1={prev2}|{prev}", f"w|w+1={w}|{nxt}", f"t|w-1={t}|{prev}"]
        out.append(f)
    return out
