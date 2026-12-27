import math
import random
import threading
import time
from collections import defaultdict, deque

from ..ai import settings as ai
from ..ai.stats import cusum

_lock = threading.Lock()
_state = {"boost_until": 0.0, "reason": None, "since": None, "series": defaultdict(lambda: deque(maxlen=60)),
          "pair_n": defaultdict(int), "rounds": 0, "coverage": None, "hot": {}}


def boost(reason, now=None):
    """Tăng tần suất kiểm chứng trong một khoảng thời gian (GS02)"""
    if not ai.on("GS02"):
        return
    now = now or time.time()
    with _lock:
        if _state["boost_until"] < now:
            _state["since"] = now
        _state["boost_until"] = now + ai.get("GS02", "boost_seconds", 300)
        _state["reason"] = reason


def observe(sample, anomaly=None, now=None):
    """Sau mỗi lần đo sức khỏe: thêm số đo vào chuỗi, CUSUM tìm điểm thay đổi; có bất thường thì tăng cường ngay."""
    if not ai.on("GS02"):
        return None
    now = now or time.time()
    vals = {c["key"]: c["value"] for c in sample.get("criteria", [])}
    changed = []
    with _lock:
        for k in ("latency", "reachability", "loss"):
            if vals.get(k) is not None:
                _state["series"][k].append(vals[k])
        if sample.get("score") is not None:
            _state["series"]["score"].append(sample["score"])
        for k, s in _state["series"].items():
            if len(s) >= 15:
                i = cusum(list(s), k=0.5, h=5.0, warmup=10)
                if i is not None and i >= len(s) - 3:
                    changed.append(k)
        hot = {}
        for f in (anomaly or {}).get("flags", []):
            for part in f["key"].split(":", 1)[-1].replace(">", "|").split("|"):
                hot[part] = 3.0
        _state["hot"] = hot
    if changed:
        boost(f"CUSUM thấy thay đổi ở {', '.join(changed)}", now)
    elif anomaly and anomaly.get("flags"):
        boost(f"bất thường: {anomaly['flags'][0]['label']}", now)
    return status(now)


def interval(base, floor=None, now=None):
    """Chu kỳ tiếp theo: đang tăng cường -> min(base, fast_interval) (không nhỏ hơn floor)."""
    now = now or time.time()
    if not ai.on("GS02") or _state["boost_until"] < now:
        return base
    fast = ai.get("GS02", "fast_interval", 10)
    return max(min(base, fast), floor or 0)


def status(now=None):
    """Trạng thái tăng tần suất kiểm chứng và độ phủ liên kết"""
    now = now or time.time()
    on = ai.on("GS02") and _state["boost_until"] >= now
    return {"boosted": on, "until": _state["boost_until"] if on else None, "since": _state["since"] if on else None,
            "reason": _state["reason"] if on else None, "fast_interval": ai.get("GS02", "fast_interval", 10),
            "coverage": _state["coverage"]}


def _graph(state):
    """Đồ thị kề từ trạng thái mạng (bỏ liên kết controller và liên kết đang xuống)"""
    adj = defaultdict(set)
    for l in state.get("links", []):
        if l.get("kind") == "control" or l.get("up") is False:
            continue
        adj[l["source"]].add(l["target"])
        adj[l["target"]].add(l["source"])
    return adj


def _path(adj, a, b):
    """Các liên kết trên một đường ngắn nhất a -> b (BFS)."""
    prev, todo = {a: None}, deque([a])
    while todo:
        x = todo.popleft()
        if x == b:
            break
        for y in sorted(adj.get(x, ())):
            if y not in prev:
                prev[y] = x
                todo.append(y)
    if b not in prev:
        return None
    out, x = [], b
    while prev[x] is not None:
        out.append("|".join(sorted((x, prev[x]))))
        x = prev[x]
    return out


def pick_pairs(hosts, enabled, limit, state, expect):
    """Chọn tối đa `limit` cặp (nguồn, đích) đáng thông, phủ nhiều liên kết nhất (tham lam + UCB) -> (cặp, độ phủ)."""
    adj = _graph(state)
    links = {"|".join(sorted((l["source"], l["target"]))) for l in state.get("links", []) if l.get("kind") != "control"}
    if not adj or len(hosts) < 2:
        return None, None
    rnd = random.Random(int(time.time() // 3600))
    cand = [(a, b) for i, a in enumerate(hosts) for b in hosts[i + 1:]]
    if len(cand) > 400:
        cand = rnd.sample(cand, 400)
    paths = {}
    for a, b in cand:
        try:
            if not expect(enabled, a, b)["expect"]:
                continue
        except ValueError:
            continue
        p = _path(adj, a, b)
        if p:
            paths[(a, b)] = p
    if not paths:
        return None, None
    hot = _state["hot"]
    with _lock:
        _state["rounds"] += 1
        N = _state["rounds"]
        counts = dict(_state["pair_n"])

    def weight(link):
        """Trọng số liên kết theo mức "nóng" của hai đầu"""
        return max(hot.get(n, 1.0) for n in link.split("|"))

    covered, chosen = set(), []
    while len(chosen) < limit and paths:
        def gain(pair):
            """Lợi ích khi thử thêm một cặp máy: liên kết chưa phủ + thưởng khám phá"""
            new = [l for l in paths[pair] if l not in covered]
            bonus = math.sqrt(2 * math.log(N + 1) / (counts.get(pair, 0) + 1)) * 0.5
            return sum(weight(l) for l in new) + bonus
        best = max(paths, key=lambda p: (gain(p), -len(paths[p])))
        if gain(best) <= 0.5 and chosen:
            break
        chosen.append(best)
        covered |= set(paths.pop(best))
    with _lock:
        for p in chosen:
            _state["pair_n"][p] += 1
        _state["coverage"] = {"covered": len(covered & links), "total": len(links), "pairs": len(chosen)}
    return chosen, _state["coverage"]
