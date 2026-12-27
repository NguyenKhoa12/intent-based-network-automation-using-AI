from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ibn import conversation

from ..security import get_current_user, require_perm

router = APIRouter(prefix="/api/chats", tags=["chats"])
can_config = Depends(require_perm("config.write"))


class PickBody(BaseModel):
    message: int
    index: int


class SendBody(BaseModel):
    network: str
    session: int | None = None
    text: str = ""
    source: str | None = None
    mode: str | None = None
    choice: PickBody | None = None
    fix: PickBody | None = None
    client_id: str | None = None


class TitleBody(BaseModel):
    title: str


class ApplyBody(BaseModel):
    confirmed: bool = False
    apply: bool = True
    reason: str | None = None


class GoalBody(BaseModel):
    option: int
    confirmed: bool = False
    apply: bool = True
    reason: str | None = None


@router.get("")
def list_chats(network: str, user: dict = Depends(get_current_user)):
    """Các phiên trò chuyện của người đang đăng nhập"""
    return conversation.listing(user, network)


@router.get("/{sid}")
def get_chat(sid: int, user: dict = Depends(get_current_user)):
    """Một phiên trò chuyện và mọi tin nhắn"""
    return conversation.detail(user, sid)


@router.patch("/{sid}")
def rename_chat(sid: int, body: TitleBody, user: dict = Depends(get_current_user)):
    """Đổi tên một phiên trò chuyện của mình"""
    return conversation.rename(user, sid, body.title)


@router.delete("/{sid}")
def delete_chat(sid: int, user: dict = Depends(get_current_user)):
    """Xóa một phiên trò chuyện của mình"""
    return conversation.remove(user, sid)


@router.post("/send")
def send(body: SendBody, user: dict = can_config):
    """Gửi một tin nhắn: lưu ngay, câu trả lời tới sau (hỏi lại bằng GET cho tới khi hết bận)"""
    return conversation.send(user, body.network, body.session, body.text, body.source, body.mode,
                             body.choice.model_dump() if body.choice else None, body.fix.model_dump() if body.fix else None,
                             body.client_id)


@router.post("/{sid}/retry")
def retry(sid: int, user: dict = can_config):
    """Trả lời lại tin nhắn cuối chưa có câu trả lời"""
    return conversation.retry(user, sid)


@router.post("/{sid}/messages/{mid}/apply")
def apply(sid: int, mid: int, body: ApplyBody, user: dict = can_config):
    """Lưu và áp dụng intent của một câu trả lời"""
    return conversation.apply(user, sid, mid, body.confirmed, body.apply, body.reason)


@router.post("/{sid}/messages/{mid}/recheck")
def recheck(sid: int, mid: int, user: dict = can_config):
    """Xem trước lại yêu cầu chưa áp dụng theo mạng hiện tại"""
    return conversation.recheck(user, sid, mid)


@router.post("/{sid}/messages/{mid}/cancel")
def cancel(sid: int, mid: int, user: dict = can_config):
    """Hủy yêu cầu chưa áp dụng"""
    return conversation.cancel(user, sid, mid)


@router.post("/{sid}/messages/{mid}/run")
def run_plan(sid: int, mid: int, body: ApplyBody, user: dict = can_config):
    """Tạo lần lượt các bước của kế hoạch"""
    return conversation.run_plan(user, sid, mid, body.confirmed, body.reason)


@router.post("/{sid}/messages/{mid}/goal")
def run_goal(sid: int, mid: int, body: GoalBody, user: dict = can_config):
    """Lưu và áp dụng phương án được chọn của một câu nêu mục tiêu"""
    return conversation.run_goal(user, sid, mid, body.option, body.confirmed, body.apply, body.reason)
