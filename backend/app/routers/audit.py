from fastapi import APIRouter, Depends

from ibn import errkb, lifecycle
from ibn.ai import settings as ai
from ibn.ssot import audit

from ..security import get_current_user, require_perm

router = APIRouter(prefix="/api/audit", tags=["audit"], dependencies=[Depends(get_current_user)])


@router.get("")
def list_audit(
    category: str | None = None,
    username: str | None = None,
    sid: str | None = None,
    result: str | None = None,
    q: str | None = None,
    before: int | None = None,
    limit: int = 200,
    since: float | None = None,
    until: float | None = None,
):
    """Nhật ký mới nhất trước, lọc được theo khoảng thời gian since–until (giây)."""
    out = audit.query(category, username, sid, result, q, before, limit, since, until)
    if ai.on("BL02"):
        for row in out["items"]:
            if row.get("result") == "error" and row.get("detail"):
                h = errkb.hint(row["detail"], "audit", record=False)
                if h:
                    row["hint"] = h
    return out


@router.get("/sessions")
def list_sessions(limit: int = 100):
    """Phiên đăng nhập: ai, từ đâu, bao lâu, làm bao nhiêu thao tác, đã sửa cấu hình của những mạng nào."""
    return audit.list_sessions(limit)


@router.post("/sessions/{sid}/undo")
def undo_session(sid: str, confirmed: bool = False, user: dict = Depends(require_perm("config.write"))):
    """Hoàn tác một phiên: với MỖI mạng phiên đó đã sửa, đưa cấu hình về phiên bản ngay trước phiên."""
    return lifecycle.undo_session(user, sid, confirmed)
