import copy
import re
import statistics

from ...adapters import firewall
from ...adapters.ovs import UPLINK_MBPS
from ...assurance.compliance import expect_check
from ...intent import TYPE_LABELS, natural_key, summarize
from ..ingestion import goals
from ..ingestion.parser import plain
from ..translation import critical, fixed, sdwan
from ..translation.normalize import normalize
from ..translation.policy import allow_items, segment_of, side_by_side, translate
from ..translation.validation import check

KEEP = ("it", "mgmt", "server", "dr", "voice", "cctv", "print", "dmz")
LOCKED = ("server", "dmz", "mgmt")
FIRST_PORTS = tuple(dict.fromkeys((proto, (spec or "").split("-")[0] or None) for ports in firewall.SERVICES.values() for proto, spec in ports))
PROBES = FIRST_PORTS + (("tcp", "22"), ("tcp", "3389"))
HELPERS = ("it", "mgmt", "dr")
SERVER_WORDS = {"voip": "tong dai", "video": "hop video", "erp": "erp", "backup": "sao luu"}
LIVE_APPS = ("voip", "video", "erp")
CAP_SHARE = 0.2
MAX_OPTIONS = 3
MAX_OUTAGES = 4
MAX_SPLIT = 8


def _on(intents):
    """Các intent đang bật"""
    return [i for i in intents if i.get("enabled", True)]


def _after(intents, items):
    """Các intent đang bật cộng các intent sắp thêm (số hiệu âm)"""
    return _on(intents) + [{"id": -k, "type": i["type"], "params": i["params"], "enabled": True} for k, i in enumerate(items, 1)]


def _names(items, limit=6):
    """Danh sách máy theo thứ tự tự nhiên, dài thì rút gọn"""
    items = sorted(items, key=natural_key)
    return ", ".join(items[:limit]) + (f" và {len(items) - limit} máy khác" if len(items) > limit else "")


def _zones(fw):
    """{máy: (mã chi nhánh, vùng)} của các máy có tường lửa vùng"""
    out = {}
    for code, site in fw["walls"]:
        for h, ip in fw["ips"].items():
            if fw["homes"].get(h) == code and firewall.is_host_ref(h):
                out[h] = (code, firewall.zone_of(site, ip))
    return out


def _allow(src, dst):
    """Intent tường lửa: chặn src mở kết nối vào dst"""
    return {"type": "allow", "params": {"src": src, "dst": dst, "site": None, "service": None, "only": False, "deny": True}}


def _kinds(enabled, fw, zones):
    """{máy: nhóm máy cư xử như nhau}: cùng chi nhánh, vùng và VLAN / LAN của intent; máy được intent hay chính sách gọi tên riêng thì đứng một mình"""
    named = {i["params"].get(k) for i in enabled if i["type"] in ("block", "acl", "allow") for k in ("src", "dst")}
    trust = {n.split("/")[0] for ns in (fw.get("trust") or {}).values() for n in ns if n.endswith("/32")}
    return {h: h if h in named or fw["ips"][h] in trust or z[1] in firewall.REMOTE else (*z, segment_of(enabled, h)[0]) for h, z in zones.items()}


def _reach(enabled, fw, zones, sources, targets, probes=PROBES):
    """{máy nguồn: các máy đích còn mở được ít nhất một loại kết nối}, tính bằng đúng bộ dự đoán của bước kiểm chứng intent"""
    kinds, seen, out = _kinds(enabled, fw, zones), {}, {}
    for a in sources:
        for b in targets:
            pair = kinds[a], kinds[b]
            if pair not in seen:
                seen[pair] = any(expect_check(enabled, a, b, fw, p)["expect"] for p in probes)
            if a != b and seen[pair]:
                out.setdefault(a, set()).add(b)
    return out


def _services(enabled, fw, a, b):
    """Tên các dịch vụ máy a mở được tới máy b"""
    out = []
    for name, ports in firewall.SERVICES.items():
        if name != "smtp" and all(expect_check(enabled, a, b, fw, (proto, (spec or "").split("-")[0] or None))["expect"] for proto, spec in ports):
            out.append(firewall.SERVICE_LABELS[name])
    return "mọi dịch vụ" if len(out) == len(firewall.SERVICES) - 1 else ", ".join(out)


def _grouped(hosts, zones):
    """Các máy gom theo vùng: "Kinh doanh (h31, h32), LAN nội bộ (h1)" """
    by = {}
    for h in sorted(hosts, key=natural_key):
        by.setdefault(zones[h][1], []).append(h)
    return "; ".join(f"{goals.ZONE_LABELS.get(z, firewall.zone_label(z))} ({_names(hs)})" for z, hs in by.items())


def _stay_text(after, enabled, fw, zones, items):
    """Những gì một phương án bảo vệ còn để lại: vùng vẫn vào được, máy lọt vì intent cho phép khác, máy chung VLAN / LAN"""
    shut = {(i["params"]["src"], i["params"]["dst"]) for i in items}
    kept, leaks = {}, {}
    for h, reached in after.items():
        for b in reached:
            if (zones[h][1], zones[b][1]) in shut:
                hit = next((v for v in (firewall.verdict(fw, h, b, p, firewall.intent_rules(fw, allow_items(enabled))) for p in PROBES)
                            if v and v["action"] == "accept" and v.get("intent")), None)
                if hit and hit["intent"] > 0:
                    leaks.setdefault(hit["intent"], set()).add(h)
            else:
                kept.setdefault(zones[h][1], set()).add(h)
    out = [f"Vẫn vào được: {', '.join(f'{goals.ZONE_LABELS.get(z, z)} ({len(hs)} máy)' for z, hs in kept.items())}."] if kept else ["Không còn vùng nào khác vào được."]
    out += [f"{_names(hs)} vẫn vào được vì intent cho phép #{iid} đứng trước luật chặn; muốn chặn hẳn thì gỡ intent đó." for iid, hs in sorted(leaks.items())]
    near = {(name, *a, "|", *b): (name, a, b) for i in allow_items([{"id": 0, "enabled": True, **x} for x in items]) for name, a, b in side_by_side(i, fw, enabled)}
    return out + [f"{_names(a)} và {_names(b)} đang chung {name} nên vẫn liên lạc thẳng, tường lửa không chặn được." for name, a, b in near.values()]


