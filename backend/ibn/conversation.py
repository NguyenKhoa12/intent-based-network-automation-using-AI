import threading
import time
import traceback

from . import lifecycle
from .adapters import agent
from .errors import IBNError
from .ssot import chats, store
from .ssot.network_model import check_key

MAX_TEXT = 2000
TITLE_LEN = 80
ANSWER_TIMEOUT = 300
PREVIEW_TTL = 300
SOURCES = ("chat", "voice", "suggestion", "form")
CRASHED = "Hệ thống gặp lỗi khi xử lý câu này. Bấm Gửi lại để thử lần nữa."
TIMED_OUT = f"Quá {ANSWER_TIMEOUT // 60} phút chưa xử lý xong câu này. Bấm Gửi lại để thử lần nữa."
STALE = "Bản xem trước này đã cũ so với mạng hiện tại: xem trước lại rồi mới áp dụng."

_busy = {}
_lock = threading.RLock()


def _uid(user):
    """Mã định danh của tài khoản đang đăng nhập"""
    uid = (user or {}).get("uid")
    if uid is None:
        raise IBNError(403, "Tài khoản chưa có mã định danh nên chưa dùng được trò chuyện: đăng nhập lại rồi thử tiếp.")
    return uid


def _own(user, sid):
    """Phiên trò chuyện của chính người này, không có thì báo lỗi 404"""
    s = chats.session(_uid(user), sid)
    if not s:
        raise IBNError(404, "Không có phiên trò chuyện này.")
    return s


def _own_message(user, sid, mid, *kinds):
    """Câu trả lời của hệ thống trong phiên của chính người này"""
    s = _own(user, sid)
    m = chats.message(sid, mid)
    if not m or m["role"] != "bot" or (kinds and m.get("kind") not in kinds):
        raise IBNError(404, "Không có câu trả lời này trong phiên trò chuyện.")
    return s, m


def _now(sid):
    """Việc đang chạy của phiên (None nếu rảnh); câu trả lời quá giờ thì ghi báo lỗi và trả phiên"""
    with _lock:
        b = _busy.get(sid)
        if b and b["what"] == "chat" and time.time() - b["since"] > ANSWER_TIMEOUT:
            _busy.pop(sid)
            chats.add(sid, "bot", {"kind": "error", "text": TIMED_OUT, "choices": []})
            b = None
        return {"what": b["what"], "message": b["message"], "elapsed": round(time.time() - b["since"], 1)} if b else None


def _claim(sid, what, mid=None):
    """Giữ phiên trong lúc xử lý ở nền -> vé của việc này; phiên đang bận thì báo lỗi 409"""
    with _lock:
        if _now(sid):
            raise IBNError(409, "Phiên này đang xử lý yêu cầu trước, chờ xong rồi gửi tiếp.")
        ticket = object()
        _busy[sid] = {"what": what, "message": mid, "since": time.time(), "ticket": ticket}
        return ticket


def _holds(sid, ticket):
    """Việc cầm vé này còn giữ phiên không (đã quá giờ thì không)"""
    return ticket is not None and (_busy.get(sid) or {}).get("ticket") is ticket


def _release(sid, ticket):
    """Trả phiên sau khi xử lý xong"""
    with _lock:
        if _holds(sid, ticket):
            _busy.pop(sid)


def _spawn(sid, ticket, job):
    """Chạy việc ở nền (rời trang vẫn chạy tiếp), xong thì trả phiên"""
    def run():
        """Chạy việc rồi trả phiên kể cả khi lỗi"""
        try:
            job()
        except Exception:
            traceback.print_exc()
        finally:
            _release(sid, ticket)

    threading.Thread(target=run, name=f"chat-{sid}", daemon=True).start()


def _view(s):
    """Phiên kèm việc đang chạy"""
    return {**s, "busy": _now(s["id"])}


def _basis(key):
    """Trạng thái mạng lúc xem trước: phiên bản cấu hình và lần dựng mạng"""
    return {"revision": store.current_intents(key)[1], "run": agent.status().get("run_id")}


def _is_open(m):
    """Câu trả lời còn chờ người dùng áp dụng hoặc hủy"""
    st = m.get("state") or {}
    return m["role"] == "bot" and m.get("kind") in ("ready", "plan", "goal") and not any(st.get(k) for k in ("done", "cancelled", "replaced"))


