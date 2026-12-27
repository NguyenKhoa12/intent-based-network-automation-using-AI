import re
from pathlib import Path

from ...ai import models
from .parser import plain

NAME = "goals"
DATA = "goal_sentences.txt"
NONE = "none"
TARGET, AGAINST, NOISE = "target", "against", "noise"
KINDS = {"zone": "zvung", "app": "zung", "dept": "zphongla", "site": "zcn"}
SPAN = 5
TIGHT = 12
JOIN = re.compile(r"\s*(?:,|va|voi|lan|cung|cung voi|va ca|&|\+)\s*(?:(?:ca|phong|ben|bo phan|nhom|doi|khu|vung|cac|may)\s+)*")
MARK = 0.3
_SOURCES = tuple(f"fulfillment/ingestion/{n}" for n in (DATA, "goal_ml.py", "goals.py", "parser.py"))


def masked(t, mentions):
    """Câu bỏ dấu, thay tên phòng, ứng dụng, chi nhánh bằng một chữ chung -> (các chữ, {thứ tự mục nhắc tới: vị trí chữ})"""
    words, at, pos = [], {}, 0
    for k, m in enumerate(mentions):
        words += re.findall(r"[a-z0-9/]+", t[pos:m["at"]])
        at[k] = len(words)
        words.append(KINDS[m["kind"]])
        pos = max(pos, m["end"])
    return words + re.findall(r"[a-z0-9/]+", t[pos:]), at


def goal_text(a):
    """Câu đã che tên riêng, đưa vào bộ phân loại loại mục tiêu"""
    return " ".join(masked(a["plain"], a["mentions"])[0])


def goal_marks(a):
    """Dấu hiệu bộ quy tắc đọc được của một câu, làm đặc trưng rời"""
    return {f"sg{s}": MARK for s in a["signs"]} | {f"rq{q}": MARK for q in a["guards"]}


class Kind:
    def __init__(self, words, marks, clf):
        """Hai bộ rút đặc trưng và bộ phân loại đã học"""
        self.words, self.marks, self.clf, self.classes_ = words, marks, clf, clf.classes_

    def table(self, rows_):
        """Ma trận đặc trưng của các câu"""
        from scipy.sparse import hstack
        return hstack([self.words.transform([goal_text(a) for a in rows_]), self.marks.transform([goal_marks(a) for a in rows_])]).tocsr()

    def probs(self, a):
        """{loại mục tiêu: xác suất} của một câu"""
        return dict(zip(map(str, self.classes_), self.clf.predict_proba(self.table([a]))[0]))


def role_features(a, k, goal):
    """Đặc trưng của một mục nhắc tới: loại mục tiêu, tên, thứ tự, các chữ hai bên, chữ nằm giữa nó với mục kế bên"""
    words, at = masked(a["plain"], a["mentions"])
    m, i = a["mentions"][k], at[k]
    name = m["key"] if m["kind"] != "dept" else "la"
    same = [j for j, x in enumerate(a["mentions"]) if x["kind"] == m["kind"]]
    out = {f"goal={goal}": 1, f"kind={m['kind']}": 1, f"key={name}": 1, f"goal={goal}|key={name}": 1, f"stt={same.index(k)}/{min(len(same), 3)}|{goal}": 1,
           f"rule={m['rule']}": 1, f"goal={goal}|rule={m['rule']}": 1, f"alone={len(same) == 1}|{goal}": 1}
    for d in range(1, SPAN + 1):
        left, right = words[i - d] if i >= d else "<", words[i + d] if i + d < len(words) else ">"
        out[f"l:{left}"] = out[f"r:{right}"] = 1
        if d <= 2:
            out[f"l{d}={left}"] = out[f"r{d}={right}"] = 1
    out[f"ll={' '.join(words[max(0, i - 2):i])}"] = 1
    out[f"rr={' '.join(words[i + 1:i + 3])}"] = 1
    near = [at[j] for j in same if j != k]
    after, before = [x for x in near if x > i], [x for x in near if x < i]
    for w in words[i + 1:min(after)] if after else []:
        out[f"toi:{w}"] = 1
    for w in words[max(before) + 1:i] if before else []:
        out[f"tu:{w}"] = 1
    return out


def rows():
    """Câu huấn luyện: [(câu, nhãn)] với nhãn "protect;acct;<sales" """
    lines = (Path(__file__).with_name(DATA)).read_text(encoding="utf-8").splitlines()
    return [tuple(x.split("|", 1)) for x in lines if "|" in x]