def _lost_services(before, enabled, fw, zones, lost, targets):
    """Dịch vụ các vùng hỗ trợ (máy chủ, quản trị, DR...) không còn mở được tới phòng ban được bảo vệ"""
    out = []
    for z in KEEP:
        hs = sorted((h for h in lost if zones[h][1] == z), key=natural_key)
        if hs:
            what = list(dict.fromkeys(x for h in hs for b in sorted(before[h] & targets, key=natural_key)[:1] for x in _services(enabled, fw, h, b).split(", ") if x))
            out.append(f"{goals.ZONE_LABELS.get(z, z)}: {', '.join(what)}")
    return out


def _protect(goal, intents, topo):
    """Bảo vệ phòng ban: xem ai còn mở được kết nối tới, đưa các cách chặn, rồi mô phỏng lại từng cách để ghi đúng phần được và phần còn hở"""
    fw = firewall.zoning(topo)
    zones = _zones(fw) if fw else {}
    want, sites = list(goal["zones"]), goal.get("sites")
    shared = [z for z in want if z in goals.SHARED]
    if shared and not goal.get("against"):
        if len(want) == len(shared):
            return _shared(shared, intents, fw, zones)
        want = [z for z in want if z not in shared]
    label = goals.zone_names(want)
    present = {z: sorted({c for c, v in zones.values() if v == z}, key=natural_key) for z in want}
    lack = [z for z in want if not present[z] or sites and not set(present[z]) & set(sites)]
    if lack:
        where = "; ".join(f"{goals.zone_name(z)} có ở {', '.join(present[z])}" for z in lack if present[z])
        return {"error": f"{', '.join(sites or ['Mạng'])} không có {goals.zone_names(lack)}" + (f" ({where})." if where else ".")}
    on = _on(intents)
    targets = [h for h, (_, z) in zones.items() if z in want]
    reach = _reach(on, fw, zones, list(zones), targets)
    before = {h: {b for b in bs if zones[b][1] != zones[h][1]} for h, bs in reach.items()}
    before = {h: bs for h, bs in before.items() if bs}
    pairs = {}
    for h in sorted(before, key=natural_key):
        for z in dict.fromkeys(zones[b][1] for b in sorted(before[h], key=natural_key)):
            pairs.setdefault((zones[h][1], z))
    others = [(a, b) for a, b in pairs if a not in KEEP]
    foe = [z for z in goal.get("against") or () if z not in want]
    plans = []
    if foe:
        named = [p for p in pairs if p[0] in foe]
        if not named:
            return {"met": f"{goals.zone_names(foe)} hiện không mở được kết nối nào tới {len(targets)} máy {label}."}
        plans.append((f"Chặn {goals.zone_names(foe)}", named, f"Chỉ chặn đúng nhóm câu nhắc tới, các nhóm khác vẫn vào {label} như cũ."))
    if not foe and not others:
        left = list(dict.fromkeys(a for a, _ in pairs))
        by = [f"#{i['id']}" for i in on if i["type"] == "allow" and (i["params"].get("deny") or i["params"].get("only")) and i["params"].get("dst") in want]
        return {"met": f"Không phòng ban nào khác mở được kết nối tới {len(targets)} máy {label}" + (f"; chỉ còn {goals.zone_names(left)} vào được để hỗ trợ và phục vụ" if left else "")
                       + (f" (nhờ intent {', '.join(by)})." if by else " (chính sách sẵn có của tường lửa).")}
    if not set(want) & set(goals.SHARED):
        plans += _dept_plans(others, list(pairs), want, label, foe)
    out = [o for o in (_protect_option(p, on, fw, zones, before, targets, label) for p in plans) if o]
    where = {zones[h][0] for h in targets}
    note = f"Câu chỉ nêu {', '.join(sites)}, nhưng intent chặn nhận một nơi cho cả hai phía nên phương án áp cho {label} ở mọi nơi." if sites and where - set(sites) else None
    if shared and not foe:
        note = " ".join(x for x in (note, f"{goals.zone_names(shared)} là vùng dùng chung nên để riêng, hãy hỏi thêm một câu cho vùng đó.") if x)
    return {"options": out, "note": note}


def _dept_plans(others, every, want, label, foe):
    """Các cách chặn cho phòng ban, từ nhẹ tới kín nhất: [(tên, các cặp vùng cần chặn, lý do)]"""
    out, rest = [], [p for p in others if p[0] != "exec"]
    stay = goals.zone_names([z for z in ("it", "mgmt", "server") if z not in want])
    if rest and len(rest) < len(others) and not foe:
        out.append((f"Chặn {goals.zone_names(dict.fromkeys(a for a, _ in rest))}; Ban giám đốc vẫn vào được", rest, f"Chặn các phòng khác vào {label}. Giữ nguyên Ban giám đốc, {stay}."))
    if others:
        out.append((f"Chặn mọi phòng ban khác: {goals.zone_names(dict.fromkeys(a for a, _ in others))}", others,
                    f"Các phòng này hiện mở được kết nối tới {label}. Giữ nguyên {stay}."))
    tight = [p for p in every if p[0] != "it" and p[0] not in LOCKED]
    if len(tight) > len(others) and "it" not in want:
        out.append(("Kín nhất: chỉ còn phòng IT và các vùng cố định vào được", tight, f"Chặn cả {goals.zone_names(dict.fromkeys(p[0] for p in tight if p not in others))}. "
                    f"Quyền của phòng IT, {goals.zone_names([z for z in LOCKED if any(p[0] == z for p in every)])} giữ nguyên: vùng cố định do sơ đồ mạng quản lý, IBN không chặn."))
    return out


