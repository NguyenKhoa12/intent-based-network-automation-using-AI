import json
import re
import time

from .. import config
from ..adapters import agent, firewall
from ..adapters.mininet import _site_router, sdwan_from_graph
from ..errors import IBNError
from .db import db
from .network_model import LEGACY, file_network_ids, file_sites, file_topology, network_label, network_title, read_live_state, running_key

PROFILE_KEY = "site_profiles"
ORG_KEY = "org_profile"
ORG_DEFAULT = "Mạng doanh nghiệp"
ORG_TTL_S = 5
HOME_COUNTRY = "Việt Nam"
COUNTRIES = ("Việt Nam", "Trung Quốc", "Hoa Kỳ", "Nhật Bản", "Hàn Quốc", "Singapore", "Thái Lan", "Lào", "Campuchia",
             "Malaysia", "Indonesia", "Philippines", "Myanmar", "Ấn Độ", "Úc", "Đức", "Pháp", "Anh", "Hà Lan", "Canada")
LEGACY_REGIONS = ("Miền Bắc", "Miền Trung", "Miền Nam")
KINDS = {"hq": "Trụ sở", "dc": "Trung tâm dữ liệu", "branch": "Chi nhánh"}
EDITABLE = {"name": 80, "city": 60, "country": 60, "address": 200, "contact": 80, "phone": 30, "email": 120, "note": 500}
FROM_FILE = ("name", "city", "country", "kind", "role", "lan_model", "address", "contact", "phone", "email", "note")
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")
CODE_RE = re.compile(r"^[A-Za-z0-9_\-]{1,16}$")
ALL = "*"
STATUS_LABELS = {"up": "Hoạt động tốt", "warn": "Cần chú ý", "down": "Mất kết nối", "off": "Chưa chạy mạng"}
DEGRADED_LOSS = 5.0
DEGRADED_WINDOW_S = 60
WAN_ORDER = ("mpls", "internet", "lte")

_maps = {}
_labels = {}
_org = {}


def code_key(code):
    """Thứ tự tự nhiên của mã site: CN2 trước CN10."""
    m = re.match(r"([A-Za-z]+)(\d+)$", code or "")
    return (m.group(1).upper(), int(m.group(2))) if m else ((code or "").upper(), 0)


def live_key(state):
    """Khóa mạng của trạng thái runner.py ghi (không cần hỏi netlab-agent): "file enterprise6.py" + tên mạng."""
    src, name = state.get("source") or "", state.get("name") or ""
    if src.startswith("file "):
        return f"{src[5:].rsplit('.', 1)[0]}:{name}"
    return f"builtin:{name}" if name else None


def primary_key(st=None):
    """Mạng của doanh nghiệp: mạng đang chạy; chưa chạy thì ENTERPRISE_NETWORK (có trong thư mục topo)"""
    st = st if st is not None else agent.status()
    run = running_key(st)
    if run:
        return run
    ids = file_network_ids()
    if config.ENTERPRISE_NETWORK in ids:
        return config.ENTERPRISE_NETWORK
    return ids[0] if ids else None


def _graph(key):
    """(sơ đồ {nodes, links}, đang chạy?) của mạng key: đang chạy -> trạng thái thật runner.py ghi"""
    state = read_live_state()
    if state and state.get("running") and live_key(state) == key:
        return state, True
    if not key or key == LEGACY or key.startswith("builtin:"):
        return None, False
    return file_topology(key), False


def _data_links(data):
    """Liên kết dữ liệu (bỏ liên kết controller)"""
    return [l for l in data.get("links", []) if l.get("kind") != "control"]


def assign(nodes, links):
    """{thiết bị: mã chi nhánh | None}."""
    shared = {n["id"] for n in nodes if n.get("wan") or n.get("type") == "controller" or n.get("internet")}
    root = {n["id"]: n["id"] for n in nodes if n["id"] not in shared}

    def find(x):
        """Gốc của tập hợp (union-find, nén đường đi)"""
        while root[x] != x:
            root[x] = root[root[x]]
            x = root[x]
        return x

    for l in links:
        if l.get("kind") == "control":
            continue
        a, b = l["source"], l["target"]
        if a in root and b in root:
            ra, rb = find(a), find(b)
            if ra != rb:
                root[ra] = rb
    site_of_group = {}
    for n in nodes:
        if n["id"] in root and _site_router(n) and n.get("site"):
            site_of_group.setdefault(find(n["id"]), str(n["site"]))
    out = {n["id"]: None for n in nodes}
    for x in root:
        out[x] = site_of_group.get(find(x))
    return out


