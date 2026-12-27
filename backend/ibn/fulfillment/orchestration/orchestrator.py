import threading
import time

from ... import config
from ...adapters import agent
from ...errors import IBNError
from ...intent import summarize
from ...ssot import runtime, store, wan
from ...ssot.audit import audit
from ...ssot.db import db
from ...ssot.network_model import live_topo, network_label, running_network
from ..planning.planner import PLAN_VERSION, bind, compile_revision
from ..translation import sdwan

ACTION = "Áp dụng cấu hình lên Mininet"
OLD_AGENT = (
    "Dịch vụ netlab-agent đang chạy code cũ (chưa có áp dụng theo chênh lệch / đọc cấu hình thật trên switch). "
    "Khởi động lại dịch vụ (sudo systemctl restart netlab-agent) rồi áp dụng lại."
)
NEEDED_OPS = ("apply_plan", "observe", "route_get", "bandwidth")
LOCK = threading.RLock()
_applied = [0]


def _hint(error):
    """BL02: nguyên nhân + cách xử lý cho lỗi áp dụng intent (kho tri thức lỗi); không có -> None."""
    if not error:
        return None
    try:
        from ... import errkb
        return errkb.hint(error, "apply")
    except Exception:
        return None


def check_agent(st):
    """netlab-agent kê khai các lệnh nó nhận (status.ops); thiếu lệnh cần dùng nghĩa là dịch vụ còn chạy code cũ."""
    if any(op not in st.get("ops", []) for op in NEEDED_OPS):
        raise IBNError(503, OLD_AGENT)


def routes_for(st, key, intents, model=None):
    """Đường đang dùng của từng intent SD-WAN đang bật trên lần chạy mạng"""
    items = [i for i in intents if i["enabled"] and i["type"] == "sdwan"]
    if not items:
        return {}
    model = model if model is not None else (live_topo() or {}).get("sdwan")
    if not model:
        return {}
    run_id, now, hub = st.get("run_id"), time.time(), model["hub"]
    cur = wan.paths(key, run_id)
    history = None
    out = {}
    with db() as c:
        for i in items:
            paths = {}
            for a, b in sdwan.target_links(i["params"], model):
                link = sdwan.link_id(a, b, hub)
                row = cur.get((i["id"], link))
                if row and sdwan.valid_path(i["params"], model, a, b, row["wan"]):
                    paths[link] = row["wan"]
                    continue
                if history is None:
                    history = wan.recent(key, run_id)
                d = sdwan.decide(i["params"], model, a, sdwan.history_of(history, model, a, b), peer=b)
                if "+" in d["wan"] and not balance_ok(st):
                    d = {**d, "wan": d["wan"].split("+")[0], "reason": f"{d['reason']} (netlab-agent chưa hỗ trợ chia tải)"}
                wan.set_path(c, key, run_id, i["id"], link, d["wan"], d["reason"], now)
                paths[link] = d["wan"]
            out[i["id"]] = {"hub": hub, "paths": paths}
    return out


def translate(intents):
    """Hàm dịch dùng khi tạo phiên bản (store.change) và khi dịch bù phiên bản cũ."""
    try:
        return compile_revision(intents)
    except (ValueError, KeyError) as e:
        raise IBNError(400, f"Không dịch được intent thành chính sách: {e}")


def stored_plan(rid, intents):
    """Kế hoạch mẫu ĐÃ LƯU của phiên bản rid (dịch bù nếu phiên bản cũ chưa có)."""
    doc = store.policy_of(rid, translate)
    if doc is None or doc["version"] != PLAN_VERSION:
        doc = translate(intents)
    return doc["plan"]


def plan_for(st, key, rid, intents):
    """Kế hoạch khai báo của cả mạng cho phiên bản rid"""
    return bind(stored_plan(rid, intents), routes_for(st, key, intents), fabric_net=bool(st.get("fabric")),
                trunks=trunks_on(st))


def balance_ok(st):
    """netlab-agent đã dựng bảng chia tải cho nhóm đường WAN chưa"""
    return "sdwan_balance" in (st.get("features") or [])


def trunks_on(st):
    """Kế hoạch có nhờ netlab-agent quản lý cổng trunk không: bật TRUNK_PRUNING và dịch vụ đã chạy code mới"""
    return config.TRUNK_PRUNING and "trunks" in (st.get("features") or [])


