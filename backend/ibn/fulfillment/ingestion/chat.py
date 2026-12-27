import re

from ...intent import TYPE_LABELS
from . import backcheck, goals, removal, zoneban
from .llm import LLMError, NeedInfo, to_intent
from .parser import (ADD_WORDS, ALL_LINKS_WORDS, ALLOW_WORDS, APP_WORDS, BALANCE_WORDS, CREATE_WORDS, ERR_ALLOW_SIDES, FALLBACK_WORDS, HOST_RE,
                     LAN_NAME_OK, MIN_WORDS, ROUTE_STRONG, SERVICE_WORDS, SITE_RE, SUBNET_RE, WAN_TYPES_ORDER, WAN_WORDS, IntentError, left_paths,
                     new_hosts_of, parse, plain, positions, qos_rates)

SPLIT = "split"
EXTRA_LABELS = {"lan_add": "Thêm vào LAN", "lan_delete": "Xóa LAN", "remove": "Gỡ bỏ"}
ACTION_LABELS = {"vlan": "tạo VLAN", "block": "chặn truy cập giữa hai máy", "lan": "tạo LAN", "lan_add": "thêm máy vào LAN",
                 "lan_delete": "xóa LAN", "sdwan": "đặt chính sách chọn đường WAN", "qos": "đặt QoS", "route": "định tuyến",
                 "acl": "đặt ACL", "allow": "đặt tường lửa giữa phòng ban / vùng", "remove": "gỡ intent"}
WAN_LABELS = {"mpls": "MPLS", "internet": "Internet", "lte": "LTE"}
APP_LABELS = {"voip": "Thoại", "video": "Họp video", "erp": "ERP", "web": "Web", "backup": "Sao lưu", "all": "Mọi lưu lượng"}
QUESTIONS = {
    ("vlan", "vlan_id"): ("VLAN số mấy?", "120"),
    ("vlan", "hosts"): ("Những máy nào thuộc VLAN{name}?", "h14, h17"),
    ("block", "both"): ("Chặn máy nào truy cập máy nào (máy đầu bị chặn, máy sau là đích)?", "h1, h3"),
    ("block", "src"): ("Chặn máy nào truy cập {dst}?", "h1"),
    ("block", "dst"): ("Chặn {src} truy cập máy nào?", "h3"),
    ("lan", "name"): ("Đặt tên LAN là gì (viết liền)?", "KeToan"),
    ("lan", "subnet"): ("LAN{name} dùng dải IP nào?", "10.1.20.0/24"),
    ("lan", "hosts"): ("Những máy nào thuộc LAN{name} (máy có sẵn hoặc số host mới)?", "h3, h4 hoặc 2 host mới"),
    ("lan_add", "name"): ("Thêm vào LAN nào?", "KeToan"),
    ("lan_add", "hosts"): ("Thêm máy nào vào LAN{name} (máy có sẵn hoặc số host mới)?", "h5 hoặc 1 host mới"),
    ("lan_delete", "name"): ("Xóa LAN nào?", "KeToan"),
    ("sdwan", "app"): ("Áp cho ứng dụng nào?", "thoại"),
    ("sdwan", "preferred"): ("Đi đường WAN nào?", "MPLS, dự phòng Internet"),
    ("qos", "hosts"): ("Áp QoS cho máy nào?", "h5"),
    ("qos", "rate"): ("Giới hạn tối đa, bảo đảm tối thiểu hay ưu tiên?", "tối đa 10 Mbps"),
    ("route", "lans"): ("Định tuyến giữa những LAN / VLAN nào (ít nhất hai)?", "VLAN 120 và VLAN 130"),
    ("acl", "both"): ("Chặn LAN / VLAN nào truy cập LAN / VLAN nào?", "VLAN 130 sang VLAN 120"),
    ("acl", "src"): ("Chặn LAN / VLAN nào?", "VLAN 130"),
    ("acl", "dst"): ("Không cho truy cập LAN / VLAN nào?", "VLAN 120"),
}
ACTIONS = (("tao",), ("chan",), ("dinh tuyen",), ("gioi han", "bao dam"), ("xoa",), ("them", "dua"))
HOST_WORD_RE = re.compile(r"(?<![a-z0-9])(?:may|host|pc)\s*(\d{1,6})(?![0-9])")
IP_RE = re.compile(r"\d{1,3}(?:\.\d{1,3}){3}(?:\s*/\s*\d{1,2})?")
NUM_RE = re.compile(r"(?<![0-9.,])(\d+(?:[.,]\d+)?)(?![0-9])")
NAME_RE = re.compile(r"(?:tên|ten|name|lan)\s+([^\s,;.]+)", re.IGNORECASE)
TOKEN_RE = re.compile(r"[^\s,;.]+")
CHOICE_LIMIT = 8
SAME_KIND = ({"lan", "lan_add"},)
ACTION_NEED = {"vlan": CREATE_WORDS + ADD_WORDS, "lan": CREATE_WORDS + ADD_WORDS, "lan_add": ADD_WORDS, "route": ROUTE_STRONG + ALLOW_WORDS}
HEADS = tuple((re.compile(rf"^(?:(?:hay|vui long|giup (?:toi|minh|em)|toi muon|minh muon|bay gio|con)\s+)*(?:{w})(?![a-z])"), kinds) for w, kinds in (
    ("tao|lap|mo them", {"vlan", "lan", "lan_add", "route"}), ("chan|cam|ngan|khong cho", {"block", "acl", "allow"}), ("cho phep", {"route", "allow"}),
    ("dinh tuyen", {"route"}), ("gioi han|bop|bao dam|dam bao", {"qos"}), ("xoa|go bo|huy", {"lan_delete", "remove"})))
