import ipaddress
import json
import threading
import time

from .. import config
from ..adapters import agent, branch
from ..adapters.router import DIA_WANS, PREFERENCE, WAN_LABELS
from ..errors import IBNError
from ..ssot import alerts, sites, store
from ..ssot.audit import SYSTEM, audit
from ..ssot.db import db
from ..ssot.network_model import check_key, network_label, read_live_state, running_network

OPS = ("branch_view", "branch_preview", "branch_add", "branch_remove")
OLD_AGENT = ("Dịch vụ netlab-agent đang chạy code cũ (chưa có lệnh mở chi nhánh): chạy sudo systemctl restart netlab-agent "
             "trong máy ảo.")
NOT_RUNNING = "Mạng này không chạy: chỉ mở hoặc đóng chi nhánh được khi mạng đang chạy."
STATUS_LABELS = {"pending": "Chờ duyệt", "active": "Đang hoạt động", "failed": "Dựng lỗi", "rejected": "Bị từ chối",
                 "removed": "Đã đóng"}
ORDER = {"pending": 0, "failed": 1, "active": 2, "rejected": 3, "removed": 4}
LIVE = ("pending", "active", "failed")
KINDS = {"branch": "Chi nhánh", "dc": "Trung tâm dữ liệu"}
TEXT_MAX = {"name": 80, "city": 60, "country": 60, "address": 200, "note": 300}
STATE_WAIT = float(8)
LOCK = threading.RLock()


def _need_agent(st):
    """Chặn khi agent chưa có thao tác chi nhánh (agent cũ)"""
    if not set(OPS) <= set(st.get("ops") or []):
        raise IBNError(503, OLD_AGENT)


def _running(key):
    """Trạng thái netlab-agent khi mạng key đang chạy và agent có lệnh mở chi nhánh."""
    st, run_key, why = running_network()
    if key != run_key:
        raise IBNError(409, why or NOT_RUNNING)
    _need_agent(st)
    return st


def _row(r):
    """Dòng bảng branches -> dict, giải mã JSON và nhãn trạng thái"""
    d = dict(r)
    for k in ("spec", "layout", "profile"):
        d[k] = json.loads(d[k]) if d.get(k) else None
    d["status_label"] = STATUS_LABELS.get(d["status"], d["status"])
    lay = d["layout"] or {}
    d["devices"] = len(branch.node_names(lay)) if lay else None
    return d


def _rows(key):
    """Các chi nhánh của mạng, sắp theo trạng thái rồi thời gian"""
    with db() as c:
        rows = c.execute("SELECT * FROM branches WHERE network = ?", (key,)).fetchall()
    return sorted((_row(r) for r in rows), key=lambda r: (ORDER.get(r["status"], 9), -(r["decided_at"] or r["created_at"])))


def _get(key, rid):
    """Một yêu cầu chi nhánh, không có thì 404"""
    with db() as c:
        r = c.execute("SELECT * FROM branches WHERE id = ? AND network = ?", (rid, key)).fetchone()
    if r is None:
        raise IBNError(404, f"Không có yêu cầu chi nhánh #{rid}")
    return _row(r)


def _pack(fields):
    """Mã hóa JSON các trường spec / layout / profile để ghi"""
    out = dict(fields)
    for k in ("spec", "layout", "profile"):
        if k in out and out[k] is not None:
            out[k] = json.dumps(out[k], ensure_ascii=False)
    return out


def _update(rid, **fields):
    """Cập nhật các trường của một chi nhánh"""
    f = _pack(fields)
    with db() as c:
        c.execute(f"UPDATE branches SET {', '.join(k + ' = ?' for k in f)} WHERE id = ?", (*f.values(), rid))


def _insert(key, **fields):
    """Thêm một dòng chi nhánh -> id"""
    f = _pack({"network": key, "created_at": time.time(), **fields})
    with db() as c:
        return c.execute(f"INSERT INTO branches({', '.join(f)}) VALUES ({', '.join('?' for _ in f)})", tuple(f.values())).lastrowid


