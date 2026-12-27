import copy

from ...ai import settings as ai
from ...assurance.compliance import plan_checks
from ...errors import IBNError
from ...intent import TYPE_LABELS, allow_side, allow_verb, side, summarize
from ..orchestration.orchestrator import translate
from ..planning.planner import preview_commands
from ..translation import critical, repair, sdwan
from ..translation.normalize import auto_vlan, normalize
from ..translation.policy import merge_lan, pin_addresses
from ..translation.validation import check
from . import backcheck, limits, places, removal, screen, zoneban
from .llm import NeedInfo, context_of
from .nlu import segment
from .parser import OUT_OF_SCOPE, IntentError, lan_text, parse, split_intents
from .understand import BAN_TYPES, FALLBACK_LABEL, SUPPORTED, engine, understand

MAX_LEN = 300
MAX_LEN_MANY = 600
EXTRA_LABELS = {"lan_add": "Thêm vào LAN", "lan_delete": "Xóa LAN", "remove": "Gỡ bỏ"}
SOURCES = {"llm": "LLM", "ml": "Học máy", "rule": "Quy tắc", "agreed": "Quy tắc + Học máy"}
MIXED_PLAN = "Kế hoạch nhiều việc không nhận việc gỡ bỏ: hãy nhập riêng câu gỡ bỏ."
LLM_REMOVES = "LLM hiểu có việc xóa LAN nhưng câu không nói xóa / gỡ, nên bỏ qua bước này. Muốn xóa thì nhập riêng câu xóa."


def _split_ml(text):
    """SL02: các câu con theo mô hình ranh giới; MỌI câu con phải tự đứng được thành một intent đủ tham số"""
    if not ai.on("SL02"):
        return []
    segs = segment.split(text, ai.get("SL02", "min_conf", 0.6))
    if len(segs) < 2:
        return []
    for s in segs:
        try:
            parse(s["text"])
        except IntentError:
            return []
    return [s["text"] for s in segs]


def _screen(text):
    """SL01: (kết quả bộ lọc | None, thông báo chặn | None)."""
    if not ai.on("SL01"):
        return None, None
    r = screen.screen(text)
    if r is None:
        return None, None
    try:
        parse(text)
        parses, rule_msg = True, None
    except IntentError as e:
        parses, rule_msg = False, (str(e) if str(e) in OUT_OF_SCOPE else None)
    msg = screen.verdict(r, ai.get("SL01", "min_conf", 0.9), parses, rule_msg, SUPPORTED)
    r["blocked"] = bool(msg)
    return r, msg


def option_of(type_, params, source):
    """Một cách hiểu câu để người dùng chọn (SL03): câu chuẩn (bấm thì phân tích lại câu đó), tóm tắt, nguồn."""
    if type_ in EXTRA_LABELS:
        label, summary = EXTRA_LABELS[type_], backcheck.canonical(type_, params)
    else:
        label = TYPE_LABELS.get(type_, type_)
        try:
            unset = type_ == "lan" and params.get("vlan_id") is None
            summary = backcheck.canonical(type_, params) if unset else summarize(type_, params)
        except (KeyError, TypeError, AttributeError):
            summary = backcheck.canonical(type_, params)
    return {"type": type_, "type_label": label, "params": params, "summary": summary,
            "text": backcheck.canonical(type_, params), "source": SOURCES.get(source, source)}


def _confidence_gate(type_, params, nlu):
    """SL03: độ tin cậy dưới ngưỡng và có cách hiểu khác -> lỗi 400 kèm các phương án để người dùng chọn."""
    conf, alts = nlu.get("confidence"), nlu.get("alternatives") or []
    if nlu.get("parser") != "llm" or conf is None or not alts or conf >= ai.get("SL03", "min_conf", 0.6):
        return
    options = [option_of(type_, params, "llm")] + [option_of(a["type"], a["params"], a.get("source")) for a in alts]
    why = []
    if nlu.get("votes"):
        why.append(f"LLM đồng ý {nlu['votes']['agree']}/{nlu['votes']['k']} lần")
    so = nlu.get("second_opinion")
    if so and not so.get("agree"):
        why.append("học máy hiểu khác" if so.get("type") else "học máy coi câu là ngoài phạm vi")
    raise IBNError(400, f"Hệ thống chưa chắc đã hiểu đúng câu này (độ tin cậy {conf:.0%}"
                        + (f"; {', '.join(why)}" if why else "") + "). Chọn cách hiểu đúng ý bạn, hoặc viết lại câu rõ hơn.",
                   {"choose": {"options": options[:4], "confidence": conf, "nlu": nlu}})


