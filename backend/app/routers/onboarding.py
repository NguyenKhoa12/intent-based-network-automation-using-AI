from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ibn.nms import onboarding

from ..security import get_current_user, require_perm

logged_in = Depends(get_current_user)
router = APIRouter(prefix="/api/onboarding", tags=["onboarding"])


class PlanBody(BaseModel):
    network: str
    serial: str
    name: str
    parent: str
    label: str | None = None
    vlan: int | None = None


class ApproveBody(BaseModel):
    name: str | None = None
    label: str | None = None
    vlan: int | None = None


class RejectBody(BaseModel):
    note: str | None = None


class PlugBody(BaseModel):
    network: str
    parent: str
    serial: str | None = None
    hosts: int = 2


@router.get("")
def list_devices(network: str, fresh: bool = False, user: dict = logged_in):
    """Danh sách thiết bị tiếp nhận (chờ duyệt, khai báo trước, đang hoạt động...)"""
    return onboarding.view(network, user, fresh)


@router.post("/plan")
def plan(body: PlanBody, user: dict = Depends(require_perm("config.write"))):
    """Khai báo trước thiết bị để tự cấu hình khi cắm đúng chỗ (ZTP)"""
    return onboarding.plan(body.network, body.model_dump(), user)


@router.delete("/{rid}")
def cancel(rid: int, network: str, user: dict = Depends(require_perm("config.write"))):
    """Hủy khai báo trước một thiết bị"""
    return onboarding.cancel(network, rid, user)


@router.post("/{rid}/approve")
def approve(rid: int, network: str, body: ApproveBody, user: dict = Depends(require_perm("config.approve"))):
    """Duyệt thiết bị mới: đặt tên, chọn VLAN cho máy phía sau, nạp cấu hình, ping thử gateway, bỏ cách ly"""
    return onboarding.approve(network, rid, body.model_dump(), user)


@router.post("/{rid}/reject")
def reject(rid: int, network: str, body: RejectBody, user: dict = Depends(require_perm("config.approve"))):
    """Từ chối thiết bị mới: tắt cổng phía switch cha"""
    return onboarding.reject(network, rid, body.model_dump(), user)


@router.post("/simulate")
def simulate(body: PlugBody, user: dict = Depends(require_perm("network.control"))):
    """Hệ thống › Mạng mô phỏng: kỹ thuật viên cắm switch mới vào mạng lab"""
    return onboarding.simulate(body.network, body.model_dump(), user)


@router.post("/{rid}/unplug")
def unplug(rid: int, network: str, user: dict = Depends(require_perm("network.control"))):
    """Hệ thống › Mạng mô phỏng: kỹ thuật viên rút thiết bị ra"""
    return onboarding.unplug(network, rid, user)
