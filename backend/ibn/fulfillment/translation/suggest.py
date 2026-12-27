import math
import threading
import time
from collections import Counter

from ... import config
from ...adapters.router import WAN_TYPES
from ...ai.stats import percentile
from ...errors import IBNError
from ...ssot import traffic
from ...ssot import wan as wan_store
from ...ssot.network_model import check_key, network_topo
from . import sdwan

DAYS = 7
MIN_SAMPLES = 30
MAX_ROWS = 4000
PEAK_MIN = 20
PEAK_RATIO = 1.15
MARGIN = 1.2
PAD = {"latency": 2.0, "jitter": 1.0, "loss": 0.5}
MIN_P95 = 1
FLAP_RATE = 0.05
FALLBACK_RATE = 0.5
CACHE_SECONDS = 300
METRICS = ("latency", "jitter", "loss")
NAMES = {"latency": "độ trễ", "jitter": "jitter", "loss": "mất gói"}

_cache, _lock = {}, threading.Lock()


def _n(x):
    """Số dạng chữ tiếng Việt, một chữ số thập phân: 18.94 -> "18,9"."""
    return f"{round(x, 1):g}".replace(".", ",")


def _unit(m, x):
    """Giá trị kèm đơn vị (% hoặc ms)"""
    return f"{_n(x)}%" if m == "loss" else f"{_n(x)} ms"


def _span(st):
    """Khoảng thời gian của số đo đem thống kê, dạng chữ: "trong 5 giờ qua", "trong 2 ngày qua"."""
    h = max(0.0, st["until"] - st["since"]) / 3600
    return f"trong {round(h / 24)} ngày qua" if h >= 48 else f"trong {max(1, round(h))} giờ qua"


def _pct(vals, q):
    """Phân vị q (0–100) của danh sách đã sắp xếp, nội suy tuyến tính; None nếu rỗng."""
    if not vals:
        return None
    k = (len(vals) - 1) * q / 100
    lo = math.floor(k)
    hi = min(lo + 1, len(vals) - 1)
    return vals[lo] + (vals[hi] - vals[lo]) * (k - lo)


def _nice(x, m):
    """Làm tròn LÊN tới bước dễ đọc: mất gói 0,5%; độ trễ / jitter 1 – 5 – 10 – 50 ms tùy độ lớn."""
    if m == "loss":
        step = 0.5 if x < 10 else 1
    else:
        step = 1 if x < 10 else 5 if x < 100 else 10 if x < 500 else 50
    v = math.ceil(round(x / step, 6)) * step
    return int(v) if float(v).is_integer() else round(v, 1)


