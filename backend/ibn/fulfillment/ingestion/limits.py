import re
import unicodedata
from itertools import combinations, product

from ..translation.policy import lan_gateway
from ..translation.services import SERVICES
from ..translation.validation import member_sites, site_label
from . import only, places
from .parser import (ALLOW_WORDS, APP_WORDS, CREATE_WORDS, DONT_RE, HOST_RE, HUB_WORDS, MIN_WORDS, OLD_RATE_RE, ONLY_WORDS, PRIO_WORDS, QOS_WORDS, RATE_RE, ROUTE_STRONG,
                     ROUTE_WORDS, SERVICE_WORDS, SITE_ODD_RE, SITE_RE, SUBNET_RE, WAN_WORDS, IntentError, _ban_text, _mbps, hosts_of, only_side, plain, port_service,
                     positions, seg_refs, service_of, target_first, zone_refs)
from .removal import NO_INTERNET, Unsure
from .zoneban import TO_INTERNET

_B, _E = r"(?<!\w)", r"(?!\w)"
EXCEPT_RE = re.compile(
    rf"{_B}(?:ngoại\s+trừ|loại\s+trừ(?![^.;]*{_B}khỏi{_E})|trừ|ngoại\s+lệ|không\s+(?:kể|tính|bao\s+gồm)|chừa|"
    rf"except(?:ing)?|excluding|apart\s+from|other\s+than|miễn(?!\s+(?:là|phí|sao|nhiễm))){_E}"
    rf"|(?:{_B}(?:ai|gì|phòng|ban|phận|máy|nơi|nhánh|cả|người|nhóm|vùng|vlan|lan|site|khác)\s+)ngoài\s+"
    r"(?!internet|giờ|mạng|ra(?!\w)|công\s+ty|đường|bắc(?!\w)|trung(?!\w)|nam(?!\w))"
    rf"|{_B}ngoài\s+(?!internet|giờ|mạng|đường|công\s+ty)[^,;.]{{1,30}}?\s+ra{_E}", re.I)
EXCEPT_PLAIN_RE = re.compile(r"(?<![a-z0-9])(?:ngoai\s+tru|mien(?!\s+(?:la|phi|sao|nhiem|bac|trung|nam|tay|dong)(?![a-z]))|(?<!luu )(?<!du )tru(?!\s*(?:so|luong|cot|dong)(?![a-z]))|(?:ai|phong|ban|may|nhanh|vlan|lan)\s+ngoai\s+"
                             r"(?!internet|gio|mang|ra(?![a-z])|cong\s+ty|duong|bac(?![a-z])|trung(?![a-z])|nam(?![a-z])))(?![a-z0-9])")
OTHER_THAN_RE = re.compile(r"(?<![a-z])khac\s+(?:(?:voi|ngoai|phong ban|phong|bo phan|nhom|ban|may|chi nhanh)\s+)*$")
SPARED_RE = re.compile(
    r"(?<![a-z0-9])(?:(?:nhung|but|rieng|con)\s+(?:\S+\s+){0,5}?(?:van|cho|duoc|mo|de|giu|allow|permit|keep)|van\s+(?:cho|duoc|de|mo|giu|vao|dung|truy\s+cap)|"
    r"chi\s+(?:de|cho|chua|mo|con|minh|moi|co|trong|rieng)|chi\s+(?:\S+\s+){1,3}(?:duoc|moi)|khong\s+(?:chan|cam|ap\s+dung)|still\s+(?:allow|permit)|only\s+allow)(?![a-z0-9])")
MEGABYTE_RE = re.compile(r"(?<![\w.,])(\d+(?:[.,]\d+)?)\s*(MB\s?/\s?s|MBps)(?!\w)")
WHEN_RE = re.compile(
    r"(?<![a-z0-9])(?:gio\s+(?:hanh\s+chinh|lam\s+viec|cao\s+diem|thap\s+diem|nghi\s+trua|lam(?![a-z]))|ngoai\s+gio(?![a-z])|cuoi\s+tuan|ban\s+dem|"
    r"buoi\s+(?:sang|trua|chieu|toi)|ngay\s+(?:le|nghi|thuong)|hang\s+(?:ngay|dem|tuan)|(?:luc|tu|den|truoc|sau|vao)\s+\d{1,2}(?:h\d{0,2}|\s*h|\s*gio|:\d\d)(?![a-z0-9])|"
    r"(?:vao|tu|den|moi|cac)\s+(?:thu\s+(?:[2-7]|hai|ba|tu|nam|sau|bay)|chu\s+nhat)|trong\s+(?:vong\s+)?\d+\s*(?:phut|gio|tieng|ngay|tuan|thang)|"
    r"(?:business|working|office|peak)\s+hours|weekends?|at\s+night|overnight)(?![a-z0-9])")
SOON_RE = re.compile(r"(?<![a-z0-9])(?:(?<!tu )(?:hom\s+nay|toi\s+nay|dem\s+nay|chieu\s+nay|sang\s+nay|trua\s+nay|tuan\s+nay|thang\s+nay|today|tonight)|ngay\s+(?:mai|mot|kia)|"
                     r"(?:sang|trua|chieu|toi)\s+mai|(?:tuan|thang)\s+(?:sau|toi)|vao\s+ban\s+ngay|ban\s+ngay|tam\s+thoi|den\s+het|cho\s+(?:den|toi)\s+(?:khi|luc|ngay|cuoi)|"
                     r"den\s+(?:cuoi|ngay)(?!\s+cung)|temporarily|for\s+now|tomorrow|until|during\s+the\s+day)(?![a-z0-9])")
