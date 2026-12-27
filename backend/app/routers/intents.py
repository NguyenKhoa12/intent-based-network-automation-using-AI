from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ibn import lifecycle
from ibn.assurance import actions, compliance, reporting
from ibn.ssot import sites
from ibn.ssot.network_model import check_key

from ..security import get_current_user, require_perm

router = APIRouter(prefix="/api/intents", tags=["intents"])
can_config = Depends(require_perm("config.write"))
can_control = Depends(require_perm("network.control"))


class TextBody(BaseModel):
    text: str
    network: str
    id: int | None = None
    chosen: bool = False
    parsed: dict | None = None


class CreateBody(BaseModel):
    text: str
    network: str
    apply: bool = True
    confirmed: bool = False
    origin: dict | None = None
    parsed: dict | None = None
    reason: str | None = None


class ChatBody(BaseModel):
    text: str
    network: str
    pending: dict | None = None
    parsed: dict | None = None


class UpdateBody(BaseModel):
    text: str | None = None
    enabled: bool | None = None
    apply: bool = True
    confirmed: bool = False
    origin: dict | None = None
    parsed: dict | None = None
    reason: str | None = None


class ManyBody(BaseModel):
    text: str
    network: str


class VerifyBody(BaseModel):
    ids: list[int] | None = None


class FixChoiceBody(BaseModel):
    network: str
    shown: list[dict]
    chosen: int


class CopyBody(BaseModel):
    source: str
    target: str
    move: bool = False


class FileBody(BaseModel):
    network: str
    content: str
    filename: str = ""


class FileImportBody(BaseModel):
    network: str
    items: list[dict]
    mode: str = "them"
    filename: str = ""
    apply: bool = True
    confirmed: bool = False


def _approval_for(out, user, network):
    """Cờ "phải chờ duyệt" và lời báo "ngoài phạm vi chi nhánh" của bản xem trước theo người đang xem (Super Admin lưu thẳng)"""
    for o in (out, out.get("preview")):
        if isinstance(o, dict) and "approval" in o:
            o["approval"] = bool(o["approval"]) and not lifecycle.bypasses_approval(user)
    lifecycle.mark_scope(user, check_key(network), out if "kind" in out else {"preview": out})
    return out


@router.get("")
def list_intents(network: str | None = None, user: dict = Depends(get_current_user)):
    """Danh sách intent của mạng và trạng thái áp dụng / tuân thủ"""
    out = reporting.state_view(check_key(network) if network else None)
    if isinstance(out.get("approval"), dict):
        out["approval"] = {**out["approval"], "bypass": lifecycle.bypasses_approval(user)}
    return out


@router.post("/preview")
def preview(body: TextBody, user: dict = Depends(get_current_user)):
    """Hiểu thử câu intent và xem kế hoạch, chưa lưu"""
    return _approval_for(lifecycle.preview(body.network, body.text, body.id, body.chosen, lifecycle.client_parsed(body.parsed)), user, body.network)


@router.post("/chat")
def chat(body: ChatBody, user: dict = Depends(get_current_user)):
    """Ô intent kiểu trò chuyện: trả lời không hợp lệ / hỏi lại / sẵn sàng áp dụng / kế hoạch (không lưu)"""
    return _approval_for(lifecycle.chat(body.network, body.text[:2000], body.pending, body.parsed), user, body.network)


@router.post("/decompose", dependencies=[Depends(get_current_user)])
def decompose(body: ManyBody):
    """CD01: câu nghiệp vụ -> kế hoạch nhiều intent kỹ thuật (không lưu); website tạo lần lượt từng bước."""
    return lifecycle.decompose(body.network, body.text)


@router.get("/suggest", dependencies=[Depends(get_current_user)])
def suggest_next(network: str, q: str = ""):
    """DX03: gợi ý intent tiếp theo (q rỗng) hoặc hoàn thành câu đang gõ."""
    return lifecycle.suggest_next(network, q[:300])


@router.get("/rate-hint", dependencies=[Depends(get_current_user)])
def rate_hint(network: str, hosts: str):
    """DX02: mức giới hạn băng thông gợi ý theo p95 thực tế của các host."""
    from ibn.ai import settings as ai
    from ibn.fulfillment.translation import suggest
    names = [h for h in hosts.split(",") if h.strip()][:20]
    if not ai.on("DX02"):
        return {"suggest": None, "why": "DX02 đang tắt"}
    return suggest.rate_hint(check_key(network), [h.strip() for h in names])


@router.post("/fix-choice")
def fix_choice(body: FixChoiceBody, user: dict = can_config):
    """Người dùng bấm một đề xuất cách sửa (BL01): ghi lại để bộ xếp hạng học."""
    return lifecycle.fix_choice(user, body.network, body.shown, body.chosen)


@router.get("/file/sample", dependencies=[Depends(get_current_user)])
def file_sample():
    """File khai báo intent mẫu (YAML)"""
    return lifecycle.file_sample()


@router.get("/file", dependencies=[Depends(get_current_user)])
def file_export(network: str, format: str = "yaml"):
    """Xuất bộ intent hiện tại của mạng thành file khai báo (YAML / JSON), nhập lại được"""
    return lifecycle.file_export(network, format)


@router.post("/file/preview")
def file_preview(body: FileBody, user: dict = can_config):
    """Đọc và kiểm tra file khai báo intent, chưa lưu: kết quả từng mục, số intent thêm / bỏ"""
    return lifecycle.file_preview(user, body.network, body.content, body.filename[:200])


@router.post("/file")
def file_import(body: FileImportBody, user: dict = can_config):
    """Nhập các intent của file (đã xem trước) thành một thay đổi: chờ duyệt nếu bước phê duyệt đang bật"""
    return lifecycle.file_import(user, body.network, body.items, body.mode, body.apply, body.filename, confirmed=body.confirmed)


@router.post("")
def create(body: CreateBody, user: dict = can_config):
    """Tạo intent cho một mạng."""
    return lifecycle.create(user, body.network, body.text, body.apply, confirmed=body.confirmed, origin=body.origin,
                            parsed=lifecycle.client_parsed(body.parsed), reason=body.reason)


@router.put("/{iid}")
def update(iid: int, body: UpdateBody, network: str, user: dict = can_config):
    """Sửa câu / bật tắt một intent, có thể áp dụng ngay"""
    return lifecycle.update(user, network, iid, body.text, body.enabled, body.apply, confirmed=body.confirmed,
                            origin=body.origin, parsed=lifecycle.client_parsed(body.parsed), reason=body.reason)


@router.delete("/{iid}")
def delete(iid: int, network: str, apply: bool = True, confirmed: bool = False, user: dict = can_config):
    """Xóa một intent, có thể áp dụng ngay"""
    return lifecycle.delete(user, network, iid, apply, confirmed=confirmed)


@router.post("/apply")
def apply_now(user: dict = can_config):
    """Áp dụng lại mọi intent lên mạng đang chạy"""
    sites.require_enterprise(user, "áp dụng lại mọi intent lên mạng")
    return actions.reconcile(user)


@router.post("/verify")
def verify_now(body: VerifyBody, user: dict = can_control):
    """Kiểm chứng ngay các intent được chọn (hoặc tất cả) bằng ping"""
    return compliance.verify(user, body.ids)


@router.post("/copy")
def copy_config(body: CopyBody, user: dict = can_config):
    """Sao chép (hoặc chuyển) toàn bộ intent của một mạng sang mạng khác; có xung đột thì không làm gì cả."""
    return lifecycle.copy(user, body.source, body.target, body.move)
