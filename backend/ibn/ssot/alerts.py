import json
import time

from .db import db

KEEP_DAYS = 30
SEVERITIES = ("critical", "warning", "info")
SEVERITY_LABELS = {"critical": "Cao", "warning": "Trung bình", "info": "Thấp"}
KIND_LABELS = {"link_down": "Liên kết mất", "node_down": "Thiết bị mất", "net_stopped": "Mạng dừng", "traffic": "Lưu lượng cao",
               "drift": "Lệch cấu hình", "verify": "Kiểm chứng không đạt", "sdwan": "SD-WAN", "health": "Sức khỏe mạng",
               "anomaly": "Bất thường", "forecast": "Dự báo nghẽn", "unmanaged": "Cấu hình lạ", "behavior": "Hành vi bất thường",
               "threshold": "Vượt ngưỡng", "config_change": "Cấu hình thiết bị đổi", "ip_conflict": "Xung đột IP",
               "rogue": "Thiết bị lạ", "onboard": "Thiết bị mới chờ duyệt", "branch": "Chi nhánh mở thêm", "change": "Triển khai theo lịch",
               "bpdu_guard": "BPDU Guard khóa cổng", "storm": "Bão broadcast",
               "other": "Khác"}
STATUS_LABELS = {"open": "Đang mở", "ack": "Đã xác nhận", "resolved": "Đã xử lý"}
_last_prune = [0.0]


def _row(r):
    """Dòng bảng alerts -> dict kèm trạng thái, nhãn, thời lượng"""
    d = dict(r)
    d["detail"] = json.loads(d["detail"]) if d.get("detail") else None
    d["notes"] = json.loads(d["notes"]) if d.get("notes") else []
    d["kind_label"] = KIND_LABELS.get(d["kind"], d["kind"])
    d["duration_s"] = round(d["resolved_at"] - d["time"], 1) if d.get("resolved_at") else None
    d["status"] = "resolved" if d.get("resolved_at") else ("ack" if d.get("ack_at") else "open")
    d["status_label"] = ("Tự hồi phục" if d["status"] == "resolved" and not d.get("resolved_by")
                         else STATUS_LABELS[d["status"]])
    d["suppressed"] = bool(d.get("suppressed"))
    return d


def _notify(event, ids):
    """Gửi thông báo ra ngoài (ibn/notify.py, luồng nền — không làm chậm vòng giám sát)."""
    if not ids:
        return
    try:
        from ..nms import notify
        notify.enqueue(event, ids)
    except Exception as e:
        print(f"[notify] {e}", flush=True)


def _site_of(network, device, link):
    """Chi nhánh của thiết bị / liên kết trên mạng network (ssot/sites.py); không xác định được -> None."""
    if not network or not (device or link):
        return None
    try:
        from . import sites
        return sites.site_of(network, device, link)
    except Exception:
        return None


def _in_maintenance(network, t):
    """Mạng có đang trong lịch bảo trì tắt thông báo không"""
    try:
        from . import maintenance
        return maintenance.muted(network, t)[0]
    except Exception:
        return False


def raise_alert(network, source, kind, message, severity="warning", key=None, device=None, link=None, detail=None,
                run_id=None, t=None):
    """Mở cảnh báo (cùng khóa đang mở thì cập nhật nội dung, nặng hơn thì nâng mức và báo lại) -> id."""
    t = t or time.time()
    key = key or f"{source}:{kind}:{network}:{device or link or ''}"
    severity = severity if severity in SEVERITIES else "warning"
    with db() as c:
        row = c.execute("SELECT id, message, severity, suppressed FROM alerts WHERE akey = ? AND resolved_at IS NULL ORDER BY id DESC LIMIT 1",
                        (key,)).fetchone()
        if row:
            if row["message"] != message:
                c.execute("UPDATE alerts SET message = ?, detail = ? WHERE id = ?",
                          (message[:1000], json.dumps(detail, ensure_ascii=False) if detail is not None else None, row["id"]))
            worse = SEVERITIES.index(severity) < SEVERITIES.index(row["severity"])
            if worse:
                c.execute("UPDATE alerts SET severity = ?, ack_at = NULL, ack_by = NULL WHERE id = ?", (severity, row["id"]))
    if row:
        if worse and not row["suppressed"]:
            _notify("open", [row["id"]])
        return row["id"]
    with db() as c:
        suppressed = _in_maintenance(network, t)
        site = _site_of(network, device, link)
        rid = c.execute("INSERT INTO alerts(time, network, run_id, source, kind, severity, device, link, akey, message, detail, "
                        "suppressed, site) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (t, network, run_id, source, kind, severity, device, link, key, message[:1000],
                         json.dumps(detail, ensure_ascii=False) if detail is not None else None, 1 if suppressed else 0,
                         site)).lastrowid
        if t - _last_prune[0] > 3600:
            _last_prune[0] = t
            c.execute("DELETE FROM alerts WHERE time < ?", (t - KEEP_DAYS * 86400,))
    if not suppressed:
        _notify("open", [rid])
    return rid


