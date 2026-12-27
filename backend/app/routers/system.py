import json
import os
import sqlite3
import tempfile
import time

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ibn import config as ibn_config
from ibn import default_config, lifecycle
from ibn.nms import alert_rules
from ibn.ssot import store
from ibn.ssot.audit import audit
from ibn.ssot.network_model import network_label

from ..downloads import attachment
from ..security import require_perm, require_super

router = APIRouter(prefix="/api/system", tags=["system"])


class DefaultBody(BaseModel):
    current: int | None = None


@router.get("/backup")
def db_backup(user: dict = Depends(require_perm("users.manage"))):
    """Bản sao nhất quán của CSDL (SQLite online backup API — đọc được cả khi backend đang ghi)."""
    fd, tmp = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    try:
        src = sqlite3.connect(ibn_config.DB_PATH, timeout=10)
        dst = sqlite3.connect(tmp)
        with dst:
            src.backup(dst)
        dst.close()
        src.close()
        with open(tmp, "rb") as f:
            data = f.read()
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    audit(user, "system", "Tải bản sao CSDL", f"{len(data) // 1024} KB")
    return attachment(data, f"netadmin-{time.strftime('%Y%m%d-%H%M')}.db", "application/octet-stream")


@router.get("/export")
def export_config(user: dict = Depends(require_perm("config.write", "settings.system"))):
    """Cấu hình intent hiện tại của mọi mạng + ngưỡng cảnh báo (JSON, không có mật khẩu / khóa bí mật)."""
    nets = {}
    for key, rid in store.current_ids().items():
        if key == "legacy":
            continue
        intents, _ = store.current_intents(key)
        nets[key] = {"label": network_label(key), "revision": rid, "intents": intents}
    doc = {"format": "netadmin-ibn-export", "version": 1, "exported_at": time.time(), "exported_by": user["username"],
           "networks": nets, "alert_rules": alert_rules.settings()}
    audit(user, "system", "Xuất cấu hình", f"{len(nets)} mạng, {sum(len(n['intents']) for n in nets.values())} intent")
    name = f"cau-hinh-intent-{time.strftime('%Y%m%d-%H%M')}.json"
    return attachment(json.dumps(doc, ensure_ascii=False, indent=2).encode(), name, "application/json")


@router.post("/import")
def import_config(body: dict, user: dict = Depends(require_perm("config.write"))):
    """Nhập file xuất: kiểm tra và hỏi xác nhận, rồi mỗi mạng có trong file là một lần khôi phục cấu hình intent"""
    results = lifecycle.import_export(user, body.get("data"), body.get("networks"), bool(body.get("apply", False)), body.get("confirmed") is True)
    audit(user, "system", "Nhập cấu hình", "; ".join(f"{r['network']}: {'đạt' if r['ok'] else r['error']}" for r in results)[:1000],
          result="ok" if all(r["ok"] for r in results) else "error")
    return {"results": results}


@router.get("/default")
def default_preview(user: dict = Depends(require_super("khôi phục cấu hình mặc định"))):
    """Xem trước: mạng đang chạy khác bản mặc định ở đâu (intent, dây ngắt, WAN bị làm xấu, thiết bị thêm sau)"""
    return default_config.preview()


@router.post("/default/restore")
def default_restore(body: DefaultBody, user: dict = Depends(require_super("khôi phục cấu hình mặc định"))):
    """Nối lại dây, xóa mức làm xấu WAN, đưa cấu hình intent về bản mặc định và áp dụng ngay"""
    return default_config.restore(user, body.current)
