import difflib
import hashlib
import io
import os
import re
import threading
import time
import zipfile

from ..adapters import agent
from ..errors import IBNError
from ..ssot import alerts
from ..ssot.audit import audit
from ..ssot.db import db
from ..ssot.network_model import check_key, network_label, running_network

INTERVAL = float(os.environ.get("CONFIG_BACKUP_INTERVAL", "300"))
KEEP = int(os.environ.get("BACKUP_KEEP", "50"))
DEBOUNCE = float(os.environ.get("BACKUP_DEBOUNCE", "5"))
ACTIVITY = ("intent", "assurance", "network", "config", "sdwan")
READ_ONLY = ("ping", "pingall", "iperf", "Hỏi SNMP", "Thử dịch vụ mạng", "Thử SSH quản trị", "Đo sức khỏe mạng", "Đo SLA đường WAN",
             "Kiểm chứng sau triển khai", "Kiểm chứng intent", "Kiểm chứng định kỳ", "Đối chiếu cấu hình trên switch", "Phát hiện lệch cấu hình",
             "Hết lệch cấu hình", "Cần người quản trị xử lý", "Tạm dừng tự khắc phục (bảo trì)", "Bật tự khắc phục", "Tắt tự khắc phục",
             "Gửi yêu cầu phê duyệt", "Gửi yêu cầu mở chi nhánh", "Xóa yêu cầu chi nhánh", "Xóa khỏi danh sách tiếp nhận",
             "Khai báo trước thiết bị", "Từ chối yêu cầu mở chi nhánh", "Từ chối yêu cầu", "Từ chối thiết bị mới", "Hẹn giờ triển khai", "Bỏ hẹn giờ triển khai",
             "Bật bước phê duyệt", "Tắt bước phê duyệt", "Đổi cài đặt chức năng AI", "Đổi bộ hiểu câu intent", "Đánh giá bộ hiểu câu",
             "Thêm câu kiểm tra bộ hiểu câu", "Xóa câu kiểm tra bộ hiểu câu", "Duyệt phản hồi bộ hiểu câu", "Sửa hồ sơ doanh nghiệp",
             "Sửa hồ sơ chi nhánh")
CAUSES = {"first": "Bản đầu tiên", "new_run": "Mạng chạy lại", "system": "Thao tác qua hệ thống", "link": "Liên kết lên / xuống",
          "routing": "Định tuyến động", "unknown": "Ngoài hệ thống"}
LEARNED = re.compile(r"^route .* proto bird( |$)")
_lock = threading.Lock()
_wake = threading.Event()
_state = {"requested": 0.0, "reason": None, "last": 0.0, "last_result": None}
_seen = {}


def _digest(text):
    """SHA-256 của cấu hình"""
    return hashlib.sha256(text.encode()).hexdigest()


def _latest(c, key, device):
    """Bản sao lưu mới nhất của thiết bị"""
    return c.execute("SELECT id, time, run_id, digest, config FROM config_backups WHERE network = ? AND device = ? "
                     "ORDER BY id DESC LIMIT 1", (key, device)).fetchone()


def _activity(c, since, until, kind=None):
    """Thao tác có thể đổi cấu hình thiết bị giữa hai lần sao lưu (bỏ thao tác chỉ đọc / thử); chuyển đường SD-WAN chỉ đổi router biên"""
    rows = c.execute(f"SELECT time, username, action FROM audit WHERE time > ? AND time <= ? AND category IN "
                     f"({','.join('?' * len(ACTIVITY))}) AND action NOT IN ({','.join('?' * len(READ_ONLY))}) ORDER BY id DESC LIMIT 5",
                     (since, until, *ACTIVITY, *READ_ONLY)).fetchall()
    sd = c.execute("SELECT COUNT(*) AS n FROM wan_events WHERE time > ? AND time <= ?", (since, until)).fetchone()["n"]
    out = [f"{r['action']} ({r['username']})" for r in rows]
    if sd and kind == "router":
        out.append(f"{sd} lần chuyển đường SD-WAN")
    return out


