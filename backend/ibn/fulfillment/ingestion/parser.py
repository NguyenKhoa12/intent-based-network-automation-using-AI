import re
import unicodedata

from ..translation.services import SERVICES

EXAMPLES = [
    "Tạo VLAN 10 tên KeToan cho h1, h2",
    "Chặn h1 truy cập h3",
    "Tạo LAN KeToan 192.168.10.0/24 cho h1, h2",
    "Tạo LAN KyThuat 192.168.20.0/24 gồm 3 host mới, switch mới nối vào core1",
    "Thêm 2 host mới vào LAN KyThuat",
    "Xóa LAN KeToan",
    "Thoại tại CN2 đi MPLS, dự phòng LTE, trễ 100 ms",
    "Web tại mọi chi nhánh đi Internet, dự phòng LTE",
    "Thoại giữa CN2 và CN3 đi MPLS, dự phòng Internet",
    "Web tại CN3 chia tải MPLS và Internet, dự phòng LTE",
    "Giới hạn băng thông h1, h2 10 Mbps",
    "Bảo đảm tối thiểu 20 Mbps cho h1, ưu tiên cao",
    "Định tuyến giữa LAN KeToan và LAN KinhDoanh",
    "Định tuyến giữa VLAN 10 và VLAN 20",
    "Chặn LAN KeToan truy cập web của LAN KinhDoanh",
]
SHOWN_EXAMPLES = [x.replace("VLAN 10 tên KeToan", "VLAN 120 tên DuAn").replace("VLAN 10 và VLAN 20", "VLAN 120 và VLAN 130") for x in EXAMPLES]
SDWAN_EXAMPLE = '"Thoại tại CN2 đi MPLS, dự phòng LTE, trễ 100 ms"'
BALANCE_EXAMPLE = '"Web tại CN3 chia tải MPLS và Internet, dự phòng LTE"'
QOS_EXAMPLE = '"Giới hạn băng thông h1, h2 10 Mbps"'
ROUTE_EXAMPLE = '"Định tuyến giữa LAN KeToan và LAN KinhDoanh"'
ACL_EXAMPLE = '"Chặn LAN KeToan truy cập web của LAN KinhDoanh"'

ERR_LAN_DELETE = 'Ghi rõ tên LAN cần xóa, ví dụ: "Xóa LAN KeToan".'
ERR_LAN_ADD_NAME = 'Ghi rõ tên LAN, ví dụ: "Thêm 2 host mới vào LAN KeToan".'
ERR_LAN_ADD_WHAT = 'Ghi rõ thêm gì, ví dụ: "Thêm 2 host mới vào LAN KeToan" hoặc "Đưa h3 vào LAN KeToan".'
ERR_LAN_NAME = 'Cần tên LAN (viết liền), ví dụ: "Tạo LAN KeToan 192.168.10.0/24 cho h1, h2".'
ERR_LAN_SUBNET = 'Cần dải IP của LAN, ví dụ: "Tạo LAN KeToan 192.168.10.0/24 cho h1, h2".'
ERR_WAN = f"Cần nói đi đường WAN nào (MPLS, Internet hoặc LTE), ví dụ: {SDWAN_EXAMPLE}."
ERR_APP = ("Cần nói ứng dụng nào: thoại, họp video, ERP, web, sao lưu hoặc mọi lưu lượng, ví dụ: "
           f"{SDWAN_EXAMPLE} hoặc \"Mọi lưu lượng tại CN2 đi MPLS, dự phòng LTE\".")
ERR_BALANCE = f"Chia tải cần ít nhất hai đường (hoặc \"mọi đường\"), ví dụ: {BALANCE_EXAMPLE}."
ERR_TWO_WANS = ("Câu nhắc nhiều đường WAN ({wans}) mà không rõ cách dùng: muốn dùng cùng lúc thì ghi \"chia tải {a} và {b}\", "
                "muốn một đường chính, một đường dự phòng thì ghi \"đi {a}, dự phòng {b}\".")
ERR_QOS_RATE = (f"Cần mức băng thông tối đa / bảo đảm tối thiểu (Mbps) hoặc mức ưu tiên, ví dụ: {QOS_EXAMPLE} hoặc "
                "\"Bảo đảm tối thiểu 20 Mbps cho h1\".")
ERR_QOS_HOST = f"Cần host áp QoS, ví dụ: {QOS_EXAMPLE}."
ERR_ROUTE = f"Cần ít nhất hai LAN hoặc hai VLAN để định tuyến, ví dụ: {ROUTE_EXAMPLE} hoặc \"Định tuyến giữa VLAN 120 và VLAN 130\"."
ERR_ACL = f"Cần LAN / VLAN nguồn và đích, ví dụ: {ACL_EXAMPLE} hoặc \"Chặn VLAN 120 ssh sang VLAN 130\"."
ERR_UNKNOWN = ('Chưa hiểu câu này. Ví dụ: "Tạo LAN KeToan 192.168.10.0/24 cho h1, h2", "Tạo VLAN 120 cho h1, h2", '
               f'"Chặn h1 truy cập h3", {QOS_EXAMPLE}, {ROUTE_EXAMPLE} hoặc {ACL_EXAMPLE}.')
ERR_VLAN_ISOLATE = ("Các VLAN khác nhau vốn đã cách ly ở lớp 2 nên không cần intent cách ly VLAN. Muốn hai LAN liên lạc "
                    f"được với nhau thì dùng intent định tuyến, ví dụ {ROUTE_EXAMPLE}.")
ERR_ALLOW = "Trong LAN mọi host mặc định đã liên lạc được. Muốn bỏ chặn, hãy tắt hoặc xóa intent chặn tương ứng."
ERR_QOS = ("QoS áp cho host: giới hạn tối đa, bảo đảm tối thiểu hoặc ưu tiên cao / thấp, ví dụ "
           f"{QOS_EXAMPLE}, \"Bảo đảm tối thiểu 20 Mbps cho h1\", \"Ưu tiên lưu lượng của h1\". \"Tăng tốc độ\" hay QoS theo "
           "ứng dụng / cả LAN chưa hỗ trợ.")
ERR_MEASURE = "Đo băng thông là thao tác kiểm tra (Giám sát › Kiểm tra kết nối › iperf), không phải intent cấu hình."
ERR_ALLOW_SIDES = ('Câu cho phép cần một nguồn và một đích (phòng ban / vùng hoặc host), ví dụ "Cho phép Kế toán truy cập '
                   'Máy in", "Chỉ cho phép IT truy cập Camera" hoặc "Cho phép h57 truy cập h58".')
ERR_ALLOW_MANY = ('Mỗi intent cho phép chỉ nói một nguồn và một đích, ví dụ "Cho phép Khách truy cập Máy in tại CN3"; '
                  'nhiều cặp thì nhập lần lượt từng câu.')
ERR_ALLOW_SITES = ('Mỗi intent cho phép chỉ nói một nơi cho cả hai phía, ví dụ "Cho phép Kế toán truy cập Máy in tại CN2"; nhiều nơi thì '
                   'nhập mỗi nơi một câu.')
ERR_LAN_REMOVE = ('Hệ thống chưa có câu rút máy khỏi LAN / VLAN. Hãy sửa intent của LAN / VLAN đó (nút Sửa ở trang Intent) và viết lại '
                  'danh sách máy còn giữ, ví dụ "Tạo LAN KeToan 192.168.10.0/24 cho h1, h2". Muốn xóa cả LAN thì viết "Xóa LAN KeToan".')
ERR_BLOCK_MANY = ('Mỗi intent chặn chỉ nói một máy nguồn và một máy đích, ví dụ "Chặn h1 truy cập h3"; nhiều cặp thì nhập lần lượt '
                  "từng câu.")
ERR_PORT = ("Hệ thống không mở / đóng cổng dịch vụ theo số cổng trên từng máy (đó là tường lửa của máy, ngoài phạm vi intent "
            "mạng). Muốn cho một vùng dùng dịch vụ của vùng khác thì dùng intent cho phép, ví dụ \"Cho phép Khách truy cập web của "
            "DMZ\"; muốn cấm hai máy liên lạc thì dùng intent chặn, ví dụ \"Chặn h1 truy cập h3\".")
