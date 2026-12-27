import time

from .. import config
from ..adapters.ovs import UPLINK_MBPS
from ..ai.stats import percentile
from ..ssot import traffic


def _wan_link(router, w):
    """Khóa liên kết "a|b" giữa router và switch nhà mạng của đường w (đọc trạng thái mạng đang chạy)."""
    from ..ssot.network_model import read_live_state
    st = read_live_state() or {}
    wans = {n["id"]: n.get("wan") for n in st.get("nodes", []) if n.get("wan")}
    for l in st.get("links", []):
        for r, sw in ((l["source"], l["target"]), (l["target"], l["source"])):
            if r == router and wans.get(sw) == w:
                return traffic.link_key(r, sw)
    return None


def _site_link(model, site, w):
    """Khóa liên kết WAN đường w của site: nối vào router chính, hoặc router dự phòng nếu đường đó thuộc nó."""
    s = model["sites"][site]
    return _wan_link(s["router"], w) or (_wan_link(s["backup"], w) if s.get("backup") else None)


def _wan_util(key, model, site, w, since):
    """% dùng p95 của liên kết router chi nhánh – switch nhà mạng của đường w (từ lịch sử lưu lượng)."""
    link = _site_link(model, site, w)
    pts = traffic.link_series(key, since).get(link, []) if link else []
    vals = [u for _, _, u in pts if u is not None]
    return (percentile(vals, 95), len(vals)) if vals else (None, 0)


PKT_BITS = 1000 * 8
RHO_MAX = 0.95


def _capacity(model, site, w):
    """Băng thông (Mbps) của đường w tại site theo mô hình SD-WAN (không có thì 20)"""
    wans = model["sites"][site].get("wans") or {}
    v = wans.get(w) if isinstance(wans, dict) else None
    return float((v or {}).get("bw") or 20)


def _pairs(key, site, w, since, link):
    """Cặp (mức dùng ρ của cổng WAN, độ trễ đo được) trong cùng khoảng 30 giây, cũ trước"""
    from ..ssot import wan
    if not link:
        return []
    util = {}
    for t, _, u in traffic.link_series(key, since).get(link, []):
        util.setdefault(round(t / 30), []).append(u or 0.0)
    out = []
    for r in wan.link_samples(key, site, w, since, max_rows=3000):
        if r["up"] and r["latency"] is not None:
            u = util.get(round(r["time"] / 30))
            if u:
                out.append((r["time"], min(max(u) / 100, RHO_MAX), r["latency"]))
    return [(rho, lat) for _, rho, lat in sorted(out)]


