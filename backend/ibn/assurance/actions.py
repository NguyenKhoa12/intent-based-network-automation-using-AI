import re
import threading
import time

from .. import config
from ..ai import settings as ai
from ..errors import IBNError
from ..fulfillment.orchestration.orchestrator import LOCK, apply_all, apply_revision
from ..ssot import runtime, store
from ..ssot.audit import audit
from ..ssot.db import db
from ..ssot.network_model import network_label, running_network
from . import compliance

AUTO_FIX_KEY = "assurance_auto_fix"
ACTION_FIX = "Tự khắc phục lệch cấu hình"
ACTION_VERIFY = "Kiểm chứng định kỳ"
ACTION_BOOT = "Áp dụng cấu hình cho mạng vừa khởi động"
BOOT_RETRY = 30
BOOT_TRIES = 5
VERIFY_SOON_S = 5
VERIFY_SOON_TRIES = 12
MODE_TEXT = {"bridge": "switch tự học", "onos": "OVS + ONOS", "ovs": "OVS + controller ngoài"}
_boot = {}
_soon = threading.Lock()
_turn = [0]


def reconcile(user):
    """Đưa mạng đang chạy về đúng phiên bản cấu hình hiện tại của nó (netlab-agent chỉ sửa phần lệch)."""
    return compliance.explain(apply_all(user))


def auto_fix_enabled():
    """Tự khắc phục lệch cấu hình đang bật không"""
    return runtime.setting(AUTO_FIX_KEY, "1" if config.ASSURANCE_AUTO_FIX else "0") == "1"


def set_auto_fix(user, enabled):
    """Bật/tắt tự khắc phục (vòng Assurance vẫn đối chiếu và cảnh báo khi tắt)."""
    runtime.set_setting(AUTO_FIX_KEY, "1" if enabled else "0")
    audit(user, "assurance", "Bật tự khắc phục" if enabled else "Tắt tự khắc phục",
          "Vòng Assurance " + ("tự sửa lệch cấu hình trong phạm vi cho phép" if enabled else "chỉ phát hiện và cảnh báo, không tự sửa"))
    return {"auto_fix": enabled}


def _minutes(seconds):
    """Số giây -> chuỗi phút / giây"""
    return f"{seconds / 60:g} phút" if seconds >= 60 else f"{seconds:g} giây"


def _alert_gist(message):
    """Nội dung cảnh báo bỏ con số lần lặp / lần tự khắc phục (tăng mỗi vòng), dùng để biết cảnh báo có thật sự đổi không"""
    return re.sub(r"\d+ lần", "N lần", message or "")


def _escalate(key, label, message, state):
    """Mở cảnh báo cần người quản trị; cập nhật nội dung mỗi vòng nhưng chỉ ghi nhật ký khi nội dung đổi, không tính con số lần lặp."""
    if not state or state["alert"] != message:
        with db() as c:
            runtime.set_alert(c, key, message)
        if not state or _alert_gist(state["alert"]) != _alert_gist(message):
            audit(None, "assurance", "Cần người quản trị xử lý", f"[{label}] {message}", result="error")
        _alert(key, "drift", message, "critical" if "Vi phạm" in message or "Cao" in message else "warning")
    return {"done": True, "alert": message}


def _alert(key, kind, message, severity="warning"):
    """Mở cảnh báo Assurance (có thông báo) hoặc đóng (thông báo rỗng)"""
    try:
        from ..ssot import alerts
        if message:
            alerts.raise_alert(key, "assurance" if kind == "drift" else kind, kind, message, severity, f"{kind}:{key}")
        else:
            alerts.resolve(f"{kind}:{key}")
    except Exception as e:
        print(f"[ai] BL05: {e}", flush=True)


def _maintenance(key, now):
    """(đang trong lịch bảo trì có tạm dừng tự khắc phục?, khung giờ)."""
    try:
        from ..ssot import maintenance
        return maintenance.fix_paused(key, now)
    except Exception as e:
        print(f"[assurance] lịch bảo trì: {e}", flush=True)
        return False, None


def _cause(st, key, r, now):
    """KP02: nguồn gốc lệch + hành động đề xuất; ghi lịch sử lệch (drift_events)."""
    if not ai.on("KP02"):
        return None
    try:
        from . import drift_cause
        c = drift_cause.classify(r["drift"], key, st, now)
        drift_cause.record(key, st.get("run_id"), r["revision"], r["drift"], c)
        return c
    except Exception as e:
        print(f"[ai] KP02: {e}", flush=True)
        return None


