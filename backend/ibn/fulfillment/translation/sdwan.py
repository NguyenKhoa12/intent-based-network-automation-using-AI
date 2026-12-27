import math
import re

from ...adapters.router import PREFERENCE, WAN_LABELS, WAN_TYPES, path_members, path_value

LOSS_SPAN = 12
LOSS_PROBES = 10
LOSS_Z = 1.645
BETTER = 0.7
BETTER_RUNS = 3
FLOOR = {"latency": 1.0, "jitter": 1.0, "loss": 0.5}
PEER_BRANCHES, PEER_ALL = "branches", "all"
PEER_SCOPES = (PEER_BRANCHES, PEER_ALL)
LINK_SEP = "~"

APPS = {
    "voip": {"label": "Thoại (VoIP)", "match": [{"proto": "udp", "port": "5060-5061"}, {"proto": "udp", "port": "16384-32767"}],
             "sla": {"latency": 100, "jitter": 20, "loss": 2}},
    "video": {"label": "Họp video", "match": [{"proto": "udp", "port": "8801-8810"}],
              "sla": {"latency": 150, "jitter": 30, "loss": 2}},
    "erp": {"label": "ERP / nghiệp vụ", "match": [{"proto": "tcp", "port": "3200-3299"}],
            "sla": {"latency": 200, "jitter": 50, "loss": 3}},
    "web": {"label": "Web", "match": [{"proto": "tcp", "port": "80"}, {"proto": "tcp", "port": "443"}],
            "sla": {"latency": 250, "jitter": 50, "loss": 4}},
    "backup": {"label": "Sao lưu dữ liệu", "match": [{"proto": "tcp", "port": "873"}],
               "sla": {"latency": 500, "jitter": 200, "loss": 10}},
    "all": {"label": "Mọi lưu lượng", "match": [], "sla": {"latency": 200, "jitter": 50, "loss": 5}},
}
SLA_LIMITS = {"latency": (1, 5000), "jitter": (0, 2000), "loss": (0, 100)}
SLA_UNITS = {"latency": "ms", "jitter": "ms", "loss": "%"}


def app_label(app):
    """Nhãn tiếng Việt của ứng dụng"""
    return APPS.get(app, {}).get("label", app)


def wan_label(w):
    """Nhãn của một đường đi: "MPLS", nhóm chia tải "MPLS + Internet"; None -> "không có"."""
    if not w:
        return "không có"
    if "+" in str(w):
        return " + ".join(WAN_LABELS.get(x, x) for x in str(w).split("+"))
    return WAN_LABELS.get(w, w)


def sla_text(sla):
    """Chuỗi mô tả ngưỡng SLA"""
    return f"trễ ≤ {sla['latency']:g} ms, jitter ≤ {sla['jitter']:g} ms, mất gói ≤ {sla['loss']:g}%"


def members(p):
    """Nhóm đường của chính sách: [đường ưu tiên] + đường chia tải thêm (không trùng, theo thứ tự người dùng nói)."""
    out = [p["preferred"]] + [w for w in (p.get("balance") or []) if w in WAN_TYPES]
    return list(dict.fromkeys(w for w in out if w))


def is_balance(p):
    """Chính sách chia tải trên từ hai đường trở lên?"""
    return len(members(p)) >= 2


def _and(items):
    """Nối danh sách bằng dấu phẩy và “và”"""
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " và " + items[-1]


def path_text(p):
    """Phần đường đi của chính sách: "MPLS" hoặc "chia tải MPLS + Internet"."""
    return f"chia tải {wan_label(path_value(members(p)))}" if is_balance(p) else wan_label(p["preferred"])


def scope_text(p):
    """Phạm vi của chính sách dạng ngắn: "CN2 ↔ trụ sở", "CN2 ↔ CN3", "giữa các chi nhánh"..."""
    site, peer = p.get("site"), p.get("peer")
    if peer == PEER_BRANCHES:
        return f"{site} ↔ các chi nhánh khác" if site else "giữa các chi nhánh"
    if peer == PEER_ALL:
        return f"{site} ↔ mọi site khác" if site else "giữa mọi site"
    if peer:
        return f"{site or 'mọi chi nhánh'} ↔ {peer}"
    return f"{site or 'mọi chi nhánh'} ↔ trụ sở"


