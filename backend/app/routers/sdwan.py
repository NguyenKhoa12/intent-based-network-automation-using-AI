from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ibn.assurance import sdwan
from ibn.fulfillment.translation import suggest

from ..security import get_current_user, require_perm

router = APIRouter(prefix="/api/sdwan", tags=["sdwan"])


class MeasureBody(BaseModel):
    count: int | None = None


@router.get("", dependencies=[Depends(get_current_user)])
def overview():
    """Tổng quan SD-WAN: site, đường WAN, chất lượng, đường đang dùng"""
    return sdwan.overview()


@router.post("/measure")
def measure(body: MeasureBody, user: dict = Depends(require_perm("network.control"))):
    """Đo SLA mọi đường WAN ngay, lưu số đo, rồi đánh giá chọn đường (có thể chuyển đường nếu cần)."""
    return sdwan.measure(user, body.count)


@router.get("/dia", dependencies=[Depends(get_current_user)])
def dia():
    """Kiểm tra ra Internet trực tiếp (DIA) của mọi site: đường ra và ping thật qua NAT (chỉ đọc)."""
    return sdwan.dia_check()


@router.get("/events", dependencies=[Depends(get_current_user)])
def events(limit: int = 200):
    """Lịch sử chuyển đường SD-WAN"""
    return sdwan.events(min(max(limit, 1), 1000))


@router.get("/sla-hint", dependencies=[Depends(get_current_user)])
def sla_hint(network: str, app: str, preferred: str | None = None, site: str | None = None, fallback: str | None = None,
             peer: str | None = None, balance: str | None = None):
    """Ngưỡng SLA gợi ý theo số đo thật của các đường WAN (DX02) cho biểu mẫu chính sách SD-WAN của một mạng."""
    extra = [w for w in (balance or "").split(",") if w]
    return suggest.sla_hint(network, app, site or None, preferred or None, fallback or None, peer or None, extra)


@router.get("/history", dependencies=[Depends(get_current_user)])
def history(site: str, wan: str, minutes: int = 30):
    """Số đo của một đường: site = tên đường liên kết (chi nhánh "CN2" với trụ sở, "CN2~CN3" giữa hai chi nhánh)."""
    return sdwan.history(site, wan, min(max(minutes, 1), 7 * 24 * 60))
