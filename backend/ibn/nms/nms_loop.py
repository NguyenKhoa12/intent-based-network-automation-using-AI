import os
import threading

TICK = float(os.environ.get("NMS_TICK", "15"))


def tick():
    """Một lượt quản trị định kỳ: thay đổi hẹn giờ, sao lưu, IPAM, phát hiện, tiếp nhận, BPDU Guard / Storm Control"""
    out = {}
    from .. import approval
    from . import config_backup, discovery, ipam, l2guard, onboarding
    for name, fn in (("scheduled", approval.run_due), ("backup", config_backup.tick), ("ipam", ipam.scan),
                     ("discovery", discovery.scan), ("onboarding", onboarding.scan), ("l2guard", l2guard.scan)):
        try:
            out[name] = fn()
        except Exception as e:
            print(f"[nms] {name}: {e}", flush=True)
            out[name] = str(e)
    return out


def start_loop():
    """Chạy vòng quản trị định kỳ ở nền"""
    if TICK <= 0:
        return None
    stop = threading.Event()
    from . import config_backup

    def run():
        """Vòng chạy tick định kỳ, có thể đánh thức sớm"""
        while not stop.is_set():
            config_backup._wake.wait(TICK)
            config_backup._wake.clear()
            if stop.is_set():
                break
            try:
                tick()
            except Exception as e:
                print(f"[nms] lỗi: {e}", flush=True)

    threading.Thread(target=run, name="nms", daemon=True).start()
    return stop