PORT_LIST_RE = re.compile(r"(?<![a-z0-9])(?:(?:cong|port)s?|tcp|udp)\s*(?:tcp|udp|so)?\s*[/:]?\s*(\d{1,5}(?:\s*(?:,|&|(?<![a-z])(?:va|and)(?![a-z]))\s*\d{1,5})*)"
                          r"(?![\d.])")
PORT_SERVICE = {n: k for k, s in SERVICES.items() for m in s["match"] if m.get("port")
                for n in range(int(m["port"].split("-")[0]), int(m["port"].split("-")[-1]) + 1)}
PORT_RE = re.compile(r"(^|[^a-z0-9])(mo|dong|open|close)\s+(cac\s+)?(cong|port)s?\s*(dich vu\s*|so\s*)?\d")
OUT_OF_SCOPE = (ERR_VLAN_ISOLATE, ERR_ALLOW, ERR_QOS, ERR_MEASURE, ERR_PORT, ERR_LAN_REMOVE)


class IntentError(ValueError):
    pass


def plain(s):
    """Bỏ dấu tiếng Việt, chữ thường: "Chặn" -> "chan"."""
    s = unicodedata.normalize("NFD", s)
    s = "".join(ch for ch in s if unicodedata.category(ch) != "Mn")
    return s.replace("đ", "d").replace("Đ", "D").lower()


def port_request(text):
    """Câu mở / đóng cổng dịch vụ theo số cổng ("Mở cổng 80 cho h2", "open port 443") -> True: ngoài phạm vi intent, từ chối trước khi gọi LLM"""
    return bool(PORT_RE.search(plain(text)))


def _has(t, words):
    """Câu có chứa một trong các từ (trọn từ) không"""
    return any(re.search(rf"(^|[^a-z0-9]){re.escape(w)}([^a-z0-9]|$)", t) for w in words)


BLOCK_WORDS = ["chan", "block", "deny", "cam", "ngan", "khong duoc", "khong the", "khong cho", "khong de", "cach ly", "co lap",
               "tu choi", "bit duong", "khong nen", "khong muon", "should not", "shouldn't",
               "isolate", "ngat ket noi", "ngat lien lac", "khoa duong", "khoa truy cap", "khoa ket noi", "prevent", "forbid", "disallow", "stop", "must not", "cannot"]
PLUG_RE = re.compile(r"(?<!\w)(?:cắm|cảm|cam\s+kết|cam\s+ket|cam(?=\s+(?:vào|vao|lên|len)\s+(?:switch\s+)?(?!h\d)[a-z]+[a-z0-9_-]*\d))(?!\w)\s*",
                     re.IGNORECASE)
DONT_RE = re.compile(r"(?<!\w)đừng(?!\w)|^\W*dung\s+(?:de|cho)\s+(?:may\s+|host\s+)?h?\d+\s+(?:\w+\s+){0,2}?"
                     r"(?:truy cap|ket noi|lien lac|ping|vao|toi|den|sang)", re.IGNORECASE)
ALLOW_WORDS = ["cho phep", "allow", "permit"]
ONLY_WORDS = ["chi cho phep", "chi duoc", "only allow", "chi allow", "duy nhat"]
ONLY_AFTER_RE = re.compile(r"(?<![a-z])(?:cho phep|allow|permit)\s+(?:chi(?:\s+(?:rieng|co|moi))?|rieng(?:\s+(?:chi|moi))?|only)\s+"
                           r"(?:(?:cac|nhung|nhan vien|nguoi dung|nguoi|nhom|bo phan|ban|thuoc|cua|may tinh|may(?!\s*(?:\d|in|chu)))\s+)*")
ALLOW_NEG = re.compile(r"(?<![a-z])(?:khong|chua|dung|cam)\s+(?:duoc\s+)?(?:cho phep|allow|permit)")
ZONE_WORDS = {
    "it": ["phong it", "it", "cntt", "cong nghe thong tin"],
    "hr": ["phong nhan su", "nhan su"],
    "acct": ["phong ke toan", "ke toan", "tai chinh"],
    "sales": ["phong kinh doanh", "kinh doanh", "ban hang"],
    "exec": ["ban giam doc", "giam doc", "lanh dao"],
    "voice": ["dien thoai ip", "thoai ip", "dien thoai", "voip"],
    "cctv": ["camera", "cctv"],
    "mgmt": ["may quan tri", "quan tri", "noc"],
    "print": ["may in"],
    "guest": ["wi-fi khach", "wifi khach", "khach"],
    "server": ["server farm", "may chu", "server"],
    "dmz": ["dmz"],
}
_ZONE_MASK = re.compile(r"(?<![a-z])(?:it nhat|khach hang)(?![a-z])")
_HEAD = r"(?:(?:phong ban|phong|bo phan|nhom|ban|cac may|may|v?lan|mang|cac)\s+)*"
FROM_RE = re.compile(rf"(?<![a-z])(?:tu|boi|from|by)\s+{_HEAD}$")
FOR_RE = re.compile(rf"(?<![a-z])(?:cho|danh cho|for)\s+{_HEAD}$")
GO_RE = re.compile(r"(?<![a-z])(?:truy cap|ket noi|lien lac|vao|toi|den|sang|dung|su dung|xem|ping|ssh|access|reach|use|connect|talk)(?![a-z])")
GATE_RE = re.compile(r"(?<![a-z])(?:cho phep|chi cho|chi de|khong cho|chan|cam|ngan|allows?|permits?|blocks?|den(?:y|ies))(?![a-z])")
OTHER_WORDS = ["bang thong", "bandwidth", "mbps", "toc do", "uu tien", "qos"]
QOS_WORDS = ["bang thong", "bandwidth", "mbps", "mb/s", "mbit/s", "gbps", "toc do", "qos", "rate limit", "gioi han",
             "han che", "khong che", "limit", "bop", "siet"]
QOS_UNSUPPORTED = ["tang toc", "tang bang thong", "tang toc do"]
PRIO_WORDS = ["uu tien", "priority", "prioritize", "prioritise"]
PRIO_LOW = ["uu tien thap", "low priority", "priority low", "ha uu tien", "giam uu tien", "muc uu tien thap", "uu tien kem",
            "ha muc uu tien", "giam muc uu tien", "ha do uu tien", "giam do uu tien"]
MIN_WORDS = ["dam bao", "bao dam", "toi thieu", "it nhat", "guarantee", "guaranteed", "minimum", "at least", "min",
             "cam ket"]
MAX_WORDS = ["toi da", "gioi han", "han che", "khong che", "khong qua", "max", "maximum", "limit", "cap", "xuong", "con"]
ACL_WORDS = ["chan", "block", "deny", "cam", "ngan", "khong duoc", "khong cho", "khong de", "ngat ket noi", "ngat lien lac", "khoa duong",
             "khoa truy cap", "khoa ket noi", "prevent", "forbid", "disallow", "stop", "must not", "cannot", "acl"]
SERVICE_WORDS = {
    "web": ["web", "http", "https", "trang web"], "ssh": ["ssh"], "telnet": ["telnet"], "ping": ["ping", "icmp"],
    "dns": ["dns"], "ftp": ["ftp"], "rdp": ["rdp", "remote desktop", "may tinh tu xa", "dieu khien tu xa"],
    "smb": ["smb", "chia se file", "file share", "share file"],
}
MEASURE_WORDS = ["do bang thong", "do toc do", "kiem tra bang thong", "kiem tra toc do", "iperf"]
RATE_RE = re.compile(r"(\d+(?:[.,]\d+)*)\s*(gbps|gbit/s|gb/s|gbit|gigabit|kbps|kbit/s|kb/s|kbit|kilobit|mbps|mbit/s|mb/s|mbit|megabit|m)(?![a-z])")
OLD_RATE_RE = re.compile(r"(?<![a-z])(?:tu|from)\s+(?:muc\s+)?\d+(?:[.,]\d+)*\s*(?:[gmk]?b(?:ps|it/s|/s|it)|m)?\s*(?=(?:xuong|len|con|thanh|sang|ve|down to|up to)(?![a-z]))")
ROUTE_WORDS = ["dinh tuyen", "thong tuyen", "route", "routing", "inter-vlan", "inter vlan", "lien vlan", "lien lac", "ket noi", "noi thong",
               "vao duoc", "thay nhau", "thay duoc", "qua lai", "trao doi", "thong nhau", "thong voi", "giao tiep", "truy cap", "cho phep", "allow", "di sang", "noi chuyen"]
