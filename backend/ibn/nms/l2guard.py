import os
import time

from ..adapters import agent
from ..errors import IBNError
from ..ssot import alerts
from ..ssot.network_model import running_network

INTERVAL = float(os.environ.get("L2GUARD_INTERVAL", "15"))
WHERE = "Intent & chính sách › Bảo mật cổng"
_state = {"last": 0.0}


def _who(d):
    """Tên máy nối cổng để ghi vào cảnh báo"""
    return f"{d.get('label')} ({d.get('host')})" if d.get("label") else str(d.get("host") or "?")


def bpdu_message(d):
    """Nội dung cảnh báo cổng bị BPDU Guard khóa"""
    until, since = d.get("until"), d.get("since")
    back = f"tự mở lại sau {max(1, round((until - since) / 60))} phút kể từ lúc khóa" if until and since else "chỉ mở lại bằng tay"
    return (f"BPDU Guard khóa cổng {d.get('iface')} của {d.get('switch')} nối {_who(d)}: cổng máy trạm nhận {d.get('bpdus', 0)} BPDU, "
            f"nghi có switch lạ cắm vào; {back} hoặc mở lại ở {WHERE}")


def storm_message(s, pps):
    """Nội dung cảnh báo bão broadcast trên một cổng"""
    return (f"Bão broadcast trên cổng {s.get('iface')} của {s.get('switch')} nối {_who(s)}: Storm Control đã hủy {s.get('dropped', 0)} gói "
            f"vượt {pps} gói/giây")


def scan(now=None):
    """Vòng nền: cổng bị BPDU Guard khóa -> cảnh báo Cao, cổng đang có bão broadcast -> cảnh báo Trung bình; hết thì đóng"""
    now = now or time.time()
    if INTERVAL <= 0 or now - _state["last"] < INTERVAL:
        return None
    _state["last"] = now
    st, key, why = running_network()
    if why:
        return {"skipped": why}
    if "l2guard_view" not in (st.get("ops") or []):
        return {"skipped": "netlab-agent chưa có lệnh l2guard_view"}
    try:
        g = agent.call_agent({"op": "l2guard_view"}, timeout=20)
    except IBNError as e:
        return {"skipped": e.detail}
    prefix, keep = f"l2guard:{key}:", set()
    for d in (g.get("bpdu") or {}).get("disabled") or []:
        akey = f"{prefix}bpdu:{d.get('iface')}"
        keep.add(akey)
        alerts.raise_alert(key, "l2guard", "bpdu_guard", bpdu_message(d), "critical", akey, device=d.get("switch"), detail=d,
                           run_id=st.get("run_id"), t=now)
        alerts.attach_device(akey, key, d.get("switch"))
    storm = g.get("storm") or {}
    for s in storm.get("active") or []:
        akey = f"{prefix}storm:{s.get('iface')}"
        keep.add(akey)
        alerts.raise_alert(key, "l2guard", "storm", storm_message(s, storm.get("pps")), "warning", akey, device=s.get("switch"),
                           detail=s, run_id=st.get("run_id"), t=now)
        alerts.attach_device(akey, key, s.get("switch"))
    alerts.resolve_missing(prefix, keep, now)
    return {"bpdu": sum(1 for k in keep if ":bpdu:" in k), "storm": sum(1 for k in keep if ":storm:" in k)}
