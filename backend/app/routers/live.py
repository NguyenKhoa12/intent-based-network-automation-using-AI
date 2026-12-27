from fastapi import APIRouter, Depends

from ibn.ssot.network_model import network_label, read_live_state

from ..security import get_current_user

router = APIRouter(prefix="/api/live", tags=["live"], dependencies=[Depends(get_current_user)])


@router.get("")
def live(user: dict = Depends(get_current_user)):
    """Trả về {running: false} nếu chưa có mạng chạy, hoặc runner đã dừng (file không được cập nhật)."""
    state = read_live_state()
    if state is None:
        return {"running": False}
    state.pop("pid", None)
    try:
        from ibn.ai import settings as ai
        if ai.on("CD03"):
            from ibn.ssot import roles
            g = {"nodes": [n for n in state.get("nodes", []) if n.get("type") != "controller"],
                 "links": [l for l in state.get("links", []) if l.get("kind") != "control"]}
            roles.annotate(g, ai.get("CD03", "min_conf", 0.7))
            state["zone_labels"] = g.get("zone_labels")
    except Exception:
        pass
    from ibn.ssot import sites
    key = sites.live_key(state)
    return {**sites.filter_graph(state, key, user), "label": network_label(key) if key else None}
