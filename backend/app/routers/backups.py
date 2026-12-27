import time

from fastapi import APIRouter, Depends

from ibn.nms import config_backup
from ibn.ssot import sites
from ibn.ssot.network_model import check_key, network_label

from ..downloads import attachment, safe_name
from ..security import get_current_user, require_perm

logged_in = Depends(get_current_user)
router = APIRouter(prefix="/api/backups", tags=["backups"])


def _visible(user, key):
    """Hàm lọc thiết bị theo chi nhánh tài khoản được xem"""
    codes = sites.view_scope(user)
    return lambda device: sites.device_visible(user, key, device, codes)


def _checked(user, bid):
    """Một bản sao lưu, chỉ khi thiết bị thuộc chi nhánh tài khoản được xem"""
    b = config_backup.get(bid)
    sites.check_device_view(user, b["network"], b["device"])
    return b


@router.get("")
def list_devices(network: str, user: dict = logged_in):
    """Danh sách thiết bị có bản sao lưu cấu hình (chỉ thiết bị thuộc chi nhánh được xem)"""
    out = config_backup.devices(network)
    keep = _visible(user, out["network"])
    return {**out, "items": [d for d in out["items"] if keep(d["device"])]}


@router.get("/versions")
def list_versions(network: str, device: str, limit: int = 100, user: dict = logged_in):
    """Các phiên bản sao lưu cấu hình của một thiết bị"""
    key = check_key(network)
    sites.check_device_view(user, key, device)
    return {"items": config_backup.versions(key, device, limit)}


@router.get("/diff")
def diff(a: int, b: int, context: int = 3, user: dict = logged_in):
    """So sánh hai bản sao lưu cấu hình"""
    _checked(user, a)
    _checked(user, b)
    return config_backup.diff(a, b, min(max(context, 0), 20))


@router.get("/download")
def download_all(network: str, user: dict = logged_in):
    """Tải file zip bản sao lưu mới nhất của mọi thiết bị thuộc chi nhánh được xem"""
    key = check_key(network)
    data = config_backup.zip_latest(key, _visible(user, key))
    return attachment(data, f"cau-hinh-{safe_name(key)}-{time.strftime('%Y%m%d-%H%M')}.zip", "application/zip")


@router.post("/run")
def run_now(user: dict = Depends(require_perm("network.control"))):
    """Sao lưu cấu hình mọi thiết bị ngay"""
    return config_backup.snapshot("manual", user)


@router.get("/{bid}")
def get_backup(bid: int, user: dict = logged_in):
    """Một bản sao lưu cấu hình"""
    return _checked(user, bid)


@router.get("/{bid}/download")
def download_one(bid: int, user: dict = logged_in):
    """Tải một bản sao lưu cấu hình dạng file chữ"""
    b = _checked(user, bid)
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(b["time"]))
    head = f"! {network_label(b['network'])} — {b['device']} — sao lưu lúc {time.strftime('%d/%m/%Y %H:%M:%S', time.localtime(b['time']))} (#{b['id']})\n"
    return attachment((head + b["config"]).encode(), f"{safe_name(b['device'])}-{stamp}.txt", "text/plain; charset=utf-8")
