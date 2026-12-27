import json
import re
import time

from . import config, risk
from .adapters import agent
from .ai import settings as ai
from .assurance import twin
from .assurance.compliance import check_text, describe, explain, verify
from .errors import IBNError
from .fulfillment.ingestion import autocomplete
from .fulfillment.ingestion import chat as turn
from .fulfillment.ingestion import goals, intent_file, limits, removal
from .fulfillment.ingestion.interaction import analyze, analyze_many, fixes, intent_text, mark_fallback, parsed_of, plan_items
from .fulfillment.ingestion.llm import LLMError, NeedInfo, context_of
from .fulfillment.ingestion.parser import IntentError
from .fulfillment.ingestion.understand import engine
from .fulfillment.orchestration.orchestrator import LOCK, apply_all, translate
from .fulfillment.planning import goal_plan
from .fulfillment.planning.planner import plan_changes
from .fulfillment.translation import critical, fixed, repair, suggest
from .fulfillment.translation.normalize import auto_vlan, normalize
from .fulfillment.translation.policy import pin_addresses
from .fulfillment.translation.validation import check
from .intent import TYPE_LABELS, summarize
from .ssot import fixes as fix_store
from .ssot import goals as goal_store
from .ssot import history, nlu_feedback, requests, sites, store, wan
from .ssot.audit import SYSTEM, audit, session_changes
from .ssot.db import db
from .ssot.network_model import LEGACY, NETWORK_RE, check_key, network_label, network_title, network_topo, running_key

AUTO = {"by": SYSTEM}
STALE = ("Cấu hình của mạng đã thay đổi sau khi gửi yêu cầu nên thay đổi lúc duyệt khác với bản đã xem. "
         "Hãy từ chối yêu cầu này và gửi lại để xem thay đổi trên cấu hình mới.")


def approval_required():
    """Có bắt buộc phê duyệt thay đổi intent không"""
    return requests.required(config.APPROVAL_REQUIRED)


def bypasses_approval(user):
    """Super Admin lưu intent thẳng, không chờ duyệt (vẫn ghi yêu cầu đã duyệt, phiên bản, nhật ký)"""
    return (user or {}).get("role") == "super_admin"


def approval_required_for(user):
    """Thay đổi intent của người dùng này có phải chờ duyệt không"""
    return approval_required() and not bypasses_approval(user)


def mark_scope(user, key, reply):
    """Ghi vào bản xem trước lời báo khi thay đổi chạm tới nơi ngoài phạm vi chi nhánh của người dùng"""
    if sites.scope_of(user) is None:
        return reply
    intents, _ = store.current_intents(key)
    by_id = {i["id"]: i for i in intents}

    def why(*items):
        """Lời báo của một nhóm intent, None nếu trong phạm vi; mỗi intent là (id intent đang sửa / xóa, bản mới | None)"""
        codes = sites.out_of_scope(user, key, intents, [(by_id.get(iid), new) for iid, new in items])
        return sites.outside_text(user, codes) if codes else None

    a, plan, goal = reply.get("preview"), reply.get("plan"), reply.get("goal")
    if a and a.get("type"):
        a["outside"] = why((a.get("target"), None if a.get("op") == "delete" else {"type": a["type"], "params": a["params"]}))
        a["approval"] = bool(a.get("approval") or a["outside"])
    for s in (plan or {}).get("steps") or []:
        s["outside"] = why((s.get("target"), {"type": s["type"], "params": s["params"]})) if s.get("params") and not s.get("error") and not s.get("missing") else None
    for o in (goal or {}).get("options") or []:
        o["outside"] = why(*((i.get("id"), {"type": i["type"], "params": i["params"]}) for i in o["items"]))
    return reply


def _proposal(before, after, based_on):
    """Nội dung người duyệt xem: intent thêm / bỏ / đổi, và mạng sẽ thay đổi gì theo chính sách đã dịch."""
    d = store.diff(before, after)
    for i in d["added"] + d["removed"]:
        i["summary"] = summarize(i["type"], i["params"])
    for ch in d["changed"]:
        for side in ("before", "after"):
            ch[side]["summary"] = summarize(ch[side]["type"], ch[side]["params"])
    new = translate(after)
    old = store.policy_of(based_on, translate) if based_on else None
    return {"diff": d, "plan": plan_changes(old, new), "policy": new["policy"], "digest": new["digest"],
            "intents": len(after), "enabled": sum(1 for i in after if i["enabled"])}


MAX_IMPORT = 500
IMPORT_KEEP = ("created_by", "created_at", "updated_by", "updated_at", "copied_from", "imported_from")
AUTO_LOW_RISK = "hệ thống (tự duyệt: rủi ro thấp)"
AUTO_LOW_NOTE = "tự duyệt: điểm rủi ro thấp (KT01)"
SUPER_ADMIN_NOTE = "Super Admin: lưu thẳng, không cần bước phê duyệt"


def _risk(op, before, after, user, key):
    """KT01: điểm rủi ro của thay đổi (None khi tắt / lỗi — không làm hỏng bước gửi)."""
    if not ai.on("KT01"):
        return None
    try:
        return risk.score(op, before, after, user, key)
    except Exception as e:
        print(f"[ai] KT01: {e}", flush=True)
        return None


def _scoped(user, approval, key, mutate):
    """Phân quyền theo chi nhánh lúc lưu: người chịu trách nhiệm (người duyệt nếu thay đổi đã qua duyệt, không thì người gửi) phải quản lý mọi nơi thay đổi chạm tới"""
    if (approval or {}).get("by") == SYSTEM:
        return mutate
    actors = [_actor(user, approval)]

    def wrapped(intents, conn):
        """Kiểm tra thay đổi nằm trong phạm vi chi nhánh của người dùng"""
        before = json.loads(json.dumps(intents))
        out = mutate(intents, conn)
        sites.check_change(actors, key, before, out[0])
        return out

    return wrapped


def _gate(user, key, action, mutate, op, args, approval, reason=None):
    """Bước phê duyệt trước Orchestration; thay đổi chạm tới nơi ngoài phạm vi của người gửi luôn phải chờ duyệt, kể cả khi bước phê duyệt đang tắt"""
    if approval is not None:
        return None
    required = approval_required()
    if not required and sites.scope_of(user) is None:
        return None
    before, after, summary, act, based_on = store.trial(key, mutate)
    outside = sites.out_of_scope(user, key, before, sites.changed_intents(before, after))
    if not required and not outside:
        return None
    prop = _proposal(before, after, based_on)
    if outside:
        prop["outside"] = outside
    try:
        prop["sites"] = sites.touched(key, before, after)
    except Exception as e:
        print(f"[sites] yêu cầu chờ duyệt: {e}", flush=True)
    rk = _risk(op, before, after, user, key)
    if rk:
        prop["risk"] = rk
    sig = store.change_signature(before, after)
    rid = requests.add(user, key, op, act or action, args, summary, based_on, sig, prop, reason)
    if bypasses_approval(user):
        audit(user, "intent", "Super Admin lưu không qua duyệt", f"[{network_label(key)}] yêu cầu #{rid}: {summary}"
              + (f" — rủi ro {rk['level_label']} ({rk['score']:.2f})" if rk else ""))
        return {"auto": {"by": user["username"], "request": rid, "signature": sig, "auto": True, "note": SUPER_ADMIN_NOTE}}
    if rk and rk["level"] == "low" and not outside and ai.get("KT01", "auto_approve_low", False):
        audit(user, "intent", "Tự duyệt theo điểm rủi ro", f"[{network_label(key)}] yêu cầu #{rid}: {summary} — rủi ro "
                                                           f"{rk['level_label']} ({rk['score']:.2f}): {'; '.join(rk['reasons'])}")
        return {"auto": {"by": AUTO_LOW_RISK, "request": rid, "signature": sig, "auto": True, "note": AUTO_LOW_NOTE}}
    audit(user, "intent", "Gửi yêu cầu phê duyệt", f"[{network_label(key)}] yêu cầu #{rid}: {summary}"
          + (f" — rủi ro {rk['level_label']} ({rk['score']:.2f})" if rk else "") + (" — ngoài phạm vi của người gửi" if outside else ""))
    return {"pending": True, "request": requests.get(rid), "revision": None, "network_key": key,
            "apply": None, "verify": None, "rollback": None}