def summarize(p):
    """Tóm tắt intent SD-WAN: ứng dụng, phạm vi, đường, dự phòng, SLA"""
    back = f", dự phòng {wan_label(p['fallback'])}" if p.get("fallback") else ", dự phòng tự chọn"
    return f"{app_label(p['app'])} · {scope_text(p)}: {path_text(p)}{back} · {sla_text(p['sla'])}"


def scope_sentence(p):
    """Phạm vi dạng câu (đọc lại bằng parser ra đúng site / peer)."""
    site, peer = p.get("site"), p.get("peer")
    if peer == PEER_BRANCHES:
        return f"giữa {site} và các chi nhánh khác" if site else "giữa các chi nhánh"
    if peer == PEER_ALL:
        return f"giữa {site} và mọi site khác" if site else "giữa mọi site"
    if peer:
        return f"giữa {site} và {peer}" if site else f"giữa {peer} và mọi chi nhánh"
    return f"tại {site}" if site else "tại mọi chi nhánh"


def sentence(p):
    """Câu đầy đủ của một chính sách (đọc lại bằng parser ra đúng params) — để đề xuất cho người dùng."""
    if is_balance(p):
        how = "chia tải " + _and([wan_label(w) for w in members(p)])
    else:
        how = f"đi {wan_label(p['preferred'])}"
    s = f"{app_label(p['app'])} {scope_sentence(p)} {how}"
    if p.get("fallback"):
        s += f", dự phòng {wan_label(p['fallback'])}"
    sla = p["sla"]
    return s + f", trễ {sla['latency']:g} ms, jitter {sla['jitter']:g} ms, mất gói {sla['loss']:g}%"


_NAT = re.compile(r"([A-Za-z_\-]*)(\d*)$")


def _natural(name):
    """Khóa sắp xếp tự nhiên cho tên site / thiết bị"""
    m = _NAT.match(str(name))
    return (m.group(1), int(m.group(2) or 0), str(name)) if m else (str(name), 0, str(name))


def find_site(model, name):
    """Tên site trong mô hình khớp (không phân biệt hoa thường) với tên người dùng viết; None nếu không có."""
    if not model or not name:
        return None
    return next((s for s in model["sites"] if s.casefold() == str(name).casefold()), None)


def link_id(a, b, hub):
    """Tên đường liên kết của cặp site: có trụ sở -> tên chi nhánh (như trước khi có chính sách giữa chi nhánh)"""
    if b == hub:
        return a
    if a == hub:
        return b
    x, y = sorted((a, b), key=_natural)
    return f"{x}{LINK_SEP}{y}"


def link_pair(link, hub):
    """Tên đường liên kết -> (site, site kia); cặp có trụ sở -> (chi nhánh, trụ sở)."""
    if LINK_SEP in str(link):
        a, b = str(link).split(LINK_SEP, 1)
        return a, b
    return link, hub


def link_label(link, hub):
    """Nhãn đường nối giữa hai site (A ↔ B)"""
    a, b = link_pair(link, hub)
    return f"{a} ↔ {b}"


def common_wans(model, site, peer=None):
    """Loại WAN mà site và peer (None = trụ sở) cùng có (đường đi được giữa hai bên), theo thứ tự ưu tiên mặc định."""
    if not model:
        return []
    a, b = model["sites"].get(site), model["sites"].get(peer or model["hub"])
    if not a or not b or a is b:
        return []
    return [w for w in PREFERENCE if w in a["wans"] and w in b["wans"]]


def target_links(p, model):
    """Các cặp site (site, peer) mà intent áp dụng — cặp có trụ sở viết (chi nhánh, trụ sở)"""
    if not model:
        return []
    hub, sites = model["hub"], model["sites"]
    branches = sorted((s for s, v in sites.items() if not v["hub"]), key=_natural)
    site = find_site(model, p.get("site")) if p.get("site") else None
    if p.get("site") and not site:
        return []
    peer = p.get("peer")
    if peer not in PEER_SCOPES:
        peer = find_site(model, peer) if peer else hub
        if not peer:
            return []
    out, seen = [], set()
    for s in ([site] if site else branches):
        if peer == PEER_BRANCHES:
            others = [t for t in branches if t != s]
        elif peer == PEER_ALL:
            others = [t for t in sorted(sites, key=_natural) if t != s]
        else:
            others = [peer] if peer != s else []
        for t in others:
            link = link_id(s, t, hub)
            if link in seen:
                continue
            seen.add(link)
            a, b = link_pair(link, hub)
            if common_wans(model, a, b):
                out.append((a, b))
    return out