def label(tag):
    """Nhãn một câu -> (loại mục tiêu, các mục là đối tượng, các mục phải ngăn lại)"""
    goal, *rest = tag.split(";")
    keys = [plain(k) for x in rest for k in x.lstrip("<?").split(",") if k]
    against = {k for x in rest if x.startswith("<") for k in x[1:].split(",")}
    return (NONE if goal == "khong" else goal), {k for k in keys if k not in against}, against


def same(goal, key):
    """Khóa thống nhất: điện thoại IP là phòng máy khi bảo vệ, là ứng dụng thoại khi ưu tiên / dự phòng / kìm"""
    if key in ("voice", "voip"):
        return "voice" if goal == "protect" else "voip"
    return plain(key)


def role_of(m, goal, target, against):
    """Vai trò đúng của một mục nhắc tới theo nhãn; tên phòng lạ khớp theo phần đầu ("Kho" với "Kho hàng")"""
    key = same(goal, m["key"])
    if m["kind"] == "dept":
        return TARGET if any(key.startswith(k) or k.startswith(key) for k in target if len(k) > 2) else NOISE
    return TARGET if key in {same(goal, k) for k in target} else AGAINST if key in against else NOISE


def fit(data):
    """Học hai bộ phân loại từ [(phần đọc được của câu, nhãn)]: loại mục tiêu, và vai trò của từng phòng / ứng dụng trong câu"""
    from sklearn.feature_extraction import DictVectorizer
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline, make_union
    from scipy.sparse import hstack
    goals_, feats, roles = [], [], []
    for a, tag in data:
        goal, target, against = label(tag)
        goals_.append(goal)
        if goal == NONE:
            continue
        for k, m in enumerate(a["mentions"]):
            if m["kind"] != "site":
                feats.append(role_features(a, k, goal))
                roles.append(role_of(m, goal, target, against))
    words = make_union(TfidfVectorizer(token_pattern=r"\S+", ngram_range=(1, 2), sublinear_tf=True), TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4), sublinear_tf=True))
    marks = DictVectorizer()
    table = hstack([words.fit_transform([goal_text(a) for a, _ in data]), marks.fit_transform([goal_marks(a) for a, _ in data])]).tocsr()
    kind = Kind(words, marks, LogisticRegression(C=TIGHT, class_weight="balanced", max_iter=2000).fit(table, goals_))
    role = make_pipeline(DictVectorizer(), LogisticRegression(C=2, class_weight="balanced", max_iter=2000))
    return kind, role.fit(feats, roles)


def read(model, a, use=None):
    """Đọc một câu bằng mô hình -> {"goal", "p", "probs", "roles", "firm"}; use: đọc vai trò theo loại mục tiêu này"""
    kind, role = model
    probs = kind.probs(a)
    goal = max(probs, key=probs.get)
    use = use or (goal if goal != NONE else max((g for g in probs if g != NONE), key=probs.get))
    got = [dict(zip(map(str, role.classes_), role.predict_proba([role_features(a, k, use)])[0])) if m["kind"] != "site" else {TARGET: 1.0} for k, m in enumerate(a["mentions"])]
    others = sum(m["kind"] != "site" for m in a["mentions"])
    got = [{NOISE: 1.0} if m["rule"] == "said" and others > 1 else g for g, m in zip(got, a["mentions"])]
    for k in range(1, len(got)):
        x, y = a["mentions"][k - 1], a["mentions"][k]
        if x["kind"] == y["kind"] == "zone" and JOIN.fullmatch(a["plain"][x["end"]:y["at"]]):
            got[k - 1] = got[k] = {r: (got[k - 1].get(r, 0) + got[k].get(r, 0)) / 2 for r in (TARGET, AGAINST, NOISE)}
    if got and not any(max(g, key=g.get) == TARGET for g, m in zip(got, a["mentions"]) if m["kind"] == "zone"):
        lone = [k for k, m in enumerate(a["mentions"]) if m["kind"] == "dept"]
        if lone:
            got[lone[0]] = {TARGET: 1.0}
    return {"goal": goal, "p": float(probs[goal]), "probs": {g: float(v) for g, v in probs.items()}, "roles": [max(g, key=g.get) for g in got], "firm": min((float(max(g.values())) for g in got), default=1.0)}


def _build():
    """Huấn luyện từ tệp câu mẫu"""
    from . import goals
    data = [(goals.scan(text, {}), tag) for text, tag in rows()]
    data = [(a, tag) for a, tag in data if a]
    return fit(data), {"sentences": len(data)}


def model(wait=False):
    """Mô hình đã học (học ở nền lần đầu); None nếu chưa xong hoặc máy chưa cài scikit-learn"""
    return models.get(NAME, models.key_of(*_SOURCES), _build, background=True, wait=wait) if models.libs_ok() else None


def warm_up():
    """Nạp sẵn mô hình lúc khởi động"""
    if models.libs_ok():
        model()
