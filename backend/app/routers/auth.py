import time
from collections import defaultdict, deque

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from ibn.ssot import users
from ibn.ssot.audit import audit, close_session, close_user_sessions, open_session

from ..security import as_http, create_token, get_current_user


def public_user(user: dict) -> dict:
    """Thông tin gửi về trình duyệt (không gồm mật khẩu) kèm quyền thực tế để giao diện ẩn / hiện nút."""
    p = users.public(user)
    return {"username": p["username"], "fullName": p["fullName"], "email": p["email"], "role": p["role"],
            "permissions": p["effective"], "custom": p["permissions"] is not None, "weakPassword": p["weakPassword"],
            "lastLogin": p["lastLogin"], "sites": p["sites"],
            "viewSites": p["viewSites"], "avatar": p["avatar"]}


_MAX_FAILS = 5
_WINDOW = 60
_fails = defaultdict(deque)


def _check_rate_limit(*keys):
    """Chặn đăng nhập khi một IP hoặc tài khoản sai quá số lần trong cửa sổ thời gian"""
    now = time.time()
    for k in keys:
        q = _fails[k]
        while q and now - q[0] > _WINDOW:
            q.popleft()
        if len(q) >= _MAX_FAILS:
            raise HTTPException(429, "Đăng nhập sai quá nhiều lần. Thử lại sau 1 phút.")


router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginBody(BaseModel):
    username: str
    password: str


@router.post("/login")
def login(body: LoginBody, request: Request):
    """Đăng nhập: kiểm tra mật khẩu, giới hạn số lần sai, mở phiên và trả token"""
    ip = request.client.host if request.client else "unknown"
    name = (body.username or "")[:64]
    _check_rate_limit(ip, f"u:{name.lower()}")

    user = users.find(name)
    ok = users.verify_password(user, body.password)
    if not ok or user is None:
        _fails[ip].append(time.time())
        _fails[f"u:{name.lower()}"].append(time.time())
        audit(None, "auth", "Đăng nhập thất bại", f"Tên đăng nhập: {name}", result="error", username=name or "?", ip=ip)
        raise HTTPException(401, "Tên đăng nhập hoặc mật khẩu không đúng.")
    if user["status"] != "active":
        audit(None, "auth", "Đăng nhập thất bại", f"Tài khoản {user['username']} đang bị khóa", result="error",
              username=user["username"], ip=ip)
        raise HTTPException(403, "Tài khoản đang bị khóa. Liên hệ người quản trị.")

    _fails[ip].clear()
    _fails[f"u:{name.lower()}"].clear()
    sid = open_session(user, ip, request.headers.get("user-agent"))
    users.note_login(user["username"])
    audit({**user, "sid": sid, "ip": ip}, "auth", "Đăng nhập", f"Mở phiên {sid}")
    return {"token": create_token(user, sid), "user": public_user(user)}


@router.post("/logout")
def logout(user: dict = Depends(get_current_user)):
    """Đăng xuất: đóng phiên hiện tại"""
    if user.get("sid"):
        close_session(user["sid"], "Đăng xuất")
        audit(user, "auth", "Đăng xuất", f"Đóng phiên {user['sid']}")
    return {"ok": True}


@router.get("/me")
def me(user: dict = Depends(get_current_user)):
    """Thông tin tài khoản đang đăng nhập"""
    return public_user(user)


class ProfileBody(BaseModel):
    fullName: str | None = None
    email: str | None = None


@router.put("/me")
def update_me(body: ProfileBody, user: dict = Depends(get_current_user)):
    """Tự sửa họ tên, email (nhận thông báo cảnh báo được giao)."""
    try:
        u = users.update(user, user["username"], {"full_name": body.fullName if body.fullName is not None else user.get("full_name"),
                                                  "email": body.email if body.email is not None else user.get("email")})
    except users.UserError as e:
        raise as_http(e)
    audit(user, "user", "Sửa thông tin cá nhân", f"{u['username']}: {u.get('full_name')}, {u.get('email') or 'không có email'}")
    return public_user(u)


@router.put("/me/avatar")
async def set_my_avatar(request: Request, user: dict = Depends(get_current_user)):
    """Đổi ảnh đại diện: thân yêu cầu là file ảnh (GIF giữ nguyên, ảnh khác giao diện đã cắt vuông và thu nhỏ)."""
    too_big = HTTPException(413, "Ảnh đại diện tối đa 2 MB.")
    size = request.headers.get("content-length", "")
    if size.isdigit() and int(size) > users.AVATAR_MAX:
        raise too_big
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > users.AVATAR_MAX:
            raise too_big
    return await run_in_threadpool(_save_avatar, user, bytes(data))