OTHER_SERVICE_RE = re.compile(r"(?<![a-z0-9])(?:erp|sap|e-?mail|mail|smtp|imap|pop3|mysql|sql(?:\s+server)?|postgres(?:ql)?|oracle|mongodb|redis|database|co\s+so\s+du\s+lieu|csdl|"
                              r"sip|hop\s+video|video\s+call|zoom|teams|ldap|active\s+directory|kerberos|ntp|snmp|syslog|vnc|nfs|iscsi|rsync|sao\s+luu|backup|youtube|facebook|tiktok|zalo|"
                              r"torrent|proxy|vpn)(?![a-z0-9])")
NAMED_SERVICE_RE = re.compile(r"(?<![a-z0-9])(?:dich\s+vu|ung\s+dung|phan\s+mem|giao\s+thuc|service|application|app|protocol)\s+(?!cua|o|tai|tren|nao|gi|khac|chung|noi\s+bo|va|cho|vao|den|of|on|in)"
                              r"([a-z][a-z0-9.+-]{1,30})")
LEVEL_RE = re.compile(r"(?<![a-z])(?:cao|high|thap|low)(?![a-z])")
_TO_DEPT = r"(?:sang|vao|qua|ve|den|toi|to|into)\s+(?:(?:phong ban|phong|bo phan|nhom|ban|vlan(?:\s+cua)?|mang|vung)\s+)*$"
MOVE_DEPT_RE = re.compile(r"(?<![a-z])(?:chuyen|dua|doi|dieu|xep|gan|them|move|assign|put|add)(?![a-z])")
EDIT_FIXED_RE = re.compile(r"(?<![a-z])(?:doi|sua|thay(?:\s+doi)?|xoa|go|huy|cau hinh lai|change|edit|delete|remove)\s+(?:lai\s+|bo\s+)?(?:so\s+)?(?:vlan|dai\s+(?:ip|mang|dia\s+chi)|dia\s+chi(?:\s+ip)?|ip|subnet|gateway)"
                           r"(?:\s+(?:cua|cho|of|for))?\s+(?:(?:phong ban|phong|bo phan|vung|cac may|may)\s+)*$")
_SITE = r"(?:(?:cn|chi nhanh|branch)\s*-?\s*\d{1,3}|tru so|hq)"
LIST_RE = re.compile(rf"(?<![a-z0-9]){_SITE}(?:\s*(?:,|&|\+|(?<![a-z])(?:va|and|hoac)(?![a-z]))\s*(?:{_SITE}|\d{{1,3}}(?![\d.]|\s*(?:mbps|m|%|ms))))+(?![a-z0-9])")
SITE_ITEM_RE = re.compile(r"(?:(?:cn|chi nhanh|branch)\s*-?\s*)?(\d{1,3})|tru so|hq")
_APP = "(?:" + "|".join(sorted((re.escape(w) for words in APP_WORDS.values() for w in words), key=len, reverse=True)) + ")"
_AND = r"\s*(?:,(?:\s*(?:va|and)(?![a-z]))?|&|\+|(?<![a-z])(?:va|and|cung voi|cung|hoac)(?![a-z]))\s*(?:(?:luu luong|ung dung|duong)\s+)?"
APPS_RE = re.compile(rf"(?<![a-z0-9]){_APP}(?:{_AND}{_APP})+(?![a-z0-9])")
MOVE_RE = re.compile(rf"{_B}(?:chuyển|chuyen|đưa|dua|dời|doi|move)\s+((?:(?:máy|may|host|pc|và|va|and|,|&)\s*|h\s?\d+\s*)+)(?:ra\s+)?"
                     rf"(?:từ|tu|khỏi|khoi|from)\s+LAN\s+([\w-]+)\s+(?:sang|vào|vao|qua|to|into)\s+LAN\s+([\w-]+)", re.I)
RENAME_RE = re.compile(r"(?<![a-z])(?:doi\s+ten|rename)(?![a-z])[^.;]*?(?<![a-z])v?lan(?![a-z])")
PAIR_RE = re.compile(r"(?<![a-z])(?:giua|between)(?![a-z])")
ALL_RE = re.compile(r"(?<![a-z])(?:moi|tat ca|toan bo|cac|ai|het|all|any|every|everyone|anyone|nobody)(?![a-z])")
SEG_MADE_RE = re.compile(r"(?<!\w)(?:v?lan)(?!\w)", re.I)
EXTRA_BAN_RE = re.compile(r"(?<!\w)(?:cấm|chặn|ngăn|không\s+(?:được|cho|để)|chan|cam(?!\s+(?:kết|ket|vào|vao))|ngan|khong\s+(?:duoc|cho|de)|block|deny|forbid|prevent)(?!\w)", re.I)
NAMING_RE = re.compile(r"(?<!\w)(?:tên|ten|name|named|lan|là|la)\s+[\"'“]?$", re.I)
CUT_RE = re.compile(r"[,;]|\.\s|(?<!\w)(?:và|va|nhưng|nhung|đồng\s+thời|dong\s+thoi|rồi|roi|để|de|with|and|but)(?!\w)", re.I)
MADE_RE = re.compile(r"(?<![a-z0-9])(?:cho|gom|dai|ten|gateway|vlan\s*\d|h\d|\d{1,3}(?:\.\d{1,3}){3})")
GATEWAY_RE = re.compile(r"(?<![a-z])(?:(?:default\s+)?gateway|gw|cong\s+mac\s+dinh)\s*(?:(?:la|is|ip|dia\s+chi|:|=)\s*)*(\d{1,3}(?:\.\d{1,3}){3})")
AT_RE = re.compile(r"(?<!\w)(?:ở|tại|tai|in|at)\s+(?:\S+\s+){0,2}$", re.I)
PLACE_RE = re.compile(r"(?<![a-z])(?:tai|o|cho|cua|at|in|for)\s*$")

