from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from ibn.ssot import sites as site_store
from ibn.ssot import users
from ibn.ssot.audit import audit, close_user_sessions

from ..security import as_http, get_current_user, require_perm

router = APIRouter(prefix="/api/users", tags=["users"])
can_manage = Depends(require_perm("users.manage"))


def _payload():
    """Danh sách người dùng, bảng phân quyền và nhãn vai trò"""
    m = users.matrix()
    return {"items": [users.public(u, m) for u in users.list_users()], "matrix": m, "customized": users.matrix_customized(),
            "labels": users.PERMISSIONS, "roles": [{"value": r, "label": users.ROLE_LABELS[r]} for r in users.ROLES]}


@router.get("")
def list_users(user: dict = can_manage):
    """Danh sách người dùng kèm bảng phân quyền"""
    return _payload()


@router.get("/directory", dependencies=[Depends(get_current_user)])
def directory():
    """Danh bạ tài khoản (tên, họ tên) để chọn người xử lý"""
    return {"items": users.directory()}


@router.get("/avatars", dependencies=[Depends(get_current_user)])
def avatar_list():
    """Tài khoản có ảnh đại diện -> phiên bản ảnh (mọi người đăng nhập xem được)."""
    return {"items": users.avatar_versions()}


@router.get("/{username}/avatar", dependencies=[Depends(get_current_user)])
def avatar_image(username: str):
    """Ảnh đại diện của một tài khoản; giao diện tải kèm token rồi hiện qua blob URL."""
    a = users.get_avatar(username)
    if a is None:
        raise HTTPException(404, "Tài khoản này chưa có ảnh đại diện.")
    return Response(a["data"], media_type=a["mime"],
                    headers={"Cache-Control": "private, max-age=86400", "X-Content-Type-Options": "nosniff"})


@router.delete("/{username}/avatar")
def remove_avatar(username: str, user: dict = can_manage):
    """Gỡ ảnh đại diện không phù hợp của một tài khoản (chỉ xóa, không đặt ảnh thay người khác)."""
    u = users.find(username)
    if u is None:
        raise HTTPException(404, f"Không có tài khoản {username}.")
    if not users.clear_avatar(u["username"]):
        raise HTTPException(404, f"{u['username']} chưa có ảnh đại diện.")
    audit(user, "user", "Xóa ảnh đại diện", u["username"])
    return users.public(users.find(u["username"]))


class UserBody(BaseModel):
    username: str
    password: str
    fullName: str = ""
    email: str = ""
    role: str = "viewer"
    sites: list[str] | None = None
    viewSites: list[str] | str | None = None


def _check_codes(codes):
    """Mã chi nhánh phải có trong mạng doanh nghiệp (không đọc được sơ đồ thì chỉ kiểm tra dạng mã ở ssot/users.py)."""
    known = site_store.known_codes()
    bad = [c for c in codes or [] if known and c not in known]
    if bad:
        raise as_http(users.UserError(f"Không có chi nhánh {', '.join(bad)} trong mạng doanh nghiệp (có: {', '.join(known)})."))


def _sites_text(codes):
    """Chuỗi mô tả phạm vi chi nhánh của tài khoản"""
    return ", ".join(codes) if codes else "toàn doanh nghiệp"


def _view_arg(v):
    """viewSites gửi lên -> giá trị cho ssot/users ("*", [mã] đã kiểm tra, hoặc None)."""
    if v is None or v == [] or v == "":
        return None
    if v == "*":
        return "*"
    if isinstance(v, str):
        raise as_http(users.UserError('viewSites phải là danh sách mã chi nhánh hoặc "*".'))
    _check_codes(v)
    return v


def _view_text(u):
    """Chuỗi mô tả các chi nhánh tài khoản được xem thêm"""
    v = u.get("view_sites")
    return "cả doanh nghiệp" if v == "*" else (", ".join(v) if v else "không")


@router.post("")
def create_user(body: UserBody, user: dict = can_manage):
    """Tạo người dùng mới, ghi nhật ký"""
    _check_codes(body.sites)
    try:
        if body.role == "super_admin":
            users.require_super(user, "tạo tài khoản Super Admin")
        u = users.create(user, body.username, body.password, body.role, body.fullName, body.email, sites=body.sites or None,
                         view_sites=_view_arg(body.viewSites))
    except users.UserError as e:
        raise as_http(e)
    extra = f", xem thêm: {_view_text(u)}" if u.get("view_sites") else ""
    audit(user, "user", "Tạo người dùng", f"{u['username']} ({users.ROLE_LABELS[u['role']]}, {_sites_text(u.get('sites'))}{extra})")
    return users.public(u)


class UpdateBody(BaseModel):
    fullName: str | None = None
    email: str | None = None
    role: str | None = None
    status: str | None = None
    sites: list[str] | None = None
    viewSites: list[str] | str | None = None


