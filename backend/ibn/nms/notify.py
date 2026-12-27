import hashlib
import hmac
import json
import queue
import re
import secrets
import smtplib
import ssl
import threading
import time
import urllib.error
import urllib.request
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

from ..ssot import alerts, runtime
from ..ssot.db import db
from ..ssot.network_model import network_label

SETTINGS_KEY = "notify_channels"
TYPES = {"email": "Email (SMTP)", "webhook": "Webhook (JSON)", "slack": "Slack", "discord": "Discord"}
SECRETS = {"email": ["password"], "webhook": ["url", "secret"], "slack": ["url"], "discord": ["url"]}
LEVEL = {"info": 0, "warning": 1, "critical": 2}
SEV_TEXT = {k: f"MỨC {v.upper()}" for k, v in alerts.SEVERITY_LABELS.items()}
EVENT_TEXT = {"open": "", "resolve": "ĐÃ HẾT", "assign": "GIAO XỬ LÝ", "repeat": "NHẮC LẠI", "test": "THỬ"}
RATE_MAX = 30
RATE_WINDOW = 600
MAX_REPEAT = 5
TIMEOUT = 10
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")

_q = queue.Queue()
_worker = {"thread": None, "last_repeat": 0.0}
_sent = {}
_lock = threading.Lock()
SMTP, SMTP_SSL = smtplib.SMTP, smtplib.SMTP_SSL
urlopen = urllib.request.urlopen


def _raw():
    """Danh sách kênh thông báo đã lưu, bỏ qua kênh thuộc loại không còn hỗ trợ"""
    try:
        v = json.loads(runtime.setting(SETTINGS_KEY, "[]") or "[]")
        return [c for c in v if isinstance(c, dict) and c.get("type") in TYPES] if isinstance(v, list) else []
    except (ValueError, TypeError):
        return []


def _mask(ch):
    """Che khóa bí mật của kênh thông báo để hiển thị"""
    out = json.loads(json.dumps(ch))
    for f in SECRETS.get(ch.get("type"), []):
        val = (ch.get("config") or {}).get(f) or ""
        out["config"][f] = ""
        out["config"][f + "_set"] = bool(val)
        out["config"][f + "_hint"] = ("…" + val[-4:]) if len(val) >= 8 else ("đã đặt" if val else "")
    out["type_label"] = TYPES.get(ch.get("type"), ch.get("type"))
    return out


def channels(mask=True):
    """Các kênh thông báo (mặc định che khóa bí mật)"""
    chs = _raw()
    return [_mask(c) for c in chs] if mask else chs


def _clean(ch, old):
    """Kiểm tra và chuẩn hóa một kênh thông báo, giữ khóa bí mật cũ nếu để trống"""
    t = ch.get("type")
    if t not in TYPES:
        raise ValueError(f"Loại kênh phải là một trong: {', '.join(TYPES)}")
    name = str(ch.get("name") or "").strip()[:60] or TYPES[t]
    sev = ch.get("min_severity", "warning")
    if sev not in LEVEL:
        raise ValueError("Mức tối thiểu phải là info, warning hoặc critical")
    kinds = ch.get("kinds") or []
    if not isinstance(kinds, list) or any(k not in alerts.KIND_LABELS for k in kinds):
        raise ValueError("Loại cảnh báo không hợp lệ")
    nets = ch.get("networks") or []
    if not isinstance(nets, list) or any(not isinstance(n, str) or len(n) > 100 for n in nets):
        raise ValueError("Danh sách mạng không hợp lệ")
    ev = ch.get("events") or {}
    events = {k: bool(ev.get(k, d)) for k, d in (("open", True), ("resolve", True), ("assign", True))}
    rep = ch.get("repeat_min", 0)
    if isinstance(rep, bool) or not isinstance(rep, (int, float)) or not 0 <= rep <= 1440:
        raise ValueError("Nhắc lại sau (phút) phải từ 0 đến 1440")
    cfg_in = ch.get("config") or {}
    cfg_old = (old or {}).get("config") or {} if (old or {}).get("type") == t else {}
    cfg = {}
    for f in SECRETS[t]:
        v = cfg_in.get(f) or ""
        cfg[f] = "" if cfg_in.get("clear_" + f) else (v.strip() if v else cfg_old.get(f, ""))
    if t == "email":
        cfg["host"] = str(cfg_in.get("host") or "").strip()[:200]
        port = cfg_in.get("port", 587)
        cfg["security"] = cfg_in.get("security", "starttls")
        cfg["username"] = str(cfg_in.get("username") or "").strip()[:200]
        cfg["sender"] = str(cfg_in.get("sender") or cfg["username"]).strip()[:254]
        to = cfg_in.get("to") or []
        if isinstance(to, str):
            to = [x.strip() for x in re.split(r"[,;\s]+", to) if x.strip()]
        cfg["to"] = to[:20]
        cfg["to_assignee"] = bool(cfg_in.get("to_assignee", True))
        if not cfg["host"]:
            raise ValueError("Nhập máy chủ SMTP (vd. smtp.gmail.com)")
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise ValueError("Cổng SMTP không hợp lệ")
        cfg["port"] = port
        if cfg["security"] not in ("none", "starttls", "ssl"):
            raise ValueError("Bảo mật SMTP phải là none, starttls hoặc ssl")
        if not EMAIL_RE.match(cfg["sender"] or ""):
            raise ValueError("Địa chỉ người gửi không hợp lệ")
        if any(not EMAIL_RE.match(x) for x in cfg["to"]):
            raise ValueError("Có địa chỉ nhận không hợp lệ")
        if not cfg["to"] and not cfg["to_assignee"]:
            raise ValueError("Nhập ít nhất một địa chỉ nhận (hoặc bật gửi cho người được giao)")
    else:
        if not re.match(r"^https?://\S{3,}$", cfg["url"] or ""):
            raise ValueError("URL webhook phải bắt đầu bằng http:// hoặc https://")
    return {"id": ch.get("id") if old else ("ch_" + secrets.token_hex(4)), "type": t, "name": name,
            "enabled": bool(ch.get("enabled", True)), "min_severity": sev, "kinds": kinds, "networks": nets, "events": events,
            "repeat_min": int(rep), "config": cfg}


