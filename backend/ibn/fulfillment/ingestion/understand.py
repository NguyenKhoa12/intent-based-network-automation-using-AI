
from ... import config
from . import llm, limits, only, removal, zoneban
from .nlu import decode, model
from .parser import (ERR_ALLOW, ERR_BLOCK_MANY, ERR_LAN_REMOVE, OUT_OF_SCOPE, IntentError, allow_intent, parse, plain, refused_early,
                     service_of, site_numbers)

LABELS = {"ml": "Học máy (Logistic Regression + CRF)", "rule": "Quy tắc"}
FALLBACK_LABEL = "Dự phòng: Học máy (LLM không dùng được)"
BAN_TYPES = ("block", "acl")
ERR_BAN = ('Câu này được hiểu là chặn, nhưng chưa rõ chặn ai truy cập gì. Hãy viết rõ hai máy hoặc hai LAN / VLAN, ví dụ '
           '"Chặn h1 truy cập h3" hoặc "Chặn LAN DuAn truy cập LAN ThietBi".')
BAN_NOTE = "Câu cấm hai máy liên lạc được hiểu là chặn; LLM hiểu khác nên lấy đúng hai máy câu nêu."
ALLOW_NOTE = "Câu cho phép giữa phòng ban / vùng: hiểu bằng quy tắc."
DENY_NOTE = "Câu chặn giữa phòng ban / vùng: hiểu bằng quy tắc."
SUPPORTED = ("Hiện hỗ trợ: VLAN, LAN, chặn truy cập giữa 2 host, chọn đường WAN theo ứng dụng (SD-WAN), QoS của host "
             "(tối đa, bảo đảm, ưu tiên), định tuyến giữa các LAN / VLAN, ACL giữa các LAN / VLAN trên router gateway. "
             'Ví dụ: "Tạo VLAN 120 tên DuAn cho h1, h2", "Chặn h1 truy cập h3", "Giới hạn băng thông h1 10 Mbps".')


def engine():
    """Bộ dịch câu đang dùng: llm (mặc định), hoặc ml / rule khi đặt INTENT_PARSER để kiểm thử."""
    return config.INTENT_PARSER


def _info(parser, confidence=None, note=None):
    """Thông tin bộ hiểu câu đã dùng"""
    return {"parser": parser, "label": LABELS[parser],
            "confidence": round(confidence, 4) if confidence is not None else None, "note": note}


def _rule(text, confidence=None, note=None):
    """Hiểu câu bằng quy tắc"""
    return (*parse(text), _info("rule", confidence, note))


def _ml(text):
    """Hiểu câu bằng học máy, chưa chắc thì dùng quy tắc"""
    m = model.get()
    if m is None:
        return _rule(text, note=f"Dùng quy tắc vì {model.unavailable_reason()}.")
    pred = m.predict(text)
    conf = pred["confidence"]
    if conf < config.NLU_MIN_CONFIDENCE:
        return _rule(text, conf, f"Học máy chưa chắc (độ tin cậy {conf:.0%}) nên dùng quy tắc.")
    if pred["type"] == "khac":
        try:
            parse(text)
        except IntentError as e:
            if str(e) in OUT_OF_SCOPE:
                raise
        raise IntentError(f"Câu này không thuộc loại intent nào đang hỗ trợ (học máy, độ tin cậy {conf:.0%}). {SUPPORTED}")
    try:
        type_, params = decode.build(pred["type"], pred["tokens"], pred["tags"], text)
    except IntentError as e:
        try:
            type_r, params_r = parse(text)
        except IntentError:
            raise e from None
        if type_r != pred["type"] and (pred["type"], type_r) != ("lan_add", "vlan"):
            raise
        return type_r, params_r, _info("rule", conf, f"Học máy thiếu tham số ({e}) nên dùng quy tắc.")
    return type_, params, _info("ml", conf)


def _pairs(params):
    """Tập (trường, giá trị) của tham số để so sánh hai kết quả"""
    out = set()
    for k, v in (params or {}).items():
        if isinstance(v, dict):
            out |= {(f"{k}.{kk}", float(vv)) for kk, vv in v.items() if vv is not None}
        elif isinstance(v, list):
            out |= {(k, x) for x in v}
        elif v not in (None, "", 0, False):
            out.add((k, float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else v))
    return out