def site_map(key, max_age=5.0):
    """Bản đồ chi nhánh của mạng key (cache max_age giây)"""
    now = time.time()
    hit = _maps.get(key)
    if hit and now - hit[0] < max_age:
        return hit[1]
    data, _ = _graph(key) if key else (None, False)
    out = {"nodes": {}, "hub": None, "codes": []}
    if data:
        nodes, links = data.get("nodes", []), _data_links(data)
        model = sdwan_from_graph(nodes, links) or {"hub": None, "sites": {}}
        out = {"nodes": assign(nodes, links), "hub": model["hub"], "codes": _ordered(model)}
    _maps[key] = (now, out)
    return out


def _ordered(model):
    """Mã site sắp trụ sở trước rồi theo số"""
    return sorted(model["sites"], key=lambda c: (not model["sites"][c]["hub"], code_key(c)))


def _meta_get(k, default):
    """Đọc giá trị JSON trong bảng meta, sai kiểu thì mặc định"""
    with db() as c:
        row = c.execute("SELECT value FROM meta WHERE key = ?", (k,)).fetchone()
    if not row:
        return default
    try:
        v = json.loads(row["value"])
    except ValueError:
        return default
    return v if isinstance(v, type(default)) else default


def _meta_set(k, v):
    """Ghi giá trị JSON vào bảng meta"""
    with db() as c:
        c.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (k, json.dumps(v, ensure_ascii=False)))


def org():
    """Hồ sơ doanh nghiệp: {"name"}; nhớ vài giây vì mọi nhãn mạng đều đọc tên này"""
    if time.monotonic() - _org.get("at", -ORG_TTL_S) >= ORG_TTL_S:
        saved = _meta_get(ORG_KEY, {})
        _org.update(name=str(saved.get("name") or ORG_DEFAULT), at=time.monotonic())
    return {"name": _org["name"]}


def set_org(name):
    """Đổi tên doanh nghiệp"""
    name = (name or "").strip()[:80]
    if not name:
        raise IBNError(400, "Tên doanh nghiệp không được để trống.")
    _meta_set(ORG_KEY, {"name": name})
    _org.clear()
    return org()


def _opened(key):
    """Hồ sơ các chi nhánh mở thêm khi mạng đang chạy (ibn/nms/branches.py)."""
    if not key:
        return {}
    try:
        from ..nms import branches
        return branches.declared(key)
    except Exception as e:
        print(f"[sites] chi nhánh mở thêm: {e}", flush=True)
        return {}


def profiles(key, model):
    """{mã: hồ sơ} của các site trong mô hình SD-WAN: mặc định"""
    declared = {**(file_sites(key) if key else {}), **_opened(key)}
    saved = _meta_get(PROFILE_KEY, {}).get(key, {})
    out = {}
    for code, s in model["sites"].items():
        p = {"code": code, "name": "Trụ sở" if s["hub"] else f"Chi nhánh {code}", "city": "", "country": "",
             "kind": "hq" if s["hub"] else "branch", "role": "", "lan_model": "", "address": "", "contact": "", "phone": "",
             "email": "", "note": ""}
        p.update({k: v for k, v in (declared.get(code) or {}).items() if k in FROM_FILE and v not in (None, "")})
        p.update({k: v for k, v in (saved.get(code) or {}).items() if k in EDITABLE})
        old = (saved.get(code) or {}).get("region") or (declared.get(code) or {}).get("region")
        if not p["country"] and old in LEGACY_REGIONS:
            p["country"] = HOME_COUNTRY
        p["kind"] = p["kind"] if p["kind"] in KINDS else ("hq" if s["hub"] else "branch")
        wans = sorted(s["wans"], key=lambda w: (WAN_ORDER.index(w) if w in WAN_ORDER else len(WAN_ORDER), w))
        p.update(kind_label=KINDS[p["kind"]], router=s["router"], backup=s.get("backup"), hub=s["hub"], lan=s["lan"],
                 gw=s.get("vip") or s["gw"], wans=wans,
                 zones=[{"zone": z["zone"], "label": z.get("label") or z["zone"], "net": z["net"], "gw": z.get("vip") or z.get("gw")}
                        for z in s.get("zones") or () if z["zone"] not in firewall.SITE_LANS])
        out[code] = p
    return out