def cycle(now=None):
    """Một vòng Assurance cho mạng đang chạy (xem đầu file)."""
    now = now if now is not None else time.time()
    st, key, why = running_network()
    if why:
        return {"done": False, "reason": why}
    if not LOCK.acquire(blocking=False):
        return {"done": False, "reason": "Đang có thao tác khác trên mạng."}
    try:
        before = runtime.network_state(key)
        try:
            r = compliance.check_config(st, key)
        except IBNError as e:
            return {"done": False, "reason": e.detail}
        label = network_label(key)
        items = compliance.describe_all(r["drift"], r["intents"])
        if not items:
            if before and before["alert"]:
                with db() as c:
                    runtime.set_alert(c, key, None)
                audit(None, "assurance", "Hết lệch cấu hình", f"[{label}] cấu hình trên switch đã khớp phiên bản #{r['revision']}")
            _alert(key, "drift", None)
            return {"done": True, "drift": 0}

        text = compliance.summary(items)
        cause = _cause(st, key, r, now)
        why_ai = (f" Nguyên nhân có thể (AI, {cause['how']}): {cause['label']} ({cause['confidence']:.0%}) — đề xuất: "
                  f"{cause['action_label']}.") if cause else ""
        if not before or before["drift"] != r["drift"]:
            audit(None, "assurance", "Phát hiện lệch cấu hình", f"[{label}] phiên bản #{r['revision']}: {text}{why_ai}", result="error")
        state = runtime.network_state(key)
        paused, win = _maintenance(key, now)
        if paused:
            if not before or before["drift"] != r["drift"]:
                audit(None, "assurance", "Tạm dừng tự khắc phục (bảo trì)",
                      f"[{label}] lịch bảo trì #{win['id']} ({win['reason']}) tới {time.strftime('%H:%M %d/%m', time.localtime(win['end']))}: "
                      f"giữ nguyên {len(items)} điểm lệch, hết giờ bảo trì vòng Assurance xử lý lại như thường")
            return {"done": True, "drift": len(items), "paused": True, "maintenance": win["id"]}
        if not auto_fix_enabled():
            return _escalate(key, label, f"Tự khắc phục đang tắt. {text}{why_ai}", state)
        severe = any(d["severity"] == "high" for d in items) or bool(cause and cause["cause"] == "onos_restart")
        wait_more = bool(cause and cause["action"] == "wait" and r["streak"] <= config.ASSURANCE_CONFIRM)
        if r["streak"] < (1 if severe else config.ASSURANCE_CONFIRM) or (wait_more and not severe):
            return {"done": True, "drift": len(items), "waiting": True, "cause": cause and cause["cause"]}
        recent = [t for t in state["fixes"] if now - t < config.ASSURANCE_WINDOW]
        if len(recent) >= config.ASSURANCE_MAX_FIXES:
            return _escalate(key, label, f"Lệch cấu hình lặp lại: đã tự khắc phục {len(recent)} lần trong "
                                         f"{_minutes(config.ASSURANCE_WINDOW)} mà vẫn bị đổi lại, tạm dừng tự khắc phục. {text}{why_ai}", state)
        if cause and cause["action"] == "alert":
            return _escalate(key, label, f"Lệch cấu hình lặp lại {cause['repeat']} lần trong 1 giờ (AI: {cause['label']}) — "
                                         f"không sửa đè, cần người quản trị kiểm tra. {text}", state)

        res = apply_revision(None, st, key, r["revision"], r["intents"], action=ACTION_FIX,
                             note=f"sửa {len(items)} điểm lệch" + (f" ({cause['label']})" if cause else ""), category="assurance")
        with db() as c:
            runtime.note_fix(c, key, now, config.ASSURANCE_WINDOW)
        if not res.get("applied") or res.get("failed") or res.get("drift"):
            left = compliance.summary(compliance.describe_all(res.get("drift"), r["intents"])) if res.get("drift") else ""
            why = res.get("reason") or "; ".join(f"intent #{f['id']}: {f['error']}" for f in res.get("failed", [])) or left
            return _escalate(key, label, f"Đã tự khắc phục nhưng chưa hết lệch — {why}", runtime.network_state(key))
        if state["alert"]:
            with db() as c:
                runtime.set_alert(c, key, None)
        _alert(key, "drift", None)
        return {"done": True, "drift": len(items), "fixed": True, "changes": len(res.get("changes", [])),
                "cause": cause and cause["cause"]}
    finally:
        LOCK.release()


