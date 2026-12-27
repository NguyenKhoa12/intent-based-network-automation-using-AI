from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ibn.fulfillment.ingestion import llm
from ibn.fulfillment.ingestion.nlu import evaluate, testset
from ibn.fulfillment.ingestion.understand import understand
from ibn.fulfillment.ingestion.parser import IntentError
from ibn.intent import TYPE_LABELS, summarize
from ibn.ssot import store
from ibn.ssot.audit import audit
from ibn.ssot.network_model import network_topo, running_network

from ..security import get_current_user, require_perm

router = APIRouter(prefix="/api/settings/nlu", tags=["settings"])
can_config = Depends(require_perm("settings.system"))
EXTRA_LABELS = {"lan_add": "Thêm vào LAN", "lan_delete": "Xóa LAN", "remove": "Gỡ bỏ"}


class ProviderBody(BaseModel):
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    clear_key: bool = False


class SettingsBody(BaseModel):
    provider: str | None = None
    timeout: int | None = None
    providers: dict[str, ProviderBody] = {}


class ProbeBody(BaseModel):
    provider: str
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    text: str | None = None


def _cap(s):
    """Viết hoa chữ cái đầu của chuỗi"""
    return s[:1].upper() + s[1:]


def _override(body):
    """Thông số LLM người dùng nhập để thử, thay cho cài đặt đã lưu"""
    return {"base_url": body.base_url, "model": body.model, "api_key": body.api_key}


@router.get("", dependencies=[Depends(get_current_user)])
def get_settings():
    """LLM đang dùng, cấu hình từng nhà cung cấp (khóa API đã che)."""
    return llm.public()


@router.put("")
def put_settings(body: SettingsBody, user: dict = can_config):
    """Lưu cài đặt LLM (nhà cung cấp, model, khóa API), ghi nhật ký phần thay đổi"""
    before = llm.settings()
    try:
        s = llm.save(body.model_dump(exclude_none=True))
    except ValueError as e:
        raise HTTPException(400, str(e))
    name = s["provider"]
    detail = f"LLM: {llm.PROVIDERS[name]['label']} ({s['providers'][name]['model'] or 'chưa chọn model'})"
    changed = [llm.PROVIDERS[k]["label"] for k in s["providers"]
               if s["providers"][k]["api_key"] != before["providers"][k]["api_key"]]
    if changed:
        detail += f"; đổi khóa API: {', '.join(changed)}"
    audit(user, "config", "Đổi bộ hiểu câu intent", detail)
    return llm.public()


@router.post("/models")
def models(body: ProbeBody, _user: dict = can_config):
    """Danh sách model đọc từ API của nhà cung cấp (dùng khóa vừa nhập, chưa nhập thì khóa đã lưu)."""
    try:
        return {"models": llm.list_models(body.provider, _override(body))}
    except llm.LLMError as e:
        raise HTTPException(400, _cap(str(e)))


def _running_context():
    """Ngữ cảnh mạng đang chạy, như lúc phân tích intent thật (None nếu không có mạng chạy hoặc đọc lỗi)."""
    try:
        st, key, why = running_network()
        if why:
            return None
        intents, _ = store.current_intents(key)
        return llm.context_of(intents, network_topo(key, st))
    except Exception:
        return None


@router.post("/test")
def test(body: ProbeBody, _user: dict = can_config):
    """Thử hiểu một câu bằng cấu hình đang nhập (chưa lưu), LLM cục bộ kèm ngữ cảnh mạng đang chạy; không tạo intent, không đổi mạng."""
    text = (body.text or "").strip() or "Chặn h1 truy cập h3"
    if len(text) > 300:
        raise HTTPException(400, "Câu thử quá dài (tối đa 300 ký tự).")
    try:
        ctx = _running_context() if body.provider == "local" else None
        type_, params, info = llm.understand(text, ctx, _override(body), body.provider)
    except llm.LLMError as e:
        return {"ok": False, "error": _cap(str(e))}
    except IntentError as e:
        return {"ok": True, "type": None, "message": str(e)}
    label = TYPE_LABELS.get(type_) or EXTRA_LABELS.get(type_, type_)
    try:
        shown = {**params, "vlan_id": params.get("vlan_id") or "tự chọn"} if type_ == "lan" else params
        summary = summarize(type_, shown) if type_ in TYPE_LABELS else f"{label} {params['name']}"
    except (KeyError, TypeError):
        summary = label
    return {"ok": True, "type": type_, "type_label": label, "params": params, "summary": summary, "ms": info["ms"],
            "model": info["model"]}