def _who(user):
    """Tên người thao tác, không có thì tên hệ thống"""
    return (user or {}).get("username") or SYSTEM


def _text(body, k, required=False):
    """Đọc trường chữ của yêu cầu, cắt độ dài, bắt buộc thì kiểm tra"""
    v = str(body.get(k) or "").strip()[:TEXT_MAX[k]]
    if required and len(v) < 2:
        raise IBNError(400, "Tên chi nhánh cần ít nhất 2 ký tự (vd. Chi nhánh Cần Thơ)")
    return v


def _role(spec, kind):
    """Vai trò chi nhánh theo số máy (nhỏ / vừa / lớn / trung tâm dữ liệu)"""
    if kind == "dc":
        return KINDS["dc"]
    hosts = spec["access"] * spec["per_access"]
    return "Chi nhánh nhỏ" if hosts <= 6 else "Chi nhánh vừa" if hosts <= 12 else "Chi nhánh lớn"


def check_profile(body, spec):
    """Hồ sơ chi nhánh mới (tên, quốc gia, loại, địa chỉ) -> hồ sơ cho trang Chi nhánh."""
    kind = body.get("kind") or "branch"
    if kind not in KINDS:
        raise IBNError(400, "Loại phải là Chi nhánh hoặc Trung tâm dữ liệu")
    return {"name": _text(body, "name", True), "city": _text(body, "city"), "country": _text(body, "country"), "kind": kind,
            "address": _text(body, "address"), "role": _role(spec, kind),
            "lan_model": branch.MODELS[spec["lan_model"]]["profile"]}


def _spec(body, k):
    """Kiểm tra thông số chi nhánh mới, sai thì 400"""
    try:
        return branch.check_spec({**{x: body.get(x) for x in ("lan_model", "access", "per_access", "wans", "dhcp")},
                                  "k": k, "name": str(body.get("name") or "").strip()})
    except ValueError as e:
        raise IBNError(400, str(e)) from None


def _intent_nets(key):
    """Dải IP các intent LAN đang dùng (chi nhánh mới không lấy dải trùng)."""
    intents, _ = store.current_intents(key)
    out = []
    for i in intents:
        sub = (i.get("params") or {}).get("subnet") if i.get("type") == "lan" else None
        try:
            if sub:
                out.append(ipaddress.ip_network(sub, strict=False))
        except ValueError:
            pass
    return out


def _live_addrs(state):
    """Mọi địa chỉ IP / dải đang dùng trên mạng đang chạy"""
    out = []
    for n in (state or {}).get("nodes", []):
        for v in (n.get("ip"), n.get("lan"), *(n.get("nets") or ())):
            try:
                if v:
                    out.append(ipaddress.ip_interface(v if "/" in str(v) else f"{v}/32"))
            except ValueError:
                pass
    return out


def _taken(key, state, skip=None):
    """Mã chi nhánh, tên thiết bị, địa chỉ, dải intent LAN đang có (yêu cầu skip không tính)."""
    codes = set(sites.site_map(key, max_age=0)["codes"])
    codes |= {r["code"] for r in _rows(key) if r["status"] in LIVE and r["id"] != skip}
    return codes, {n["id"] for n in (state or {}).get("nodes", [])}, _live_addrs(state), _intent_nets(key)


def _k_free(k, taken):
    """Số thứ tự k còn trống: chưa có mã, tên router, tên switch, dải 10.k.0.0/16"""
    codes, names, addrs, nets = taken
    zone = ipaddress.ip_network(f"10.{k}.0.0/16")
    prefix = f"c{k}"
    return not (branch.code_of(k) in codes or f"r{k}" in names
                or any(n.startswith(prefix) and n[len(prefix):][:1].isalpha() for n in names)
                or any(a.ip in zone for a in addrs) or any(n.overlaps(zone) for n in nets))


def free_k(key, state, skip=None):
    """Số campus còn trống cho chi nhánh mới (mã CN<k>, router r<k>, switch c<k>..., dải 10.<k>.0.0/16) -> k, None nếu hết."""
    taken = _taken(key, state, skip)
    return next((k for k in range(branch.FIRST, branch.LAST + 1) if _k_free(k, taken)), None)


