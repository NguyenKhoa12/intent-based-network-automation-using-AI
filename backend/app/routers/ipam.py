from fastapi import APIRouter, Depends

from ibn.nms import ipam

from ..security import get_current_user

logged_in = Depends(get_current_user)
router = APIRouter(prefix="/api/ipam", tags=["ipam"])


@router.get("", dependencies=[logged_in])
def ipam_view(network: str, fresh: bool = False):
    """Tổng quan IPAM: dải địa chỉ, mức dùng, địa chỉ trùng"""
    return ipam.view(network, fresh)


@router.get("/endpoints", dependencies=[logged_in])
def ipam_endpoints(network: str, fresh: bool = False):
    """Danh sách thiết bị đầu cuối (IP, MAC, cổng switch) đọc từ mạng"""
    return ipam.endpoints(network, fresh)
