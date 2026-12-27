import random
import re
import threading
from collections import defaultdict, deque

from ..ai import models

NAME = "roles"
_SOURCES = ("ssot/roles.py",)
ROLES = ("core", "distribution", "access", "leaf", "wan", "single")
ROLE_LABELS = {"core": "Core", "distribution": "Distribution", "access": "Access", "leaf": "Leaf", "wan": "Nhà mạng WAN",
               "single": "Switch đơn (Flat)"}
FEATS = ["deg_sw", "n_hosts", "n_routers", "betweenness", "central", "dist_host", "twin", "frac_sw"]
_lock = threading.Lock()
_cache = {}


def name_role(name, info=None):
    """Vai trò theo quy ước tên (nhãn huấn luyện); không rõ -> None."""
    if (info or {}).get("wan"):
        return "wan"
    n = name.lower()
    for pat, role in (("core", "core"), ("dist", "distribution"), ("agg", "distribution"), ("acc", "access"),
                      ("edge", "access"), ("leaf", "leaf")):
        if pat in n:
            return role
    if re.fullmatch(r"(c\d+)?sw\d*", n):
        return "single"
    return None


def _graph(nodes, links):
    """Loại nút và đồ thị kề từ danh sách nút / liên kết"""
    types = {n["id"]: n.get("type", "host") for n in nodes}
    adj = defaultdict(set)
    for l in links:
        a, b = l["source"], l["target"]
        if a in types and b in types and a != b:
            adj[a].add(b)
            adj[b].add(a)
    return types, adj


def _betweenness(adj, nodes):
    """Brandes (đồ thị vô hướng, không trọng số), chuẩn hóa 0–1."""
    bc = dict.fromkeys(nodes, 0.0)
    for s in nodes:
        stack, pred, sigma, dist = [], defaultdict(list), dict.fromkeys(nodes, 0), {s: 0}
        sigma[s] = 1
        q = deque([s])
        while q:
            v = q.popleft()
            stack.append(v)
            for w in adj.get(v, ()):
                if w not in dist:
                    dist[w] = dist[v] + 1
                    q.append(w)
                if dist[w] == dist[v] + 1:
                    sigma[w] += sigma[v]
                    pred[w].append(v)
        delta = dict.fromkeys(nodes, 0.0)
        while stack:
            w = stack.pop()
            for v in pred[w]:
                delta[v] += sigma[v] / sigma[w] * (1 + delta[w]) if sigma[w] else 0
            if w != s:
                bc[w] += delta[w]
    m = max(bc.values()) or 1.0
    return {k: v / m for k, v in bc.items()}


def features(nodes, links):
    """{switch: vectơ đặc trưng}."""
    types, adj = _graph(nodes, links)
    sws = [n for n, t in types.items() if t == "switch"]
    bc = _betweenness(adj, list(types))
    ecc = {}
    for s in sws:
        dist, q = {s: 0}, deque([s])
        while q:
            v = q.popleft()
            for w in adj.get(v, ()):
                if w not in dist and types.get(w) == "switch":
                    dist[w] = dist[v] + 1
                    q.append(w)
        ecc[s] = max(dist.values())
    order = sorted(set(ecc.values()))
    out = {}
    for s in sws:
        nb = adj.get(s, set())
        sw_nb = {x for x in nb if types.get(x) == "switch"}
        hosts = sum(1 for x in nb if types.get(x) == "host")
        routers = sum(1 for x in nb if types.get(x) == "router")
        dh, q, seen = None, deque([(s, 0)]), {s}
        while q:
            v, d = q.popleft()
            if types.get(v) == "host":
                dh = d
                break
            for w in adj.get(v, ()):
                if w not in seen and types.get(w) != "router":
                    seen.add(w)
                    q.append((w, d + 1))
        twin = any(o != s and adj.get(o, set()) - {s} == nb - {o} and len(nb) > 1 for o in sw_nb | {
            x for y in sw_nb for x in adj.get(y, ()) if types.get(x) == "switch"})
        central = 1.0 - (order.index(ecc[s]) / max(len(order) - 1, 1)) if len(order) > 1 else 1.0
        out[s] = [len(sw_nb), min(hosts, 20), routers, round(bc.get(s, 0), 4), central,
                  min(dh if dh is not None else 9, 9), float(twin), len(sw_nb) / max(len(nb), 1)]
    return out


