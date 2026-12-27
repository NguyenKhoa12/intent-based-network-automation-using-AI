from fastapi.responses import Response


def attachment(data, name, mime):
    """Phản hồi tải file về máy (Content-Disposition: attachment)."""
    return Response(content=data, media_type=mime, headers={"Content-Disposition": f'attachment; filename="{name}"'})


def safe_name(s):
    """Tên file an toàn: chỉ giữ chữ, số và - _ ."""
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in s)[:80]