OWN_KEYS = ("hosts", "app", "site", "peer", "vlan_id", "name", "subnet", "src", "dst", "src_vlan", "dst_vlan", "rate", "min", "priority", "service")
EXCEPT_NOTE = ('Câu trả lời có phần loại trừ (kiểu "trừ", "ngoại trừ"), hệ thống không tự đoán phần này nên chưa điền gì. '
               "Hãy kể rõ từng tên cần áp dụng.")
FALLBACK_KEYS = ("parser", "label", "fallback", "llm_error")


def type_label(type_):
    """Tên loại intent để hiện trong câu trả lời"""
    return EXTRA_LABELS.get(type_) or TYPE_LABELS.get(type_, type_)


def context(intents):
    """Phân đoạn đang bật để gợi ý câu trả lời: {"lans": [tên LAN], "segments": ["LAN KeToan", "VLAN 50"]}."""
    on = [i for i in intents if i.get("enabled", True)]
    lans = [i["params"]["name"] for i in on if i["type"] == "lan" and i["params"].get("name")]
    vlans = [i["params"]["vlan_id"] for i in on if i["type"] == "vlan" and i["params"].get("vlan_id") is not None]
    return {"lans": lans, "segments": [f"LAN {n}" for n in lans] + [f"VLAN {v}" for v in vlans]}


def many(text):
    """Câu có từ hai việc cấu hình trở lên (tạo, chặn, định tuyến, QoS, xóa, thêm) -> nên phân rã thành nhiều intent."""
    t = plain(text)
    return sum(1 for words in ACTIONS if positions(t, list(words))) >= 2


def sentence(type_, params):
    """Câu intent chuẩn của (type, params) để hiện và lưu kèm intent"""
    return backcheck.canonical(type_, params)


def _choices(type_, key, params, ctx, suggest):
    """Nút trả lời nhanh cho phần thiếu đầu tiên: [{label, send}]."""
    if key == "vlan_id" and suggest:
        return [{"label": f"VLAN {suggest}", "send": str(suggest)}]
    if key == "name" and type_ in ("lan_add", "lan_delete"):
        return [{"label": n, "send": n} for n in ctx["lans"][:CHOICE_LIMIT]]
    if key == "app":
        return [{"label": v, "send": v} for v in APP_LABELS.values()]
    if key == "preferred":
        return [{"label": v, "send": v} for v in WAN_LABELS.values()]
    if key == "rate":
        return [{"label": "Ưu tiên cao", "send": "ưu tiên cao"}, {"label": "Ưu tiên thấp", "send": "ưu tiên thấp"}]
    if type_ == "acl" and key in ("src", "dst"):
        return [{"label": s, "send": s} for s in ctx["segments"][:CHOICE_LIMIT]]
    return []


