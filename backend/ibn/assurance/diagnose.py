import random
import threading
import time
from collections import defaultdict, deque

from ..adapters import firewall
from ..ai import settings as ai
from ..ssot.network_model import network_topo, read_live_state

CAUSES = {"link_down": "Liên kết mất", "host_down": "Host không phản hồi", "config_drift": "Cấu hình bị sửa / lệch intent",
          "sdn_flow": "Switch mất flow nền (ONOS)", "wan_degraded": "Đường WAN kém", "stp": "Đường đi đổi (STP / dự phòng)",
          "unknown": "Chưa rõ"}
FIX = {"link_down": "Bật lại liên kết ở Giám sát › Kiểm tra kết nối (hoặc kiểm tra cổng: sudo ip link set <cổng> up trên máy ảo).",
       "host_down": "Kiểm tra host: IP và card mạng trong namespace (sudo nsenter -t <pid> -n ip addr); bấm Áp dụng lại toàn bộ để đặt lại IP.",
       "config_drift": "Vòng Assurance tự sửa khi bật tự khắc phục; hoặc bấm Áp dụng lại toàn bộ. Xem ai đã sửa tay (nhật ký).",
       "sdn_flow": "Kiểm tra ONOS (sudo docker ps, app openflow); bấm Áp dụng lại toàn bộ để cài lại flow nền.",
       "wan_degraded": "Xem trang SD-WAN: đường WAN đang kém hoặc đang giả lập netem; chính sách SD-WAN sẽ chuyển đường nếu có.",
       "stp": "Đợi RSTP hội tụ (vài giây); xem trạng thái: sudo ovs-appctl rstp/show (chạy STP thì stp/show).",
       "unknown": "Ping thủ công các cặp ở Giám sát › Kiểm tra kết nối; xem journalctl -u netlab-agent -e."}
FEATS = ["frac_failed", "n_failed", "down_on_path", "n_down", "host_isolated", "drift", "drift_high", "sdn_drift", "leaks",
         "wan_bad", "redundant", "cross_site"]
_lock = threading.Lock()
_models = {}
_last = {}


def graph(state):
    """(kề theo liên kết đang lên, kề theo mọi liên kết, tập liên kết down, {nút: site của router gần nhất})."""
    up, every, down = defaultdict(set), defaultdict(set), set()
    for l in state.get("links", []):
        if l.get("kind") == "control":
            continue
        a, b = l["source"], l["target"]
        every[a].add(b)
        every[b].add(a)
        if l.get("up") is False:
            down.add("|".join(sorted((a, b))))
        else:
            up[a].add(b)
            up[b].add(a)
    return up, every, down


def shortest_paths(adj, a, b, limit=4):
    """Mọi đường ngắn nhất a -> b (tối đa limit), mỗi đường là danh sách liên kết "x|y"."""
    dist, prev, todo = {a: 0}, defaultdict(list), deque([a])
    while todo:
        x = todo.popleft()
        for y in adj.get(x, ()):
            if y not in dist:
                dist[y] = dist[x] + 1
                prev[y].append(x)
                todo.append(y)
            elif dist[y] == dist[x] + 1:
                prev[y].append(x)
    if b not in dist:
        return []
    out = []

    def walk(node, acc):
        """Duyệt ngược theo nút trước để lấy các đường ngắn nhất"""
        if len(out) >= limit:
            return
        if node == a:
            out.append(list(reversed(acc)))
            return
        for p in prev[node]:
            walk(p, acc + ["|".join(sorted((node, p)))])

    walk(b, [])
    return out


def _sure_links(every, pr):
    """Các liên kết nằm trên mọi đường ngắn nhất của một cặp máy: cặp đạt thì chắc chắn các liên kết này còn tốt"""
    paths = [set(p) for p in shortest_paths(every, *pr)]
    return set.intersection(*paths) if paths else set()