def _review(text, type_, params, nlu):
    """SL04 + SL05: (kết quả kiểm nghĩa | None, các điểm cần người dùng xác nhận, cảnh báo thêm)."""
    bc = backcheck.check(text, type_, params) if ai.on("SL04") and type_ != "remove" else None
    confirm, warnings = [], []
    if nlu.get("fallback"):
        confirm.append({"kind": "fallback", "text": fallback_text(nlu)})
    if bc:
        for i in bc["issues"]:
            if i["kind"] in backcheck.CONFIRM_KINDS:
                confirm.append({"kind": i["kind"], "text": f"Kiểm nghĩa ({i['kind_text']}): {i['text']}"})
            else:
                warnings.append(f"Kiểm nghĩa ({i['kind_text']}): {i['text']}.")
        if bc["score"] is not None and bc["score"] < ai.get("SL04", "min_score", 0.5) and not bc["issues"]:
            score = f"{bc['score']:.2f}".replace(".", ",")
            warnings.append(f"Kiểm nghĩa: câu chuẩn hệ thống hiểu (\"{bc['canonical']}\") khác nhiều câu bạn gõ "
                            f"(điểm khớp {score}) — hãy đọc lại phần \"Hiểu là\".")
    for link in nlu.get("linked") or []:
        score = f"{link['score']:.2f}".replace(".", ",")
        confirm.append({"kind": "linked", "text": f"Hiểu \"{link['mention']}\" là {link['label']} (độ giống {score})", **link})
    return bc, confirm, warnings


def find_lan(intents, name):
    """Intent LAN theo tên (không phân biệt hoa thường)"""
    return next((i for i in intents if i["type"] == "lan" and i["params"]["name"].casefold() == name.casefold()), None)


def fallback_text(nlu):
    """Lời nhắc xác nhận khi câu do bộ hiểu câu dự phòng đọc"""
    return (f"Không dùng được LLM ({nlu.get('llm_error') or 'không rõ lý do'}), câu này do bộ dự phòng (học máy) đọc nên có thể sai: "
            "hãy đọc kỹ cách hệ thống hiểu trước khi áp dụng")


def _users_of(target, intents):
    """Các intent định tuyến / chặn đang dùng LAN hoặc VLAN của intent sắp gỡ"""
    p, out = target["params"], []
    for i in intents:
        q = i["params"]
        if not i["enabled"] or i["id"] == target["id"] or i["type"] not in ("route", "acl"):
            continue
        lans = [str(n).casefold() for n in (q.get("lans") if i["type"] == "route" else [q.get("src"), q.get("dst")]) or [] if n]
        vlans = (q.get("vlans") if i["type"] == "route" else [q.get("src_vlan"), q.get("dst_vlan")]) or []
        if (target["type"] == "lan" and p["name"].casefold() in lans) or p.get("vlan_id") in vlans:
            out.append(i)
    return out


def _removal_errors(target, intents, after):
    """Gỡ xong mà intent khác không còn dịch được thành cấu hình -> nói rõ intent nào đang dùng phần bị gỡ"""
    try:
        translate(after)
    except IBNError as e:
        users = _users_of(target, intents)
        if not users:
            return [str(e.detail)]
        listed = "; ".join(f"#{i['id']} ({summarize(i['type'], i['params'])})" for i in users)
        return [f"Chưa gỡ được intent #{target['id']} vì intent {listed} đang dùng nó: gỡ intent đó trước."]
    return []