def attach_device(key, network, device):
    """Gắn thiết bị và chi nhánh cho cảnh báo đang mở theo khóa mà lúc mở chưa biết thiết bị -> số cảnh báo đã gắn."""
    if not device:
        return 0
    with db() as c:
        rows = c.execute("SELECT id FROM alerts WHERE akey = ? AND resolved_at IS NULL AND device IS NULL", (key,)).fetchall()
        site = _site_of(network, device, None) if rows else None
        for r in rows:
            c.execute("UPDATE alerts SET device = ?, site = ? WHERE id = ?", (device, site, r["id"]))
    return len(rows)


def resolve(key, t=None):
    """Đóng cảnh báo đang mở theo khóa (sự cố tự hết) -> số cảnh báo đã đóng."""
    with db() as c:
        ids = [r["id"] for r in c.execute("SELECT id FROM alerts WHERE akey = ? AND resolved_at IS NULL", (key,)).fetchall()]
        for rid in ids:
            c.execute("UPDATE alerts SET resolved_at = ? WHERE id = ?", (t or time.time(), rid))
    _notify("resolve", ids)
    return len(ids)


def resolve_site(network, code, devices=(), t=None):
    """Chi nhánh đã đóng: đóng cảnh báo đang mở của chi nhánh đó hoặc của thiết bị thuộc nó -> số cảnh báo đã đóng."""
    names = set(devices)
    with db() as c:
        rows = c.execute("SELECT id, device, link, site FROM alerts WHERE network = ? AND resolved_at IS NULL", (network,)).fetchall()
        ids = [r["id"] for r in rows if r["site"] == code or r["device"] in names
               or (r["link"] and set(str(r["link"]).split("|")) & names)]
        for rid in ids:
            c.execute("UPDATE alerts SET resolved_at = ? WHERE id = ?", (t or time.time(), rid))
    _notify("resolve", ids)
    return len(ids)


def resolve_missing(prefix, keep, t=None):
    """Đóng cảnh báo đang mở có khóa bắt đầu bằng prefix nhưng không còn trong keep (sự cố đã hết)."""
    with db() as c:
        rows = c.execute("SELECT id, akey FROM alerts WHERE resolved_at IS NULL AND akey LIKE ?", (prefix + "%",)).fetchall()
        gone = [r["id"] for r in rows if r["akey"] not in keep]
        for rid in gone:
            c.execute("UPDATE alerts SET resolved_at = ? WHERE id = ?", (t or time.time(), rid))
    _notify("resolve", gone)
    return len(gone)


def get(aid):
    """Một cảnh báo theo id"""
    with db() as c:
        r = c.execute("SELECT * FROM alerts WHERE id = ?", (aid,)).fetchone()
    return _row(r) if r else None


def _need(aid):
    """Một cảnh báo theo id, không có thì ValueError"""
    a = get(aid)
    if not a:
        raise ValueError(f"Không có cảnh báo #{aid}")
    return a


def _add_note(c, a, username, text):
    """Nối một ghi chú vào cảnh báo (giữ 50 ghi chú gần nhất)"""
    notes = (a.get("notes") or []) + [{"time": time.time(), "user": username, "text": text[:1000]}]
    c.execute("UPDATE alerts SET notes = ? WHERE id = ?", (json.dumps(notes[-50:], ensure_ascii=False), a["id"]))


def ack(aid, username, note=None):
    """Xác nhận: đã có người nhận xử lý (dừng nhắc lại thông báo)."""
    a = _need(aid)
    if a["resolved_at"]:
        raise ValueError(f"Cảnh báo #{aid} đã được xử lý.")
    with db() as c:
        c.execute("UPDATE alerts SET ack_by = COALESCE(ack_by, ?), ack_at = COALESCE(ack_at, ?), assignee = COALESCE(assignee, ?) "
                  "WHERE id = ?", (username, time.time(), username, aid))
        if note:
            _add_note(c, a, username, note)
    return get(aid)


def assign(aid, assignee, username):
    """Giao cảnh báo cho một người (None = bỏ giao); người được giao nhận thông báo qua email (nếu kênh email bật)."""
    a = _need(aid)
    with db() as c:
        c.execute("UPDATE alerts SET assignee = ? WHERE id = ?", (assignee, aid))
        _add_note(c, a, username, f"Giao cho {assignee}" if assignee else "Bỏ giao người xử lý")
    if assignee and not a["resolved_at"]:
        _notify("assign", [aid])
    return get(aid)


def add_note(aid, username, text):
    """Thêm ghi chú vào cảnh báo"""
    text = (text or "").strip()
    if not text:
        raise ValueError("Ghi chú trống.")
    a = _need(aid)
    with db() as c:
        _add_note(c, a, username, text)
    return get(aid)


def close(aid, username, note=None):
    """Người quản trị đóng cảnh báo (đã xử lý)."""
    a = _need(aid)
    if a["resolved_at"]:
        raise ValueError(f"Cảnh báo #{aid} đã được xử lý.")
    now = time.time()
    with db() as c:
        c.execute("UPDATE alerts SET resolved_at = ?, resolved_by = ?, ack_by = COALESCE(ack_by, ?), ack_at = COALESCE(ack_at, ?) "
                  "WHERE id = ? AND resolved_at IS NULL", (now, username, username, now, aid))
        if note:
            _add_note(c, a, username, note)
    _notify("resolve", [aid])
    return get(aid)


