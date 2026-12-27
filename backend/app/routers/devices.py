from fastapi import APIRouter, Depends

from ibn.nms import bandwidth, device_view, discovery, netflow, telemetry
from ibn.ssot import sites
from ibn.ssot.network_model import check_key

from ..security import get_current_user

logged_in = Depends(get_current_user)
router = APIRouter(prefix="/api/devices", tags=["devices"])


@router.get("/view")
def device_screen(network: str, device: str, fresh: bool = False, user: dict = logged_in):
    """Màn hình chi tiết một thiết bị (cổng, bảng định tuyến, ARP, flow...), chỉ thiết bị thuộc chi nhánh được xem"""
    key = check_key(network)
    sites.check_device_view(user, key, device)
    return device_view.view(key, device, fresh)


@router.get("/unregistered")
def unregistered_devices(network: str, fresh: bool = False, user: dict = logged_in):
    """Danh sách thiết bị chưa khai báo phát hiện trên mạng"""
    return discovery.view(network, fresh, user)


@router.get("/netflow", dependencies=[logged_in])
def netflow_flows(network: str, limit: int = 100, fresh: bool = False):
    """Giám sát › Luồng lưu lượng: luồng NetFlow của mạng đang chạy (chỉ đọc)"""
    return netflow.view(network, max(1, min(5000, limit)), fresh)


@router.get("/switch-stats")
def switch_stats(network: str, fresh: bool = False, user: dict = logged_in):
    """Hạ tầng › Thiết bị: số flow, byte nhận / gửi, cổng đang lên của từng switch đang chạy"""
    return telemetry.switch_stats(network, user, fresh)


@router.get("/bandwidth")
def bandwidth_overview(network: str, minutes: int = 60, user: dict = logged_in):
    """Giám sát › Băng thông: trung bình, cao nhất của từng máy và từng liên kết trong khoảng thời gian"""
    return bandwidth.overview(network, user, minutes)


@router.get("/bandwidth/host")
def bandwidth_host(network: str, host: str, minutes: int = 60, user: dict = logged_in):
    """Giám sát › Băng thông: tốc độ gửi / nhận của một máy theo thời gian"""
    return bandwidth.host(network, user, host, minutes)


@router.get("/bandwidth/queues")
def bandwidth_queues(network: str, user: dict = logged_in):
    """Giám sát › Băng thông: hàng đợi ưu tiên trên cổng đường lên của switch"""
    return bandwidth.queues(network, user)


@router.get("/telemetry", dependencies=[logged_in])
def telemetry_summary(network: str):
    """Số bản ghi telemetry đã thu của mạng và nguồn nào đang thu"""
    return telemetry.summary(network)