def _save_avatar(user, data):
    """Ghi ảnh đại diện vào CSDL và nhật ký, trả về tài khoản sau khi đổi."""
    try:
        u = users.set_avatar(user["username"], data)
    except users.UserError as e:
        raise as_http(e)
    kind = users.avatar_mime(data).split("/")[1].upper()
    audit(user, "user", "Đổi ảnh đại diện", f"{u['username']}: {kind}, {max(1, len(data) // 1024)} KB")
    return public_user(u)


@router.delete("/me/avatar")
def delete_my_avatar(user: dict = Depends(get_current_user)):
    """Xóa ảnh đại diện của mình (giao diện quay về chữ cái đầu của họ tên)."""
    if users.clear_avatar(user["username"]):
        audit(user, "user", "Xóa ảnh đại diện", user["username"])
    return public_user(users.find(user["username"]))


class PasswordBody(BaseModel):
    current: str
    next: str


@router.post("/password")
def change_password(body: PasswordBody, request: Request, user: dict = Depends(get_current_user)):
    """Tự đổi mật khẩu: phải đúng mật khẩu hiện tại; các phiên KHÁC của tài khoản bị đóng (phiên này giữ nguyên)."""
    ip = request.client.host if request.client else "unknown"
    _check_rate_limit(ip, f"u:{user['username'].lower()}")
    if user.get("token"):
        raise HTTPException(403, "Không đổi mật khẩu bằng API token.")
    if not users.verify_password(user, body.current):
        _fails[f"u:{user['username'].lower()}"].append(time.time())
        audit(user, "user", "Đổi mật khẩu", "Mật khẩu hiện tại không đúng", result="error")
        raise HTTPException(400, "Mật khẩu hiện tại không đúng.")
    if body.next == body.current:
        raise HTTPException(400, "Mật khẩu mới phải khác mật khẩu hiện tại.")
    try:
        u = users.set_password(user["username"], body.next)
    except users.UserError as e:
        raise as_http(e)
    n = close_user_sessions(user["username"], "Đổi mật khẩu", keep_sid=user.get("sid"))
    audit(user, "user", "Đổi mật khẩu", f"{user['username']} tự đổi mật khẩu" + (f", đóng {n} phiên khác" if n else ""))
    return public_user(u)


@router.get("/permissions")
def permissions(user: dict = Depends(get_current_user)):
    """Bảng phân quyền đang áp dụng (mọi người đăng nhập xem được — trang Người dùng & nhật ký › Vai trò & phân quyền)."""
    return {"matrix": users.matrix(), "customized": users.matrix_customized(), "labels": users.PERMISSIONS,
            "roles": [{"value": r, "label": users.ROLE_LABELS[r]} for r in users.ROLES], "mine": users.effective(user)}


class TokenBody(BaseModel):
    name: str
    days: int | None = None
    readOnly: bool = False


@router.get("/tokens")
def list_tokens(all: bool = False, user: dict = Depends(get_current_user)):
    """Token của mình; người quản lý người dùng xem được token của mọi tài khoản (all=true)."""
    if all and not users.has(user, "users.manage"):
        raise HTTPException(403, "Bạn không có quyền xem token của tài khoản khác.")
    return {"items": users.list_tokens(None if all else user["username"])}


@router.post("/tokens")
def create_api_token(body: TokenBody, user: dict = Depends(get_current_user)):
    """Tạo API token cho tài khoản (không tạo được bằng chính API token)"""
    if user.get("token"):
        raise HTTPException(403, "Không tạo token mới bằng API token.")
    try:
        token, row = users.create_token(user["username"], body.name, body.days, body.readOnly)
    except users.UserError as e:
        raise as_http(e)
    audit(user, "user", "Tạo API token", f"{row['name']} ({row['prefix']}…){' — chỉ đọc' if row['readOnly'] else ''}"
                                          f"{', hết hạn sau ' + str(body.days) + ' ngày' if body.days else ''}")
    return {"token": token, "item": row}


@router.delete("/tokens/{tid}")
def revoke_api_token(tid: int, user: dict = Depends(get_current_user)):
    """Thu hồi một API token"""
    try:
        row = users.revoke_token(tid, user["username"], any_user=users.has(user, "users.manage"))
    except users.UserError as e:
        raise as_http(e)
    audit(user, "user", "Thu hồi API token", f"{row['name']} ({row['prefix']}…) của {row['username']}")
    return row