def _through_gate(user, key, action, mutate, op, args, approval, reason=None):
    """-> (phản hồi "đang chờ duyệt" | None, approval dùng khi lưu)."""
    g = _gate(user, key, action, mutate, op, args, approval, reason)
    if g and g.get("pending"):
        return g, approval
    if g and g.get("auto"):
        return None, g["auto"]
    return None, approval


def _close_auto(approval, rid):
    """Yêu cầu tự duyệt (rủi ro thấp / Super Admin): đóng yêu cầu (đã duyệt, kèm phiên bản tạo ra)."""
    if approval and approval.get("auto"):
        requests.close(approval["request"], "approved", approval["by"], approval.get("note") or AUTO_LOW_NOTE, rid)


def _feedback(user, key, a, text, origin, source):
    """SL06: ghi câu gõ đầu tiên -> intent cuối cùng (dữ liệu người thật cho bộ hiểu câu)."""
    if not a or not ai.on("SL06"):
        return
    try:
        u = a.get("understood") or {"type": a["type"], "params": a["params"]}
        if u["type"] == "remove":
            return
        nlu_feedback.add(key, (user or {}).get("username"), (origin or {}).get("text") or text, text, u["type"], u["params"],
                         origin, (origin or {}).get("source") or source)
    except Exception as e:
        print(f"[ai] SL06: {e}", flush=True)


def _need_confirm(a, confirmed, approval):
    """SL04 / SL05: câu có điểm cần người dùng xác nhận"""
    if a.get("confirm") and not confirmed and approval is None:
        raise IBNError(409, "Cần xác nhận trước khi lưu: " + "; ".join(c["text"] for c in a["confirm"]) + ".",
                       {"confirm": a["confirm"]})


def _commit(user, key, action, mutate, approval):
    """Lưu phiên bản mới kèm chính sách đã dịch và người duyệt."""
    approval = approval or {}
    mutate = _scoped(user, approval, key, mutate)

    def checked(intents, conn):
        """Chặn khi cấu hình đã đổi so với lúc được duyệt"""
        before = json.loads(json.dumps(intents))
        out = mutate(intents, conn)
        if approval.get("signature") and store.change_signature(before, out[0]) != approval["signature"]:
            raise IBNError(409, STALE)
        return out

    by = approval.get("by") or (user or {}).get("username") or SYSTEM
    try:
        return store.change(user, key, action, checked, translate=translate, approved_by=by, request_id=approval.get("request"))
    except IBNError as e:
        if approval.get("auto"):
            requests.close(approval["request"], "failed", by, e.detail)
        raise


def _actor(user, approval):
    """Ai triển khai: người duyệt (khi duyệt yêu cầu), không thì người gửi."""
    return (approval or {}).get("user") or user


def _deploy(user, key, rid, apply, verify_ids=None, guard=True):
    """Sau khi lưu phiên bản mới rid của mạng key: nếu mạng đó đang chạy thì áp dụng, kiểm chứng intent vừa đổi"""
    result = {"revision": rid, "network_key": key, "apply": None, "verify": None, "rollback": None}
    if not apply:
        return result
    with LOCK:
        st = agent.status()
        if key != running_key(st):
            reason = f"{network_title(key, True)} không chạy từ website: cấu hình đã lưu và sẽ tự áp dụng khi chạy mạng này."
            if not st.get("available"):
                reason = st.get("reason")
            result["apply"] = {"applied": False, "reason": reason}
            return result
        result["apply"] = apply_all(user)
        if result["apply"].get("applied") and verify_ids:
            try:
                result["verify"] = verify(user, verify_ids, trigger="deploy")
            except IBNError as e:
                result["verify"] = {"error": e.detail}
        why = _post_check(rid, result) if guard and config.AUTO_ROLLBACK and result["apply"].get("applied") else None
        if why:
            result["rollback"] = _auto_rollback(user, key, rid, why)
        explain(result["apply"])
    if result["apply"].get("applied"):
        _verify_later()
    return result


def _verify_later():
    """Kiểm chứng toàn bộ intent ở nền sau một thay đổi, không tính vào thời gian triển khai"""
    try:
        from .assurance import actions
        actions.verify_soon()
    except Exception as e:
        print(f"[assurance] kiểm chứng nền: {e}", flush=True)


def _post_check(rid, result):
    """Kiểm chứng sau triển khai: lý do không đạt, None nếu đạt."""
    rev = store.get_revision(rid)
    prev = store.get_revision(rev["based_on"]) if rev["based_on"] else None
    d = store.diff(store.snapshot(prev) if prev else [], store.snapshot(rev))
    touched = {i["id"] for i in d["added"] + d["removed"]} | {ch["after"]["id"] for ch in d["changed"]}
    res = result["apply"]
    for f in res.get("failed", []):
        if f["id"] in touched:
            return f"intent #{f['id']} không áp dụng được: {f['error']}"
    left = [x for x in res.get("drift") or [] if touched & set(x.get("intents") or [])]
    if left:
        return "cấu hình trên switch chưa đúng: " + "; ".join(describe(x) for x in left[:3])
    v = result.get("verify") or {}
    result["unverified"] = sorted({it["id"] for it in v.get("intents", []) if it["id"] in touched and not it["total"]})
    bad = [it for it in v.get("intents", []) if it["id"] in touched and it["passed"] < it["total"]]
    if bad:
        return "kiểm chứng bằng ping không đạt: " + "; ".join(
            f"intent #{it['id']} {it['passed']}/{it['total']} phép thử đạt (hỏng: " + ", ".join(
                check_text(ck) for ck in [c for c in it["checks"] if not c["ok"]][:3]) + ")" for it in bad)
    return None


def _auto_rollback(user, key, rid, why):
    """Tự quay lại phiên bản ngay trước rid: tạo phiên bản mới có nội dung bản trước và áp dụng"""
    back = store.get_revision(rid)["based_on"]
    to = f"phiên bản #{back}" if back else "lúc chưa có cấu hình"
    out = {"done": False, "from": rid, "to": back, "reason": why}
    if store.current_intents(key)[1] != rid:
        return {**out, "error": "Cấu hình đã có thay đổi khác chen vào nên không tự quay lại."}
    audit(user, "intent", "Kiểm chứng sau triển khai", f"[{network_label(key)}] phiên bản #{rid} không đạt — {why}. Tự quay lại {to}.",
          result="error", revision_id=rid)
    snap = store.snapshot(store.get_revision(back)) if back else []
    try:
        r = restore(None, key, snap, f"Tự quay lại {to}: phiên bản #{rid} không đạt kiểm chứng sau triển khai", guard=False,
                    approval=AUTO)
    except IBNError as e:
        return {**out, "error": e.detail}
    return {**out, "done": True, "revision": r["revision"], "apply": r["apply"]}


def _find(intents, iid):
    """Intent theo id, không có thì 404"""
    it = next((i for i in intents if i["id"] == iid), None)
    if it is None:
        raise IBNError(404, f"Mạng này không có intent #{iid}")
    return it


def preview(network, text, iid=None, chosen=False, parsed=None):
    """Phân tích câu intent cho một mạng, không lưu."""
    key = check_key(network)
    intents, _ = store.current_intents(key)
    topo = network_topo(key)
    a = analyze(text, intents, iid, topo, {"chosen": chosen, "parsed": parsed, "reuse": parsed is not None})
    stats = suggest.stats_for(key, a["params"], topo) if a["type"] == "sdwan" and ai.on("DX02") else None
    if stats and not a["errors"]:
        a["warnings"] = a["warnings"] + suggest.sla_warnings(a["params"], topo["sdwan"], stats)
    a["fixes"] = fixes(a, intents, iid, topo, stats, fix_store.history()) if a["errors"] and ai.on("BL01") else []
    _preview_ai(a, key, intents, topo, iid)
    return {**a, "network_key": key, "approval": approval_required()}