ROUTE_STRONG = ["dinh tuyen", "thong tuyen", "routing", "inter-vlan", "inter vlan", "lien vlan"]
DELETE_WORDS = ["xoa", "delete", "remove", "go bo", "huy"]
ADD_WORDS = ["them", "add", "bo sung", "mo rong", "dua", "chuyen", "ket nap", "move"]
CREATE_WORDS = ["tao", "create", "lap", "dung"]

HOST_RE = re.compile(r"\bh(\d{1,6})\b")
_NOT_UNIT = r"(?!\d|[.,/]\d|\s*(?:mbps|mbit|mb/s|gbps|gbit|gb/s|ms\b|m\b|g\b|%))"
_HOST_AT = r"(?<![a-z0-9])(?:h|(?:host|may tinh|may|pc|client)\s*[-#]?\s*(?:so\s*)?)"
_LIST_MARK = r"(?:,|&|/|\+|\bva\b|\band\b|\bhoac\b|\bor\b)"
_NOT_COUNT = r"(?!\s*(?:new\s+)?(?:hosts?|may|thiet bi|pcs?|clients?|machines?|devices?)(?![a-z0-9]|\s*\d))"
HOST_LIST_RE = re.compile(rf"{_HOST_AT}(\d{{1,6}}){_NOT_UNIT}((?:\s*(?:{_LIST_MARK}\s*)*(?:h|(?:host|may|pc)\s*)\d{{1,6}}{_NOT_UNIT}|"
                          rf"\s*(?:{_LIST_MARK}\s*)+\d{{1,6}}{_NOT_UNIT}{_NOT_COUNT})*)")
HOST_RANGE_RE = re.compile(rf"{_HOST_AT}(\d{{1,6}})\s*(?:-|–|—|\.\.|den|toi|to)\s*(?:h|(?:host|may|pc)\s*)?(\d{{1,6}}){_NOT_UNIT}")
NUMBER_WORDS = {"mot": 1, "hai": 2, "ba": 3, "bon": 4, "tu": 4, "nam": 5, "sau": 6, "bay": 7, "tam": 8, "chin": 9,
                "muoi": 10, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                "nine": 9, "ten": 10}
_COUNT = rf"(\d{{1,2}}|{'|'.join(NUMBER_WORDS)})"
_UNIT = r"(?:hosts?|may tram|may tinh|may|thiet bi|pcs?|clients?|machines?|devices?)"
NEW_HOSTS_RE = re.compile(rf"(?<![a-z0-9.,/]){_COUNT}\s*(?:new\s+{_UNIT}|{_UNIT}\s*(?:moi|new))(?![a-z])")
REOPEN_RE = re.compile(r"(?<![a-z])(?:cho|de|mo|khoi phuc|noi lai|let|enable|restore)(?![a-z]).*(?<![a-z])(?:lien lac|noi chuyen|ket noi|"
                       r"truy cap|giao tiep|thay nhau|ping|talk|reach|connect|communicate)(?![a-z])")
NEG_RE = re.compile(r"(?<![a-z])(?:khong|chua|huy|(?<!tam )(?<!dong )(?<!kip )(?<!tuc )(?<!nhat )(?<!hien )(?<!lam )thoi|ngung|cat|ngat|tu choi|tach|cach|han che|not|never|no)(?![a-z])|n't")
NOT_STOP = r"(?<!tam )(?<!dong )(?<!kip )(?<!tuc )(?<!nhat )(?<!hien )(?<!lam )"
UNBLOCK_RE = re.compile(rf"(?<![a-z])(?:bo|go|go bo|huy|huy bo|ngung|{NOT_STOP}thoi|dung|het|remove|stop)\s+(?:viec\s+|lenh\s+)?(?:chan|cam|cach ly|blocking)(?![a-z])(?!\s+bien)"
                        r"|(?<![a-z])unblock(?![a-z])")
VLAN_TAG_RE = re.compile(r"(?<![a-z])(?:id|so|tag)\s*(?:la|:|=)?\s*(\d{1,5})(?![\d.])")
SOME_HOSTS_RE = re.compile(rf"(?<![a-z])(?:gom|co|voi|them|bo sung|add|with|and|va)\s+{_COUNT}\s*{_UNIT}(?![a-z0-9]|\s*(?:so\s*)?\d|\s+h\d)")
LAN_WORD_RE = re.compile(r"(?<!\w)LAN(?!\w)", re.IGNORECASE)
NET_WORD_RE = re.compile(r"(?<!\w)(?:mạng|mang|phân\s+đoạn|phan\s+doan)(?:\s+(?:mạng|mang|con|riêng|rieng|nội\s+bộ|noi\s+bo))*(?!\w)", re.IGNORECASE)
LAN_FILLER = {"moi", "new", "ten", "name", "la", "called", "named", "rieng", "con", "mang", "goi", "dat"}
LAN_STOP = {"gom", "cho", "voi", "vao", "va", "and", "with", "for", "to", "from", "on", "tai", "o", "dai", "subnet", "ip", "co", "nay",
            "khoi", "di", "nua", "tu", "duoc", "khong", "can", "them", "giup", "nhe", "using", "dung", "nao", "kia"}
DEPT_WORDS = {"phong", "nhom", "team", "department", "dept", "ban"}
_DEPT_RE = re.compile(r"(?<!\w)(?:phòng(?:\s+ban)?|phong(?:\s+ban)?|bộ\s+phận|bo\s+phan|nhóm|nhom|team|department|dept)\s+(.*)$", re.IGNORECASE)
_NAMED_RE = re.compile(r"(?<!\w)(?:tên|ten|named|called|name|gọi\s+là|goi\s+la|đặt\s+là|dat\s+la)(?!\w)\s*(?:(?:là|la|is)(?!\w)|[:=])?\s*"
                       r"[\"“']?([^\s,;:.()\"”'!?]+)", re.IGNORECASE)
_NOT_NAME = LAN_STOP | {"vlan", "lan", "so", "id", "cac", "may", "host", "thuoc", "la", "moi", "the", "phong", "nhom", "bo"}
VLAN_ID_RE = re.compile(r"(?<![a-z0-9])vlan\s*(?:(?:moi|new|rieng|so|id|la|number|tag|co(?=\s+(?:id|so))|:|#|=)\s*)*(\d{1,5})")
VLAN_LIST_RE = re.compile(r"(?<![a-z0-9])vlan\s*(\d{1,4})((?:\s*(?:,|&|va|and|voi)\s*(?:vlan\s*)?\d{1,4}(?![\d.]))+)")
LAN_DROP_RE = re.compile(r"(?<![a-z])(?<!toan )(?:xoa|huy|go|bo|dep|loai|thu hoi|giai tan|delete|remove|drop)\s+"
                         r"(?:(?:bo|het|toan bo|hoan toan|han|cai|intent|the|mang)\s+)*(?:lan|mang|phan doan)(?![a-z])"
                         r"|(?<![a-z])khong\s+(?:con\s+)?(?:can|dung|xai|su dung)(?:\s+\S+){0,3}\s+nua(?![a-z])")
INTO_LAN_RE = re.compile(r"(?<![a-z])(?:thuoc|vao|vo|sang|to|into|in|join|tham gia|gia nhap|nhap)\s+(?:(?:chung|cung|mang|the)\s+)*lan(?![a-z])")
LEAVE_RE = re.compile(r"(?<![a-z])(?:xoa|rut|bo|loai|go|dua|lay|tach|remove|take|delete|kick)\s+(?:bo\s+)?(?:(?:cac\s+)?(?:may|host|pc)\s+)?h?\d+[^.;]*?"
                      r"(?<![a-z])(?:khoi|from|out of)\s+(?:(?:mang|the)\s+)?v?lan(?![a-z])")
