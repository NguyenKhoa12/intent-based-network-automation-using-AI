import math
import threading
import time
from collections import deque
from functools import partial

from .. import config
from ..adapters import agent, firewall
from ..adapters.mininet import topo_from_live
from ..ai import settings as ai
from ..errors import IBNError
from ..fulfillment.orchestration.orchestrator import LOCK
from ..fulfillment.translation import sdwan as sdwan_rules
from ..fulfillment.translation.policy import allow_items
from ..intent import natural_key
from ..ssot import health as store_health
from ..ssot import sites as site_store
from ..ssot import store
from ..ssot.audit import audit
from ..ssot.network_model import network_label, read_live_state, running_network
from . import adaptive, anomaly, compliance, monitoring

ACTION = "Đo sức khỏe mạng"
RESTART = "sudo systemctl restart netlab-agent"
PROBE_KEYS = ("reachability", "latency", "jitter", "loss", "mos")
STP_WAIT = ("listening", "learning")
STP_CUT = ("blocking", "discarding")

CRITERIA = [
    {"key": "devices", "label": "Thiết bị hoạt động", "group": "Khả dụng", "unit": "%", "better": "high",
     "good": 100, "bad": 80, "weight": 1,
     "how": "Switch / host / router còn ít nhất một liên kết dữ liệu đang lên."},
    {"key": "links", "label": "Liên kết hoạt động", "group": "Khả dụng", "unit": "%", "better": "high",
     "good": 100, "bad": 80, "weight": 2,
     "how": "Cổng phía switch của liên kết đang ở trạng thái up (đọc /sys/class/net mỗi giây)."},
    {"key": "reachability", "label": "Liên lạc giữa các host", "group": "Khả dụng", "unit": "%", "better": "high",
     "good": 100, "bad": 80, "weight": 2,
     "how": "Số cặp host mẫu ping thông / số cặp đã đo. Chỉ đo cặp đáng ra phải thông theo intent."},
    {"key": "controller", "label": "Switch nối controller", "group": "Khả dụng", "unit": "%", "better": "high",
     "good": 100, "bad": 80, "weight": 2,
     "how": "Switch do ONOS điều khiển đang giữ kết nối OpenFlow với controller (ONOS báo available). Mạng chạy ở chế độ "
            "switch tự học (không controller) thì không chấm."},
    {"key": "stp", "label": "STP ổn định", "group": "Khả dụng", "unit": "%", "better": "high",
     "good": 100, "bad": 80, "weight": 2,
     "how": "Switch chạy STP đã hội tụ: không còn cổng đang nghe / học, có cổng chuyển tiếp (cổng STP ở forwarding hoặc "
            "cổng biên nối máy đang lên — cổng biên không tham gia STP nên chuyển tiếp ngay, như portfast), cả vùng (site) "
            "thống nhất một root bridge, và vùng có vòng lặp thì phải có cổng bị chặn (blocking) — không có là nguy cơ bão "
            "broadcast. Đọc trạng thái cổng và cổng biên từ OVSDB."},
    {"key": "latency", "label": "Độ trễ (RTT)", "group": "Hiệu năng", "unit": "ms", "better": "low",
     "good": 50, "bad": 200, "weight": 1,
     "how": "Thời gian khứ hồi trung bình của các cặp host mẫu (ping)."},
    {"key": "jitter", "label": "Jitter", "group": "Hiệu năng", "unit": "ms", "better": "low",
     "good": 5, "bad": 30, "weight": 1,
     "how": "Độ dao động của RTT (mdev của ping), trung bình các cặp host mẫu."},
    {"key": "loss", "label": "Mất gói", "group": "Hiệu năng", "unit": "%", "better": "low",
     "good": 0.5, "bad": 5, "weight": 2,
     "how": "Tỉ lệ gói ping không có trả lời, trung bình các cặp host mẫu."},
    {"key": "mos", "label": "Chất lượng thoại", "group": "Hiệu năng", "unit": "MOS", "better": "high",
     "good": 4.3, "bad": 3.1, "weight": 1,
     "how": "Điểm MOS 1–5 ước tính theo E-model rút gọn (ITU-T G.107) từ độ trễ một chiều (RTT/2), jitter và mất gói của "
            "từng cặp host mẫu; lấy cặp thấp nhất. Từ khoảng 4 trở lên là người nghe hài lòng."},
    {"key": "utilization", "label": "Mức dùng băng thông", "group": "Tải & lỗi", "unit": "%", "better": "low",
     "good": 60, "bad": 100, "weight": 1,
     "how": "Liên kết bận nhất: lưu lượng chiều cao hơn / băng thông khai báo của liên kết, tại thời điểm đo. Chỉ tính liên kết có "
            "khai báo băng thông (các đường WAN); dây LAN ảo không giới hạn tốc độ nên không tính ra %."},
    {"key": "port_errors", "label": "Lỗi / rớt gói trên cổng", "group": "Tải & lỗi", "unit": "%", "better": "low",
     "good": 0.1, "bad": 2, "weight": 1,
     "how": "(gói lỗi + gói bị rớt) / tổng gói qua các cổng switch kể từ lần đo trước. Giới hạn băng thông (QoS) "
            "cũng làm tăng gói bị rớt."},
    {"key": "flaps", "label": "Liên kết chập chờn", "group": "Tải & lỗi", "unit": "lần", "better": "low",
     "good": 0, "bad": 10, "weight": 1,
     "how": f"Số lần cổng switch đổi trạng thái lên / xuống trong {config.HEALTH_FLAP_MINUTES:g} phút gần nhất (bộ đếm "
            "carrier_changes của card mạng, như số lần link up / down trên thiết bị thật)."},
    {"key": "wan_sla", "label": "Đường WAN đạt SLA", "group": "Hiệu năng", "unit": "%", "better": "high",
     "good": 100, "bad": 70, "weight": 1,
     "how": "Đường WAN đang dùng của các intent SD-WAN đạt SLA của intent (độ trễ, jitter, mất gói) theo các lần đo SLA "
            "gần nhất."},
    {"key": "flows", "label": "Luồng nghiệp vụ", "group": "Khả dụng", "unit": "%", "better": "high",
     "good": 100, "bad": 80, "weight": 2,
     "how": "Mỗi phân đoạn (VLAN, LAN, vùng) của mỗi site một máy mở kết nối TCP thật tới ERP ở trụ sở (cổng 3200) và web "
            "Internet (443); máy sao lưu trụ sở mở rsync (873) tới máy sao lưu site dự phòng; cổng 802.1X của máy có chứng "
            "thư phải được cấp quyền, của máy lạ phải bị chặn. Mỗi luồng so với kết quả mong đợi theo intent và tường lửa "
            "vùng (vd. Wi-Fi khách phải KHÔNG vào được ERP): tỉ lệ luồng đúng mong đợi. Thử lại mỗi "
            f"{config.HEALTH_FLOW_INTERVAL / 60:g} phút (nút Đo ngay thử ngay), giữa hai lần dùng kết quả gần nhất."},
]
_BY_KEY = {c["key"]: c for c in CRITERIA}