def verify_soon(delay=VERIFY_SOON_S):
    """Ngay sau một thay đổi: kiểm chứng toàn bộ intent ở luồng nền, chỉ cảnh báo; không đạt thì đo lại trước khi báo. -> luồng nền (None nếu đang có một luồng chờ)"""
    if not _soon.acquire(blocking=False):
        return None
    _turn[0] += 1
    turn = _turn[0]

    def run():
        """Chờ mạng ổn định, đo; mạng đang bận hoặc chưa đạt thì đo lại, tối đa VERIFY_SOON_TRIES lần"""
        released = False
        try:
            for _ in range(VERIFY_SOON_TRIES):
                time.sleep(delay)
                if not released:
                    _soon.release()
                    released = True
                if turn != _turn[0]:
                    return
                r = verify_cycle("change")
                if r.get("done") and not r.get("waiting"):
                    return
        except Exception as e:
            print(f"[assurance-change] lỗi: {e}", flush=True)
        finally:
            if not released:
                _soon.release()

    th = threading.Thread(target=run, name="assurance-change", daemon=True)
    th.start()
    return th


def verify_cycle(trigger="periodic"):
    """Một lần kiểm chứng bằng ping toàn bộ intent của mạng đang chạy: định kỳ, hoặc ở nền sau một thay đổi (change)."""
    st, key, why = running_network()
    if why:
        return {"done": False, "reason": why}
    if not LOCK.acquire(blocking=False):
        return {"done": False, "reason": "Đang có thao tác khác trên mạng."}
    LOCK.release()
    if not compliance.deployed(st, key):
        return {"done": False, "reason": "Chưa áp dụng cấu hình lên lần chạy mạng này."}
    try:
        v = compliance.verify(None, None, trigger=trigger, log=False)
    except IBNError as e:
        return {"done": False, "reason": e.detail}

    label = network_label(key)
    bad = [ck for it in v["intents"] for ck in it["checks"] if not ck["ok"]]
    leak = [ck for ck in bad if ck.get("kind") not in ("path", "bandwidth") and not ck["expect"]]
    with db() as c:
        streak = runtime.save_periodic(c, key, not bad)
    state = runtime.network_state(key)
    if not bad:
        if state and state["verify_alert"]:
            with db() as c:
                runtime.set_verify_alert(c, key, None)
            audit(None, "assurance", ACTION_VERIFY, f"[{label}] đạt trở lại: {v['passed']}/{v['total']} phép thử đạt, "
                                                    f"phiên bản #{v['revision']}")
        _alert(key, "verify", None)
        if ai.on("KP01"):
            from . import diagnose
            diagnose.clear(key)
        return {"done": True, "passed": v["passed"], "total": v["total"]}
    if streak < (config.ASSURANCE_CONFIRM if not leak else 2 if trigger == "change" else 1):
        return {"done": True, "passed": v["passed"], "total": v["total"], "waiting": True}
    diag = None
    if ai.on("KP01"):
        try:
            from . import diagnose, sdwan as sdwan_assurance
            diag = diagnose.run(key, v, (state or {}).get("drift"), bool(sdwan_assurance._alerts.get(key)))
        except Exception as e:
            print(f"[ai] KP01: {e}", flush=True)

    head = "Vi phạm cách ly — " if leak else ""
    drift = (state or {}).get("drift")
    if drift:
        where = f"Có {len(drift)} điểm lệch cấu hình trên switch, vòng đối chiếu sẽ xử lý."
    elif drift == []:
        where = ("Cấu hình trên switch khớp intent nên áp dụng lại không sửa được: nguyên nhân nằm ngoài phạm vi intent "
                 "(liên kết, cổng nối giữa các switch, flow không thuộc intent, host).")
    else:
        where = "Chưa đối chiếu được cấu hình trên switch."
    detail = "; ".join(compliance.check_text(ck) for ck in (leak or bad)[:3]) + ("; ..." if len(leak or bad) > 3 else "")
    message = f"{head}Kiểm chứng {'sau thay đổi' if trigger == 'change' else 'định kỳ'}: {v['passed']}/{v['total']} phép thử đạt — {detail}. {where}"
    if diag:
        message += f" Nguyên nhân có thể (AI): {diag['summary']}."
    if not state or state["verify_alert"] != message:
        with db() as c:
            runtime.set_verify_alert(c, key, message)
        audit(None, "assurance", ACTION_VERIFY, f"[{label}] {message}", result="error", revision_id=v["revision"])
        _alert(key, "verify", message, "critical" if leak else "warning")
    return {"done": True, "passed": v["passed"], "total": v["total"], "alert": message, "diagnosis": diag}