def history_of(hist, model, site, peer=None):
    """Số đo của các đường giữa hai site (peer None = trụ sở) từ lịch sử"""
    hub = model["hub"]
    link = link_id(site, peer or hub, hub)
    return {w: hist.get((link, w), []) for w in common_wans(model, site, peer)}


def target_sites(p, model):
    """Chi nhánh mà intent áp dụng cho lưu lượng tới TRỤ SỞ (cặp có trụ sở của target_links)"""
    hub = (model or {}).get("hub")
    return [a for a, b in target_links(p, model) if b == hub]


def ranked(p, model, site, peer=None):
    """Thứ tự ưu tiên các đường cho intent ở cặp (site, peer): đường ưu tiên, đường dự phòng"""
    common = common_wans(model, site, peer)
    order = [p["preferred"]] + ([p["fallback"]] if p.get("fallback") else [w for w in PREFERENCE if w != p["preferred"]])
    return [w for w in dict.fromkeys(order) if w in common]


def lost_links(old, new, model):
    """Các cặp site chính sách old đang phủ mà bản sửa new (cùng ứng dụng) không phủ nữa"""
    keep = set(target_links(new, model))
    return [x for x in target_links(old, model) if x not in keep] if old["app"] == new["app"] else []


def link_names(links, hub):
    """Các cặp site viết gọn: "CN1, CN3" (với trụ sở) hoặc "CN2 ↔ CN3" """
    return ", ".join(a if b == hub else f"{a} ↔ {b}" for a, b in links)


def lone_links(p, model):
    """Các cặp site mà chính sách chỉ còn dùng được một đường dù hai bên có nhiều đường chung -> {(site, site kia): đường còn lại}"""
    use = set(members(p)) | ({p["fallback"]} if p.get("fallback") else set(PREFERENCE))
    out = {}
    for a, b in target_links(p, model):
        common = common_wans(model, a, b)
        have = [w for w in common if w in use]
        if len(common) > 1 and len(have) == 1:
            out[(a, b)] = have[0]
    return out


def lone_text(links, hub):
    """Các cặp site chỉ còn một đường viết thành chữ: "CN1 chỉ còn LTE/4G" """
    by = {}
    for (a, b), w in links.items():
        by.setdefault(w, []).append(a if b == hub else f"{a} ↔ {b}")
    return "; ".join(f"{', '.join(v)} chỉ còn {wan_label(w)}" for w, v in by.items())


def valid_path(p, model, site, peer, value):
    """Đường đi đã lưu còn hợp với chính sách hiện tại không (intent bị sửa, hoặc mạng khác)"""
    try:
        ws = path_members(value)
    except ValueError:
        return False
    common = common_wans(model, site, peer)
    if any(w not in common for w in ws):
        return False
    if not is_balance(p):
        return len(ws) == 1
    group = set(members(p))
    if len(ws) > 1:
        return set(ws) <= group
    return ws[0] in group or (ws[0] == p["fallback"] if p.get("fallback") else True)


def loss_window(win, probes=LOSS_PROBES):
    """(số gói mất, số gói gửi) trong cửa sổ mất gói: chỉ tính các lần đo đường còn sống (mất kết nối xét riêng)"""
    up = [x for x in win if x["up"]]
    return (sum(float(x["loss"] or 0) * (x.get("sent") or probes) / 100 for x in up),
            sum(x.get("sent") or probes for x in up))


def loss_low(lost, sent, z=LOSS_Z):
    """Cận dưới Wilson (%) của tỉ lệ mất gói thật: chỉ coi là vượt ngưỡng khi chắc khoảng 95 % tỉ lệ thật cao hơn ngưỡng"""
    if sent <= 0:
        return 0.0
    q, z2 = lost / sent, z * z
    centre = q + z2 / (2 * sent)
    margin = z * math.sqrt(max(q * (1 - q), 0.0) / sent + z2 / (4 * sent * sent))
    return max(0.0, (centre - margin) / (1 + z2 / sent)) * 100


def loss_high(lost, sent, z=LOSS_Z):
    """Cận trên Wilson (%) của tỉ lệ mất gói thật: dùng khi phải chắc một đường không mất gói nhiều hơn số đo được"""
    if sent <= 0:
        return 100.0
    q, z2 = lost / sent, z * z
    centre = q + z2 / (2 * sent)
    margin = z * math.sqrt(max(q * (1 - q), 0.0) / sent + z2 / (4 * sent * sent))
    return min(1.0, (centre + margin) / (1 + z2 / sent)) * 100