def _preview_ai(a, key, intents, topo, iid):
    """Phần AI của xem trước (mỗi phần lỗi riêng không làm hỏng xem trước)."""
    if a["op"] == "delete":
        return
    if ai.on("SL07"):
        try:
            u = a.get("understood") or a
            hist = history.similar(a["type"], a["params"], a["text"], 2, ai.get("SL07", "min_sim", 0.45),
                                   exclude=(key, a["target"] or iid) if (a["target"] or iid) else None)
            if u.get("type") not in (a["type"], "remove"):
                hist += history.similar(u["type"], u["params"], a["text"], 1, ai.get("SL07", "min_sim", 0.45))
            a["history"] = hist
            a["warnings"] = a["warnings"] + history.warnings_for(hist)
        except Exception as e:
            print(f"[ai] SL07: {e}", flush=True)
    if ai.on("CD02") and a["type"] in ("sdwan", "qos") and not a["errors"]:
        pr = twin.predict(key, a["type"], a["params"], topo, intents)
        if pr:
            a["predictions"] = pr
            a["warnings"] = a["warnings"] + pr["warnings"]
    if ai.on("KT01") and not a["errors"]:
        try:
            after = [i for i in intents if i["id"] != a["target"] and i["id"] != iid] + [
                {"id": a["target"] or iid or 0, "type": a["type"], "params": a["params"], "enabled": True, "text": a["text"]}]
            a["risk"] = risk.score("update" if (a["target"] or iid) else "create", intents, after, None, key)
        except Exception as e:
            print(f"[ai] KT01 xem trước: {e}", flush=True)


def decompose(network, text):
    """CD01: câu nghiệp vụ -> kế hoạch nhiều intent (không lưu)."""
    if not ai.on("CD01"):
        raise IBNError(400, "Chức năng phân rã intent (CD01) đang tắt ở trang Hệ thống › Chức năng hệ thống.")
    key = check_key(network)
    intents, _ = store.current_intents(key)
    return {**analyze_many(text, intents, network_topo(key)), "network_key": key}


def client_parsed(parsed):
    """Kết quả hiểu câu trình duyệt gửi kèm khi lưu (ô chat) -> đã kiểm khuôn; sai khuôn -> lỗi 400."""
    if parsed is None:
        return None
    try:
        return turn.clean(parsed)
    except IntentError as e:
        raise IBNError(400, str(e)) from None


def _vlan_hint(missing, intents, topo):
    """VLAN gợi ý khi câu còn thiếu VLAN ID"""
    return auto_vlan(intents, topo=topo) if "vlan_id" in missing else None


def _chat_plan(text, intents, topo, ctx):
    """Câu nhiều việc -> kế hoạch; kế hoạch chỉ một bước dùng được -> trả (None, kết quả hiểu câu) để đi luồng một intent"""
    plan = analyze_many(text, intents, topo)
    steps = plan["steps"]
    if plan["total"] == 1 and steps[0].get("understood") and not steps[0].get("missing"):
        return None, steps[0]["understood"]
    return turn.from_plan(plan, text, ctx), None


def _chat_fill_plan(pending, text, intents, topo, ctx):
    """Câu trả lời cho bước kế hoạch còn thiếu -> kế hoạch mới (không gọi lại LLM); None nếu câu không điền được gì"""
    items = turn.clean_items(pending["items"])
    k = turn.first_missing(items)
    if k is None:
        return None
    it = items[k]
    got = turn.fill(it["type"], it["params"], it["missing"], text, turn.context(intents)["lans"])
    if got is None:
        return None
    t, p, missing = got
    items[k] = {"type": t, "params": p, **({"missing": missing, "message": ""} if missing else {})}
    plan = plan_items(items, intents, topo)
    if isinstance(pending.get("llm_error"), str):
        mark_fallback(plan, pending["llm_error"][:200])
    return turn.from_plan(plan, pending.get("text") or text, ctx)


def chat(network, text, pending=None, parsed=None, goal=None):
    """Ô intent kiểu trò chuyện: một tin nhắn -> không hợp lệ / hỏi lại / sẵn sàng áp dụng / kế hoạch nhiều bước (không lưu)."""
    key = check_key(network)
    intents, _ = store.current_intents(key)
    text = (text or "").strip()
    if not text:
        raise IBNError(400, "Chưa nhập yêu cầu.")
    pending = pending if turn.valid_pending(pending) and not removal.read(text) and not turn.new_request(text, pending) else None
    seen, topo = {"filled": False, "read": False}, network_topo(key)
    if goal is not None:
        return {**_goal_reply(key, goals.clean(goal), intents, topo), "filled": True}
    unclear = pending and limits.exception_at(text) is not None
    if unclear and pending["mode"] != "goal":
        ctx = turn.context(intents)
        return {**turn.ask_again(pending, ctx, _vlan_hint(turn.missing_of(pending), intents, topo)), "filled": True}
    if pending and pending["mode"] == "goal":
        if unclear:
            return {**_goal_reply(key, goals.clean(pending["goal"]), intents, topo, pending["need"], note=turn.EXCEPT_NOTE), "filled": True}
        got = goals.fill(goals.clean(pending["goal"]), pending["need"], text, topo_places(topo))
        if got:
            return {**_goal_reply(key, got, intents, topo), "filled": True}
        pending = None
    if parsed is None and pending is None:
        direct = _goal_direct(key, text, intents, topo)
        if direct:
            return {**direct, "filled": False}
    reply = _chat_turn(key, text, pending, parsed, intents, topo, turn.context(intents), seen)
    if parsed is None and not seen["filled"] and (reply["kind"] == "invalid" or reply["kind"] == "ask" and not seen["read"]):
        reply = _goal_turn(key, text, intents, topo) or reply
    return {**reply, "filled": seen["filled"]}


def topo_places(topo):
    """Hồ sơ địa điểm các chi nhánh của mạng"""
    return (topo or {}).get("places") or {}


def _goal_direct(key, text, intents, topo):
    """Câu nêu mục tiêu mà bộ quy tắc không đọc ra intent nào và bộ học máy đủ chắc: trả lời ngay, không gọi LLM; None nếu chưa chắc hoặc CD04 đang tắt"""
    if not ai.on("CD04") or turn.readable(text):
        return None
    about = goals.about(text, topo_places(topo))
    if not about:
        far = goals.beyond(text)
        return turn.invalid(far) if far else None
    if not about["sure"]:
        return None
    goal, need, strange = goals.understand(about)
    goals.log(about, None, goal, need)
    return _goal_reply(key, goal, intents, topo, need, strange, about["places"])


def _goal_turn(key, text, intents, topo):
    """Hỏi thêm LLM khi bộ học máy chưa chắc về mục tiêu của câu, hai bên khác ý thì hỏi lại; None nếu không phải mục tiêu hoặc đang tắt"""
    about = goals.about(text, topo_places(topo)) if ai.on("CD04") else None
    if not about:
        return None
    said, lost = about["guess"] if about["sure"] else None, ""
    if not said and engine() == "llm" and ai.get("CD04", "guess", True):
        try:
            said = goals.ask_llm(about["text"], context_of(intents, topo))
            if said is None and about["p"] < goals.HALF:
                return None
        except LLMError as e:
            print(f"[mục tiêu] không dùng được LLM: {e}", flush=True)
            lost = "Không dùng được LLM nên hệ thống chỉ đoán theo bộ học máy."
    note = " ".join(x for x in (lost, about["places"]) if x)
    if said == about["guess"]:
        goal, need, strange = goals.understand(about, said)
        goals.log(about, said, goal, need)
        return _goal_reply(key, goal, intents, topo, need, strange, note)
    guess, need, strange = goals.understand(about, about["guess"])
    goals.log(about, said, guess, "goal")
    return turn.ask_goal({**guess, "goal": None}, "goal", topo_places(topo), strange, [], note, None if need else guess)