def link_stats(rows):
    """Thống kê một đường từ các lần đo {time, up, latency, jitter, loss, wloss, sent, shaping} (cũ trước)"""
    if not rows:
        return None
    base = Counter(r["shaping"] for r in rows).most_common(1)[0][0]
    normal = [r for r in rows if r["shaping"] == base]
    alive = [r for r in normal if r["up"] and r["latency"] is not None]
    sent = sorted(r["sent"] for r in normal if r["sent"])
    out = {"samples": len(rows), "used": len(normal), "alive": len(alive), "impaired": len(rows) - len(normal),
           "down": sum(1 for r in normal if not r["up"]), "since": rows[0]["time"], "until": rows[-1]["time"],
           "sent": sent[len(sent) // 2] if sent else config.SDWAN_PROBES, "ok": len(alive) >= MIN_SAMPLES,
           "rows": [(r["up"], r["latency"], r["jitter"], r["wloss"] if r["wloss"] is not None else r["loss"]) for r in normal]}
    series = {"latency": [r["latency"] for r in alive], "jitter": [r["jitter"] or 0.0 for r in alive],
              "loss": [r["wloss"] if r["wloss"] is not None else r["loss"] for r in alive]}
    for m in METRICS:
        vals = sorted(series[m])
        p95 = _pct(vals, 95)
        out[m] = {"p50": _pct(vals, 50), "p95": p95, "p99": _pct(vals, 99), "need": p95, "peak_hour": None, "peak": None}
    for m in ("latency", "jitter"):
        hours = {}
        for r in alive:
            hours.setdefault(time.localtime(r["time"]).tm_hour, []).append(r[m] or 0.0)
        peaks = [(h, _pct(sorted(v), 95)) for h, v in hours.items() if len(v) >= PEAK_MIN]
        if len(peaks) >= 2 and out[m]["p95"] is not None:
            h, p = max(peaks, key=lambda x: x[1])
            if p >= out[m]["p95"] * PEAK_RATIO and p - out[m]["p95"] >= 1:
                out[m].update(peak_hour=h, peak=p, need=p)
    return out


def violation_rate(st, sla):
    """Tỷ lệ lần đo LÚC BÌNH THƯỜNG, đường còn kết nối, mà vượt một trong ba ngưỡng của sla."""
    rows = [r for r in st["rows"] if r[0]]
    if not rows:
        return 0.0
    bad = sum(1 for _, lat, jit, loss in rows
              if (lat is not None and lat > sla["latency"]) or (jit is not None and jit > sla["jitter"]) or loss > sla["loss"])
    return bad / len(rows)


def wan_stats(key, links, now=None):
    """{(site, wan): thống kê} của các đường links = [(site, wan)] của mạng key, từ số đo DAYS ngày gần nhất"""
    now = now or time.time()
    out = {}
    for site, w in dict.fromkeys(links):
        ck = (key, site, w)
        with _lock:
            hit = _cache.get(ck)
        if hit and 0 <= now - hit[0] < CACHE_SECONDS:
            st = hit[1]
        else:
            st = link_stats(wan_store.link_samples(key, site, w, now - DAYS * 86400, MAX_ROWS, config.SDWAN_WINDOW))
            with _lock:
                _cache[ck] = (now, st)
        if st:
            out[(site, w)] = st
    return out


def links_for(p, model):
    """Các đường liên quan tới chính sách p: mọi loại WAN chung của từng cặp site áp dụng"""
    hub = model["hub"]
    return [(sdwan.link_id(a, b, hub), w) for a, b in sdwan.target_links(p, model) for w in sdwan.common_wans(model, a, b)]


def stats_for(key, p, topo):
    """Thống kê các đường của chính sách SD-WAN p trên mạng key; None nếu mạng không có SD-WAN."""
    model = (topo or {}).get("sdwan")
    if not model:
        return None
    return wan_stats(key, links_for(p, model))


def _roles(p, model, stats):
    """[(chi nhánh, đường, vai trò, thống kê)]: đường ưu tiên và đường dự phòng"""
    out = []
    for a, b in sdwan.target_links(p, model):
        s = sdwan.link_id(a, b, model["hub"])
        common = sdwan.common_wans(model, a, b)
        pref = p.get("preferred") if p.get("preferred") in common else None
        if pref:
            out.append((s, pref, "ưu tiên", stats.get((s, pref))))
        for w in (p.get("balance") or []):
            if w in common and w != pref:
                out.append((s, w, "chia tải", stats.get((s, w))))
        alt = p.get("fallback") if p.get("fallback") in common and p.get("fallback") != pref else None
        role = "dự phòng"
        if not alt:
            cands = [w for w in common if w != pref and (stats.get((s, w)) or {}).get("ok")]
            alt = min(cands, key=lambda w: stats[(s, w)]["latency"]["need"]) if cands else None
            role = "dự phòng (tự chọn)"
        if alt:
            out.append((s, alt, role, stats.get((s, alt))))
    return out


def _link_view(s, w, role, st):
    """Một dòng bảng số đo cho biểu mẫu."""
    view = {"site": s, "wan": w, "label": sdwan.wan_label(w), "role": role, "samples": 0}
    if st:
        view.update(samples=st["used"], impaired=st["impaired"], ok=st["ok"],
                    **{m: {k: (round(v, 2) if isinstance(v, float) else v) for k, v in st[m].items()} for m in METRICS})
    return view


def hint(p, model, stats):
    """Ngưỡng SLA gợi ý cho chính sách p ({app, site, preferred, fallback}) từ thống kê stats (wan_stats)."""
    roles = _roles(p, model, stats)
    links = [_link_view(*r) for r in roles]
    usable = [r for r in roles if r[3] and r[3]["ok"]]
    if not any(r[2] == "ưu tiên" for r in usable):
        return {"available": False, "links": links, "days": DAYS,
                "reason": f"Chưa đủ số đo của đường ưu tiên (cần từ {MIN_SAMPLES} lần đo lúc đường bình thường trong {DAYS} "
                          "ngày qua): chạy mạng này vài phút để vòng SD-WAN đo rồi mở lại biểu mẫu."}
    app = sdwan.APPS.get(p.get("app")) or sdwan.APPS["all"]
    default = app["sla"]
    values, why, floored = {}, {}, None
    for m in METRICS:
        s, w, role, st = max(usable, key=lambda r: r[3][m]["need"] or 0)
        need = st[m]["need"] or 0.0
        v = _nice(need * MARGIN + PAD[m], m)
        text = (f"lớn nhất là {sdwan.wan_label(w)} tại {s} ({role}): p95 {_unit(m, st[m]['p95'])}"
                + (f", giờ cao điểm {st[m]['peak_hour']}h p95 {_unit(m, st[m]['peak'])}" if st[m]["peak_hour"] is not None else "")
                + f" → × {_n(MARGIN)} + {_unit(m, PAD[m])}")
        if m == "loss":
            window = config.SDWAN_WINDOW * min(r[3]["sent"] for r in usable)
            floor = _nice(100 / window, m) if window else 0
            if floor > v:
                v, floored = floor, window
                text += f"; không dưới 1 gói / {window} gói của cửa sổ đánh giá ({_n(100 / window)}%)"
        top = sdwan.SLA_LIMITS[m][1]
        if v > top:
            v = top
            text += f"; không quá {_unit(m, top)} (mức tối đa cho phép)"
        values[m] = v
        why[m] = text + f" → {_unit(m, v)} (mặc định của {app['label']}: {_unit(m, default[m])})."
    notes = []
    looser = [m for m in METRICS if values[m] > default[m] and not (m == "loss" and floored)]
    tighter = [m for m in ("latency", "jitter") if values[m] < default[m]]
    if looser:
        notes.append(f"Đường hiện có không đáp ứng mức thường dùng cho {app['label']} ở "
                     f"{', '.join(NAMES[m] for m in looser)}: cân nhắc đổi đường ưu tiên / dự phòng.")
    elif tighter:
        notes.append(f"{' và '.join(NAMES[m] for m in tighter).capitalize()} chặt hơn SLA mặc định của {app['label']}: đường "
                     "ưu tiên lúc bình thường vẫn đạt, khi suy giảm sẽ bị phát hiện và chuyển đường sớm hơn.")
    if floored and values["loss"] > default["loss"]:
        notes.append(f"Mất gói gợi ý cao hơn mặc định ({_unit('loss', default['loss'])}) vì mỗi lần đánh giá chỉ dựa trên "
                     f"{floored} gói: ngưỡng thấp hơn {_n(100 / floored)}% thì chỉ một gói mất lẻ tẻ đã làm đường bị coi "
                     "là vi phạm.")
    missing = [f"{sdwan.wan_label(w)} tại {s}" for s, w, _, st in roles if not (st and st["ok"])]
    if missing:
        notes.append(f"Chưa đủ số đo: {', '.join(missing)} — gợi ý chỉ theo các đường đã đo.")
    return {"available": True, "values": values, "why": why, "note": " ".join(notes), "links": links, "days": DAYS,
            "samples": sum(r[3]["alive"] for r in usable), "impaired": sum(r[3]["impaired"] for r in usable),
            "down": sum(r[3]["down"] for r in usable)}


def sla_hint(network, app, site=None, preferred=None, fallback=None, peer=None, balance=None):
    """Gợi ý ngưỡng SLA cho biểu mẫu chính sách SD-WAN của mạng network (DX02, GET /api/sdwan/sla-hint)."""
    key = check_key(network)
    if app not in sdwan.APPS:
        raise IBNError(400, "Ứng dụng không hỗ trợ.")
    balance = list(balance or [])
    for w in [preferred, fallback] + balance:
        if w is not None and w not in WAN_TYPES:
            raise IBNError(400, "Đường WAN phải là MPLS, Internet hoặc LTE.")
    model = (network_topo(key) or {}).get("sdwan")
    if not model:
        return {"available": False, "reason": "Mạng này không có SD-WAN.", "links": [], "days": DAYS}
    p = {"app": app, "site": site, "peer": peer, "preferred": preferred, "balance": balance, "fallback": fallback}
    for name in (site, None if peer in sdwan.PEER_SCOPES else peer):
        if name and not sdwan.find_site(model, name):
            return {"available": False, "reason": f"Không có site {name}.", "links": [], "days": DAYS}
    return hint(p, model, wan_stats(key, links_for(p, model)))


def sla_warnings(p, model, stats, limit=3):
    """Cảnh báo khi xem trước intent SD-WAN p (đã chuẩn hóa, có sla): với ngưỡng của intent"""
    out, tip = [], None
    for a, b in sdwan.target_links(p, model):
        s = sdwan.link_id(a, b, model["hub"])
        common = sdwan.common_wans(model, a, b)
        for w, role in ([(p.get("preferred"), "ưu tiên")] + [(x, "ưu tiên") for x in (p.get("balance") or [])]
                        + [(p.get("fallback"), "dự phòng")]):
            st = stats.get((s, w)) if w in common else None
            if not st or not st["ok"]:
                continue
            rate = violation_rate(st, p["sla"])
            if rate <= (FLAP_RATE if role == "ưu tiên" else FALLBACK_RATE):
                continue
            over = [f"{NAMES[m]} p95 {_unit(m, st[m]['need'])} > {_unit(m, p['sla'][m])}" for m in METRICS
                    if st[m]["need"] is not None and st[m]["need"] > p["sla"][m]]
            reason = "; ".join(over) or "độ trễ / jitter / mất gói lẻ tẻ vượt ngưỡng"
            if tip is None:
                h = hint(p, model, stats)
                tip = (f" Gợi ý theo số đo: trễ ≤ {_unit('latency', h['values']['latency'])}, jitter ≤ "
                       f"{_unit('jitter', h['values']['jitter'])}, mất gói ≤ {_unit('loss', h['values']['loss'])}."
                       if h["available"] else "")
            share = f"{round(100 * rate)}% số lần đo {_span(st)}"
            if role == "ưu tiên":
                out.append(f"Với ngưỡng SLA này, {sdwan.wan_label(w)} tại {s} lúc bình thường không đạt SLA ở {share} "
                           f"({reason}): đường ưu tiên sẽ thường xuyên bị coi là vi phạm và chuyển đường vô cớ.{tip}")
            else:
                out.append(f"Đường dự phòng {sdwan.wan_label(w)} tại {s} lúc bình thường không đạt ngưỡng SLA này ở {share} "
                           f"({reason}): chuyển sang cũng không đạt SLA.{tip}")
    if len(out) > limit:
        out = out[:limit] + [f"… và {len(out) - limit} đường khác cũng như vậy."]
    return out


def _nice_mbps(v):
    """Làm tròn lên mức Mbps dễ đọc: 1,6 -> 2, 7 -> 8, 23 -> 25, 140 -> 150."""
    if v <= 5:
        return max(1, int(math.ceil(v)))
    mag = 10 ** int(math.floor(math.log10(v)))
    for m in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10):
        if v <= m * mag:
            return int(m * mag)
    return int(10 * mag)