ERR_WHEN = ('Intent có hiệu lực liên tục từ lúc áp dụng, chưa đặt được theo khung giờ hay thời hạn. Hãy bỏ phần thời gian ("{said}") khỏi câu nếu '
            "muốn áp dụng liên tục; muốn bắt đầu vào một giờ định trước thì gửi yêu cầu thay đổi rồi hẹn giờ triển khai.")
ERR_PORT_UNKNOWN = ("Hệ thống cho phép / chặn theo dịch vụ, không theo số cổng tùy ý, nên không áp dụng được phần \"cổng {port}\". Các dịch vụ hỗ trợ: "
                    "{known}. Muốn áp cho mọi lưu lượng thì bỏ phần cổng khỏi câu.")
ERR_PORT_MANY = "Mỗi intent cho phép / chặn chỉ nói một dịch vụ, nhưng câu nhắc {said}. Hãy nhập lần lượt từng câu cho mỗi dịch vụ."
ERR_BLOCK_SERVICE = ("Chặn giữa hai máy là chặn mọi lưu lượng, chưa chặn riêng dịch vụ {service}. Muốn chặn theo dịch vụ thì nói theo LAN / VLAN hoặc "
                     'phòng ban, ví dụ "Chặn Kinh doanh truy cập {word} của Server Farm"; muốn chặn hẳn hai máy thì bỏ phần dịch vụ khỏi câu.')
ERR_SERVICE_OTHER = ('Hệ thống cho phép / chặn theo tám dịch vụ: {known}. Chưa lọc riêng được "{said}", nên không áp dụng câu này thành mọi lưu lượng. '
                     "Hãy đổi sang một trong các dịch vụ trên, hoặc bỏ phần dịch vụ khỏi câu nếu muốn áp cho mọi lưu lượng.")
ERR_LEVELS = "Mỗi intent QoS đặt một mức chung cho mọi máy trong câu, nhưng câu này nêu nhiều mức cho các máy khác nhau. Hãy nhập mỗi mức một câu."
ERR_APPS = "Mỗi intent chọn đường WAN chỉ áp dụng cho một ứng dụng, nên câu được tách thành mỗi ứng dụng một câu."
ERR_SITES = "Mỗi intent chọn đường WAN áp dụng cho một chi nhánh hoặc một cặp chi nhánh, nên câu được tách ra. Áp dụng lần lượt các câu cần dùng."
ERR_SITES_MANY = 'Mỗi intent chọn đường WAN áp dụng cho một cặp chi nhánh. Hãy nhập từng cặp, hoặc nói "giữa các chi nhánh" nếu muốn áp dụng cho mọi cặp.'
ERR_DEPT_MOVE = ("{dept} dùng VLAN dựng sẵn do sơ đồ mạng quản lý: IBN không tạo, sửa, xóa VLAN này và không chuyển máy vào hay ra. Muốn {hosts} dùng được tài nguyên của "
                 "{dept} thì cho phép truy cập; muốn gom máy thành nhóm riêng thì tạo VLAN mới. Chọn câu đúng ý bạn.")
ERR_FIXED_EDIT = "VLAN và dải IP của {dept} do sơ đồ mạng đặt cố định, IBN không tạo, sửa hay xóa. IBN đổi được quyền truy cập, và quản lý toàn bộ các VLAN / LAN do intent tạo ra."
ERR_EXTRA = "Mỗi intent chỉ làm một việc, mà câu tạo {kind} này còn có phần \"{said}\". Câu được tách ra, hãy áp dụng lần lượt từ trên xuống."
ERR_EXTRA_LATER = "Mỗi intent chỉ làm một việc, mà câu tạo {kind} này còn có phần \"{said}\". Hãy tạo {kind} trước, rồi nhập phần còn lại thành câu riêng, nói rõ máy nào."
ERR_EXTRA_NET = NO_INTERNET + " Nếu chỉ cần tạo {kind} thì chọn câu đã bỏ phần \"{said}\"."
ERR_SITE_ODD = "Chưa rõ chi nhánh \"{said}\" là chi nhánh nào. Hãy viết mã chi nhánh, ví dụ CN2."
ERR_ELSEWHERE = ("Câu ghi {place} nhưng {who}. {kind} được tạo ở nơi các máy đang nối vào, nên hãy chọn máy (hoặc switch) nằm ở {place}, hoặc bỏ phần nơi chốn khỏi câu.")
ERR_LAN_GATEWAY = "Câu ghi gateway {said} nhưng gateway của LAN luôn là địa chỉ đầu tiên của dải, ở đây là {own}. Hãy bỏ phần gateway khỏi câu, hoặc ghi đúng {own}."
ERR_VLAN_GATEWAY = ("Câu ghi gateway {said} nhưng intent VLAN chỉ gom máy vào một VLAN, không đổi IP hay gateway của máy. Hãy bỏ phần gateway khỏi câu, hoặc tạo LAN "
                    "có dải IP riêng, ví dụ \"Tạo LAN NhomMoi 10.6.180.0/24 cho h31, h32\".")
SERVICE_SAY = {"web": "web", "ssh": "ssh", "telnet": "telnet", "ping": "ping", "dns": "DNS", "ftp": "FTP", "rdp": "remote desktop", "smb": "chia sẻ file"}