def _withdraw(text, target, intents, topo):
    """Kết quả phân tích của câu xóa cả một intent: cho biết thiết bị nào bị gỡ, host nào trở về như cũ."""
    p = target["params"]
    after = [i for i in intents if i["id"] != target["id"]]
    return {
        "op": "delete", "target": target["id"], "text": text, "type": target["type"], "type_label": TYPE_LABELS[target["type"]],
        "params": p, "summary": f"Xóa intent #{target['id']}: {summarize(target['type'], p)}",
        "errors": _removal_errors(target, intents, after), "warnings": removal.effects(target, None), "commands": [], "checks": [],
        "network": False, "critical": critical.confirmations(target["type"], None, intents, topo, p),
    }


def _choice_error(e, intents, topo, scr=None):
    """Câu chưa đủ chắc (Unsure) -> lỗi 400 kèm các cách hiểu để người dùng chọn, hoặc các câu tách ra để nhập từng việc"""
    options = [o if isinstance(o, dict) else option_of(o[0], o[1], o[2] if len(o) > 2 else "rule") for o in e.options]
    options += removal.options_of(e.spec, intents, topo)
    extra = {"screen": scr} if scr else {}
    if e.parts:
        extra.update(parts=e.parts, split_by="quy tắc (từng việc một)", one_by_one=True)
    if options:
        extra["choose"] = {"options": options[:4]}
    return IBNError(400, str(e), extra or None)


def _ask_place(message, where, spots, scr=None):
    """Câu nhắc địa điểm không tra ra đúng một chi nhánh -> hỏi lại kèm nút chọn, không tự áp cho mọi chi nhánh"""
    if message:
        raise IBNError(400, message, {"screen": scr, "place": places.options(where, spots)})


def _remove(text, params, intents, topo, scr):
    """Câu gỡ bỏ -> (yêu cầu gỡ đã chỉ đúng intent, intent, tham số mới | None khi xóa cả intent)"""
    try:
        target, change = removal.find(params, intents, topo)
    except removal.Unsure as e:
        raise _choice_error(e, intents, topo, scr) from None
    return {"id": target["id"], **change}, target, removal.apply(target, change)


def parsed_of(a):
    """Kết quả bước hiểu câu của một lần analyze (loại, tham số trước chuẩn hóa, bộ hiểu câu) để lưu kèm yêu cầu chờ duyệt."""
    src = a.get("nlu") or {}
    nlu = {k: src[k] for k in ("parser", "label", "provider", "model", "fallback", "llm_error") if src.get(k)}
    return {"type": a["understood"]["type"], "params": copy.deepcopy(a["understood"]["params"]), "nlu": nlu}


