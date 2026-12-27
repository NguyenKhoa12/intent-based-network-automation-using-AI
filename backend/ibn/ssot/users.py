import hashlib
import hmac
import json
import re
import secrets
import time

from . import chats
from .db import assign_uids, db

ROLES = ("super_admin", "network_admin", "operator", "viewer")
ROLE_LABELS = {"super_admin": "Super Admin", "network_admin": "Network Admin", "operator": "Operator", "viewer": "Viewer"}
PERMISSIONS = {
    "network.control": "Chạy lệnh kiểm tra, bật/tắt liên kết, đo sức khỏe và SLA, sao lưu cấu hình ngay",
    "config.write": "Tạo/sửa intent, VLAN, SD-WAN, controller, mẫu cấu hình",
    "config.approve": "Duyệt yêu cầu thay đổi intent, thu hồi và khôi phục chứng thư trước khi triển khai, hẹn giờ triển khai",
    "alert.handle": "Xác nhận, giao người xử lý và đóng cảnh báo",
    "users.manage": "Quản lý người dùng và phân quyền",
    "logs.clear": "Xóa log",
    "settings.system": "Đổi cài đặt hệ thống (AI, thông báo, lịch bảo trì, sao lưu hệ thống)",
}
DEFAULT_MATRIX = {
    "network.control": ["super_admin", "network_admin", "operator"],
    "config.write": ["super_admin", "network_admin"],
    "config.approve": ["super_admin", "network_admin"],
    "alert.handle": ["super_admin", "network_admin", "operator"],
    "users.manage": ["super_admin"],
    "logs.clear": ["super_admin"],
    "settings.system": ["super_admin", "network_admin"],
}
MATRIX_KEY = "role_permissions"
ENTERPRISE_ONLY = ("settings.system", "users.manage", "logs.clear")
SITE_CODE_RE = re.compile(r"^[A-Za-z0-9_\-]{1,16}$")
MAX_SITES = 50
USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,32}$")
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")
MIN_PASSWORD = 8
ITERATIONS = 200_000
TOKEN_PREFIX = "nat_"
RESERVED = {"matrix", "permissions", "directory", "me", "hệ thống", "system"}
WEAK = {"12345", "123456", "12345678", "123456789", "password", "admin", "admin123", "matkhau", "qwerty", "1234567890"}

_DUMMY = (secrets.token_bytes(16), None)


class UserError(ValueError):
    def __init__(self, message, status=400):
        """Lỗi nghiệp vụ tài khoản kèm mã HTTP"""
        super().__init__(message)
        self.status = status


def _hash(password, salt, iterations=ITERATIONS):
    """Băm mật khẩu bằng PBKDF2-SHA256"""
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt, iterations).hex()


def is_weak(password, username=""):
    """Mật khẩu yếu không (ngắn, phổ biến, toàn số, trùng tên đăng nhập)"""
    p = password or ""
    return len(p) < MIN_PASSWORD or p.lower() in WEAK or p.isdigit() or p.lower() == (username or "").lower()


def check_password_policy(password, username=""):
    """Mật khẩu mới: ít nhất 8 ký tự, có cả chữ và số, khác tên đăng nhập, không nằm trong danh sách hay bị dò."""
    p = password or ""
    if len(p) < MIN_PASSWORD:
        raise UserError(f"Mật khẩu cần ít nhất {MIN_PASSWORD} ký tự.")
    if len(p) > 128:
        raise UserError("Mật khẩu dài quá 128 ký tự.")
    if not re.search(r"[A-Za-zÀ-ỹ]", p) or not re.search(r"\d", p):
        raise UserError("Mật khẩu cần có cả chữ và số.")
    if is_weak(p, username):
        raise UserError("Mật khẩu quá dễ đoán (trùng tên đăng nhập hoặc nằm trong danh sách mật khẩu phổ biến).")


def verify_password(row, password):
    """So mật khẩu với bản băm đã lưu (thời gian so không phụ thuộc nội dung)."""
    if row is None:
        _hash(password or "", _DUMMY[0])
        return False
    given = _hash(password or "", bytes.fromhex(row["pw_salt"]), row["pw_iter"])
    return hmac.compare_digest(given, row["pw_hash"])