@router.put("/permissions")
def set_permissions(body: dict, user: dict = can_manage):
    """{usernames: [...], changes: {quyền: true|false} | null} — cùng cách tính với hộp Phân quyền trên website."""
    names = body.get("usernames")
    if not isinstance(names, list) or not names or len(names) > 200:
        raise as_http(users.UserError("Chọn ít nhất một tài khoản."))
    try:
        targets = [users.find(str(n)) for n in names]
        changes = body.get("changes")
        if any(t and t["role"] == "super_admin" for t in targets) or (isinstance(changes, dict) and changes.get("users.manage")):
            users.require_super(user, "đặt quyền riêng cho Super Admin hay cấp quyền quản lý người dùng")
        out = users.set_permissions([str(n) for n in names], body.get("changes"))
    except users.UserError as e:
        raise as_http(e)
    audit(user, "user", "Đặt quyền riêng" if body.get("changes") is not None else "Bỏ quyền riêng (theo vai trò)",
          ", ".join(u["username"] for u in out))
    return _payload()


@router.put("/matrix")
def set_matrix(body: dict, user: dict = can_manage):
    """{role, permission, on}: cấp / thu một quyền của cả vai trò (backend áp dụng ngay cho mọi thao tác)."""
    try:
        users.require_super(user, "đổi bảng phân quyền")
        users.set_matrix_cell(body.get("role"), body.get("permission"), bool(body.get("on")))
    except users.UserError as e:
        raise as_http(e)
    audit(user, "user", "Cấp quyền cho vai trò" if body.get("on") else "Thu quyền của vai trò",
          f"{users.ROLE_LABELS.get(body.get('role'), body.get('role'))}: {users.PERMISSIONS.get(body.get('permission'))}")
    return _payload()


@router.delete("/matrix")
def reset_matrix(user: dict = can_manage):
    """Khôi phục bảng phân quyền mặc định"""
    try:
        users.require_super(user, "đổi bảng phân quyền")
    except users.UserError as e:
        raise as_http(e)
    users.reset_matrix()
    audit(user, "user", "Khôi phục bảng phân quyền mặc định")
    return _payload()


@router.put("/{username}")
def update_user(username: str, body: UpdateBody, user: dict = can_manage):
    """Sửa thông tin, vai trò, trạng thái, phạm vi chi nhánh của người dùng"""
    changes = {k: v for k, v in (("full_name", body.fullName), ("email", body.email), ("role", body.role),
                                 ("status", body.status)) if v is not None}
    if body.sites is not None:
        _check_codes(body.sites)
        changes["sites"] = body.sites or None
    if body.viewSites is not None:
        changes["view_sites"] = _view_arg(body.viewSites)
    before = users.find(username)
    try:
        if (before and before["role"] == "super_admin") or changes.get("role") == "super_admin":
            users.require_super(user, "sửa tài khoản Super Admin hay cấp vai trò Super Admin")
        u = users.update(user, username, changes)
    except users.UserError as e:
        raise as_http(e)
    what = []
    if before and before["role"] != u["role"]:
        what.append(f"vai trò {users.ROLE_LABELS[before['role']]} → {users.ROLE_LABELS[u['role']]}")
    if before and before["status"] != u["status"]:
        what.append("khóa tài khoản" if u["status"] == "locked" else "mở khóa")
        if u["status"] == "locked":
            n = close_user_sessions(u["username"], "Tài khoản bị khóa")
            if n:
                what.append(f"đóng {n} phiên")
    if before and (before.get("full_name") != u.get("full_name") or (before.get("email") or "") != (u.get("email") or "")):
        what.append("thông tin cá nhân")
    if before and before.get("sites") != u.get("sites"):
        what.append(f"chi nhánh {_sites_text(before.get('sites'))} → {_sites_text(u.get('sites'))}")
    if before and before.get("view_sites") != u.get("view_sites"):
        what.append(f"quyền xem thêm {_view_text(before)} → {_view_text(u)}")
    action = "Khóa tài khoản" if "khóa tài khoản" in what else ("Mở khóa tài khoản" if "mở khóa" in what else "Sửa người dùng")
    audit(user, "user", action, f"{u['username']}: {', '.join(what) or 'không đổi'}")
    return users.public(u)


class ResetBody(BaseModel):
    password: str


@router.post("/{username}/password")
def reset_password(username: str, body: ResetBody, user: dict = can_manage):
    """Đặt lại mật khẩu người dùng và đóng các phiên đang mở của họ"""
    try:
        target = users.find(username)
        if target and target["role"] == "super_admin":
            users.require_super(user, "đặt lại mật khẩu của Super Admin")
        u = users.set_password(username, body.password)
    except users.UserError as e:
        raise as_http(e)
    keep = user.get("sid") if u["username"].lower() == user["username"].lower() else None
    n = close_user_sessions(u["username"], "Mật khẩu được đặt lại", keep_sid=keep)
    audit(user, "user", "Đặt lại mật khẩu", f"{u['username']}" + (f", đóng {n} phiên" if n else ""))
    return users.public(u)


@router.delete("/{username}")
def delete_user(username: str, user: dict = can_manage):
    """Xóa người dùng và đóng các phiên đang mở của họ"""
    try:
        target = users.find(username)
        if target and target["role"] == "super_admin":
            users.require_super(user, "xóa tài khoản Super Admin")
        u = users.delete(user, username)
    except users.UserError as e:
        raise as_http(e)
    n = close_user_sessions(u["username"], "Tài khoản bị xóa")
    audit(user, "user", "Xóa người dùng", f"{u['username']} ({users.ROLE_LABELS.get(u['role'], u['role'])})"
                                          + (f", đóng {n} phiên" if n else ""))
    return {"ok": True}