def _check_k(key, state, k, skip=None):
    """Số campus của yêu cầu vẫn còn trống lúc duyệt (chi nhánh khác, intent LAN có thể đã lấy sau khi gửi yêu cầu)."""
    if not _k_free(k, _taken(key, state, skip)):
        raise IBNError(409, f"Mã {branch.code_of(k)} hoặc dải 10.{k}.0.0/16 đã có chi nhánh / intent khác dùng: từ chối "
                            "yêu cầu này và gửi yêu cầu mới")


def _preview_call(spec):
    """Nhờ agent xem trước bố trí thiết bị của chi nhánh"""
    return agent.call_agent({"op": "branch_preview", "spec": spec}, timeout=30)


def _notes(resp, spec):
    """Ghi chú khi xem trước: thiếu DIA, ONOS, dnsmasq, chờ STP"""
    out = []
    if not resp.get("dia"):
        out.append("Chi nhánh không có đường Internet hoặc LTE/4G nên không ra Internet trực tiếp (DIA)")
    if spec["lan_model"] == "sdn" and not resp.get("sdn"):
        out.append("Mạng đang chạy không nối ONOS: switch của mô hình SDN chạy như switch tự học")
    if spec["dhcp"] and not resp.get("dnsmasq"):
        out.append("Máy ảo chưa cài dnsmasq nên chưa chạy được DHCP tại chi nhánh")
    if spec["lan_model"] == "three_tier":
        out.append("Mô hình Three-Tier có đường dự phòng: chờ RSTP hội tụ vài giây khi dựng")
    return out


def _wan_text(wans):
    """Chuỗi mô tả các đường WAN và băng thông"""
    return ", ".join(f"{WAN_LABELS[w]} {p['bw']:g} Mbps" for w, p in wans.items())


def preview(key, body, user):
    """Xem trước chi nhánh mới (chưa lưu gì): mã, bố trí thiết bị, địa chỉ, tuyến thêm trên router các site khác."""
    key = check_key(key)
    sites.require_enterprise(user, "mở chi nhánh mới")
    with LOCK:
        _running(key)
        state = read_live_state() or {}
        k = free_k(key, state)
        if k is None:
            raise IBNError(409, "Đã hết số campus cho chi nhánh mới (CN7–CN99)")
        spec = _spec(body, k)
        profile = check_profile(body, spec)
        resp = _preview_call(spec)
    return {"code": spec["code"], "k": k, "spec": spec, "profile": profile, "layout": resp["layout"],
            "routes": resp.get("routes") or {}, "shared": resp.get("shared") or [], "dia": resp.get("dia") or [],
            "notes": _notes(resp, spec)}


def create(key, body, user):
    """Gửi yêu cầu mở chi nhánh: kiểm tra trên mạng đang chạy rồi lưu chờ người có quyền duyệt."""
    out = preview(key, body, user)
    with LOCK:
        rid = _insert(key, code=out["code"], k=out["k"], status="pending", spec=out["spec"], profile=out["profile"],
                      layout=None, created_by=_who(user))
        spec = out["spec"]
        audit(user, "network", "Gửi yêu cầu mở chi nhánh",
              f"[{network_label(key)}] {out['code']} · {out['profile']['name']}: LAN {branch.MODELS[spec['lan_model']]['label']}, "
              f"{spec['access']} switch truy cập × {spec['per_access']} máy, WAN {_wan_text(spec['wans'])}")
    return {**out, "item": _get(key, rid)}


def _check_self(user, r):
    """Chặn tự duyệt yêu cầu của mình khi không cho phép (Super Admin thì được, như với intent)"""
    who = user or {}
    if not config.APPROVAL_ALLOW_SELF and r.get("created_by") == who.get("username") and who.get("role") != "super_admin":
        raise IBNError(403, "Không được tự duyệt yêu cầu của mình: cần một tài khoản khác có quyền duyệt.")