def _protect_option(plan, on, fw, zones, before, targets, label):
    """Một cách chặn đã mô phỏng: ai mất đường vào, ai vẫn vào được, chỗ nào còn hở; None nếu không máy nào bị chặn thêm"""
    title, pairs, why = plan
    items = [_allow(a, b) for a, b in pairs]
    now = _after(on, items)
    got = _reach(now, fw, zones, list(before), targets)
    after = {h: got.get(h, set()) & before[h] for h in before if got.get(h, set()) & before[h]}
    gone = {h: before[h] - after.get(h, set()) for h in before if before[h] - after.get(h, set())}
    if not gone:
        return None
    kept = {b for bs in gone.values() for b in bs}
    notes = _stay_text(after, now, fw, zones, items)
    lost = _lost_services(before, on, fw, zones, gone, kept)
    notes += [f"Mất thêm, vì chặn cả vùng hỗ trợ: {'; '.join(lost)}."] if lost else []
    notes.append(f"Chiều ngược lại không đổi: {label} vẫn tự mở kết nối ra ngoài như trước.")
    return {"title": title, "why": why, "items": items, "hosts": sorted({*gone, *kept}, key=natural_key), "notes": notes,
            "affected": f"{len(gone)} máy không còn mở được kết nối (gồm cả gọi thoại, họp video trực tiếp) tới {label}: {_grouped(gone, zones)}; {len(kept)} máy được che"}


def _shared(want, intents, fw, zones):
    """Vùng dùng chung (Server Farm, DMZ, máy in...): không tự chặn hàng loạt, nêu ai đang vào được bằng dịch vụ gì và đưa nút chặn từng nhóm"""
    on, z = _on(intents), want[0]
    name = goals.zone_name(z)
    targets = [h for h, (_, v) in zones.items() if v == z]
    if not targets:
        return {"error": f"Mạng không có {name}."}
    before = {h: {b for b in bs if zones[b][1] != zones[h][1]} for h, bs in _reach(on, fw, zones, list(zones), targets).items()}
    by = {}
    for h in sorted((h for h in before if before[h]), key=natural_key):
        by.setdefault(zones[h][1], []).append(h)
    if not by:
        return {"met": f"Không vùng nào khác mở được kết nối tới {len(targets)} máy {name} (chính sách sẵn có của tường lửa)."}
    if not set(by) - set(HELPERS):
        return {"met": f"Không phòng ban nào mở được kết nối tới {len(targets)} máy {name}; chỉ còn {goals.zone_names(list(by))} vào được để quản trị."}
    same = {}
    for s, hs in by.items():
        same.setdefault(_services(on, fw, hs[0], sorted(before[hs[0]], key=natural_key)[0]) or "vài cổng riêng", []).append(f"{goals.ZONE_LABELS.get(s, s)} ({len(hs)} máy)")
    rows = [f"{', '.join(who)} dùng {what}" for what, who in same.items()]
    more = f" Mỗi lần một vùng: còn {goals.zone_names(want[1:])} thì hỏi câu khác." if len(want) > 1 else ""
    web = " Internet chỉ vào được web, mail công khai qua địa chỉ ảo." if z == "dmz" else ""
    return {"pick": f"{name} là vùng dùng chung, chặn nhầm thì các phòng mất dịch vụ, nên hệ thống không tự đề xuất chặn hàng loạt. Đang vào được {name}: {'; '.join(rows)}.{web} "
                    f"Nhóm nào không cần dùng {name} thì bấm để xem trước lệnh chặn.{more}",
            "choices": [(f"Chặn {goals.ZONE_LABELS.get(s, s)}", "allow", _allow(s, z)["params"]) for s in by if s not in HELPERS + LOCKED]}


def _ends(link):
    """Tên tuyến -> (chi nhánh, chi nhánh kia); chi nhánh kia là None khi tuyến tới trụ sở"""
    a, _, b = link.partition(sdwan.LINK_SEP)
    return a, b or None


def _links(goal, model):
    """Các tuyến trong phạm vi mục tiêu: chi nhánh tới trụ sở, hoặc giữa hai chi nhánh"""
    if goal.get("peer"):
        a, b = goal["sites"][0], goal["peer"]
        return [sdwan.link_id(a, b, model["hub"])] if a != b and {a, b} <= set(model["sites"]) else []
    codes = goal.get("sites") or [None]
    out = [a for c in codes for a, b in sdwan.target_links({"site": c, "peer": None}, model) if b == model["hub"]]
    return list(dict.fromkeys(out))


def _policies(intents, model, app):
    """{tuyến: intent SD-WAN đang lo ứng dụng này}"""
    out = {}
    for want in (app, "all"):
        for i in _on(intents):
            if i["type"] == "sdwan" and i["params"]["app"] == want:
                for a, b in sdwan.target_links(i["params"], model):
                    out.setdefault(sdwan.link_id(a, b, model["hub"]), i)
    return out


def _paths(model, site, app, hist):
    """Các đường của chi nhánh, tốt trước: đường đạt SLA có trễ đo thấp nhất, chưa có số đo thì theo thứ tự mặc định; LTE để cuối"""
    sla, ws = sdwan.APPS[app]["sla"], sdwan.common_wans(model, *_ends(site))
    rows = []
    for k, w in enumerate(ws):
        got = (hist or {}).get((site, w)) or []
        st = sdwan.link_state(sla, got)
        lat = [s["latency"] for s in got if s["up"] and s["latency"] is not None]
        rows.append((w == "lte", not st["ok"] if st["measured"] else False, statistics.median(lat) if lat else 1000 + k, w))
    return [(w, None if lat >= 1000 else lat) for _, _, lat, w in sorted(rows)]


def _wan_item(app, site, path, fallback=None, balance=()):
    """Intent chọn đường WAN cho một ứng dụng, ngưỡng lấy từ bảng của ứng dụng"""
    a, b = _ends(site)
    return {"type": "sdwan", "params": {"app": app, "site": a, "peer": b, "preferred": path, "balance": list(balance), "fallback": fallback,
                                        "sla": dict(sdwan.APPS[app]["sla"])}}


def _spread(best, branches, how):
    """Intent cho từng chi nhánh; mọi chi nhánh cùng một kiểu thì gộp thành một intent"""
    made = {s: how(s, [w for w, _ in ws]) for s, ws in best.items()}
    made = {s: it for s, it in made.items() if it}
    kinds = {str({**it["params"], "site": None}) for it in made.values()}
    if len(kinds) == 1 and set(made) == set(branches) and len(made) > 1:
        it = next(iter(made.values()))
        return [{**it, "params": {**it["params"], "site": None}}]
    return [made[s] for s in sorted(made, key=natural_key)]