def analyze(text, intents, self_id=None, topo=None, opts=None):
    """Phân tích đầy đủ một câu intent."""
    opts = opts or {}
    commit = bool(opts.get("commit"))
    text = (text or "").strip()
    if not text:
        raise IBNError(400, "Chưa nhập câu intent.")
    if len(text) > MAX_LEN:
        raise IBNError(400, f"Câu intent quá dài (tối đa {MAX_LEN} ký tự).")
    spots = (topo or {}).get("places") or {}
    where = places.read(text, spots)
    read = where["text"]
    said = (removal.read(read) or {}).get("kind")
    parts, split_by = split_intents(text), "quy tắc (xuống dòng, dấu chấm phẩy, gạch đầu dòng, đánh số)"
    if not parts and said in (None, "ban"):
        parts, split_by = _split_ml(text), "mô hình tách câu (SL02)"
    if parts:
        listed = "; ".join(f'{k}) "{x}"' for k, x in enumerate(parts, 1))
        raise IBNError(400, f"Đã nhập {len(parts)} intent trong một lần. Mỗi lần chỉ nhập một intent, hãy nhập lần lượt: {listed}.",
                       {"parts": parts, "split_by": split_by, **({"one_by_one": True} if removal.one_by_one(parts) else {})})
    scr, blocked = _screen(read)
    if blocked and (scr["label"] == "nghi_van" or said not in ("remove", "keep", "mixed")):
        raise IBNError(400, blocked, {"screen": scr})
    parsed = opts.get("parsed") if commit or opts.get("reuse") else None
    if not (isinstance(parsed, dict) and isinstance(parsed.get("params"), dict)
            and (parsed.get("type") in TYPE_LABELS or parsed.get("type") in EXTRA_LABELS)):
        parsed = None
    try:
        if parsed:
            info = parsed.get("nlu") if isinstance(parsed.get("nlu"), dict) else {}
            type_, params, nlu = parsed["type"], copy.deepcopy(parsed["params"]), {**info, "reused": True}
        else:
            kw = {"votes": 1} if commit else {}
            _ask_place(places.question(where, spots), where, spots, scr)
            type_, params, nlu = understand(read, context=context_of(intents, topo), **kw)
            _ask_place(places.hub_only(where, spots, type_, params), where, spots, scr)
            if where["found"]:
                nlu["note"] = " ".join(x for x in (nlu.get("note"), places.note(where)) if x)
    except NeedInfo as e:
        ask = {"type": e.type, "params": e.params, "missing": e.missing}
        if "vlan_id" in e.missing:
            ask["suggest"] = {"vlan_id": auto_vlan(intents, self_id, topo)}
        raise IBNError(400, str(e), {"ask": ask, **({"screen": scr} if scr else {})})
    except removal.Unsure as e:
        raise _choice_error(e, intents, topo, scr) from None
    except IntentError as e:
        raise IBNError(400, str(e), {"screen": scr} if scr else None)
    if scr:
        nlu["screen"] = scr
    if not commit and not opts.get("chosen"):
        _confidence_gate(type_, params, nlu)
    before = None
    if type_ == "remove":
        if self_id:
            raise IBNError(400, "Câu này là yêu cầu gỡ bỏ, không phải nội dung mới của intent đang sửa. Muốn xóa intent thì bấm nút Xóa; "
                                "muốn gỡ một phần thì nhập câu này ở ô tạo intent.")
        params, before, left = _remove(read, params, intents, topo, scr)
    understood = {"type": type_, "params": copy.deepcopy(params)}
    bc, confirm, more_warn = _review(read, type_, params, nlu)
    op, target, warnings = "create", None, list(more_warn)

    if type_ == "remove":
        if left is None:
            w = _withdraw(text, before, intents, topo)
            return {**w, "warnings": w["warnings"] + warnings, "nlu": nlu, "understood": understood, "backcheck": bc,
                    "confirm": confirm + w.pop("critical")}
        warnings += removal.effects(before, left, intents)
        op, target, type_, params, self_id = "update", before["id"], before["type"], left, before["id"]
        text = intent_text(type_, params)
    if type_ in ("lan_add", "lan_delete"):
        if self_id:
            raise IBNError(400, 'Khi sửa intent, hãy viết câu tạo LAN đầy đủ (ví dụ "Tạo LAN KeToan 192.168.10.0/24 cho h1, h2").')
        lan = find_lan(intents, params["name"])
        if not lan:
            raise IBNError(400, f"Không có LAN tên {params['name']}.")
        if type_ == "lan_delete":
            w = _withdraw(text, lan, intents, topo)
            return {**w, "warnings": w["warnings"] + warnings, "nlu": nlu, "understood": understood, "backcheck": bc,
                    "confirm": confirm + w.pop("critical")}
        before = lan
        params, merged_warn = merge_lan(lan["params"], params)
        warnings += merged_warn
        op, target, type_, self_id = "update", lan["id"], "lan", lan["id"]
        text = lan_text(params)

    warnings += normalize(type_, params, intents, self_id, topo)
    errors, more = check(type_, params, intents, topo, self_id)
    warnings += more
    errors += limits.unmet(read, type_, params, topo) if understood["type"] != "remove" else []
    item = {"id": self_id or 0, "text": text, "type": type_, "params": params, "enabled": True}
    others = [i for i in intents if i["id"] != self_id]
    before = before or next((i for i in intents if i["id"] == self_id), None)
    if type_ == "lan" and not errors:
        params = item["params"] = pin_addresses(params, before["params"] if before and before["type"] == "lan" else None)
    old = before["params"] if before and before["type"] == type_ and before["enabled"] else None
    confirm = confirm + critical.confirmations(type_, params, others + [item], topo, old)
    if understood["type"] == "remove" and not errors and before["enabled"]:
        errors = _removal_errors(before, intents, others + [item])
    summary = summarize(type_, params)
    return {
        "op": op,
        "target": target,
        "text": text,
        "type": type_,
        "type_label": TYPE_LABELS[type_],
        "params": params,
        "summary": f"Sửa intent #{target}: {summary}" if op == "update" else summary,
        "errors": errors,
        "warnings": warnings,
        "commands": preview_commands(item, topo, others + [item]),
        "checks": plan_checks(item, others + [item], list(topo["hosts"]) if topo else None, topo),
        "network": bool(topo and any(h["port"] for h in topo["hosts"].values())),
        "nlu": nlu,
        "understood": understood,
        "backcheck": bc,
        "confirm": confirm,
    }