def save_channels(items):
    """Lưu cả danh sách kênh (thêm / sửa / xóa); trả về danh sách đã che bí mật."""
    if not isinstance(items, list) or len(items) > 20:
        raise ValueError("Tối đa 20 kênh thông báo")
    old = {c["id"]: c for c in _raw()}
    out = [_clean(ch, old.get(ch.get("id"))) for ch in items]
    runtime.set_setting(SETTINGS_KEY, json.dumps(out, ensure_ascii=False))
    return channels()


def _fmt_time(t):
    """Thời điểm -> dd/mm/yyyy hh:mm:ss"""
    return time.strftime("%d/%m/%Y %H:%M:%S", time.localtime(t))


def _dur(s):
    """Số giây -> chuỗi giây / phút / giờ"""
    s = int(s or 0)
    if s < 60:
        return f"{s} giây"
    if s < 3600:
        return f"{s // 60} phút {s % 60} giây"
    return f"{s // 3600} giờ {s % 3600 // 60} phút"


def compose(event, a):
    """(tiêu đề, nội dung) tiếng Việt của một thông báo."""
    tag = EVENT_TEXT.get(event) or SEV_TEXT.get(a["severity"], a["severity"])
    net = network_label(a["network"]) if a.get("network") else "—"
    site = None
    if a.get("site"):
        try:
            from ..ssot import sites
            site = sites.label(a.get("network"), a["site"])
        except Exception:
            site = a["site"]
    title = f"[{tag}]" + (f" [{a['site']}]" if a.get("site") else "") + f" {a['message'][:150]}"
    lines = [a["message"], "",
             f"Mức độ: {alerts.SEVERITY_LABELS.get(a['severity'], a['severity'])} · Loại: {a.get('kind_label', a['kind'])} · Nguồn: {a['source']}",
             f"Mạng: {net}" + (f" · Chi nhánh: {site}" if site else "") + (f" · Thiết bị: {a['device']}" if a.get("device") else "")
             + (f" · Liên kết: {a['link']}" if a.get("link") else ""),
             f"Xảy ra lúc: {_fmt_time(a['time'])} · Cảnh báo #{a['id']}"]
    if event == "resolve" and a.get("resolved_at"):
        lines.append(f"Đã hết lúc {_fmt_time(a['resolved_at'])} (gián đoạn {_dur(a['resolved_at'] - a['time'])})"
                     + (f", đóng bởi {a['resolved_by']}" if a.get("resolved_by") else ", tự hồi phục"))
    if event == "assign" and a.get("assignee"):
        lines.append(f"Giao cho: {a['assignee']}")
    if event == "repeat":
        lines.append(f"Chưa ai xác nhận sau {_dur(time.time() - a['time'])}.")
    if a.get("suppressed"):
        lines.append("(Xảy ra trong giờ bảo trì)")
    return title, "\n".join(lines)


def _http(url, body, headers):
    """POST JSON tới webhook, lỗi thì RuntimeError"""
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "User-Agent": "netadmin-ibn/1.0",
                                                          **headers}, method="POST")
    try:
        with urlopen(req, timeout=TIMEOUT) as r:
            return r.status
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read()[:200].decode('utf-8', 'replace')}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"Không kết nối được: {e.reason}")