def _zones_at(topo, sites):
    """Các phòng ban có ở những chi nhánh này (None: mọi chi nhánh), để làm nút chọn"""
    have = {z["zone"] for c, s in (((topo or {}).get("sdwan") or {}).get("sites") or {}).items() if not sites or c in sites for z in s.get("zones") or ()}
    return [z for z in (*goals.DEPTS, "lan") if z in have and (sites or z != "lan")] or list(goals.DEPTS)


def _goal_reply(key, goal, intents, topo, need=None, strange=None, note=""):
    """Mục tiêu -> hỏi lại phần còn thiếu, báo đã đạt, hoặc các phương án (chỉ xem trước, không lưu)"""
    if goal is None:
        raise IBNError(400, "Mục tiêu gửi lên không đúng khuôn.")
    need = need or goals.missing(goal)
    if need:
        return turn.ask_goal(goal, need, topo_places(topo), strange, _zones_at(topo, goal.get("sites")), note)
    if not topo:
        return turn.invalid("Chưa đọc được sơ đồ mạng nên chưa lập được phương án: mạng đang dựng hoặc agent chưa sẵn sàng. Hãy thử lại sau ít phút.")
    if not topo.get("sdwan"):
        return turn.invalid("Câu nêu mục tiêu chỉ dùng được với mạng có nhiều chi nhánh và tường lửa phòng ban.")
    st = agent.status()
    hist = wan.recent(key, st.get("run_id")) if key == running_key(st) else {}
    return turn.from_goal(goal, goal_plan.plan(goal, intents, topo, hist), note)


def chat_goal(network, goal):
    """Tính lại các phương án của một mục tiêu theo cấu hình và mạng hiện tại (không gọi LLM)"""
    key = check_key(network)
    intents, _ = store.current_intents(key)
    if isinstance(goal, dict) and goal.get("goal") == turn.SPLIT:
        got = goal_plan.split(goal["params"], intents, network_topo(key))
        return turn.from_split(goal["params"], goal["text"], got) if got else turn.invalid("Chính sách chung này đã được sửa: hãy nhập lại câu.")
    return _goal_reply(key, goals.clean(goal), intents, network_topo(key))


def goal_choice(user, network, goal, shown, chosen):
    """Ghi lại phương án người dùng chọn cho một mục tiêu (bảng riêng, không lẫn với lượt chọn của BL01)"""
    if goal.get("goal") == turn.SPLIT:
        return
    goal_store.add(check_key(network), (user or {}).get("username"), goal,
                   [{"title": o["title"], "count": o["count"], "types": [i["type"] for i in o["items"]]} for o in shown], chosen)


def goal_apply(user, network, sentence, items, apply=True, approval=None, confirmed=False, reason=None):
    """Lưu mọi intent con của một phương án thành MỘT phiên bản: qua phê duyệt một lần, một intent con không đạt kiểm chứng thì quay lui cả bộ"""
    key = check_key(network)
    topo = network_topo(key)
    done = {}
    args = {"network": key, "sentence": sentence, "items": items, "apply": apply}

    def mutate(intents, conn):
        """Kiểm tra lại từng intent con trên cấu hình hiện tại rồi thêm / sửa cả bộ"""
        steps, after = goal_plan.steps_of(items, intents, topo)
        bad = [f"bước {k}: {' '.join(s['errors'])}" for k, s in enumerate(steps, 1) if s["errors"]]
        if bad:
            raise IBNError(400, "Phương án không còn áp dụng được: " + "; ".join(bad))
        _need_confirm({"confirm": [{"kind": "goal", "text": f"bước {k}: {t}"} for k, s in enumerate(steps, 1) for t in s["confirm"]]}, confirmed, approval)
        done["ids"], out, now = [], [], time.time()
        for i in after:
            if i["id"] < 0:
                i = {**i, "id": store.new_intent_id(conn), "created_by": user["username"], "created_at": now}
                done["ids"].append(i["id"])
            elif any(it.get("id") == i["id"] for it in items):
                i = {**i, "updated_by": user["username"], "updated_at": now}
                done["ids"].append(i["id"])
            out.append(i)
        return out, f"Kế hoạch mục tiêu \"{sentence}\": {len(steps)} intent", "goal"

    pending, approval = _through_gate(user, key, "goal", mutate, "goal", args, approval, reason)
    if pending:
        return {"ids": [], "summary": pending["request"]["summary"], **pending}
    rid, summary = _commit(user, key, "goal", mutate, approval)
    _close_auto(approval, rid)
    return {"ids": done["ids"], "summary": summary, **_deploy(_actor(user, approval), key, rid, apply, done["ids"] or None),
            **({"auto_approved": True} if (approval or {}).get("auto") else {})}


def _chat_turn(key, text, pending, parsed, intents, topo, ctx, seen):
    """Một lượt của ô chat; seen["filled"] = tin nhắn là câu trả lời cho câu hỏi trước (không phải yêu cầu mới)"""
    try:
        if parsed is not None:
            parsed = turn.clean(parsed)
        elif pending and pending["mode"] == "plan":
            out = _chat_fill_plan(pending, text, intents, topo, ctx)
            if out:
                seen["filled"] = True
                return out
        elif pending:
            got = turn.fill(pending["type"], pending["params"], pending["missing"], text, ctx["lans"])
            if got:
                seen["filled"] = True
                t, p, missing = got
                if missing:
                    return turn.ask(t, p, missing, ctx, _vlan_hint(missing, intents, topo))
                parsed = {"type": t, "params": p}
        if parsed is None and ai.on("CD01") and turn.many(text) and not removal.guarded(text):
            out, parsed = _chat_plan(text, intents, topo, ctx)
            if out:
                return out
    except NeedInfo as e:
        return turn.ask(e.type, e.params, e.missing, ctx, _vlan_hint(e.missing, intents, topo))
    except IntentError as e:
        return turn.invalid(str(e))
    except IBNError as e:
        if e.status_code != 400:
            raise
        return turn.from_error(e, ctx)
    try:
        out = _chat_preview(key, text, parsed, intents, topo)
        seen["read"] = True
        return out
    except IBNError as e:
        if e.status_code != 400:
            raise
        if not ((e.extra or {}).get("parts") and ai.on("CD01")) or e.extra.get("one_by_one"):
            return turn.from_error(e, ctx)
    try:
        out, parsed = _chat_plan(text, intents, topo, ctx)
        out = out or _chat_preview(key, text, parsed, intents, topo)
        seen["read"] = True
        return out
    except IBNError as e:
        if e.status_code != 400:
            raise
        return turn.from_error(e, ctx)


def _chat_preview(key, text, parsed, intents, topo):
    """Xem trước một intent cho ô chat: câu người gõ, hoặc kết quả hiểu câu đã có (không gọi lại bộ hiểu câu)."""
    said = text if parsed is None else turn.sentence(parsed["type"], parsed["params"])
    a = preview(key, said) if parsed is None else preview(key, said, None, True, parsed)
    if a["errors"] and a["type"] == "sdwan" and a["op"] == "create":
        got = goal_plan.split(a["params"], intents, topo)
        if got:
            return turn.from_split(a["params"], a["text"], got)
    return turn.from_preview(a, text) if parsed is None else turn.from_preview(a)


def chat_decompose(network, text):
    """Nút Phân rã của trang trò chuyện: câu nghiệp vụ -> lượt trả lời là kế hoạch nhiều intent (không lưu)"""
    intents, _ = store.current_intents(check_key(network))
    return turn.from_plan(decompose(network, text), text, turn.context(intents))