def badness(sla, samples, strict, window=LOSS_SPAN):
    """Mức xấu của một đường so với ngưỡng SLA, lấy lớn nhất trong trễ, jitter, mất gói; strict: tính bất lợi cho đường này"""
    s, (lost, sent) = samples[0], loss_window(samples[:window])
    got = {"latency": s["latency"], "jitter": s["jitter"], "loss": loss_high(lost, sent) if strict else loss_low(lost, sent)}
    return max((math.inf if strict else 0.0) if v is None else v / max(sla[k], FLOOR[k]) for k, v in got.items())


def clearly_better(sla, new, old, window=LOSS_SPAN):
    """Đường new tốt hơn hẳn đường old không: mức xấu thấp hơn ít nhất 30 % trong BETTER_RUNS lần đo liên tiếp"""
    n = BETTER_RUNS
    return (len(new) >= n and len(old) >= n and all(s["up"] for s in new[:n])
            and all(not old[j]["up"] or badness(sla, new[j:], True, window) <= BETTER * badness(sla, old[j:], False, window) for j in range(n)))


def _less_bad(sla, history, current, wans, window):
    """Đường ít xấu nhất trong wans mà tốt hơn hẳn mọi đường trong current; None nếu không có"""
    ok = [w for w in wans if all(clearly_better(sla, history.get(w) or [], history.get(x) or [], window) for x in current)]
    return min(ok, key=lambda w: badness(sla, history[w], True, window)) if ok else None


def _violations(sla, s, loss, low=None):
    """Các ngưỡng SLA mà số đo đường WAN đang vượt (low: cận dưới Wilson của mất gói trong cửa sổ, None = so thẳng loss)"""
    out = []
    if s["latency"] is not None and s["latency"] > sla["latency"]:
        out.append(f"trễ {s['latency']:.0f} ms > {sla['latency']:g} ms")
    if s["jitter"] is not None and s["jitter"] > sla["jitter"]:
        out.append(f"jitter {s['jitter']:.1f} ms > {sla['jitter']:g} ms")
    if (loss if low is None else low) > sla["loss"]:
        out.append(f"mất gói {loss:.1f}% > {sla['loss']:g}%" if low is None else
                   f"mất gói {loss:.1f}% trong cửa sổ đo (chắc chắn trên {low:.1f}%) > {sla['loss']:g}%")
    return out


def link_state(sla, samples, window=LOSS_SPAN):
    """Trạng thái một đường theo SLA từ các lần đo (mới nhất trước) {time, up, latency, jitter, loss}"""
    if not samples:
        return {"measured": False, "up": None, "ok": False, "bad": 0, "good": 0, "since_bad": None, "why": "chưa đo",
                "latency": None, "jitter": None, "loss": None}
    flags = []
    for i, s in enumerate(samples):
        lost, sent = loss_window(samples[i:i + window])
        loss = 100 * lost / sent if sent else 0.0
        why = "mất kết nối (không nhận được gói nào)" if not s["up"] else "; ".join(_violations(sla, s, loss, loss_low(lost, sent)))
        flags.append((not why, why, loss))
    bad = next((i for i, f in enumerate(flags) if f[0]), len(flags))
    good = next((i for i, f in enumerate(flags) if not f[0]), len(flags))
    head = samples[0]
    return {"measured": True, "up": bool(head["up"]), "ok": flags[0][0], "bad": bad, "good": good,
            "since_bad": samples[bad - 1]["time"] if bad else None, "why": flags[0][1],
            "latency": head["latency"], "jitter": head["jitter"], "loss": round(flags[0][2], 1),
            "time": head["time"]}


def path_state(p, value, history, window=LOSS_SPAN):
    """Trạng thái SLA của đường đang dùng (link_state); nhóm chia tải thì gộp các thành viên"""
    try:
        ws = path_members(value)
    except ValueError:
        return {**link_state(p["sla"], [], window), "members": None}
    states = {w: link_state(p["sla"], history.get(w, []), window) for w in ws}
    if len(ws) == 1:
        return {**states[ws[0]], "members": None}
    done = [w for w in ws if states[w]["measured"]]
    if not done:
        return {**link_state(p["sla"], [], window), "members": states}
    worst = max(done, key=lambda w: (not states[w]["up"], not states[w]["ok"], states[w]["latency"] or 0))
    bad = [w for w in done if not states[w]["ok"]]
    return {**states[worst], "up": any(states[w]["up"] for w in done), "ok": not bad,
            "why": "; ".join(f"{wan_label(w)}: {states[w]['why']}" for w in bad) or None, "members": states}


