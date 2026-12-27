from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from ibn import config as ibn_config
from ibn import errkb
from ibn.adapters.mininet import MININET_OK
from ibn.assurance import actions, ai_loop, health, sdwan
from ibn.errors import IBNError
from ibn.fulfillment.ingestion import understand
from ibn.nms import nms_loop, notify
from ibn.ssot import db, users

from . import config
from .routers import ROUTERS

db.init()
_boot = users.bootstrap(config.ADMIN_USERNAME, config.ADMIN_PASSWORD, reset=config.ADMIN_RESET)


@asynccontextmanager
async def lifespan(_app):
    """Chạy vòng Assurance (đối chiếu cấu hình thật định kỳ, tự khắc phục), vòng SD-WAN"""
    understand.warm_up()
    stops = [actions.start_loop(), sdwan.start_loop(), health.start_loop(), ai_loop.start_loop(), nms_loop.start_loop()]
    notify.start_loop()
    yield
    for stop in stops:
        if stop:
            stop.set()


app = FastAPI(title="Backend quản trị mạng", lifespan=lifespan)
for router in ROUTERS:
    app.include_router(router)


@app.exception_handler(IBNError)
async def ibn_error(request: Request, exc: IBNError):
    """Lỗi nghiệp vụ của lõi IBN -> phản hồi cùng dạng HTTPException ({"detail": ...}) mà website đang đọc."""
    extra = dict(exc.extra)
    if isinstance(exc.detail, str) and not set(extra) & {"ask", "choose", "parts", "confirm", "screen"}:
        try:
            h = errkb.hint(exc.detail, request.url.path, record=exc.status_code >= 500)
            if h:
                extra["hint"] = h
        except Exception:
            pass
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail, **extra})


if not config.JWT_SECRET_FROM_ENV:
    print("[!] Chưa đặt JWT_SECRET: dùng khóa ngẫu nhiên, khởi động lại sẽ phải đăng nhập lại.")
if _boot == "created":
    print(f"[i] Tạo tài khoản Super Admin đầu tiên: {config.ADMIN_USERNAME} (đổi mật khẩu ở Tài khoản › Bảo mật)")
elif _boot == "reset":
    print(f"[!] ADMIN_RESET=1: đã đặt lại mật khẩu và mở khóa tài khoản {config.ADMIN_USERNAME} — bỏ biến này sau khi đăng nhập được")
if not MININET_OK:
    print("[!] Không import được Mininet: đăng nhập vẫn chạy, nhưng /api/networks sẽ báo lỗi 503.")
print(f"[i] Thư mục topo: {ibn_config.TOPO_DIR}")
print(f"[i] CSDL (phiên bản cấu hình, nhật ký, phiên đăng nhập): {ibn_config.DB_PATH}")
if ibn_config.ASSURANCE_INTERVAL > 0:
    print(f"[i] Vòng Assurance: đối chiếu cấu hình trên switch mỗi {ibn_config.ASSURANCE_INTERVAL:g} giây")
if ibn_config.ASSURANCE_VERIFY_INTERVAL > 0:
    print(f"[i] Kiểm chứng định kỳ bằng ping mỗi {ibn_config.ASSURANCE_VERIFY_INTERVAL:g} giây")
else:
    print("[i] Vòng Assurance đang tắt (ASSURANCE_INTERVAL=0): vẫn đối chiếu tay được trên website")
if ibn_config.HEALTH_INTERVAL > 0:
    print(f"[i] Vòng sức khỏe mạng: chấm điểm {len(health.CRITERIA)} tiêu chí mỗi {ibn_config.HEALTH_INTERVAL:g} giây khi có mạng đang chạy")
if ibn_config.SDWAN_INTERVAL > 0:
    print(f"[i] Vòng SD-WAN: đo SLA và chọn đường mỗi {ibn_config.SDWAN_INTERVAL:g} giây khi mạng đang chạy có SD-WAN")
if ibn_config.TRAFFIC_INTERVAL > 0 or ibn_config.AI_INTERVAL > 0:
    print(f"[i] Vòng AI: lấy mẫu lưu lượng + giám sát mỗi {ibn_config.TRAFFIC_INTERVAL:g} giây, dự báo / bất thường mỗi "
          f"{ibn_config.AI_INTERVAL:g} giây (bật / tắt từng chức năng ở Hệ thống › Chức năng hệ thống)")