def _send_email(cfg, title, text, extra_to=()):
    """Gửi email qua SMTP (kèm email người được giao nếu bật)"""
    to = list(dict.fromkeys([*cfg.get("to", []), *extra_to]))
    if not to:
        raise RuntimeError("Không có địa chỉ nhận")
    msg = EmailMessage()
    msg["Subject"] = title
    msg["From"] = cfg["sender"]
    msg["To"] = ", ".join(to)
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain="netadmin.local")
    msg.set_content(text + "\n\n— Hệ thống quản trị mạng dựa trên Intent")
    ctx = ssl.create_default_context()
    if cfg["security"] == "ssl":
        s = SMTP_SSL(cfg["host"], cfg["port"], timeout=TIMEOUT, context=ctx)
    else:
        s = SMTP(cfg["host"], cfg["port"], timeout=TIMEOUT)
    try:
        if cfg["security"] == "starttls":
            s.starttls(context=ctx)
        if cfg.get("username") and cfg.get("password"):
            s.login(cfg["username"], cfg["password"])
        s.send_message(msg)
    finally:
        try:
            s.quit()
        except Exception:
            pass
    return f"gửi tới {len(to)} địa chỉ"


def _send(ch, event, a, title, text):
    """Gửi thông báo qua một kênh (email, webhook, Slack, Discord)"""
    cfg, t = ch["config"], ch["type"]
    if t == "email":
        extra = []
        if cfg.get("to_assignee") and a and a.get("assignee"):
            from ..ssot import users
            u = users.find(a["assignee"])
            if u and u.get("email"):
                extra.append(u["email"])
        return _send_email(cfg, title, text, extra)
    if t == "slack":
        body = json.dumps({"text": "*" + title + "*\n" + text}).encode()
        return "HTTP %s" % _http(cfg["url"], body, {})
    if t == "discord":
        body = json.dumps({"content": ("**" + title + "**\n" + text)[:1900]}).encode()
        return "HTTP %s" % _http(cfg["url"], body, {})
    payload = {"event": event, "text": f"{title}\n{text}",
               "alert": {k: a.get(k) for k in ("id", "time", "network", "source", "kind", "kind_label", "severity", "device", "link",
                                               "message", "status", "assignee", "ack_by", "resolved_at", "resolved_by",
                                               "suppressed")} if a else None}
    if a and a.get("network"):
        payload["alert"]["network_label"] = network_label(a["network"])
    body = json.dumps(payload, ensure_ascii=False).encode()
    headers = {"X-Netadmin-Event": event}
    if cfg.get("secret"):
        headers["X-Netadmin-Signature"] = "sha256=" + hmac.new(cfg["secret"].encode(), body, hashlib.sha256).hexdigest()
    return f"HTTP {_http(cfg['url'], body, headers)}"


def _match(ch, event, a):
    """Kênh có nhận sự kiện của cảnh báo này không (mức độ, loại, mạng)"""
    if not ch.get("enabled") or not (ch.get("events") or {}).get("resolve" if event == "resolve" else
                                                                   "assign" if event == "assign" else "open", True):
        return False
    if LEVEL.get(a["severity"], 1) < LEVEL[ch.get("min_severity", "warning")]:
        return False
    if ch.get("kinds") and a["kind"] not in ch["kinds"]:
        return False
    if ch.get("networks") and a.get("network") not in ch["networks"]:
        return False
    return True


def _rate_ok(cid, now):
    """Giới hạn số thông báo mỗi kênh trong cửa sổ thời gian"""
    with _lock:
        sent = [t for t in _sent.get(cid, []) if now - t < RATE_WINDOW]
        if len(sent) >= RATE_MAX:
            _sent[cid] = sent
            return False
        sent.append(now)
        _sent[cid] = sent
        return True


def _log(cid, aid, event, ok, detail):
    """Ghi nhật ký gửi thông báo, xóa bản ghi quá 30 ngày"""
    with db() as c:
        c.execute("INSERT INTO notify_log(time, channel, alert_id, event, ok, detail) VALUES (?, ?, ?, ?, ?, ?)",
                  (time.time(), cid, aid, event, 1 if ok else 0, str(detail)[:500]))
        c.execute("DELETE FROM notify_log WHERE time < ?", (time.time() - 30 * 86400,))


def dispatch(event, aid):
    """Gửi một sự kiện của cảnh báo aid tới mọi kênh khớp bộ lọc -> số kênh đã gửi thành công."""
    a = alerts.get(aid)
    if not a or a["suppressed"]:
        return 0
    n = 0
    title, text = compose(event, a)
    for ch in channels(mask=False):
        if not _match(ch, event, a):
            continue
        if not _rate_ok(ch["id"], time.time()):
            _log(ch["id"], aid, event, False, f"Bỏ qua: quá {RATE_MAX} tin / {RATE_WINDOW // 60} phút")
            continue
        try:
            detail = _send(ch, event, a, title, text)
            _log(ch["id"], aid, event, True, detail)
            n += 1
        except Exception as e:
            _log(ch["id"], aid, event, False, e)
    if n and event in ("open", "repeat"):
        with db() as c:
            c.execute("UPDATE alerts SET notified = notified + 1, last_notified = ? WHERE id = ?", (time.time(), aid))
    return n