def _stay_reason(lead, st, w, why, up):
    """Lý do giữ nguyên đường đang kém: nói đúng tình trạng của đường còn lại tốt nhất (w), không nói chung chung là "không có đường nào tốt hơn" """
    if not w:
        return f"{lead} nhưng không còn đường nào khác đang hoạt động"
    if why == "chưa có số đo":
        return f"{lead}; {wan_label(w)} chưa có số đo nên giữ nguyên"
    tail = "giữ nguyên để tránh chuyển qua lại" if up else "giữ nguyên"
    return f"{lead}; {wan_label(w)} cũng không đạt SLA ({st[w]['why']}) nên {tail}"


def choose(p, model, site, history, current=None, since=None, now=0.0, confirm=2, recover=3, hold=60.0, window=LOSS_SPAN,
           peer=None):
    """Chọn MỘT đường WAN cho intent p ở cặp (site, peer) — peer None = trụ sở."""
    order = ranked(p, model, site, peer)
    if not order:
        return None
    st = {w: link_state(p["sla"], history.get(w, []), window) for w in common_wans(model, site, peer)}

    def pick(exclude=None):
        """Đường tốt nhất còn lại: đạt SLA theo thứ tự ưu tiên; rồi tới đường chưa đo; rồi đường còn sống ít tệ nhất."""
        cands = [w for w in order if w != exclude]
        ok = next((w for w in cands if st[w]["ok"]), None)
        if ok:
            return ok, "đạt SLA"
        fresh = next((w for w in cands if not st[w]["measured"]), None)
        if fresh:
            return fresh, "chưa có số đo"
        alive = [w for w in st if w != exclude and st[w]["up"]]
        if alive:
            best = min(alive, key=lambda w: (st[w]["loss"], st[w]["latency"] or 0))
            return best, "không đường nào đạt SLA, chọn đường còn sống tốt nhất"
        return None, None

    if current not in st:
        w, why = pick()
        w = w or order[0]
        if w == p["preferred"]:
            reason = "đường ưu tiên" + ("" if why in ("đạt SLA", "chưa có số đo") else f" ({why})")
        elif p["preferred"] not in st:
            where = f"{site} và {peer}" if peer else site
            reason = f"{where} không cùng có đường {wan_label(p['preferred'])}, dùng {wan_label(w)}" if peer else \
                f"{site} không có đường {wan_label(p['preferred'])}, dùng {wan_label(w)}"
        else:
            reason = f"đường ưu tiên {wan_label(p['preferred'])} không đạt SLA ({st[p['preferred']]['why']}), dùng {wan_label(w)}"
        return {"wan": w, "reason": reason, "switch": current is not None, "detected_at": None}

    cur = st[current]
    keep = {"wan": current, "reason": None, "switch": False, "detected_at": None}
    if cur["measured"] and (not cur["up"] or cur["bad"] >= confirm):
        w, why = pick(exclude=current)
        ready = cur["up"] and why != "đạt SLA" and (since is None or now - since >= hold)
        best = _less_bad(p["sla"], history, [current], [x for x in st if x != current], window) if ready else None
        if best:
            return {"wan": best, "reason": f"{wan_label(current)} không đạt SLA {cur['bad']} lần đo liên tiếp ({cur['why']}) → {wan_label(best)} "
                                           f"(cũng không đạt SLA ({st[best]['why']}) nhưng tốt hơn rõ rệt)", "switch": True, "detected_at": cur["since_bad"]}
        if not w or (cur["up"] and why != "đạt SLA"):
            return {**keep, "reason": _stay_reason(f"{wan_label(current)} không đạt SLA ({cur['why']})" if cur["up"] else f"{wan_label(current)} {cur['why']}",
                                                   st, w, why, cur["up"])}
        lead = f"{wan_label(current)} {cur['why']}" if not cur["up"] else \
            f"{wan_label(current)} không đạt SLA {cur['bad']} lần đo liên tiếp ({cur['why']})"
        return {"wan": w, "reason": f"{lead} → {wan_label(w)} ({why})", "switch": True, "detected_at": cur["since_bad"]}
    better = order[:order.index(current)] if current in order else order
    back = next((w for w in better if st[w]["good"] >= recover), None)
    if back and (since is None or now - since >= hold):
        return {"wan": back, "reason": f"{wan_label(back)} đạt SLA trở lại {st[back]['good']} lần đo liên tiếp",
                "switch": True, "detected_at": None}
    return keep