SEG_FROM_RE = re.compile(r"(?<![a-z])(?:truy cap|ket noi|vao|toi|den|access|reach)\s[^,;.]*?v?lan\s+\S+\s+(?:tu|from|by|boi)\s+(?:(?:cac may|may|mang)\s+)*v?lan(?![a-z])")
SUBNET_RE = re.compile(r"(\d{1,3}(?:\.\d{1,3}){3})\s*/\s*(\d{1,2})")
SWITCH_RE = re.compile(r"(?:noi vao|noi voi|noi len|noi toi|gan vao|cam vao|cam len|ket noi vao|dau vao|uplink|connect(?:ed)? to|attach(?:ed)? to|"
                       r"plugged into)\s+(?:switch\s+)?([a-z][a-z0-9_-]*?) ?(\d+)\b"
                       r"|(?<![a-z])switch\s+([a-z][a-z0-9_-]*?)(\d+)\b")
NEW_SWITCH_RE = re.compile(r"(?<![a-z])(?:(?:switch|sw)\s+(?:moi|new|rieng)|new\s+switch|(?:them|tao|lap|add|create)\s+(?:mot\s+|1\s+|a\s+)?"
                           r"(?:switch|sw))(?![a-z0-9]|\s+[a-z][a-z0-9_-]*\d)")
LAN_NAME_OK = re.compile(r"^[^\W\d][\w-]{0,29}$")

WAN_WORDS = {"mpls": ["mpls"], "internet": ["internet", "bang rong", "broadband"], "lte": ["lte", "4g", "5g", "di dong"]}
WAN_TYPES_ORDER = ("mpls", "internet", "lte")
APP_WORDS = {
    "voip": ["thoai", "voip", "goi dien", "dien thoai", "sip", "voice", "cuoc goi"],
    "video": ["video", "hop truc tuyen", "hop video", "hoi nghi truyen hinh", "zoom", "meeting"],
    "erp": ["erp", "nghiep vu", "sap"],
    "web": ["web", "http", "https", "luot web"],
    "backup": ["sao luu", "backup"],
    "all": ["moi luu luong", "tat ca luu luong", "toan bo luu luong", "all traffic", "moi ung dung", "luu luong mac dinh"],
}
SDWAN_WORDS = ["sdwan", "sd-wan", "sd wan"]
FALLBACK_WORDS = ["du phong", "fallback", "fall back", "neu loi", "khi loi", "neu mat", "khi mat", "neu hong", "khi hong"]
SWITCH_TO_WORDS = ["chuyen sang", "doi sang", "sang duong", "switch to", "failover to"]
BALANCE_WORDS = ["chia tai", "can bang tai", "load balance", "load-balance", "load balancing", "load sharing", "load share",
                 "ecmp", "dung dong thoi", "dong thoi", "song song", "gop bang thong", "cong don bang thong", "aggregate"]
ALL_LINKS_WORDS = ["moi duong", "tat ca cac duong", "tat ca duong", "ca ba duong", "moi duong wan", "moi ket noi wan",
                   "all links", "all paths", "every link"]
HUB_WORDS = ["tru so", "hq", "hub", "head office", "headquarter", "headquarters", "van phong chinh"]
BRANCHES_WORDS = ["giua cac chi nhanh", "giua moi chi nhanh", "giua tat ca chi nhanh", "giua tat ca cac chi nhanh",
                  "cac chi nhanh voi nhau", "chi nhanh voi chi nhanh", "chi nhanh voi nhau", "chi nhanh khac",
                  "between branches", "branch to branch", "branch-to-branch", "spoke to spoke", "spoke-to-spoke"]
ALL_SITES_WORDS = ["moi site", "tat ca cac site", "tat ca site", "cac site", "site khac", "toan mang", "full mesh",
                   "full-mesh", "moi noi", "all sites", "every site", "any site"]
ANY_BRANCH_WORDS = ["moi chi nhanh", "tat ca chi nhanh", "tat ca cac chi nhanh", "cac chi nhanh", "all branches",
                    "every branch"]
HUB = "*hub"
COND_RE = re.compile(r"(?<![a-z])(?:neu|khi|truong hop|phong khi|if|when|in case)(?![a-z])[^.;]{0,60}?(?<![a-z])(thi|then)(?![a-z])")
BROKEN_RE = re.compile(r"(?<![a-z])(?:rot(?:\s+mang)?|nghen|hong|loi|dut|su co|down|chap chon|qua tai|khong dat|(?:mat|hong|dut)\s+(?:duong\s+|ket noi\s+)?"
                       r"(?:mpls|internet|lte|4g|5g|no))\s+(thi)(?![a-z])")
FB_NAMED_RE = re.compile(r"(?<![a-z])(mpls|internet|bang rong|broadband|lte|4g|5g|di dong)"
                         r"(?:\s+(?:lam|la|de)\s+(?:duong\s+)?du phong|\s+du phong(?=\s*(?:$|[,.;!]))|\s+as\s+(?:a\s+|the\s+)?(?:backup|fallback)"
                         r"|\s+(?:lam|la)\s+(?:duong\s+)?phu(?![a-z]))")
SITE_NOT_NAMES = {"khac", "nao", "nay", "kia", "chia", "di", "dung", "voi", "va", "deu", "cung", "con", "lai", "la", "co",
                  "trong", "cua", "tu", "toi", "den", "sang", "ve", "and", "with", "to", "via", "use", "uses"}
