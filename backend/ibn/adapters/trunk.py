NATIVE = 0
OVERLAY = "~overlay"


def node_at(node, switch):
    """Đỉnh lá của một router (không phải VTEP) ở chỗ nó nối vào switch — dùng làm điểm cuối của VLAN."""
    return f"{node}@{switch}"


def graph(links, attach, vteps=()):
    """Đồ thị lớp 2 từ mô hình mạng: links [[switch a, cổng a, switch b, cổng b]]"""
    vteps = set(vteps)
    edges, ports = [], {}

    def add(x, y, port_list):
        """Thêm cạnh giữa hai switch kèm danh sách cổng nối"""
        key = (x, y) if x <= y else (y, x)
        if key not in ports:
            edges.append(key)
            ports[key] = []
        ports[key] += port_list

    for a, pa, b, pb in links:
        if a != b:
            add(a, b, [(a, pa), (b, pb)])
    for sw, port, node in attach:
        add(sw, node if node in vteps else node_at(node, sw), [(sw, port)])
    for v in sorted(vteps):
        add(v, OVERLAY, [])
    return edges, ports


def _blocks(edges):
    """Các khối song liên thông của đồ thị vô hướng (DFS không đệ quy, Hopcroft–Tarjan): [tập cạnh]"""
    adj = {}
    for e in edges:
        x, y = e
        adj.setdefault(x, []).append((y, e))
        adj.setdefault(y, []).append((x, e))
    disc, low, out, stack, t = {}, {}, [], [], 0
    for root in sorted(adj):
        if root in disc:
            continue
        disc[root] = low[root] = t
        t += 1
        todo = [(root, None, iter(adj[root]))]
        while todo:
            v, via, it = todo[-1]
            step = next(it, None)
            if step is None:
                todo.pop()
                if todo:
                    u = todo[-1][0]
                    low[u] = min(low[u], low[v])
                    if low[v] >= disc[u]:
                        block = set()
                        while stack:
                            e = stack.pop()
                            block.add(e)
                            if e == via:
                                break
                        out.append(block)
                continue
            w, e = step
            if e == via:
                continue
            if w not in disc:
                disc[w] = low[w] = t
                t += 1
                stack.append(e)
                todo.append((w, e, iter(adj[w])))
            elif disc[w] < disc[v]:
                stack.append(e)
                low[v] = min(low[v], disc[w])
    return out


def needed_edges(edges, terminals):
    """Các cạnh nằm trên ít nhất một đường đi đơn giữa hai điểm cuối khác nhau (xem đầu file)."""
    terms = set(terminals)
    blocks = _blocks(edges)
    if len(terms) < 2 or not blocks:
        return set()
    members = [{x for e in b for x in e} for b in blocks]
    count = {}
    for m in members:
        for x in m:
            count[x] = count.get(x, 0) + 1
    tree, home = {}, {}
    for i, m in enumerate(members):
        tree.setdefault(("B", i), set())
        for x in m:
            if count[x] > 1:
                tree[("B", i)].add(("C", x))
                tree.setdefault(("C", x), set()).add(("B", i))
            home[x] = ("C", x) if count[x] > 1 else ("B", i)
    weight = {}
    for x in terms:
        if x in home:
            weight[home[x]] = weight.get(home[x], 0) + 1
    keep = set(tree)
    deg = {n: len(tree[n]) for n in tree}
    todo = [n for n in tree if deg[n] <= 1 and n not in weight]
    while todo:
        n = todo.pop()
        if n not in keep:
            continue
        keep.discard(n)
        for m in tree[n]:
            if m in keep:
                deg[m] -= 1
                if deg[m] <= 1 and m not in weight:
                    todo.append(m)
    comp = _components(tree, keep)
    per_comp = {}
    for n, k in weight.items():
        if n in keep:
            per_comp[comp[n]] = per_comp.get(comp[n], 0) + k
    out = set()
    for i, b in enumerate(blocks):
        node = ("B", i)
        if node in keep and per_comp.get(comp[node], 0) >= 2:
            out |= b
    return out


def _components(tree, keep):
    """{nút còn giữ: số thứ tự thành phần liên thông} trong cây con còn giữ."""
    comp, n = {}, 0
    for start in sorted(keep, key=str):
        if start in comp:
            continue
        comp[start] = n
        todo = [start]
        while todo:
            x = todo.pop()
            for y in tree[x]:
                if y in keep and y not in comp:
                    comp[y] = n
                    todo.append(y)
        n += 1
    return comp


def allowed(links, attach, vteps, terminals):
    """Danh sách VLAN mong muốn của từng cổng trunk: {(switch, cổng): tập VLAN (luôn có NATIVE)}."""
    edges, ports = graph(links, attach, vteps)
    root = {}

    def find(x):
        """Gốc của tập hợp (union-find, nén đường đi)"""
        root.setdefault(x, x)
        while root[x] != x:
            root[x] = root[root[x]]
            x = root[x]
        return x

    for x, y in edges:
        root[find(x)] = find(y)
    active = {find(x) for t in terminals.values() for x in t if x in root}
    out = {}
    for e in edges:
        if find(e[0]) in active:
            for p in ports[e]:
                out[p] = {NATIVE}
    for vlan, terms in sorted(terminals.items()):
        for e in needed_edges(edges, terms):
            for p in ports[e]:
                out.setdefault(p, {NATIVE}).add(int(vlan))
    return out


def text(vlans):
    """Danh sách VLAN dạng ghi lệnh: "0,10,20"."""
    return ",".join(str(v) for v in sorted(vlans))


def label(vlans):
    """Danh sách VLAN dạng người đọc: "không gắn tag + VLAN 10, 20"; None (cột trunks rỗng) -> "mọi VLAN"."""
    if vlans is None:
        return "mọi VLAN"
    tagged = [v for v in sorted(vlans) if v != NATIVE]
    head = "không gắn tag" if NATIVE in vlans else ""
    tail = f"VLAN {', '.join(str(v) for v in tagged)}" if tagged else ""
    return " + ".join(x for x in (head, tail) if x) or "không VLAN nào"
