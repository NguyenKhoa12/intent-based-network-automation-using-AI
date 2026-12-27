import json
import re
import time

from .db import db
from .users import UserError, avatar_mime

KINDS = {"logo": ("biểu tượng cạnh tên hệ thống", 1024 * 1024), "cover": ("ảnh bìa trang đăng nhập", 5 * 1024 * 1024)}
TEXT_KEY = "login_text"
TITLE_MAX, TEXT_MAX = 80, 300


def check_kind(kind):
    """Loại ảnh hợp lệ: logo hoặc cover, khác thì 404"""
    if kind not in KINDS:
        raise UserError("Chỉ đổi được biểu tượng (logo) hoặc ảnh bìa trang đăng nhập (cover).", 404)
    return kind


def label(kind):
    """Tên tiếng Việt của một loại ảnh"""
    return KINDS[check_kind(kind)][0]


def limit(kind):
    """Dung lượng tối đa (byte) của một loại ảnh"""
    return KINDS[check_kind(kind)][1]


def versions():
    """Phiên bản ảnh đang dùng {logo, cover}: mili giây lúc đổi, None khi dùng ảnh mặc định"""
    with db() as c:
        rows = c.execute("SELECT kind, updated_at FROM branding").fetchall()
    out = dict.fromkeys(KINDS)
    for r in rows:
        if r["kind"] in out:
            out[r["kind"]] = int(r["updated_at"] * 1000)
    return out


def text():
    """Dòng giới thiệu trang đăng nhập {title, text}, chuỗi rỗng khi chưa đặt"""
    with db() as c:
        r = c.execute("SELECT value FROM meta WHERE key = ?", (TEXT_KEY,)).fetchone()
    try:
        v = json.loads(r["value"]) if r else {}
    except ValueError:
        v = {}
    v = v if isinstance(v, dict) else {}
    return {"title": str(v.get("title") or ""), "text": str(v.get("text") or "")}


def save_text(title, body):
    """Lưu dòng giới thiệu trang đăng nhập; để trống cả hai thì trang đăng nhập không hiện dòng nào"""
    title = re.sub(r"\s+", " ", title or "").strip()
    body = re.sub(r"[^\S\n]+", " ", (body or "").replace("\r\n", "\n").replace("\r", "\n")).strip()
    body = re.sub(r" ?\n ?", "\n", re.sub(r"\n{3,}", "\n\n", body))
    if len(title) > TITLE_MAX:
        raise UserError(f"Tiêu đề tối đa {TITLE_MAX} ký tự.")
    if len(body) > TEXT_MAX:
        raise UserError(f"Mô tả tối đa {TEXT_MAX} ký tự.")
    with db() as c:
        if title or body:
            c.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                      (TEXT_KEY, json.dumps({"title": title, "text": body}, ensure_ascii=False)))
        else:
            c.execute("DELETE FROM meta WHERE key = ?", (TEXT_KEY,))
    return {"title": title, "text": body}


def current():
    """Giao diện đang dùng: phiên bản logo, ảnh bìa và dòng giới thiệu trang đăng nhập"""
    return {**versions(), **text()}


def get(kind):
    """Ảnh {mime, data, updated_at} của một loại, None khi dùng ảnh mặc định"""
    with db() as c:
        r = c.execute("SELECT mime, data, updated_at FROM branding WHERE kind = ?", (check_kind(kind),)).fetchone()
    return dict(r) if r else None


def save(kind, data, username):
    """Lưu ảnh mới cho một loại (thay ảnh cũ) sau khi kiểm tra dung lượng và loại file, trả về mime"""
    check_kind(kind)
    if not data:
        raise UserError("Chưa chọn ảnh.")
    if len(data) > limit(kind):
        raise UserError(f"Ảnh {label(kind)} tối đa {limit(kind) // 1048576} MB.", 413)
    mime = avatar_mime(data)
    if mime is None:
        raise UserError("Chỉ nhận ảnh GIF, PNG, JPG hoặc WebP.", 415)
    with db() as c:
        c.execute("INSERT INTO branding (kind, mime, data, updated_at, username) VALUES (?, ?, ?, ?, ?) "
                  "ON CONFLICT(kind) DO UPDATE SET mime = excluded.mime, data = excluded.data, "
                  "updated_at = excluded.updated_at, username = excluded.username",
                  (kind, mime, data, time.time(), username))
    return mime


def reset(kind):
    """Bỏ ảnh đã tải lên để dùng lại ảnh mặc định, trả về True nếu có ảnh bị bỏ"""
    with db() as c:
        return c.execute("DELETE FROM branding WHERE kind = ?", (check_kind(kind),)).rowcount > 0
