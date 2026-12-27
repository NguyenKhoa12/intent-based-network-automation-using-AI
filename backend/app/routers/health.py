from fastapi import APIRouter, Depends

from ibn.assurance import health

from ..security import get_current_user, require_perm

router = APIRouter(prefix="/api/health", tags=["health"])


@router.get("", dependencies=[Depends(get_current_user)])
def view(minutes: int = 60):
    """Các tiêu chí (ngưỡng, cách đo), lần đo gần nhất của mạng đang chạy, xu hướng `minutes` phút gần nhất."""
    return health.view(minutes)


@router.get("/summary", dependencies=[Depends(get_current_user)])
def summary():
    """Điểm sức khỏe gần nhất và các tiêu chí đang kém — cho trang Tổng quan."""
    return health.summary()


@router.post("/measure")
def measure(user: dict = Depends(require_perm("network.control"))):
    """Đo và chấm điểm ngay (ping thật các cặp host mẫu), lưu vào lịch sử."""
    return health.measure_now(user)
