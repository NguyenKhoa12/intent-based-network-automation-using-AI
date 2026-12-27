from ...adapters import firewall
from ...intent import allow_text, hosts_of, natural_key
from . import sdwan
from .policy import allow_items


def _listed(items):
    """Danh sách máy theo thứ tự tự nhiên, ngăn cách bằng dấu phẩy"""
    return ", ".join(sorted(items, key=natural_key))


def _site_of(host, topo):
    """Site (trong mô hình SD-WAN) có máy này"""
    return (((topo or {}).get("sdwan") or {}).get("sites") or {}).get(firewall.homes(topo).get(host))


def department(host, topo):
    """(mã, tên) phòng ban / vùng của máy theo VLAN dựng sẵn; None nếu nơi đó không chia phòng ban"""
    site, info = _site_of(host, topo), ((topo or {}).get("hosts") or {}).get(host) or {}
    zones = (site or {}).get("zones") or ()
    z = next((z for z in zones if z.get("vlan") is not None and z["vlan"] == info.get("vlan")), None)
    return (z["zone"], z.get("label") or firewall.zone_label(z["zone"])) if z else None


def _vlan_of(type_, p):
    """{máy: số VLAN} mà intent VLAN / LAN đặt cho máy có sẵn"""
    return {h: p.get("vlan_id") for h in p.get("hosts") or []} if type_ in ("vlan", "lan") and p else {}


def _moved(new, old):
    """Các máy đổi VLAN giữa hai bản của một intent (thêm vào, rút ra, đổi số VLAN)"""
    return [h for h in {*new, *old} if new.get(h) != old.get(h)]


def _groups(type_, p, topo):
    """{phòng ban: [máy]} của một intent VLAN / LAN"""
    out = {}
    for h in hosts_of(type_, p) if type_ in ("vlan", "lan") and p else []:
        dept = department(h, topo)
        if dept:
            out.setdefault(dept[1], []).append(h)
    return out


def _lost_backup(type_, new, old, topo):
    """Sửa chính sách SD-WAN làm nơi đang có đường dự phòng chỉ còn một đường: câu xác nhận, hoặc None"""
    model = (topo or {}).get("sdwan")
    if type_ != "sdwan" or not new or not old or not model:
        return None
    before, now = sdwan.lone_links(old, model), sdwan.lone_links(new, model)
    lost = {k: w for k, w in now.items() if k not in before}
    if not lost:
        return None
    return (f"{sdwan.lone_text(lost, model['hub'])} cho {sdwan.app_label(new['app'])}, không có đường dự phòng như trước: đường này chậm hay "
            "mất gói thì không có đường nào khác để chuyển sang; chỉ khi nó đứt hẳn gói mới đi theo định tuyến chung của mạng")


def _lost_places(type_, new, old, topo):
    """Sửa chính sách SD-WAN đang đặt chung cho nhiều nơi thành chỉ còn vài nơi: điểm phải xác nhận kèm các cặp site bị bỏ, hoặc None"""
    model = (topo or {}).get("sdwan")
    if type_ != "sdwan" or not new or not old or not model:
        return None
    lost = sdwan.lost_links(old, new, model)
    if not lost:
        return None
    where = sdwan.link_names(lost, model["hub"])
    return {"kind": "critical", "app": old["app"], "links": lost,
            "text": f"{where} đang dùng chung chính sách {sdwan.app_label(old['app'])} này: sửa xong thì {where} không còn chính sách, lưu lượng đi theo "
                    "định tuyến chung của mạng"}


def uncovered(c, intents, topo):
    """Điểm xác nhận "nơi khác mất chính sách" còn đúng với bộ intent sau cùng không (các bước sau có thể đã đặt lại chính sách cho nơi đó)"""
    if not c.get("links"):
        return True
    have = {x for i in intents if i["type"] == "sdwan" and i.get("enabled", True) and i["params"]["app"] == c["app"]
            for x in sdwan.target_links(i["params"], topo["sdwan"])}
    return any(tuple(x) not in have for x in c["links"])


def overridden(deny, allow, fw):
    """Intent cho phép vượt qua intent chặn ở đâu: (các nơi, True nếu có nơi lệnh chặn mất hẳn tác dụng); không vượt thì None"""
    got = firewall.overrides(allow_items([{**deny, "enabled": True}])[0], allow_items([{**allow, "enabled": True}])[0], fw) if fw else {}
    return ([a if a == b else f"{a} → {b}" for a, b in sorted(got)], any(got.values())) if got else None


def _over_text(places):
    """Danh sách nơi viết gọn"""
    return ", ".join(places[:4]) + (f" và {len(places) - 4} nơi khác" if len(places) > 4 else "")


def _overrides(type_, new, intents, topo, old):
    """Intent cho phép và intent chặn chồng lên nhau: luật cho phép đứng trước nên phải nói rõ lệnh chặn nào bị vượt qua"""
    if type_ != "allow" or not new:
        return []
    fw, out = firewall.zoning(topo), []
    mine, was = {"id": 0, "type": "allow", "params": new}, {"id": 0, "type": "allow", "params": old} if old and "src" in old and "only" in old else None
    for o in intents:
        if o["type"] != "allow" or not o.get("enabled", True) or bool(o["params"].get("deny")) == bool(new.get("deny")):
            continue
        hit = overridden(mine, o, fw) if new.get("deny") else overridden(o, mine, fw)
        if not hit or was and bool(old.get("deny")) == bool(new.get("deny")) and (overridden(was, o, fw) if new.get("deny") else overridden(o, was, fw)):
            continue
        name = f"intent #{o['id']} ({allow_text(o['params'])})"
        part = "không còn tác dụng" if hit[1] else "có ngoại lệ"
        out.append(f"{name[0].upper()}{name[1:]} đang mở và đứng trước luật chặn: lệnh chặn mới {part} ở {_over_text(hit[0])}" if new.get("deny") else
                   f"Vượt qua {name}: luật cho phép đứng trước luật chặn nên lệnh chặn đó {part} ở {_over_text(hit[0])}")
    return out


def confirmations(type_, new, intents, topo, old=None):
    """Các thay đổi nguy hiểm phải xác nhận: đổi VLAN máy chủ DR, gộp hai phòng ban, bỏ đường dự phòng SD-WAN, cho phép đè lên chặn; new = None khi gỡ intent"""
    if not topo:
        return []
    out = []
    moved = _moved(_vlan_of(type_, new), _vlan_of(type_, old))
    backup = [h for h in moved if any(z.get("zone") == "dr" for z in (_site_of(h, topo) or {}).get("zones") or ())]
    if backup:
        out.append(f"{_listed(backup)} là máy chủ ở Trung tâm DR (CN4): đổi VLAN thì sao lưu hoặc ứng dụng đang chạy "
                   "trên máy có thể gián đoạn")
    groups = _groups(type_, new, topo)
    if len(groups) > 1 and set(groups) != set(_groups(type_, old, topo)):
        listed = "; ".join(f"{k}: {_listed(v)}" for k, v in sorted(groups.items()))
        out.append(f"Gộp máy của {len(groups)} phòng ban vào một {type_.upper()} ({listed}): các máy này liên lạc thẳng với nhau, không còn qua "
                   "tường lửa giữa các phòng ban")
    lost = _lost_backup(type_, new, old, topo)
    if lost:
        out.append(lost)
    out += _overrides(type_, new, intents, topo, old)
    places = _lost_places(type_, new, old, topo)
    return [{"kind": "critical", "text": t} for t in out] + ([places] if places else [])