SITE_PLURAL = ("moi", "cac", "tat ca", "nhung", "hai", "every", "all", "any")
SITE_RE = re.compile(r"(?<![a-z0-9])(?:cn|chi nhanh|branch)\s*-?\s*(\d{1,3})(?![0-9])")
SITE_NAME_RE = re.compile(r"(?<![a-z0-9])site\s+([a-z][a-z0-9_-]{0,31})")
SITE_NUMBERS = {"một": 1, "mot": 1, "nhất": 1, "nhat": 1, "hai": 2, "ba": 3, "bốn": 4, "bon": 4, "tư": 4, "tu": 4, "năm": 5, "nam": 5, "sáu": 6, "sau": 6,
                "bảy": 7, "bẩy": 7, "bay": 7, "tám": 8, "tam": 8, "chín": 9, "chin": 9, "mười": 10, "muoi": 10,
                "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10}
_COUNTED = "|".join(sorted(SITE_NUMBERS, key=len, reverse=True))
_COUNTED_ALONE = "|".join(w for w in sorted(SITE_NUMBERS, key=len, reverse=True) if w not in ("nhất", "nhat", "tư", "tu", "nam", "sau"))
_AFTER_SITE = (r"(?=\s*(?:$|[,.;:!?)]|(?:và|va|hoặc|hoac|với|voi|đi|di|dùng|dung|qua|chạy|chay|tới|toi|đến|den|sang|truy|vào|vao|ra|chia|dự|du|ưu|uu|phải|phai|nên|nen|"
               r"cần|can|bị|bi|thì|thi|của|cua|được|duoc|không|khong|chỉ|chi|luôn|luon|đang|dang|có|co|and|or|via|over|to|use|uses|go|goes)(?!\w)))")
_BRANCH = r"(?:chi\s+nhánh|chi\s+nhanh|branch)"
SITE_SAID_RE = re.compile(rf"(?<!\w)(?:{_BRANCH}|cn)\s+(?:(?:số|so|thứ|thu|no\.?|number)\s+|#\s*)(?P<numbered>\d{{1,3}}|(?:{_COUNTED})(?!\s+(?:{_COUNTED}|lăm|lam|mươi)(?!\w)))(?!\w)"
                          rf"|(?<!\w){_BRANCH}\s+(?P<alone>{_COUNTED_ALONE})(?!\w){_AFTER_SITE}", re.I)
SITE_MORE_RE = re.compile(rf"(?<!\w)((?:{_BRANCH}\s*-?\s*|cn\s*-?\s*)\d{{1,3}})(\s*(?:,|&|(?<!\w)(?:và|va|hoặc|hoac|and|or)(?!\w))\s*)(?:(?:số|so|thứ|thu)\s+)?"
                          rf"(\d{{1,3}}|{_COUNTED_ALONE})(?!\w|[.,]\d){_AFTER_SITE}", re.I)
SITE_ODD_RE = re.compile(r"(?<!\w)(?:chi\s+nhánh|cn)\s+(?:số|thứ)\s+[^\W\d_]+(?:\s+[^\W\d_]+)?", re.I)
_FILL = (r"[\s:=<≤]*(?:(?:duoi|toi da|khong qua|khong vuot qua|khong duoc vuot qua|khong duoc qua|khong duoc vuot|khong (?:lon|cao|nhieu) hon|nho hon|it hon|thap hon|be hon|"
         r"max|la|o muc|duoi muc|muc|trong khoang|trong vong|trong|vuot qua|vuot|qua|tren|exceeds?|over|above|under|below|at most|no more than|up to|(?:less|lower|smaller) than)[\s:=<≤]*)*")
_NUM = r"(\d+(?:[.,]\d+)?)"
_TIME = r"(?:\s*(ms|msecs?|mili\s?giay|milliseconds?|s|secs?|seconds?|giay)(?![a-z0-9]))?"
SLA_RE = {
    "latency": re.compile(rf"(?<![a-z])(?:do tre|tre|latency|delay|rtt){_FILL}{_NUM}{_TIME}"),
    "jitter": re.compile(rf"(?<![a-z])jitter{_FILL}{_NUM}{_TIME}"),
    "loss": re.compile(rf"(?<![a-z])(?:ty le mat goi|mat goi|packet loss|loss){_FILL}{_NUM}"),
}
SECOND_WORDS = ("s", "sec", "secs", "second", "seconds", "giay")
_WAN_SAID = "(?:" + "|".join(sorted((re.escape(w) for words in WAN_WORDS.values() for w in words), key=len, reverse=True)) + ")"
_ROAD = r"(?:(?:duong|mang)\s+)?"
USED_PATH_RE = re.compile(rf"(?<![a-z])(?:dang|hien(?:\s+(?:tai|nay|gio|dang))?|truoc(?:\s+(?:day|gio|nay))|lau nay|von|currently|now)\s+(?:dang\s+|duoc\s+)?"
                          rf"(?:di|dung|chay|qua|su dung|o|tren|using|on|via|over)\s+(?:qua\s+|tren\s+|bang\s+)?{_ROAD}({_WAN_SAID})(?![a-z0-9])")
MOVE_PATH_RE = re.compile(r"(?<![a-z])(?:(?:chuyen|doi|thay)(?:\s+(?:han|het|lai|luon))?\s+(?:sang|qua|ve|thanh|bang)|sang(?=\s+duong)|(?:switch|move|change)(?:\s+it)?\s+(?:over\s+)?to)(?![a-z])")
FROM_PATH_RE = re.compile(rf"(?<![a-z])(?:tu|from)\s+{_ROAD}({_WAN_SAID})\s+(?:(?:chuyen|doi)\s+)?(?:sang|qua|ve|thanh|to)\s+{_ROAD}{_WAN_SAID}(?![a-z0-9])")
IF_RE = re.compile(r"(?<![a-z])(?:neu|khi|luc|thi|if|when|once|then|du phong)(?![a-z])")
FAULT_END_RE = re.compile(r"(?<![a-z])(?:loi|hong|rot|dut|nghen|su co|down|mat|mat ket noi)\s*$")


def site_numbers(text):
    """Đổi cách nói "chi nhánh số 2", "chi nhánh thứ hai", "chi nhánh hai và ba" thành "CN2", "CN2 và CN3"; câu khác giữ nguyên"""
    out = SITE_SAID_RE.sub(lambda m: f"CN{_counted(m.group('numbered') or m.group('alone'))}", text or "")
    while True:
        more = SITE_MORE_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}CN{_counted(m.group(3))}", out, count=1)
        if more == out:
            return out
        out = more


def _counted(word):
    """Số thứ tự viết bằng chữ số hoặc bằng chữ -> số"""
    return int(word) if word.isdigit() else SITE_NUMBERS[word.lower()]


def sla_of(t):
    """Ngưỡng SLA câu (đã bỏ dấu) nói rõ, độ trễ và jitter đổi về ms: {"latency": 60.0, "jitter": 10.0}"""
    out = {}
    for k, rx in SLA_RE.items():
        m = rx.search(t)
        if m:
            v = float(m.group(1).replace(",", "."))
            out[k] = round(v * 1000, 3) if k != "loss" and m.group(2) in SECOND_WORDS else v
    return out


def _conditional(t, start, end):
    """Đoạn câu [start, end) tới hết vế có nói điều kiện ("khi lỗi thì", "nếu") không"""
    stop = re.search(r"[,.;]", t[end:])
    return bool(IF_RE.search(t[start:end + stop.start() if stop else len(t)]))


def left_paths(t):
    """Vị trí các đường WAN mà câu nói là đang dùng và sẽ rời đi ("đang đi MPLS, chuyển sang Internet")"""
    out = set()
    for m in USED_PATH_RE.finditer(t):
        move = MOVE_PATH_RE.search(t, m.end())
        if move and not _conditional(t, m.end(), move.end()) and not FAULT_END_RE.search(t[m.end():move.start()]) \
                and re.search(rf"(?<![a-z0-9]){_WAN_SAID}(?![a-z0-9])", t[move.end():]):
            out.add(m.start(1))
    for m in FROM_PATH_RE.finditer(t):
        head = max(t.rfind(c, 0, m.start()) for c in ",.;")
        if not _conditional(t, head + 1, m.end()):
            out.add(m.start(1))
    return out


def _dept_name(rest):
    """Tên phòng / nhóm đứng đầu rest: một chữ giữ nguyên, nhiều chữ thì viết liền không dấu ("kế toán gồm h1" -> KeToan)"""
    words = []
    for token in re.split(r"\s+", rest.strip())[:4]:
        w = token.strip("\"“”'(),;:.!?")
        if re.match(r"(?:ap dung|bao gom|danh cho|danh rieng)(?![a-z])", plain(rest.strip()[rest.strip().find(token):])):
            break
        if not w or plain(w) in _NOT_NAME or not LAN_NAME_OK.match(w) or HOST_RE.fullmatch(plain(w)):
            break
        words.append(w)
        if token[-1] in ",;:." or len(words) == 3:
            break
    if len(words) < 2 or any(c.isupper() for c in words[0][1:]):
        return words[0] if words else None
    return "".join(plain(w).capitalize() for w in words)


def _name_after(rest):
    """Tên LAN đứng đầu rest: bỏ qua từ đệm ("mới", "tên", "cho phòng"), gặp từ nối ("gồm", "cho h1") thì không có tên"""
    tokens = [x for x in re.split(r"[\s,;]+", rest.strip()) if x]
    for i, token in enumerate(tokens):
        token = token.strip("\"“”'().:!?")
        p = plain(token)
        after = plain(tokens[i + 1]) if i + 1 < len(tokens) else ""
        if not token or p in LAN_FILLER or (p in ("cho", "cua", "for") and (after in DEPT_WORDS or after == "bo")):
            continue
        if p in DEPT_WORDS or (p == "bo" and after == "phan"):
            m = _DEPT_RE.search(" ".join(tokens[i:]))
            return _dept_name(m.group(1)) if m else None
        return token if LAN_NAME_OK.match(token) and p not in LAN_STOP and p not in ("lan", "vlan") else None
    return None


def said_name(text):
    """Tên câu nói rõ: "tên X", "đặt tên là X", "gọi là X", "named X", "called X"; không có thì None"""
    for m in _NAMED_RE.finditer(text):
        if plain(m.group(1)) not in _NOT_NAME and not HOST_RE.fullmatch(plain(m.group(1))):
            return m.group(1)
    return None


