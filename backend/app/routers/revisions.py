from fastapi import APIRouter, Depends

from ibn import lifecycle
from ibn.fulfillment.orchestration.orchestrator import translate
from ibn.ssot import store
from ibn.ssot.network_model import check_key

from ..security import get_current_user, require_perm

router = APIRouter(prefix="/api/revisions", tags=["revisions"])


@router.get("", dependencies=[Depends(get_current_user)])
def list_revs(network: str | None = None, limit: int = 300):
    """Danh sách phiên bản cấu hình intent của mạng"""
    return store.revision_list(check_key(network) if network else None, limit)


@router.get("/{rid}", dependencies=[Depends(get_current_user)])
def get_rev(rid: int):
    """Một phiên bản: intent, thay đổi so với bản trước, chính sách đã dịch lưu cùng phiên bản."""
    return store.revision_detail(rid, translate)


@router.post("/{rid}/rollback")
def rollback(rid: int, apply: bool = True, confirmed: bool = False, user: dict = Depends(require_perm("config.write"))):
    """Quay lại một phiên bản cấu hình cũ, có thể áp dụng ngay"""
    return lifecycle.rollback(user, rid, apply, confirmed=confirmed)