def _pw_fields(password, username):
    """Các trường mật khẩu để lưu: muối, mã băm, số vòng, cờ mật khẩu yếu"""
    salt = secrets.token_bytes(16)
    return {"pw_salt": salt.hex(), "pw_hash": _hash(password, salt), "pw_iter": ITERATIONS, "pw_changed": time.time(),
            "weak_pw": 1 if is_weak(password, username) else 0}


def matrix():
    """Bảng vai trò -> quyền đang dùng (đã chỉnh trên website, thiếu quyền nào thì lấy mặc định của quyền đó)."""
    with db() as c:
        row = c.execute("SELECT value FROM meta WHERE key = ?", (MATRIX_KEY,)).fetchone()
    saved = {}
    if row:
        try:
            saved = json.loads(row["value"]) or {}
        except ValueError:
            saved = {}
    out = {}
    for k, roles in DEFAULT_MATRIX.items():
        v = saved.get(k)
        out[k] = [r for r in ROLES if r in v] if isinstance(v, list) else list(roles)
        if k == "users.manage" and "super_admin" not in out[k]:
            out[k].insert(0, "super_admin")
    return out


def matrix_customized():
    """Bảng phân quyền đã bị sửa khác mặc định chưa"""
    with db() as c:
        return c.execute("SELECT 1 FROM meta WHERE key = ?", (MATRIX_KEY,)).fetchone() is not None


def is_locked(role, perm):
    """Super Admin luôn giữ quyền quản lý người dùng (bỏ đi thì không còn ai mở lại được trang phân quyền)."""
    return role == "super_admin" and perm == "users.manage"


def require_super(actor, what):
    """Việc chỉ Super Admin làm được, kể cả khi vai trò khác được cấp quyền quản lý người dùng"""
    if (actor or {}).get("role") != "super_admin":
        raise UserError(f"Chỉ Super Admin mới được {what}.", 403)


def set_matrix_cell(role, perm, on):
    """Bật / tắt một quyền của một vai trò trong bảng phân quyền"""
    if role not in ROLES or perm not in PERMISSIONS:
        raise UserError("Vai trò hoặc quyền không hợp lệ.")
    if is_locked(role, perm):
        raise UserError("Super Admin luôn giữ quyền quản lý người dùng.")
    m = matrix()
    roles = [r for r in m[perm] if r != role]
    if on:
        roles.append(role)
    m[perm] = [r for r in ROLES if r in roles]
    with db() as c:
        c.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (MATRIX_KEY, json.dumps(m)))
    return m


def reset_matrix():
    """Khôi phục bảng phân quyền mặc định"""
    with db() as c:
        c.execute("DELETE FROM meta WHERE key = ?", (MATRIX_KEY,))
    return matrix()


def role_perms(role, m=None):
    """Các quyền của vai trò theo bảng phân quyền"""
    m = m or matrix()
    return [k for k in PERMISSIONS if is_locked(role, k) or role in m.get(k, [])]


def site_list(user):
    """Chi nhánh tài khoản được quản lý: None = toàn doanh nghiệp (Super Admin luôn vậy), hoặc danh sách mã."""
    if not user or user.get("role") == "super_admin":
        return None
    v = user.get("sites")
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            v = None
    return list(v) if isinstance(v, list) and v else None


def view_site_list(user):
    """Chi nhánh được XEM thêm ngoài phạm vi quản lý: None = không thêm, "*" = cả doanh nghiệp, hoặc danh sách mã."""
    if site_list(user) is None:
        return None
    v = user.get("view_sites")
    if v == "*":
        return "*"
    if isinstance(v, str):
        try:
            v = json.loads(v)
        except ValueError:
            v = None
    if v == "*":
        return "*"
    return sorted(set(v)) if isinstance(v, list) and v else None


def effective(user, m=None):
    """Quyền thực tế: quyền riêng nếu đã đặt, không thì theo vai trò (Super Admin luôn có users.manage)."""
    custom = user.get("permissions")
    if custom is None:
        perms = role_perms(user["role"], m)
    else:
        perms = [k for k in PERMISSIONS if is_locked(user["role"], k) or k in custom]
    if site_list(user) is not None:
        perms = [k for k in perms if k not in ENTERPRISE_ONLY]
    return perms


