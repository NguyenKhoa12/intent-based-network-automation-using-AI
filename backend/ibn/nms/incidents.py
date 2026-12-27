import re
import time
from collections import Counter, defaultdict

from ..ai import settings as ai
from ..ssot import alerts
from ..ssot.network_model import read_live_state

MAX_HOPS = 2
RANK = {"net_stopped": 0, "link_down": 0, "node_down": 1, "drift": 2, "unmanaged": 2, "sdwan": 3, "verify": 4,
        "traffic": 5, "forecast": 6, "health": 6, "anomaly": 6, "behavior": 7, "other": 8}
NODE_RE = re.compile(r"\b(?:h\d+|[a-z]+\d*(?:core|dist|acc|sw|spine|leaf|vtep|s)\d+|r\d+|gw\d+|[a-z]{1,6}\d+)\b", re.I)


def _graph():
    """Đồ thị kề {nút: {láng giềng}} của mạng đang chạy (trạng thái runner.py); không chạy thì {}."""
    st = read_live_state() or {}
    adj = defaultdict(set)
    for link in st.get("links", []):
        if link.get("kind") == "control":
            continue
        a, b = link["source"], link["target"]
        adj[a].add(b)
        adj[b].add(a)
    return adj


def _dist(adj, a_nodes, b_nodes, limit=MAX_HOPS):
    """Khoảng cách ngắn nhất giữa hai tập nút (BFS, dừng ở limit + 1)."""
    if not a_nodes or not b_nodes:
        return None
    if a_nodes & b_nodes:
        return 0
    seen, frontier = set(a_nodes), set(a_nodes)
    for d in range(1, limit + 1):
        nxt = {y for x in frontier for y in adj.get(x, ())} - seen
        if nxt & b_nodes:
            return d
        seen |= nxt
        frontier = nxt
        if not frontier:
            break
    return limit + 1


def nodes_of(alert, known):
    """Các thiết bị liên quan tới cảnh báo (thiết bị, liên kết, hoặc tên trong nội dung)"""
    out = set()
    if alert.get("device"):
        out.add(alert["device"])
    if alert.get("link"):
        out |= set(alert["link"].split("|"))
    if not out:
        out = {m for m in NODE_RE.findall(alert.get("message") or "") if m in known}
    return out


def cooccurrence(history):
    """Luật kết hợp từ các sự cố cũ: {(A, B): P(B có mặt | A có mặt)} (chỉ cặp xuất hiện >= 2 lần)."""
    has, pair = Counter(), Counter()
    for inc in history:
        kinds = {a["kind"] for a in inc}
        for k in kinds:
            has[k] += 1
        for a in kinds:
            for b in kinds:
                if a != b:
                    pair[(a, b)] += 1
    return {(a, b): round(n / has[a], 3) for (a, b), n in pair.items() if n >= 2}


def _group(items, adj, window):
    """Gom theo thời gian + khoảng cách topo (union-find)."""
    known = set(adj)
    items = sorted(items, key=lambda a: a["time"])
    root = list(range(len(items)))

    def find(i):
        """Gốc của tập hợp (union-find, nén đường đi)"""
        while root[i] != i:
            root[i] = root[root[i]]
            i = root[i]
        return i

    locs = [nodes_of(a, known) for a in items]
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if items[j]["time"] - items[i]["time"] > window:
                break
            if items[i].get("network") != items[j].get("network"):
                continue
            d = _dist(adj, locs[i], locs[j])
            near = d is not None and d <= MAX_HOPS
            if near or ((not locs[i] or not locs[j]) and items[j]["time"] - items[i]["time"] <= window / 2):
                root[find(j)] = find(i)
    groups = defaultdict(list)
    for i, a in enumerate(items):
        groups[find(i)].append((a, locs[i]))
    return list(groups.values())


def correlate(network=None, since=None, until=None, window=None, sites=None):
    """-> {incidents: [{id, status, root, children, start, end, devices, kinds, size}], alerts, compression, rules}; sites: phạm vi chi nhánh."""
    window = window or ai.get("BL05", "window", 300)
    since = since or time.time() - 7 * 86400
    rows = alerts.query(network, since, until, limit=5000, sites=sites)
    adj = _graph()
    groups = _group(rows, adj, window)
    rules = cooccurrence([[a for a, _ in g] for g in groups if len(g) > 1])
    out = []
    for g in groups:
        kinds = [a["kind"] for a, _ in g]

        def score(item):
            """Điểm chọn cảnh báo gốc: hạng loại cảnh báo + số cảnh báo khác nó giải thích được"""
            a, _ = item
            explain = sum(rules.get((a["kind"], k), 0.0) for k in kinds if k != a["kind"])
            return (-RANK.get(a["kind"], 8) + explain, -a["time"])

        root, _ = max(g, key=score)
        children = [a for a, _ in g if a["id"] != root["id"]]
        devices = sorted(set().union(*(loc for _, loc in g)))
        ends = [a["resolved_at"] for a, _ in g]
        open_ = any(e is None for e in ends)
        out.append({"id": root["id"], "status": "open" if open_ else "resolved", "root": root, "children": children,
                    "start": min(a["time"] for a, _ in g), "end": None if open_ else max(ends),
                    "devices": devices[:12], "kinds": dict(Counter(kinds)), "size": len(g),
                    "network": root.get("network")})
    out.sort(key=lambda x: -x["start"])
    return {"incidents": out, "alerts": len(rows), "count": len(out),
            "compression": round(len(rows) / len(out), 2) if out else None,
            "rules": [{"if": a, "then": b, "p": p} for (a, b), p in sorted(rules.items(), key=lambda x: -x[1])[:10]],
            "window": window}