def places(key, model):
    """{mã: {name, city, hub}} của các chi nhánh — để đọc tên thành phố trong câu intent"""
    return {c: {k: p[k] for k in ("name", "city", "hub")} for c, p in profiles(key, model).items()}


def update_profile(key, code, changes):
    """Sửa các trường EDITABLE của một chi nhánh -> hồ sơ mới."""
    m = site_map(key, max_age=0)
    if code not in m["codes"]:
        raise IBNError(404, f"Không có chi nhánh {code} trong {network_title(key)}.")
    clean = {}
    for k, v in (changes or {}).items():
        if k not in EDITABLE:
            continue
        v = ("" if v is None else str(v)).strip()[:EDITABLE[k]]
        if k == "email" and v and not EMAIL_RE.match(v):
            raise IBNError(400, "Email không hợp lệ.")
        clean[k] = v
    if not clean:
        raise IBNError(400, "Không có trường nào để sửa.")
    allp = _meta_get(PROFILE_KEY, {})
    mine = {**(allp.get(key, {}).get(code) or {}), **clean}
    mine = {k: v for k, v in mine.items() if v != ""}
    allp.setdefault(key, {})[code] = mine
    _meta_set(PROFILE_KEY, allp)
    _labels.pop(key, None)
    return clean


def labels(key, max_age=30.0):
    """{mã: tên chi nhánh} của mạng key (cache) — gắn vào cảnh báo, thông báo."""
    now = time.time()
    hit = _labels.get(key)
    if hit and now - hit[0] < max_age:
        return hit[1]
    out = {}
    try:
        data, _ = _graph(key)
        if data:
            model = sdwan_from_graph(data.get("nodes", []), _data_links(data))
            if model:
                out = {c: p["name"] for c, p in profiles(key, model).items()}
    except Exception as e:
        print(f"[sites] tên chi nhánh: {e}", flush=True)
    _labels[key] = (now, out)
    return out


def label(key, code):
    """Nhãn chi nhánh dạng "CN3 · Chi nhánh TP. Hồ Chí Minh"; không có tên thì chỉ mã."""
    if not code:
        return None
    name = labels(key).get(code) if key else None
    return f"{code} · {name}" if name else code


def known_codes():
    """Mã các chi nhánh của mạng doanh nghiệp (để kiểm tra danh sách chi nhánh của tài khoản)."""
    try:
        return site_map(primary_key())["codes"]
    except Exception:
        return []


def site_of(key, device=None, link=None):
    """Chi nhánh của thiết bị hoặc liên kết "a|b" (đầu nào thuộc chi nhánh thì lấy đầu đó) trên mạng key."""
    if not key or not (device or link):
        return None
    nodes = site_map(key)["nodes"]
    if device:
        return nodes.get(device)
    a, _, b = str(link).partition("|")
    return nodes.get(a) or nodes.get(b)


def _lan_hosts(intents, names=(), vlan_ids=()):
    """Host (và switch nối LAN) của các LAN / VLAN được nhắc tên hoặc số VLAN trong intent định tuyến / ACL."""
    from ..fulfillment.translation.policy import lan_members
    wanted = {str(n).casefold() for n in names if n}
    ids = {v for v in vlan_ids if v is not None}
    out = []
    for i in intents:
        p = i.get("params") or {}
        if i.get("type") == "lan" and (str(p.get("name") or "").casefold() in wanted or p.get("vlan_id") in ids):
            out += lan_members(p) + ([p["switch"]] if p.get("switch") else [])
        elif i.get("type") == "vlan" and p.get("vlan_id") in ids:
            out += list(p.get("hosts") or [])
    return out