def has(user, perm):
    """Tài khoản có quyền này không"""
    return perm in effective(user)


def _row(r, m=None):
    """Dòng bảng users -> dict kèm quyền và phạm vi chi nhánh"""
    if r is None:
        return None
    d = dict(r)
    d["permissions"] = json.loads(d["permissions"]) if d.get("permissions") else None
    d["sites"] = site_list({"role": d.get("role"), "sites": d.get("sites")})
    d["view_sites"] = view_site_list(d)
    return d


def public(u, m=None):
    """Thông tin gửi về trình duyệt (không có mật khẩu)."""
    return {"id": u["username"], "uid": u.get("uid"), "username": u["username"], "fullName": u.get("full_name") or u["username"],
            "email": u.get("email") or "", "role": u["role"], "status": u["status"], "permissions": u.get("permissions"),
            "effective": effective(u, m), "createdAt": (u.get("created_at") or 0) * 1000, "createdBy": u.get("created_by"),
            "lastLogin": (u["last_login"] * 1000) if u.get("last_login") else None,
            "passwordChanged": (u["pw_changed"] * 1000) if u.get("pw_changed") else None, "weakPassword": bool(u.get("weak_pw")),
            "sites": site_list(u), "viewSites": view_site_list(u),
            "avatar": avatar_version(u)}


def find(username):
    """Tài khoản theo tên đăng nhập (không phân biệt hoa thường)"""
    if not isinstance(username, str) or not username.strip():
        return None
    with db() as c:
        return _row(c.execute("SELECT * FROM users WHERE username = ? COLLATE NOCASE", (username.strip(),)).fetchone())


def list_users():
    """Mọi tài khoản"""
    with db() as c:
        return [_row(r) for r in c.execute("SELECT * FROM users ORDER BY created_at, username").fetchall()]


def count():
    """Số tài khoản"""
    with db() as c:
        return c.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]


def _active_super(c, exclude=None):
    """Các Super Admin đang hoạt động (trừ một tài khoản)"""
    rows = c.execute("SELECT username FROM users WHERE role = 'super_admin' AND status = 'active'").fetchall()
    return [r["username"] for r in rows if not exclude or r["username"].lower() != exclude.lower()]


def bootstrap(username, password, reset=False):
    """Bảng người dùng trống -> tạo Super Admin từ biến môi trường."""
    now = time.time()
    with db() as c:
        n = c.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
        if n == 0:
            f = _pw_fields(password, username)
            c.execute("INSERT INTO users(username, full_name, email, role, status, permissions, pw_salt, pw_hash, pw_iter, "
                      "pw_changed, weak_pw, created_at, created_by) VALUES (?, ?, '', 'super_admin', 'active', NULL, ?, ?, ?, ?, "
                      "?, ?, 'hệ thống')", (username, "Quản trị viên", f["pw_salt"], f["pw_hash"], f["pw_iter"],
                                           f["pw_changed"], f["weak_pw"], now))
            assign_uids(c)
            return "created"
        if reset:
            f = _pw_fields(password, username)
            row = c.execute("SELECT username FROM users WHERE username = ? COLLATE NOCASE", (username,)).fetchone()
            if row:
                c.execute("UPDATE users SET pw_salt = ?, pw_hash = ?, pw_iter = ?, pw_changed = ?, weak_pw = ?, status = 'active', "
                          "role = 'super_admin', updated_at = ? WHERE username = ?",
                          (f["pw_salt"], f["pw_hash"], f["pw_iter"], f["pw_changed"], f["weak_pw"], now, row["username"]))
            else:
                c.execute("INSERT INTO users(username, full_name, email, role, status, permissions, pw_salt, pw_hash, pw_iter, "
                          "pw_changed, weak_pw, created_at, created_by) VALUES (?, ?, '', 'super_admin', 'active', NULL, ?, ?, "
                          "?, ?, ?, ?, 'hệ thống')", (username, "Quản trị viên", f["pw_salt"], f["pw_hash"], f["pw_iter"],
                                                    f["pw_changed"], f["weak_pw"], now))
                assign_uids(c)
            return "reset"
    return "exists"