def localize(failed, passed, every, down):
    """Tập liên kết nghi ngờ nhỏ nhất giải thích các cặp không đạt -> [{link, explains, down, score}]."""
    fp = {pr: {l for p in shortest_paths(every, *pr) for l in p} for pr in failed}
    good = {l for pr in passed for l in _sure_links(every, pr)}
    cands = defaultdict(set)
    for pr, links in fp.items():
        for l in links:
            if l not in good or l in down:
                cands[l].add(pr)
    left, chosen = set(fp), []
    while left and cands:
        best = max(cands, key=lambda l: (len(cands[l] & left), l in down, -len(l)))
        gain = cands[best] & left
        if not gain:
            break
        chosen.append({"link": best, "explains": len(gain), "down": best in down,
                       "score": round(len(gain) / max(len(fp), 1) * (1.0 if best in down else 0.8), 2)})
        left -= gain
        cands.pop(best)
    return chosen


def _cross(pr, sites):
    """Hai máy ở hai site khác nhau (đi qua WAN)"""
    return bool(sites) and sites.get(pr[0]) != sites.get(pr[1])


def _local_redundant(every, pr, sites):
    """Hai máy cùng một site mà có nhiều đường ngắn nhất: chỉ trường hợp này STP / dự phòng lớp 2 mới đổi được đường"""
    return not _cross(pr, sites) and len(shortest_paths(every, *pr)) > 1


def features(failed, passed, leaks, every, down, drift, wan_bad, sites=None):
    """Đặc trưng chẩn đoán từ kết quả kiểm chứng: số cặp lỗi, liên kết xuống trên đường, lệch cấu hình..."""
    n = len(failed) + len(passed)
    on_path = {l for pr in failed for p in shortest_paths(every, *pr) for l in p}
    hosts = defaultdict(int)
    for a, b in failed:
        hosts[a] += 1
        hosts[b] += 1
    iso = max(hosts.values(), default=0)
    redundant = sum(1 for pr in failed[:10] if _local_redundant(every, pr, sites)) / max(min(len(failed), 10), 1)
    cross = sum(1 for pr in failed if _cross(pr, sites)) / max(len(failed), 1)
    drift = drift or []
    return {"frac_failed": len(failed) / max(n, 1), "n_failed": min(len(failed) / 10, 1.0),
            "down_on_path": float(bool(on_path & down)), "n_down": min(len(down) / 3, 1.0),
            "host_isolated": float(iso >= 2 and iso == len(failed)), "drift": min(len(drift) / 5, 1.0),
            "drift_high": float(any(d.get("severity") == "high" for d in drift)),
            "sdn_drift": float(any(d.get("kind") == "sdn" for d in drift)), "leaks": min(len(leaks) / 3, 1.0),
            "wan_bad": float(bool(wan_bad)), "redundant": float(redundant), "cross_site": cross}


def _reach(adj, a, b, removed=frozenset()):
    """Hai máy còn tới được nhau khi bỏ các liên kết removed không"""
    seen, todo = {a}, deque([a])
    while todo:
        x = todo.popleft()
        if x == b:
            return True
        for y in adj.get(x, ()):
            if y not in seen and "|".join(sorted((x, y))) not in removed:
                seen.add(y)
                todo.append(y)
    return False


def _dist_from(every, src):
    """Khoảng cách (số bước) từ src tới mọi nút"""
    dist, todo = {src: 0}, deque([src])
    while todo:
        x = todo.popleft()
        for y in every.get(x, ()):
            if y not in dist:
                dist[y] = dist[x] + 1
                todo.append(y)
    return dist