def _topo_random(r, kind):
    """Sinh sơ đồ ngẫu nhiên theo kiểu (phẳng, 2 lớp, 3 lớp, leaf-spine, WAN) kèm nhãn vai trò"""
    nodes, links, label = [], [], {}

    def sw(name, role):
        """Thêm switch với vai trò"""
        nodes.append({"id": name, "type": "switch"})
        label[name] = role
        return name

    def host(parent, k):
        """Thêm k máy vào switch"""
        for i in range(k):
            h = f"h{len(nodes)}"
            nodes.append({"id": h, "type": "host"})
            links.append({"source": parent, "target": h})

    def router(parent):
        """Thêm router vào switch"""
        rt = f"r{len(nodes)}"
        nodes.append({"id": rt, "type": "router"})
        links.append({"source": parent, "target": rt})
        return rt

    if kind == "flat":
        s = sw("x0", "single")
        host(s, r.randint(2, 12))
        if r.random() < 0.6:
            router(s)
    elif kind == "two":
        c = sw("x0", "core")
        for i in range(r.randint(2, 5)):
            a = sw(f"x{i + 1}", "access")
            links.append({"source": c, "target": a})
            host(a, r.randint(1, 6))
        if r.random() < 0.6:
            router(c)
    elif kind == "three":
        cores = [sw(f"c{i}", "core") for i in range(r.choice([1, 2]))]
        if len(cores) == 2:
            links.append({"source": cores[0], "target": cores[1]})
        dists = [sw(f"d{i}", "distribution") for i in range(r.randint(2, 3))]
        for d in dists:
            for c in cores:
                links.append({"source": c, "target": d})
        for i in range(r.randint(2, 6)):
            a = sw(f"a{i}", "access")
            for d in (dists if r.random() < 0.5 else [r.choice(dists)]):
                links.append({"source": d, "target": a})
            host(a, r.randint(1, 5))
        if r.random() < 0.7:
            router(cores[0])
    elif kind == "leaf":
        for i in range(r.randint(2, 4)):
            lf = sw(f"l{i}", "leaf")
            host(lf, r.randint(1, 4))
            router(lf)
    else:
        w = sw("w0", "wan")
        for _ in range(r.randint(2, 6)):
            router(w)
    names = {n["id"]: f"q{r.randint(0, 999)}_{k}" for k, n in enumerate(nodes)}
    nodes = [{**n, "id": names[n["id"]]} for n in nodes]
    links = [{"source": names[l["source"]], "target": names[l["target"]]} for l in links]
    return nodes, links, {names[k]: v for k, v in label.items()}


def _file_graphs():
    """Đồ thị của các file sơ đồ có sẵn"""
    try:
        from .. import config
        from ..adapters import mininet
        nets, _ = mininet.scan_topo_dir(config.TOPO_DIR)
        out = []
        for n in nets:
            if n["topo"] is not None:
                g = mininet.topo_graph(n["topo"])
                lab = {x["id"]: name_role(x["id"], x) for x in g["nodes"] if x["type"] == "switch"}
                out.append((g["nodes"], g["links"], {k: v for k, v in lab.items() if v}))
        return out
    except Exception:
        return []


def _build():
    """Huấn luyện cây quyết định đoán vai trò thiết bị"""
    from sklearn.tree import DecisionTreeClassifier
    r = random.Random(5)
    graphs = _file_graphs()
    for i in range(300):
        graphs.append(_topo_random(r, ["flat", "two", "three", "leaf", "wan"][i % 5]))
    X, y = [], []
    for nodes, links, label in graphs:
        f = features(nodes, links)
        for s, role in label.items():
            if s in f:
                X.append(f[s])
                y.append(role)
    clf = DecisionTreeClassifier(max_depth=6, random_state=0).fit(X, y)
    return clf, {"samples": len(X), "graphs": len(graphs), "from_files": len(graphs) - 300, "features": FEATS}


def model():
    """Mô hình đoán vai trò thiết bị (huấn luyện ở nền nếu chưa có)"""
    if not models.libs_ok():
        return None
    return models.get(NAME, models.key_of(*_SOURCES), _build, background=True)


