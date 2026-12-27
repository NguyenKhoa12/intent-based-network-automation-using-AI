import ipaddress
import itertools

from ...adapters.onboard import QUARANTINE_VLAN
from ...ssot import network_model
from . import sdwan
from .policy import find_lan, segments

SYSTEM_VLANS = {1: "VLAN mặc định của switch (khung không gắn tag)", QUARANTINE_VLAN: "VLAN cách ly thiết bị đang chờ duyệt"}


def vlan_errors(vid):
    """Số VLAN ngoài khoảng cho phép hoặc dành riêng cho hệ thống (1, 4000) -> [lỗi]"""
    if type(vid) is not int or not 1 <= vid <= 4094:
        return ["VLAN ID phải trong khoảng 2–4094."]
    if vid in SYSTEM_VLANS:
        return [f"Không dùng được VLAN {vid}: đây là {SYSTEM_VLANS[vid]}. Chọn số khác từ 2 đến 4094."]
    return []


def reserved_vlans(topo=None):
    """VLAN dựng sẵn của sơ đồ mạng (VLAN theo phòng ban trong file topo): không cấp cho intent VLAN / LAN."""
    if topo is None:
        try:
            topo = network_model.live_topo()
        except (KeyError, TypeError, ValueError):
            topo = None
    return {int(v) for v in (topo or {}).get("day0") or ()}


def auto_vlan(intents, self_id=None, topo=None):
    """VLAN ID còn trống đầu tiên, ưu tiên số tròn chục (10, 20, 30...) cho dễ nhớ; bỏ qua VLAN dựng sẵn của sơ đồ."""
    used = {vid for _, vid, _ in segments([i for i in intents if i["enabled"] and i["id"] != self_id])} | reserved_vlans(topo) | set(SYSTEM_VLANS)
    return next(v for v in itertools.chain(range(10, 4095, 10), range(1, 4095)) if v not in used)


HUB_MARK = "*hub"


def normalize(type_, params, intents, self_id=None, topo=None):
    """Sửa params tại chỗ."""
    warnings = []
    if type_ == "allow":
        params.setdefault("site", None)
        params.setdefault("service", None)
        params["only"] = params.get("only") is True
        if params.pop("deny", None) is True:
            params.update(only=False, deny=True)
        model = (topo or {}).get("sdwan")
        if params["site"] == HUB_MARK:
            params["site"] = model["hub"] if model and model.get("hub") else None
            if not params["site"]:
                warnings.append("Chưa biết site trụ sở của mạng đang chạy nên áp dụng ở mọi site có hai vùng này.")
        elif params["site"]:
            params["site"] = sdwan.find_site(model, params["site"]) or str(params["site"]).upper()
        return warnings
    if type_ == "sdwan":
        params.setdefault("peer", None)
        params.setdefault("balance", [])
        params["balance"] = [w for w in dict.fromkeys(params["balance"] or []) if w != params.get("preferred")]
        app = sdwan.APPS.get(params["app"])
        if app:
            missing = [k for k in sdwan.SLA_LIMITS if params["sla"].get(k) is None]
            for k in missing:
                params["sla"][k] = app["sla"][k]
            if missing:
                warnings.append(f"Dùng SLA mặc định cho {app['label']}: {sdwan.sla_text(params['sla'])} (RTT giữa hai site).")
        model = (topo or {}).get("sdwan")
        site = sdwan.find_site(model, params["site"])
        if site:
            params["site"] = site
        peer = params["peer"]
        if isinstance(peer, str) and peer.casefold() in sdwan.PEER_SCOPES:
            params["peer"] = peer.casefold()
        elif peer:
            found = sdwan.find_site(model, peer)
            if found:
                params["peer"] = found
            if model and found == model["hub"]:
                params["peer"] = None
        if model and params["site"] == model["hub"] and params["peer"]:
            other = params["peer"]
            params["site"], params["peer"] = (None, None) if other in sdwan.PEER_SCOPES else (other, None)
        return warnings
    if type_ == "qos":
        params.setdefault("min", None)
        params.setdefault("priority", None)
        for k in ("rate", "min"):
            if isinstance(params.get(k), float) and params[k].is_integer():
                params[k] = int(params[k])
        params["hosts"] = list(dict.fromkeys(params["hosts"]))
        return warnings
    if type_ == "acl":
        lans = [i for i in intents if i["enabled"] and i["type"] == "lan" and i["id"] != self_id]
        for k in ("src", "dst"):
            params.setdefault(k, None)
            params.setdefault(k + "_vlan", None)
            if params[k]:
                hit = find_lan(lans, params[k])
                if hit:
                    params[k] = hit["params"]["name"]
                params[k + "_vlan"] = None
            elif params[k + "_vlan"] is not None:
                hit = next((i for i in lans if i["params"]["vlan_id"] == params[k + "_vlan"]), None)
                if hit:
                    params[k], params[k + "_vlan"] = hit["params"]["name"], None
                    warnings.append(f"VLAN {hit['params']['vlan_id']} là LAN {hit['params']['name']} (intent #{hit['id']}).")
        params.setdefault("service", None)
        return warnings
    if type_ == "route":
        lans = [i for i in intents if i["enabled"] and i["type"] == "lan" and i["id"] != self_id]
        names, rest = [], []
        for n in params["lans"]:
            hit = find_lan(lans, n)
            names.append(hit["params"]["name"] if hit else n)
        for v in params["vlans"]:
            hit = next((i for i in lans if i["params"]["vlan_id"] == v), None)
            if hit:
                names.append(hit["params"]["name"])
                warnings.append(f"VLAN {v} là LAN {hit['params']['name']} (intent #{hit['id']}).")
            else:
                rest.append(v)
        params["lans"] = list(dict.fromkeys(names))
        params["vlans"] = list(dict.fromkeys(rest))
        return warnings
    if type_ == "lan":
        try:
            params["subnet"] = str(ipaddress.ip_network(params["subnet"], strict=False))
        except ValueError:
            pass
        if params["vlan_id"] is None:
            params["vlan_id"] = auto_vlan(intents, self_id, topo)
            warnings.append(f"Tự chọn VLAN {params['vlan_id']} cho LAN {params['name']}.")
    return warnings