def simulate(every, hosts, n=420, seed=0, sites=None):
    """Kịch bản sự cố mô phỏng trên sơ đồ -> [(đặc trưng, nguyên nhân)]."""
    r = random.Random(seed)
    links = sorted({"|".join(sorted((a, b))) for a in every for b in every[a]})
    out = []
    if len(hosts) < 3 or not links:
        return out
    dist = {h: _dist_from(every, h) for h in hosts}
    near = {h: [x for x in hosts if x != h and dist[h].get(x, 99) <= 6] for h in hosts}

    def sample_pairs():
        """Chọn ngẫu nhiên các cặp máy cần thử (ưu tiên cặp gần nhau)"""
        out_ = set()
        for _ in range(12):
            a = r.choice(hosts)
            b = r.choice(near[a]) if near[a] and r.random() < 0.7 else r.choice([x for x in hosts if x != a])
            out_.add(tuple(sorted((a, b))))
        return list(out_)

    first_path = {}

    def path_of(pr):
        """Tập liên kết trên đường ngắn nhất đầu tiên của cặp máy"""
        if pr not in first_path:
            ps = shortest_paths(every, *pr, limit=1)
            first_path[pr] = set(ps[0]) if ps else set()
        return first_path[pr]

    for i in range(n):
        cause = list(CAUSES)[i % len(CAUSES)]
        pairs = sample_pairs()
        down, drift, leaks, wan_bad, failed = set(), [], [], False, []
        if cause == "link_down":
            cand = [l for p in pairs for l in path_of(p) if not any(x in hosts for x in l.split("|"))]
            if not cand:
                continue
            down = {r.choice(cand)}
            failed = [p for p in pairs if path_of(p) & down]
        elif cause == "host_down":
            h = r.choice(hosts)
            pairs += [tuple(sorted((h, x))) for x in r.sample([x for x in hosts if x != h], min(3, len(hosts) - 1))]
            failed = [p for p in pairs if h in p]
        elif cause == "config_drift":
            drift = [{"kind": r.choice(["vlan", "acl", "ip"]), "severity": r.choice(["high", "medium"])} for _ in range(r.randint(1, 3))]
            failed = r.sample(pairs, max(1, len(pairs) // 4))
            if r.random() < 0.4:
                leaks = [("x", "y")]
        elif cause == "sdn_flow":
            drift = [{"kind": "sdn", "severity": "high"} for _ in range(r.randint(1, 4))]
            failed = r.sample(pairs, max(1, len(pairs) // 2))
        elif cause == "wan_degraded":
            wan_bad = True
            pool = [p for p in pairs if _cross(p, sites)] if sites else pairs
            failed = r.sample(pool, max(1, len(pool) // 2)) if pool else []
        elif cause == "stp":
            pool = [p for p in pairs if _local_redundant(every, p, sites)]
            failed = r.sample(pool, max(1, len(pool) // 2)) if pool else []
        else:
            failed = r.sample(pairs, max(1, len(pairs) // 3)) if r.random() < 0.7 else []
            if r.random() < 0.3:
                drift = [{"kind": "node", "severity": "low"}]
        if not failed and cause not in ("unknown",):
            continue
        passed = [p for p in pairs if p not in failed]
        f = features(failed, passed, leaks, every, down, drift, wan_bad, sites)
        out.append(([f[k] for k in FEATS], cause))
    return out


def _model(every, hosts, key, sites=None):
    """Cây quyết định chẩn đoán huấn luyện trên dữ liệu mô phỏng của sơ đồ"""
    sig = (key, len(every), len(hosts), len(sites or {}))
    with _lock:
        if sig in _models:
            return _models[sig]
    clf = None
    try:
        from sklearn.tree import DecisionTreeClassifier
        data = simulate(every, sorted(hosts), sites=sites)
        if len(data) >= 40:
            clf = DecisionTreeClassifier(max_depth=5, random_state=0).fit([d[0] for d in data], [d[1] for d in data])
    except Exception as e:
        print(f"[ai] KP01 không học được: {e}", flush=True)
    with _lock:
        _models[sig] = clf
    return clf


def _evidence(f):
    """Nguyên nhân có bằng chứng trực tiếp trên mạng -> {nguyên nhân: xác suất}; {} khi không có"""
    seen = [c for c, on in (("sdn_flow", f["sdn_drift"]), ("link_down", f["down_on_path"]),
                            ("config_drift", (f["drift"] and not f["sdn_drift"]) or f["leaks"])) if on]
    return {c: round(0.9 / len(seen), 2) for c in seen}


def _homes(key):
    """{máy: site} theo sơ đồ mạng; {} khi không đọc được"""
    try:
        return firewall.homes(network_topo(key))
    except Exception:
        return {}


def _rules(f):
    """Luật chẩn đoán dự phòng khi không có mô hình"""
    if f["sdn_drift"]:
        return "sdn_flow"
    if f["down_on_path"]:
        return "link_down"
    if f["host_isolated"]:
        return "host_down"
    if f["drift"] or f["leaks"]:
        return "config_drift"
    if f["wan_bad"]:
        return "wan_degraded"
    if f["redundant"]:
        return "stp"
    return "unknown"


def run(key, verify_result, drift=None, wan_bad=False, state=None):
    """Chẩn đoán từ kết quả kiểm chứng (compliance.verify) -> {causes, suspects, summary, features}."""
    if not ai.on("KP01"):
        return None
    state = state if state is not None else (read_live_state() or {})
    up, every, down = graph(state)
    checks = [ck for it in verify_result.get("intents", []) for ck in it.get("checks", [])
              if ck.get("kind") not in ("path", "bandwidth")]
    failed = [(c["src"], c["dst"]) for c in checks if c["expect"] and not c["ok"]]
    passed = [(c["src"], c["dst"]) for c in checks if c["expect"] and c["ok"]]
    leaks = [(c["src"], c["dst"]) for c in checks if not c["expect"] and not c["ok"]]
    if not failed and not leaks:
        return None
    hosts = {n["id"] for n in state.get("nodes", []) if n.get("type") == "host"}
    sites = _homes(key)
    f = features(failed, passed, leaks, every, down, [d for d in drift or [] if d.get("severity") != "low"], wan_bad, sites)
    probs = _evidence(f)
    clf = _model(every, hosts, key, sites) if not probs else None
    vec = [f[k] for k in FEATS]
    if probs:
        how = "bằng chứng trực tiếp (đối chiếu cấu hình, trạng thái liên kết)"
    elif clf is not None:
        probs = dict(zip(clf.classes_, clf.predict_proba([vec])[0]))
        how = "cây quyết định (học từ kịch bản mô phỏng)"
    else:
        probs = {_rules(f): 0.8}
        how = "quy tắc"
    suspects = localize(failed, passed, every, down)
    causes = []
    for c, p in sorted(probs.items(), key=lambda x: -x[1])[:3]:
        if p < 0.1:
            continue
        comp = None
        if c == "link_down" and suspects:
            comp = suspects[0]["link"].replace("|", "–")
        elif c == "host_down":
            cnt = defaultdict(int)
            for a, b in failed:
                cnt[a] += 1
                cnt[b] += 1
            comp = max(cnt, key=cnt.get) if cnt else None
        causes.append({"cause": c, "label": CAUSES[c], "prob": round(float(p), 2), "component": comp, "fix": FIX[c]})
    top = causes[0] if causes else {"label": CAUSES["unknown"], "prob": 0, "component": None}
    summary = f"{top['label']}" + (f" ({top['component']})" if top.get("component") else "") + f", {top['prob']:.0%}"
    if suspects and top.get("cause") != "link_down":
        summary += f"; liên kết nghi ngờ: {suspects[0]['link'].replace('|', '–')}"
    res = {"time": time.time(), "causes": causes, "suspects": suspects[:5], "summary": summary, "features": f, "how": how,
           "failed": len(failed), "passed": len(passed), "leaks": len(leaks)}
    with _lock:
        _last[key] = res
    return res


def last(key):
    """Kết quả chẩn đoán gần nhất của mạng"""
    with _lock:
        return _last.get(key)


def clear(key):
    """Xóa kết quả chẩn đoán đã lưu"""
    with _lock:
        _last.pop(key, None)