def rate_hint(key, hosts, hours=24):
    """DX02: mức giới hạn băng thông gợi ý cho các host theo p95 lưu lượng thực tế; máy gần như không có lưu lượng thì không gợi ý."""
    series = traffic.host_series(key, time.time() - hours * 3600)
    per = {}
    for h in hosts:
        pts = series.get(h) or []
        vals = [max(up, down) for _, up, down in pts]
        if len(vals) < 10:
            per[h] = {"samples": len(vals)}
            continue
        p95 = percentile(vals, 95)
        per[h] = {"samples": len(vals), "p50": round(percentile(vals, 50), 2), "p95": round(p95, 2), "max": round(max(vals), 2),
                  **({"suggest": _nice_mbps(p95 * 1.5)} if p95 >= MIN_P95 else {})}
    have = [v for v in per.values() if "suggest" in v]
    if not have:
        seen = [v["max"] for v in per.values() if "max" in v]
        why = (f"Chưa đủ lưu lượng để gợi ý: 95% số lần đo trong {hours} giờ qua dưới {MIN_P95} Mbps (cao nhất {max(seen):g} Mbps). "
               "Đặt mức theo nhu cầu của ứng dụng." if seen else
               f"Chưa đủ số đo lưu lượng (cần >= 10 lần lấy mẫu mỗi host trong {hours} giờ).")
        return {"hosts": per, "suggest": None, "why": why}
    sug = max(v["suggest"] for v in have)
    p95 = max(v["p95"] for v in have)
    return {"hosts": per, "suggest": sug,
            "why": f"p95 lưu lượng thực tế lớn nhất {p95:g} Mbps × 1,5 (đệm cho lúc cao điểm), làm tròn lên {sug} Mbps."}