def question(type_, params, missing, ctx, suggest=None):
    """Câu hỏi lại cho phần còn thiếu của intent: (câu hỏi, [nút trả lời nhanh])"""
    keys = list(dict.fromkeys(missing))
    if type_ in ("block", "acl") and {"src", "dst"} <= set(keys):
        keys = ["both"] + [k for k in keys if k not in ("src", "dst")]
    name = f" {params['name']}" if params.get("name") else ""
    fill = {"name": name, "src": params.get("src") or "", "dst": params.get("dst") or ""}
    asks = [QUESTIONS[(type_, k)] for k in keys if (type_, k) in QUESTIONS]
    action = ACTION_LABELS.get(type_, type_label(type_))
    if not asks:
        return f"Để {action}, mình cần thêm thông tin.", []
    text = " ".join(q.format(**fill) for q, _ in asks)
    example = "; ".join(ex for _, ex in asks)
    first = "src" if keys[0] == "both" else keys[0]
    return f"Để {action}, mình cần biết thêm: {text} (ví dụ: {example})", _choices(type_, first, params, ctx, suggest)


def _flat(type_, params):
    """Tham số intent -> đối tượng phẳng kiểu LLM trả (SLA tách ra từng trường)"""
    obj = {"type": type_, **{k: v for k, v in (params or {}).items() if k != "sla"}}
    obj.update((params or {}).get("sla") or {})
    return obj


def _hosts(t):
    """Các máy nhắc trong câu (h14, máy 14) theo thứ tự xuất hiện"""
    found = [(m.start(), f"h{m.group(1)}") for m in HOST_RE.finditer(t)]
    found += [(m.start(), f"h{m.group(1)}") for m in HOST_WORD_RE.finditer(t)]
    return list(dict.fromkeys(h for _, h in sorted(found)))


def _numbers(t):
    """Các số trong câu, bỏ số nằm trong địa chỉ IP và tên máy"""
    t = IP_RE.sub(lambda m: " " * len(m.group(0)), t)
    t = HOST_RE.sub(lambda m: " " * len(m.group(0)), t)
    t = HOST_WORD_RE.sub(lambda m: " " * len(m.group(0)), t)
    return [(m.start(), float(m.group(1).replace(",", "."))) for m in NUM_RE.finditer(t)]


def _lan_mentions(t, lans):
    """Các LAN đã có được nhắc trong câu, theo vị trí"""
    out = []
    for n in lans:
        out += [(p, n) for p in positions(t, [plain(n)])]
    return sorted(out)


def _name(raw, t, lans):
    """Tên LAN / VLAN trong câu trả lời: LAN đã có, sau chữ tên, hoặc câu chỉ một từ"""
    hit = _lan_mentions(t, lans)
    if hit:
        return hit[0][1]
    m = NAME_RE.search(raw)
    if m and LAN_NAME_OK.match(m.group(1)):
        return m.group(1)
    tokens = TOKEN_RE.findall(raw)
    return tokens[0] if len(tokens) == 1 and LAN_NAME_OK.match(tokens[0]) else None


def _sides(t, lans):
    """Các phân đoạn nhắc trong câu theo thứ tự: [("lan", tên) | ("vlan", số)]."""
    out = [(p, ("lan", n)) for p, n in _lan_mentions(t, lans)]
    if positions(t, ["vlan"]):
        out += [(p, ("vlan", int(n))) for p, n in _numbers(t) if n.is_integer() and 1 <= n <= 4094]
    return [s for _, s in sorted(out)]