def _backup(p, st, common, exclude):
    """Đường thay thế khi cả nhóm chia tải không dùng được: đường dự phòng chỉ định"""
    group = members(p)
    order = [p["fallback"]] if p.get("fallback") else [w for w in PREFERENCE if w not in group]
    order = [w for w in order if w in common and w not in exclude]
    ok = next((w for w in order if st[w]["ok"]), None)
    if ok:
        return ok, "đạt SLA"
    fresh = next((w for w in order if not st[w]["measured"]), None)
    if fresh:
        return fresh, "chưa có số đo"
    alive = [w for w in common if w not in exclude and st[w]["up"]]
    if alive:
        return min(alive, key=lambda w: (st[w]["loss"], st[w]["latency"] or 0)), "không đường nào đạt SLA, chọn đường còn sống tốt nhất"
    return None, None


def choose_balance(p, model, site, history, current=None, since=None, now=0.0, confirm=2, recover=3, hold=60.0, window=LOSS_SPAN,
                   peer=None):
    """Chọn NHÓM đường chia tải cho intent p ở cặp (site, peer) — cùng dữ liệu vào / ra như choose()"""
    common = common_wans(model, site, peer)
    if not common:
        return None
    group = [w for w in members(p) if w in common]
    st = {w: link_state(p["sla"], history.get(w, []), window) for w in common}
    try:
        cur = path_members(current) if current else None
    except ValueError:
        cur = None
    if cur is None or any(w not in common for w in cur):
        use = [w for w in group if st[w]["ok"] or not st[w]["measured"]]
        if use:
            skipped = [f"{wan_label(w)} {st[w]['why']}" for w in group if w not in use]
            reason = f"chia tải {wan_label(path_value(use))}" + (f" (bỏ {'; '.join(skipped)})" if skipped else "")
            if len(group) < len(members(p)):
                lack = [wan_label(w) for w in members(p) if w not in group]
                reason += f"; {site} và {peer or 'trụ sở'} không cùng có {', '.join(lack)}"
            return {"wan": path_value(use), "reason": reason, "switch": current is not None, "detected_at": None}
        w, why = _backup(p, st, common, ())
        w = w or common[0]
        lead = (f"nhóm chia tải {wan_label(path_value(group))} không đạt SLA" if group
                else f"{site} và {peer or 'trụ sở'} không cùng có {wan_label(path_value(members(p)))}")
        return {"wan": w, "reason": f"{lead}, dùng {wan_label(w)}" + (f" ({why})" if why else ""),
                "switch": current is not None, "detected_at": None}

    keep = {"wan": path_value(cur), "reason": None, "switch": False, "detected_at": None}
    bad = [w for w in cur if st[w]["measured"] and (not st[w]["up"] or st[w]["bad"] >= confirm)]
    ready = [w for w in group if w not in cur and st[w]["good"] >= recover and (since is None or now - since >= hold)]
    in_group = [w for w in cur if w in group]
    if in_group:
        new = [w for w in group if (w in cur and w not in bad) or w in ready]
        if not new:
            w, why = _backup(p, st, common, set(cur))
            eased = _ease(p, st, history, cur, common, window) if why != "đạt SLA" and (since is None or now - since >= hold) else None
            if eased:
                return eased
            if not w or (any(st[x]["up"] for x in cur) and why != "đạt SLA"):
                lead = "; ".join(f"{wan_label(x)} {'không đạt SLA (' + st[x]['why'] + ')' if st[x]['up'] else st[x]['why']}" for x in bad)
                return {**keep, "reason": _stay_reason(lead, st, w, why, any(st[x]["up"] for x in cur))}
            detected = min((st[x]["since_bad"] for x in bad if st[x]["since_bad"]), default=None)
            return {"wan": w, "reason": f"cả nhóm {wan_label(path_value(cur))} không dùng được "
                                        f"({'; '.join(wan_label(x) + ' ' + st[x]['why'] for x in bad)}) → {wan_label(w)} ({why})",
                    "switch": True, "detected_at": detected}
        if path_value(new) == path_value(cur):
            return keep
        parts = []
        if bad:
            parts.append("rút " + "; ".join(f"{wan_label(x)} ({'mất kết nối' if not st[x]['up'] else st[x]['why']})"
                                             for x in bad))
        added = [w for w in new if w not in cur]
        if added:
            parts.append("thêm " + ", ".join(f"{wan_label(x)} (đạt SLA {st[x]['good']} lần đo liên tiếp)" for x in added))
        detected = min((st[x]["since_bad"] for x in bad if st[x]["since_bad"]), default=None) if bad else None
        return {"wan": path_value(new), "reason": f"{'; '.join(parts)} → chia tải {wan_label(path_value(new))}",
                "switch": True, "detected_at": detected}
    if ready:
        return {"wan": path_value(ready), "reason": f"{wan_label(path_value(ready))} đạt SLA trở lại → quay về chia tải",
                "switch": True, "detected_at": None}
    if bad:
        w, why = _backup(p, st, common, set(cur))
        if w and why == "đạt SLA":
            return {"wan": w, "reason": f"{wan_label(cur[0])} {st[cur[0]]['why']} → {wan_label(w)} ({why})", "switch": True,
                    "detected_at": st[cur[0]]["since_bad"]}
        return (_ease(p, st, history, cur, common, window) if since is None or now - since >= hold else None) or keep
    return keep