def repeat_due(now=None):
    """Nhắc lại cảnh báo chưa ai xác nhận quá repeat_min phút của kênh (tối đa MAX_REPEAT lần)."""
    now = now or time.time()
    chs = [c for c in channels(mask=False) if c.get("enabled") and c.get("repeat_min")]
    if not chs:
        return 0
    rows = alerts.query(status="open", limit=200)
    sent = 0
    for a in rows:
        if a["suppressed"] or a.get("notified", 0) == 0 or a.get("notified", 0) > MAX_REPEAT:
            continue
        last = a.get("last_notified") or a["time"]
        done = False
        for ch in chs:
            if _match(ch, "open", a) and now - last >= ch["repeat_min"] * 60:
                title, text = compose("repeat", a)
                try:
                    _log(ch["id"], a["id"], "repeat", True, _send(ch, "repeat", a, title, text))
                    sent += 1
                    done = True
                except Exception as e:
                    _log(ch["id"], a["id"], "repeat", False, e)
        if done:
            with db() as c:
                c.execute("UPDATE alerts SET notified = notified + 1, last_notified = ? WHERE id = ?", (now, a["id"]))
    return sent


def send_test(ch_in):
    """Gửi thử một kênh (cấu hình đang nhập, ô bí mật trống = dùng giá trị đã lưu của kênh cùng id)"""
    old = {c["id"]: c for c in _raw()}.get(ch_in.get("id"))
    ch = _clean({**ch_in, "id": ch_in.get("id")}, old)
    a = {"id": 0, "time": time.time(), "network": None, "source": "test", "kind": "other", "kind_label": "Thử", "severity": "info",
         "message": "Thông báo thử từ hệ thống quản trị mạng — kênh hoạt động bình thường.", "device": None, "link": None,
         "status": "open"}
    title, text = compose("test", a)
    t0 = time.time()
    try:
        detail = _send(ch, "test", a, title, text)
        _log(ch["id"], None, "test", True, detail)
        return {"ok": True, "detail": detail, "ms": round((time.time() - t0) * 1000)}
    except Exception as e:
        _log(ch["id"], None, "test", False, e)
        return {"ok": False, "detail": str(e), "ms": round((time.time() - t0) * 1000)}


def history(limit=100):
    """Lịch sử gửi thông báo kèm tên kênh"""
    names = {c["id"]: c["name"] for c in _raw()}
    with db() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM notify_log ORDER BY id DESC LIMIT ?", (min(max(limit, 1), 500),)).fetchall()]
    for r in rows:
        r["channel_name"] = names.get(r["channel"], r["channel"] + " (đã xóa)")
        r["ok"] = bool(r["ok"])
    return rows


def enqueue(event, ids):
    """Đưa sự kiện vào hàng đợi gửi (không chờ)."""
    if not any(c.get("enabled") for c in _raw()):
        return
    for aid in ids:
        _q.put((event, aid))
    _ensure_worker()


def _ensure_worker():
    """Khởi động luồng gửi thông báo nếu chưa chạy"""
    with _lock:
        t = _worker["thread"]
        if t is not None and t.is_alive():
            return
        t = threading.Thread(target=_run, name="notify", daemon=True)
        _worker["thread"] = t
        t.start()


def _run():
    """Luồng gửi thông báo từ hàng đợi và nhắc lại cảnh báo chưa xử lý"""
    while True:
        try:
            event, aid = _q.get(timeout=30)
        except queue.Empty:
            event = None
        if event:
            try:
                dispatch(event, aid)
            except Exception as e:
                print(f"[notify] {e}", flush=True)
            finally:
                _q.task_done()
        if time.time() - _worker["last_repeat"] >= 60:
            _worker["last_repeat"] = time.time()
            try:
                repeat_due()
            except Exception as e:
                print(f"[notify] nhắc lại: {e}", flush=True)


def start_loop():
    """Backend gọi khi khởi động: luồng gửi chạy sẵn để nhắc lại cảnh báo chưa xác nhận dù chưa có cảnh báo mới."""
    if any(c.get("enabled") and c.get("repeat_min") for c in _raw()):
        _ensure_worker()


def flush(timeout=10):
    """(Kiểm thử) chờ hàng đợi gửi hết."""
    end = time.time() + timeout
    while _q.unfinished_tasks and time.time() < end:
        time.sleep(0.05)
    return _q.unfinished_tasks == 0
