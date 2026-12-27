import json
import math
import re
import time

from ..errors import IBNError
from .db import db

MAX_POSITIONS, MAX_FRAMES, MAX_NOTES = 5000, 100, 200
MAX_TITLE, MAX_TEXT = 120, 1000
COORD = 1_000_000
SIZE = (20, 50_000)
NODE_ID = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")
ITEM_ID = re.compile(r"^[A-Za-z0-9_.:\-]{1,64}$")
COLOR = re.compile(r"^#[0-9a-fA-F]{6}$")
DEFAULT_COLOR = "#64748b"
LABEL_POSITIONS = ("top-left", "top", "top-right", "left", "center", "right", "bottom-left", "bottom", "bottom-right")
EMPTY = {"positions": {}, "frames": [], "notes": []}


def _num(v, what, lo=-COORD, hi=COORD):
    """Kiểm tra tọa độ hợp lệ, làm tròn 0,1"""
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not lo <= v <= hi:
        raise IBNError(400, f"Bố cục sơ đồ không hợp lệ: {what} phải là số trong khoảng {lo}..{hi}.")
    return round(float(v), 1)


def _text(v, what, limit):
    """Kiểm tra chuỗi, cắt độ dài"""
    if v is None:
        return ""
    if not isinstance(v, str):
        raise IBNError(400, f"Bố cục sơ đồ không hợp lệ: {what} phải là chữ.")
    return v.strip()[:limit]


def _items(raw, kind, limit, extra):
    """Kiểm tra danh sách phần tử của bố cục sơ đồ (khung, ghi chú...)"""
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise IBNError(400, f"Bố cục sơ đồ không hợp lệ: {kind} phải là danh sách.")
    if len(raw) > limit:
        raise IBNError(400, f"Tối đa {limit} {kind} trên một sơ đồ.")
    out, seen = [], set()
    for i, it in enumerate(raw, 1):
        if not isinstance(it, dict) or not ITEM_ID.match(str(it.get("id", ""))) or it["id"] in seen:
            raise IBNError(400, f"Bố cục sơ đồ không hợp lệ: {kind} thứ {i} thiếu mã hoặc trùng mã.")
        seen.add(it["id"])
        color = it.get("color") or DEFAULT_COLOR
        item = {"id": it["id"], "x": _num(it.get("x"), f"{kind} {i}: x"), "y": _num(it.get("y"), f"{kind} {i}: y"),
                "w": _num(it.get("w"), f"{kind} {i}: chiều rộng", *SIZE), "h": _num(it.get("h"), f"{kind} {i}: chiều cao", *SIZE),
                "color": color if isinstance(color, str) and COLOR.match(color) else DEFAULT_COLOR}
        item.update(extra(it, f"{kind} {i}"))
        out.append(item)
    return out


def clean(layout):
    """Bố cục từ trình duyệt -> dạng chuẩn để lưu (bỏ trường lạ)."""
    if not isinstance(layout, dict):
        raise IBNError(400, "Bố cục sơ đồ không hợp lệ.")
    pos = layout.get("positions") or {}
    if not isinstance(pos, dict):
        raise IBNError(400, "Bố cục sơ đồ không hợp lệ: positions phải là bảng {thiết bị: [x, y]}.")
    if len(pos) > MAX_POSITIONS:
        raise IBNError(400, f"Tối đa {MAX_POSITIONS} thiết bị trên một sơ đồ.")
    positions = {}
    for node, xy in pos.items():
        if not NODE_ID.match(str(node)) or not isinstance(xy, (list, tuple)) or len(xy) != 2:
            raise IBNError(400, f"Bố cục sơ đồ không hợp lệ: vị trí của {str(node)[:64]!r}.")
        positions[node] = [_num(xy[0], f"{node}: x"), _num(xy[1], f"{node}: y")]

    def frame_extra(it, what):
        """Trường riêng của khung trên sơ đồ: tên, nhóm, vị trí nhãn"""
        group = it.get("group")
        out = {"title": _text(it.get("title"), f"{what}: tên", MAX_TITLE)}
        if group is not None:
            if not isinstance(group, str) or not NODE_ID.match(group):
                raise IBNError(400, f"Bố cục sơ đồ không hợp lệ: {what}: nhóm.")
            out["group"] = group
        label = it.get("label")
        if label is not None and label != "top-left":
            if label not in LABEL_POSITIONS:
                raise IBNError(400, f"Bố cục sơ đồ không hợp lệ: {what}: vị trí tên khung.")
            out["label"] = label
        return out

    return {
        "positions": positions,
        "frames": _items(layout.get("frames"), "khung", MAX_FRAMES, frame_extra),
        "notes": _items(layout.get("notes"), "ghi chú", MAX_NOTES,
                        lambda it, what: {"text": _text(it.get("text"), f"{what}: nội dung", MAX_TEXT)}),
    }


def get(network):
    """{"layout", "username", "time"} của mạng; chưa sắp xếp -> layout None (sơ đồ xếp tự động)."""
    with db() as c:
        r = c.execute("SELECT * FROM diagram_layouts WHERE network = ?", (network,)).fetchone()
    if not r:
        return {"layout": None, "username": None, "time": None}
    return {"layout": json.loads(r["layout"]), "username": r["username"], "time": r["time"]}


def save(network, layout, username):
    """Lưu bố cục đã kiểm tra (thay bố cục cũ); rỗng -> xóa."""
    data = clean(layout)
    with db() as c:
        if data == EMPTY:
            c.execute("DELETE FROM diagram_layouts WHERE network = ?", (network,))
        else:
            c.execute("INSERT INTO diagram_layouts(network, time, username, layout) VALUES (?, ?, ?, ?) "
                      "ON CONFLICT(network) DO UPDATE SET time = excluded.time, username = excluded.username, "
                      "layout = excluded.layout", (network, time.time(), username, json.dumps(data)))
    return get(network)


def summary(layout):
    """Câu ngắn cho nhật ký: '12 thiết bị đã đặt chỗ, 6 khung, 1 ghi chú'."""
    if not layout:
        return "về xếp tự động"
    parts = [f"{len(layout['positions'])} thiết bị đã đặt chỗ" if layout["positions"] else "thiết bị xếp tự động"]
    parts += [f"{len(layout[k])} {label}" for k, label in (("frames", "khung"), ("notes", "ghi chú")) if layout[k]]
    return ", ".join(parts)