def _say(ref):
    """Tên một phía để viết câu mẫu"""
    from ...intent import allow_side
    return allow_side(ref)


def _spots(t):
    """Phòng ban / vùng / máy câu nhắc tới theo thứ tự: [(vị trí, tên)], mỗi tên lấy lần nhắc đầu"""
    out = {}
    for pos, ref in sorted(zone_refs(t) + [(m.start(), f"h{m.group(1)}") for m in HOST_RE.finditer(t)]):
        out.setdefault(ref, pos)
    return [(pos, ref) for ref, pos in out.items()]


def _about_net(t):
    """Câu (đã bỏ dấu) có nhắc tới máy, phòng ban, LAN / VLAN, chi nhánh, đường WAN hay ứng dụng không"""
    return bool(_spots(t) or SITE_RE.search(t) or re.search(r"(?<![a-z])(?:v?lan|intent|host|pc|bang thong|may h?\d|moi may|tat ca may)(?![a-z])", t)
                or any(positions(t, w) for w in (*WAN_WORDS.values(), *APP_WORDS.values())))


def _spared_at(text, t):
    """Câu chặn có vế mở lại đứng sau ("nhưng vẫn cho web", "chỉ để IT", "mọi phòng khác IT"): vị trí của vế đó; không có thì None"""
    ban = only.BLOCKED.search(_ban_text(text)) or DONT_RE.search(text)
    if not ban or RATE_RE.search(t):
        return None
    other = next((pos for pos, _ in _spots(t) if OTHER_THAN_RE.search(t[:pos])), None)
    m = SPARED_RE.search(t, min(ban.end(), len(t)))
    if other is not None or not m:
        return other
    cuts = [c.end() for c in re.finditer(r"[,;.]|(?<![a-z])(?:nhung|rieng|con|but)(?![a-z])", t[ban.end():m.start()])]
    return ban.end() + cuts[-1] if cuts else m.start()


def exception_at(text):
    """Vị trí ngay sau chữ loại trừ ("trừ", "ngoài", "except") hoặc vế mở lại ("nhưng vẫn cho") của câu; không có thì None"""
    raw = unicodedata.normalize("NFC", text or "")
    t = plain(raw)
    m = EXCEPT_RE.search(raw) or (EXCEPT_PLAIN_RE.search(t) if t == raw.lower() else None)
    if not _about_net(t):
        return None
    if not m:
        return _spared_at(raw, t)
    return m.start() + 5 if plain(m.group(0)).startswith("ngoai") else m.end()


def _is_ban(text):
    """Câu có ý chặn / cấm không"""
    return bool(only.BLOCKED.search(_ban_text(text)) or DONT_RE.search(text))


def ask_exception(text):
    """Lời hỏi lại cho câu có phần loại trừ, kèm cách hiểu "chỉ cho phép" khi câu nói chặn mọi nơi trừ một nơi; câu thường thì None"""
    at = exception_at(text)
    if at is None:
        return None
    t = plain(unicodedata.normalize("NFC", text))
    spots, tail = _spots(t), t[at:]
    site = SITE_RE.search(tail)
    head = 'Câu có phần loại trừ (kiểu "trừ", "ngoài", "nhưng vẫn cho"), hệ thống chưa hiểu được phần này nên không tự đoán. '
    named = next((ref for pos, ref in sorted(spots) if pos >= at - 1), None)
    if site and (named is None or site.start() < next(p for p, r in spots if r == named) - at):
        return Unsure(head + f"Hãy ghi rõ từng nơi cần áp dụng thay vì trừ CN{int(site.group(1))}, mỗi nơi một câu.")
    others = [ref for _, ref in spots if ref != named]
    kept = service_of(tail)
    if _is_ban(text) and named is None and kept and len(others) == 2 and not re.search(r"(?<![a-z])v?lan(?![a-z])", t) \
            and not all(HOST_RE.fullmatch(r) for r in others) and service_of(t[:at]) in (None, kept):
        return _split_service(t, spots, others, kept, head)
    if _is_ban(text) and named and len(others) == 1 and ALL_RE.search(t):
        where = SITE_RE.search(t)
        params = {"src": named, "dst": others[0], "site": f"CN{int(where.group(1))}" if where else None, "service": service_of(t), "only": True}
        return Unsure(head + f'Nếu ý bạn là chỉ {_say(named)} được vào {_say(others[0])}, còn lại bị chặn, hãy chọn cách hiểu dưới đây.',
                      [("allow", params, "rule")])
    if named and others and positions(t, ALLOW_WORDS):
        return Unsure(head + f'Hãy nhập từng câu cho mỗi phòng ban được phép, ví dụ "Cho phép Kế toán truy cập {_say(others[0])}"; '
                             f'muốn cấm riêng {_say(named)} thì nhập "Chặn {_say(named)} truy cập {_say(others[0])}".')
    return Unsure(head + "Hãy ghi rõ từng máy, phòng ban, ứng dụng hoặc intent cần áp dụng, không dùng chữ trừ.")


def _split_service(t, spots, sides, kept, head):
    """Câu chặn một vùng nhưng chừa một dịch vụ -> hai câu làm lần lượt: chặn hết, rồi mở riêng dịch vụ đó"""
    where = SITE_RE.search(t)
    at = {ref: pos for pos, ref in spots}
    a, b = sides[::-1] if target_first(t, at[sides[0]], at[sides[1]]) else sides
    tail = f" tại CN{int(where.group(1))}" if where else ""
    return Unsure(head + f"Nếu ý bạn là chặn {_say(a)} vào {_say(b)} nhưng chừa {SERVICE_SAY[kept]} thì làm lần lượt hai câu dưới đây; "
                         "luật cho phép đứng trước luật chặn nên dịch vụ được chừa vẫn vào được.",
                  parts=[f"Chặn {_say(a)} truy cập {_say(b)}{tail}", f"Cho phép {_say(a)} truy cập {SERVICE_SAY[kept]} của {_say(b)}{tail}"])