def _ease(p, st, history, cur, common, window):
    """Chia tải khi mọi đường đang dùng đều không đạt SLA: chuyển sang đường ngoài nhóm tốt hơn hẳn, hoặc rút đường tệ hơn hẳn khỏi nhóm; None nếu không có"""
    detected = min((st[x]["since_bad"] for x in cur if st[x]["since_bad"]), default=None)
    if not detected:
        return None
    out = _less_bad(p["sla"], history, cur, [w for w in common if w not in cur], window)
    if out:
        lead = "; ".join(f"{wan_label(x)} {st[x]['why']}" for x in cur)
        return {"wan": out, "reason": f"{lead} → {wan_label(out)} (cũng không đạt SLA ({st[out]['why']}) nhưng tốt hơn rõ rệt)", "switch": True,
                "detected_at": detected}
    drop = [x for x in cur if any(clearly_better(p["sla"], history.get(w) or [], history.get(x) or [], window) for w in cur if w != x)]
    if not drop or len(drop) == len(cur):
        return None
    new = path_value([w for w in cur if w not in drop])
    why = "; ".join(f"{wan_label(x)} ({st[x]['why']})" for x in drop)
    return {"wan": new, "reason": f"rút {why} vì xấu hơn rõ rệt → còn {wan_label(new)}", "switch": True, "detected_at": detected}


def damp(d, p, history, current, recent, limit=2, span=600.0, window=LOSS_SPAN):
    """Hãm chuyển qua lại: đã đổi đường từ limit lần trong span giây thì chỉ đổi tiếp khi đường đang dùng đứt hoặc đường mới tốt hơn rõ rệt"""
    if not d or not d["switch"] or limit <= 0 or recent < limit or d["wan"] == current:
        return d
    try:
        old, new = path_members(current), path_members(d["wan"])
    except ValueError:
        return d
    seen = {w: history.get(w) or [] for w in old + new}
    if any(not seen[w] or not seen[w][0]["up"] for w in old):
        return d
    gone = [x for x in old if x not in new]
    if gone and all(any(clearly_better(p["sla"], seen[w], seen[x], window) for w in new) for x in gone):
        return d
    return {"wan": current, "switch": False, "detected_at": None,
            "reason": f"đã đổi đường {recent} lần trong {span / 60:g} phút nên tạm giữ {wan_label(current)}, chưa sang {wan_label(d['wan'])}"}


def decide(p, model, site, history, current=None, since=None, now=0.0, confirm=2, recover=3, hold=60.0, window=LOSS_SPAN,
           peer=None):
    """Chọn đường cho intent ở cặp (site, peer): chính sách chia tải -> choose_balance, một đường -> choose."""
    fn = choose_balance if is_balance(p) else choose
    return fn(p, model, site, history, current, since, now, confirm, recover, hold, window, peer=peer)