def _wans(t):
    """Các đường WAN nhắc trong câu theo thứ tự xuất hiện"""
    hits = sorted((min(positions(t, WAN_WORDS[w])), w) for w in WAN_TYPES_ORDER if positions(t, WAN_WORDS[w]))
    return [w for _, w in hits]


def _extract(type_, key, t, raw, obj, lans):
    """Giá trị câu trả lời điền được cho một phần thiếu: {trường: giá trị} (rỗng nếu không có)."""
    if key == "vlan_id":
        nums = [n for _, n in _numbers(t) if n.is_integer() and 1 <= n <= 4094]
        got = {"vlan_id": int(nums[0])} if nums else {}
        m = NAME_RE.search(raw)
        if m and not obj.get("name") and LAN_NAME_OK.match(m.group(1)) and plain(m.group(1)) != "lan":
            got["name"] = m.group(1)
        return got
    if key == "hosts":
        got = {"hosts": _hosts(t)} if _hosts(t) else {}
        count = new_hosts_of(t, got.get("hosts") or ()) if type_ in ("lan", "lan_add") else 0
        if count:
            got["new_hosts"] = count
        return got
    if key == "name":
        name = _name(raw, t, lans)
        return {"name": name} if name else {}
    if key == "subnet":
        m = SUBNET_RE.search(t)
        return {"subnet": f"{m.group(1)}/{m.group(2)}"} if m else {}
    if key == "app":
        hits = sorted((min(positions(t, w)), k) for k, w in APP_WORDS.items() if positions(t, w))
        return {"app": hits[0][1]} if hits else {}
    if key == "preferred":
        wans = _wans(t)
        if not wans:
            return {}
        got = {"preferred": wans[0]}
        if len(wans) > 1 and positions(t, BALANCE_WORDS):
            got["balance"] = wans[1:]
        elif len(wans) > 1 and positions(t, FALLBACK_WORDS):
            got["fallback"] = wans[1]
        return got
    if key == "rate":
        got, nums = {}, _numbers(t)
        said = {k: v for k, v in zip(("rate", "min"), qos_rates(t)) if v is not None}
        if said:
            got.update(said)
        elif nums:
            n = nums[0][1] * (1000 if re.search(r"\d\s*(?:gbps|gb|g)(?![a-z])", t) else 1)
            got["min" if positions(t, MIN_WORDS) else "rate"] = n
        if positions(t, ["uu tien cao", "cao", "high"]):
            got["priority"] = "high"
        elif positions(t, ["uu tien thap", "thap", "low"]):
            got["priority"] = "low"
        return got
    if key == "lans":
        sides = _sides(t, lans)
        lan_names = [v for k, v in sides if k == "lan"]
        vlan_ids = [v for k, v in sides if k == "vlan"]
        if not sides:
            return {}
        return {"lans": list(dict.fromkeys([*(obj.get("lans") or []), *lan_names])),
                "vlans": list(dict.fromkeys([*(obj.get("vlans") or []), *vlan_ids]))}
    return {}


def _assign_sides(type_, missing, t, lans):
    """Phía nguồn / đích còn thiếu của intent chặn (host) hoặc ACL (LAN / VLAN), điền theo thứ tự nhắc trong câu."""
    want = [k for k in ("src", "dst") if k in missing]
    found = _hosts(t) if type_ == "block" else _sides(t, lans)
    got = {}
    for k, v in zip(want, found):
        if type_ == "block":
            got[k] = v
        elif v[0] == "lan":
            got.update({k: v[1], f"{k}_vlan": None})
        else:
            got.update({k: None, f"{k}_vlan": v[1]})
    return got