def _check_unit(raw):
    """Mức ghi bằng MB/s (megabyte mỗi giây) -> hỏi lại, vì băng thông mạng tính bằng Mbps và hai đơn vị khác nhau 8 lần"""
    m = MEGABYTE_RE.search(raw)
    if m:
        said = float(m.group(1).replace(",", "."))
        as_ = [raw[:m.start()] + f"{v:g} Mbps" + raw[m.end():] for v in (said * 8, said)]
        raise Unsure(f"{m.group(0)} là megabyte mỗi giây, bằng {said * 8:g} Mbps; băng thông trong hệ thống tính bằng Mbps. Chọn đúng mức bạn muốn.",
                     parts=as_)


def _is_order(raw, t):
    """Câu ra lệnh cho phép, chặn, tạo hay đặt băng thông, không phải câu kể tình trạng mạng"""
    return bool(positions(t, [*ALLOW_WORDS, *CREATE_WORDS]) or RATE_RE.search(t) or (positions(t, PRIO_WORDS) and hosts_of(t))) or _is_ban(raw)


def _check_when(raw, t, order=False):
    """Câu có khung giờ / thời hạn -> báo chưa hỗ trợ; order: câu ra lệnh nên xét cả "hôm nay", "tạm thời", "đến hết ngày mai" """
    m = WHEN_RE.search(t) or (SOON_RE.search(t) if order and _is_order(raw, t) else None)
    if m and _about_net(t):
        said = raw[m.start():m.end()] if len(raw) == len(t) else m.group(0)
        raise IntentError(ERR_WHEN.format(said=said.strip()))


def _check_move(raw, t):
    """Câu chuyển máy từ LAN này sang LAN kia, hoặc đổi tên LAN / VLAN -> chỉ cách làm, không đoán"""
    m = MOVE_RE.search(raw)
    if m:
        hosts, a, b = m.group(1).strip(" ,"), m.group(2), m.group(3)
        raise Unsure(f"Chuyển máy từ LAN {a} sang LAN {b} là hai việc: gỡ khỏi LAN cũ rồi đưa vào LAN mới.",
                     parts=[f"Gỡ {hosts} khỏi LAN {a}", f"Đưa {hosts} vào LAN {b}"])
    if RENAME_RE.search(t):
        raise IntentError('Chưa có câu đổi tên LAN / VLAN. Hãy bấm Sửa ở intent của LAN / VLAN đó rồi viết lại câu với tên mới, ví dụ '
                          '"Tạo VLAN 120 tên Kho2 cho h3, h4".')


def _groups(t):
    """Các mức QoS và máy của câu (đã bỏ dấu) theo thứ tự đứng: [("mức", (loại, giá trị)) | ("máy", [tên máy])]"""
    t = OLD_RATE_RE.sub(lambda m: " " * len(m.group(0)), t)
    marks = [(m.start(), "rate", _mbps(m.group(1), m.group(2)), m.end()) for m in RATE_RE.finditer(t)]
    marks += [(m.start(), "prio", "low" if m.group(0) in ("thap", "low") else "high", m.end()) for m in LEVEL_RE.finditer(t)] if positions(t, PRIO_WORDS) else []
    out, last = [], 0
    for at, kind, value, end in [*sorted(marks), (len(t), None, None, len(t))]:
        hosts = hosts_of(t[last:at])
        out += [("máy", hosts)] if hosts else []
        low = kind == "rate" and max(positions(t[last:at], MIN_WORDS), default=-1) >= 0
        out += [("mức", ("min" if low else kind, value))] if kind else []
        last = end
    return out


def _level_text(hosts, levels):
    """Câu QoS chuẩn cho một nhóm máy và các mức của nhóm"""
    say = {"rate": "tối đa {:g} Mbps", "min": "bảo đảm {:g} Mbps"}
    return f"QoS cho {', '.join(hosts)}: " + ", ".join({"high": "ưu tiên cao", "low": "ưu tiên thấp"}[v] if k == "prio" else say[k].format(v) for k, v in levels)


def _check_levels(t):
    """Câu QoS đặt mỗi nhóm máy một mức ("ưu tiên cao cho h7, thấp cho h8") -> tách mỗi mức một câu thay vì lấy mức đầu cho mọi máy"""
    if not positions(t, [*QOS_WORDS, *PRIO_WORDS, *MIN_WORDS]):
        return
    runs = []
    for kind, value in _groups(t):
        if not runs or runs[-1][0] != kind:
            runs.append((kind, []))
        runs[-1][1].extend(value if kind == "máy" else [value])
    if len(runs) < 4 or len({tuple(sorted(v)) for k, v in runs if k == "máy"}) < 2:
        return
    if len(runs) % 2:
        raise IntentError(ERR_LEVELS)
    pairs = [(a[1], b[1]) if a[0] == "máy" else (b[1], a[1]) for a, b in zip(runs[::2], runs[1::2])]
    raise Unsure(ERR_LEVELS, parts=[_level_text(hosts, levels) for hosts, levels in pairs])