def _stale(m, basis):
    """Bản xem trước đã cũ: cấu hình hoặc mạng đã đổi, hoặc xem trước quá lâu"""
    return m.get("basis") != basis or time.time() - (m.get("previewed_at") or 0) > PREVIEW_TTL


def listing(user, network):
    """Danh sách phiên trò chuyện của người đang đăng nhập"""
    return {"sessions": [_view(s) for s in chats.sessions(_uid(user), check_key(network))]}


def detail(user, sid):
    """Một phiên và mọi tin nhắn; câu trả lời còn chờ áp dụng thì kèm dấu "bản xem trước đã cũ\""""
    s = _view(_own(user, sid))
    log = chats.messages(sid)
    waiting = [] if s["busy"] else [m for m in log if _is_open(m)]
    if waiting:
        basis = _basis(s["network"])
        for m in waiting:
            m["stale"] = _stale(m, basis)
    return {"session": s, "messages": log, "busy": s["busy"]}


def rename(user, sid, title):
    """Đổi tên một phiên trò chuyện"""
    _own(user, sid)
    title = " ".join((title or "").split())[:TITLE_LEN]
    if not title:
        raise IBNError(400, "Tên phiên không được để trống.")
    chats.rename(_uid(user), sid, title)
    return {"session": _view(_own(user, sid))}


def remove(user, sid):
    """Xóa một phiên trò chuyện (intent đã tạo từ phiên này vẫn giữ nguyên)"""
    _own(user, sid)
    if _now(sid):
        raise IBNError(409, "Phiên này đang xử lý yêu cầu, chờ xong rồi xóa.")
    chats.delete(_uid(user), sid)
    return {"ok": True}


def _picked(user, key, sid, choice, fix):
    """Nút người dùng vừa bấm trong câu trả lời trước -> nội dung tin nhắn gửi đi"""
    ref = choice or fix
    _, m = _own_message(user, sid, ref.get("message"))
    items = m.get("choices" if choice else "fixes") or []
    i = ref.get("index")
    if type(i) is not int or not 0 <= i < len(items):
        raise IBNError(400, "Lựa chọn này không còn trong câu trả lời.")
    c = items[i]
    if choice:
        return {"text": c["label"], "sentence": c["send"], "parsed": c.get("parsed"), "goal": c.get("goal"), "source": c.get("source") or "chat"}
    try:
        lifecycle.fix_choice(user, key, [{k: f.get(k) for k in ("kinds", "changes", "op", "data")} for f in items], i)
    except IBNError as e:
        print(f"[chat] BL01 không ghi được lựa chọn: {e.detail}", flush=True)
    edit = c.get("edit_id")
    return {"text": f"Sửa intent #{edit}: {c['text']}" if edit else c["text"], "sentence": c["text"],
            "parsed": {"type": c["type"], "params": c["params"]}, "source": "fix", "edit_id": edit}


def _typed(text, source, mode):
    """Câu người dùng gõ, nói hoặc lập từ biểu mẫu -> nội dung tin nhắn"""
    text = (text or "").strip()[:MAX_TEXT]
    if not text:
        raise IBNError(400, "Chưa nhập yêu cầu.")
    return {"text": text, "sentence": text, "source": source if source in SOURCES else "chat", "mode": "plan" if mode == "plan" else None}


def _sent_view(uid, sid, message):
    """Kết quả nhận một tin nhắn"""
    s = _view(chats.session(uid, sid))
    return {"session": s, "message": message, "busy": s["busy"]}


def send(user, network, sid=None, text="", source=None, mode=None, choice=None, fix=None, client_id=None):
    """Nhận một tin nhắn: ghi ngay vào phiên (chưa có phiên thì mở phiên mới), trả lời ở nền; trùng mã đã gửi thì không ghi lại"""
    key, uid = check_key(network), _uid(user)
    client_id = str(client_id)[:64] if client_id else None
    old = chats.sent(uid, client_id) if client_id else None
    if old:
        return _sent_view(uid, *old)
    if sid is not None and _own(user, sid)["network"] != key:
        raise IBNError(400, "Phiên trò chuyện này thuộc mạng khác.")
    if (choice or fix) and sid is None:
        raise IBNError(400, "Chưa chọn phiên trò chuyện.")
    ticket = _claim(sid, "chat") if sid is not None else None
    try:
        body = _picked(user, key, sid, choice, fix) if choice or fix else _typed(text, source, mode)
        made = chats.post(uid, key, sid, body["text"][:TITLE_LEN], {k: v for k, v in body.items() if v is not None}, client_id)
        if not made:
            _release(sid, ticket)
            return _sent_view(uid, *chats.sent(uid, client_id))
        sid, m = made
        ticket = ticket or _claim(sid, "chat")
        _spawn(sid, ticket, lambda: _answer(user, key, sid, m, ticket))
    except Exception:
        _release(sid, ticket)
        raise
    return _sent_view(uid, sid, m)