def _lan_name(text):
    """Tên LAN: chữ ngay sau "LAN", không có thì tên nói rõ trong câu, rồi tới chữ sau "mạng", "phân đoạn mạng"."""
    m = LAN_WORD_RE.search(text)
    name = _name_after(text[m.end():]) if m else None
    if name:
        return name
    named = said_name(text)
    if named and LAN_NAME_OK.match(named):
        return named
    m = NET_WORD_RE.search(text)
    name = _name_after(text[m.end():]) if m else None
    dept = _DEPT_RE.search(text) if not name else None
    return name or (_dept_name(dept.group(1)) if dept else None)


def vlan_name(text):
    """Tên VLAN câu nói tới: tên nói rõ, tên trong ngoặc sau số VLAN, hoặc tên phòng / nhóm; không có thì chuỗi rỗng"""
    m = re.search(r"vlan\s*\d{1,4}\s*\(\s*([^\s()]+)\s*\)", text, re.IGNORECASE)
    name = said_name(text) or (m.group(1) if m else None)
    if not name:
        m = _DEPT_RE.search(text)
        name = _dept_name(m.group(1)) if m else None
    return name or ""


def hosts_of(t, ranges=True):
    """Các máy câu (đã bỏ dấu) nhắc tới theo thứ tự: h4, máy 4, "PC 4, 5 và 6"; ranges thì trải cả "h1 đến h4"."""
    hits, spans = [], []
    for m in HOST_RANGE_RE.finditer(t) if ranges else ():
        a, b = int(m.group(1)), int(m.group(2))
        if a < b <= a + 64:
            spans.append(m.span())
            hits += [(m.start(), n) for n in range(a, b + 1)]
    for m in HOST_LIST_RE.finditer(t):
        nums = [int(m.group(1))] + [int(x) for x in re.findall(r"\d+", m.group(2))]
        hits += [(m.start(), n) for n in nums]
    return list(dict.fromkeys(f"h{n}" for _, n in sorted(hits, key=lambda x: x[0])))


def new_hosts_of(t, hosts=()):
    """Số máy mới câu (đã bỏ dấu) nói tới, số viết bằng chữ cũng nhận; không nói thì 0"""
    m = NEW_HOSTS_RE.search(t) or (None if hosts else SOME_HOSTS_RE.search(t))
    return 0 if not m else int(m.group(1)) if m.group(1).isdigit() else NUMBER_WORDS[m.group(1)]


def switch_of(t):
    """Switch câu (đã bỏ dấu) nói nối vào; không nói thì None"""
    m = SWITCH_RE.search(t)
    return (m.group(1) or m.group(3)) + (m.group(2) or m.group(4)) if m else None


def _ban_text(text):
    """Câu bỏ dấu để tìm từ cấm: "cắm vào switch" và "cam kết" không bị đọc nhầm thành "cấm"."""
    return plain(PLUG_RE.sub("noi ", unicodedata.normalize("NFC", text)))


def forbids(text, words=BLOCK_WORDS):
    """Câu có ý cấm / chặn không, kể cả "đừng ..." (có dấu, vì "dùng cho" bỏ dấu cũng thành "dung cho")"""
    return _has(_ban_text(text), words) or bool(DONT_RE.search(unicodedata.normalize("NFC", text)))


def leave_request(text):
    """Câu rút một máy khỏi LAN / VLAN ("Đưa h3 ra khỏi LAN DuAn") -> True: chưa hỗ trợ, không được hiểu thành xóa cả LAN"""
    return bool(LEAVE_RE.search(plain(text)))


def refused_early(text):
    """Câu chắc chắn chưa hỗ trợ (mở cổng, rút máy khỏi LAN, bỏ chặn) -> câu giải thích, khỏi hỏi LLM; không phải thì None"""
    if port_request(text):
        return ERR_PORT
    if leave_request(text):
        return ERR_LAN_REMOVE
    return ERR_ALLOW if UNBLOCK_RE.search(_ban_text(text)) else None


def lan_name_of(text):
    """Tên LAN câu nói tới (sau chữ "LAN", "tên", "mạng"); không có hoặc sai khuôn thì None"""
    name = _lan_name(unicodedata.normalize("NFC", text))
    return name if name and LAN_NAME_OK.match(name) else None


def lan_names(text):
    """Mọi tên LAN trong câu (sau mỗi chữ "LAN"), không trùng, theo thứ tự xuất hiện."""
    out = []
    for m in re.finditer(r"\bLAN\b", text, re.IGNORECASE):
        name = _name_after(text[m.end():])
        if name and name.casefold() not in {x.casefold() for x in out}:
            out.append(name)
    return out


def _mbps(number, unit):
    """Số và đơn vị viết trong câu -> Mbps: "1.000 Mbps" là một nghìn, "1,5 Gbps" là một phẩy năm"""
    grouped = re.fullmatch(r"[1-9]\d{0,2}(?:[.,]\d{3})+", number) and not unit.startswith("g")
    parts = re.split(r"[.,]", number)
    v = float("".join(parts)) if grouped or len(parts) > 2 else float(".".join(parts))
    return v * 1000 if unit.startswith("g") else v / 1000 if unit.startswith("k") else v


def rate_of(t):
    """Mức băng thông (Mbps) trong câu đã bỏ dấu; Gbps, Kbps đổi ra Mbps; "từ 20 xuống 10 Mbps" lấy mức mới"""
    m = RATE_RE.search(OLD_RATE_RE.sub(" ", t))
    return _mbps(m.group(1), m.group(2)) if m else None


def said_rate(t, words):
    """Cụm từ chỉ mức băng thông (bộ học máy đánh dấu) -> Mbps theo đơn vị viết trong câu; None nếu là mức cũ của câu đổi mức hoặc không có số"""
    m = re.search(r"\d+(?:[.,]\d+)*", plain(" ".join(words))) if words else None
    if not m:
        return None
    now = {x.group(1): x.group(2) for x in RATE_RE.finditer(OLD_RATE_RE.sub(" ", t))}
    if m.group() in now or not RATE_RE.search(t):
        return _mbps(m.group(), now.get(m.group(), "m"))
    old = {x.group(1) for x in RATE_RE.finditer(t)} | {n for x in OLD_RATE_RE.finditer(t) for n in re.findall(r"\d+(?:[.,]\d+)*", x.group())}
    return None if m.group() in old else _mbps(m.group(), "m")