def _check_fixed(t):
    """Câu chuyển máy vào phòng ban có sẵn, hoặc sửa / xóa VLAN, dải IP của phòng ban, Server Farm, DMZ -> nói rõ phần do sơ đồ mạng quản lý và câu thay thế"""
    zones = zone_refs(t)
    if not zones or re.search(r"(?<![a-z])lan(?![a-z])", t):
        return
    hosts, verb = hosts_of(t), MOVE_DEPT_RE.search(t)
    goal = next((z for pos, z in zones if verb and hosts and pos > verb.end() and re.search(_TO_DEPT, t[:pos])), None)
    if goal:
        who = ", ".join(hosts)
        parts = [f"Cho phép {h} truy cập {_say(goal)}" for h in hosts[:3]] if goal not in ("mgmt",) else []
        raise Unsure(ERR_DEPT_MOVE.format(dept=_say(goal), hosts=who), parts=[*parts, f"Tạo VLAN 120 tên NhomMoi cho {who}"])
    dept = next((z for pos, z in zones if EDIT_FIXED_RE.search(t[:pos])), None)
    if dept:
        raise IntentError(ERR_FIXED_EDIT.format(dept=_say(dept)))


def _check_other_service(raw, t):
    """Câu cho phép / chặn nhắc dịch vụ hệ thống không lọc được ("ERP", "mail", "MySQL") -> báo rõ thay vì áp cho mọi lưu lượng"""
    if any(positions(t, w) for w in WAN_WORDS.values()) or len(_spots(t)) < 2 and not re.search(r"(?<![a-z])v?lan(?![a-z])", t):
        return
    known = {w for words in SERVICE_WORDS.values() for w in words}
    named = next((m for m in NAMED_SERVICE_RE.finditer(t) if not any(re.match(rf"{re.escape(w)}(?![a-z0-9])", t[m.start(1):]) for w in known)
                  and not any(pos == m.start(1) for pos, _ in _spots(t))), None)
    m = OTHER_SERVICE_RE.search(t) or named
    if m:
        a, b = m.span(1) if m is named else m.span()
        said = raw[a:b] if len(raw) == len(t) else t[a:b]
        raise IntentError(ERR_SERVICE_OTHER.format(known=", ".join(s["label"] for s in SERVICES.values()), said=said))


def _each_service(raw, t, services):
    """Câu cho phép / chặn nhắc nhiều dịch vụ -> mỗi dịch vụ một câu; None nếu câu không rõ đúng hai phía"""
    spots, where = _spots(t), SITE_RE.search(t)
    if len(spots) != 2 or re.search(r"(?<![a-z])v?lan(?![a-z])", t) or all(HOST_RE.fullmatch(r) for _, r in spots):
        return None
    (pa, a), (pb, b) = spots
    a, b = (b, a) if target_first(t, pa, pb) else (a, b)
    verb = "Chặn" if _is_ban(raw) else "Chỉ cho phép" if positions(t, ONLY_WORDS) or only_side(t) == a else "Cho phép"
    return [f"{verb} {_say(a)} truy cập {SERVICE_SAY[s]} của {_say(b)}" + (f" tại CN{int(where.group(1))}" if where else "") for s in services]


def _check_service(raw, text, t):
    """Câu cho phép / chặn nói số cổng lạ, dịch vụ lạ, nhiều dịch vụ, hoặc chặn riêng một dịch vụ giữa hai máy -> báo rõ thay vì mở / chặn mọi lưu lượng"""
    ban = _is_ban(text)
    if not ban and not positions(t, ALLOW_WORDS):
        return
    ports = port_service(t)
    odd = [n for n, k in ports if k is None]
    if odd:
        known = ", ".join(s["label"] for s in SERVICES.values())
        raise IntentError(ERR_PORT_UNKNOWN.format(port=odd[0], known=known))
    _check_other_service(raw, t)
    word = service_of(t)
    spoken = [k for _, k in sorted((pos, k) for k, words in SERVICE_WORDS.items() for pos in positions(t, words))]
    said = list(dict.fromkeys([*spoken, *(k for _, k in ports)]))
    if len(said) > 1:
        raise Unsure(ERR_PORT_MANY.format(said=", ".join(SERVICE_SAY[k] for k in said)), parts=_each_service(raw, t, said) or ())
    refs = [r for _, r in _spots(t)]
    if ban and word and word != "ping" and len(refs) == 2 and all(HOST_RE.fullmatch(r) for r in refs) and not re.search(r"(?<![a-z])v?lan(?![a-z])", t):
        raise IntentError(ERR_BLOCK_SERVICE.format(service=SERVICES[word]["label"], word=SERVICE_SAY[word]))


def _swap(raw, m, new):
    """Thay phần khớp của câu bằng chữ mới, giữ chữ hoa đầu câu"""
    out = raw[:m.start()] + new + raw[m.end():]
    return out[:1].upper() + out[1:]


def _site_names(m):
    """Tên các nơi trong một danh sách "CN2, 4 và trụ sở" """
    return list(dict.fromkeys(f"CN{int(x.group(1))}" if x.group(1) else "trụ sở" for x in SITE_ITEM_RE.finditer(m.group(0))))


def _check_apps(raw, t):
    """Câu chọn đường WAN kể nhiều ứng dụng ("web và sao lưu đi MPLS") -> mỗi ứng dụng một câu thay vì chỉ giữ ứng dụng đầu"""
    wans = [pos for w in WAN_WORDS.values() for pos in positions(t, w)]
    for m in APPS_RE.finditer(t):
        said = {}
        for x in re.finditer(rf"(?<![a-z0-9]){_APP}(?![a-z0-9])", m.group(0)):
            if x.group(0) == "backup" and any(p < m.start() for p in wans) and any(p >= m.end() for p in wans):
                continue
            said.setdefault(next(a for a, words in APP_WORDS.items() if x.group(0) in words), raw[m.start() + x.start():m.start() + x.end()])
        if len(said) > 1:
            raise Unsure(ERR_APPS, parts=[_swap(raw, m, w) for w in said.values()])