def fill(type_, params, missing, answer, lans=()):
    """Điền phần còn thiếu từ câu trả lời ngắn: (type, params, phần còn thiếu); None nếu câu trả lời không điền được gì"""
    raw = (answer or "").strip()
    t = plain(raw)
    obj = _flat(type_, params)
    got = {}
    if type_ in ("block", "acl"):
        got.update(_assign_sides(type_, missing, t, lans))
    for key in dict.fromkeys(missing):
        if type_ in ("block", "acl") and key in ("src", "dst"):
            continue
        got.update({k: v for k, v in _extract(type_, key, t, raw, obj, lans).items() if k not in got})
    if not got:
        return None
    obj.update(got)
    try:
        t2, p2 = to_intent(obj)
    except NeedInfo as e:
        return e.type, e.params, list(e.missing)
    except LLMError as e:
        raise IntentError(f"Câu trả lời chưa hợp lệ: {e}.") from None
    return t2, p2, []


def _asked(pending):
    """(loại, tham số, phần thiếu) mà câu hỏi trước đang chờ trả lời; mục tiêu thì không có loại"""
    if pending["mode"] == "goal":
        return None, {}, []
    if pending["mode"] == "fill":
        return pending["type"], pending["params"], pending["missing"]
    items = clean_items(pending["items"])
    k = first_missing(items)
    return (items[k]["type"], items[k]["params"], items[k]["missing"]) if k is not None else (None, {}, [])


def _norm(v):
    """Giá trị để so hai bản: danh sách không kể thứ tự, chữ không kể hoa thường"""
    return sorted(map(str, v)) if isinstance(v, (list, tuple)) else str(v).casefold()


def _clashes(type_, params, missing, got, t):
    """Yêu cầu vừa đọc được cùng loại với việc đang hỏi nhưng nói về thứ khác (máy, ứng dụng, chi nhánh, số VLAN khác)"""
    if type_ == "route":
        old, new = ({(k, _norm(x)) for k in ("lans", "vlans") for x in p.get(k) or []} for p in (params, got))
        return bool(old) and not old <= new
    if type_ == "sdwan" and not {f"CN{int(m.group(1))}" for m in SITE_RE.finditer(t)} <= {params.get("site"), params.get("peer")}:
        return True
    return any(got.get(k) and params.get(k) and k not in missing and _norm(got[k]) != _norm(params[k]) for k in OWN_KEYS)


def new_request(text, pending):
    """Tin nhắn là một yêu cầu mới chứ không phải câu trả lời cho câu hỏi trước (câu tự đủ nghĩa và khác việc đang hỏi)"""
    type_, params, missing = _asked(pending)
    t = plain(text)
    if type_ and any(rx.search(t) and type_ not in kinds for rx, kinds in HEADS):
        return True
    if type_ == "sdwan" and _clashes(type_, params, missing, {}, t) and "site" not in missing:
        return True
    try:
        kind, got = zoneban.zone_block(text) or parse(text)
    except removal.Unsure:
        return True
    except IntentError:
        return False
    if kind != type_ and not any({kind, type_} <= same for same in SAME_KIND):
        return kind not in ACTION_NEED or bool(positions(t, ACTION_NEED[kind]))
    return _clashes(type_, params, missing, got, t)


def missing_of(pending):
    """Các phần còn thiếu mà câu hỏi trước đang chờ"""
    return _asked(pending)[2]


def ask_again(pending, ctx, suggest=None):
    """Câu trả lời có phần loại trừ: hỏi lại đúng phần còn thiếu, giữ nguyên việc đang dở"""
    type_, params, missing = _asked(pending)
    q, choices = question(type_, params, missing, ctx, suggest)
    return _reply("ask", f"{EXCEPT_NOTE} {q}", choices=choices, pending=pending)


def wan_options(text, params):
    """Câu SD-WAN nhắc đường WAN mà intent không dùng tới: các cách hiểu để hỏi lại [(nhãn, params)]."""
    t = plain(text or "")
    pref = params.get("preferred")
    if not pref or positions(t, ALL_LINKS_WORDS):
        return []
    used = {pref, params.get("fallback"), *(params.get("balance") or [])}
    gone = left_paths(t)
    extra = [w for w in _wans(t) if w not in used and not set(positions(t, WAN_WORDS[w])) <= gone]
    if not extra:
        return []
    names = " + ".join(WAN_LABELS[w] for w in [pref, *(params.get("balance") or []), *extra])
    out = [(f"Chia tải {names}", {**params, "balance": list(dict.fromkeys([*(params.get("balance") or []), *extra]))})]
    if params.get("fallback") is None and len(extra) == 1:
        out.append((f"{WAN_LABELS[extra[0]]} làm dự phòng", {**params, "fallback": extra[0]}))
    out.append((f"Bỏ {', '.join(WAN_LABELS[w] for w in extra)}, giữ như đã hiểu", dict(params)))
    return out