def _ls(pairs, service_ms):
    """Bình phương tối thiểu trễ = d0 + k·ρ/(1−ρ) với d0, k ≥ 0; ρ gần như không đổi thì k lấy theo lý thuyết M/M/1"""
    n = len(pairs)
    q = [rho / (1 - rho) for rho, _ in pairs]
    y = [lat for _, lat in pairs]
    mq, my = sum(q) / n, sum(y) / n
    sqq = sum((a - mq) ** 2 for a in q)
    if sqq / n < 0.02 ** 2:
        k = service_ms
        d0 = max(0.0, sorted(b - k * a for a, b in zip(q, y))[n // 2])
        return d0, k
    k = sum((a - mq) * (b - my) for a, b in zip(q, y)) / sqq
    d0 = my - k * mq
    if k < 0:
        k, d0 = 0.0, my
    elif d0 < 0:
        d0, k = 0.0, sum(a * b for a, b in zip(q, y)) / max(sum(a * a for a in q), 1e-9)
    return d0, k


def fit_queue(pairs, service_ms, min_pairs=50):
    """Khớp mô hình hàng đợi M/M/1 trễ = trễ nền + k·ρ/(1−ρ) trên cặp (ρ, trễ); kiểm tra trên 20 % cuối -> (d0, k, sai số tương đối, số cặp) hoặc None"""
    if len(pairs) < min_pairs:
        return None
    cut = int(len(pairs) * 0.8)
    d0, k = _ls(pairs[:cut], service_ms)
    test = pairs[cut:]
    mre = sum(abs(d0 + k * rho / (1 - rho) - lat) / max(lat, 0.1) for rho, lat in test) / max(len(test), 1)
    d0, k = _ls(pairs, service_ms)
    return d0, k, round(mre, 3), len(pairs)


def predict_sdwan(key, p, topo, now=None):
    """Dự đoán ảnh hưởng của intent SD-WAN lên đường WAN dựa trên số đo 2 giờ qua"""
    from ..fulfillment.translation import sdwan
    from ..ssot import wan
    now = now or time.time()
    model = (topo or {}).get("sdwan")
    if not model:
        return []
    since = now - 2 * 3600
    out = []
    for site in sdwan.target_sites(p, model):
        order = sdwan.ranked(p, model, site)
        if not order:
            continue
        w = order[0]
        rows = [r for r in wan.link_samples(key, site, w, since, max_rows=1500) if r["up"] and r["latency"] is not None]
        if len(rows) < 20:
            out.append({"site": site, "wan": w, "ok": None, "how": "chưa có số đo", "text": f"{site} đi {sdwan.wan_label(w)}: chưa có số đo để dự đoán"})
            continue
        lat = [r["latency"] for r in rows]
        jit = [r["jitter"] or 0 for r in rows]
        loss = [r["wloss"] or 0 for r in rows]
        util, n_util = _wan_util(key, model, site, w, since)
        rho = min((util or 0.0) / 100, RHO_MAX)
        service_ms = PKT_BITS / (_capacity(model, site, w) * 1e6) * 1000
        fit = fit_queue(_pairs(key, site, w, since, _site_link(model, site, w)), service_ms)
        if fit:
            d0, k, mre, n_pairs = fit
            pred = max(d0 + k * rho / (1 - rho), percentile(lat, 95))
            how = (f"mô hình hàng đợi M/M/1 khớp từ {n_pairs} cặp (tải, trễ): trễ nền {d0:.1f} ms + {k:.2f} ms × ρ/(1−ρ), "
                   f"sai số tương đối {mre:.0%} trên phần để dành; tải p95 ρ = {rho:.0%}")
        elif util is not None:
            pred = max(percentile(lat, 50) + service_ms * rho / (1 - rho), percentile(lat, 95))
            how = (f"trễ nền + thời gian chờ M/M/1 ở tải p95 ρ = {rho:.0%} (gói {PKT_BITS // 8} byte, "
                   f"{_capacity(model, site, w):g} Mbps), không thấp hơn p95 độ trễ đã đo")
        else:
            pred = percentile(lat, 95)
            how = "p95 độ trễ đo được (chưa có số đo tải)"
        pj, pl = percentile(jit, 95), sum(loss) / len(loss)
        sla = p["sla"]
        ok = pred <= sla["latency"] and pj <= sla["jitter"] and pl <= sla["loss"]
        text = (f"Dự đoán: {site} đi {sdwan.wan_label(w)} trễ ~{pred:.0f} ms (SLA {sla['latency']:g}), jitter ~{pj:.1f} ms "
                f"(SLA {sla['jitter']:g}), mất gói ~{pl:.1f}% (SLA {sla['loss']:g}%) — " + ("đạt" if ok else "KHÓ ĐẠT"))
        out.append({"site": site, "wan": w, "latency": round(pred, 1), "jitter": round(pj, 2), "loss": round(pl, 2),
                    "util_p95": round(util, 1) if util is not None else None, "ok": ok, "how": how, "text": text})
    return out


def predict_qos(key, p, topo, intents, now=None):
    """Dự đoán ảnh hưởng của intent QoS dựa trên lưu lượng 6 giờ qua"""
    now = now or time.time()
    hosts = (topo or {}).get("hosts", {})
    out = []
    series = traffic.host_series(key, now - 6 * 3600)
    if p.get("min"):
        per_sw = {}
        for h in p["hosts"]:
            sw = (hosts.get(h) or {}).get("switch")
            if sw:
                per_sw.setdefault(sw, []).append(h)
        for sw, hs in per_sw.items():
            on_sw = [h for h, v in hosts.items() if v.get("switch") == sw]
            load = []
            for h in on_sw:
                vals = [up for _, up, _ in series.get(h, [])]
                if vals:
                    load.append(percentile(vals, 95))
            used = sum(load) if load else None
            granted = sum(i["params"].get("min") or 0 for i in intents if i["type"] == "qos" and i.get("enabled", True)
                          and any(x in on_sw for x in i["params"]["hosts"]) and not set(i["params"]["hosts"]) & set(p["hosts"]))
            residual = (config.HEALTH_LINK_MBPS or UPLINK_MBPS) - (used or 0) - granted
            need = p["min"] * len(hs)
            ok = residual >= need
            out.append({"switch": sw, "hosts": hs, "residual": round(residual, 1), "need": need, "ok": ok,
                        "how": "p95 lưu lượng gửi đi của host trên switch" if used is not None else "chưa có số đo lưu lượng",
                        "text": f"Dự đoán: đường lên {sw} còn ~{residual:.0f} Mbps (đã cấp bảo đảm {granted:g}, đang dùng p95 "
                                f"{(used or 0):.0f}) — cần {need:g} Mbps bảo đảm: " + ("đủ" if ok else "KHÔNG ĐỦ khi tranh chấp")})
    if p.get("rate"):
        for h in p["hosts"]:
            vals = [max(up, down) for _, up, down in series.get(h, [])]
            if len(vals) >= 10:
                p95 = percentile(vals, 95)
                ok = p95 <= p["rate"]
                out.append({"host": h, "p95": round(p95, 2), "rate": p["rate"], "ok": ok, "how": "p95 lưu lượng 6 giờ",
                            "text": f"Dự đoán: {h} dùng p95 {p95:.1f} Mbps — giới hạn {p['rate']:g} Mbps "
                                    + ("không ảnh hưởng lúc bình thường" if ok else "THẤP HƠN mức dùng thực tế, host sẽ bị nghẽn")})
    return out


def predict(key, type_, params, topo, intents):
    """-> {items, warnings} (warnings: câu cảnh báo cho phần xem trước)."""
    try:
        if type_ == "sdwan":
            items = predict_sdwan(key, params, topo)
        elif type_ == "qos":
            items = predict_qos(key, params, topo, intents)
        else:
            return None
    except Exception as e:
        return {"items": [], "warnings": [], "error": str(e)}
    return {"items": items, "warnings": [i["text"] for i in items if i.get("ok") is False]}