def controller_alert(st, key):
    """Switch SDN chạy dự phòng vì lúc dựng mạng không kết nối được ONOS -> cảnh báo nghiêm trọng (như NMS báo mất controller)"""
    akey = f"monitor:sdn_controller:{key}"
    try:
        from ..ssot import alerts
        if st.get("fallback"):
            alerts.raise_alert(key, "monitor", "sdn_controller",
                               "Mất kết nối SDN controller ONOS lúc dựng mạng: các switch SDN (campus khai báo sdn=onos) đang "
                               "chạy chế độ dự phòng như switch thường — luật của intent cài bằng ovs-ofctl thay vì qua ONOS, "
                               "Hạ tầng › SDN Controller không có dữ liệu. Bật ONOS (sudo docker start onos) rồi khởi động lại "
                               "mạng: sudo systemctl restart netlab-agent. Chi tiết: " + str(st["fallback"]), "critical", akey,
                               detail={"fallback": st["fallback"]})
        else:
            alerts.resolve(akey)
    except Exception as e:
        print(f"[assurance] cảnh báo controller: {e}", flush=True)


def _boot_alert(key, message):
    """Mở / đóng cảnh báo áp dụng lại intent lúc khởi động"""
    try:
        from ..ssot import alerts
        akey = f"assurance:redeploy:{key}"
        if message:
            alerts.raise_alert(key, "assurance", "redeploy", message, "critical", akey)
        else:
            alerts.resolve(akey)
    except Exception as e:
        print(f"[assurance] cảnh báo áp dụng lại: {e}", flush=True)


def redeploy_cycle(now=None):
    """Mạng vừa khởi động (lần chạy mới chưa nhận cấu hình): ghi nhật ký, báo ONOS dự phòng, áp dụng phiên bản intent hiện tại"""
    now = now if now is not None else time.time()
    st, key, why = running_network()
    if why:
        return {"done": False, "reason": why}
    if compliance.deployed(st, key) is not None:
        return {"done": True, "deployed": True}
    run = st.get("run_id")
    seen = _boot.get(key)
    if not seen or seen["run"] != run:
        seen = _boot[key] = {"run": run, "tries": 0, "next": now}
        mode = MODE_TEXT.get(st.get("switch"), st.get("switch"))
        fallback = f" — ONOS không kết nối được, switch SDN chạy dự phòng: {st['fallback']}" if st.get("fallback") else ""
        audit(None, "network", "Mạng khởi động", f"[{network_label(key)}] {mode} (theo kiến trúc){fallback}")
        controller_alert(st, key)
    if seen["tries"] >= BOOT_TRIES:
        return {"done": False, "reason": f"Đã thử áp dụng {BOOT_TRIES} lần không được, chờ người quản trị."}
    if now < seen["next"]:
        return {"done": False, "waiting": True}
    seen["tries"] += 1
    seen["next"] = now + BOOT_RETRY
    try:
        from ..nms import branches
        branches.restore(st, key)
    except Exception as e:
        print(f"[assurance] dựng lại chi nhánh đã mở: {e}", flush=True)
    try:
        from ..nms import onboarding
        onboarding.restore(st, key)
    except Exception as e:
        print(f"[assurance] khôi phục thiết bị đã tiếp nhận: {e}", flush=True)
    intents, rid = store.current_intents(key)
    res = apply_revision(None, st, key, rid, intents, action=ACTION_BOOT, note="mạng vừa khởi động")
    if res.get("applied"):
        _boot_alert(key, None)
        return {"done": True, "applied": True, "ok": res.get("ok"), "total": res.get("total")}
    if seen["tries"] >= BOOT_TRIES:
        _boot_alert(key, f"Không áp dụng được cấu hình intent cho mạng vừa khởi động ({BOOT_TRIES} lần thử): "
                         f"{res.get('reason')}. Kiểm tra netlab-agent rồi bấm Áp dụng lại ở Intent & chính sách › Danh sách intent.")
    return {"done": False, "reason": res.get("reason"), "tries": seen["tries"]}


def _loop(name, interval, fn, stop):
    """Chạy fn định kỳ trong luồng nền; interval là số giây hoặc hàm trả số giây cho lượt tới."""
    def run():
        """Vòng chạy fn định kỳ đến khi dừng"""
        while not stop.wait(interval() if callable(interval) else interval):
            try:
                fn()
            except Exception as e:
                print(f"[{name}] lỗi: {e}")

    threading.Thread(target=run, name=name, daemon=True).start()


def start_loop():
    """Chạy các vòng nền (backend gọi một lần khi khởi động): áp dụng cấu hình cho mạng vừa khởi động, vòng Assurance"""
    stop = threading.Event()
    if config.REDEPLOY_INTERVAL > 0:
        _loop("redeploy", config.REDEPLOY_INTERVAL, redeploy_cycle, stop)
    if config.ASSURANCE_INTERVAL > 0:
        _loop("assurance", config.ASSURANCE_INTERVAL, cycle, stop)
    if config.ASSURANCE_VERIFY_INTERVAL > 0:
        from . import adaptive
        _loop("assurance-verify", lambda: adaptive.interval(config.ASSURANCE_VERIFY_INTERVAL, floor=30), verify_cycle, stop)
    return stop
