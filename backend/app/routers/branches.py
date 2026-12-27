from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ibn.nms import branches

from ..security import get_current_user, require_perm

logged_in = Depends(get_current_user)
router = APIRouter(prefix="/api/branches", tags=["branches"])


class WanBody(BaseModel):
    bw: float
    delay: float = 0
    jitter: float = 0
    loss: float = 0


class BranchBody(BaseModel):
    network: str
    name: str
    city: str | None = None
    country: str | None = None
    kind: str = "branch"
    address: str | None = None
    lan_model: str
    access: int = 1
    per_access: int
    wans: dict[str, WanBody]
    dhcp: bool = True


class NoteBody(BaseModel):
    note: str | None = None


class RemoveBody(BaseModel):
    confirm: str
    note: str | None = None


def _body(body):
    """Thân yêu cầu -> dict cho ibn/nms/branches.py (số nguyên giữ nguyên kiểu để báo lỗi đúng)."""
    d = body.model_dump()
    d["wans"] = {w: {k: (int(v) if float(v).is_integer() else v) for k, v in p.items()} for w, p in d["wans"].items()}
    return d


@router.get("")
def list_branches(network: str, user: dict = logged_in):
    """Danh sách yêu cầu mở chi nhánh và chi nhánh đã mở"""
    return branches.view(network, user)


@router.post("/preview")
def preview(body: BranchBody, user: dict = Depends(require_perm("config.write"))):
    """Xem trước chi nhánh mới (bố trí thiết bị, địa chỉ) trước khi gửi"""
    return branches.preview(body.network, _body(body), user)


@router.post("")
def create(body: BranchBody, user: dict = Depends(require_perm("config.write"))):
    """Gửi yêu cầu mở chi nhánh mới"""
    return branches.create(body.network, _body(body), user)


@router.post("/{rid}/approve")
def approve(rid: int, network: str, user: dict = Depends(require_perm("config.approve"))):
    """Duyệt yêu cầu mở chi nhánh: dựng chi nhánh trên mạng đang chạy"""
    return branches.approve(network, rid, user)


@router.post("/{rid}/reject")
def reject(rid: int, network: str, body: NoteBody, user: dict = Depends(require_perm("config.approve"))):
    """Từ chối yêu cầu mở chi nhánh"""
    return branches.reject(network, rid, body.model_dump(), user)


@router.delete("/{rid}")
def cancel(rid: int, network: str, user: dict = Depends(require_perm("config.write"))):
    """Hủy yêu cầu mở chi nhánh của mình"""
    return branches.cancel(network, rid, user)


@router.post("/{rid}/remove")
def remove(rid: int, network: str, body: RemoveBody, user: dict = Depends(require_perm("config.approve"))):
    """Đóng chi nhánh đã mở: gỡ thiết bị và tuyến khỏi mạng"""
    return branches.remove(network, rid, body.model_dump(), user)