ORDER = {"lan": 0, "vlan": 0, "lan_add": 1, "route": 2, "acl": 3, "block": 3, "allow": 3, "qos": 4, "sdwan": 5, "lan_delete": 6}


def _decompose_items(text, intents, topo):
    """Câu -> [{type, params} | {type, params, missing, message} | {error}]"""
    mode, lost = None, None
    if engine() == "llm":
        from . import llm
        try:
            return llm.decompose(text, context_of(intents, topo)), "LLM", None
        except llm.LLMError as e:
            mode, lost = "ml", str(e)
    parts = split_intents(text) or [s["text"] for s in segment.split(text, 0.3) or []] or [text]
    out = []
    for p in parts:
        try:
            t, prm, _ = understand(p, mode, context=context_of(intents, topo))
            out.append({"type": t, "params": prm})
        except NeedInfo as e:
            out.append({"type": e.type, "params": e.params, "missing": e.missing, "message": str(e)})
        except IntentError as e:
            out.append({"error": f"\"{p}\": {e}"})
    return out, "dự phòng: tách câu + học máy" if lost else "tách câu + bộ hiểu câu", lost


def analyze_many(text, intents, topo=None):
    """CD01 — câu nghiệp vụ -> kế hoạch nhiều intent kỹ thuật theo thứ tự phụ thuộc"""
    text = (text or "").strip()
    if not text:
        raise IBNError(400, "Chưa nhập câu.")
    if len(text) > MAX_LEN_MANY:
        raise IBNError(400, f"Câu quá dài (tối đa {MAX_LEN_MANY} ký tự).")
    spots = (topo or {}).get("places") or {}
    where = places.read(text, spots)
    scr, blocked = _screen(where["text"])
    if scr and scr["label"] == "nghi_van" and blocked:
        raise IBNError(400, blocked, {"screen": scr})
    bans = _plan_guard(where["text"], intents, topo, scr)
    _ask_place(places.question(where, spots), where, spots, scr)
    items, how, lost = _decompose_items(where["text"], intents, topo)
    items = [{"error": LLM_REMOVES} if it.get("type") == "lan_delete" else it for it in items]
    made = sum(1 for it in items if it.get("type") in BAN_TYPES or "error" in it)
    if made < bans:
        raise IBNError(400, f"Câu có {bans} việc \"không cho\" (chặn) nhưng chỉ hiểu ra {made} việc chặn. Hãy nhập từng việc một.",
                       {"parts": removal.split(text), "one_by_one": True})
    plan = {"text": text, **plan_items(items, intents, topo), "by": how, "screen": scr}
    return mark_fallback(plan, lost) if lost else plan


def mark_fallback(plan, err):
    """Đánh dấu kế hoạch do bộ dự phòng đọc: hiện ở cả kế hoạch lẫn từng bước, để lúc lưu từng bước vẫn bắt xác nhận"""
    plan.update(fallback=True, llm_error=err)
    plan["confirm"] = [{"kind": "fallback", "text": fallback_text(plan)}, *plan["confirm"]]
    for s in plan["steps"]:
        if s.get("understood"):
            s["understood"]["nlu"] = {"parser": "ml", "label": FALLBACK_LABEL, "fallback": True, "llm_error": err}
    return plan