def chat_edit(network, text, iid, parsed):
    """Đề xuất sửa một intent đã có (BL01) -> lượt trả lời với bản xem trước của intent đó sau khi sửa"""
    return turn.from_preview(preview(network, text, iid, True, client_parsed(parsed)))


def chat_replan(network, items):
    """Kiểm tra lại các bước kế hoạch chưa tạo trên cấu hình và mạng hiện tại (không gọi LLM)"""
    key = check_key(network)
    intents, _ = store.current_intents(key)
    return plan_items(turn.clean_items(items), intents, network_topo(key))


def suggest_next(network, q=""):
    """DX03: gợi ý intent tiếp theo (ô trống) hoặc hoàn thành câu đang gõ."""
    if not ai.on("DX03"):
        return {"next": [], "complete": [], "off": True}
    key = check_key(network)
    intents, _ = store.current_intents(key)
    return autocomplete.suggest(intents, network_topo(key), q or "")


def fix_choice(user, network, shown, chosen):
    """Ghi lại đề xuất cách sửa người dùng vừa bấm (dữ liệu học của bộ xếp hạng BL01, số liệu tỷ lệ dùng đề xuất)."""
    key = check_key(network)
    try:
        items = repair.clean_shown(shown)
    except ValueError as e:
        raise IBNError(400, str(e)) from None
    if type(chosen) is not int or not 0 <= chosen < len(items):
        raise IBNError(400, "Đề xuất được chọn không hợp lệ.")
    fix_store.add(key, (user or {}).get("username"), items, chosen)
    return {"ok": True, "choices": fix_store.count(), "min_choices": repair.MIN_CHOICES}


def create(user, network, text, apply=True, approval=None, confirmed=False, origin=None, parsed=None, reason=None):
    """Tạo intent cho một mạng."""
    key = check_key(network)
    topo = network_topo(key)
    done = {}
    args = {"network": key, "text": text, "apply": apply}

    def mutate(intents, conn):
        """Hiểu câu và thêm intent mới vào cấu hình"""
        a = analyze(text, intents, None, topo, {"commit": True, "parsed": parsed or done.get("parsed")})
        done["parsed"] = args["parsed"] = parsed_of(a)
        if a["errors"]:
            raise IBNError(400, " ".join(a["errors"]))
        _need_confirm(a, confirmed, approval)
        done["op"] = a["op"]
        done["a"] = a
        if a["op"] == "delete":
            done["id"] = a["target"]
            return [i for i in intents if i["id"] != a["target"]], a["summary"], "delete"
        if a["op"] == "update":
            done["id"] = a["target"]
            it = dict(_find(intents, a["target"]))
            it.update(text=a["text"], type=a["type"], params=a["params"], updated_by=user["username"], updated_at=time.time())
            return [it if i["id"] == it["id"] else i for i in intents], a["summary"], "update"
        new = dict(
            id=store.new_intent_id(conn), text=a["text"], type=a["type"], params=a["params"],
            enabled=True, created_by=user["username"], created_at=time.time(),
        )
        done["id"] = new["id"]
        return intents + [new], f"Tạo intent #{new['id']}: {a['summary']}"

    user_sent = approval is None
    pending, approval = _through_gate(user, key, "create", mutate, "create", args, approval, reason)
    if pending:
        if user_sent:
            _feedback(user, key, done.get("a"), text, origin, "typed")
        return {"id": None, "op": done["op"], **pending}
    rid, _ = _commit(user, key, "create", mutate, approval)
    _close_auto(approval, rid)
    if user_sent:
        _feedback(user, key, done.get("a"), text, origin, "typed")
    verify_ids = None if done["op"] == "delete" else [done["id"]]
    return {"id": done["id"], "op": done["op"], **_deploy(_actor(user, approval), key, rid, apply, verify_ids),
            **({"auto_approved": True} if (approval or {}).get("auto") else {})}


def _enable_review(it, intents, topo, key):
    """Các điểm phải đọc và xác nhận trước khi bật lại một intent, như lúc tạo mới: việc sẽ làm, điểm bắt buộc xác nhận, các cảnh báo"""
    others = [i for i in intents if i["id"] != it["id"]]
    a = {"op": "update", "target": it["id"], "type": it["type"], "params": it["params"], "text": it["text"], "errors": [],
         "warnings": check(it["type"], it["params"], intents, topo, it["id"])[1]}
    _preview_ai(a, key, intents, topo, it["id"])
    must = critical.confirmations(it["type"], it["params"], others + [{**it, "enabled": True}], topo, None)
    head = {"kind": "enable", "text": f"bật lại intent #{it['id']} ({summarize(it['type'], it['params'])}): cấu hình được áp dụng ngay"}
    return [head, *must, *({"kind": "warning", "text": w.rstrip(".")} for w in dict.fromkeys(a["warnings"]))]


def update(user, network, iid, text=None, enabled=None, apply=True, approval=None, confirmed=False, origin=None, parsed=None, reason=None):
    """Sửa câu intent và/hoặc bật/tắt."""
    key = check_key(network)
    topo = network_topo(key)
    done = {}
    args = {"network": key, "id": iid, "text": text, "enabled": enabled, "apply": apply}

    def mutate(intents, conn):
        """Sửa câu / bật tắt một intent trong cấu hình"""
        it = dict(_find(intents, iid))
        parts = []
        if text is not None and text.strip() != it["text"]:
            a = analyze(text, intents, iid, topo, {"commit": True, "parsed": parsed or done.get("parsed")})
            done["parsed"] = args["parsed"] = parsed_of(a)
            if a["errors"]:
                raise IBNError(400, " ".join(a["errors"]))
            _need_confirm(a, confirmed, approval)
            done["a"] = a
            parts.append(f"{summarize(it['type'], it['params'])} → {a['summary']}")
            it.update(text=a["text"], type=a["type"], params=a["params"])
        if enabled is not None and enabled != it["enabled"]:
            now, old = (it["params"], None) if enabled else (None, it["params"])
            if not enabled:
                _need_confirm({"confirm": critical.confirmations(it["type"], now, intents, topo, old)}, confirmed, approval)
            if enabled:
                errors, _ = check(it["type"], it["params"], intents, topo, iid)
                if errors:
                    raise IBNError(400, "Chưa bật lại được: " + " ".join(errors))
                if not confirmed and approval is None:
                    _need_confirm({"confirm": _enable_review(it, intents, topo, key)}, confirmed, approval)
            it["enabled"] = enabled
            parts.append("bật" if enabled else "tắt")
        if not parts:
            raise IBNError(400, "Không có gì thay đổi.")
        it.update(updated_by=user["username"], updated_at=time.time())
        return [it if i["id"] == iid else i for i in intents], f"Intent #{iid}: " + ", ".join(parts)

    action = "update" if text is not None else ("enable" if enabled else "disable")
    user_sent = approval is None and text is not None
    pending, approval = _through_gate(user, key, action, mutate, "update", args, approval, reason)
    if pending:
        if user_sent:
            _feedback(user, key, done.get("a"), text, origin, "edit")
        return {"id": iid, **pending}
    rid, _ = _commit(user, key, action, mutate, approval)
    _close_auto(approval, rid)
    if user_sent:
        _feedback(user, key, done.get("a"), text, origin, "edit")
    return {"id": iid, **_deploy(_actor(user, approval), key, rid, apply, [iid] if enabled is not False else None)}