def _one_level(W, r):
    """Pha di chuyển cục bộ của Louvain trên đồ thị có trọng số W {i: {j: w}} -> {nút: cộng đồng}."""
    nodes = list(W)
    k = {i: sum(W[i].values()) for i in nodes}
    m2 = sum(k.values()) or 1.0
    com = {i: i for i in nodes}
    tot = defaultdict(float)
    for i in nodes:
        tot[i] += k[i]
    for _ in range(30):
        moved = False
        order = nodes[:]
        r.shuffle(order)
        for i in order:
            cur = com[i]
            tot[cur] -= k[i]
            links_to = defaultdict(float)
            for j, w in W[i].items():
                if j != i:
                    links_to[com[j]] += w
            best, gain = cur, links_to.get(cur, 0.0) - tot[cur] * k[i] / m2
            for c, k_in in links_to.items():
                g = k_in - tot[c] * k[i] / m2
                if g > gain + 1e-9:
                    best, gain = c, g
            com[i] = best
            tot[best] += k[i]
            moved |= best != cur
        if not moved:
            break
    return com


def louvain(nodes, links, seed=0):
    """{nút: số vùng} theo Louvain (Blondel và cộng sự, 2008): pha di chuyển cục bộ tối đa modularity"""
    _, adj = _graph(nodes, links)
    ids = [n["id"] for n in nodes]
    W = {x: defaultdict(float) for x in ids}
    for x in ids:
        for y in adj.get(x, ()):
            W[x][y] += 1.0
    r = random.Random(seed)
    member = {x: x for x in ids}
    for _ in range(10):
        part = _one_level(W, r)
        if len(set(part.values())) == len(W):
            break
        newW = {}
        for i, nb in W.items():
            row = newW.setdefault(part[i], defaultdict(float))
            for j, w in nb.items():
                row[part[j]] += w
        member = {x: part[member[x]] for x in ids}
        W = newW
    remap = {}
    return {x: remap.setdefault(member[x], len(remap)) for x in ids}


def _zone_label(members, info):
    """Nhãn vùng: các chi nhánh của thành viên, hoặc tiền tố switch chung"""
    sites = sorted({info[m].get("site") for m in members if info.get(m, {}).get("site")})
    if sites:
        return " / ".join(sites)
    prefix = {re.match(r"([a-z]+\d+)", m).group(1) for m in members if re.match(r"c\d+", m or "")}
    return sorted(prefix)[0] if len(prefix) == 1 else None


def infer(nodes, links, min_conf=0.7):
    """-> {roles: {switch: {role, label, conf, by_name}}, zones: {nút: vùng}, zone_labels: {vùng: tên}, model}."""
    sig = (tuple(sorted(n["id"] for n in nodes)), tuple(sorted(tuple(sorted((l["source"], l["target"]))) for l in links)))
    with _lock:
        if sig in _cache:
            return _cache[sig]
    f = features(nodes, links)
    clf = model()
    roles = {}
    info = {n["id"]: n for n in nodes}
    for s, vec in f.items():
        guess, conf = None, None
        if clf is not None:
            probs = clf.predict_proba([vec])[0]
            k = int(max(range(len(probs)), key=lambda i: probs[i]))
            guess, conf = str(clf.classes_[k]), round(float(probs[k]), 2)
        by_name = name_role(s, info.get(s))
        roles[s] = {"role": guess if conf is not None and conf >= min_conf else None, "guess": guess, "conf": conf,
                    "label": ROLE_LABELS.get(guess) if guess else None, "by_name": by_name,
                    "agree": by_name is None or guess is None or by_name == guess}
    zones = louvain(nodes, links)
    groups = defaultdict(list)
    for x, z in zones.items():
        groups[z].append(x)
    res = {"roles": roles, "zones": zones, "zone_labels": {z: _zone_label(m, info) for z, m in groups.items()},
           "model": models.meta(NAME)}
    with _lock:
        if len(_cache) > 20:
            _cache.clear()
        _cache[sig] = res
    return res


def annotate(graph, min_conf=0.7):
    """Thêm role_guess / role_conf / zone vào các nút của sơ đồ ({nodes, links}) — tại chỗ, trả lại graph."""
    try:
        res = infer(graph.get("nodes", []), graph.get("links", []), min_conf)
    except Exception as e:
        print(f"[ai] CD03: {e}", flush=True)
        return graph
    for n in graph.get("nodes", []):
        r = res["roles"].get(n["id"])
        if r and r["guess"]:
            n["role_guess"], n["role_conf"] = r["guess"], r["conf"]
        if n["id"] in res["zones"]:
            n["zone"] = res["zones"][n["id"]]
    graph["zone_labels"] = res["zone_labels"]
    return graph