def _send(st, key, rid, intents):
    """Gửi kế hoạch áp dụng intent tới agent; mạng có SD-WAN mà chưa đọc được sơ đồ đang chạy thì báo chưa sẵn sàng để lượt sau thử lại"""
    check_agent(st)
    if st.get("sdwan") and any(i["enabled"] and i["type"] == "sdwan" for i in intents) and not (live_topo() or {}).get("sdwan"):
        raise IBNError(503, "Chưa đọc được sơ đồ mạng đang chạy nên chưa tính được đường SD-WAN (mạng vừa dựng xong): "
                            "thử lại sau ít giây.")
    return agent.call_agent({"op": "apply_plan", "plan": plan_for(st, key, rid, intents)}, timeout=120)


def applied_mark():
    """Số đếm tăng mỗi khi bắt đầu và kết thúc một lần áp dụng: khác nhau nghĩa là mạng đã đổi ở giữa"""
    return _applied[0]


def apply_all(user):
    """Áp dụng phiên bản hiện tại của mạng đang chạy."""
    st, key, why = running_network()
    if why:
        return {"applied": False, "reason": why}
    intents, rid = store.current_intents(key)
    return apply_revision(user, st, key, rid, intents)


def apply_revision(user, st, key, rid, intents, action=ACTION, note="", category="intent", moved=None):
    """Áp dụng phiên bản rid (danh sách intent của nó) lên mạng đang chạy key; moved: các intent vừa đổi đường SD-WAN."""
    with LOCK:
        _applied[0] += 1
        try:
            return _apply_revision(user, st, key, rid, intents, action, note, category, moved)
        finally:
            _applied[0] += 1


def _apply_revision(user, st, key, rid, intents, action, note, category, moved=None):
    """Gửi kế hoạch cho agent, ghi trạng thái từng intent và nhật ký (đang giữ LOCK)"""
    with LOCK:
        enabled = [i for i in intents if i["enabled"]]
        label = network_label(key)
        rev = f"phiên bản #{rid}" if rid else "chưa có cấu hình intent"
        try:
            resp = _send(st, key, rid, intents)
        except IBNError as e:
            audit(user, category, action, f"[{label}] {rev} — lỗi: {e.detail}", result="error", revision_id=rid)
            return {"applied": False, "reason": e.detail}

        results = {r["id"]: r for r in resp.get("results", [])}
        drift = resp.get("drift")
        with db() as c:
            for i in enabled:
                r = results.get(i["id"]) or {"ok": False, "error": "Dịch vụ không trả kết quả", "commands": []}
                runtime.set_runtime(c, i["id"], st.get("run_id"), "applied" if r["ok"] else "failed", r.get("error"), r.get("commands", []),
                                    moved)
            runtime.set_deployed(c, key, st.get("run_id"), rid, drift, resp.get("drift_error"), manual=user is not None)
        ok = [i for i in enabled if results.get(i["id"], {}).get("ok")]
        failed = [i for i in enabled if i not in ok]
        n_cmd = sum(len(results[i["id"]].get("commands", [])) for i in ok)
        changes = resp.get("changes", [])
        detail = (f"[{label}] {note + ', ' if note else ''}{rev}: {len(ok)}/{len(enabled)} intent, {n_cmd} lệnh cấu hình, "
                  f"{len(changes)} lệnh thay đổi thực tế, {resp.get('duration_ms')} ms")
        if resp.get("reset_errors"):
            detail += ". Lỗi khi gỡ cấu hình cũ: " + "; ".join(resp["reset_errors"][:3])
        if failed:
            detail += ". Không áp dụng được: " + "; ".join(f"#{i['id']} {results.get(i['id'], {}).get('error')}" for i in failed)
        if drift:
            detail += f". Đọc lại còn {len(drift)} điểm lệch"
        bad = failed or resp.get("reset_errors") or drift
        audit(user, category, action, detail, result="error" if bad else "ok", revision_id=rid)
        if changes:
            try:
                from ...nms import config_backup
                config_backup.request("deploy" if category == "intent" else category)
            except Exception as e:
                print(f"[backup] {e}", flush=True)
        return {
            "applied": True,
            "revision": rid,
            "network": label,
            "network_key": key,
            "total": len(enabled),
            "ok": len(ok),
            "failed": [{"id": i["id"], "summary": summarize(i["type"], i["params"]), "error": results.get(i["id"], {}).get("error"),
                        "hint": _hint(results.get(i["id"], {}).get("error"))} for i in failed],
            "commands": n_cmd,
            "changes": changes,
            "reset": resp.get("reset", []),
            "reset_errors": resp.get("reset_errors", []),
            "drift": drift,
            "duration_ms": resp.get("duration_ms"),
        }