def delete(user, network, iid, apply=True, approval=None, confirmed=False):
    """Thu hồi intent: phiên bản mới không còn intent đó; cấu hình của nó được gỡ khỏi mạng khi áp dụng."""
    key = check_key(network)

    def mutate(intents, conn):
        """Bỏ một intent khỏi cấu hình"""
        it = _find(intents, iid)
        old = it["params"] if it["enabled"] else None
        _need_confirm({"confirm": critical.confirmations(it["type"], None, intents, network_topo(key), old)}, confirmed, approval)
        return [i for i in intents if i["id"] != iid], f"Xóa intent #{iid}: {summarize(it['type'], it['params'])}"

    pending, approval = _through_gate(user, key, "delete", mutate, "delete", {"network": key, "id": iid, "apply": apply}, approval)
    if pending:
        return {"id": iid, **pending}
    rid, _ = _commit(user, key, "delete", mutate, approval)
    _close_auto(approval, rid)
    return {"id": iid, **_deploy(_actor(user, approval), key, rid, apply)}


def copy(user, source, target, move=False, approval=None):
    """Sao chép (hoặc chuyển) toàn bộ intent của một mạng sang mạng khác."""
    src, dst = check_key(source), check_key(target)
    if src == dst:
        raise IBNError(400, "Mạng nguồn và mạng đích trùng nhau.")
    if dst == LEGACY:
        raise IBNError(400, "Không sao chép vào nhóm cấu hình cũ.")
    items, _ = store.current_intents(src)
    if not items:
        raise IBNError(400, f"{network_title(src, True)} chưa có intent nào.")
    topo = network_topo(dst)
    copied = {}

    def mutate(intents, conn):
        """Chép intent từ mạng khác sang, kiểm tra hợp lệ từng intent"""
        out = list(intents)
        errors = []
        for it in items:
            if it["enabled"]:
                errs, _ = check(it["type"], it["params"], out, topo)
                errors += [f"#{it['id']} ({summarize(it['type'], it['params'])}): {e}" for e in errs]
            new = {**it, "id": store.new_intent_id(conn), "created_by": user["username"], "created_at": time.time(), "copied_from": it["id"]}
            copied[it["id"]] = new["id"]
            out.append(new)
        if errors:
            raise IBNError(400, "Không sao chép được vì xung đột với cấu hình của mạng đích: " + " ".join(errors[:5]))
        verb = "Chuyển" if move else "Sao chép"
        return out, f"{verb} {len(items)} intent từ {network_label(src)}"

    pending, approval = _through_gate(user, dst, "create", mutate, "copy", {"source": src, "target": dst, "move": move}, approval)
    if pending:
        return {"copied": {}, "summary": pending["request"]["summary"], **pending}
    rid, summary = _commit(user, dst, "create", mutate, approval)
    _close_auto(approval, rid)
    if move:
        _commit(user, src, "delete", lambda intents, conn: ([], f"Chuyển {len(items)} intent sang {network_label(dst)}"),
                {**(approval or {}), "signature": None})
    return {"copied": copied, "summary": summary, **_deploy(_actor(user, approval), dst, rid, True, guard=False)}


def _restore_review(intents, snapshot, topo):
    """Các điểm phải xác nhận trước khi đưa cấu hình về bản cũ: thay đổi nguy hiểm như lúc tạo / sửa / xóa intent, và intent cũ không còn hợp lệ với mạng hiện tại"""
    d = store.diff(intents, snapshot)
    old = {i["id"]: i for i in intents}
    out = []
    for it in [*d["added"], *(ch["after"] for ch in d["changed"])]:
        if not it["enabled"]:
            continue
        was = old.get(it["id"])
        out += critical.confirmations(it["type"], it["params"], snapshot, topo, was["params"] if was and was["enabled"] else None)
        for e in check(it["type"], it["params"], snapshot, topo, it["id"])[0]:
            out.append({"kind": "critical", "text": f"intent #{it['id']} ({summarize(it['type'], it['params'])}) không còn hợp lệ với mạng "
                                                    f"hiện tại: {e.rstrip('.')}"})
    off = [ch["before"] for ch in d["changed"] if ch["before"]["enabled"] and not ch["after"]["enabled"]]
    for it in [*(i for i in d["removed"] if i["enabled"]), *off]:
        out += critical.confirmations(it["type"], None, snapshot, topo, it["params"])
    return list({c["text"]: c for c in out}.values())


def _refuse_locked(intents, snapshot, topo):
    """Không quay về bản cũ có intent đụng tới thiết bị cố định mà cấu hình hiện tại không có"""
    d = store.diff(intents, snapshot)
    for it in [*d["added"], *(ch["after"] for ch in d["changed"])]:
        bad = fixed.errors(it["type"], it["params"], topo) if it["enabled"] else []
        if bad:
            raise IBNError(400, f"Không quay về bản này được vì intent #{it['id']} ({summarize(it['type'], it['params'])}) đụng tới thiết bị cố định. {bad[0]}")


def restore(user, key, snapshot, summary, apply=True, guard=True, approval=None, request=None, confirmed=True):
    """Đưa cấu hình của mạng key về đúng snapshot (danh sách intent): tạo phiên bản MỚI giống snapshot"""

    def mutate(intents, conn):
        """Thay cấu hình bằng bản chụp của phiên bản cũ"""
        d = store.diff(intents, snapshot)
        if not any(d.values()):
            raise IBNError(400, "Cấu hình hiện tại đã giống phiên bản này.")
        if user is not None:
            _refuse_locked(intents, snapshot, network_topo(key))
        if not confirmed:
            _need_confirm({"confirm": _restore_review(intents, snapshot, network_topo(key))}, False, approval)
        store.keep_ids(conn, snapshot)
        return snapshot, f"{summary} ({len(d['added'])} intent thêm lại, {len(d['removed'])} intent bỏ, {len(d['changed'])} intent đổi)"

    op, args = request or ("restore", {"network": key, "snapshot": snapshot, "summary": summary, "apply": apply})
    pending, approval = _through_gate(user, key, "rollback", mutate, op, args, approval)
    if pending:
        return {"summary": pending["request"]["summary"], **pending}
    rid, text = _commit(user, key, "rollback", mutate, approval)
    _close_auto(approval, rid)
    return {"summary": text, **_deploy(_actor(user, approval), key, rid, apply, guard=guard)}


def _import_items(items, topo):
    """Các intent của một mạng trong bản xuất cấu hình -> (danh sách đã kiểm khuôn và kiểm tra hợp lệ như lúc tạo, lời nhắc cho intent đang tắt mà chưa hợp lệ)"""
    if len(items) > MAX_IMPORT:
        raise IBNError(400, f"File có {len(items)} intent cho mạng này, tối đa {MAX_IMPORT}.")
    out, bad, off, seen = [], [], [], set()
    for k, it in enumerate(items, 1):
        iid = it.get("id") if isinstance(it, dict) else None
        name = f"mục {k}" + (f" (#{iid})" if type(iid) is int else "")
        if type(iid) is not int or not 0 < iid < 10 ** 9:
            bad.append(f"{name}: thiếu số hiệu id (số nguyên dương)")
        elif iid in seen:
            bad.append(f"{name}: trùng số hiệu với một mục đứng trước")
        elif it.get("type") not in TYPE_LABELS or not isinstance(it.get("params"), dict):
            bad.append(f"{name}: thiếu loại intent hoặc tham số, hoặc loại không được hỗ trợ")
        else:
            try:
                wrong, params = intent_file.params_error(it["type"], it["params"]), _clean_struct(it)["params"]
            except (IntentError, NeedInfo) as e:
                wrong, params = str(e), {}
            if wrong:
                bad.append(f"{name}: {wrong.rstrip('.')}")
            text = it.get("text") if isinstance(it.get("text"), str) else ""
            out.append({**{f: it[f] for f in IMPORT_KEEP if it.get(f) is not None}, "id": iid, "type": it["type"], "params": {**it["params"], **params},
                        "text": text.strip()[:500], "enabled": it.get("enabled", True) is not False})
        seen.add(iid if type(iid) is int else None)
    if not bad:
        for i in out:
            i["text"] = i["text"] or intent_text(i["type"], i["params"])
            wrong = [f"intent #{i['id']} ({summarize(i['type'], i['params'])}): {e.rstrip('.')}" for e in check(i["type"], i["params"], out, topo, i["id"])[0]]
            (bad if i["enabled"] else off).extend(wrong)
    if bad:
        raise IBNError(400, "Không nhập được: " + "; ".join(bad[:5]) + (f"; và {len(bad) - 5} lỗi khác" if len(bad) > 5 else "") + ".")
    return out, [f"{x}. Intent này đang tắt nên vẫn nhập được, nhưng chưa sửa thì không bật lên được" for x in off]


