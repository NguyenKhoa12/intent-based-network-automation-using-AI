from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel

from ibn.ssot import branding, users
from ibn.ssot.audit import audit

from ..security import as_http, get_current_user

router = APIRouter(prefix="/api/branding", tags=["branding"])
IMAGE_HEADERS = {"Cache-Control": "public, max-age=86400", "X-Content-Type-Options": "nosniff",
                 "Content-Security-Policy": "default-src 'none'; sandbox"}


class TextBody(BaseModel):
    title: str = ""
    text: str = ""


def super_admin(user: dict = Depends(get_current_user)) -> dict:
    """Chỉ Super Admin tùy chỉnh được giao diện; quyền này không cấp cho vai trò khác qua bảng phân quyền"""
    try:
        users.require_super(user, "tùy chỉnh giao diện (logo, ảnh bìa, dòng giới thiệu trang đăng nhập)")
    except users.UserError as e:
        raise as_http(e)
    return user


@router.get("")
def current():
    """Logo, ảnh bìa và dòng giới thiệu đang dùng; không cần đăng nhập vì trang đăng nhập cũng hiện"""
    return branding.current()


@router.get("/{kind}")
def image(kind: str):
    """File ảnh logo / ảnh bìa đã tải lên (không cần đăng nhập), đang dùng ảnh mặc định thì 404"""
    try:
        img = branding.get(kind)
    except users.UserError as e:
        raise as_http(e)
    if not img:
        raise HTTPException(404, "Đang dùng ảnh mặc định.")
    return Response(img["data"], media_type=img["mime"], headers=IMAGE_HEADERS)


@router.put("/text")
def save_text(body: TextBody, user: dict = Depends(super_admin)):
    """Đổi dòng giới thiệu trang đăng nhập; để trống thì không hiện"""
    try:
        v = branding.save_text(body.title, body.text)
    except users.UserError as e:
        raise as_http(e)
    audit(user, "system", "Đổi dòng giới thiệu trang đăng nhập", v["title"] or v["text"][:80] or "Để trống")
    return branding.current()


@router.put("/{kind}")
async def upload(kind: str, request: Request, user: dict = Depends(super_admin)):
    """Đổi logo / ảnh bìa: thân yêu cầu là file ảnh (giao diện đã thu nhỏ, GIF giữ nguyên)"""
    try:
        cap = branding.limit(kind)
    except users.UserError as e:
        raise as_http(e)
    too_big = HTTPException(413, f"Ảnh {branding.label(kind)} tối đa {cap // 1048576} MB.")
    size = request.headers.get("content-length", "")
    if size.isdigit() and int(size) > cap:
        raise too_big
    data = bytearray()
    async for chunk in request.stream():
        data.extend(chunk)
        if len(data) > cap:
            raise too_big
    return await run_in_threadpool(_save, kind, user, bytes(data))


def _save(kind, user, data):
    """Ghi ảnh vào CSDL và nhật ký kiểm toán, trả về giao diện đang dùng"""
    try:
        mime = branding.save(kind, data, user["username"])
    except users.UserError as e:
        raise as_http(e)
    audit(user, "system", f"Đổi {branding.label(kind)}", f"{mime.split('/')[1].upper()}, {max(1, len(data) // 1024)} KB")
    return branding.current()


@router.delete("/{kind}")
def reset(kind: str, user: dict = Depends(super_admin)):
    """Dùng lại logo / ảnh bìa mặc định"""
    try:
        removed = branding.reset(kind)
    except users.UserError as e:
        raise as_http(e)
    if removed:
        audit(user, "system", f"Dùng lại {branding.label(kind)} mặc định")
    return branding.current()