_prev_counters = {}
_last_error = {}
_flow_rows = {}
_flaps = {}
_flap_lock = threading.Lock()


def score_of(c, value):
    """Điểm 0–100 của một giá trị theo ngưỡng của tiêu chí c (None nếu không đo được)."""
    if value is None:
        return None
    good, bad = c["good"], c["bad"]
    if c["better"] == "high":
        frac = (value - bad) / (good - bad)
    else:
        frac = (bad - value) / (bad - good)
    return round(100 * min(1.0, max(0.0, frac)), 1)


def status_of(score):
    """Điểm sức khỏe -> mức good / warn / bad"""
    if score is None:
        return "na"
    return "good" if score >= 80 else "warn" if score >= 50 else "bad"


def overall(items):
    """Điểm chung: trung bình có trọng số các tiêu chí đo được."""
    have = [(i["score"], _BY_KEY[i["key"]]["weight"]) for i in items if i["score"] is not None]
    if not have:
        return None
    return round(sum(s * w for s, w in have) / sum(w for _, w in have), 1)


def mos_of(latency, jitter, loss):
    """Điểm MOS 1–5 của thoại theo E-model rút gọn (ITU-T G.107): trễ một chiều RTT/2 + 2 lần jitter + 10 ms mã hóa."""
    if latency is None:
        return None
    d = latency / 2 + 2 * (jitter or 0) + 10
    r = 93.2 - (d / 40 if d < 160 else (d - 120) / 10) - 2.5 * (loss or 0)
    if r <= 0:
        return 1.0
    if r >= 100:
        return 4.5
    return round(1 + 0.035 * r + 7e-6 * r * (r - 60) * (100 - r), 2)