def _users(topo, sites):
    """Các máy ở những chi nhánh này"""
    codes = {c for s in sites for c in _ends(s)}
    return [h for h, c in firewall.homes(topo).items() if c in codes]


def _measured(best):
    """Lý do chọn đường, ghi số đo thật của từng chi nhánh"""
    out = []
    for s, ws in sorted(best.items(), key=lambda x: natural_key(x[0])):
        w, lat = ws[0]
        out.append(f"{s}: {sdwan.wan_label(w)}" + (f" (trễ đo {lat:.0f} ms)" if lat is not None else " (chưa có số đo, theo thứ tự mặc định)"))
    return "Đường tốt nhất hiện nay theo số đo: " + "; ".join(out) + ". Ngưỡng trễ, jitter, mất gói lấy từ bảng SLA của ứng dụng."


def _cut(got):
    """Số đo giả định của một đường vừa đứt: ba lần đo gần nhất đều không nhận được gói nào"""
    last = got[0]["time"] if got else 0
    return [{"time": last + k, "up": False, "latency": None, "jitter": None, "loss": 100} for k in (3, 2, 1)] + list(got)


def _outages(policies, model, hist):
    """Mô phỏng đứt từng đường đang dùng bằng đúng bộ chọn đường SD-WAN trên số đo hiện có -> các câu nêu chuyển sang đường nào, có trong ngưỡng không"""
    rows = {}
    for link, p in policies:
        a, b = _ends(link)
        now = sdwan.history_of(hist or {}, model, a, b)
        for w in [x for x in sdwan.members(p) if x in now]:
            cut = {**now, w: _cut(now[w])}
            got = (sdwan.decide(p, model, a, cut, current=sdwan.path_value([x for x in sdwan.members(p) if x in now]), peer=b) or {}).get("wan")
            left = [x for x in sdwan.path_members(got)] if got else []
            st = sdwan.path_state(p, got, cut) if left and w not in left else None
            end = "không còn đường nào" if not st else f"sang {sdwan.wan_label(got)}, " + ("trong ngưỡng" if st["ok"] else "chưa có số đo" if not st["measured"] else f"vẫn chạy nhưng {st['why']}")
            rows.setdefault((sdwan.app_label(p["app"]), w, end), []).append(link)
    out = [f"Thử đứt {sdwan.wan_label(w)}: {app} ở {', '.join(sorted(set(ls), key=natural_key))} {end if end.startswith('không') else 'chuyển ' + end}." for (app, w, end), ls in rows.items()]
    return out[:MAX_OUTAGES] + ([f"Còn {len(out) - MAX_OUTAGES} trường hợp khác, đều có đường thay thế."] if len(out) > MAX_OUTAGES and not any("không còn" in x for x in out[MAX_OUTAGES:]) else [])


def _outages_of(items, model, hist):
    """Mô phỏng đứt đường cho các intent chọn đường của một phương án"""
    return _outages([(sdwan.link_id(a, b, model["hub"]), i["params"]) for i in items if i["type"] == "sdwan" for a, b in sdwan.target_links(i["params"], model)], model, hist)


def _covered(sites, have, model, hist):
    """Các chi nhánh đã có chính sách, kèm số hiệu intent và tình trạng đường ưu tiên theo số đo"""
    by = {}
    for s in sites:
        by.setdefault(have[s]["id"], []).append(s)
    out = []
    for iid, codes in by.items():
        p = next(i for i in have.values() if i["id"] == iid)["params"]
        got = [(s, sdwan.link_state(p["sla"], (hist or {}).get((s, p["preferred"])) or [])) for s in codes]
        bad = [f"{s} đang {st['why']}" for s, st in got if st["measured"] and not st["ok"]]
        now = f"; {'; '.join(bad)}, hệ thống tự chuyển đường" if bad else "; số đo đang trong ngưỡng" if all(st["measured"] for _, st in got) else ""
        out.append(f"intent #{iid} lo {', '.join(codes)} ({sdwan.path_text(p)}{now})")
    return "; ".join(out)


def _members(goal, topo):
    """Các máy đặt QoS được của những vùng câu nhắc tới, trong các chi nhánh câu nêu, bỏ thiết bị cố định -> ({máy: (chi nhánh, vùng)}, câu báo lỗi)"""
    fw = firewall.zoning(topo)
    zones, sites = _zones(fw) if fw else {}, goal.get("sites")
    got = {h: v for h, v in zones.items() if v[1] in goal["zones"] and (not sites or v[0] in sites)}
    lack = [z for z in goal["zones"] if z not in {v[1] for v in got.values()}]
    if lack:
        return got, f"{', '.join(sites or ['Mạng'])} không có {goals.zone_names(lack)}."
    locked = fixed.locked_hosts(topo)
    free = {h: v for h, v in got.items() if h not in locked}
    return free, None if free else f"{goals.zone_names(goal['zones'])}: băng thông và mức ưu tiên của các máy này {fixed.OWNED}."


def _qos(hosts, **kw):
    """Intent QoS cho một nhóm máy"""
    return {"type": "qos", "params": {"hosts": sorted(hosts, key=natural_key), "rate": None, "min": None, "priority": None, **kw}}


def _qos_split(hosts, intents, level):
    """Chia nhóm máy: (chưa có QoS, đã đúng mức ưu tiên, câu nêu các máy đang có QoS khác nên giữ nguyên)"""
    owner = {h: i for i in _on(intents) if i["type"] == "qos" for h in i["params"]["hosts"]}
    free = [h for h in hosts if h not in owner]
    right = [h for h in hosts if h in owner and owner[h]["params"].get("priority") == level]
    other = {}
    for h in hosts:
        if h in owner and h not in right:
            other.setdefault(owner[h]["id"], []).append(h)
    return free, right, "; ".join(f"{_names(hs)} đã có QoS ở intent #{iid} nên giữ nguyên, muốn đổi thì sửa intent đó" for iid, hs in sorted(other.items()))