def intent_sites(type_, p, intents, m):
    """Các chi nhánh một intent chạm tới (tập mã; None trong tập = có phần không xác định được chi nhánh)."""
    nodes, hub, codes = m["nodes"], m["hub"], m["codes"]
    branches = [c for c in codes if c != hub]
    out = set()

    def add(*names):
        """Thêm chi nhánh của các thiết bị"""
        for n in names:
            out.add(nodes.get(n))

    if type_ in ("vlan", "qos"):
        add(*(p.get("hosts") or []))
    elif type_ == "block":
        add(p.get("src"), p.get("dst"))
    elif type_ == "lan":
        add(*(p.get("hosts") or []))
        if p.get("switch"):
            add(p["switch"])
    elif type_ in ("route", "acl"):
        if type_ == "route":
            names, ids = p.get("lans") or [], p.get("vlans") or []
        else:
            names, ids = [p.get("src"), p.get("dst")], [p.get("src_vlan"), p.get("dst_vlan")]
        add(*_lan_hosts(intents, names, ids))
        out.add(hub)
    elif type_ == "allow":
        hosts = [r for r in (p.get("src"), p.get("dst")) if isinstance(r, str) and re.match(r"^h\d+$", r)]
        if p.get("site"):
            out.add(p["site"])
        elif hosts and not p.get("only") and not p.get("deny"):
            add(*hosts)
        else:
            out.add(None)
    elif type_ == "sdwan":
        out.update([p["site"]] if p.get("site") else branches)
        peer = p.get("peer")
        if peer is None:
            out.add(hub)
        elif peer == "branches":
            out.update(branches)
        elif peer == "all":
            out.update(codes)
        else:
            out.add(peer)
    else:
        out.add(None)
    if not out:
        out.add(None)
    return out


def codes_text(codes, order=()):
    """Tập mã (có thể có None) -> danh sách để lưu / hiện: theo thứ tự order (trụ sở trước, xem site_map)"""
    rank = {c: i for i, c in enumerate(order)}
    named = sorted((c for c in codes if c), key=lambda c: (rank.get(c, len(rank)), code_key(c)))
    return named + ([ALL] if None in codes else [])


def changed_intents(before, after):
    """Intent bị thêm / xóa / đổi (loại, tham số, bật/tắt) giữa hai bản cấu hình: [(bản cũ | None, bản mới | None)]."""
    b = {i["id"]: i for i in before}
    a = {i["id"]: i for i in after}
    out = []
    for iid in sorted(set(b) | set(a)):
        x, y = b.get(iid), a.get(iid)
        if x is None or y is None or (x["type"], x["params"], x.get("enabled")) != (y["type"], y["params"], y.get("enabled")):
            out.append((x, y))
    return out


def out_of_scope(user, key, intents, new):
    """Các chi nhánh ngoài phạm vi của người dùng mà các intent này chạm tới (ALL: phần dùng chung); rỗng nếu đều trong phạm vi. new: [(bản cũ | None, bản mới | None)]"""
    scope = scope_of(user)
    if scope is None:
        return []
    m, pool = site_map(key), list(intents) + [y for _, y in new if y]
    need = {c for pair in new for v in pair if v for c in intent_sites(v["type"], v["params"], pool, m)}
    return codes_text({None if c == ALL else c for c in need} - scope, m["codes"])


def outside_text(user, codes):
    """Câu báo cho người gửi: yêu cầu chạm tới nơi nào ngoài phạm vi và ai sẽ duyệt"""
    named = [c for c in codes if c != ALL]
    where = ", ".join(named) + (" và phần dùng chung của cả mạng" if named and ALL in codes else "") if named else "phần dùng chung của cả mạng"
    who = "Super Admin hoặc quản trị viên toàn doanh nghiệp" if ALL in codes else f"Super Admin hoặc người quản lý {', '.join(named)}"
    mine = ", ".join(sorted(scope_of(user) or (), key=code_key))
    return f"Yêu cầu này chạm tới {where}, ngoài phạm vi {mine} của bạn. Bạn vẫn gửi duyệt được: {who} xem xét, duyệt xong thì hệ thống mới lưu và áp dụng."


def touched(key, before, after):
    """Danh sách chi nhánh một thay đổi cấu hình chạm tới (codes_text) — lưu kèm yêu cầu chờ duyệt."""
    m = site_map(key)
    pool = list(before) + list(after)
    need = set()
    for x, y in changed_intents(before, after):
        for v in (x, y):
            if v:
                need |= intent_sites(v["type"], v["params"], pool, m)
    return codes_text(need, m["codes"])


def intent_codes(intents, m):
    """{id intent: [mã chi nhánh]} cho danh sách intent (trang Intent lọc theo chi nhánh)."""
    out = {}
    for i in intents:
        try:
            out[i["id"]] = codes_text(intent_sites(i["type"], i["params"], intents, m), m["codes"])
        except Exception:
            out[i["id"]] = [ALL]
    return out


def scope_of(user):
    """Chi nhánh tài khoản được quản lý: None = toàn doanh nghiệp, hoặc tập mã."""
    if not user or not user.get("username"):
        return None
    if "sites" not in user:
        from . import users
        user = users.find(user["username"]) or user
    if user.get("role") == "super_admin":
        return None
    raw = user.get("sites")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    return set(raw) if isinstance(raw, list) and raw else None