def import_export(user, doc, only=None, apply=False, confirmed=False):
    """Nhập bản xuất cấu hình: kiểm tra mọi intent của từng mạng, hỏi xác nhận một lần rồi đưa từng mạng về đúng bộ intent trong file"""
    nets = doc.get("networks") if isinstance(doc, dict) and doc.get("format") == "netadmin-ibn-export" else None
    if not isinstance(nets, dict):
        raise IBNError(400, "File không phải bản xuất cấu hình của hệ thống này.")
    ready, results, review = {}, {}, []
    for key in [str(k) for k in only] if isinstance(only, list) and only else list(nets):
        net = nets.get(key)
        if not NETWORK_RE.match(key) or not isinstance(net, dict) or not isinstance(net.get("intents"), list):
            results[key] = {"network": key, "ok": False, "error": "Mục mạng không hợp lệ trong file"}
            continue
        results[key] = {"network": key, "label": network_label(key)}
        try:
            topo = network_topo(check_key(key))
            (items, notes), now = _import_items(net["intents"], topo), store.current_intents(key)[0]
        except IBNError as e:
            results[key].update(ok=False, error=e.detail)
            continue
        d = store.diff(now, items)
        ready[key] = (items, f"Nhập cấu hình từ file (phiên bản #{net.get('revision')} của bản xuất)")
        if any(d.values()):
            review.append({"kind": "import", "text": f"{network_label(key)}: thay toàn bộ {len(now)} intent đang có bằng {len(items)} intent trong file "
                                                     f"(thêm {len(d['added'])}, bỏ {len(d['removed'])}, đổi {len(d['changed'])})"})
            review += [{**c, "text": f"{network_label(key)}: {c['text']}"} for c in _restore_review(now, items, topo)]
            review += [{"kind": "warning", "text": f"{network_label(key)}: {n}"} for n in notes]
    _need_confirm({"confirm": review}, confirmed, None)
    for key, (items, summary) in ready.items():
        try:
            r = restore(user, key, items, summary, apply)
            results[key].update(ok=True, summary=r.get("summary"), revision=r.get("revision"), pending=r.get("pending"),
                                request=(r.get("request") or {}).get("id"))
        except IBNError as e:
            results[key].update(ok=False, error=e.detail)
    return list(results.values())


def rollback(user, rid, apply=True, approval=None, confirmed=False):
    """Quay lại một phiên bản cũ của chính mạng chứa phiên bản đó."""
    target = store.get_revision(rid)
    if not target:
        raise IBNError(404, f"Không có phiên bản #{rid}")
    key = target["network"]
    _, cur = store.current_intents(key)
    if cur == rid:
        raise IBNError(400, "Đây đã là phiên bản hiện tại của mạng này.")
    return restore(user, key, store.snapshot(target), f"Quay lại phiên bản #{rid}", apply, approval=approval,
                   request=("rollback", {"rid": rid, "apply": apply}), confirmed=confirmed)


def undo_session(user, sid, confirmed=False):
    """Hoàn tác một phiên đăng nhập: với MỖI mạng phiên đó đã sửa, đưa cấu hình về phiên bản ngay trước phiên"""
    with db() as c:
        changes = session_changes(c, sid)
    if not changes:
        raise IBNError(400, "Phiên này không thay đổi cấu hình nào.")
    snaps = {ch["network"]: (store.snapshot(store.get_revision(ch["before"])) if ch["before"] else []) for ch in changes}
    review = [c for net, snap in snaps.items() for c in _restore_review(store.current_intents(net)[0], snap, network_topo(net))]
    _need_confirm({"confirm": review}, confirmed, None)
    results = []
    for ch in changes:
        label = network_label(ch["network"])
        before = f"phiên bản #{ch['before']}" if ch["before"] else "lúc chưa có cấu hình"
        try:
            r = restore(user, ch["network"], snaps[ch["network"]], f"Hoàn tác phiên {sid[:6]}: về {before}")
            results.append({"network": ch["network"], "label": label, "ok": True, **r})
        except IBNError as e:
            results.append({"network": ch["network"], "label": label, "ok": False, "error": e.detail})
    return {"results": results}


def _clean_struct(obj):
    """Khai báo type + params của file -> cách hiểu đã kiểm khuôn, giữ IP ghi sẵn của LAN"""
    out = turn.clean(obj)
    ips = (obj.get("params") or {}).get("ips")
    if out["type"] == "lan" and isinstance(ips, dict):
        out["params"]["ips"] = {str(k): str(v) for k, v in ips.items()}
    return out


def _core(params):
    """Tham số intent bỏ phần hệ thống tự ghi (IP từng máy) để so hai intent có giống nhau không"""
    return {k: v for k, v in params.items() if k != "ips"}


def _file_row(it, out, topo, commit):
    """Kiểm tra một mục của file khai báo trên cấu hình out -> kết quả mục (loại, tham số đã chuẩn hóa, lỗi, cảnh báo)"""
    row = {"kind": it.get("kind"), "text": it.get("text"), "enabled": it.get("enabled", True), "errors": [], "warnings": [], "confirm": []}
    if it.get("error"):
        row["errors"].append(it["error"])
        return row
    try:
        if it["kind"] == "text":
            a = analyze(it["text"], out, None, topo, {"commit": True, "parsed": it["parsed"]} if commit else None)
            if a["op"] != "create":
                row["errors"].append(f"Câu này {'xóa' if a['op'] == 'delete' else 'sửa'} intent đang có ({a['summary']}); file chỉ khai "
                                     "báo intent mới — muốn đổi cả bộ hãy dùng mode: thay_the.")
                return row
            row.update(type=a["type"], params=a["params"], text=a["text"], parsed=parsed_of(a))
            errors = a["errors"]
            row["warnings"] += a["warnings"]
            row["confirm"] = [c["text"] for c in a.get("confirm") or []]
            row["fallback"] = bool((a.get("nlu") or {}).get("fallback"))
        else:
            parsed = it["parsed"] if commit else _clean_struct(it)
            t, params = parsed["type"], json.loads(json.dumps(parsed["params"]))
            if t not in TYPE_LABELS:
                row["errors"].append(f"Loại intent \"{t}\" không dùng được trong file (chỉ nhận {', '.join(TYPE_LABELS)}).")
                return row
            row["warnings"] += normalize(t, params, out, None, topo) or []
            if t == "lan" and not check(t, params, [], topo)[0]:
                params = pin_addresses(params)
            errors, more = check(t, params, out, topo)
            row["warnings"] += more if row["enabled"] else []
            row["confirm"] = [c["text"] for c in critical.confirmations(t, params, [*out, {"id": 0, "type": t, "params": params, "enabled": True}], topo)]
            row.update(type=t, params=params, text=it.get("text") or intent_text(t, params), parsed={"type": t, "params": parsed["params"]})
    except IBNError as e:
        row["errors"].append(e.detail if isinstance(e.detail, str) else str(e.detail))
    except (IntentError, NeedInfo) as e:
        row["errors"].append(str(e))
    if row.get("type"):
        if row["enabled"]:
            row["errors"] += errors
        else:
            row["warnings"] += [f"{m} Mục này đang tắt nên vẫn nhập được, nhưng chưa sửa thì không bật lên được." for m in errors]
        row["type_label"] = TYPE_LABELS.get(row["type"], row["type"])
        row["summary"] = summarize(row["type"], row["params"])
        same = next((i for i in out if i["type"] == row["type"] and _core(i["params"]) == _core(row["params"])), None)
        if same:
            where = f"mục {-same['id']} của file" if same["id"] < 0 else f"intent #{same['id']} đang có"
            row["errors"].append(f"Trùng hệt {where} ({summarize(same['type'], same['params'])}).")
    return row