def _reply(kind, text, **kw):
    """Một lượt trả lời của ô chat"""
    return {"kind": kind, "text": text, "choices": kw.pop("choices", []), "pending": kw.pop("pending", None), **kw}


def invalid(message, choices=()):
    """Lượt trả lời không hợp lệ kèm lý do (và gợi ý sửa nếu có)"""
    text = message if message.startswith("Không hợp lệ") else f"Không hợp lệ: {message}"
    return _reply("invalid", text, choices=list(choices))


def ask(type_, params, missing, ctx, suggest=None):
    """Hỏi lại phần còn thiếu; lượt sau gửi kèm pending để hệ thống điền vào đúng intent đang dở"""
    q, choices = question(type_, params, missing, ctx, suggest)
    pending = {"mode": "fill", "type": type_, "params": params, "missing": list(missing)}
    return _reply("ask", q, choices=choices, pending=pending)


def _pick(label, type_, params, source="choose"):
    """Nút chọn mang sẵn kết quả hiểu câu (bấm là xem trước, không gọi lại bộ hiểu câu)"""
    return {"label": label, "send": sentence(type_, params), "parsed": {"type": type_, "params": params}, "source": source}


def from_error(e, ctx):
    """Lỗi 400 của bước xem trước -> lượt trả lời: hỏi lại (thiếu / chưa chắc), không hợp lệ, hoặc lỗi hệ thống."""
    extra = e.extra or {}
    msg = str(e.detail)
    if extra.get("ask"):
        a = extra["ask"]
        return ask(a["type"], a["params"], a["missing"], ctx, (a.get("suggest") or {}).get("vlan_id"))
    if extra.get("choose"):
        opts = extra["choose"].get("options") or []
        choices = [{**_pick(f"{o['source']}: {o['summary']}" if len(opts) > 1 and o.get("source") else o["summary"], o["type"], o["params"]),
                    "send": o["text"]} for o in opts]
        return _reply("ask", msg, choices=choices)
    if extra.get("parts"):
        choices = [{"label": p, "send": p} for p in extra["parts"]]
        head = f"{msg} " if extra.get("one_by_one") else f"Bạn nhập {len(choices)} lệnh trong một lần. "
        return _reply("ask", head + "Bấm từng lệnh để làm lần lượt.", choices=choices)
    if "place" in extra:
        return _reply("ask", msg, choices=extra["place"])
    if msg.startswith(("Chưa dịch được", "Chưa phân rã được")):
        return _reply("error", msg)
    return invalid(msg)


def from_preview(a, text=None):
    """Kết quả xem trước -> lượt trả lời: không hợp lệ (kèm gợi ý sửa), hỏi lại khi câu SD-WAN mơ hồ, hoặc sẵn sàng áp dụng"""
    if a["errors"]:
        fixes = [f for f in a.get("fixes") or [] if not f.get("edit_id")]
        choices = [{**_pick(f["title"], f["type"], f["params"], "fix"), "send": f["text"], "hint": f["text"]} for f in fixes]
        return {**invalid(" ".join(a["errors"]), choices), "fixes": a.get("fixes") or []}
    understood = a.get("understood") or {"type": a["type"], "params": a["params"]}
    if text and understood["type"] == "sdwan":
        opts = wan_options(text, understood["params"])
        if opts:
            wans = ", ".join(WAN_LABELS[w] for w in _wans(plain(text)))
            q = f"Câu nhắc {wans} nhưng chưa rõ dùng các đường này thế nào. Bạn muốn:"
            return _reply("ask", q, choices=[_pick(label, "sdwan", p) for label, p in opts])
    nlu = a.get("nlu") or {}
    if nlu.get("fallback"):
        understood = {**understood, "nlu": {k: nlu[k] for k in FALLBACK_KEYS if nlu.get(k)}}
    head = "Đang dùng bộ dự phòng (học máy) vì không dùng được LLM. " if nlu.get("fallback") else ""
    return _reply("ready", f"{head}Mình hiểu: {a['summary']}.", preview=a, parsed=understood, confirm=a.get("confirm") or [])


