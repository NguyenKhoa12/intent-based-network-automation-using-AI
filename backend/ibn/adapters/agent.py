import json
import socket
import threading
import time

from .. import config
from ..errors import IBNError

NOT_RUNNING = (
    "Dịch vụ điều khiển Mininet chưa chạy trong máy ảo. "
    "Cài theo mục 'Cài đặt và chạy' trong README.md."
)


CHANGING = {"link", "apply_plan", "wan_impair", "branch_add", "branch_remove", "onboard_plug", "onboard_adopt", "onboard_quarantine",
            "onboard_reject", "onboard_unplug", "ipsec_revoke", "ipsec_restore", "ipsec_rekey", "l2sec_test", "l2guard_reopen",
            "dot1x_action"}
_lock = threading.Lock()
_changing = {"running": 0, "ended": 0.0}


def changing_since(t):
    """Có lệnh đổi cấu hình của chính hệ thống đang chạy, hoặc vừa xong sau thời điểm t không"""
    with _lock:
        return _changing["running"] > 0 or _changing["ended"] >= t


def call_agent(payload: dict, timeout: float = 90) -> dict:
    """Gửi một lệnh, trả về kết quả (dict); lệnh đổi cấu hình thì ghi nhớ lúc chạy."""
    if payload.get("op") not in CHANGING:
        return _send(payload, timeout)
    with _lock:
        _changing["running"] += 1
    try:
        return _send(payload, timeout)
    finally:
        with _lock:
            _changing["running"] -= 1
            _changing["ended"] = time.time()


def _send(payload, timeout):
    """Mở socket tới netlab-agent, gửi lệnh và đọc trả lời"""
    if not hasattr(socket, "AF_UNIX"):
        raise IBNError(503, NOT_RUNNING)
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(str(config.AGENT_SOCKET))
            s.sendall((json.dumps(payload) + "\n").encode())
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = s.recv(65536)
                if not chunk:
                    break
                buf += chunk
    except (FileNotFoundError, ConnectionRefusedError):
        raise IBNError(503, NOT_RUNNING)
    except PermissionError:
        raise IBNError(503, "Backend không có quyền gọi dịch vụ điều khiển (kiểm tra --owner trong dịch vụ netlab-agent).")
    except socket.timeout:
        raise IBNError(504, "Mininet không phản hồi kịp. Xem log: journalctl -u netlab-agent -e")
    try:
        resp = json.loads(buf)
    except ValueError:
        raise IBNError(502, "Dịch vụ điều khiển trả lời không hợp lệ.")
    if not resp.pop("ok", False):
        raise IBNError(400, resp.get("error") or "Lệnh thất bại.")
    return resp


def status() -> dict:
    """{available, running, name?, source?, switch?, run_id?, network_id?, ops?, features?, booting?, fallback?, reason?}."""
    try:
        return {"available": True, **call_agent({"op": "status"}, timeout=5)}
    except IBNError as e:
        return {"available": False, "running": False, "reason": e.detail}