def _invalidate(key):
    """Xóa bộ nhớ đệm mã / nhãn chi nhánh của mạng"""
    sites._maps.pop(key, None)
    sites._labels.pop(key, None)


def _wait_state(router_name, present):
    """Chờ trạng thái mạng (runner ghi mỗi giây) có / không còn router của chi nhánh trước khi tính lại intent."""
    end = time.time() + STATE_WAIT
    while time.time() < end:
        state = read_live_state() or {}
        if (router_name in {n["id"] for n in state.get("nodes", [])}) == present:
            return True
        time.sleep(0.25)
    return False


def _reapply(user):
    """Sơ đồ vừa đổi (mở / đóng chi nhánh): áp dụng lại intent để chính sách SD-WAN cho mọi chi nhánh, trunk... tính cả thay đổi."""
    from ..fulfillment.orchestration.orchestrator import apply_all
    try:
        res = apply_all(user)
    except IBNError as e:
        return {"applied": False, "reason": e.detail}
    return {k: res.get(k) for k in ("applied", "ok", "total", "reason") if k in res}


def _backup(reason):
    """Yêu cầu sao lưu cấu hình sau khi đổi chi nhánh"""
    try:
        from . import config_backup
        config_backup.request(reason)
    except Exception as e:
        print(f"[branches] sao lưu: {e}", flush=True)


def approve(key, rid, user):
    """Duyệt yêu cầu mở chi nhánh: netlab-agent dựng chi nhánh vào mạng đang chạy, rồi áp dụng lại intent."""
    key = check_key(key)
    sites.require_enterprise(user, "duyệt mở chi nhánh")
    with LOCK:
        _running(key)
        r = _get(key, rid)
        if r["status"] not in ("pending", "failed"):
            raise IBNError(409, f"Yêu cầu {r['code']} đang ở trạng thái {r['status_label']}, không duyệt được")
        _check_self(user, r)
        _check_k(key, read_live_state() or {}, r["k"], skip=rid)
        try:
            resp = agent.call_agent({"op": "branch_add", "spec": r["spec"]}, timeout=300)
        except IBNError as e:
            _update(rid, status="failed", note=str(e.detail)[:500], decided_by=_who(user), decided_at=time.time())
            audit(user, "network", "Mở chi nhánh", f"[{network_label(key)}] {r['code']} · {r['profile']['name']}: lỗi {e.detail}",
                  result="error")
            raise
        lay, now = resp.get("branch") or {}, time.time()
        _update(rid, status="active", layout=lay, note=None, decided_by=_who(user), decided_at=now, built_at=now)
        _wait_state(lay.get("router", {}).get("name"), True)
        _invalidate(key)
        steps, warnings = resp.get("steps") or [], resp.get("warnings") or []
        audit(user, "network", "Mở chi nhánh",
              f"[{network_label(key)}] {r['code']} · {r['profile']['name']}: LAN {lay.get('lan')}, {len(lay.get('switches') or [])} "
              f"switch, {len(lay.get('hosts') or [])} máy, WAN {_wan_text(r['spec']['wans'])}; " + "; ".join(steps)
              + (". Lưu ý: " + "; ".join(warnings) if warnings else ""))
        apply = _reapply(user)
        _backup("branch")
    return {"item": _get(key, rid), "steps": steps, "warnings": warnings, "apply": apply}


def reject(key, rid, body, user):
    """Từ chối yêu cầu mở chi nhánh."""
    key = check_key(key)
    sites.require_enterprise(user, "từ chối yêu cầu mở chi nhánh")
    with LOCK:
        r = _get(key, rid)
        if r["status"] != "pending":
            raise IBNError(409, f"Yêu cầu {r['code']} đang ở trạng thái {r['status_label']}, không từ chối được")
        note = str((body or {}).get("note") or "").strip()[:TEXT_MAX["note"]] or None
        _update(rid, status="rejected", note=note, decided_by=_who(user), decided_at=time.time())
        audit(user, "network", "Từ chối yêu cầu mở chi nhánh",
              f"[{network_label(key)}] {r['code']} · {r['profile']['name']}" + (f". Lý do: {note}" if note else ""))
    return {"item": _get(key, rid)}