def _clean_profile(full_name, email):
    """Kiểm tra họ tên và email"""
    full_name = (full_name or "").strip()[:80]
    email = (email or "").strip()[:254]
    if email and not EMAIL_RE.match(email):
        raise UserError("Email không hợp lệ.")
    return full_name, email


def _clean_perms(perms):
    """Kiểm tra danh sách quyền riêng"""
    if perms is None:
        return None
    if not isinstance(perms, list) or any(p not in PERMISSIONS for p in perms):
        raise UserError("Danh sách quyền không hợp lệ.")
    return [k for k in PERMISSIONS if k in perms]


def _clean_sites(sites, role):
    """Danh sách chi nhánh của tài khoản -> JSON để lưu (None = toàn doanh nghiệp)."""
    if sites is None or sites == []:
        return None
    if not isinstance(sites, list) or len(sites) > MAX_SITES or any(not isinstance(x, str) or not SITE_CODE_RE.match(x)
                                                                     for x in sites):
        raise UserError("Danh sách chi nhánh không hợp lệ.")
    if role == "super_admin":
        raise UserError("Super Admin luôn quản lý toàn doanh nghiệp, không giới hạn theo chi nhánh được.")
    return json.dumps(sorted(set(sites)))


def _clean_view_sites(view, sites_json):
    """Chi nhánh được xem thêm -> giá trị lưu: None (không thêm / tài khoản toàn doanh nghiệp), "*" hoặc JSON [mã]"""
    if sites_json is None or view is None or view == []:
        return None
    if view == "*":
        return "*"
    if not isinstance(view, list) or len(view) > MAX_SITES or any(not isinstance(x, str) or not SITE_CODE_RE.match(x)
                                                                   for x in view):
        raise UserError("Danh sách chi nhánh được xem không hợp lệ.")
    extra = sorted(set(view) - set(json.loads(sites_json)))
    return json.dumps(extra) if extra else None


def create(actor, username, password, role="viewer", full_name="", email="", permissions=None, sites=None,
           view_sites=None):
    """Tạo tài khoản sau khi kiểm tra tên, vai trò, mật khẩu, phạm vi chi nhánh"""
    username = (username or "").strip()
    if not USERNAME_RE.match(username):
        raise UserError("Tên đăng nhập 3–32 ký tự, chỉ gồm chữ không dấu, số, dấu . _ -")
    if username.lower().startswith(TOKEN_PREFIX) or username.lower() in RESERVED:
        raise UserError(f"Tên đăng nhập không được bắt đầu bằng {TOKEN_PREFIX} hay trùng tên dành riêng ({', '.join(sorted(RESERVED))}).")
    if role not in ROLES:
        raise UserError("Vai trò không hợp lệ.")
    check_password_policy(password, username)
    full_name, email = _clean_profile(full_name, email)
    perms = _clean_perms(permissions)
    site_json = _clean_sites(sites, role)
    view_json = _clean_view_sites(view_sites, site_json)
    f = _pw_fields(password, username)
    with db() as c:
        if c.execute("SELECT 1 FROM users WHERE username = ? COLLATE NOCASE", (username,)).fetchone():
            raise UserError("Tên đăng nhập đã tồn tại.", 409)
        c.execute("INSERT INTO users(username, full_name, email, role, status, permissions, pw_salt, pw_hash, pw_iter, pw_changed, "
                  "weak_pw, created_at, created_by, sites, view_sites) VALUES (?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                  (username, full_name or username, email, role, json.dumps(perms) if perms is not None else None, f["pw_salt"],
                   f["pw_hash"], f["pw_iter"], f["pw_changed"], f["weak_pw"], time.time(), (actor or {}).get("username"),
                   site_json, view_json))
        assign_uids(c)
    return find(username)