def view_scope(user):
    """Chi nhánh tài khoản được XEM sơ đồ: None = cả doanh nghiệp"""
    scope = scope_of(user)
    if scope is None:
        return None
    from . import users
    if "view_sites" not in user:
        user = users.find(user["username"]) or user
    extra = users.view_site_list({**user, "sites": sorted(scope)})
    if extra == "*":
        return None
    return scope | set(extra or ())


def filter_graph(data, key, user):
    """Sơ đồ {nodes, links} chỉ còn phần tài khoản được xem"""
    codes = view_scope(user)
    if codes is None or not data:
        return data
    nodes = site_map(key)["nodes"] if key else {}
    mine = {n["id"] for n in data.get("nodes", []) if nodes.get(n["id"]) in codes}
    shared = set()
    for l in data.get("links", []):
        for a, b in ((l.get("source"), l.get("target")), (l.get("target"), l.get("source"))):
            if a in mine and b not in mine and not nodes.get(b):
                shared.add(b)
    keep = mine | shared
    out = {**data, "nodes": [n for n in data.get("nodes", []) if n["id"] in keep],
           "links": [l for l in data.get("links", []) if l.get("source") in keep and l.get("target") in keep]}
    out["view_scope"] = sorted(codes, key=code_key)
    return out


def check_view(user, code):
    """Xem chi tiết một chi nhánh: phải trong phạm vi xem."""
    codes = view_scope(user)
    if codes is not None and code not in codes:
        raise IBNError(403, f"Tài khoản {user.get('username')} chưa được cấp quyền xem chi nhánh {code} — nhờ quản trị viên "
                            "cấp quyền xem trong Người dùng & nhật ký › Người dùng.")


def device_visible(user, key, device, codes=None):
    """Thiết bị thuộc chi nhánh tài khoản được xem (thiết bị dùng chung, không thuộc chi nhánh nào, vẫn xem được)"""
    codes = view_scope(user) if codes is None else codes
    if codes is None:
        return True
    code = site_map(key)["nodes"].get(device)
    return code is None or code in codes


def check_device_view(user, key, device):
    """Xem chi tiết / cấu hình một thiết bị: thiết bị phải thuộc chi nhánh được xem"""
    if not device_visible(user, key, device):
        check_view(user, site_map(key)["nodes"].get(device))


def _who(user, scope):
    """Thông báo tài khoản chỉ quản lý một số chi nhánh"""
    return f"Tài khoản {user.get('username')} chỉ quản lý chi nhánh {', '.join(sorted(scope, key=code_key))}"


def require_enterprise(user, what):
    """Thao tác của cả mạng (chạy / dừng mạng, áp dụng lại mọi intent...): chỉ tài khoản toàn doanh nghiệp."""
    scope = scope_of(user)
    if scope is not None:
        raise IBNError(403, f"{_who(user, scope)}: {what} là thao tác của toàn doanh nghiệp — nhờ quản trị viên toàn "
                            "doanh nghiệp làm.")


def check_sites(user, codes, what):
    """Mọi chi nhánh trong codes phải thuộc phạm vi của tài khoản."""
    scope = scope_of(user)
    if scope is None:
        return
    codes = set(codes)
    if None in codes or ALL in codes:
        raise IBNError(403, f"{_who(user, scope)}: {what} chạm tới phần dùng chung của cả mạng (không thuộc chi nhánh "
                            "nào) — cần tài khoản toàn doanh nghiệp.")
    outside = sorted(codes - scope, key=code_key)
    if outside:
        raise IBNError(403, f"{_who(user, scope)}: {what} chạm tới {', '.join(outside)} — ngoài phạm vi của bạn. Nhờ "
                            "quản trị viên của chi nhánh đó hoặc của toàn doanh nghiệp.")


def check_nodes(user, names, what, key=None):
    """Thao tác trên thiết bị / liên kết (bật / tắt liên kết, ping, iperf)"""
    scope = scope_of(user)
    if scope is None:
        return
    nodes = site_map(key or primary_key())["nodes"]
    need = {nodes.get(n) for n in names}
    need.discard(None)
    check_sites(user, need or {None}, what)