def _link_events(c, key, since, until):
    """Liên kết / thiết bị mất hoặc lên lại TRONG khoảng (kernel xóa tuyến qua cổng bị tắt, bật lại thì dựng lại)"""
    return c.execute("SELECT COUNT(*) AS n FROM alerts WHERE network = ? AND kind IN ('link_down', 'node_down') AND "
                     "((time > ? AND time <= ?) OR (resolved_at > ? AND resolved_at <= ?))",
                     (key, since, until, since, until)).fetchone()["n"]


def _cause(c, key, since, until, kind=None):
    """Nguồn gốc thay đổi xảy ra trong khoảng (since, until]: (mã nguồn gốc, lý do) theo nhật ký thao tác, liên kết."""
    acts = _activity(c, since, until, kind)
    if acts:
        return "system", "; ".join(acts)
    if _link_events(c, key, since, until):
        return "link", "Có liên kết / thiết bị mất hoặc lên lại trong khoảng này"
    return "unknown", None


def _learned_only(diff, text):
    """Phần khác nhau chỉ gồm tuyến do BIRD học lại hoặc rút đi, và thiết bị vẫn còn tuyến do BIRD học (BIRD bị tắt hẳn thì không tính)"""
    lines = [l[1:] for l in diff if l[:1] in "+-" and not l.startswith(("+++", "---"))]
    return bool(lines) and all(LEARNED.match(l) for l in lines) and any(LEARNED.match(l) for l in text.splitlines())


def _run_checked(c, key, run_id, device, now):
    """Lần sớm nhất (trước now) đã đọc cấu hình thiết bị trong lần chạy run_id mà không thấy đổi; None nếu không biết."""
    seen = _seen.get(key)
    if seen and seen["run"] == run_id:
        return seen["devices"].get(device)
    if run_id is None:
        return None
    row = c.execute("SELECT MIN(time) AS t FROM config_backups WHERE network = ? AND run_id = ? AND time < ?",
                    (key, run_id, now)).fetchone()
    return row["t"] if row else None


def _mark_seen(key, run_id, devices, now):
    """Ghi nhớ thiết bị đã đọc cấu hình trong lần chạy run_id (lần đầu thấy), đổi lần chạy thì làm lại từ đầu."""
    seen = _seen.get(key)
    if not seen or seen["run"] != run_id:
        seen = _seen[key] = {"run": run_id, "devices": {}}
    for name in devices:
        seen["devices"].setdefault(name, now)


