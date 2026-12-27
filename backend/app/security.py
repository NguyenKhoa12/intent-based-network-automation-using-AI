import time

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from ibn.ssot import users
from ibn.ssot.audit import session_active, touch

from . import config

_bearer = HTTPBearer(auto_error=False)


def create_token(user: dict, sid: str) -> str:
    """Tạo token JWT của một phiên đăng nhập (mang tên tài khoản, vai trò, mã phiên)."""
    now = int(time.time())
    payload = {
        "sub": user["username"],
        "role": user["role"],
        "sid": sid,
        "iat": now,
        "exp": now + config.TOKEN_HOURS * 3600,
    }
    return jwt.encode(payload, config.JWT_SECRET, algorithm="HS256")


def get_current_user(request: Request, cred: HTTPAuthorizationCredentials = Depends(_bearer)) -> dict:
    """Dependency bắt buộc đăng nhập (token phiên hoặc API token), trả về người dùng kèm sid, ip và quyền."""
    unauthorized = HTTPException(401, "Chưa đăng nhập hoặc phiên đã hết hạn.")
    if cred is None:
        raise unauthorized
    ip = request.client.host if request.client else None
    raw = cred.credentials
    if raw.startswith(users.TOKEN_PREFIX):
        tok = users.lookup_token(raw, ip)
        user = users.find(tok["username"]) if tok else None
        if user is None or user["status"] != "active":
            raise HTTPException(401, "API token không hợp lệ, đã hết hạn hoặc đã bị thu hồi.")
        if tok["read_only"] and request.method not in ("GET", "HEAD", "OPTIONS"):
            raise HTTPException(403, "API token này chỉ được đọc (GET).")
        return {**user, "sid": None, "ip": ip, "token": tok["id"], "token_name": tok["name"]}
    try:
        payload = jwt.decode(raw, config.JWT_SECRET, algorithms=["HS256"])
    except jwt.InvalidTokenError:
        raise unauthorized
    user = users.find(payload.get("sub", ""))
    sid = payload.get("sid")
    if user is None or user["status"] != "active" or not sid or not session_active(sid):
        raise unauthorized
    touch(sid)
    return {**user, "sid": sid, "ip": ip}


def require_perm(*perms: str):
    """Dependency chỉ cho tài khoản có một trong các quyền (theo bảng vai trò và quyền riêng)."""
    unknown = [p for p in perms if p not in users.PERMISSIONS]
    if unknown:
        raise ValueError(f"Quyền không tồn tại: {unknown}")

    def checker(user: dict = Depends(get_current_user)) -> dict:
        """Kiểm tra tài khoản có ít nhất một quyền yêu cầu, không có -> HTTP 403"""
        mine = users.effective(user)
        if not any(p in mine for p in perms):
            raise HTTPException(403, "Bạn không có quyền thực hiện chức năng này "
                                     f"({'; '.join(users.PERMISSIONS[p] for p in perms)}).")
        return user

    return checker


def require_super(what: str):
    """Dependency chỉ cho Super Admin; quyền này không cấp cho vai trò khác qua bảng phân quyền."""
    def checker(user: dict = Depends(get_current_user)) -> dict:
        """Tài khoản không phải Super Admin -> HTTP 403"""
        try:
            users.require_super(user, what)
        except users.UserError as e:
            raise as_http(e)
        return user

    return checker


def as_http(e: users.UserError):
    """Đổi lỗi nghiệp vụ người dùng thành HTTPException."""
    return HTTPException(e.status, str(e))