def retry(user, sid):
    """Gửi lại tin nhắn cuối chưa có câu trả lời (lỗi, hết giờ, máy chủ khởi động lại giữa chừng), không ghi thêm tin nhắn"""
    s = _own(user, sid)
    ticket = _claim(sid, "chat")
    try:
        log = chats.messages(sid)
        last = log[-1] if log else None
        if last and last["role"] == "bot" and last.get("kind") == "error":
            chats.drop(sid, last["id"])
            last = log[-2] if len(log) > 1 else None
        if not last or last["role"] != "user":
            raise IBNError(400, "Tin nhắn cuối đã có câu trả lời.")
        _spawn(sid, ticket, lambda: _answer(user, s["network"], sid, last, ticket))
    except Exception:
        _release(sid, ticket)
        raise
    return {"busy": _now(sid)}


def _thread(sid):
    """Câu trả lời gần nhất còn dở của phiên (để ghép tin nhắn trả lời câu hỏi); đã áp dụng hoặc hủy thì không còn"""
    last = next((m for m in reversed(chats.messages(sid)) if m["role"] == "bot" and m.get("kind") != "error"), None)
    st = (last or {}).get("state") or {}
    return None if not last or st.get("done") or st.get("cancelled") else last


def _understand(key, sent, pending):
    """Câu trả lời cho một tin nhắn: phân rã, sửa intent đã có, hoặc một lượt trò chuyện"""
    sentence, parsed = sent["sentence"], sent.get("parsed")
    if sent.get("goal"):
        return lifecycle.chat(key, sentence, goal=sent["goal"])
    if sent.get("mode") == "plan":
        return lifecycle.chat_decompose(key, sentence)
    if sent.get("edit_id"):
        return {**lifecycle.chat_edit(key, sentence, sent["edit_id"], parsed), "edit_id": sent["edit_id"]}
    return lifecycle.chat(key, sentence, None if parsed or sent.get("source") == "form" else pending, parsed)


def _stamp(user, key, reply, basis):
    """Ghi vào câu trả lời: thời điểm và trạng thái mạng lúc xem trước, có phải chờ duyệt không, có ngoài phạm vi chi nhánh không"""
    if reply.get("kind") in ("ready", "plan", "goal"):
        reply.update(basis=basis, previewed_at=time.time())
    if reply.get("goal"):
        reply["goal"]["approval"] = lifecycle.approval_required_for(user)
    if reply.get("preview"):
        reply["preview"]["approval"] = lifecycle.approval_required_for(user)
    if reply.get("plan"):
        reply["plan"]["approval"] = lifecycle.approval_required_for(user)
    return lifecycle.mark_scope(user, key, reply)


def _answer(user, key, sid, sent, ticket):
    """Hiểu tin nhắn rồi ghi câu trả lời vào phiên; việc đã quá giờ thì bỏ kết quả"""
    asked, source = _thread(sid) or {}, sent.get("source")
    prev = asked.get("origin")
    try:
        basis = _basis(key)
        reply = _stamp(user, key, _understand(key, sent, asked.get("pending")), basis)
        if prev and (sent.get("parsed") or reply.get("filled")):
            reply["origin"] = {**prev, **({"source": source} if source not in (None, "chat") else {})}
        else:
            reply["origin"] = {"text": sent["sentence"], "source": source or "chat"}
    except IBNError as e:
        reply = {"kind": "error", "text": str(e.detail), "choices": []}
    except Exception:
        traceback.print_exc()
        reply = {"kind": "error", "text": CRASHED, "choices": []}
    with _lock:
        if _holds(sid, ticket):
            if reply.get("filled") and asked.get("kind") == "plan":
                chats.set_state(sid, asked["id"], replaced=True)
            chats.add(sid, "bot", reply)
            _busy.pop(sid)