def check_change(actors, key, before, after):
    """Thay đổi cấu hình intent (lifecycle): người gửi và người duyệt"""
    limited = [(u, s) for u, s in ((u, scope_of(u)) for u in actors if u) if s is not None]
    if not limited:
        return
    changed = changed_intents(before, after)
    if not changed:
        return
    from ..intent import summarize
    m = site_map(key)
    pool = list(before) + list(after)
    for x, y in changed:
        v = y or x
        need = set()
        for it in (x, y):
            if it:
                need |= intent_sites(it["type"], it["params"], pool, m)
        try:
            what = f"intent #{v['id']} ({summarize(v['type'], v['params'])})"
        except Exception:
            what = f"intent #{v['id']}"
        for u, _ in limited:
            check_sites(u, need, what)


def _alive(links):
    """(thiết bị có liên kết, thiết bị còn ít nhất một liên kết đang lên) — như tiêu chí Thiết bị hoạt động."""
    has, up = set(), set()
    for l in links:
        for n in (l["source"], l["target"]):
            has.add(n)
            if l.get("up") is not False:
                up.add(n)
    return has, up


def _alert_counts(key):
    """{mã chi nhánh | None: {mức: số cảnh báo chưa xử lý}} của mạng key."""
    out = {}
    with db() as c:
        rows = c.execute("SELECT site, severity, COUNT(*) AS n FROM alerts WHERE resolved_at IS NULL AND network = ? "
                         "GROUP BY site, severity", (key,)).fetchall()
    for r in rows:
        d = out.setdefault(r["site"], {"critical": 0, "warning": 0, "info": 0, "open": 0})
        d[r["severity"]] = d.get(r["severity"], 0) + r["n"]
        d["open"] += r["n"]
    return out


def _wan_link(links, routers, wan_sw, wan):
    """Liên kết router biên (router chính hoặc router dự phòng của site) – switch nhà mạng của loại WAN đó (None nếu không có)."""
    for l in links:
        if l["source"] in routers and wan_sw.get(l["target"]) == wan:
            return l
        if l["target"] in routers and wan_sw.get(l["source"]) == wan:
            return l
    return None


def _window_loss(samples):
    """Tỷ lệ mất gói (%) gộp các lần đo trong DEGRADED_WINDOW_S giây tính từ lần đo mới nhất (samples: mới nhất trước); None nếu không có"""
    if not samples:
        return None
    t0 = samples[0].get("time") or 0
    got = [x for x in samples if x.get("up") and (x.get("time") or 0) >= t0 - DEGRADED_WINDOW_S]
    sent = sum(x.get("sent") or 0 for x in got)
    if sent > 0:
        return round(sum((x.get("loss") or 0) * (x.get("sent") or 0) for x in got) / sent, 1)
    return round(sum(x.get("loss") or 0 for x in got) / len(got), 1) if got else None


def _wan_state(link, last, loss=None):
    """Trạng thái đường WAN: up / degraded / down / unknown; mất hẳn xét lần đo mới nhất, kém xét loss (mất gói gộp 1 phút) nếu có"""
    if link is not None and link.get("up") is False:
        return "down"
    if last:
        if not last.get("up"):
            return "down"
        if ((last.get("loss") or 0) if loss is None else loss) >= DEGRADED_LOSS:
            return "degraded"
        return "up"
    return "unknown" if link is None or link.get("up") is None else "up"


def _status(live, devs, down_links, wan, alerts, health):
    """(trạng thái, các vấn đề) của một chi nhánh."""
    if not live:
        return "off", []
    issues = []
    router_down = devs["router_down"]
    wans_down = [w for w in wan if w["state"] == "down"]
    if router_down:
        issues.append(f"Router biên {router_down} mất mọi liên kết")
    if wan and len(wans_down) == len(wan):
        issues.append("Mất mọi đường WAN")
    elif wans_down:
        issues.append("Mất đường " + ", ".join(w["label"] for w in wans_down))
    bad = [w for w in wan if w["state"] == "degraded"]
    if bad:
        issues.append("Đường " + ", ".join(w["label"] for w in bad) + " kém (mất gói cao trong 1 phút qua)")
    if devs["down"]:
        issues.append(f"{len(devs['down'])} thiết bị mất")
    if down_links:
        issues.append(f"{len(down_links)} liên kết mất")
    if alerts.get("critical"):
        issues.append(f"{alerts['critical']} cảnh báo mức Cao")
    elif alerts.get("warning"):
        issues.append(f"{alerts['warning']} cảnh báo mức Trung bình")
    if health and health.get("status") in ("warn", "bad"):
        issues.append(f"Sức khỏe {round(health['score'])}/100" if health.get("score") is not None else "Sức khỏe kém")
    if router_down or (wan and len(wans_down) == len(wan)) or (devs["total"] and devs["up"] == 0):
        return "down", issues
    return ("warn" if issues else "up"), issues