def _file_ref(msg):
    """Lỗi / cảnh báo nhắc tới mục khác của file (mã tạm âm) -> ghi theo số thứ tự mục trong file"""
    return re.sub(r"intent #-(\d+)", r"mục \1 của file", msg)


def _file_rows(entries, base, topo, commit, new_item):
    """Kiểm tra lần lượt các mục trên cấu hình base (mục sau thấy mục trước) -> (cấu hình mới, kết quả từng mục)"""
    out, rows = list(base), []
    for k, it in enumerate(entries, 1):
        row = {"index": k, **_file_row(it, out, topo, commit)}
        row["errors"] = [_file_ref(m) for m in row["errors"]]
        row["warnings"] = [_file_ref(m) for m in row["warnings"]]
        rows.append(row)
        if not row["errors"] and row.get("type"):
            out.append(new_item(k, row))
    return out, rows


def file_sample():
    """File khai báo mẫu (YAML)"""
    return {"filename": "intent-mau.yaml", "content": intent_file.SAMPLE, "format": "yaml", "yaml": intent_file.has_yaml()}


def file_export(network, fmt="yaml"):
    """Bộ intent hiện tại của mạng -> file khai báo (YAML, hoặc JSON khi chọn JSON / máy chủ chưa có PyYAML), nhập lại được"""
    key = check_key(network)
    intents, rev = store.current_intents(key)
    name = key.partition(":")[2] or key
    fmt = "yaml" if fmt != "json" and intent_file.has_yaml() else "json"
    doc = {"network": name, "mode": "thay_the",
           "intents": [{"text": i["text"], "type": i["type"], "params": i["params"], **({} if i["enabled"] else {"enabled": False})}
                       for i in intents]}
    head = ""
    if fmt == "yaml":
        head = (f"# Bộ intent của {network_title(key)}, phiên bản #{rev or 0}, xuất lúc {time.strftime('%H:%M %d/%m/%Y (UTC%z)')}.\n"
                "# Nhập lại với mode: thay_the sẽ đưa mạng về đúng bộ intent này; đổi thành mode: them để chỉ thêm vào.\n\n")
    return {"filename": f"intent-{name}-v{rev or 0}.{fmt}", "content": head + intent_file.dump(doc, fmt), "format": fmt,
            "count": len(intents), "revision": rev}


def file_preview(user, network, content, filename=""):
    """Đọc và kiểm tra file khai báo intent (không lưu): từng mục đạt / lỗi, số intent thêm / bỏ, điểm rủi ro"""
    key = check_key(network)
    doc = intent_file.parse(content, filename)
    mode, net, entries = intent_file.entries(doc)
    if not intent_file.network_matches(net, key):
        raise IBNError(400, f"File khai báo cho mạng \"{net}\" nhưng đang chọn {network_title(key)}.")
    intents, rev = store.current_intents(key)
    topo = network_topo(key)
    base = intents if mode == "them" else []
    temp = lambda k, row: {"id": -k, "text": row["text"], "type": row["type"], "params": row["params"], "enabled": row["enabled"]}  # noqa: E731
    after, rows = _file_rows(entries, base, topo, False, temp)
    ok = not any(r["errors"] for r in rows)
    removed = [{"id": i["id"], "summary": summarize(i["type"], i["params"])} for i in intents] if mode == "thay_the" else []
    rk = _risk("import", intents, after, user, key) if ok else None
    return {"network_key": key, "network_label": network_label(key), "filename": filename, "mode": mode,
            "mode_label": intent_file.MODE_LABELS[mode], "items": rows, "ok": ok, "added": len(after) - len(base), "removed": removed,
            "revision": rev, "approval": approval_required_for(user), "risk": rk, "confirm": _file_confirm(rows)}


def _file_confirm(rows):
    """Các điểm phải xác nhận trước khi nhập file, ghi kèm số thứ tự mục"""
    return [{"kind": "file", "text": f"mục {r['index']}: {_file_ref(t)}"} for r in rows for t in r.get("confirm") or []]


def _submitted(items):
    """Các mục gửi lên sau khi xem trước -> mục đã kiểm khuôn (câu kèm kết quả hiểu câu, hoặc khai báo type + params)"""
    if not isinstance(items, list) or not items:
        raise IBNError(400, "Chưa có intent nào để nhập.")
    if len(items) > intent_file.MAX_ITEMS:
        raise IBNError(400, f"Tối đa {intent_file.MAX_ITEMS} intent mỗi lần nhập.")
    out = []
    for k, it in enumerate(items, 1):
        if not isinstance(it, dict) or it.get("kind") not in ("text", "struct") or (it["kind"] == "text" and not it.get("text")):
            raise IBNError(400, f"Mục {k} không đúng khuôn: hãy kiểm tra lại file trước khi gửi.")
        try:
            parsed = _clean_struct({"type": it.get("type"), "params": it.get("params"), "nlu": it.get("nlu")})
        except (IntentError, NeedInfo) as e:
            raise IBNError(400, f"Mục {k}: {e}") from None
        bad = intent_file.params_error(it["type"], it["params"])
        if bad:
            raise IBNError(400, f"Mục {k}: {bad}")
        text = it.get("text") if isinstance(it.get("text"), str) else None
        out.append({"kind": it["kind"], "text": (text or "").strip()[:500] or None, "enabled": it.get("enabled", True) is not False,
                    "parsed": parsed})
    return out


def file_import(user, network, items, mode="them", apply=True, filename=None, approval=None, confirmed=False):
    """Nhập các intent của file khai báo (đã xem trước) thành MỘT phiên bản mới, qua bước phê duyệt như mọi thay đổi"""
    key = check_key(network)
    mode = intent_file.MODES.get(str(mode).strip().lower())
    if not mode:
        raise IBNError(400, 'Chế độ nhập chỉ nhận "them" hoặc "thay_the".')
    entries = _submitted(items)
    name = str(filename or "")[:120] or None
    topo = network_topo(key)
    done = {}
    args = {"network": key, "items": items, "mode": mode, "filename": name, "apply": apply}

    def mutate(intents, conn):
        """Thêm (hoặc thay toàn bộ bằng) các intent của file, kiểm tra từng mục như khi xem trước"""
        base = list(intents) if mode == "them" else []

        def new_item(k, row):
            """Intent mới từ một mục file"""
            return {"id": store.new_intent_id(conn), "text": row["text"], "type": row["type"], "params": row["params"],
                    "enabled": row["enabled"], "created_by": user["username"], "created_at": time.time(), "imported_from": name}

        after, rows = _file_rows(entries, base, topo, True, new_item)
        bad = [r for r in rows if r["errors"]]
        if bad:
            raise IBNError(400, "Không nhập được file: " + " ".join(f"mục {r['index']}: {'; '.join(r['errors'])}" for r in bad[:5]))
        _need_confirm({"confirm": _file_confirm(rows)}, confirmed, approval)
        keep = {i["id"] for i in base}
        done["ids"] = [i["id"] for i in after if i["id"] not in keep]
        gone = f", thay {len(intents)} intent cũ" if mode == "thay_the" and intents else ""
        return after, f"Nhập {len(rows)} intent từ file{f' {name}' if name else ''}{gone}", "import"

    pending, approval = _through_gate(user, key, "import", mutate, "import", args, approval)
    if pending:
        return {"ids": [], "summary": pending["request"]["summary"], **pending}
    rid, summary = _commit(user, key, "import", mutate, approval)
    _close_auto(approval, rid)
    return {"ids": done["ids"], "summary": summary, **_deploy(_actor(user, approval), key, rid, apply, done["ids"] or None),
            **({"auto_approved": True} if (approval or {}).get("auto") else {})}