def _must_open(m):
    """Chặn bấm lại câu trả lời đã áp dụng hoặc đã hủy"""
    if not _is_open(m):
        raise IBNError(409, "Yêu cầu này đã được áp dụng hoặc đã hủy.")


def _start(user, sid, mid, what, *kinds, fresh=True):
    """Giữ phiên để làm việc trên một câu trả lời còn mở; fresh: bắt buộc bản xem trước còn đúng với mạng hiện tại"""
    s, _ = _own_message(user, sid, mid, *kinds)
    ticket = _claim(sid, what, mid)
    try:
        m = chats.message(sid, mid)
        _must_open(m)
        if fresh and _stale(m, _basis(s["network"])):
            raise IBNError(409, STALE, {"stale": True})
    except Exception:
        _release(sid, ticket)
        raise
    return s, m, ticket


def recheck(user, sid, mid):
    """Xem trước lại một yêu cầu chưa áp dụng theo cấu hình và mạng hiện tại, chạy ở nền (không gọi lại LLM)"""
    s, m, ticket = _start(user, sid, mid, "recheck", "ready", "plan", "goal", fresh=False)
    key = s["network"]

    def job():
        """Tính lại bản xem trước, giữ câu gốc và cách hiểu câu ban đầu"""
        old = {k: v for k, v in m.items() if k not in ("id", "role", "time")}
        try:
            basis = _basis(key)
            again = {"plan": _replan, "goal": _regoal}.get(m["kind"], _repreview)
            new = {**old, **again(key, m)}
            chats.replace(sid, mid, {**_stamp(user, s["network"], new, basis), "state": {**(m.get("state") or {}), "error": None, "confirm": None, "rechecked": time.time()}})
        except IBNError as e:
            chats.set_state(sid, mid, error=str(e.detail), confirm=None)
        except Exception:
            traceback.print_exc()
            chats.set_state(sid, mid, error="Hệ thống gặp lỗi khi xem trước lại. Thử lại sau ít phút.", confirm=None)

    _spawn(sid, ticket, job)
    return {"busy": _now(sid)}


def _repreview(key, m):
    """Bản xem trước mới của một intent; giờ trái ràng buộc thì thành câu trả lời không hợp lệ"""
    if m.get("edit_id"):
        new = lifecycle.chat_edit(key, m["preview"]["text"], m["edit_id"], m["parsed"])
    else:
        new = lifecycle.chat(key, m["preview"]["text"], None, m["parsed"])
    if new.get("preview"):
        new["preview"]["nlu"] = m["preview"].get("nlu")
    return {"preview": None, "parsed": None, **new}


def _regoal(key, m):
    """Các phương án của câu nêu mục tiêu tính lại theo cấu hình và mạng hiện tại (đã đạt rồi thì báo đã đạt)"""
    return {"goal": None, **lifecycle.chat_goal(key, m["goal"]["goal"])}


def _replan(key, m):
    """Kế hoạch với các bước chưa tạo được kiểm tra lại trên cấu hình hiện tại"""
    steps, done = m["plan"]["steps"], (m.get("state") or {}).get("steps") or {}
    rest = [i for i in range(len(steps)) if not (done.get(str(i)) or {}).get("ok")]
    new = lifecycle.chat_replan(key, [m["plan"]["items"][i] for i in rest])
    merged = list(steps)
    for i, st in zip(rest, new["steps"]):
        merged[i] = st
    return {"plan": {**m["plan"], "steps": merged, "ok": new["ok"] + len(steps) - len(rest), "confirm": new["confirm"]}}


def apply(user, sid, mid, confirmed=False, deploy=True, reason=None):
    """Lưu intent của một câu trả lời sẵn sàng (deploy: áp dụng lên mạng luôn), chạy ở nền"""
    s, m, ticket = _start(user, sid, mid, "apply", "ready")

    def job():
        """Lưu, áp dụng, kiểm chứng rồi ghi kết quả vào tin nhắn"""
        text = m["preview"]["text"]
        try:
            extra = {"confirmed": confirmed, "origin": m.get("origin"), "parsed": lifecycle.client_parsed(m.get("parsed")), "reason": reason}
            if m.get("edit_id"):
                r = {"op": "update", "id": m["edit_id"], **lifecycle.update(user, s["network"], m["edit_id"], text, None, deploy, **extra)}
            else:
                r = lifecycle.create(user, s["network"], text, deploy, **extra)
            chats.set_state(sid, mid, done=time.time(), error=None, confirm=None, result=r)
        except IBNError as e:
            chats.set_state(sid, mid, error=str(e.detail), confirm=(e.extra or {}).get("confirm"))
        except Exception:
            traceback.print_exc()
            chats.set_state(sid, mid, error="Hệ thống gặp lỗi khi lưu. Xem Danh sách intent để biết đã lưu chưa rồi thử lại.")

    _spawn(sid, ticket, job)
    return {"busy": _now(sid)}