def _prioritize(goal, intents, topo, hist):
    """Ưu tiên ứng dụng (chọn đường WAN theo số đo) và / hoặc phòng ban (xếp trước ở hàng đợi đường lên của switch)"""
    if not goal.get("zones"):
        return _prioritize_app(goal, intents, topo, hist)
    got, error = _members(goal, topo)
    if error:
        return {"error": error}
    model, app, who = topo.get("sdwan"), goal.get("app"), goals.zone_names(goal["zones"])
    free, right, busy = _qos_split(got, intents, "high")
    plans = []
    if free:
        where = ", ".join(sorted({got[h][0] for h in free}, key=natural_key))
        plans.append({"title": f"Ưu tiên cao cho máy của {who}", "items": [_qos(free, priority="high")], "hosts": free,
                      "why": f"Khi đường lên của switch ở {where} bị nghẽn, gói của {who} được gửi trước." + (f" Mức này tính theo máy, không tách riêng {sdwan.app_label(app)}." if app else ""),
                      "affected": f"{len(free)} máy của {who}: {_names(free)}", "notes": ["Chỉ có tác dụng khi đường lên bị nghẽn; lúc mạng rảnh thì tốc độ như cũ."]})
    note = [f"{busy}."] if busy else []
    guests = [h for h, v in _members({"zones": ["guest"], "sites": sorted({v[0] for v in got.values()})}, topo)[0].items() if "guest" not in goal["zones"]]
    calm = _qos_split(guests, intents, "low")[0]
    if app and model:
        codes = sorted({v[0] for v in got.values()} - {model["hub"]}, key=natural_key)
        wan = _prioritize_app({**goal, "zones": None, "sites": codes}, intents, topo, hist) if codes else {}
        best = (wan.get("options") or [None])[0]
        if best:
            plans = [{**best, "title": f"{best['title']} ở {', '.join(codes)}"}] + plans
            if free:
                plans.append({"title": f"Cả hai: đặt đường cho {sdwan.app_label(app)} và ưu tiên cao cho {who}", "items": best["items"] + [_qos(free, priority="high")],
                              "hosts": sorted({*best["hosts"], *free}, key=natural_key), "why": f"{best['why']} Thêm mức ưu tiên cao cho {len(free)} máy của {who}.",
                              "affected": f"{best['affected']}; {len(free)} máy của {who} được ưu tiên", "notes": best["notes"]})
        elif wan.get("met"):
            note.append(wan["met"])
        if model["hub"] in {v[0] for v in got.values()}:
            note.append(f"Máy ở trụ sở dùng {sdwan.app_label(app)} ngay trong mạng nội bộ, không qua đường WAN nên chỉ có mức ưu tiên là áp dụng được.")
    elif free and calm:
        plans.append({"title": "Như trên, thêm hạ ưu tiên Khách (Wi-Fi) ở cùng nơi", "items": [_qos(free, priority="high"), _qos(calm, priority="low")],
                      "hosts": sorted({*free, *calm}, key=natural_key), "why": f"Khách nhường đường cho {who} khi mạng nghẽn, vẫn dùng bình thường khi mạng rảnh.",
                      "affected": f"{len(free)} máy của {who} được ưu tiên, {len(calm)} máy khách xếp sau", "notes": []})
    if not plans:
        return {"met": " ".join([f"{len(right)} máy của {who} đã ở mức ưu tiên cao." if right else "", *note]).strip()}
    return {"options": plans, "note": " ".join(note) or None}


def _prioritize_app(goal, intents, topo, hist):
    """Ưu tiên một ứng dụng: chi nhánh nào chưa có chính sách chọn đường thì đặt, thêm cách nhường đường và ưu tiên máy chủ"""
    model, app = topo.get("sdwan"), goal["app"]
    links = _links(goal, model) if model else []
    if not links:
        return {"error": "Không có đường WAN nào thuộc nơi câu nhắc tới."}
    have = _policies(intents, model, app)
    lack, label = [s for s in links if s not in have], sdwan.app_label(app)
    if not lack:
        return {"met": f"{label} đã có chính sách chọn đường theo SLA ở mọi nơi câu nhắc tới: {_covered(links, have, model, hist)}. "
                       "Nếu vẫn thấy chậm thì nguyên nhân có thể không nằm ở đường WAN, xem Giám sát › Sức khỏe mạng."}
    best = {s: _paths(model, s, app, hist) for s in lack}
    branches = _links({"sites": None}, model)
    base = _spread(best, branches, lambda s, ws: _wan_item(app, s, ws[0], ws[1] if len(ws) > 1 else None))
    users = _users(topo, lack)
    skip = [s for s in links if s in have]
    note = f"{_covered(skip, have, model, hist)} nên không tạo lại." if skip else None
    out = [{"title": f"Đặt đường tốt nhất cho {label}", "items": base, "hosts": users, "notes": _outages_of(base, model, hist),
            "why": f"{_measured(best)} Đường này trễ, giật hay mất gói quá ngưỡng thì hệ thống tự chuyển sang đường dự phòng.",
            "affected": f"{len(users)} máy ở {', '.join(lack)}: chỉ lưu lượng {label} đổi cách chọn đường"}]
    other = _policies(intents, model, "backup")
    free = {s: ws for s, ws in best.items() if app != "backup" and s not in other and len(ws) > 1 and ws[1][0] != "lte"}
    if free:
        moved = _spread(free, branches, lambda s, ws: _wan_item("backup", s, ws[1], ws[0]))
        out.append({"title": f"Như trên, thêm Sao lưu đi đường khác để nhường chỗ cho {label}", "items": base + moved, "hosts": users, "notes": _outages_of(base + moved, model, hist),
                    "why": f"Sao lưu nặng và chịu trễ tốt nên đi đường khác với {label}.",
                    "affected": f"{len(users)} máy ở {', '.join(lack)}: lưu lượng {label} đổi cách chọn đường, thêm Sao lưu ở {', '.join(free)}"})
    hub, named = _servers(app, topo, model)
    hub = _qos_split(hub, intents, "high")[0]
    if hub and not goal.get("peer"):
        out.append({"title": f"Như cách đầu, thêm ưu tiên cao cho máy chủ {label}", "items": base + [_qos(hub, priority="high")], "hosts": sorted({*users, *hub}, key=natural_key),
                    "why": f"Máy chủ {named} được xếp trước khi cổng mạng ở trụ sở bị nghẽn.", "notes": _outages_of(base, model, hist),
                    "affected": f"{len(users)} máy ở {', '.join(lack)} và {len(hub)} máy chủ ở trụ sở"})
    return {"options": out, "note": note}