def _build(key, st):
    """Mọi số liệu của các chi nhánh trên mạng key -> (đầu ra chung, {mã: chi tiết nội bộ})."""
    from . import health as store_health
    from . import store, wan as wan_store
    run = running_key(st)
    data, live = _graph(key)
    live = live and key == run
    base = {"network_key": key, "network_label": network_label(key) if key else None, "running": bool(live),
            "available": st.get("available", False), "org": org(), "countries": list(COUNTRIES),
            "status_labels": STATUS_LABELS, "kinds": KINDS}
    if not data:
        return {**base, "sites": [], "node_sites": {}, "hub": None,
                "reason": "Chưa đọc được sơ đồ của mạng doanh nghiệp (thư mục topo trống hoặc máy chủ chưa cài Mininet)."}, {}
    nodes, links = data.get("nodes", []), _data_links(data)
    model = sdwan_from_graph(nodes, links)
    if not model:
        return {**base, "sites": [], "node_sites": {}, "hub": None,
                "reason": "Mạng này không có router biên SD-WAN khai báo site nên chưa chia được chi nhánh."}, {}
    smap = assign(nodes, links)
    _maps[key] = (time.time(), {"nodes": smap, "hub": model["hub"], "codes": _ordered(model)})
    prof = profiles(key, model)
    byid = {n["id"]: n for n in nodes}
    has, up = _alive(links) if live else (set(), set())
    alerts = _alert_counts(key) if key else {}
    run_id = st.get("run_id") if live else None
    hsample = store_health.latest(key, run_id) if live else None
    hsites = (hsample or {}).get("sites") or {}
    per = max(1, int(DEGRADED_WINDOW_S // max(1.0, config.SDWAN_INTERVAL)) + 1)
    samples = wan_store.recent(key, run_id, per_link=per) if live and run_id else {}
    intents, _ = store.current_intents(key)
    m = {"nodes": smap, "hub": model["hub"], "codes": _ordered(model)}
    icodes = intent_codes([i for i in intents if i.get("enabled")], m)
    wan_sw = {n["id"]: n["wan"] for n in nodes if n.get("wan")}

    out_sites, inner = [], {}
    for code in _ordered(model):
        p = prof[code]
        mine = [n for n in nodes if smap.get(n["id"]) == code]
        ids = {n["id"] for n in mine}
        dead = [n["id"] for n in mine if live and n["id"] in has and n["id"] not in up]
        kinds = {"routers": 0, "switches": 0, "hosts": 0, "fabric": 0}
        for n in mine:
            if n.get("fabric"):
                kinds["fabric"] += 1
            elif n["type"] == "router":
                kinds["routers"] += 1
            elif n["type"] == "switch":
                kinds["switches"] += 1
            else:
                kinds["hosts"] += 1
        devs = {"total": len(mine), "up": len(mine) - len(dead) if live else None, "down": dead,
                "router_down": p["router"] if p["router"] in dead else None, **kinds}
        site_links = [l for l in links if l["source"] in ids and l["target"] in ids]
        down_links = [f"{l['source']}–{l['target']}" for l in site_links if live and l.get("up") is False]
        wan = []
        for w in p["wans"]:
            link = _wan_link(links, {p["router"], p.get("backup")} - {None}, wan_sw, w)
            got = samples.get((code, w)) or []
            last, loss_1m = (got[0] if got else None), _window_loss(got)
            mbps = max(link.get("rx_mbps") or 0, link.get("tx_mbps") or 0) if link and "rx_mbps" in link else (link or {}).get("mbps")
            wan.append({"wan": w, "label": {"mpls": "MPLS", "internet": "Internet", "lte": "LTE/4G"}.get(w, w),
                        "up": None if not live or link is None else link.get("up") is not False,
                        "capacity": (link or {}).get("capacity"), "mbps": round(mbps, 3) if live and mbps is not None else None,
                        "last": last, "loss_1m": loss_1m if live else None,
                        "state": _wan_state(link if live else None, last, loss_1m) if live else "unknown"})
        al = alerts.get(code) or {"critical": 0, "warning": 0, "info": 0, "open": 0}
        hs = hsites.get(code)
        health = {"score": hs.get("score"), "status": hs.get("status")} if hs else None
        status, issues = _status(live, devs, down_links, wan, al, health)
        n_int = sum(1 for v in icodes.values() if code in v)
        item = {**p, "devices": devs, "links": {"total": len(site_links), "down": down_links}, "wan": wan, "alerts": al,
                "health": health, "intents": n_int, "status": status, "status_label": STATUS_LABELS[status],
                "issues": issues}
        out_sites.append(item)
        inner[code] = {"nodes": mine, "links": site_links, "health": hs, "byid": byid}

    total = {"sites": len(out_sites), "up": sum(1 for s in out_sites if s["status"] == "up"),
             "warn": sum(1 for s in out_sites if s["status"] == "warn"),
             "down": sum(1 for s in out_sites if s["status"] == "down"),
             "devices": sum(s["devices"]["total"] for s in out_sites),
             "devices_up": sum(s["devices"]["up"] or 0 for s in out_sites) if live else None,
             "wan": sum(len(s["wan"]) for s in out_sites),
             "wan_up": sum(1 for s in out_sites for w in s["wan"] if w["state"] in ("up", "degraded")) if live else None,
             "wan_degraded": sum(1 for s in out_sites for w in s["wan"] if w["state"] == "degraded") if live else None,
             "alerts": sum(v["open"] for v in alerts.values()),
             "alerts_shared": (alerts.get(None) or {}).get("open", 0),
             "intents": len(icodes)}
    out = {**base, "hub": model["hub"], "sites": out_sites, "total": total,
           "node_sites": {k: v for k, v in smap.items() if v},
           "health_time": (hsample or {}).get("time"), "measured": bool(samples)}
    return out, inner


def overview(user=None):
    """Dữ liệu trang Chi nhánh / Tổng quan doanh nghiệp."""
    st = agent.status()
    key = primary_key(st)
    out, _ = _build(key, st)
    scope = scope_of(user)
    view = view_scope(user)
    if view is not None:
        out["sites"] = [s for s in out["sites"] if s["code"] in view]
        out["node_sites"] = {k: v for k, v in out["node_sites"].items() if v in view}
    out["scope"] = sorted(scope, key=code_key) if scope is not None else None
    out["view_scope"] = sorted(view, key=code_key) if view is not None else None
    return out


def detail(code, user=None):
    """Một chi nhánh: hồ sơ, trạng thái, thiết bị, liên kết, đường WAN, cảnh báo chưa xử lý, intent liên quan."""
    from . import alerts as alert_store
    from . import store
    from ..intent import TYPE_LABELS, summarize
    st = agent.status()
    key = primary_key(st)
    scope = scope_of(user)
    check_view(user, code)
    out, inner = _build(key, st)
    site = next((s for s in out["sites"] if s["code"] == code), None)
    if not site:
        raise IBNError(404, f"Không có chi nhánh {code}.")
    it = inner[code]
    alive = {n["id"] for n in it["nodes"]} - set(site["devices"]["down"])
    devices = [{"id": n["id"], "label": n.get("label") or n["id"], "type": n["type"], "ip": n.get("ip"),
                "role": n.get("fabric") or ("gateway" if n.get("gateway") else ("router" if n["type"] == "router" else None)),
                "up": (n["id"] in alive) if out["running"] else None}
               for n in sorted(it["nodes"], key=lambda n: (["router", "switch", "host"].index(n["type"])
                                                          if n["type"] in ("router", "switch", "host") else 3,
                                                          code_key(n["id"])))]
    intents, _ = store.current_intents(key)
    m = site_map(key)
    codes = intent_codes(intents, m)
    mine = [{"id": i["id"], "text": i["text"], "type": i["type"], "type_label": TYPE_LABELS.get(i["type"], i["type"]),
             "summary": summarize(i["type"], i["params"]), "enabled": i["enabled"], "sites": codes.get(i["id"], [])}
            for i in intents if code in codes.get(i["id"], [])]
    alerts = alert_store.query(key, status="active", site=code, limit=50) if key else []
    return {**{k: v for k, v in out.items() if k not in ("sites", "node_sites")}, "site": site, "device_list": devices,
            "intent_list": mine, "alert_list": alerts, "health_detail": it["health"],
            "scope": sorted(scope, key=code_key) if scope is not None else None,
            "can_manage": scope is None or code in scope}
