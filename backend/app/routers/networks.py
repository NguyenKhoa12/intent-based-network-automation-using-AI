from fastapi import APIRouter, Body, Depends

from ibn.ssot import layouts, network_model, sites
from ibn.ssot.audit import audit

from ..security import get_current_user, require_perm

router = APIRouter(prefix="/api/networks", tags=["networks"], dependencies=[Depends(get_current_user)])


@router.get("")
def list_networks():
    """Danh sách mạng (file topo) và mạng đang chạy"""
    return network_model.inventory()


@router.get("/{network_id}/topology")
def topology(network_id: str, user: dict = Depends(get_current_user)):
    """Sơ đồ đọc từ file topo; CD03 (bật ở Hệ thống › Chức năng hệ thống): thêm vai trò switch suy ra từ cấu trúc đồ thị"""
    return sites.filter_graph(network_model.topology_ai(network_id), network_id, user)


@router.get("/{network_id}/layout")
def get_layout(network_id: str):
    """Bố cục sơ đồ đã sắp xếp của mạng (layout None = xếp tự động)."""
    return layouts.get(network_model.check_key(network_id))


@router.put("/{network_id}/layout")
def save_layout(network_id: str, body: dict = Body(...), user: dict = Depends(require_perm("config.write"))):
    """Lưu bố cục sơ đồ (vị trí thiết bị, khung, ghi chú) dùng chung cho mọi tài khoản; bố cục rỗng = về xếp tự động."""
    key = network_model.check_key(network_id)
    sites.require_enterprise(user, "sửa bố cục sơ đồ chung")
    out = layouts.save(key, body, user["username"])
    audit(user, "network", "Sửa sơ đồ", f"[{network_model.network_label(key)}] {layouts.summary(out['layout'])}")
    return out