def _servers(app, topo, model):
    """Các máy chủ ở trụ sở phục vụ một ứng dụng, theo tên máy, bỏ thiết bị cố định -> (danh sách, tên để viết câu)"""
    labels = topo.get("labels") or {}
    locked = fixed.locked_hosts(topo)
    hosts = [h for h in _users(topo, [model["hub"]]) if h not in locked and app in SERVER_WORDS and SERVER_WORDS[app] in plain(labels.get(h) or "")]
    return hosts, ", ".join(f"{h} ({labels[h]})" for h in hosts)


def _resilient(goal, intents, topo, hist):
    """Vẫn chạy khi đứt đường: tuyến chỉ còn một đường thì thêm dự phòng, ứng dụng chưa có chính sách thì đặt đường chính và dự phòng, rồi mô phỏng đứt từng đường"""
    model, app = topo.get("sdwan"), goal.get("app")
    if goal.get("zones") and not goal.get("sites") and model:
        got, error = _members(goal, topo)
        if error:
            return {"error": error}
        homes = sorted({c for c, _ in got.values()} - {model["hub"]}, key=natural_key)
        goal = {**goal, "sites": homes or None}
    links = _links(goal, model) if model else []
    if not links:
        return {"error": "Không có đường WAN nào thuộc nơi câu nhắc tới."}
    single = [s for s in links if len(sdwan.common_wans(model, *_ends(s))) < 2]
    if single:
        return {"error": f"{', '.join(single)} chỉ có một đường WAN chung với đầu bên kia nên không có đường dự phòng; cần kéo thêm đường, intent không làm được việc này."}
    fixes = []
    for i in _on(intents):
        if i["type"] == "sdwan" and (not app or i["params"]["app"] in (app, "all")):
            lone = [s for s in (sdwan.link_id(a, b, model["hub"]) for a, b in sdwan.lone_links(i["params"], model)) if s in links]
            if lone:
                fixes.append({"type": "sdwan", "id": i["id"], "params": {**copy.deepcopy(i["params"]), "fallback": None}, "sites": lone})
    have = _policies(intents, model, app) if app else {}
    lack = [s for s in links if s not in have] if app else []
    ways = "; ".join(f"{s} có {', '.join(sdwan.wan_label(w) for w in sdwan.common_wans(model, *_ends(s)))}" for s in links)
    if not fixes and not lack:
        how = f"{sdwan.app_label(app)} có chính sách kèm đường dự phòng: {_covered(links, have, model, hist)}." if app else \
            "Đứt một đường thì định tuyến và SD-WAN tự chuyển sang đường còn lại; không chính sách nào bị kẹt ở một đường."
        mine = [(s, have[s]["params"]) for s in links] if app else [(sdwan.link_id(a, b, model["hub"]), i["params"]) for i in _on(intents) if i["type"] == "sdwan"
                                                                    for a, b in sdwan.target_links(i["params"], model) if sdwan.link_id(a, b, model["hub"]) in links]
        return {"met": " ".join([f"{ways}. {how}", *_outages(mine, model, hist)])}
    out, branches = [], _links({"sites": None}, model)
    mend = [{k: v for k, v in f.items() if k != "sites"} for f in fixes]
    touched = sorted({s for f in fixes for s in f["sites"]} | set(lack), key=natural_key)
    users, label = _users(topo, touched), sdwan.app_label(app) if app else "các ứng dụng đã có chính sách"
    said = f"{len(users)} máy ở {', '.join(touched)}: chỉ lưu lượng {label} đổi cách chọn đường"
    why = f"{ways}." + (f" Intent {', '.join('#' + str(f['id']) for f in fixes)} đang chỉ dùng được một đường, sửa để tự chọn đường dự phòng." if fixes else "")
    best = {s: _paths(model, s, app, hist) for s in lack}
    first = _spread(best, branches, lambda s, ws: _wan_item(app, s, ws[0], ws[1])) if lack else []
    out.append({"title": f"Một đường chính, một đường dự phòng cho {label}" if lack else "Thêm đường dự phòng cho chính sách đang có", "items": mend + first, "hosts": users,
                "why": why + (f" {_measured(best)} Đứt đường chính thì chuyển sang đường dự phòng." if lack else ""), "affected": said, "notes": _outages_of(mend + first, model, hist)})
    if lack:
        both = _spread(best, branches, lambda s, ws: _wan_item(app, s, ws[0], ws[2] if len(ws) > 2 else None, ws[1:2]))
        out.append({"title": f"Chia tải {label} trên hai đường cùng lúc", "items": mend + both, "hosts": users, "affected": said, "notes": _outages_of(mend + both, model, hist),
                    "why": "Hai đường cùng chạy nên đứt một đường chỉ một phần kết nối phải chuyển; đổi lại một phần lưu lượng luôn đi đường chậm hơn."})
    return {"options": out, "note": f"{_covered([s for s in links if s in have], have, model, hist)} nên không tạo lại." if any(s in have for s in links) else None}


def _restrain(goal, intents, topo, hist):
    """Kìm một nhóm máy (xếp sau, hoặc thêm mức trần) hay một ứng dụng (tách sang đường WAN khác với thoại, họp, ERP)"""
    return _restrain_app(goal, intents, topo, hist) if goal.get("app") else _restrain_zone(goal, intents, topo)


def _restrain_zone(goal, intents, topo):
    """Kìm một nhóm máy: hạ ưu tiên ở đường lên của switch, hoặc hạ ưu tiên kèm mức trần mỗi máy"""
    got, error = _members(goal, topo)
    if error:
        return {"error": error}
    who = goals.zone_names(goal["zones"])
    free, right, busy = _qos_split(got, intents, "low")
    if not free:
        return {"met": " ".join(x for x in (f"{len(right)} máy của {who} đã ở mức ưu tiên thấp." if right else "", f"{busy}." if busy else "") if x)}
    cap = int(UPLINK_MBPS * CAP_SHARE)
    said = f"{len(free)} máy của {who}: {_names(free)}"
    return {"note": f"{busy}." if busy else None, "options": [
        {"title": f"Hạ ưu tiên {who}", "items": [_qos(free, priority="low")], "hosts": free, "affected": said,
         "why": f"Khi đường lên của switch bị nghẽn, gói của {who} được gửi sau các máy khác.", "notes": ["Lúc mạng rảnh, nhóm này vẫn dùng hết tốc độ như cũ."]},
        {"title": f"Hạ ưu tiên và giới hạn mỗi máy của {who} ở {cap} Mbps", "items": [_qos(free, priority="low", rate=cap)], "hosts": free, "affected": said,
         "why": f"Có mức trần nên không máy nào chiếm hết đường lên. {cap} Mbps là {CAP_SHARE:.0%} đường lên {UPLINK_MBPS} Mbps của switch, do hệ thống đề xuất.".replace("%", " %"),
         "notes": [f"Mức trần áp cả khi mạng rảnh. Muốn mức khác thì nhập câu riêng, ví dụ \"Giới hạn băng thông {free[0]} 10 Mbps\"."]}]}