def pick_pairs(hosts, enabled, limit, fw=None):
    """Cặp host để đo chủ động: mỗi host nguồn ghép với host ở "phía bên kia" danh sách"""
    n = len(hosts)
    if n < 2 or limit <= 0:
        return []
    step = max(1, math.ceil(n / limit))
    pairs, seen = [], set()
    for i in range(0, n, step):
        a = hosts[i]
        for off in range(n // 2 or 1, n // 2 + n):
            b = hosts[(i + off) % n]
            if b == a or frozenset((a, b)) in seen:
                continue
            try:
                ok = compliance.expect_check(enabled, a, b, fw)["expect"]
            except ValueError:
                ok = False
            if ok:
                pairs.append((a, b))
                seen.add(frozenset((a, b)))
                break
        if len(pairs) >= limit:
            break
    return pairs


def _intents(st, key):
    """Intent đang áp dụng trên lần chạy mạng (bản đã triển khai; chưa triển khai thì bản hiện tại)."""
    intents, _ = compliance.deployed(st, key) or store.current_intents(key)
    return [i for i in intents if i["enabled"]]


def _flap_counts(key, run_id, links, now):
    """Số lần đổi trạng thái của từng cổng switch trong cửa sổ HEALTH_FLAP_MINUTES -> ({cổng: lần} | None, phút đã theo dõi)."""
    cur = {l["iface"]: l["flaps"] for l in links if l.get("iface") and isinstance(l.get("flaps"), int)}
    if not cur:
        return None, 0.0
    window = config.HEALTH_FLAP_MINUTES * 60
    with _flap_lock:
        h = _flaps.get((key, run_id))
        if h is None:
            _flaps.clear()
            h = _flaps[(key, run_id)] = {"prev": {}, "events": deque(), "since": now}
        for iface, n in cur.items():
            p = h["prev"].get(iface)
            if p is not None and n > p:
                h["events"].append((now, iface, n - p))
        h["prev"] = cur
        while h["events"] and h["events"][0][0] < now - window:
            h["events"].popleft()
        per = {}
        for _, iface, n in h["events"]:
            per[iface] = per.get(iface, 0) + n
        return per, min(window, now - h["since"]) / 60


def _passive(state, key, run_id):
    """Các tiêu chí đọc từ trạng thái mạng: thiết bị, liên kết, băng thông, lỗi / rớt gói, liên kết chập chờn."""
    nodes = [n for n in state.get("nodes", []) if n["type"] != "controller"]
    links = [l for l in state.get("links", []) if l.get("kind") != "control"]
    out = {}

    down = [l for l in links if l.get("up") is False]
    if links:
        out["links"] = (round(100 * (len(links) - len(down)) / len(links), 1),
                        f"{len(links) - len(down)}/{len(links)} liên kết đang lên"
                        + (": mất " + ", ".join(f"{l['source']}–{l['target']}" for l in down[:4])
                           + (" …" if len(down) > 4 else "") if down else ""))
    else:
        out["links"] = (None, "Mạng không có liên kết dữ liệu")

    has_link, has_up = set(), set()
    for l in links:
        for n in (l["source"], l["target"]):
            has_link.add(n)
            if l.get("up") is not False:
                has_up.add(n)
    dead = [n["id"] for n in nodes if n["id"] in has_link and n["id"] not in has_up]
    if nodes:
        out["devices"] = (round(100 * (len(nodes) - len(dead)) / len(nodes), 1),
                          f"{len(nodes) - len(dead)}/{len(nodes)} thiết bị hoạt động"
                          + (": mất " + ", ".join(sorted(dead, key=natural_key)[:5]) + (" …" if len(dead) > 5 else "")
                             if dead else ""))
    else:
        out["devices"] = (None, "Mạng không có thiết bị")

    table = []
    for l in links:
        cap = l.get("capacity") or config.HEALTH_LINK_MBPS
        busy = max(l.get("rx_mbps") or 0, l.get("tx_mbps") or 0) if "rx_mbps" in l else (l.get("mbps") or 0)
        table.append({"source": l["source"], "target": l["target"], "iface": l.get("iface"), "up": l.get("up") is not False,
                      "mbps": round(busy, 3), "capacity": cap, "util": round(100 * busy / cap, 1) if cap else None})
    measured = [t for t in table if t["up"] and t["util"] is not None]
    if measured:
        top = max(measured, key=lambda t: t["util"])
        out["utilization"] = (top["util"], f"Bận nhất {top['source']}–{top['target']}: {top['mbps']:g} / "
                                           f"{top['capacity']:g} Mbps")
    else:
        out["utilization"] = (None, "Chưa đọc được lưu lượng")

    cur = {l["iface"]: (l["pkts"], l["errs"], l["drops"]) for l in links if l.get("iface") and "pkts" in l}
    if cur:
        prev = _prev_counters.get((key, run_id), {})
        dp = de = dd = 0
        per, pkts = {}, {}
        for iface, (p, e, d) in cur.items():
            p0, e0, d0 = prev.get(iface, (0, 0, 0))
            if p < p0 or e < e0 or d < d0:
                p0 = e0 = d0 = 0
            dp, de, dd = dp + p - p0, de + e - e0, dd + d - d0
            per[iface] = (e - e0) + (d - d0)
            pkts[iface] = p - p0
        _prev_counters.clear()
        _prev_counters[(key, run_id)] = cur
        for t in table:
            t["errors"] = per.get(t["iface"])
            t["packets"] = pkts.get(t["iface"])
        rate = round(100 * (de + dd) / dp, 3) if dp else 0.0
        out["port_errors"] = (rate, f"{de} gói lỗi, {dd} gói bị rớt / {dp} gói qua {len(cur)} cổng"
                                    + (" (từ lần đo trước)" if prev else " (từ lúc chạy mạng)"))
    else:
        out["port_errors"] = (None, "netlab-agent chưa gửi bộ đếm gói: khởi động lại netlab-agent để chạy code mới")

    flaps, watched = _flap_counts(key, run_id, links, time.time())
    if flaps is None:
        out["flaps"] = (None, f"netlab-agent chưa gửi bộ đếm đổi trạng thái cổng: {RESTART}")
    else:
        for t in table:
            if t["iface"]:
                t["flaps"] = flaps.get(t["iface"], 0)
        total = sum(flaps.values())
        worst = sorted((t for t in table if t.get("flaps")), key=lambda t: -t["flaps"])
        out["flaps"] = (total, f"{total} lần đổi trạng thái trong {max(1, round(watched))} phút gần nhất"
                               + (": " + ", ".join(f"{t['source']}–{t['target']} {t['flaps']} lần" for t in worst[:4])
                                  + (" …" if len(worst) > 4 else "") if worst else ""))
    table.sort(key=lambda t: (-(t["util"] or 0), -(t.get("errors") or 0)))
    return out, table


def _active(st, key, state, smap=None, flows=False):
    """Đo chủ động: -> ({key: (giá trị, chi tiết)}, các cặp đã đo, ms, phản hồi health_probe của netlab-agent); flows: thử cả luồng nghiệp vụ."""
    if "health_probe" not in st.get("ops", []):
        why = f"netlab-agent đang chạy code cũ (chưa có lệnh health_probe): {RESTART}"
        return {k: (None, why) for k in PROBE_KEYS}, [], None, {}
    topo = topo_from_live(state)
    hosts = sorted((h for h, v in topo["hosts"].items() if v.get("ip") and not v.get("dot1x")), key=natural_key)
    enabled = _intents(st, key)
    fw = firewall.zoning(topo)
    pairs = None
    if ai.on("GS02"):
        pairs, _ = adaptive.pick_pairs(hosts, enabled, config.HEALTH_MAX_PAIRS, state, partial(compliance.expect_check, fw=fw))
    if not pairs:
        pairs = pick_pairs(hosts, enabled, config.HEALTH_MAX_PAIRS, fw)
    if not pairs:
        why = "Chưa có cặp host nào đáng ra phải liên lạc được (cần ít nhất 2 host cùng phân đoạn)"
        resp = monitoring.health_probe([], config.HEALTH_PROBES, flows=flows)
        return {k: (None, why) for k in PROBE_KEYS}, [], None, resp
    if smap:
        pairs = _cover_sites(pairs, hosts, enabled, smap, fw)
    resp = monitoring.health_probe(pairs, config.HEALTH_PROBES, flows=flows)
    res = resp.get("results", [])
    for r in res:
        r["mos"] = mos_of(r.get("latency"), r.get("jitter"), r.get("loss")) if r.get("received") else None
    return _probe_values(res), res, resp.get("duration_ms"), resp


def _expect(enabled, a, b, fw=None):
    """Hai máy có được phép thông nhau theo intent không"""
    try:
        return compliance.expect_check(enabled, a, b, fw)["expect"]
    except ValueError:
        return False


def _cover_sites(pairs, hosts, enabled, smap, fw=None):
    """Mỗi chi nhánh có host thì có ít nhất một cặp đo xuất phát từ chi nhánh đó (điểm sức khỏe theo chi nhánh)"""
    covered = {smap.get(a) for a, _ in pairs}
    out = list(pairs)
    seen = {frozenset(p) for p in pairs}
    for code in sorted({smap.get(h) for h in hosts} - covered - {None}, key=site_store.code_key):
        mine = [h for h in hosts if smap.get(h) == code]
        pick = next(((a, b) for a in mine for b in hosts
                     if smap.get(b) not in (code, None) and frozenset((a, b)) not in seen and _expect(enabled, a, b, fw)), None)
        if pick:
            out.append(pick)
            seen.add(frozenset(pick))
    return out


def _probe_values(res):
    """Tiêu chí chủ động từ kết quả ping các cặp host: {key: (giá trị, chi tiết)}."""
    if not res:
        why = "Chưa có cặp đo nào"
        return {k: (None, why) for k in PROBE_KEYS}
    ok = [r for r in res if r["received"] > 0]
    na = {}
    na["reachability"] = (round(100 * len(ok) / len(res), 1) if res else None,
                          f"{len(ok)}/{len(res)} cặp host thông"
                          + (": không thông " + ", ".join(f"{r['src']}→{r['dst']}" for r in res if not r["received"])[:120]
                             if len(ok) < len(res) else ""))
    lat = [r["latency"] for r in ok if r["latency"] is not None]
    jit = [r["jitter"] for r in ok if r["jitter"] is not None]
    if lat:
        worst = max(ok, key=lambda r: r["latency"] or 0)
        na["latency"] = (round(sum(lat) / len(lat), 3),
                         f"Trung bình {len(lat)} cặp; cao nhất {worst['src']}→{worst['dst']} {worst['latency']:g} ms")
        na["jitter"] = (round(sum(jit) / len(jit), 3) if jit else None, f"Trung bình {len(jit)} cặp; cao nhất "
                        f"{max(jit):g} ms" if jit else "Không đọc được mdev")
    else:
        na["latency"] = na["jitter"] = (None, "Không cặp nào thông nên không đo được")
    na["loss"] = (round(sum(r["loss"] for r in res) / len(res), 2) if res else None,
                  f"{sum(r['sent'] - r['received'] for r in res)}/{sum(r['sent'] for r in res)} gói mất "
                  f"({config.HEALTH_PROBES} gói mỗi cặp)")
    scored = [(mos_of(r["latency"], r["jitter"], r["loss"]), r) for r in ok if r["latency"] is not None]
    if scored:
        low, r = min(scored, key=lambda x: x[0])
        avg = sum(m for m, _ in scored) / len(scored)
        na["mos"] = (low, f"Thấp nhất {r['src']}→{r['dst']} {low:g} (trễ {r['latency']:g} ms, jitter {r['jitter'] or 0:g} ms, "
                          f"mất {r['loss']:g} %); trung bình {avg:.2f} trên {len(scored)} cặp")
    else:
        na["mos"] = (None, "Không cặp nào thông nên không tính được")
    return na


def _flow_expect(f, enabled, topo, fw, rules):
    """Kết quả mong đợi của một luồng nghiệp vụ -> (thông / được cấp quyền?, lý do)"""
    if f.get("kind") == "dot1x":
        trusted = f.get("role") == "trusted"
        return trusted, "máy có chứng thư phải được cấp quyền" if trusted else "máy lạ (không có chứng thư hợp lệ) phải bị chặn"
    probe = ("tcp", str(f["port"]))
    if f.get("dst") in (topo.get("hosts") or {}):
        ck = compliance.expect_check(enabled, f["src"], f["dst"], fw, probe)
        return ck["expect"], ck["reason"]
    if not fw:
        return True, "ra Internet qua đường Internet của site"
    hit = firewall.verdict({**fw, "ips": {**fw["ips"], "@internet": f["ip"]}}, f["src"], "@internet", probe, rules=rules)
    return (hit is None or hit["action"] == "accept"), (firewall.describe(hit) if hit else "ra Internet qua đường Internet của site")


def _flow_text(r):
    """Một luồng sai mong đợi, viết ngắn"""
    got = ("được cấp quyền" if r["ok"] else "bị chặn") if r.get("kind") == "dot1x" else ("thông" if r["ok"] else "không thông")
    want = ("được cấp quyền" if r["expect"] else "bị chặn") if r.get("kind") == "dot1x" else ("thông" if r["expect"] else "bị chặn")
    where = "" if r.get("kind") == "dot1x" else f" ({r['src']} → {r['ip']}:{r['port']})"
    return f"{r['label']}{where}: cần {want}, thực tế {got}"


def _flow_score(rows, empty):
    """Tỉ lệ luồng đúng mong đợi -> (giá trị, chi tiết)"""
    if not rows:
        return None, empty
    bad = [r for r in rows if not r["match"]]
    head = f"{len(rows) - len(bad)}/{len(rows)} luồng đúng mong đợi"
    return round(100 * (len(rows) - len(bad)) / len(rows), 1), head + (": " + "; ".join(_flow_text(r) for r in bad[:3]) if bad else "")


def _flows(resp, st, key, state, smap, asked=True):
    """Tiêu chí luồng nghiệp vụ -> ((giá trị, chi tiết), số đo theo site, các luồng kèm mong đợi); asked: lần đo này có thử luồng không"""
    if asked and "flows" not in resp:
        return (None, f"netlab-agent đang chạy code cũ (chưa thử luồng nghiệp vụ): {RESTART}"), {}, []
    if asked and resp["flows"] is None:
        return (None, "netlab-agent thử luồng nghiệp vụ bị lỗi, sẽ thử lại ở lần đo sau"), {}, []
    if asked:
        _flow_rows[key] = (st.get("run_id"), time.time(), resp["flows"])
    run_id, at, found = _flow_rows.get(key) or (None, None, None)
    if found is None or run_id != st.get("run_id"):
        return (None, "Chưa thử luồng nghiệp vụ trong lần chạy mạng này"), {}, []
    resp = {"flows": found}
    topo = topo_from_live(state)
    enabled = _intents(st, key)
    fw = firewall.zoning(topo)
    rules = firewall.intent_rules(fw, allow_items(enabled)) if fw else None
    rows = []
    for f in resp["flows"] or ():
        try:
            want, why = _flow_expect(f, enabled, topo, fw, rules)
        except (KeyError, ValueError) as e:
            want, why = bool(f.get("ok")), f"không tính được kết quả mong đợi: {e}"
        rows.append({**f, "expect": want, "match": bool(f.get("ok")) == want, "reason": why})
    per = {}
    for code in sorted({smap.get(r["src"]) for r in rows} - {None}, key=site_store.code_key):
        per[code] = {"flows": _flow_score([r for r in rows if smap.get(r["src"]) == code], "")}
    return _flow_score(rows, "Mạng đang chạy chưa có máy chủ ứng dụng để thử luồng nghiệp vụ"), per, rows


def _controller(st, state, smap):
    """Switch nối controller -> ((giá trị, chi tiết), {mã chi nhánh: {"controller": ...}}, [switch mất kết nối])."""
    if state.get("switch") != "onos":
        return (None, "Mạng đang chạy không dùng controller SDN (switch tự học)"), {}, []
    if "sdn_view" not in st.get("ops", []):
        return (None, f"netlab-agent đang chạy code cũ (chưa có lệnh sdn_view): {RESTART}"), {}, []
    managed = [n["id"] for n in state.get("nodes", []) if n.get("sdn")]
    why, pending = None, 0
    try:
        view = agent.call_agent({"op": "sdn_view"}, timeout=30)
        avail = {d["switch"]: bool(d.get("available")) for d in view.get("devices", []) if d.get("switch")}
        pending = sum(1 for f in view.get("flows", []) if f.get("state") not in (None, "ADDED"))
    except IBNError as e:
        avail, why = {}, f"không đọc được ONOS: {e.detail}"
    names = sorted(set(managed) | set(avail), key=natural_key)
    if not names:
        return (None, "Không có switch nào do controller điều khiển"), {}, []
    down = [n for n in names if not avail.get(n)]

    def rate(ids):
        """(% switch nối controller, chi tiết) của các switch ids."""
        lost = [n for n in ids if n in down]
        text = (f"{len(ids) - len(lost)}/{len(ids)} switch nối ONOS"
                + (": mất kết nối " + ", ".join(lost[:5]) + (" …" if len(lost) > 5 else "") if lost else ""))
        return round(100 * (len(ids) - len(lost)) / len(ids), 1), text

    value, text = rate(names)
    text += (f"; {pending} flow chưa cài xong" if pending else "") + (f" ({why})" if why else "")
    sites = {}
    for code in {smap.get(n) for n in names} - {None}:
        sites[code] = {"controller": rate([n for n in names if smap.get(n) == code])}
    return (value, text), sites, down


def _sla_value(rows):
    """(% đường WAN đạt SLA, chi tiết) của các đường đang dùng đã đo: rows = [(intent, đường)]."""
    if not rows:
        return None, "Chưa có intent SD-WAN đang áp dụng nào được đo SLA"
    bad = [(i, p) for i, p in rows if not (p["sla"].get("up") and p["sla"].get("ok"))]
    text = f"{len(rows) - len(bad)}/{len(rows)} đường đạt SLA"
    if bad:
        text += ": " + "; ".join(
            f"{sdwan_rules.app_label(i['params'].get('app')) or 'SD-WAN'} {p.get('label') or p.get('site')} đi "
            f"{p.get('wan_label') or p.get('wan')} ({p['sla'].get('why') or 'mất kết nối'})"
            for i, p in bad[:3]) + (" …" if len(bad) > 3 else "")
    return round(100 * (len(rows) - len(bad)) / len(rows), 1), text


def _branch_ends(path, hub):
    """Chi nhánh ở hai đầu một đường SD-WAN, bỏ trụ sở (hub)."""
    return {path.get("a"), path.get("b")} - {hub, None}


def _wan_sla(key, state):
    """Đường WAN đạt SLA, đọc như trang Intent -> ((giá trị, chi tiết), {mã chi nhánh: {"wan_sla": ...}})."""
    from .reporting import state_view
    try:
        view = state_view()
    except Exception as e:
        return (None, f"Không đọc được trạng thái intent: {e}"), {}
    if not view.get("is_running") or view.get("network_key") != key:
        return (None, "Trạng thái intent chưa gắn với lần chạy mạng này"), {}
    rows = [(i, p) for i in view.get("intents") or [] if i.get("type") == "sdwan" and i.get("status") == "applied"
            for p in i.get("paths") or [] if (p.get("sla") or {}).get("measured")]
    hub = next((n.get("site") for n in state.get("nodes", []) if n.get("type") == "router" and n.get("hub")), None)
    sites = {}
    for code in {c for _, p in rows for c in _branch_ends(p, hub)}:
        sites[code] = {"wan_sla": _sla_value([(i, p) for i, p in rows if code in _branch_ends(p, hub)])}
    return _sla_value(rows), sites


def _stp_rate(names, bad):
    """(% switch STP ổn định, phần đầu chi tiết) của các switch names; bad: {switch: lý do}."""
    lost = [n for n in names if n in bad]
    text = f"{len(names) - len(lost)}/{len(names)} switch STP ổn định"
    if lost:
        text += ": " + "; ".join(f"{n} {bad[n]}" for n in lost[:4]) + (" …" if len(lost) > 4 else "")
    return round(100 * (len(names) - len(lost)) / len(names), 1), text


def _islands(names, links):
    """{switch: switch đại diện}: các switch nối với nhau bằng liên kết switch–switch (kể cả đang đứt) chung một vùng lớp 2."""
    adj = {n: set() for n in names}
    for l in links:
        adj[l["source"]].add(l["target"])
        adj[l["target"]].add(l["source"])
    part = {}
    for n in names:
        if n in part:
            continue
        part[n], todo = n, [n]
        while todo:
            for m in adj[todo.pop()]:
                if m not in part:
                    part[m] = n
                    todo.append(m)
    return part


def _stp(stp, state, smap):
    """STP ổn định -> ((giá trị, chi tiết), {mã chi nhánh: {"stp": ...}}) từ trạng thái STP netlab-agent gửi kèm health_probe."""
    if stp is None:
        return (None, f"netlab-agent không đọc được trạng thái STP (hoặc chạy code cũ): {RESTART}"), {}
    if not stp:
        return (None, "Mạng đang chạy không có switch chạy STP"), {}
    names = sorted((x["switch"] for x in stp), key=natural_key)
    by_name = {x["switch"]: x for x in stp}
    bridge_of = {x.get("bridge"): x["switch"] for x in stp if x.get("bridge")}
    bad, edge_only = {}, []
    for x in stp:
        states = list((x.get("ports") or {}).values())
        edge = x.get("edge") or {}
        if any(s in STP_WAIT for s in states):
            bad[x["switch"]] = "còn cổng đang nghe / học"
        elif states and "forwarding" not in states:
            bad[x["switch"]] = "không có cổng STP nào chuyển tiếp (bị cô lập)"
        elif not states and not edge:
            bad[x["switch"]] = "không có cổng chuyển tiếp"
        elif not states and "up" not in edge.values():
            bad[x["switch"]] = f"mọi cổng biên ({len(edge)}) đều mất kết nối"
        elif not states:
            edge_only.append(x["switch"])
    links = [l for l in state.get("links", []) if l.get("kind") != "control"
             and l["source"] in by_name and l["target"] in by_name]
    part = _islands(names, links)
    groups, site_members = {}, {}
    for n in names:
        code = smap.get(n) or ""
        groups.setdefault((code, part[n]), []).append(n)
        site_members.setdefault(code, []).append(n)
    roots, cut = {}, 0
    for (code, _), members in groups.items():
        if all(n in edge_only for n in members):
            continue
        root_ids = {by_name[n].get("root") for n in members if by_name[n].get("root")}
        blocked = sum(1 for n in members for s in (by_name[n].get("ports") or {}).values() if s in STP_CUT)
        cut += blocked
        inner = [l for l in links if l["source"] in members and l["target"] in members]
        where = code or "mạng"
        if len(root_ids) > 1:
            for n in members:
                bad.setdefault(n, f"vùng {where} có {len(root_ids)} root khác nhau")
        elif len(inner) >= len(members) and not blocked:
            for n in members:
                bad.setdefault(n, f"vùng {where} có vòng lặp nhưng không cổng nào bị chặn")
        if len(root_ids) == 1:
            rid = next(iter(root_ids))
            roots.setdefault(where, []).append(bridge_of.get(rid, rid))
    value, text = _stp_rate(names, bad)
    root_text = "; ".join(f"{where}: " + ", ".join(ids) for where, ids in roots.items())
    text += f"; {cut} cổng bị chặn để cắt vòng lặp" + (f"; root {root_text}" if roots else "")
    good_edge = [n for n in edge_only if n not in bad]
    if good_edge:
        text += f"; {len(good_edge)} switch chỉ có cổng biên, chuyển tiếp bình thường ({', '.join(sorted(good_edge, key=natural_key))})"
    sites = {code: {"stp": _stp_rate(members, bad)} for code, members in site_members.items() if code}
    return (value, text), sites


def _items(values, site=False):
    """{key: (giá trị, chi tiết)} -> danh sách tiêu chí đã chấm điểm theo thứ tự CRITERIA (site: bỏ tiêu chí toàn máy)."""
    items = []
    for c in CRITERIA:
        if site and c.get("site") is False:
            continue
        value, detail = values.get(c["key"], (None, "Chưa đo"))
        score = score_of(c, value)
        items.append({"key": c["key"], "value": value, "score": score, "status": status_of(score), "detail": detail})
    return items


def _site_values(ids, links, table, results):
    """Tiêu chí của một chi nhánh (ids: thiết bị của chi nhánh): liên kết có một đầu trong chi nhánh"""
    mine = [l for l in links if l["source"] in ids or l["target"] in ids]
    out = {}
    down = [l for l in mine if l.get("up") is False]
    out["links"] = ((round(100 * (len(mine) - len(down)) / len(mine), 1),
                     f"{len(mine) - len(down)}/{len(mine)} liên kết đang lên"
                     + (": mất " + ", ".join(f"{l['source']}–{l['target']}" for l in down[:4]) if down else ""))
                    if mine else (None, "Chi nhánh không có liên kết"))
    has, up = set(), set()
    for l in mine:
        for n in (l["source"], l["target"]):
            if n in ids:
                has.add(n)
                if l.get("up") is not False:
                    up.add(n)
    dead = sorted((n for n in ids if n in has and n not in up), key=natural_key)
    out["devices"] = (round(100 * (len(ids) - len(dead)) / len(ids), 1) if ids else None,
                      f"{len(ids) - len(dead)}/{len(ids)} thiết bị hoạt động" + (": mất " + ", ".join(dead[:5]) if dead else ""))
    rows = [t for t in table if t["source"] in ids or t["target"] in ids]
    measured = [t for t in rows if t["up"] and t["util"] is not None]
    if measured:
        top = max(measured, key=lambda t: t["util"])
        out["utilization"] = (top["util"], f"Bận nhất {top['source']}–{top['target']}: {top['mbps']:g} / {top['capacity']:g} Mbps")
    else:
        out["utilization"] = (None, "Chưa đọc được lưu lượng")
    counted = [t for t in rows if t.get("packets") is not None]
    if counted:
        dp = sum(t["packets"] for t in counted)
        de = sum(t.get("errors") or 0 for t in counted)
        out["port_errors"] = (round(100 * de / dp, 3) if dp else 0.0, f"{de} gói lỗi / rớt / {dp} gói qua {len(counted)} cổng")
    else:
        out["port_errors"] = (None, "Chưa có bộ đếm gói của các cổng trong chi nhánh")
    flapped = [t for t in rows if "flaps" in t]
    if flapped:
        worst = sorted((t for t in flapped if t["flaps"]), key=lambda t: -t["flaps"])
        out["flaps"] = (sum(t["flaps"] for t in flapped), f"{sum(t['flaps'] for t in flapped)} lần đổi trạng thái trên "
                        f"{len(flapped)} cổng" + (": " + ", ".join(f"{t['source']}–{t['target']} {t['flaps']} lần"
                                                                    for t in worst[:3]) if worst else ""))
    else:
        out["flaps"] = (None, "Chưa có bộ đếm đổi trạng thái cổng của chi nhánh")
    out.update(_probe_values([r for r in results if r["src"] in ids]))
    if not any(r["src"] in ids for r in results):
        for k in PROBE_KEYS:
            out[k] = (None, "Chưa có cặp đo xuất phát từ chi nhánh này")
    return out


def _per_site(state, smap, table, results, extra=None, fallback=None):
    """{mã chi nhánh: {score, status, criteria}} của lần đo; extra / fallback: tiêu chí tính sẵn theo chi nhánh / lý do khi thiếu"""
    nodes = [n for n in state.get("nodes", []) if n["type"] != "controller"]
    links = [l for l in state.get("links", []) if l.get("kind") != "control"]
    out = {}
    for code in sorted({v for v in smap.values() if v}, key=site_store.code_key):
        ids = {n["id"] for n in nodes if smap.get(n["id"]) == code}
        values = _site_values(ids, links, table, results)
        for k, why in (fallback or {}).items():
            values[k] = (extra or {}).get(code, {}).get(k) or (None, why)
        items = _items(values, site=True)
        total = overall(items)
        out[code] = {"score": total, "status": status_of(total), "criteria": items}
    return out


def _flows_due(key, run_id, force=False):
    """Lần đo này có thử lại luồng nghiệp vụ không: bấm Đo ngay, chưa thử trong lần chạy mạng này, hoặc đã quá HEALTH_FLOW_INTERVAL giây"""
    old = _flow_rows.get(key)
    return force or not old or old[0] != run_id or time.time() - old[1] >= config.HEALTH_FLOW_INTERVAL


def measure(force_flows=False):
    """Đo và chấm điểm mạng đang chạy ngay bây giờ (không lưu); force_flows: thử luồng nghiệp vụ ngay."""
    st, key, why = running_network()
    if why:
        raise IBNError(400, why)
    state = read_live_state()
    if not state or not state.get("running"):
        raise IBNError(400, "Chưa đọc được trạng thái mạng đang chạy (runner.py chưa ghi /tmp/mininet_live.json).")
    run_id = st.get("run_id")
    values, links = _passive(state, key, run_id)
    try:
        smap = site_store.assign([n for n in state.get("nodes", []) if n["type"] != "controller"],
                                 [l for l in state.get("links", []) if l.get("kind") != "control"])
    except Exception as e:
        print(f"[health] chi nhánh: {e}", flush=True)
        smap = {}
    error = None
    ask = _flows_due(key, run_id, force_flows)
    try:
        act, pairs, probe_ms, resp = _active(st, key, state, smap, flows=ask)
    except IBNError as e:
        error = e.detail
        act, pairs, probe_ms, resp = {k: (None, f"Đo chủ động lỗi: {e.detail}") for k in PROBE_KEYS}, [], None, {}
    values.update(act)
    system = resp.get("system")
    ctrl, ctrl_sites, lost = _controller(st, state, smap)
    values["controller"] = ctrl
    if error:
        stp, stp_sites = (None, f"Đo chủ động lỗi: {error}"), {}
    else:
        stp, stp_sites = _stp(resp.get("stp") if "stp" in resp else None, state, smap)
    values["stp"] = stp
    sla, sla_sites = _wan_sla(key, state)
    values["wan_sla"] = sla
    if error:
        flow, flow_sites, flow_rows = (None, f"Đo chủ động lỗi: {error}"), {}, []
    else:
        flow, flow_sites, flow_rows = _flows(resp, st, key, state, smap, asked=ask)
    values["flows"] = flow
    items = _items(values)
    total = overall(items)
    _last_error[key] = error
    extra = {}
    for part in (ctrl_sites, stp_sites, sla_sites, flow_sites):
        for code, vals in part.items():
            extra.setdefault(code, {}).update(vals)
    fallback = {
        "controller": ctrl[1] if ctrl[0] is None else "Chi nhánh không có switch do controller điều khiển",
        "stp": stp[1] if stp[0] is None else "Chi nhánh không có switch chạy STP",
        "wan_sla": sla[1] if sla[0] is None else "Chi nhánh không có đường SD-WAN đang dùng được đo SLA",
        "flows": flow[1] if flow[0] is None else "Chi nhánh không có luồng nghiệp vụ được thử",
    }
    try:
        per_site = _per_site(state, smap, links, pairs, extra, fallback) if smap else {}
    except Exception as e:
        print(f"[health] điểm theo chi nhánh: {e}", flush=True)
        per_site = {}
    return {
        "time": time.time(),
        "network_key": key,
        "network_label": network_label(key),
        "run_id": run_id,
        "mode": state.get("switch"),
        "score": total,
        "status": status_of(total),
        "criteria": items,
        "pairs": pairs,
        "links": links[:12],
        "probe_ms": probe_ms,
        "error": error,
        "sites": per_site,
        "system": system,
        "controller": {"measured": ctrl[0] is not None, "down": lost},
        "flows": {"total": len(flow_rows), "bad": [{k: r.get(k) for k in ("kind", "src", "dst", "ip", "port", "site", "segment",
                                                                          "label", "ok", "error", "expect", "reason")}
                                                   for r in flow_rows if not r["match"]][:20]},
    }


def _learn(sample):
    """GS01 + GS02 sau mỗi lần đo: chấm bất thường so với mức bình thường đã học"""
    try:
        sample["anomaly"] = anomaly.update(sample, {c["key"]: c["label"] for c in CRITERIA})
        sample["adaptive"] = adaptive.observe(sample, sample["anomaly"])
    except Exception as e:
        print(f"[ai] GS01/GS02: {e}", flush=True)


def _save(sample):
    """Lưu một mẫu sức khỏe vào cơ sở dữ liệu"""
    metrics = {i["key"]: [i["value"], i["score"]] for i in sample["criteria"]}
    store_health.add(sample["network_key"], sample["run_id"], sample["time"], sample["score"], metrics, sample)


def measure_now(user):
    """Nút "Đo ngay": đo, lưu vào lịch sử, ghi nhật ký."""
    try:
        sample = measure(force_flows=True)
    except IBNError as e:
        audit(user, "network", ACTION, f"lỗi: {e.detail}", result="error")
        raise
    _learn(sample)
    _save(sample)
    s = sample["score"]
    audit(user, "network", ACTION, f"[{sample['network_label']}] điểm {s:g}/100" if s is not None else
          f"[{sample['network_label']}] chưa chấm được điểm")
    return sample


def cycle():
    """Một vòng tự động (luồng nền)."""
    if not LOCK.acquire(blocking=False):
        return {"done": False, "reason": "Đang triển khai intent"}
    LOCK.release()
    try:
        sample = measure()
    except IBNError as e:
        return {"done": False, "reason": e.detail}
    _learn(sample)
    _save(sample)
    return {"done": True, "score": sample["score"], "anomalies": len((sample.get("anomaly") or {}).get("flags", []))}


def start_loop():
    """Chạy vòng đo sức khỏe trong luồng nền (backend gọi một lần khi khởi động)."""
    if config.HEALTH_INTERVAL <= 0:
        return None
    stop = threading.Event()

    def run():
        """Vòng đo sức khỏe định kỳ (nhanh hơn khi đang tăng tần suất)"""
        while not stop.wait(adaptive.interval(config.HEALTH_INTERVAL)):
            try:
                cycle()
            except Exception as e:
                print(f"[health] lỗi: {e}")

    threading.Thread(target=run, name="health", daemon=True).start()
    return stop


def view(minutes=60):
    """Dữ liệu trang Sức khỏe mạng: định nghĩa tiêu chí, lần đo gần nhất của lần chạy mạng hiện tại"""
    minutes = max(5, min(int(minutes), int(config.HEALTH_KEEP_HOURS * 60)))
    base = {"criteria": CRITERIA, "interval": config.HEALTH_INTERVAL, "probes": config.HEALTH_PROBES,
            "link_mbps": config.HEALTH_LINK_MBPS, "minutes": minutes}
    st, key, why = running_network()
    if why:
        return {**base, "running": False, "reason": why}
    now = time.time()
    ai_view = {}
    try:
        from . import forecast, unmanaged
        ai_view = {"bands": anomaly.bands(key) if ai.on("GS01") else {}, "adaptive": adaptive.status(now),
                   "forecast": forecast.view(key) if ai.on("GS03") else None,
                   "unmanaged": unmanaged.view(key) if ai.on("GS04") else None}
    except Exception as e:
        print(f"[ai] trang sức khỏe: {e}", flush=True)
    return {**base, "running": True, "network_key": key, "network_label": network_label(key), "now": now,
            "current": store_health.latest(key, st.get("run_id")),
            "history": store_health.series(key, now - minutes * 60, now), "ai": ai_view}


def summary():
    """Điểm gần nhất của mạng đang chạy cho trang Tổng quan (gọn, hỏi thường xuyên được)."""
    st, key, why = running_network()
    if why:
        return {"running": False}
    cur = store_health.latest(key, st.get("run_id"))
    if not cur:
        return {"running": True, "score": None}
    bad = [i for i in cur["criteria"] if i["status"] in ("bad", "warn")]
    bad.sort(key=lambda i: i["score"])
    flags = (cur.get("anomaly") or {}).get("flags", [])
    return {"running": True, "score": cur["score"], "status": cur["status"], "time": cur["time"],
            "issues": [{"key": i["key"], "label": _BY_KEY[i["key"]]["label"], "status": i["status"]} for i in bad[:3]],
            "anomalies": [{"label": f["label"], "z": f["z"]} for f in flags[:3]]}