def positions(t, words):
    """Vị trí xuất hiện của các từ (trọn từ) trong câu"""
    return [m.start() for w in words for m in re.finditer(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", t)]


def zone_refs(t):
    """Các vùng (phòng ban, Server Farm, DMZ...) câu đã bỏ dấu nhắc tới -> [(vị trí, khóa vùng)], cụm dài khớp trước"""
    t = _ZONE_MASK.sub(lambda m: " " * len(m.group(0)), t)
    taken, out = [], []
    for w, k in sorted(((w, k) for k, ws in ZONE_WORDS.items() for w in ws), key=lambda x: -len(x[0])):
        for m in re.finditer(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", t):
            if not any(a < m.end() and m.start() < b for a, b in taken):
                taken.append((m.start(), m.end()))
                out.append((m.start(), k))
    return sorted(out)


def target_first(t, a, b):
    """Câu (đã bỏ dấu) nêu đích trước nguồn không: "truy cập Máy in từ phòng Kế toán", "Máy in chỉ cho phép Kế toán vào"; a, b: vị trí hai phía"""
    before, between, after = t[:a], t[a:b], t[b:]
    if FROM_RE.search(between):
        return True
    if FOR_RE.search(between) and GO_RE.search(before) and not GO_RE.search(between):
        return True
    return bool(GATE_RE.search(between) and not GATE_RE.search(before) and not GO_RE.search(between) and GO_RE.search(after))


def only_side(t):
    """Phòng ban / máy đứng ngay sau "cho phép chỉ", "cho phép riêng", "allow only" của câu đã bỏ dấu; không có thì None"""
    m = ONLY_AFTER_RE.search(t)
    if not m:
        return None
    spots = zone_refs(t) + [(x.start(), f"h{x.group(1)}") for x in HOST_RE.finditer(t)]
    return next((ref for pos, ref in spots if pos == m.end()), None)


def _parse_allow(t):
    """Câu "cho phép / chỉ cho phép" giữa hai vùng hoặc host -> ("allow", params); None nếu câu không phải dạng này"""
    if not _has(t, ALLOW_WORDS) or ALLOW_NEG.search(t) or _has(t, DELETE_WORDS) or _has(t, QOS_WORDS) or RATE_RE.search(t):
        return None
    zones = zone_refs(t)
    if not zones:
        return None
    spots = {}
    for pos, ref in sorted(zones + [(m.start(), f"h{m.group(1)}") for m in HOST_RE.finditer(t)]):
        spots.setdefault(ref, pos)
    refs = list(spots)
    if len(refs) < 2:
        raise IntentError(ERR_ALLOW_SIDES)
    if len(refs) > 2:
        raise IntentError(ERR_ALLOW_MANY)
    if target_first(t, spots[refs[0]], spots[refs[1]]):
        refs.reverse()
    where = {f"CN{int(m.group(1))}" for m in SITE_RE.finditer(t)} | ({HUB} if _has(t, HUB_WORDS) else set())
    if len(where) > 1:
        raise IntentError(ERR_ALLOW_SITES)
    return "allow", {"src": refs[0], "dst": refs[1], "site": next(iter(where), None), "service": service_of(t), "only": _has(t, ONLY_WORDS) or only_side(t) == refs[0] and not FOR_RE.search(t[slice(*sorted((spots[refs[0]], spots[refs[1]])))])}


def allow_intent(text):
    """Câu cho phép có nhắc phòng ban / vùng -> ("allow", params); None nếu không phải (câu cho phép giữa hai host vẫn là ngoài phạm vi)"""
    t = plain(text)
    if re.search(r"vlan\s*\d|\blan\b", t) or SUBNET_RE.search(t):
        return None
    return _parse_allow(t)


def seg_refs(text):
    """Các phân đoạn câu nhắc tới theo thứ tự: [("lan", tên) | ("vlan", số)] — "LAN KeToan", "VLAN 20"."""
    out = []
    for m in re.finditer(r"\b(V?LAN)\b\s*", text, re.IGNORECASE):
        if m.group(1).upper() == "VLAN":
            n = re.match(r"(?:id\s*|số\s*|so\s*|#\s*)?(\d{1,4})\b", text[m.end():], re.IGNORECASE)
            if n:
                out.append((m.start(), "vlan", int(n.group(1))))
        else:
            name = _name_after(text[m.end():])
            if name:
                out.append((m.start(), "lan", name))
    seen, refs = set(), []
    for _, k, v in sorted(out, key=lambda x: x[0]):
        key = (k, v.casefold() if isinstance(v, str) else v)
        if key not in seen:
            seen.add(key)
            refs.append((k, v))
    return refs


def service_of(t):
    """Dịch vụ câu (đã bỏ dấu) nhắc tới cho ACL; không nói -> None (mọi lưu lượng)."""
    hits = sorted((pos, k) for k, words in SERVICE_WORDS.items() for pos in positions(t, words))
    return hits[0][1] if hits else next((k for _, k in port_service(t) if k), None)


def port_service(t):
    """Các số cổng câu (đã bỏ dấu) nói tới ("cổng 22", "port 80, 443") -> [(số cổng, dịch vụ tương ứng | None)]"""
    out = []
    for m in PORT_LIST_RE.finditer(t):
        out += [(int(n), PORT_SERVICE.get(int(n))) for n in re.findall(r"\d+", m.group(1))]
    return out


def priority_of(t):
    """Mức ưu tiên câu (đã bỏ dấu) nói: "low" khi nói ưu tiên thấp, "high" khi nói ưu tiên, None nếu không nói."""
    if _has(t, PRIO_LOW) or re.search(r"(?<![a-z])(?:uu tien|priority)\s*(?:la|:)?\s*(?:thap|low)(?![a-z])"
                                      r"|(?<![a-z])(?:ha|giam)\s[^,;.]{0,20}uu tien(?![a-z])", t):
        return "low"
    return "high" if _has(t, PRIO_WORDS) else None


def qos_rates(t):
    """(tối đa, bảo đảm tối thiểu) theo Mbps từ câu đã bỏ dấu; câu đổi mức ("từ 20 xuống 10 Mbps") chỉ lấy mức mới"""
    rate = low = None
    t = OLD_RATE_RE.sub(" ", t)
    for m in RATE_RE.finditer(t):
        v = _mbps(m.group(1), m.group(2))
        before = t[max(0, m.start() - 40):m.start()]
        near_min = max(positions(before, MIN_WORDS), default=-1)
        near_max = max(positions(before, MAX_WORDS), default=-1)
        if near_min > near_max:
            low = low if low is not None else v
        else:
            rate = rate if rate is not None else v
    return rate, low


def sdwan_sites(t):
    """Các site câu (đã bỏ dấu) nhắc tới theo thứ tự, không trùng: "CN2", tên viết sau chữ "site" (viết HOA)"""
    hits = [(m.start(), f"CN{int(m.group(1))}") for m in SITE_RE.finditer(t)]
    hits += [(m.start(), m.group(1).upper()) for m in SITE_NAME_RE.finditer(t)
             if m.group(1) not in SITE_NOT_NAMES and not t[:m.start()].rstrip().endswith(SITE_PLURAL)]
    hits += [(pos, HUB) for pos in positions(t, HUB_WORDS)]
    return list(dict.fromkeys(n for _, n in sorted(hits)))


def sdwan_scope(t):
    """Phạm vi của chính sách SD-WAN từ câu đã bỏ dấu -> (site, peer) như intent sdwan: peer None = trụ sở"""
    names = sdwan_sites(t)
    sites = [n for n in names if n != HUB]
    hub = HUB in names
    every = _has(t, ALL_SITES_WORDS)
    among = _has(t, BRANCHES_WORDS)
    if len(sites) >= 2:
        return sites[0], sites[1]
    if len(sites) == 1:
        s = sites[0]
        if every:
            return s, "all"
        if hub:
            return s, None
        if among:
            return s, "branches"
        if _has(t, ANY_BRANCH_WORDS):
            return None, s
        return s, None
    if every:
        return None, "all"
    if hub:
        return None, None
    if among:
        return None, "branches"
    return None, None


def _wan_of(word):
    """Từ -> mã đường WAN"""
    return next((k for k, words in WAN_WORDS.items() if word in words), None)


def _parse_sdwan(t):
    """Câu chọn đường WAN theo ứng dụng -> params của intent sdwan (SLA chưa nói thì để None, bước chuẩn hóa điền)."""
    gone = left_paths(t)
    wans = sorted((pos, w) for w, words in WAN_WORDS.items() for pos in positions(t, words) if pos not in gone)
    balance_mode = _has(t, BALANCE_WORDS)
    all_links = balance_mode and _has(t, ALL_LINKS_WORDS)
    if not wans and not all_links:
        raise IntentError(ERR_WAN)
    first = wans[0][0] if wans else 0
    said = positions(t, FALLBACK_WORDS)
    cands = said + [m.start(1) for rx in (COND_RE, BROKEN_RE) for m in rx.finditer(t)] + [x for x in positions(t, SWITCH_TO_WORDS) if x > first]
    cands = sorted(c for c in cands if any(pos > c for pos, _ in wans))
    fb = cands[0] if cands else None
    named = FB_NAMED_RE.search(t) if fb is None else None
    if named:
        before = list(dict.fromkeys(w for pos, w in wans if pos < named.start()))
        after = [_wan_of(named.group(1))]
    else:
        if said and fb is None:
            raise IntentError(f"Ghi rõ đường dự phòng, ví dụ: {SDWAN_EXAMPLE}.")
        before = list(dict.fromkeys(w for pos, w in wans if fb is None or pos < fb))
        after = [w for pos, w in wans if fb is not None and pos > fb]
    if balance_mode:
        group = [w for w in WAN_TYPES_ORDER if w != (after[0] if after else None)] if all_links else before
        if len(group) < 2:
            raise IntentError(ERR_BALANCE)
        preferred, balance = group[0], group[1:]
    else:
        if not before:
            raise IntentError(f"Cần đường ưu tiên trước đường dự phòng, ví dụ: {SDWAN_EXAMPLE}.")
        if len(before) > 1 and fb is None and not named:
            labels = {"mpls": "MPLS", "internet": "Internet", "lte": "LTE"}
            raise IntentError(ERR_TWO_WANS.format(wans=", ".join(labels[w] for w in before), a=labels[before[0]],
                                                  b=labels[before[1]]))
        preferred, balance = before[0], []
    fallback = next((w for w in after if w != preferred and w not in balance), None)
    app = next((a for a, words in APP_WORDS.items() if positions(t, words)), None)
    if app is None:
        raise IntentError(ERR_APP)
    site, peer = sdwan_scope(t)
    sla = {**dict.fromkeys(SLA_RE), **sla_of(t)}
    return "sdwan", {"app": app, "site": site, "peer": peer, "preferred": preferred, "balance": balance,
                     "fallback": fallback, "sla": sla}


def parse(text):
    """Câu intent -> (type, params)."""
    text = unicodedata.normalize("NFC", text)
    t = plain(text)
    pair, hosts = hosts_of(t, ranges=False), hosts_of(t)
    vlan_ids = [int(x) for x in VLAN_ID_RE.findall(t)]
    if not vlan_ids and _has(t, ["vlan"]):
        vlan_ids = [int(x) for x in VLAN_TAG_RE.findall(t)[:1]]
    banned, has_lan = forbids(text), bool(LAN_WORD_RE.search(text))
    allowed = allow_intent(text)
    if allowed:
        return allowed
    if port_request(text):
        raise IntentError(ERR_PORT)
    if leave_request(text):
        raise IntentError(ERR_LAN_REMOVE)
    if UNBLOCK_RE.search(_ban_text(text)):
        raise IntentError(ERR_ALLOW)

    wan_words = [w for words in WAN_WORDS.values() for w in words] + SDWAN_WORDS
    if (_has(t, wan_words) or (_has(t, BALANCE_WORDS) and _has(t, ALL_LINKS_WORDS))) and not hosts and not vlan_ids \
            and not has_lan:
        return _parse_sdwan(t)

    prio = priority_of(t)
    if (_has(t, QOS_WORDS) or (hosts and _has(t, QOS_UNSUPPORTED)) or RATE_RE.search(t) or (hosts and (prio or (_has(t, MIN_WORDS) and rate_of(t) is not None)))) \
            and not SUBNET_RE.search(t) and not seg_refs(text):
        if _has(t, MEASURE_WORDS):
            raise IntentError(ERR_MEASURE)
        if _has(t, QOS_UNSUPPORTED):
            raise IntentError(ERR_QOS)
        rate, low = qos_rates(t)
        if hosts and (rate is not None or low is not None or prio):
            return "qos", {"hosts": hosts, "rate": rate, "min": low, "priority": prio}
        if hosts:
            raise IntentError(ERR_QOS_RATE)
        if rate is not None or low is not None:
            raise IntentError(ERR_QOS_HOST)
        raise IntentError(ERR_QOS)

    names = lan_names(text)
    vlan_ids += [int(x) for m in VLAN_LIST_RE.finditer(t) if _has(t, ROUTE_WORDS) for x in re.findall(r"\d+", m.group(2))]
    segs = len(names) + len(dict.fromkeys(vlan_ids))
    if (_has(t, ROUTE_WORDS) and segs >= 2 and not SUBNET_RE.search(t) and not hosts
            and not banned and not _has(t, DELETE_WORDS)):
        return "route", {"lans": names, "vlans": list(dict.fromkeys(vlan_ids))}
    if _has(t, ROUTE_STRONG) and not SUBNET_RE.search(t) and not hosts:
        raise IntentError(ERR_ROUTE)

    refs = seg_refs(text)
    if (len(refs) >= 2 and not hosts and not SUBNET_RE.search(t) and forbids(text, ACL_WORDS)
            and not _has(t, DELETE_WORDS) and not _has(t, ["cach ly", "isolate", "tach"])):
        (ka, va), (kb, vb) = refs[1::-1] if SEG_FROM_RE.search(t) else refs[:2]
        return "acl", {"src": va if ka == "lan" else None, "src_vlan": va if ka == "vlan" else None,
                       "dst": vb if kb == "lan" else None, "dst_vlan": vb if kb == "vlan" else None, "service": service_of(t)}
    if _has(t, ["acl"]) and not hosts:
        raise IntentError(ERR_ACL)

    m_net = SUBNET_RE.search(t)
    drop_net = not has_lan and not hosts and not vlan_ids and LAN_DROP_RE.search(t) and NET_WORD_RE.search(text) and _lan_name(text)
    if has_lan or drop_net or (m_net and not banned and NET_WORD_RE.search(text)):
        name = _lan_name(text)
        if (_has(t, DELETE_WORDS) or LAN_DROP_RE.search(t)) and not m_net:
            if not name:
                raise IntentError(ERR_LAN_DELETE)
            return "lan_delete", {"name": name}
        new_hosts, switch = new_hosts_of(t, hosts), switch_of(t)
        if (_has(t, ADD_WORDS) or INTO_LAN_RE.search(t)) and not _has(t, CREATE_WORDS) and not m_net and not banned:
            if not name:
                raise IntentError(ERR_LAN_ADD_NAME)
            if not hosts and not new_hosts:
                raise IntentError(ERR_LAN_ADD_WHAT)
            return "lan_add", {"name": name, "hosts": hosts, "new_hosts": new_hosts, "switch": switch}
        if not name:
            raise IntentError(ERR_LAN_NAME)
        if not m_net:
            raise IntentError(ERR_LAN_SUBNET)
        return "lan", {
            "name": name,
            "subnet": f"{m_net.group(1)}/{m_net.group(2)}",
            "vlan_id": vlan_ids[0] if vlan_ids else None,
            "hosts": hosts,
            "new_hosts": new_hosts,
            "new_switch": bool(NEW_SWITCH_RE.search(t)),
            "switch": switch,
        }
    if vlan_ids:
        if len(set(vlan_ids)) >= 2 and _has(t, ["cach ly", "isolate", "tach"]):
            raise IntentError(ERR_VLAN_ISOLATE)
        return "vlan", {"vlan_id": vlan_ids[0], "name": vlan_name(text), "hosts": hosts}
    if len(pair) > 2 and banned:
        raise IntentError(ERR_BLOCK_MANY)
    if len(pair) == 2 and banned:
        return "block", {"src": pair[0], "dst": pair[1]}
    if len(pair) >= 2 and (_has(t, ALLOW_WORDS) or (REOPEN_RE.search(t) and not NEG_RE.search(t))):
        raise IntentError(ERR_ALLOW)
    if _has(t, OTHER_WORDS):
        raise IntentError(ERR_QOS)
    raise IntentError(ERR_UNKNOWN)


_SPLIT_RE = re.compile(r"\s*(?:\n|;|(?:^|\s)[-–•*]\s+|(?:^|\s)\d{1,2}[.)]\s+|\.\s+(?=[^\W\d_]))\s*")


def split_intents(text):
    """Các câu trong một lần nhập nếu người dùng dán NHIỀU intent"""
    parts = [x.strip(" .-–•*") for x in _SPLIT_RE.split(text or "")]
    parts = [x for x in parts if x]
    if len(parts) < 2:
        return []
    ok = 0
    for x in parts:
        try:
            parse(x)
            ok += 1
        except IntentError:
            pass
    return parts if ok >= 2 else []


def lan_text(p):
    """Câu đầy đủ của một LAN"""
    s = f"Tạo LAN {p['name']} {p['subnet']} VLAN {p['vlan_id']}"
    if p["hosts"]:
        s += f" cho {', '.join(p['hosts'])}"
    if p["new_hosts"]:
        s += f" gồm {p['new_hosts']} host mới"
    if p["new_switch"]:
        s += f", switch mới nối vào {p['switch']}"
    elif p["switch"]:
        s += f", nối vào {p['switch']}"
    return s