def second_opinion(text, type_, params, info):
    """SL03 — ý kiến thứ hai: chạy bộ hiểu câu học máy"""
    try:
        t2, p2, i2 = _ml(text)
        op = {"parser": i2["parser"], "label": i2["label"], "type": t2, "params": p2, "confidence": i2.get("confidence")}
    except IntentError as e:
        t2, p2, op = None, None, {"parser": "ml", "label": LABELS["ml"], "type": None, "message": str(e)}
    same_type = t2 == type_
    same = same_type and _pairs(p2) == _pairs(params)
    op.update(agree=same, agree_type=same_type)
    info["second_opinion"] = op
    conf = info.get("confidence")
    if same:
        info["confidence"] = conf if conf is not None else 0.95
        return info
    cap = 0.75 if same_type else (0.6 if t2 is None else 0.5)
    info["confidence"] = round(min(conf if conf is not None else 1.0, cap), 3)
    if t2 is not None:
        alts = info.setdefault("alternatives", [])
        if not any(a["type"] == t2 and _pairs(a["params"]) == _pairs(p2) for a in alts):
            alts.append({"type": t2, "params": p2, "source": "ml"})
    return info


def _agreed(text):
    """Quy tắc và học máy hiểu câu giống hệt nhau -> (loại, tham số, độ tin cậy); khác nhau hoặc học máy chưa chắc thì None"""
    try:
        type_, params = parse(text)
        t2, p2, info = _ml(text)
    except IntentError:
        return None
    same = info["parser"] == "ml" and t2 == type_ and _pairs(p2) == _pairs(params)
    return (type_, params, info["confidence"]) if same else None


def _both_refuse(text, type_, params):
    """Quy tắc nói rõ câu chưa hỗ trợ, học máy cũng coi là ngoài phạm vi -> raise Unsure kèm cách hiểu của LLM; LLM hiểu ngược câu cho phép thành chặn thì chỉ từ chối"""
    try:
        parse(text)
        return None
    except IntentError as e:
        reason = str(e)
    if reason in (ERR_ALLOW, ERR_BLOCK_MANY) and type_ in BAN_TYPES:
        raise IntentError(reason)
    m = model.get() if reason in OUT_OF_SCOPE else None
    pred = m.predict(text) if m else None
    if pred and pred["type"] == "khac" and pred["confidence"] >= config.NLU_MIN_CONFIDENCE:
        if reason in (ERR_ALLOW, ERR_LAN_REMOVE):
            raise IntentError(reason)
        raise removal.Unsure(f"Quy tắc và học máy coi câu này là ngoài phạm vi: {reason} LLM lại hiểu như dưới đây; chỉ chọn nếu đúng ý bạn.",
                             [(type_, params, "llm")])


def _in_order(text, type_, params):
    """Chặn hai máy tác dụng như nhau ở cả hai chiều: LLM đảo nguồn và đích thì ghi lại theo thứ tự trong câu"""
    reading = removal.block_reading(text) if type_ == "block" else []
    if reading and reading[0][0] == "block" and {params["src"], params["dst"]} == {reading[0][1]["src"], reading[0][1]["dst"]}:
        return dict(reading[0][1])
    return params


def _outvote(text, given=None, said=None):
    """Quy tắc và học máy giống hệt nhau, LLM thì khác -> raise Unsure để người dùng chọn giữa các cách hiểu; không thì thôi"""
    both = _agreed(text)
    if not both:
        return
    type_, params, _ = both
    if given and given[0] == type_ and _pairs(params) <= _pairs(given[1]):
        return
    if given:
        raise removal.Unsure("Các bộ hiểu câu hiểu khác nhau: LLM một cách, quy tắc và học máy một cách. Chọn cách hiểu đúng ý bạn, hoặc viết lại "
                             "câu rõ hơn.", [(type_, params, "agreed"), (*given, "llm")])
    raise removal.Unsure(f"LLM chưa hiểu được câu này ({said}), còn quy tắc và học máy hiểu như dưới đây. Chọn nếu đúng ý bạn, hoặc viết lại "
                         "câu rõ hơn.", [(type_, params, "agreed")])