def update(actor, username, changes):
    """Sửa họ tên, email, vai trò, trạng thái, quyền riêng (khóa "permissions": None = về theo vai trò)"""
    u = find(username)
    if not u:
        raise UserError(f"Không có tài khoản {username}.", 404)
    me = (actor or {}).get("username", "").lower() == u["username"].lower()
    sets, args = [], []
    if "full_name" in changes or "email" in changes:
        full_name, email = _clean_profile(changes.get("full_name", u.get("full_name")), changes.get("email", u.get("email")))
        sets += ["full_name = ?", "email = ?"]
        args += [full_name or u["username"], email]
    role = changes.get("role", u["role"])
    status = changes.get("status", u["status"])
    if role not in ROLES:
        raise UserError("Vai trò không hợp lệ.")
    if status not in ("active", "locked"):
        raise UserError("Trạng thái không hợp lệ.")
    if me and status != "active":
        raise UserError("Không tự khóa tài khoản của mình được.")
    if me and u["role"] == "super_admin" and role != "super_admin":
        raise UserError("Không tự hạ vai trò Super Admin của mình được (nhờ một Super Admin khác).")
    if "permissions" in changes:
        perms = _clean_perms(changes["permissions"])
        sets.append("permissions = ?")
        args.append(json.dumps(perms) if perms is not None else None)
    if "sites" in changes or role == "super_admin":
        if role == "super_admin" and changes.get("sites"):
            raise UserError("Super Admin luôn quản lý toàn doanh nghiệp, không giới hạn theo chi nhánh được.")
        new_sites = None if role == "super_admin" else changes.get("sites", u.get("sites"))
        if me and new_sites and not u.get("sites"):
            raise UserError("Không tự giới hạn tài khoản của mình theo chi nhánh được (nhờ một Super Admin khác).")
        sets.append("sites = ?")
        args.append(_clean_sites(new_sites, role))
    if "sites" in changes or "view_sites" in changes or role == "super_admin":
        new_sites = None if role == "super_admin" else changes.get("sites", u.get("sites"))
        view = changes.get("view_sites", u.get("view_sites"))
        sets.append("view_sites = ?")
        args.append(_clean_view_sites(view, _clean_sites(new_sites, role) if new_sites else None))
    sets += ["role = ?", "status = ?", "updated_at = ?"]
    args += [role, status, time.time()]
    with db() as c:
        if u["role"] == "super_admin" and u["status"] == "active" and (role != "super_admin" or status != "active") \
                and not _active_super(c, exclude=u["username"]):
            raise UserError("Phải còn ít nhất một Super Admin đang hoạt động.")
        c.execute(f"UPDATE users SET {', '.join(sets)} WHERE username = ?", (*args, u["username"]))
    return find(u["username"])


def set_permissions(usernames, changes):
    """Quyền riêng cho một hoặc nhiều tài khoản — cùng cách tính với giao diện (UserPermissionsModal)"""
    if changes is not None and (not isinstance(changes, dict) or any(k not in PERMISSIONS or not isinstance(v, bool)
                                                                     for k, v in changes.items())):
        raise UserError("Thay đổi quyền không hợp lệ.")
    m = matrix()
    out = []
    for name in usernames:
        u = find(name)
        if not u:
            raise UserError(f"Không có tài khoản {name}.", 404)
        if changes is None:
            perms = None
        else:
            cur = effective(u, m)
            perms = [k for k in PERMISSIONS if is_locked(u["role"], k) or (changes[k] if k in changes else k in cur)]
            if perms == role_perms(u["role"], m):
                perms = None
        with db() as c:
            c.execute("UPDATE users SET permissions = ?, updated_at = ? WHERE username = ?",
                      (json.dumps(perms) if perms is not None else None, time.time(), u["username"]))
        out.append(find(u["username"]))
    return out


def set_password(username, password, check_policy=True):
    """Đặt mật khẩu mới cho tài khoản"""
    u = find(username)
    if not u:
        raise UserError(f"Không có tài khoản {username}.", 404)
    if check_policy:
        check_password_policy(password, u["username"])
    f = _pw_fields(password, u["username"])
    with db() as c:
        c.execute("UPDATE users SET pw_salt = ?, pw_hash = ?, pw_iter = ?, pw_changed = ?, weak_pw = ?, updated_at = ? "
                  "WHERE username = ?", (f["pw_salt"], f["pw_hash"], f["pw_iter"], f["pw_changed"], f["weak_pw"], time.time(),
                                         u["username"]))
    return find(u["username"])


