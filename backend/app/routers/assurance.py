from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ibn.assurance import actions, compliance, reporting
from ibn.ssot import runtime, sites
from ibn.ssot.network_model import check_key

from ..security import get_current_user, require_perm, require_super

router = APIRouter(prefix="/api/assurance", tags=["assurance"])


@router.get("/reach")
def reach(network: str, a: str, b: str, user: dict = Depends(get_current_user)):
    """Hai máy có liên lạc được không theo cấu hình đang triển khai (tường lửa vùng, VLAN / LAN và intent)"""
    codes = sites.view_scope(user)
    nodes = sites.site_map(check_key(network))["nodes"] if codes is not None else {}
    return compliance.reach_report(network, a, b, None if codes is None else lambda h: nodes.get(h) in codes)


class SettingsBody(BaseModel):
    auto_fix: bool


@router.get("", dependencies=[Depends(get_current_user)])
def summary():
    """Mạng đang chạy: lần đối chiếu gần nhất, số điểm lệch, cảnh báo cần người quản trị (nếu có)."""
    return reporting.assurance_summary()


@router.post("/check")
def check(user: dict = Depends(require_perm("network.control"))):
    """Đối chiếu ngay cấu hình thật trên switch với phiên bản đã triển khai (chỉ phát hiện, không tự sửa)."""
    return compliance.check_now(user)


@router.put("")
def settings(body: SettingsBody, user: dict = Depends(require_super("bật / tắt tự khắc phục của toàn mạng"))):
    """Bật/tắt tự khắc phục của vòng Assurance: ảnh hưởng mọi chi nhánh nên chỉ Super Admin."""
    return actions.set_auto_fix(user, body.auto_fix)


@router.get("/verify-runs", dependencies=[Depends(get_current_user)])
def verify_runs(network: str | None = None, trigger: str | None = None, limit: int = 100):
    """Các lần kiểm chứng (sau triển khai, bấm tay, định kỳ, sau chuyển đường): số phép thử đạt / tổng, thời gian."""
    return {"items": runtime.verify_runs(check_key(network) if network else None, trigger, limit)}