def _plan_guard(text, intents, topo, scr):
    """Câu nhiều việc có ý gỡ bỏ / phủ định thì không cho LLM phân rã, trả lại để nhập từng việc; chỉ có "không cho" thì trả số việc phải ra chặn"""
    both = zoneban.steps_of(text)
    if both:
        raise _choice_error(zoneban.ask_two_way(both), intents, topo, scr)
    try:
        limits.guard(text, removing=True)
    except removal.Unsure as e:
        raise _choice_error(e, intents, topo, scr) from None
    except IntentError as e:
        raise IBNError(400, str(e), {"screen": scr} if scr else None) from None
    rd = removal.read(text)
    if not rd:
        return 0
    if rd["kind"] == "ban" or rd.get("bans"):
        return rd.get("bans") or 1
    if rd["kind"] == "remove":
        raise IBNError(400, "Câu này là một việc gỡ bỏ, không phân rã thành kế hoạch. Hãy nhập ở ô intent.",
                       {"parts": [text.strip()], "one_by_one": True})
    try:
        removal.request(rd)
    except removal.Unsure as e:
        raise _choice_error(e, intents, topo, scr) from None
    return 0


def plan_items(items, intents, topo=None):
    """Các intent đã hiểu -> kế hoạch theo thứ tự phụ thuộc, mỗi bước kiểm tra trên cấu hình sau các bước trước"""
    items = sorted(items, key=lambda it: ORDER.get(it.get("type"), 9) if "error" not in it else 10)
    work = copy.deepcopy([i for i in intents])
    next_id = max([i["id"] for i in intents] + [0]) + 1000
    steps = []
    for it in items:
        if "error" in it:
            steps.append({"error": it["error"]})
            continue
        t, p = it["type"], copy.deepcopy(it["params"])
        if t == "remove":
            steps.append({"error": MIXED_PLAN})
            continue
        understood = {"type": t, "params": copy.deepcopy(p)}
        label = EXTRA_LABELS.get(t) or TYPE_LABELS.get(t, t)
        if it.get("missing"):
            steps.append({"type": t, "type_label": label, "params": p, "missing": it["missing"], "message": it["message"],
                          "text": backcheck.canonical(t, p), "errors": [], "warnings": []})
            continue
        sid, warn, add_text, old = None, [], None, None
        if t in ("lan_add", "lan_delete"):
            lan = find_lan(work, p["name"])
            if not lan:
                steps.append({"type": t, "type_label": label, "params": p, "text": backcheck.canonical(t, p),
                              "errors": [f"Không có LAN tên {p['name']}."], "warnings": []})
                continue
            if t == "lan_delete":
                work = [i for i in work if i["id"] != lan["id"]]
                steps.append({"type": t, "type_label": label, "params": p, "text": f"Xóa LAN {lan['params']['name']}",
                              "summary": f"Xóa intent #{lan['id']}: {summarize('lan', lan['params'])}", "errors": [], "warnings": [],
                              "understood": understood})
                continue
            add_text, old = backcheck.canonical("lan_add", p), lan["params"]
            p, warn = merge_lan(lan["params"], p)
            sid, t = lan["id"], "lan"
        warn += normalize(t, p, work, sid, topo)
        errors, more = check(t, p, work, topo, sid)
        text_i = add_text or intent_text(t, p)
        steps.append({"type": t, "type_label": TYPE_LABELS.get(t, t), "params": p,
                      "summary": (f"Sửa LAN {p['name']}: " if sid else "") + summarize(t, p),
                      "text": text_i, "errors": errors, "warnings": warn + more, "understood": understood,
                      "confirm": critical.confirmations(t, p, work, topo, old)})
        if not errors:
            if sid:
                work = [{**i, "params": p} if i["id"] == sid else i for i in work]
            else:
                work.append({"id": next_id, "text": text_i, "type": t, "params": p, "enabled": True})
                next_id += 1
    ok = sum(1 for s in steps if not s.get("error") and not s.get("missing") and not s.get("errors"))
    return {"steps": steps, "ok": ok, "total": len(steps), "items": items, "confirm": [c for s in steps for c in s.get("confirm") or []]}