def _ban(text, given=None, err=None):
    """Câu "không cho ...": chỉ nhận cách hiểu là chặn; LLM hiểu sang việc khác thì chặn hai máy nêu rõ trong câu, còn lại hỏi lại"""
    if given and given[0] in BAN_TYPES:
        reading = removal.block_reading(text)
        if reading and reading[0][0] == given[0] and _pairs(reading[0][1]) != _pairs(given[1]) \
                and not _pairs(reading[0][1]) <= _pairs(given[1]):
            raise removal.Unsure("Câu này là chặn, nhưng các bộ hiểu câu khác nhau về ai bị chặn. Chọn cách hiểu đúng ý bạn.",
                                 [(*reading[0], "rule"), (*given[:2], "llm")])
        return None
    reading = removal.block_reading(text)
    if reading and reading[0][0] == "block" and service_of(plain(text)) is None:
        return (*reading[0], _info("rule", note=BAN_NOTE))
    if isinstance(err, llm.NeedInfo) and err.type in BAN_TYPES:
        raise err
    if reading:
        raise removal.Unsure('Câu này được hiểu là chặn; LLM lại hiểu khác nên cần bạn xác nhận. Chọn nếu đúng ý bạn, hoặc viết lại câu.',
                             [(*reading[0], "rule")])
    raise IntentError(ERR_BAN)


def _llm_failed(err):
    """Thông báo khi không dịch được câu bằng LLM"""
    return (f"Chưa dịch được câu intent: {err}. Thử viết lại câu rõ hơn; nếu câu nào cũng lỗi thì kiểm tra "
            "LLM ở trang Hệ thống › Mô hình ngôn ngữ (LLM) (nút Thử).")


def _lost_text(err):
    """Lý do không dùng được LLM: hết giờ chờ thì nói hết giờ, còn lại là mất kết nối"""
    said = str(err)
    return said[:1].upper() + said[1:] if isinstance(err, llm.LLMTimeout) else f"Mất kết nối LLM ({said})"


def _lost(text, err):
    """Không dùng được LLM: hiểu câu bằng học máy, đánh dấu dự phòng để web hiện rõ và bắt người dùng xác nhận"""
    try:
        type_, params, info = _ml(text)
    except IntentError as e:
        raise IntentError(f"{_lost_text(err)}, đang dùng học máy dự phòng: {e}") from None
    info.update(fallback=True, llm_error=str(err), label=FALLBACK_LABEL,
                note=" ".join(x for x in (f"{_lost_text(err)} nên câu này do {LABELS[info['parser']]} đọc.", info.get("note")) if x))
    return type_, params, info


def _llm_fallback(text, err):
    """LLM trả lời được nhưng sai nội dung (giá trị ngoài danh mục như ứng dụng "rdp", sai kiểu): hiểu lại bằng học máy / quy tắc, không được thì báo lỗi như cũ"""
    try:
        type_, params, info = _ml(text)
    except IntentError as e:
        if str(e) in OUT_OF_SCOPE:
            raise
        raise IntentError(_llm_failed(err)) from None
    info.update(fallback=True, llm_error=str(err), note=" ".join(
        x for x in (f"LLM trả kết quả không hợp lệ ({err}) nên câu này do {LABELS[info['parser']]} đọc.", info.get("note")) if x))
    info["label"] = FALLBACK_LABEL
    return type_, params, info


def understand(text, mode=None, context=None, votes=None, second=None):
    """Câu intent -> (type, params, info); câu gỡ bỏ / phủ định đọc riêng, không hỏi LLM, không bao giờ ra tạo / thêm / chặn / cho phép."""
    text = site_numbers(text)
    rd = removal.read(text)
    limits.guard(text, simple=(mode or engine()) != "llm", removing=bool(rd) and rd["kind"] != "ban")
    if rd and rd["kind"] != "ban":
        return removal.request(rd)
    if not rd:
        return _understand(text, mode, context, votes, second)
    try:
        type_, params, info = _understand(text, mode, context, votes, second, ban=True)
    except removal.Unsure as e:
        e.spec = e.spec or rd.get("spec")
        raise
    except IntentError as e:
        if rd.get("spec"):
            raise removal.Unsure(f"{e} Nếu ý bạn là gỡ phần đang cho phép thì cần có intent cho phép tương ứng.", spec=rd["spec"]) from None
        raise
    if type_ not in BAN_TYPES and not params.get("deny"):
        type_, params, info = _ban(text, (type_, params)) or (type_, params, info)
    if rd.get("spec"):
        raise removal.Unsure('Câu "không cho ... nữa" có thể là chặn, hoặc chỉ gỡ phần đang cho phép.', [(type_, params, info["parser"])], rd["spec"])
    return type_, params, info