def _check_sites(raw, t):
    """Câu chọn đường WAN kể từ ba nơi trở lên -> mỗi nơi hoặc mỗi cặp nơi một câu thay vì chỉ giữ hai nơi đầu"""
    lists = list(LIST_RE.finditer(t))
    if len(lists) != 1:
        return
    m, pair = lists[0], PAIR_RE.search(t)
    names = _site_names(m)
    spots = [x for x in SITE_RE.finditer(t) if not m.start() <= x.start() < m.end()]
    rest = {f"CN{int(x.group(1))}" for x in spots} - set(names)
    if len(rest) == 1 and len(names) > 1:
        a, b = sorted((spots[0].end(), m.start())) if spots[0].start() < m.start() else (m.end(), spots[0].start())
        if not any(a <= pos < b for w in WAN_WORDS.values() for pos in positions(t, w)):
            raise Unsure(ERR_SITES, parts=[_swap(raw, m, n) for n in names])
    if rest or len(names) < 3:
        return
    if pair and len(names) > 4:
        raise Unsure(ERR_SITES_MANY)
    raise Unsure(ERR_SITES, parts=[_swap(raw, m, n) for n in ([" và ".join(x) for x in combinations(names, 2)] if pair else names)])


def _check_wan(raw, text, t):
    """Câu chọn đường WAN cho nhiều ứng dụng hoặc nhiều nơi -> tách từng câu; câu cho phép / chặn theo phòng ban không xét ở đây"""
    if len(raw) != len(t) or not any(positions(t, w) for w in WAN_WORDS.values()) or _is_ban(text) or (positions(t, ALLOW_WORDS) and zone_refs(t)):
        return
    _check_apps(raw, t)
    if any(positions(t, w) for w in APP_WORDS.values()):
        _check_sites(raw, t)


def _extra_at(raw, t):
    """Chỗ câu tạo LAN / VLAN bắt đầu nói sang việc khác -> (vị trí, "chặn" | "qos" | "nối"); câu chỉ tạo mạng thì None"""
    made = SEG_MADE_RE.search(raw)
    start = made.end() if made else 0
    ban = next((m.start() for m in EXTRA_BAN_RE.finditer(raw, start) if not NAMING_RE.search(raw[:m.start()])), None)
    found = [(ban, "chặn")] if ban is not None else []
    level = [p for p in [*(m.start() for m in RATE_RE.finditer(t)), *(positions(t, PRIO_WORDS) if LEVEL_RE.search(t) else [])] if p > start]
    if level:
        found.append((min(p for p in [*level, *positions(t, [*QOS_WORDS, *MIN_WORDS, "toi da", "khong qua"])] if p > start), "qos"))
    strong = positions(t, ROUTE_STRONG)
    link = next((p for p in sorted(positions(t, ROUTE_WORDS)) if p > start and seg_refs(raw[:p]) and (p in strong or seg_refs(raw[p:]))), None)
    if link is not None:
        found.append((link, "nối"))
    return min(found) if found else None


def _cut_extra(raw, at):
    """Tách câu tạo LAN / VLAN tại vế nói việc khác -> (câu chỉ còn phần tạo, vế đó)"""
    cuts = [m for m in CUT_RE.finditer(raw, 0, at) if not MADE_RE.search(plain(raw[m.end():at]))]
    head, begin = (raw[:cuts[-1].start()], cuts[-1].end()) if cuts else (raw[:at], at)
    stop = next((m for m in re.finditer(r"[,;]", raw[at:]) if MADE_RE.match(plain(raw[at + m.end():]).lstrip()) and not HOST_RE.match(plain(raw[at + m.end():]).lstrip())), None)
    rest = raw[at + stop.end():].strip(" ,;.") if stop else ""
    return ", ".join(x for x in (head.strip(" ,;."), rest) if x), raw[begin:at + stop.start() if stop else len(raw)].strip(" ,;.")


def _extra_parts(kind, made, said):
    """Các câu riêng cho vế nói việc khác của câu tạo LAN / VLAN; rỗng khi vế đó không nói rõ máy hay phòng ban nào"""
    t, hosts, segs = plain(said), hosts_of(plain(made)), seg_refs(made)
    if kind == "qos":
        levels = [v for k, v in _groups(t) if k == "mức"]
        who = hosts_of(t) or hosts
        return [_level_text(who, levels)] if who and levels else []
    if kind == "nối":
        others = [r for r in seg_refs(said) if r not in segs]
        same = [r for r in others if segs and r[0] == segs[0][0]]
        name = lambda r: f"{r[0].upper()} {r[1]}"
        return [f"Định tuyến giữa {name(segs[0])} và {name(same[0])}"] if same else []
    zones = zone_refs(t)
    if hosts_of(t) or seg_refs(said) or not zones:
        return [said[:1].upper() + said[1:]] if len(hosts_of(t)) + len(seg_refs(said)) + len(zones) > 1 else []
    verb, word = only.ACCESS.search(t), service_of(t)
    pairs = list(product(hosts, dict.fromkeys(z for _, z in zones)))
    what = f"{SERVICE_SAY[word]} của " if word else ""
    into = bool(verb) and verb.start() > zones[0][0]
    return [f"Chặn {_say(z)} truy cập {what}{h}" if into else f"Chặn {h} truy cập {what}{_say(z)}" for h, z in pairs] if len(pairs) <= 4 else []