def _now_on(params, model, link):
    """Các đường một chính sách đang dùng được trên một tuyến; tuyến không có đường nào trong chính sách thì dùng đường mặc định"""
    ws = sdwan.common_wans(model, *_ends(link))
    return [w for w in sdwan.members(params) if w in ws] or ws[:1]


def _restrain_app(goal, intents, topo, hist):
    """Kìm một ứng dụng: đưa sang đường WAN mà thoại, họp video, ERP không dùng; thêm cách hạ ưu tiên máy chủ của ứng dụng"""
    model, app = topo.get("sdwan"), goal["app"]
    links = _links(goal, model) if model else []
    if not links:
        return {"error": "Không có đường WAN nào thuộc nơi câu nhắc tới."}
    label, have = sdwan.app_label(app), _policies(intents, model, app)
    live = {}
    for x in LIVE_APPS:
        for s, i in _policies(intents, model, x).items():
            if x != app:
                live.setdefault(s, set()).update(sdwan.members(i["params"]))
    paths, items, moves, stuck, tied = {}, [], [], [], []
    for s in links:
        ws = [w for w, _ in _paths(model, s, app, hist)]
        busy = live.get(s) or set(ws[:1])
        paths[s] = [w for w in ws if w not in busy and w != "lte"] + [w for w in ws if w in busy]
        if len(paths[s]) < 2 or paths[s][0] in busy:
            stuck.append(s)
    fine = [s for s in links if s in have and not set(sdwan.members(have[s]["params"])) & (live.get(s) or set())]
    todo = [s for s in links if s not in have and s not in stuck]
    clash = [s for s in links if s in have and s not in fine and s not in stuck]
    items = _spread({s: [(w, None) for w in paths[s]] for s in todo}, _links({"sites": None}, model), lambda s, ws: _wan_item(app, s, ws[0], ws[1]))
    for iid in dict.fromkeys(have[s]["id"] for s in clash):
        mine = next(i for i in _on(intents) if i["id"] == iid)
        spots = [s for s in clash if have[s]["id"] == iid]
        every = [sdwan.link_id(a, b, model["hub"]) for a, b in sdwan.target_links(mine["params"], model)]
        to = paths[spots[0]][0]
        if mine["params"]["app"] == app and all(paths[s][0] == to for s in spots) and all(_now_on(mine["params"], model, s) == [to] for s in set(every) - set(spots)):
            items.append({"type": "sdwan", "id": iid, "params": {**copy.deepcopy(mine["params"]), "preferred": to, "balance": [], "fallback": None}})
            moves.append(f"sửa intent #{iid}")
        else:
            stuck += spots
            tied.append(f"{label} ở {', '.join(spots)} do intent #{iid} đặt chung với nơi khác nên không tách riêng được; muốn tách thì sửa intent đó hoặc hỏi cho mọi chi nhánh")
    out, users = [], _users(topo, todo + [s for s in clash if s not in stuck])
    if items:
        spots = [s for s in links if s in todo or s in clash and s not in stuck]
        why = "; ".join(f"{s}: {label} đi {sdwan.wan_label(paths[s][0])}, thoại / họp / ERP dùng {', '.join(sdwan.wan_label(w) for w in sorted(live.get(s) or paths[s][1:2]))}" for s in spots)
        out.append({"title": f"Tách {label} sang đường khác", "items": items, "hosts": users, "notes": _outages_of(items, model, hist),
                    "why": f"{why}. Hai loại lưu lượng không tranh nhau một đường nữa" + (f" ({', '.join(moves)})." if moves else "."),
                    "affected": f"{len(users)} máy ở {', '.join(spots)}: chỉ lưu lượng {label} đổi đường"})
    servers, named = _servers(app, topo, model)
    servers = _qos_split(servers, intents, "low")[0]
    if servers and app not in LIVE_APPS and not goal.get("peer"):
        low = _qos(servers, priority="low")
        out.append({"title": (f"Như trên, thêm hạ ưu tiên máy chủ {label}" if items else f"Hạ ưu tiên máy chủ {label}"), "items": items + [low], "hosts": sorted({*users, *servers}, key=natural_key),
                    "why": f"{named}: khi đường lên của switch ở trụ sở bị nghẽn, gói của máy này được gửi sau.", "notes": _outages_of(items, model, hist),
                    "affected": (f"{len(users)} máy ở chi nhánh đổi đường cho {label}, " if users else "") + f"{len(servers)} máy chủ xếp sau"})
    full = [s for s in dict.fromkeys(stuck) if s not in have or not tied]
    note = " ".join(x for x in (f"{_covered(fine, have, model, hist)}: đã đi đường riêng nên giữ nguyên." if fine else "",
                                f"{', '.join(full)}: không còn đường nào trống để tách nên giữ nguyên." if full else "", *(f"{x}." for x in tied)) if x) or None
    if not out:
        return {"met": note} if fine and not stuck else {"error": note or "Không còn đường nào trống để tách."}
    return {"options": out, "note": note}


def _kept_at(p, a, b, model):
    """Chính sách p viết riêng cho một cặp site, đường đi như đang dùng (đường cặp đó không có thì bỏ)"""
    peer = None if b == model["hub"] else b
    common, order = sdwan.common_wans(model, a, peer), sdwan.ranked(p, model, a, peer)
    group = [w for w in sdwan.members(p) if w in common] or order[:1]
    spare = p.get("fallback")
    return {"type": "sdwan", "params": {**copy.deepcopy(p), "site": a, "peer": peer, "preferred": group[0], "balance": group[1:],
                                        "fallback": spare if spare in common and spare not in group else None}}