def cancel(user, sid, mid):
    """Bỏ một yêu cầu chưa áp dụng"""
    _, _, ticket = _start(user, sid, mid, "cancel", fresh=False)
    chats.set_state(sid, mid, cancelled=time.time())
    _release(sid, ticket)
    return {"ok": True}


def runnable(plan, done):
    """Các bước của kế hoạch tạo được và chưa tạo -> [(vị trí, bước)]"""
    return [(i, s) for i, s in enumerate(plan["steps"])
            if not (s.get("error") or s.get("missing") or s.get("errors")) and not (done.get(str(i)) or {}).get("ok")]


def run_plan(user, sid, mid, confirmed=False, reason=None):
    """Tạo lần lượt các bước hợp lệ của kế hoạch ở nền, dừng ở bước lỗi đầu tiên; chạy lại thì bỏ qua bước đã tạo"""
    s, m, ticket = _start(user, sid, mid, "run", "plan")
    done = dict((m.get("state") or {}).get("steps") or {})
    steps = runnable(m["plan"], done)
    if not steps:
        _release(sid, ticket)
        raise IBNError(400, "Kế hoạch này không còn bước nào để tạo.")
    origin = {"text": m["plan"].get("text"), "source": "chat"}

    def job():
        """Tạo từng bước, ghi tiến độ sau mỗi bước"""
        for i, st in steps:
            try:
                r = lifecycle.create(user, s["network"], st["text"], True, confirmed=confirmed, origin=origin,
                                     parsed=lifecycle.client_parsed(st.get("understood")), reason=reason)
                done[str(i)] = {"ok": True, "id": r.get("id"), "revision": r.get("revision"), "request": (r.get("request") or {}).get("id")}
                chats.set_state(sid, mid, steps=done, confirm=None)
            except IBNError as e:
                done[str(i)] = {"ok": False, "msg": str(e.detail)}
                chats.set_state(sid, mid, steps=done, confirm=(e.extra or {}).get("confirm"))
                return
        if all((done.get(str(i)) or {}).get("ok") for i in range(len(m["plan"]["steps"]))):
            chats.set_state(sid, mid, done=time.time())

    _spawn(sid, ticket, job)
    return {"busy": _now(sid)}


def run_goal(user, sid, mid, option, confirmed=False, deploy=True, reason=None):
    """Lưu cả bộ intent con của phương án được chọn thành một phiên bản, chạy ở nền; một intent con hỏng thì quay lui cả bộ"""
    s, m, ticket = _start(user, sid, mid, "goal", "goal")
    options = m["goal"]["options"]
    if type(option) is not int or not 0 <= option < len(options):
        _release(sid, ticket)
        raise IBNError(400, "Phương án này không còn trong câu trả lời.")

    def job():
        """Ghi lượt chọn, lưu, áp dụng, kiểm chứng rồi ghi kết quả vào tin nhắn"""
        try:
            try:
                lifecycle.goal_choice(user, s["network"], m["goal"]["goal"], options, option)
            except Exception as e:
                print(f"[chat] không ghi được lượt chọn phương án: {e}", flush=True)
            r = lifecycle.goal_apply(user, s["network"], m["goal"]["sentence"], options[option]["items"], deploy, confirmed=confirmed, reason=reason)
            chats.set_state(sid, mid, done=time.time(), chosen=option, error=None, confirm=None, result=r)
        except IBNError as e:
            chats.set_state(sid, mid, chosen=option, error=str(e.detail), confirm=(e.extra or {}).get("confirm"))
        except Exception:
            traceback.print_exc()
            chats.set_state(sid, mid, error="Hệ thống gặp lỗi khi lưu. Xem Danh sách intent để biết đã lưu chưa rồi thử lại.")

    _spawn(sid, ticket, job)
    return {"busy": _now(sid)}