def snapshot(trigger="periodic", user=None):
    """Đọc cấu hình mọi thiết bị của mạng đang chạy, lưu bản mới của thiết bị nào đổi -> tóm tắt."""
    st, key, why = running_network()
    if why:
        raise IBNError(400, why)
    if "config_dump" not in (st.get("ops") or []):
        raise IBNError(503, "Dịch vụ netlab-agent đang chạy code cũ (chưa có lệnh config_dump): chạy "
                            "sudo systemctl restart netlab-agent trong máy ảo.")
    with _lock:
        t0 = time.time()
        run_id = st.get("run_id")
        res = agent.call_agent({"op": "config_dump", "stable": True}, timeout=120)
        if res.get("run_id") not in (None, run_id):
            raise IBNError(409, "Mạng vừa chạy lại trong lúc đọc cấu hình; bỏ bản chụp này, lần sao lưu sau sẽ đọc lại.")
        now = time.time()
        midway = agent.changing_since(t0)
        changed, unknown, new, read = [], [], 0, []
        with db() as c:
            for d in res.get("devices", []):
                name, text = d.get("name"), d.get("config") or ""
                if not name or not text:
                    continue
                read.append(name)
                dg = _digest(text)
                prev = _latest(c, key, name)
                if prev and prev["digest"] == dg:
                    continue
                if not prev:
                    cause, added, removed, why_txt = "first", text.count("\n"), 0, None
                    new += 1
                else:
                    diff = list(difflib.unified_diff(prev["config"].splitlines(), text.splitlines(), lineterm="", n=0))
                    added = sum(1 for l in diff if l.startswith("+") and not l.startswith("+++"))
                    removed = sum(1 for l in diff if l.startswith("-") and not l.startswith("---"))
                    if prev["run_id"] == run_id:
                        cause, why_txt = _cause(c, key, prev["time"], now, d.get("kind"))
                    else:
                        since = _run_checked(c, key, run_id, name, now)
                        cause, why_txt = _cause(c, key, since, now, d.get("kind")) if since is not None else ("new_run", None)
                    if cause == "unknown" and _learned_only(diff, text):
                        cause, why_txt = "routing", "Chỉ có tuyến do định tuyến động (BIRD) học lại hoặc rút đi, không dòng cấu hình nào đổi"
                    if cause == "unknown" and midway:
                        cause, why_txt = "system", "Sao lưu đúng lúc một thao tác của hệ thống đang chạy"
                    changed.append({"device": name, "cause": cause, "added": added, "removed": removed})
                    if cause == "unknown":
                        unknown.append((name, d.get("kind"), added, removed))
                c.execute("INSERT INTO config_backups(time, network, run_id, device, kind, digest, config, trigger, username, cause, "
                          "added, removed, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                          (now, key, run_id, name, d.get("kind") or "host", dg, text, trigger, (user or {}).get("username"),
                           cause, added, removed, why_txt))
                old = c.execute("SELECT id FROM config_backups WHERE network = ? AND device = ? ORDER BY id DESC LIMIT -1 OFFSET ?",
                                (key, name, KEEP)).fetchall()
                if old:
                    c.execute(f"DELETE FROM config_backups WHERE id IN ({','.join(str(r['id']) for r in old)})")
        _mark_seen(key, run_id, read, now)
        label = network_label(key)
        for name, kind, added, removed in unknown:
            alerts.raise_alert(key, "backup", "config_change",
                               f"Cấu hình {name} thay đổi ngoài hệ thống (+{added} / −{removed} dòng) mà không có thao tác nào ghi "
                               f"nhật ký — có thể bị sửa tay trực tiếp trên thiết bị. Xem Quản lý thay đổi › Sao lưu cấu hình.",
                               "warning", f"backup:{key}:{name}", device=name, detail={"added": added, "removed": removed},
                               run_id=run_id, t=now)
        out = {"network": key, "devices": len(res.get("devices", [])), "new": new, "changed": len(changed), "unknown": len(unknown),
               "items": changed[:50], "duration_ms": round((time.time() - t0) * 1000), "agent_ms": res.get("duration_ms"),
               "time": now, "trigger": trigger}
        _state.update(last=now, last_result=out)
    if user or changed or new:
        audit(user, "backup", "Sao lưu cấu hình thiết bị",
              f"[{label}] {out['devices']} thiết bị: {new} bản đầu, {len(changed)} thay đổi"
              + (f" ({len(unknown)} ngoài hệ thống: {', '.join(u[0] for u in unknown[:5])})" if unknown else "")
              + f", {out['duration_ms']} ms", result="error" if unknown else "ok")
    return out


def request(reason="deploy"):
    """Xin sao lưu sớm (sau triển khai / tự khắc phục): vòng nền chờ DEBOUNCE giây rồi chụp một lần."""
    _state.update(requested=time.time(), reason=reason)
    _wake.set()


def due(now=None):
    """Vòng nền hỏi: đến lúc chụp chưa?"""
    now = now or time.time()
    if INTERVAL <= 0:
        return None
    if _state["requested"] and now - _state["requested"] >= DEBOUNCE:
        return _state["reason"] or "deploy"
    if now - _state["last"] >= INTERVAL:
        return "periodic"
    return None


def tick(now=None):
    """Một lượt sao lưu định kỳ / theo yêu cầu nếu đến hạn"""
    trig = due(now)
    if not trig:
        return None
    _state["requested"] = 0.0
    try:
        return snapshot(trig)
    except IBNError as e:
        _state["last"] = time.time()
        return {"skipped": e.detail}