def _understand(text, mode, context, votes, second, ban=False):
    """Hiểu câu thường; câu "chỉ được / chỉ cho phép" mà bộ hiểu câu trả về chặn đúng nơi đó thì bỏ cách hiểu ấy và hỏi lại"""
    try:
        type_, params, info = _read(text, mode, context, votes, second, ban)
    except removal.Unsure as e:
        left = [o for o in e.options if isinstance(o, dict) or not only.flipped(text, o[0], o[1])]
        if len(left) == len(e.options):
            raise
        raise removal.Unsure(only.ERR_ONLY, left, e.spec, e.parts) from None
    except llm.NeedInfo as e:
        if only.flipped(text, e.type, e.params):
            raise removal.Unsure(only.ERR_ONLY) from None
        raise
    if only.flipped(text, type_, params):
        raise removal.Unsure(only.ERR_ONLY)
    return type_, params, info


def _read(text, mode, context, votes, second, ban):
    """Hiểu câu thường: quy tắc bắt câu cho phép, rồi LLM có hai bộ kia đối chiếu; ban = câu "không cho" (không lấy theo hai trong ba)"""
    mode = mode or engine()
    allowed = allow_intent(text)
    if allowed:
        return (*allowed, _info("rule", note=ALLOW_NOTE))
    denied = zoneban.zone_block(text)
    if denied:
        return (*denied, _info("rule", note=DENY_NOTE))
    refused = refused_early(text)
    if refused:
        raise IntentError(refused)
    zoneban.refuse(text)
    if mode == "llm":
        from ...ai import settings as ai
        votes = int(ai.get("SL03", "votes", 1)) if votes is None else votes
        second = bool(ai.get("SL03", "second_opinion", True)) if second is None else second
        try:
            type_, params, info = llm.understand(text, context, votes=votes)
        except llm.LLMOutputError as e:
            return _llm_fallback(text, e)
        except llm.LLMError as e:
            return _lost(text, e)
        except IntentError as e:
            fixed = _ban(text, err=e) if ban else None
            if fixed:
                return fixed
            if not ban and second:
                _outvote(text, said=str(e))
            raise e from None
        params = _in_order(text, type_, params)
        if type_ == "lan_delete":
            raise removal.Unsure("Câu này không có chữ xóa / gỡ rõ ràng nhưng LLM hiểu là xóa LAN. Chọn nếu đúng ý bạn, hoặc viết lại câu.",
                                 [(type_, params, "llm")])
        fixed = _ban(text, (type_, params)) if ban else None
        if fixed:
            return fixed
        if not ban and second:
            _both_refuse(text, type_, params)
            _outvote(text, (type_, params))
        if second:
            second_opinion(text, type_, params, info)
        return type_, params, info
    if mode != "ml":
        return _rule(text)
    return _ml(text)


def warm_up():
    """Gọi khi backend khởi động: nạp / huấn luyện ở luồng nền các mô hình của bước tiếp nhận — học máy"""
    from ...ai import settings as ai
    if engine() == "ml" or ai.get("SL03", "second_opinion", True):
        model.get()
    from . import backcheck, goal_ml, normalize_text, screen
    from .nlu import segment
    for mod in (screen, segment, backcheck, normalize_text, goal_ml):
        try:
            mod.warm_up()
        except Exception as e:
            print(f"[ai] bỏ qua {mod.__name__}: {e}", flush=True)


def warm_llm(context):
    """Cho LLM tại chỗ đọc sẵn ngữ cảnh mạng hiện tại (vòng nền gọi); không gọi được thì bỏ qua, câu nhập sau sẽ tự báo"""
    if engine() != "llm":
        return False
    try:
        done = llm.warm_up(context)
    except llm.LLMError:
        return False
    if done:
        print("[llm] đã đọc sẵn ngữ cảnh mạng", flush=True)
    return done