def split(p, intents, topo):
    """Chính sách SD-WAN p trùng với đúng một chính sách đang đặt chung cho nhiều nơi: hai phương án (giữ nguyên nơi khác / chỉ giữ nơi này); None nếu không phải"""
    model = (topo or {}).get("sdwan")
    here = sdwan.target_links(p, model) if model else []
    hit = [i for i in _on(intents) if i["type"] == "sdwan" and i["params"]["app"] == p["app"] and set(here) & set(sdwan.target_links(i["params"], model))]
    rest = sdwan.lost_links(hit[0]["params"], p, model) if len(hit) == 1 else []
    if not rest:
        return None
    mine, hub = hit[0], model["hub"]
    at, other, label = sdwan.link_names(here, hub), sdwan.link_names(rest, hub), sdwan.app_label(p["app"])
    edit = {"type": "sdwan", "id": mine["id"], "params": copy.deepcopy(p)}
    near, every = _users(topo, [sdwan.link_id(a, b, hub) for a, b in here]), _users(topo, [sdwan.link_id(a, b, hub) for a, b in here + rest])
    out = [{"title": f"Chỉ đổi {at}, giữ nguyên {other}", "items": [edit] + [_kept_at(mine["params"], a, b, model) for a, b in rest], "hosts": near,
            "why": f"Intent #{mine['id']} đang đặt chung cho nhiều nơi: tách thành từng chính sách riêng, {other} đi đường như cũ.", "notes": [],
            "affected": f"{len(near)} máy ở {at}: chỉ lưu lượng {label} đổi đường"}] if len(rest) <= MAX_SPLIT else []
    out.append({"title": f"Chỉ giữ chính sách ở {at}, bỏ ở {other}", "items": [edit], "hosts": every, "notes": [],
                "why": f"Sửa thẳng intent #{mine['id']}; {other} không còn chính sách {label}, lưu lượng đi theo định tuyến chung.",
                "affected": f"{len(every)} máy ở {at}, {other}: lưu lượng {label}"})
    good = [o for o, _ in (_checked(o, intents, topo) for o in out) if o]
    return {"id": mine["id"], "at": at, "other": other, "label": label, "options": good} if good else None


def steps_of(items, intents, topo):
    """Các intent con của một phương án, kiểm tra lần lượt trên cấu hình có các intent trước -> (các bước, cấu hình sau)"""
    from ..ingestion.interaction import intent_text
    work, steps, asks = copy.deepcopy(list(intents)), [], []
    for k, it in enumerate(items, 1):
        t, p, iid = it["type"], copy.deepcopy(it["params"]), it.get("id")
        old = next((i for i in work if i["id"] == iid), None) if iid else None
        step = {"type": t, "type_label": TYPE_LABELS.get(t, t), "id": iid, "errors": [], "warnings": [], "confirm": []}
        steps.append(step)
        if iid and not old:
            step.update(params=p, summary=f"Sửa intent #{iid}", text="", errors=[f"Intent #{iid} không còn nữa."])
            continue
        step["warnings"] += normalize(t, p, work, iid, topo) or []
        errors, more = check(t, p, work, topo, iid)
        step["errors"] += errors
        step["warnings"] += more
        asks.append((step, critical.confirmations(t, p, work, topo, old["params"] if old else None)))
        step.update(params=p, text=intent_text(t, p), summary=(f"Sửa intent #{iid}: " if iid else "") + summarize(t, p))
        if errors:
            continue
        if old:
            work = [{**i, "params": p, "text": step["text"]} if i["id"] == iid else i for i in work]
        else:
            work.append({"id": -k, "text": step["text"], "type": t, "params": p, "enabled": True})
    for step, got in asks:
        step["confirm"] = [c["text"] for c in got if critical.uncovered(c, work, topo)]
    return steps, work


def _checked(o, intents, topo):
    """Phương án kèm kết quả kiểm tra từng intent con và kiểm tra cả bộ dịch được thành cấu hình -> (phương án hoặc None, lý do bị loại)"""
    from ...errors import IBNError
    steps, after = steps_of(o["items"], intents, topo)
    bad = [e for s in steps for e in s["errors"]]
    if bad:
        return None, bad[0]
    try:
        translate(after)
    except IBNError as e:
        return None, str(e.detail)
    return {**o, "steps": steps, "count": len(set(o["hosts"]))}, None


def _pretty(x):
    """Tên tuyến giữa hai chi nhánh viết thành "CN2 ↔ CN3" trong mọi câu chữ"""
    if isinstance(x, list):
        return [_pretty(v) if isinstance(v, str) else v for v in x]
    return re.sub(rf"(?<=\w){re.escape(sdwan.LINK_SEP)}(?=\w)", " ↔ ", x) if isinstance(x, str) else x


def plan(goal, intents, topo, hist=None):
    """Các phương án cho mục tiêu đã đủ thông tin, ít máy bị ảnh hưởng đứng trước -> {"met"} | {"error"} | {"pick"} | {"options"}"""
    out = {goals.PROTECT: lambda: _protect(goal, intents, topo), goals.PRIORITIZE: lambda: _prioritize(goal, intents, topo, hist),
           goals.RESILIENT: lambda: _resilient(goal, intents, topo, hist), goals.RESTRAIN: lambda: _restrain(goal, intents, topo, hist)}[goal["goal"]]()
    if "options" not in out:
        return {k: _pretty(v) for k, v in out.items()}
    out = {"options": [{k: _pretty(v) if k != "hosts" else v for k, v in o.items()} for o in out["options"]], "note": _pretty(out.get("note"))}
    done = [_checked(o, intents, topo) for o in out["options"]]
    good = [o for o, _ in done if o]
    if not good:
        why = next((w for _, w in done if w), None)
        return {"error": "Chưa lập được phương án nào qua được bước kiểm tra trên cấu hình hiện tại" + (f": {why}" if why else ". Hãy nhập từng intent cụ thể.")}
    good.sort(key=lambda o: (o["count"], len(o["items"])))
    return {"options": good[:MAX_OPTIONS], "note": out.get("note")}