def from_plan(plan, text, ctx):
    """Kế hoạch nhiều intent -> lượt trả lời; bước đầu tiên còn thiếu thông tin thì hỏi luôn"""
    steps, items = plan["steps"], plan["items"]
    body = {"steps": steps, "items": items, "ok": plan["ok"], "total": plan["total"], "text": text, "by": plan.get("by") or "điền thêm trong ô chat",
            "confirm": plan.get("confirm") or [], "fallback": bool(plan.get("fallback"))}
    k = first_missing(items)
    head = ("Đang dùng bộ dự phòng (học máy) vì không dùng được LLM. " if plan.get("fallback") else "") + (
        f"Mình tách thành {len(steps)} bước, làm theo thứ tự dưới đây.")
    if k is None:
        return _reply("plan", head, plan=body)
    it = items[k]
    q, choices = question(it["type"], it["params"], it["missing"], ctx)
    return _reply("plan", f"{head} Bước {k + 1} còn thiếu thông tin. {q}", plan=body, choices=choices,
                  pending={"mode": "plan", "items": items, "text": text, **({"llm_error": plan["llm_error"]} if plan.get("fallback") else {})})


def readable(text):
    """Bộ quy tắc đọc câu này ra một intent cụ thể không"""
    try:
        return bool(zoneban.zone_block(text) or parse(text))
    except IntentError:
        return False


def ask_goal(goal, need, spots, strange, zones, note="", guess=None):
    """Hỏi lại phần còn thiếu của câu nêu mục tiêu (hoặc xin xác nhận mục tiêu LLM đoán), kèm nút chọn"""
    q, choices = goals.question(goal, need, spots, strange, zones, guess)
    return _reply("ask", f"{note} {q}" if note else q, choices=[{**c, "source": "choose"} for c in choices], pending={"mode": "goal", "goal": goal, "need": need})


def from_split(p, text, got):
    """Câu đặt chính sách SD-WAN cho một nơi đang dùng chung chính sách với nơi khác -> lượt trả lời với các phương án để chọn"""
    return _reply("goal", f"{got['label']} ở {got['at']} đang dùng chung chính sách với {got['other']} (intent #{got['id']}). Bạn muốn làm gì với {got['other']}?",
                  goal={"goal": {"goal": SPLIT, "params": p, "text": text}, "sentence": text, "options": got["options"]})


def from_goal(goal, got, note=""):
    """Kết quả lập kế hoạch cho một mục tiêu -> lượt trả lời: đã đạt, không làm được, hoặc các phương án để chọn"""
    said = goals.sentence(goal)
    head = f"{note} " if note else ""
    if got.get("met"):
        return _reply("info", f"{head}Mục tiêu \"{said}\" đã đạt, không cần tạo thêm intent. {got['met']}")
    if got.get("error"):
        return invalid(f"{head}Chưa làm được mục tiêu \"{said}\": {got['error']}")
    if got.get("pick"):
        return _reply("ask", f"{head}{got['pick']}", choices=[_pick(label, t, p) for label, t, p in got["choices"]])
    n = len(got["options"])
    text = f"{head}Mình hiểu mục tiêu: {said}. " + (f"Có {n} phương án, ảnh hưởng ít máy nhất đứng trước." if n > 1 else "Có một phương án.")
    return _reply("goal", text + (f" {got['note']}" if got.get("note") else ""), goal={"goal": goal, "sentence": said, "options": got["options"]})