def delete(actor, username):
    """Xóa tài khoản (không tự xóa, phải còn một Super Admin)"""
    u = find(username)
    if not u:
        raise UserError(f"Không có tài khoản {username}.", 404)
    if (actor or {}).get("username", "").lower() == u["username"].lower():
        raise UserError("Không tự xóa tài khoản của mình được.")
    with db() as c:
        if u["role"] == "super_admin" and u["status"] == "active" and not _active_super(c, exclude=u["username"]):
            raise UserError("Phải còn ít nhất một Super Admin đang hoạt động.")
        c.execute("DELETE FROM users WHERE username = ?", (u["username"],))
        c.execute("DELETE FROM user_avatars WHERE username = ?", (u["username"],))
        chats.purge(c, u["uid"])
        c.execute("UPDATE api_tokens SET revoked_at = ? WHERE username = ? AND revoked_at IS NULL", (time.time(), u["username"]))
    return u


def note_login(username):
    """Ghi thời điểm đăng nhập cuối"""
    with db() as c:
        c.execute("UPDATE users SET last_login = ? WHERE username = ?", (time.time(), username))


def directory():
    """Danh bạ ngắn (mọi người đăng nhập xem được): giao cảnh báo cho ai, ai duyệt."""
    return [{"username": u["username"], "fullName": u.get("full_name") or u["username"], "role": u["role"]}
            for u in list_users() if u["status"] == "active"]


AVATAR_MAX = 2 * 1024 * 1024
_AVATAR_MAGIC = ((b"GIF87a", "image/gif"), (b"GIF89a", "image/gif"), (b"\x89PNG\r\n\x1a\n", "image/png"),
                 (b"\xff\xd8\xff", "image/jpeg"))


def avatar_version(u):
    """Phiên bản ảnh đại diện (ms lúc đổi ảnh), None nếu tài khoản chưa có ảnh."""
    return int(u["avatar_at"] * 1000) if u.get("avatar_at") else None


def avatar_mime(data):
    """Loại ảnh theo các byte đầu file (GIF, PNG, JPEG, WebP); loại khác như SVG trả về None."""
    for magic, mime in _AVATAR_MAGIC:
        if data.startswith(magic):
            return mime
    if len(data) > 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def set_avatar(username, data):
    """Lưu ảnh đại diện (thay ảnh cũ), trả về tài khoản sau khi đổi."""
    if not data:
        raise UserError("Chưa chọn ảnh.")
    if len(data) > AVATAR_MAX:
        raise UserError("Ảnh đại diện tối đa 2 MB.", 413)
    mime = avatar_mime(data)
    if mime is None:
        raise UserError("Chỉ nhận ảnh GIF, PNG, JPG hoặc WebP.", 415)
    u = find(username)
    if not u:
        raise UserError(f"Không có tài khoản {username}.", 404)
    now = time.time()
    with db() as c:
        c.execute("INSERT OR REPLACE INTO user_avatars(username, mime, data, updated_at) VALUES (?, ?, ?, ?)",
                  (u["username"], mime, bytes(data), now))
        c.execute("UPDATE users SET avatar_at = ? WHERE username = ?", (now, u["username"]))
    return find(u["username"])


def get_avatar(username):
    """Ảnh đại diện {mime, data, updated_at} của tài khoản, None nếu chưa có."""
    with db() as c:
        r = c.execute("SELECT mime, data, updated_at FROM user_avatars WHERE username = ?", (username,)).fetchone()
    return dict(r) if r else None


def clear_avatar(username):
    """Xóa ảnh đại diện, trả về True nếu tài khoản đang có ảnh."""
    with db() as c:
        n = c.execute("DELETE FROM user_avatars WHERE username = ?", (username,)).rowcount
        c.execute("UPDATE users SET avatar_at = NULL WHERE username = ?", (username,))
    return n > 0