class TestItemBody(BaseModel):
    text: str
    type: str | None = None
    params: dict | None = None


class SuggestBody(BaseModel):
    text: str


class EvalBody(BaseModel):
    llm: bool = False


@router.get("/testset", dependencies=[Depends(get_current_user)])
def testset_list():
    """Các câu người viết đã nhập (mới nhất trước), số câu có sẵn và trạng thái lượt đánh giá gần nhất"""
    items = sorted(testset.load(), key=lambda it: -it.get("luc", 0))
    for it in items:
        it["summary"] = _gold_summary(it["type"], it["params"])
    return {"items": items, "base_count": len(evaluate.load()), "file": str(testset.path()), "eval": testset.status()}


@router.post("/testset")
def testset_add(body: TestItemBody, user: dict = can_config):
    """Thêm một câu vào tập kiểm tra bộ hiểu câu"""
    try:
        it = testset.add(body.text, body.type, body.params, user["username"])
    except ValueError as e:
        raise HTTPException(400, str(e))
    audit(user, "config", "Thêm câu kiểm tra bộ hiểu câu", f"\"{it['text']}\" -> {it['type'] or 'từ chối'}")
    return {**it, "summary": _gold_summary(it["type"], it["params"])}


@router.delete("/testset/{item_id}")
def testset_delete(item_id: str, user: dict = can_config):
    """Xóa một câu khỏi tập kiểm tra bộ hiểu câu"""
    try:
        it = testset.remove(item_id)
    except KeyError:
        raise HTTPException(404, "Không có câu này.")
    audit(user, "config", "Xóa câu kiểm tra bộ hiểu câu", f"\"{it['text']}\"")
    return {"ok": True}


@router.post("/testset/suggest")
def testset_suggest(body: SuggestBody, _user: dict = can_config):
    """Đáp án gợi ý cho câu vừa gõ (quy tắc + học máy, không gọi LLM) — chỉ để điền sẵn"""
    text = (body.text or "").strip()
    if not text or len(text) > testset.MAX_TEXT:
        raise HTTPException(400, f"Câu phải có từ 1 đến {testset.MAX_TEXT} ký tự.")
    try:
        type_, params, info = understand(text, "ml")
    except IntentError as e:
        return {"type": None, "params": None, "message": str(e)}
    return {"type": type_, "params": params, "summary": _gold_summary(type_, params), "parser": info["label"]}


@router.post("/testset/eval")
def testset_eval(body: EvalBody, user: dict = can_config):
    """Chạy đánh giá nền trên test_set.jsonl + câu người viết; số đo tách theo nguồn câu."""
    try:
        st = testset.start(body.llm, user["username"])
    except ValueError as e:
        raise HTTPException(400, str(e))
    audit(user, "config", "Đánh giá bộ hiểu câu", f"{st['total']} lượt hiểu câu" + (" (có LLM)" if body.llm else ""))
    return st


@router.get("/testset/eval", dependencies=[Depends(get_current_user)])
def testset_eval_status():
    """Tiến độ / kết quả lần chấm tập kiểm tra bộ hiểu câu gần nhất"""
    return testset.status()


def _gold_summary(type_, params):
    """Một dòng mô tả đáp án (như cột intent ở trang Intent); đáp án lạ không mô tả được thì để trống."""
    if type_ is None:
        return "Phải từ chối (ngoài phạm vi)"
    if type_ in EXTRA_LABELS:
        return f"{EXTRA_LABELS[type_]} {params.get('name', '')}".strip()
    try:
        return summarize(type_, params)
    except (KeyError, TypeError, AttributeError):
        return ""