def devices(key):
    """Mỗi thiết bị: bản mới nhất, số phiên bản, lần thay đổi gần nhất (nguồn gốc), số lần đổi ngoài hệ thống."""
    key = check_key(key)
    with db() as c:
        rows = c.execute(
            """SELECT b.device, b.kind, COUNT(*) AS versions, MAX(b.id) AS last_id, MAX(b.time) AS last_time,
                      SUM(CASE WHEN b.cause = 'unknown' THEN 1 ELSE 0 END) AS unknown
               FROM config_backups b WHERE b.network = ? GROUP BY b.device ORDER BY b.device""", (key,)).fetchall()
        out = []
        for r in rows:
            last = c.execute("SELECT id, time, run_id, digest, cause, trigger, added, removed, note, LENGTH(config) AS size "
                             "FROM config_backups WHERE id = ?", (r["last_id"],)).fetchone()
            out.append({"device": r["device"], "kind": r["kind"], "versions": r["versions"], "unknown": r["unknown"],
                        "last": {**dict(last), "cause_label": CAUSES.get(last["cause"], last["cause"])}})
    return {"network": key, "network_label": network_label(key), "items": out, "interval": INTERVAL, "keep": KEEP,
            "last_run": _state["last"] or None, "last_result": _state["last_result"]}


def versions(key, device, limit=100):
    """Các phiên bản sao lưu của thiết bị"""
    key = check_key(key)
    with db() as c:
        rows = c.execute("SELECT id, time, run_id, digest, trigger, username, cause, added, removed, note, LENGTH(config) AS size "
                         "FROM config_backups WHERE network = ? AND device = ? ORDER BY id DESC LIMIT ?",
                         (key, device, min(max(limit, 1), 500))).fetchall()
    return [{**dict(r), "cause_label": CAUSES.get(r["cause"], r["cause"])} for r in rows]


def get(bid):
    """Một bản sao lưu cấu hình, không có thì 404"""
    with db() as c:
        r = c.execute("SELECT * FROM config_backups WHERE id = ?", (bid,)).fetchone()
    if not r:
        raise IBNError(404, f"Không có bản sao lưu #{bid}")
    return {**dict(r), "cause_label": CAUSES.get(r["cause"], r["cause"])}


def diff(a_id, b_id, context=3):
    """So hai bản (thường cùng thiết bị; khác thiết bị cũng được — vd. so hai switch access cùng vai trò)."""
    a, b = get(a_id), get(b_id)
    if a["time"] > b["time"]:
        a, b = b, a
    lines = list(difflib.unified_diff(a["config"].splitlines(), b["config"].splitlines(),
                                      f"{a['device']} #{a['id']}", f"{b['device']} #{b['id']}", lineterm="", n=context))
    return {"a": {k: a[k] for k in ("id", "device", "time", "cause_label")}, "b": {k: b[k] for k in ("id", "device", "time", "cause_label")},
            "added": sum(1 for l in lines if l.startswith("+") and not l.startswith("+++")),
            "removed": sum(1 for l in lines if l.startswith("-") and not l.startswith("---")), "lines": lines}


def zip_latest(key, visible=None):
    """Bản mới nhất của mọi thiết bị (visible: hàm lọc thiết bị được xem) trong một file .zip, mỗi thiết bị một file .txt."""
    key = check_key(key)
    buf = io.BytesIO()
    with db() as c:
        rows = c.execute("SELECT b.* FROM config_backups b JOIN (SELECT device, MAX(id) AS id FROM config_backups WHERE network = ? "
                         "GROUP BY device) m ON b.id = m.id ORDER BY b.device", (key,)).fetchall()
    seen = [r for r in rows if visible is None or visible(r["device"])]
    if not seen:
        raise IBNError(404, "Mạng này chưa có bản sao lưu cấu hình nào." if not rows else
                       "Chưa có bản sao lưu cấu hình nào của các chi nhánh bạn được xem.")
    rows = seen
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for r in rows:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["time"]))
            z.writestr(f"{r['device']}.txt", f"! {network_label(key)} — {r['device']} — sao lưu lúc {stamp} (#{r['id']})\n{r['config']}")
    return buf.getvalue()