SERVICE_TEXT = {"web": "web", "ssh": "ssh", "telnet": "telnet", "ping": "ping", "dns": "DNS", "ftp": "FTP",
                "rdp": "remote desktop", "smb": "chia sẻ file"}


def intent_text(type_, p):
    """Câu intent chuẩn của (type, params) — parser quy tắc đọc lại ra đúng params"""
    if type_ == "vlan":
        return f"Tạo VLAN {p['vlan_id']}" + (f" tên {p['name']}" if p.get("name") else "") + f" cho {', '.join(p['hosts'])}"
    if type_ == "lan":
        return lan_text(p)
    if type_ == "sdwan":
        return sdwan.sentence(p)
    if type_ == "qos":
        parts = [f"tối đa {p['rate']:g} Mbps" if p.get("rate") else "", f"bảo đảm {p['min']:g} Mbps" if p.get("min") else "",
                 {"high": "ưu tiên cao", "low": "ưu tiên thấp"}.get(p.get("priority"), "")]
        return f"QoS cho {', '.join(p['hosts'])}: {', '.join(x for x in parts if x)}"
    if type_ == "route":
        return "Định tuyến giữa " + " và ".join([f"LAN {n}" for n in p["lans"]] + [f"VLAN {v}" for v in p.get("vlans") or []])
    if type_ == "acl":
        svc = SERVICE_TEXT.get(p.get("service"))
        return f"Chặn {side(p, 'src')} truy cập " + (f"{svc} của " if svc else "") + side(p, "dst")
    if type_ == "allow":
        svc = SERVICE_TEXT.get(p.get("service"))
        s = f"{allow_verb(p)} {allow_side(p['src'])} truy cập "
        return s + (f"{svc} của " if svc else "") + allow_side(p["dst"]) + (f" tại {p['site']}" if p.get("site") else "")
    return f"Chặn {p['src']} truy cập {p['dst']}"


def _reads_back(text, f, intents, topo):
    """Câu đề xuất đọc lại bằng parser quy tắc (không gọi LLM) ra đúng phương án đã kiểm tra"""
    try:
        t, p = parse(text)
    except IntentError:
        return False
    target = f["target"] if f["op"] == "edit" else None
    if t == "lan_add":
        lan = find_lan([i for i in intents if i["enabled"]], p["name"])
        if not lan:
            return False
        (p, _), t, target = merge_lan(lan["params"], p), "lan", lan["id"]
    if t not in TYPE_LABELS:
        return False
    normalize(t, p, intents, target, topo)
    return t == f["type"] and p == f["params"]


def fixes(a, intents, self_id=None, topo=None, wan=None, history=(), limit=3):
    """Đề xuất cách sửa (BL01) cho kết quả analyze() còn lỗi: tối đa `limit` phương án đã kiểm tra lại"""
    if not a.get("errors") or a["op"] == "delete":
        return []
    sid = a["target"] if a["op"] == "update" else self_id
    out, seen = [], set()
    for f in repair.candidates(a["type"], a["params"], intents, topo, sid, wan):
        text = f["text"] or intent_text(f["type"], f["params"])
        if not _reads_back(text, f, intents, topo):
            continue
        edit_id = None if f["text"] else (f["target"] if f["op"] == "edit" else sid)
        if (text, edit_id) in seen:
            continue
        seen.add((text, edit_id))
        summary = summarize(f["type"], f["params"])
        target = f["target"] if f["op"] == "edit" else sid
        out.append({"text": text, "edit_id": edit_id, "title": f["title"], "why": f["why"],
                    "summary": f"Sửa intent #{target}: {summary}" if target else summary, "type": f["type"],
                    "params": f["params"], "warnings": f["warnings"], "kinds": f["kinds"], "changes": f["changes"],
                    "op": f["op"], "data": f["data"]})
    return repair.rank(out, history)[:limit]