def _clean_allow(params):
    """Tham số intent cho phép gửi lên từ trình duyệt -> params đúng khuôn của parser quy tắc (src, dst, site, service, only, deny)"""
    side = {k: params[k].strip() if isinstance(params.get(k), str) else None for k in ("src", "dst")}
    if not side["src"] or not side["dst"]:
        raise IntentError(ERR_ALLOW_SIDES)
    site, service = params.get("site"), params.get("service")
    if site is not None and not (isinstance(site, str) and site.strip()):
        raise IntentError("Dữ liệu intent gửi lên không hợp lệ: site của intent cho phép phải là tên site.")
    if service is not None and service not in SERVICE_WORDS:
        raise IntentError(f"Dữ liệu intent gửi lên không hợp lệ: dịch vụ {service!r} không nằm trong danh sách hỗ trợ.")
    return {**side, "site": site.strip() if site else None, "service": service, "only": params.get("only") is True and params.get("deny") is not True,
            **({"deny": True} if params.get("deny") is True else {})}


def _clean_nlu(parsed):
    """Dấu dự phòng (LLM không dùng được) đi kèm kết quả hiểu câu của trình duyệt: giữ lại để lúc lưu vẫn bắt xác nhận"""
    nlu = parsed.get("nlu")
    if not (isinstance(nlu, dict) and nlu.get("fallback") is True):
        return {}
    return {"nlu": {k: (True if k == "fallback" else str(nlu[k])[:200]) for k in FALLBACK_KEYS if nlu.get(k)}}


def clean(parsed):
    """Kết quả hiểu câu gửi lên từ trình duyệt -> kiểm lại khuôn bằng bộ chuẩn hóa của LLM (thiếu -> NeedInfo, sai -> IntentError)"""
    if not (isinstance(parsed, dict) and isinstance(parsed.get("type"), str) and isinstance(parsed.get("params"), dict)):
        raise IntentError("Dữ liệu intent gửi lên không đúng khuôn.")
    if not isinstance(parsed["params"].get("sla") or {}, dict):
        raise IntentError("Dữ liệu intent gửi lên không hợp lệ: sla phải là một bảng latency, jitter, loss.")
    if parsed["type"] == "allow":
        return {"type": "allow", "params": _clean_allow(parsed["params"])}
    if parsed["type"] == "remove":
        return {"type": "remove", "params": removal.clean(parsed["params"])}
    try:
        t, p = to_intent(_flat(parsed["type"], parsed["params"]))
    except NeedInfo:
        raise
    except LLMError as e:
        raise IntentError(f"Dữ liệu intent gửi lên không hợp lệ: {e}.") from None
    return {"type": t, "params": p, **_clean_nlu(parsed)}


def clean_items(items):
    """Các bước kế hoạch gửi lên từ trình duyệt -> kiểm lại từng bước như clean()."""
    out = []
    for it in items:
        if "error" in it:
            out.append({"error": str(it["error"])[:300]})
            continue
        try:
            out.append(clean(it))
        except NeedInfo as e:
            out.append({"type": e.type, "params": e.params, "missing": e.missing, "message": str(e)})
        except IntentError as e:
            out.append({"error": str(e)})
    return out


def first_missing(items):
    """Vị trí bước đầu tiên còn thiếu thông tin trong kế hoạch"""
    return next((k for k, it in enumerate(items) if it.get("missing")), None)


def valid_pending(p):
    """pending gửi lên từ trình duyệt có đúng khuôn không (chỉ nhận đúng dạng hệ thống đã trả)."""
    if not isinstance(p, dict):
        return False
    if p.get("mode") == "fill":
        return isinstance(p.get("type"), str) and isinstance(p.get("params"), dict) and isinstance(p.get("missing"), list)
    if p.get("mode") == "plan":
        items = p.get("items")
        return isinstance(items, list) and 0 < len(items) <= 20 and all(isinstance(i, dict) for i in items)
    if p.get("mode") == "goal":
        return goals.clean(p.get("goal")) is not None and p.get("need") in ("goal", "zone", "app", "site")
    return False