def avatar_versions():
    """Tài khoản có ảnh đại diện -> phiên bản ảnh, để giao diện chỉ tải ảnh của người có ảnh."""
    with db() as c:
        rows = c.execute("SELECT username, avatar_at FROM users WHERE avatar_at IS NOT NULL").fetchall()
    return {r["username"]: int(r["avatar_at"] * 1000) for r in rows}


def _token_hash(token):
    """SHA-256 của API token"""
    return hashlib.sha256(token.encode()).hexdigest()


def create_token(username, name, days=None, read_only=False):
    """Token mới -> (chuỗi bí mật, bản ghi)."""
    name = (name or "").strip()[:60]
    if not name:
        raise UserError("Đặt tên cho token (vd. tên hệ thống sẽ dùng nó).")
    if days is not None and (not isinstance(days, int) or isinstance(days, bool) or not 1 <= days <= 3650):
        raise UserError("Hạn dùng phải từ 1 đến 3650 ngày (bỏ trống = không hết hạn).")
    token = TOKEN_PREFIX + secrets.token_urlsafe(32)
    now = time.time()
    with db() as c:
        n = c.execute("SELECT COUNT(*) AS n FROM api_tokens WHERE username = ? AND revoked_at IS NULL", (username,)).fetchone()["n"]
        if n >= 20:
            raise UserError("Mỗi tài khoản tối đa 20 token còn hiệu lực — thu hồi bớt token cũ.")
        tid = c.execute("INSERT INTO api_tokens(name, username, prefix, token_hash, read_only, created_at, expires_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (name, username, token[:10], _token_hash(token), 1 if read_only else 0, now,
                         now + days * 86400 if days else None)).lastrowid
    return token, token_row(tid)


def token_row(tid):
    """Một API token theo id"""
    with db() as c:
        r = c.execute("SELECT * FROM api_tokens WHERE id = ?", (tid,)).fetchone()
    return _token_public(dict(r)) if r else None


def _token_public(r):
    """API token để hiển thị (không có mã bí mật), kèm trạng thái"""
    now = time.time()
    state = "revoked" if r["revoked_at"] else ("expired" if r["expires_at"] and r["expires_at"] < now else "active")
    return {"id": r["id"], "name": r["name"], "username": r["username"], "prefix": r["prefix"], "readOnly": bool(r["read_only"]),
            "createdAt": r["created_at"] * 1000, "expiresAt": r["expires_at"] * 1000 if r["expires_at"] else None,
            "lastUsed": r["last_used"] * 1000 if r["last_used"] else None, "lastIp": r["last_ip"], "state": state}


def list_tokens(username=None):
    """Danh sách API token (của một tài khoản hoặc tất cả)"""
    sql, args = "SELECT * FROM api_tokens", []
    if username:
        sql += " WHERE username = ?"
        args.append(username)
    with db() as c:
        return [_token_public(dict(r)) for r in c.execute(sql + " ORDER BY id DESC LIMIT 200", args).fetchall()]


def revoke_token(tid, actor_name=None, any_user=False):
    """Thu hồi một API token"""
    with db() as c:
        r = c.execute("SELECT * FROM api_tokens WHERE id = ?", (tid,)).fetchone()
        if not r or (not any_user and r["username"] != actor_name):
            raise UserError("Không có token này.", 404)
        c.execute("UPDATE api_tokens SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL", (time.time(), tid))
    return token_row(tid)


_used = {}


def lookup_token(token, ip=None):
    """Chuỗi token -> bản ghi còn hiệu lực (chưa thu hồi, chưa hết hạn) hoặc None."""
    if not isinstance(token, str) or not token.startswith(TOKEN_PREFIX) or len(token) > 100:
        return None
    with db() as c:
        r = c.execute("SELECT * FROM api_tokens WHERE token_hash = ?", (_token_hash(token),)).fetchone()
        if not r or r["revoked_at"] or (r["expires_at"] and r["expires_at"] < time.time()):
            return None
        now = time.time()
        if now - _used.get(r["id"], 0) > 30:
            _used[r["id"]] = now
            c.execute("UPDATE api_tokens SET last_used = ?, last_ip = ? WHERE id = ?", (now, ip, r["id"]))
    return dict(r)

