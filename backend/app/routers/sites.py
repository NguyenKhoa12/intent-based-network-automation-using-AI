from fastapi import APIRouter, Body, Depends

from ibn.ssot import sites
from ibn.ssot.audit import audit

from ..security import get_current_user, require_perm

router = APIRouter(prefix="/api/sites", tags=["sites"])


@router.get("")
def list_sites(user: dict = Depends(get_current_user)):
    """Danh sách chi nhánh mà tài khoản được xem, kèm trạng thái"""
    return sites.overview(user)


@router.put("/enterprise")
def set_enterprise(body: dict = Body(...), user: dict = Depends(require_perm("settings.system"))):
    """Đổi tên doanh nghiệp"""
    before = sites.org()["name"]
    out = sites.set_org(body.get("name"))
    audit(user, "config", "Sửa hồ sơ doanh nghiệp", f"tên: {before} → {out['name']}")
    return out


@router.get("/{code}")
def site_detail(code: str, user: dict = Depends(get_current_user)):
    """Chi tiết một chi nhánh"""
    return sites.detail(code, user)


@router.put("/{code}")
def update_site(code: str, body: dict = Body(...), user: dict = Depends(require_perm("config.write"))):
    """Sửa hồ sơ chi nhánh (tên, địa chỉ, miền...)"""
    sites.check_sites(user, {code}, f"sửa hồ sơ chi nhánh {code}")
    key = sites.primary_key()
    clean = sites.update_profile(key, code, body)
    audit(user, "config", "Sửa hồ sơ chi nhánh", f"{code}: " + ", ".join(f"{k} = {v or '(mặc định)'}" for k, v in clean.items()))
    return sites.detail(code, user)