def _site_cond(site=None, sites=None):
    """Điều kiện SQL lọc chi nhánh: site = một chi nhánh; sites = phạm vi của tài khoản (tập mã, None = không lọc)."""
    where, args = [], []
    if site:
        where.append("site = ?")
        args.append(site)
    if sites is not None:
        codes = sorted(sites)
        where.append(f"site IN ({', '.join('?' * len(codes))})" if codes else "0")
        args += codes
    return where, args


def summary(network=None, site=None, sites=None):
    """Số cảnh báo chưa xử lý theo mức (chuông trên website) + cảnh báo mới nhất chưa xử lý."""
    cond, args = "resolved_at IS NULL", []
    if network:
        cond += " AND network = ?"
        args.append(network)
    w, a = _site_cond(site, sites)
    if w:
        cond += " AND " + " AND ".join(w)
        args += a
    with db() as c:
        rows = c.execute(f"SELECT severity, ack_at IS NULL AS unacked, suppressed, COUNT(*) AS n FROM alerts WHERE {cond} "
                         "GROUP BY severity, ack_at IS NULL, suppressed", args).fetchall()
        last = c.execute(f"SELECT id, time, severity, message FROM alerts WHERE {cond} ORDER BY id DESC LIMIT 1", args).fetchone()
    out = {"open": 0, "unacked": 0, "critical": 0, "warning": 0, "info": 0, "suppressed": 0}
    for r in rows:
        out["open"] += r["n"]
        out[r["severity"]] = out.get(r["severity"], 0) + r["n"]
        if r["unacked"]:
            out["unacked"] += r["n"]
        if r["suppressed"]:
            out["suppressed"] += r["n"]
    out["last"] = dict(last) if last else None
    return out


def query(network=None, since=None, until=None, open_only=False, limit=500, status=None, severity=None, source=None,
          q=None, assignee=None, site=None, sites=None):
    """Truy vấn cảnh báo theo bộ lọc (mạng, thời gian, trạng thái, mức độ, nguồn, chi nhánh...)"""
    where, args = _site_cond(site, sites)
    if status == "open":
        where.append("resolved_at IS NULL AND ack_at IS NULL")
    elif status == "ack":
        where.append("resolved_at IS NULL AND ack_at IS NOT NULL")
    elif status == "active":
        where.append("resolved_at IS NULL")
    elif status == "resolved":
        where.append("resolved_at IS NOT NULL")
    for col, val in (("severity", severity), ("source", source), ("assignee", assignee)):
        if val:
            where.append(f"{col} = ?")
            args.append(val)
    if q:
        where.append("(message LIKE ? OR device LIKE ? OR link LIKE ?)")
        args += [f"%{q}%"] * 3
    if network:
        where.append("network = ?")
        args.append(network)
    if since:
        where.append("time >= ?")
        args.append(since)
    if until:
        where.append("time <= ?")
        args.append(until)
    if open_only:
        where.append("resolved_at IS NULL")
    sql = "SELECT * FROM alerts" + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY time DESC LIMIT ?"
    args.append(min(max(int(limit), 1), 5000))
    with db() as c:
        return [_row(r) for r in c.execute(sql, args).fetchall()]


def stats(network=None, since=None, site=None, sites=None):
    """Số liệu xử lý sự cố: tổng, đang mở, MTTA (tới khi có người xác nhận), MTTR (tới khi hết / được đóng)."""
    rows = query(network, since, limit=5000, site=site, sites=sites)
    closed = [r for r in rows if r["duration_s"] is not None]
    acked = [r["ack_at"] - r["time"] for r in rows if r.get("ack_at")]
    return {"total": len(rows), "open": sum(1 for r in rows if not r["resolved_at"]),
            "mttr_s": round(sum(r["duration_s"] for r in closed) / len(closed), 1) if closed else None,
            "mtta_s": round(sum(acked) / len(acked), 1) if acked else None,
            "by_kind": {k: sum(1 for r in rows if r["kind"] == k) for k in {r["kind"] for r in rows}},
            "by_severity": {k: sum(1 for r in rows if r["severity"] == k) for k in SEVERITIES}}


_last_fill = {}


def fill_sites(network, every=60.0):
    """Gắn chi nhánh cho cảnh báo đang mở chưa có cột site"""
    now = time.time()
    if not network or now - _last_fill.get(network, 0) < every:
        return 0
    _last_fill[network] = now
    with db() as c:
        rows = c.execute("SELECT id, device, link FROM alerts WHERE network = ? AND resolved_at IS NULL AND site IS NULL "
                         "AND (device IS NOT NULL OR link IS NOT NULL)", (network,)).fetchall()
        n = 0
        for r in rows:
            site = _site_of(network, r["device"], r["link"])
            if site:
                c.execute("UPDATE alerts SET site = ? WHERE id = ?", (site, r["id"]))
                n += 1
    return n