def _check_extra(raw, t, net_only=False):
    """Câu tạo LAN / VLAN kèm việc khác thì yêu cầu tách câu; net_only: chỉ xét vế cấm ra Internet"""
    if len(raw) != len(t) or not positions(t, CREATE_WORDS) or not SEG_MADE_RE.search(raw):
        return
    at = _extra_at(raw, t)
    if not at:
        return
    made, said = _cut_extra(raw, at[0])
    kind = "VLAN" if re.search(r"(?<![a-z])vlan(?![a-z])", t) and not SUBNET_RE.search(t) else "LAN"
    if not (hosts_of(plain(made)) or SUBNET_RE.search(plain(made)) or re.search(r"vlan\s*\d", plain(made))):
        return
    if at[1] == "chặn" and TO_INTERNET.search(plain(said)):
        raise Unsure(ERR_EXTRA_NET.format(kind=kind, said=said), parts=[made])
    if net_only or at[1] == "chặn" and not only.ACCESS.search(plain(said)):
        return
    more = _extra_parts(at[1], made, said)
    raise Unsure((ERR_EXTRA if more else ERR_EXTRA_LATER).format(kind=kind, said=said), parts=[made, *more])


def _check_site_word(raw):
    """Câu ghi "chi nhánh số ..." mà không đọc ra số -> hỏi lại thay vì áp cho mọi chi nhánh"""
    m = SITE_ODD_RE.search(raw)
    if m:
        raise IntentError(ERR_SITE_ODD.format(said=m.group(0)))


def unmet(text, type_, params, topo):
    """Lỗi khi câu tạo LAN / VLAN ghi nơi chốn khác nơi các máy đang nối, hoặc ghi gateway khác gateway hệ thống đặt"""
    if type_ not in ("vlan", "lan"):
        return []
    raw = unicodedata.normalize("NFC", text or "")
    name = params.get("name")
    raw = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", lambda m: m.group(0) if AT_RE.search(raw[:m.start()]) else "_" * len(m.group(0)), raw, flags=re.I) if name else raw
    t, out = plain(raw), []
    kind = "VLAN" if type_ == "vlan" else "LAN"
    where = member_sites(type_, params, topo) if topo else {}
    if where:
        said = [(f"CN{int(m.group(1))}", {f"CN{int(m.group(1))}"}) for m in SITE_RE.finditer(t) if not re.match(r"[a-z_-]", t[m.end():])]
        said += [("trụ sở", {(topo.get("sdwan") or {}).get("hub")})] if positions(t, HUB_WORDS) else []
        said += places.named_at(raw, topo.get("places"))
        who = "; ".join(f"{', '.join(names)} ở {site_label(topo, code)}" for code, names in where.items())
        out += [ERR_ELSEWHERE.format(place=label, who=who, kind=kind) for label, codes in dict((a, b) for a, b in said).items() if not codes & set(where)]
    gw = GATEWAY_RE.search(t)
    if gw and type_ == "vlan":
        out.append(ERR_VLAN_GATEWAY.format(said=gw.group(1)))
    elif gw:
        try:
            own = lan_gateway(params).split("/")[0]
        except (ValueError, StopIteration):
            return out
        out += [ERR_LAN_GATEWAY.format(said=gw.group(1), own=own)] if gw.group(1) != own else []
    return out


def each_site(text, zones_only=True):
    """Câu kể nhiều nơi ("tại CN2 và CN3") cho một intent chỉ nhận một nơi -> các câu mỗi nơi một câu; None nếu không phải"""
    raw = unicodedata.normalize("NFC", text)
    t = plain(raw)
    if len(t) != len(raw) or PAIR_RE.search(t):
        return None
    lists = list(LIST_RE.finditer(t))
    access = bool(positions(t, ALLOW_WORDS)) or _is_ban(text)
    if len(lists) != 1 or (zones_only and not (access and zone_refs(t))) or (not zones_only and not PLACE_RE.search(t[:lists[0].start()])):
        return None
    m = lists[0]
    names = _site_names(m)
    return [raw[:m.start()] + n + raw[m.end():] for n in names] if len(names) > 1 else None


def guard(text, simple=False, removing=False):
    """Hỏi lại khi câu có loại trừ, khung giờ, số cổng lạ hoặc nhiều nơi; simple: xét cả câu SD-WAN, removing: câu gỡ bỏ"""
    asked = ask_exception(text)
    if asked:
        raise asked
    t = plain(unicodedata.normalize("NFC", text or ""))
    raw = unicodedata.normalize("NFC", text or "")
    _check_when(raw, t, order=not removing)
    _check_move(raw, t)
    _check_fixed(t)
    _check_extra(raw, t, net_only=removing)
    if removing:
        return
    _check_site_word(raw)
    _check_unit(raw)
    _check_levels(t)
    _check_service(raw, text, t)
    _check_wan(raw, text, t)
    parts = each_site(text)
    if parts is None and simple and any(positions(t, w) for w in WAN_WORDS.values()):
        parts = each_site(text, zones_only=False)
    if parts:
        raise Unsure("Mỗi intent loại này chỉ áp dụng cho một nơi, nên câu được tách thành mỗi nơi một câu.", parts=parts)


def guarded(text):
    """Câu có phần loại trừ hoặc khung giờ (hệ thống chưa làm được) không"""
    try:
        guard(text, removing=True)
    except IntentError:
        return True
    return False
