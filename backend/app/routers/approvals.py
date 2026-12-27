from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ibn import approval

from ..security import get_current_user, require_perm, require_super

router = APIRouter(prefix="/api/approvals", tags=["approvals"])


class RejectBody(BaseModel):
    note: str | None = None


class ReasonBody(BaseModel):
    reason: str | None = None


class SettingsBody(BaseModel):
    required: bool


@router.get("")
def list_requests(network: str | None = None, status: str | None = None, limit: int = 200, user: dict = Depends(get_current_user)):
    """Danh sách yêu cầu thay đổi chờ duyệt / đã xử lý"""
    return approval.list_requests(network, status, limit, user)


@router.get("/{rid}")
def get_request(rid: int, user: dict = Depends(get_current_user)):
    """Chi tiết một yêu cầu thay đổi"""
    return approval.get(rid, user)


@router.put("/{rid}/reason")
def set_reason(rid: int, body: ReasonBody, user: dict = Depends(require_perm("config.write"))):
    """Người gửi ghi hoặc sửa lý do trình bày, khi yêu cầu còn chờ duyệt"""
    return approval.set_reason(user, rid, body.reason)


@router.post("/{rid}/approve")
def approve(rid: int, user: dict = Depends(require_perm("config.approve"))):
    """Duyệt: kiểm tra lại, lưu thành phiên bản, triển khai và kiểm chứng nếu mạng đang chạy."""
    return approval.approve(user, rid)


@router.post("/{rid}/reject")
def reject(rid: int, body: RejectBody, user: dict = Depends(require_perm("config.write", "config.approve", "network.control"))):
    """Từ chối (người có quyền cấu hình) hoặc rút lại (người gửi)."""
    return approval.reject(user, rid, body.note)


class ScheduleBody(BaseModel):
    at: float | None = None


@router.post("/{rid}/schedule")
def schedule(rid: int, body: ScheduleBody, user: dict = Depends(require_perm("config.approve"))):
    """Hẹn giờ duyệt + triển khai (change window): tới giờ hệ thống duyệt thay người hẹn, kiểm tra lại như duyệt tay."""
    return approval.schedule(user, rid, body.at)


@router.put("")
def settings(body: SettingsBody, user: dict = Depends(require_super("bật / tắt bước phê duyệt"))):
    """Bật / tắt bước phê duyệt thay đổi intent (chỉ Super Admin)"""
    return approval.set_required(user, body.required)