def cancel(key, rid, user):
    """Bỏ yêu cầu chưa duyệt (hoặc dòng đã từ chối / dựng lỗi / đã đóng) khỏi danh sách."""
    key = check_key(key)
    sites.require_enterprise(user, "xóa yêu cầu chi nhánh")
    with LOCK:
        r = _get(key, rid)
        if r["status"] == "active":
            raise IBNError(409, f"Chi nhánh {r['code']} đang hoạt động: đóng chi nhánh trước")
        with db() as c:
            c.execute("DELETE FROM branches WHERE id = ?", (rid,))
        audit(user, "network", "Xóa yêu cầu chi nhánh", f"[{network_label(key)}] {r['code']} · {r['profile']['name']} "
                                                        f"({r['status_label']})")
    return {"deleted": rid}


def _blockers(key, r):
    """Thứ còn dùng chi nhánh (intent nhắc tới chi nhánh / thiết bị của nó, thiết bị tiếp nhận cắm vào nó) -> danh sách lý do."""
    code, lay = r["code"], r["layout"] or {}
    out = []
    intents, _ = store.current_intents(key)
    m = sites.site_map(key, max_age=0)
    for i in intents:
        p = i.get("params") or {}
        if i.get("type") == "sdwan":
            hit = code in (p.get("site"), p.get("peer"))
        else:
            try:
                hit = code in sites.intent_sites(i["type"], p, intents, m)
            except Exception:
                hit = False
        if hit:
            out.append(f"intent #{i['id']}")
    mine = set(branch.node_names(lay)) if lay else set()
    with db() as c:
        rows = c.execute("SELECT serial, name, parent FROM onboarding WHERE network = ? AND status IN ('pending', 'active', "
                         "'rejected')", (key,)).fetchall()
    out += [f"thiết bị tiếp nhận {x['name'] or x['serial']} (cắm vào {x['parent']})" for x in rows if x["parent"] in mine]
    return out


def remove(key, rid, body, user):
    """Đóng chi nhánh đã mở lúc chạy: gỡ tuyến trên router các site khác, gỡ thiết bị, áp dụng lại intent."""
    key = check_key(key)
    sites.require_enterprise(user, "đóng chi nhánh")
    with LOCK:
        _running(key)
        r = _get(key, rid)
        if r["status"] != "active":
            raise IBNError(409, f"Chi nhánh {r['code']} đang ở trạng thái {r['status_label']}, không đóng được")
        if str((body or {}).get("confirm") or "").strip().upper() != r["code"].upper():
            raise IBNError(400, f"Gõ đúng mã {r['code']} để xác nhận đóng chi nhánh")
        block = _blockers(key, r)
        if block:
            raise IBNError(409, f"Chi nhánh {r['code']} còn được dùng: {', '.join(block[:6])} — xóa / sửa intent và rút thiết bị "
                                "trước rồi đóng chi nhánh")
        resp = agent.call_agent({"op": "branch_remove", "code": r["code"]}, timeout=180)
        now = time.time()
        note = str((body or {}).get("note") or "").strip()[:TEXT_MAX["note"]] or None
        _update(rid, status="removed", removed_by=_who(user), removed_at=now, note=note)
        lay = r["layout"] or {}
        _wait_state((lay.get("router") or {}).get("name"), False)
        _invalidate(key)
        closed = alerts.resolve_site(key, r["code"], resp.get("removed") or [], now)
        steps, warnings = resp.get("steps") or [], resp.get("warnings") or []
        audit(user, "network", "Đóng chi nhánh",
              f"[{network_label(key)}] {r['code']} · {r['profile']['name']}: " + "; ".join(steps)
              + (f"; đóng {closed} cảnh báo của chi nhánh" if closed else "") + (f". Lý do: {note}" if note else "")
              + (". Lưu ý: " + "; ".join(warnings) if warnings else ""))
        apply = _reapply(user)
        _backup("branch")
    return {"item": _get(key, rid), "steps": steps, "warnings": warnings, "apply": apply}


def restore(st=None, key=None):
    """Mạng vừa dựng lại: dựng lại các chi nhánh đã mở theo bố trí đã lưu (cùng tên, IP, MAC) -> (số đã dựng, lỗi)."""
    if st is None:
        st, key, why = running_network()
        if why:
            return 0, []
    if not set(OPS) <= set(st.get("ops") or []):
        return 0, []
    with LOCK:
        rows = sorted((r for r in _rows(key) if r["status"] == "active"), key=lambda r: r["k"])
        if not rows:
            return 0, []
        have = set((agent.call_agent({"op": "branch_view"}, timeout=20).get("branches") or {}))
        done, errors, last = 0, [], None
        for r in rows:
            akey = f"branch:{key}:{r['code']}"
            if r["code"] in have:
                continue
            try:
                resp = agent.call_agent({"op": "branch_add", "spec": r["spec"], "layout": r["layout"]}, timeout=300)
            except IBNError as e:
                errors.append(f"{r['code']}: {e.detail}")
                _update(r["id"], note=f"Không dựng lại được sau khi mạng dựng lại: {e.detail}"[:500])
                alerts.raise_alert(key, "branches", "branch", f"Không dựng lại được chi nhánh {r['code']} "
                                   f"({r['profile']['name']}) sau khi mạng dựng lại: {e.detail}", "critical", akey,
                                   run_id=st.get("run_id"))
                continue
            lay = resp.get("branch") or r["layout"]
            _update(r["id"], layout=lay, note=None)
            alerts.resolve(akey)
            done += 1
            last = (lay.get("router") or {}).get("name")
        if done:
            _wait_state(last, True)
            _invalidate(key)
        if done or errors:
            audit(None, "network", "Dựng lại chi nhánh đã mở",
                  f"[{network_label(key)}] {done} chi nhánh" + (f". Lỗi: {'; '.join(errors[:3])}" if errors else ""),
                  result="error" if errors else "ok")
    return done, errors


def declared(key):
    """Hồ sơ các chi nhánh đã mở (cho trang Chi nhánh, nhãn cảnh báo): {mã: hồ sơ}."""
    with db() as c:
        rows = c.execute("SELECT code, profile FROM branches WHERE network = ? AND status = 'active'", (key,)).fetchall()
    out = {}
    for r in rows:
        try:
            out[r["code"]] = json.loads(r["profile"] or "{}")
        except ValueError:
            pass
    return out


def _options():
    """Lựa chọn cho form mở chi nhánh: mô hình LAN, đường WAN, giới hạn, quốc gia"""
    return {"models": [{"id": m, "label": v["label"], "access": list(v["access"]), "per": list(v["per"])}
                       for m, v in branch.MODELS.items()],
            "wans": [{"id": w, "label": WAN_LABELS[w], "dia": w in DIA_WANS, "default": branch.DEFAULT_WANS[w]}
                     for w in PREFERENCE],
            "limits": {k: list(v) for k, v in branch.LIMITS.items()}, "countries": list(sites.COUNTRIES), "country": sites.HOME_COUNTRY,
            "kinds": [{"id": k, "label": v} for k, v in KINDS.items()]}


def view(key, user=None):
    """Hạ tầng › Chi nhánh: yêu cầu mở / đóng chi nhánh, mã kế tiếp, lựa chọn của trình hướng dẫn."""
    key = check_key(key)
    st, run_key, why = running_network()
    out = {"network": key, "running": key == run_key, "note": None, "next": None, "allow_self": config.APPROVAL_ALLOW_SELF,
           "items": _rows(key), **_options()}
    if key != run_key:
        out["note"] = why or NOT_RUNNING
    elif not set(OPS) <= set(st.get("ops") or []):
        out["note"] = OLD_AGENT
    else:
        k = free_k(key, read_live_state() or {})
        out["next"] = {"k": k, "code": branch.code_of(k)} if k else None
    out["counts"] = {s: sum(1 for r in out["items"] if r["status"] == s) for s in STATUS_LABELS}
    return out
