import json
import re

from . import goal_ml, limits, places, removal
from .parser import _HEAD, HUB_WORDS, SITE_RE, plain, positions

PROTECT, PRIORITIZE, RESILIENT, RESTRAIN = "protect", "prioritize", "resilient", "restrain"
GOALS = (PROTECT, PRIORITIZE, RESILIENT, RESTRAIN)
LABELS = {PROTECT: "bảo vệ phòng ban hoặc vùng", PRIORITIZE: "ưu tiên ứng dụng hoặc phòng ban", RESILIENT: "vẫn chạy khi đứt đường",
          RESTRAIN: "kìm lưu lượng lấn át"}
APPS = {"voip": "Thoại", "video": "Họp video", "erp": "ERP", "web": "Web", "backup": "Sao lưu"}
DEPTS = ("it", "hr", "acct", "sales", "exec")
SHARED = ("server", "dmz", "mgmt", "print", "cctv", "voice", "dr", "guest")
ZONES = DEPTS + ("lan",) + SHARED
DEPT_LABELS = {"it": "IT", "hr": "Nhân sự", "acct": "Kế toán", "sales": "Kinh doanh", "exec": "Ban giám đốc"}
ZONE_LABELS = {**DEPT_LABELS, "lan": "LAN nội bộ", "server": "Server Farm", "dmz": "DMZ", "mgmt": "máy quản trị", "print": "Máy in", "cctv": "Camera",
               "voice": "Thoại IP", "dr": "Trung tâm DR", "guest": "Khách (Wi-Fi)"}
CODE_RE = r"[A-Z0-9]{2,8}"
SURE, HALF, MAYBE, FIRM = 0.6, 0.5, 0.25, 0.6
FREQUENT = re.compile(r"(?<!\w)(?:hằng|hàng|mỗi|hang|moi)\s+(?:ngày|đêm|tuần|ngay|dem|tuan)(?!\w)", re.I)


def _any(*words):
    """Mẫu tìm một trong các cụm đã bỏ dấu, đứng riêng thành chữ"""
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(words) + r")(?![a-z0-9])")


_LINE = r"(?:mpls|internet|lte|4g|duong(?: truyen| day| wan| mang)?|day|cap|nha mang|mang|line)"
_LOST = (r"dut", r"rot (?:mot |1 )?(?:mang|duong|ket noi)", r"mat (?:mot |1 )?(?:mang|duong|ket noi|lien lac|mpls|internet|lte|4g)", r"gian doan", r"su co",
         rf"{_LINE} (?:bi )?(?:hong|chet|loi|sap|down|cat|dung)", r"outage", r"failover", r"bi co lap")
SIGNS = {
    PROTECT: _any(r"bao ve", r"an toan", r"bao mat", r"an ninh", r"kin dao", r"giu kin", r"kin (?:hon|nhat)", r"ro ri", r"(?:bi |de |lam )?lo (?:du lieu|thong tin|so lieu|ra)",
                  r"lot ra(?: ngoai)?", r"siet (?:chat|lai)", r"tach biet", r"rieng tu", r"tan cong", r"xam nhap", r"nguoi (?:ngoai|la|khong lien quan)",
                  r"(?:xem|doc|nhin|soi) trom", r"(?:nhom|dom|soi|ngo) (?:ngo|duoc|vao|thay|du lieu|may)", r"dom ngo",
                  r"(?:ai|nguoi khac|phong khac|phong nao|may nao)(?: \w+){0,2} (?:vao|xem|truy cap|mo)(?: \w+){0,2}? duoc", r"(?:ai|phong nao|may nao) cung (?:vao|xem|truy cap|mo)",
                  r"phong thu", r"protect(?:ed)?", r"secure", r"safer?"),
    PRIORITIZE: _any(r"uu tien", r"muot(?: ma)?", r"on dinh", r"chat luong", r"toi uu", r"(?:khong|do|bi|het|dung|hay|cu) (?:bi )?(?:giat|lag|tre|cham|re|nhoe|dung hinh|nghen)",
                     r"(?:hay|bi|qua|rat|cu|kha|dang|van) (?:tre|re)", r"cham(?: chap)?", r"giat(?: lag)?", r"lag", r"chap chon", r"i ach", r"nhanh (?:hon|nhat|len)", r"tot (?:hon|nhat)",
                     r"ro (?:tieng|hon|net)", r"khong ro", r"it tre", r"quan trong (?:hon|nhat)", r"cai thien", r"tang toc", r"prioriti[sz]e", r"smooth(?:er)?", r"faster"),
    RESILIENT: _any(*_LOST, r"lien tuc", r"khong (?:duoc |bi |he )?ngung", r"24/7", r"24/24", r"luon co (?:mang|ket noi|internet|duong truyen)",
                    r"(?:luon|van)(?: phai)? (?:chay|hoat dong|lam viec|goi|lien lac|dung|thong|ket noi|vao|hop|truy cap|ban hang)(?: duoc)?", r"chiu loi", r"du phong",
                    r"keep (?:working|running)", r"always (?:on|available)"),
    RESTRAIN: _any(r"lan at", r"chiem (?:het |nhieu |dung |qua nhieu |gan het |tron )?(?:bang thong|duong truyen|mang|luong|duong)", r"(?:lam|gay) (?:nghen|tac|cham|tre|lag|giat)",
                   r"an (?:het |nhieu |qua nhieu )?(?:bang thong|mang)", r"(?:lam |gay )?anh huong(?: xau)?(?: den| toi)?", r"lam phien", r"ngon (?:het |nhieu )?(?:bang thong|mang)",
                   r"dung mang (?:qua )?nhieu(?: qua)?", r"tai (?:qua )?nhieu qua", r"kim (?:bot|lai|ham)", r"nhuong (?:duong|cho|bang thong)", r"hog(?:ging|s)?"),
}
HARD_CUT = _any(*_LOST)
SOFT_PRIORITY = _any(r"on dinh", r"chat luong", r"tot (?:hon|nhat)", r"muot(?: ma)?")
OBJECTS = _any(r"mang", r"duong (?:truyen|day|wan|mang)", r"bang thong", r"wan", r"wi-?fi", r"chi nhanh", r"tru so", r"ket noi", r"mpls", r"internet", r"lte", r"4g", r"cap quang",
               r"phong ban", r"network", r"link", r"may chu", r"ung dung", r"dich vu", r"du lieu", r"cong ty", r"van phong", r"hacker?", r"(?:bi )?hack")
_COMMAND = (r"(?:chan|cam|ngan|khoa|tao|them|xoa|go|bo|huy|gioi han|han che|bop|cho phep|dinh tuyen|chia tai|cach ly|dat|gan|doi|chuyen|sua|uu tien|bao ve|bao dam|"
            r"block|allow|create|delete|remove|limit)")
COMMAND = re.compile(rf"(?<![a-z0-9]){_COMMAND}(?![a-z0-9])")
AVOID = re.compile(r"(?<![a-z])(?:khong|dung|chang|tranh|chong|dont|never|khoi) (?:(?:(?:duoc|de|bi|cho|phai|con|bao gio|co|he|lam|muon|may tinh|du lieu|thong tin|ai|nguoi|bi) ){0,4}"
                   rf"|(?:muon |duoc )?(?:de |cho |muon )(?:(?!{_COMMAND} )[a-z0-9-]+ ){{0,7}}?)"
                   r"(?:gian doan|ngung|dut|rot|mat|lo|lot|ro ri|giat|lag|cham|tre|re|nhoe|dung hinh|(?:xem|doc|nhin|soi) trom|dom|nhom|soi|xam nhap|tan cong|su co|sap|cat|ngat|treo|nghen|down|"
                   r"chap chon|ro|on|chiem|lan at|an het|an nhieu|anh huong|lam phien|ngon|co lap|xam pham)(?![a-z])")
EXPLICIT = re.compile(r"(?<![a-z])(?:di|qua|dung|sang|theo|tren|bang|du phong|uu tien|va|lay)(?: (?:duong|mang|line|nha mang))? (?:mpls|internet|lte|4g|bang rong|di dong)(?![a-z0-9])"
                      r"|(?:mpls|internet|lte|4g)(?: (?:de|lam))? du phong|\d ?(?:ms|%|mbps|gbps|kbps|mb)(?![a-z])|(?<![a-z0-9])(?:h|s|r|vlan ?)\d+(?![a-z0-9])")
BETWEEN = _any(r"giua", r"between")
DROP = re.compile(r"(?<![a-z])(?:khoi|khong|chang|dung|thoi|ngung|het|bo|huy)(?: (?:can|phai|khoi|viec|luon|di|yeu cau|chinh sach|intent))* (?:bao ve|uu tien|siet|toi uu|cai thien|kim|an toan|bao mat)(?![a-z])(?! (?:duoc|noi|kip))")
NAMES = {
    "it": _any(r"phong it", r"it", r"cntt", r"cong nghe thong tin", r"ky thuat vien"), "hr": _any(r"nhan su", r"ho so nhan vien", r"nhansu", r"pns", r"hr", r"human resources"),
    "acct": _any(r"ke toan", r"ke ?toan vien", r"k ?toan", r"ketoan", r"pkt", r"tai chinh", r"thu quy", r"accounting", r"finance", r"accountants?"), "sales": _any(r"kinh doanh", r"kdoanh", r"p?kd", r"ban hang", r"sales"),
    "exec": _any(r"ban giam doc", r"(?:tong )?giam doc", r"ban lanh dao", r"lanh dao", r"(?:cac |may )?sep", r"executives?"),
    "voice": _any(r"(?:may )?dien thoai (?:ban )?ip", r"thoai ip", r"dien thoai ban", r"ip phones?", r"may dien thoai"), "cctv": _any(r"camera(?: giam sat| an ninh)?", r"cctv", r"dau ghi hinh"),
    "mgmt": _any(r"(?:may|vung|mang|phong) quan tri", r"noc"), "print": _any(r"may in"),
    "guest": _any(r"wi-?fi (?:cua )?khach", r"wi-?fi (?:danh )?cho (?:nguoi ngoai|khach)", r"khach (?:vang lai|moi|toi choi|den choi|ngoai)", r"khach(?! hang)", r"guests?"),
    "server": _any(r"server farm", r"(?:cum |dan )?may chu", r"servers?", r"phong server"), "dmz": _any(r"(?:vung |khu )?dmz"),
    "dr": _any(r"(?:trung tam|site|khu) (?:du phong(?: dr)?|dr)", r"dr"), "lan": _any(r"lan noi bo", r"mang noi bo"),
}
COMPOUNDS = (("zone", "dmz", _any(r"may chu (?:web )?(?:cong khai )?(?:o |trong |ben |vung )*dmz")), ("app", "backup", _any(r"may chu (?:sao luu|backup)")),
             ("app", "web", _any(r"(?:trang )?web(?:site)? ban hang")), ("app", "voip", _any(r"cuoc goi ban hang")), ("app", "erp", _any(r"may chu erp", r"erp cua (?:cong ty|he thong)")))
APP_NAMES = {
    "video": _any(r"(?:cuoc )?hop (?:hanh )?(?:qua )?(?:video|truc tuyen|online|tu xa|qua mang|zoom|hinh)", r"hop hanh", r"cuoc hop", r"hoi nghi(?: truyen hinh| truc tuyen)?", r"truyen hinh hoi nghi", r"zoom",
                  r"(?:video )?(?:meetings?|conference)", r"goi video", r"video call", r"phong van (?:online|truc tuyen|qua video|tu xa)", r"(?:hoc|dao tao) (?:online|truc tuyen)", r"hop", r"video"),
    "voip": _any(r"goi thoai", r"cuoc goi", r"goi dien(?: thoai)?", r"dien dam", r"nghe goi", r"dien thoai", r"voip", r"thoai", r"tong dai", r"dam thoai", r"voice", r"calls?"),
    "erp": _any(r"erp", r"(?:phan mem|he thong|ung dung) (?:nghiep vu|quan ly|ke toan|kho|ban hang)", r"nghiep vu"),
    "backup": _any(r"sao luu(?: du lieu)?", r"backups?", r"back up", r"ban sao du phong"),
    "web": _any(r"(?:luot |vao |trang |truy cap |duyet |mo )?web(?:site)?s?", r"trang noi bo"),
}
_DEPT = (r"marketing|pháp chế|pháp lý|kho(?: hàng| vận)?|thiết kế|bảo hành|chăm sóc khách hàng|cskh|thu mua|mua hàng|lễ tân|xưởng(?: sản xuất)?|sản xuất|kiểm toán(?: nội bộ)?|nghiên cứu|đào tạo|"
         r"hành chính|truyền thông|kế hoạch|vật tư|kỹ thuật|phap che|phap ly|thiet ke|bao hanh|cham soc khach hang|mua hang|le tan|xuong san xuat|san xuat|kiem toan|nghien cuu|dao tao|hanh chinh|"
         r"truyen thong|ke hoach|vat tu|ky thuat|logistics|r&d|qa|qc")
KNOWN_DEPT = re.compile(rf"(?<!\w)(?:(?:phòng|bộ phận|đội|tổ|team|nhóm|bên|anh em|phong|bo phan|doi|nhom|ben)\s+(?P<name>{_DEPT})|(?P<bare>marketing|pháp chế|kho hàng|lễ tân|bảo hành|chăm sóc khách hàng|"
                        r"kho(?=\s+cứ|\s+đang|\s+cần)|xưởng(?: sản xuất)?|phap che|kho hang|cham soc khach hang))(?!\w)", re.I)
SPEAKER = re.compile(r"\s+(?:lon |moi )?(?:vua |da |cu |lai )?(?:bao|dan|bat|yeu cau|nho|noi|than|phan nan|ke|chi dao|luu y|giuc|hoi|nhac|chui|mang|phan anh|de nghi|oi|chu dong)(?![a-z])")
TEAM = re.compile(r"(?<![a-z])(?:ben|phong|nhom|doi|bo phan|anh em|nhan vien|dan|team|to)\s+$")
HELPER = re.compile(r"(?<![a-z])(?:giup|gium|dum|thua|voi|nha|nhe)\s+$")
FALSE_FRIENDS = re.compile(r"thoải|thoái|ít|hợp|hộp|hớp|lần|xếp|sẹp", re.I)
HOW = re.compile(r"(?<![a-z])(?:(?:phai |can |nen )?lam (?:the nao|sao|cach nao)|co cach nao|bang cach nao|lam gi|how (?:to|can i|do i))(?: (?:ma|de|cho|giup|thi))*(?![a-z])")
QUESTION = re.compile(r"\?\s*$|(?<![a-z])(?:tai sao|vi sao|sao ma|the nao|bao nhieu|la gi|co phai|may gio|bao gio|khi nao|ai la)(?![a-z])"
                      r"|(?<![a-z])co [^,.;]{1,60} (?:khong|chua)\s*$")
SHOW = re.compile(r"(?<![a-z])(?:cho (?:toi |minh |em |anh |chi |tui )?(?:xem|coi|hoi|biet)|liet ke|danh sach (?:cac |nhung )?(?:intent|canh bao|may|duong|thiet bi|chinh sach|su co)|bao cao|thong ke|show|list|"
                  r"(?:dang|co) (?:up hay down|hoat dong khong|song khong)|bao nhieu|may (?:phan tram|mbps|diem))(?![a-z])")
TELL = re.compile(r"(?<![a-z])(?:hom qua|hoi sang|tuan truoc|thang truoc|hom nay|nay on roi|on roi|gio on|ke (?:vay|cho vui)|vay thoi|the thoi|thoi nhe|chuc mung|cam on|khen)(?![a-z])")
THREAT = re.compile(rf"(?<![a-z])(?:khoi|truoc|chong(?: lai)?|against|from)\s+(?:(?:su|viec|bi)\s+)*(?:nguoi\s+|nhan vien\s+)?{_HEAD}$")
THREAT_FIRST = re.compile(rf"(?<![a-z])(?:khong|dung|chang|khoi|dont|tranh)\s+(?:muon\s+|duoc\s+)?(?:de|cho|muon|bi)\s+(?:nguoi\s+|nhan vien\s+)?{_HEAD}$")
UNKNOWN_DEPT = re.compile(r"(?<!\w)(?:(?:[Pp]hòng|[Bb]ộ phận|[Pp]hong|[Bb]o phan)\s+(?!(?i:ban)\b)|(?:[Đđ]ội|[Tt]ổ|[Tt]eam|[Nn]hóm|[Bb]ên)\s+(?=[A-ZĐ]))([^\W\d_]+)(?:\s+([^\W\d_]+))?")
NOT_DEPT = ("minh", "chi", "anh", "em", "ho", "tui", "toi", "ta", "may", "server", "cac", "moi", "kia", "ay", "cho", "de", "di", "cu", "bi", "can", "muon", "co", "khong", "va", "ban", "khi", "ngua", "hop", "thu", "chong", "nay", "do", "nao", "luon", "duoc", "phai", "an", "mang", "khac", "cua", "o", "tai")
TWO_WORDS = ("thiet ke", "ky thuat", "phap che", "phap ly", "mua hang", "san xuat", "hanh chinh", "cham soc", "ke hoach", "nghien cuu", "dao tao", "truyen thong", "van thu",
             "du an", "kiem toan", "cung ung", "vat tu", "kho van", "tuyen dung", "cong nghe", "chat luong", "dich vu", "to chuc", "tong hop", "le tan")
BEYOND = (
    (_any(r"chi phi", r"tiet kiem", r"re (?:hon|nhat)", r"ton kem", r"cheaper", r"cost"), "chi phí",
     "không có giá thuê từng đường nên không chọn được đường rẻ hơn. Bạn có thể nói rõ ứng dụng nào đi đường nào, ví dụ \"Sao lưu tại CN2 đi Internet\""),
    (_any(r"giam tai", r"qua tai", r"offload"), "giảm tải",
     "không tự chia lại máy hay dịch vụ giữa các nơi. Bạn có thể kìm một nguồn lưu lượng, ví dụ \"Đừng để sao lưu làm chậm họp video\", hoặc chia tải hai đường cho một ứng dụng"),
    (_any(r"virus", r"ma doc", r"malware", r"ransomware", r"nhiem doc"), "mã độc",
     "không quét được mã độc. Muốn cô lập máy nghi nhiễm thì đưa máy đó vào một VLAN riêng, ví dụ \"Cách ly h34 vào VLAN 250\""),
)
PROMPT = """
NHIỆM VỤ KHÁC: câu trên không nêu cấu hình. Chỉ cho biết câu nêu MỤC TIÊU nào về mạng:
- "protect" = giữ an toàn, giữ kín, che chắn cho một phòng ban hoặc nhóm máy;
- "prioritize" = một ứng dụng hoặc phòng ban phải nhanh, mượt, rõ hoặc được ưu tiên;
- "resilient" = vẫn chạy khi đứt đường, mất kết nối, có sự cố;
- "restrain" = một nhóm hoặc ứng dụng đang dùng mạng quá nhiều, cần kìm bớt;
- "none" = không thuộc bốn loại này (hỏi thông tin, kể chuyện, hủy yêu cầu cũ, chuyện ngoài mạng).
Ví dụ: "Giữ kín dữ liệu phòng nhân sự" -> {"goal": "protect"}; "Mất Internet thì CN1 vẫn phải bán hàng được" -> {"goal": "resilient"};
"Khách xem phim làm cả công ty chậm" -> {"goal": "restrain"}; "Hôm qua mạng chậm quá" -> {"goal": "none"}
Trả về DUY NHẤT {"goal": ...}."""


def signs(t):
    """Các loại mục tiêu câu đã bỏ dấu có nhắc tới; nói rõ chuyện đứt đường hay ai lấn át ai thì "ổn định", "mượt", "tốt hơn" chỉ là cách nói thêm"""
    rest = SIGNS[RESTRAIN].sub(" , ", t)
    out = [g for g in GOALS if SIGNS[g].search(t if g == RESTRAIN else rest)]
    if RESILIENT in out and PRIORITIZE in out and HARD_CUT.search(rest) and not SIGNS[PRIORITIZE].search(SOFT_PRIORITY.sub(" ", rest)):
        out.remove(PRIORITIZE)
    if PRIORITIZE in out and (RESTRAIN in out or PROTECT in out and not SIGNS[PRIORITIZE].search(SOFT_PRIORITY.sub(" ", rest))):
        out.remove(PRIORITIZE)
    return out


def apps_in(t):
    """Các ứng dụng một câu trả lời ngắn nói tới, theo thứ tự"""
    return list(dict.fromkeys(m["key"] for m in mentions(t, t) if m["kind"] == "app"))


def zones_in(t):
    """Các vùng một câu trả lời ngắn nói tới, theo thứ tự"""
    return list(dict.fromkeys(m["key"] for m in mentions(t, t) if m["kind"] == "zone"))


def _wish(text):
    """Câu bỏ chữ phủ định đứng trước điều muốn tránh ("không được gián đoạn", "đừng để chậm"): đó là điều mong muốn, không phải yêu cầu gỡ bỏ"""
    t = plain(text)
    if len(t) != len(text):
        return text
    for rx in (AVOID, HOW):
        for m in rx.finditer(plain(text)):
            text = text[:m.start()] + " " * (m.end() - m.start()) + text[m.end():]
    return text


def _asks(t):
    """Câu hỏi thông tin; "làm sao để ...", "có cách nào ... không" là nhờ làm giúp nên không tính"""
    how = HOW.search(t)
    if not how:
        return bool(QUESTION.search(t))
    return bool(QUESTION.search(re.sub(r"(?:\s+khong)?\s*\?*\s*$", "", t[:how.start()] + " " + t[how.end():])))


def _overlap(a, b):
    """Hai mục nhắc tới có chồng chữ lên nhau không"""
    return a["at"] < b["end"] and b["at"] < a["end"]


def mentions(text, t):
    """Các phòng / vùng, ứng dụng, phòng ban lạ, chi nhánh câu nhắc tới, theo thứ tự: [{kind, key, at, end, rule}]"""
    out, same = [], len(text) == len(t)

    def add(kind, key, at, end, rule=None):
        """Thêm một mục nếu chỗ đó chưa có mục nào"""
        new = {"kind": kind, "key": key, "at": at, "end": end, "rule": rule}
        if end > at and not any(_overlap(new, x) for x in out) and not (same and FALSE_FRIENDS.search(text[at:end])):
            out.append(new)

    for m in SITE_RE.finditer(t):
        add("site", f"CN{int(m.group(1))}", m.start(), m.end())
    for kind, key, rx in COMPOUNDS:
        for m in rx.finditer(t):
            add(kind, key, m.start(), m.end())
    for z, rx in sorted(NAMES.items(), key=lambda x: x[0] == "voice"):
        for m in rx.finditer(t):
            add("zone", z, m.start(), m.end(), "said" if SPEAKER.match(t[m.end():]) or HELPER.search(t[:m.start()]) and len(t) - m.end() < 6 else
                "work" if z == "sales" and t[m.start():m.end()] == "ban hang" and not TEAM.search(t[:m.start()]) else
                "threat" if THREAT.search(t[:m.start()]) else "lead" if THREAT_FIRST.search(t[:m.start()]) else None)
    for a, rx in APP_NAMES.items():
        for m in rx.finditer(t):
            add("app", a, m.start(), m.end())
    for rx in (KNOWN_DEPT, UNKNOWN_DEPT):
        for m in rx.finditer(text if same else t):
            name = _named(m) if rx is UNKNOWN_DEPT else m.group("name") or m.group("bare")
            if rx is KNOWN_DEPT or plain(m.group(1)) not in NOT_DEPT:
                at = m.end() - len(m.group(0)) + m.group(0).index(name)
                add("dept", name, at, at + len(name))
    return sorted(out, key=lambda x: x["at"])


def scan(text, spots):
    """Câu -> phần đọc được cho bộ học máy: chữ bỏ dấu, các mục nhắc tới, dấu hiệu từ khóa, dấu hiệu câu hỏi / câu lệnh / câu gỡ bỏ; None nếu địa điểm chưa tra ra"""
    where = places.read(text, spots or {}, True)
    if places.question(where, spots or {}):
        return None
    t = plain(where["text"])
    marks = (("go", removal.guarded(_wish(where["text"]))), ("han", limits.guarded(FREQUENT.sub(" ", where["text"]))), ("hoi", _asks(t)), ("ro", EXPLICIT.search(t)),
             ("bo", DROP.search(t)), ("lenh", COMMAND.search(t)),
             ("xem", SHOW.search(t)), ("ke", TELL.search(t)))
    return {"text": where["text"], "plain": t, "mentions": mentions(where["text"], t), "signs": signs(t), "guards": [k for k, v in marks if v],
            "places": places.note(where) if where["found"] else ""}


def _by_rules(a):
    """Đọc theo từ khóa khi chưa có bộ học máy: chỉ đủ để đoán rồi hỏi lại, không tự coi là chắc"""
    goal = a["signs"][0] if a["signs"] else goal_ml.NONE
    turned = {"said": goal_ml.NOISE, "work": goal_ml.NOISE, "threat": goal_ml.AGAINST, "lead": goal_ml.AGAINST}
    return {"goal": goal, "p": HALF, "probs": {goal: HALF}, "firm": 0, "roles": [turned.get(m["rule"], goal_ml.TARGET) for m in a["mentions"]]}


def about(text, spots):
    """Câu nêu mục tiêu -> phần đọc được, kèm loại mục tiêu (guess), độ chắc (p) và sure = đủ chắc để trả lời ngay; None nếu không phải mục tiêu"""
    a = scan(text, spots)
    if not a or {"ro", "hoi", "xem", "bo"} & set(a["guards"]) or not (a["mentions"] or a["signs"] or OBJECTS.search(a["plain"])):
        return None
    model = goal_ml.model(wait=True)
    got = goal_ml.read(model, a) if model else _by_rules(a)
    best = max((g for g in got["probs"] if g in GOALS), key=got["probs"].get, default=None)
    if not best or got["probs"][best] < MAYBE:
        return None
    if best != got["goal"] and model:
        got = goal_ml.read(model, a, best)
    return {**a, "guess": best, "p": got["probs"][best], "sure": got["goal"] == best and got["probs"][best] >= SURE and got["firm"] >= FIRM, "roles": got["roles"]}


def beyond(text):
    """Mục tiêu ngoài khả năng (chi phí, giảm tải, mã độc) -> câu trả lời; None nếu không phải"""
    t = plain(text)
    if removal.guarded(text) or COMMAND.search(t) or QUESTION.search(t) or any(SIGNS[g].search(t) for g in GOALS):
        return None
    hit = next((x for x in BEYOND if x[0].search(t)), None)
    return f"Mục tiêu về {hit[1]} thì hệ thống chưa làm được: {hit[2]}." if hit else None


def ask_llm(text, context):
    """LLM đoán loại mục tiêu của câu bộ học máy chưa chắc -> một trong bốn loại, hoặc None nếu LLM thấy không phải mục tiêu"""
    from . import llm
    cfg = llm.provider_config()
    if not cfg["model"]:
        raise llm.LLMError(f"chưa chọn model của {cfg['label']}")
    obj = llm._json_of(llm.CALL[cfg["kind"]]({**cfg, "max_tokens": 30}, llm.system_prompt(), llm.user_prompt(text, context) + "\n" + PROMPT))
    return obj.get("goal") if obj.get("goal") in GOALS else None


def _named(m):
    """Tên phòng ban từ "phòng Marketing an toàn hơn": lấy chữ thứ hai khi nó viết hoa hoặc là tên phòng hai chữ quen thuộc"""
    a, b = m.group(1), m.group(2)
    return f"{a} {b}" if b and (b[0].isupper() and a[0].isupper() or f"{plain(a)} {plain(b)}" in TWO_WORDS) else a


def _picked(a, kind, role=goal_ml.TARGET):
    """Các mục thuộc một loại (vùng, ứng dụng, phòng lạ) giữ vai trò này trong câu, theo thứ tự"""
    return list(dict.fromkeys(m["key"] for m, r in zip(a["mentions"], a["roles"]) if m["kind"] == kind and r == role))


def understand(a, kind=None):
    """Phần đọc được của câu -> (mục tiêu, phần còn thiếu, tên phòng ban mạng không có); kind: loại mục tiêu đã chốt, bỏ trống thì lấy loại đọc được khi đủ chắc"""
    kind = kind or (a["guess"] if a["sure"] else None)
    zones, apps, strange = _picked(a, "zone"), _picked(a, "app"), next(iter(_picked(a, "dept")), None)
    codes = list(dict.fromkeys(m["key"] for m in a["mentions"] if m["kind"] == "site"))
    pair = len(codes) == 2 and bool(BETWEEN.search(a["plain"]))
    against = [z for z in _picked(a, "zone", goal_ml.AGAINST) if z not in zones]
    if kind == PROTECT:
        zones += ["voice"] if "voip" in apps and not zones else []
        apps = []
    elif kind:
        apps += ["voip"] if "voice" in zones and "voip" not in apps else []
        zones, against = [z for z in zones if z != "voice"], []
    if kind == RESTRAIN and zones:
        zones, apps = zones[:1], []
    if strange and not zones:
        apps = []
    goal = {"goal": kind, "zones": zones or None, "against": against or None, "app": apps[0] if len(apps) == 1 else None, "sites": (codes[:1] if pair else codes) or None,
            "peer": codes[1] if pair else None, "hub": bool(positions(a["plain"], HUB_WORDS)) and not codes}
    strange = strange if not zones else None
    return goal, missing(goal, apps, strange), strange


def missing(goal, apps=(), strange=None):
    """Phần còn thiếu đầu tiên của mục tiêu: goal, zone, app, site; None nếu đủ"""
    if goal["goal"] not in GOALS:
        return "goal"
    if goal["goal"] == PROTECT:
        return None if goal["zones"] else "zone"
    if goal["goal"] in (PRIORITIZE, RESTRAIN) and not goal["app"] and not goal["zones"]:
        return "app"
    if goal["goal"] != PROTECT and not goal["app"] and (len(apps) > 1 or strange):
        return "app"
    return "site" if goal.get("hub") and goal["app"] and not goal["zones"] else None


def _codes(v):
    """Danh sách mã chi nhánh đúng khuôn không"""
    return isinstance(v, list) and all(isinstance(c, str) and re.fullmatch(CODE_RE, c) for c in v)


def clean(goal):
    """Mục tiêu gửi lên từ trình duyệt (kể cả bản cũ chỉ có một phòng ban "zone") -> đúng khuôn; None nếu sai"""
    if not isinstance(goal, dict):
        return None
    codes = goal.get("sites")
    if codes is not None and not _codes(codes):
        return None
    if goal.get("peer") is not None and not (_codes([goal["peer"]]) and len(codes or ()) == 1):
        return None

    def zones(k):
        """Các vùng hợp lệ của một trường, bỏ trùng"""
        got = goal.get(k) if isinstance(goal.get(k), list) else []
        return list(dict.fromkeys(z for z in got if isinstance(z, str) and z in ZONES)) or None

    old = goal.get("zone")
    return {"goal": goal.get("goal") if goal.get("goal") in GOALS else None, "zones": zones("zones") or ([old] if isinstance(old, str) and old in ZONES else None),
            "against": zones("against"), "app": goal.get("app") if isinstance(goal.get("app"), str) and goal.get("app") in APPS else None,
            "sites": codes or None, "peer": goal.get("peer"), "hub": goal.get("hub") is True}


def fill(goal, need, text, spots):
    """Câu trả lời ngắn cho phần còn thiếu -> mục tiêu đã điền; None nếu câu không trả lời phần đó"""
    t = plain(places.read(text, spots or {})["text"])
    if need == "goal":
        got = signs(t) or [g for g in GOALS if plain(LABELS[g]) in t]
        return {**goal, "goal": got[0]} if len(got) == 1 else None
    if need == "zone":
        got = zones_in(t)
        return {**goal, "zones": got} if got else None
    if need == "app":
        apps, zones = apps_in(t), [z for z in zones_in(t) if z != "voice"]
        return {**goal, "app": apps[0]} if len(apps) == 1 else {**goal, "zones": zones} if zones and not apps else None
    codes = list(dict.fromkeys(f"CN{int(m.group(1))}" for m in SITE_RE.finditer(t)))
    if codes or "moi chi nhanh" in t or "tat ca" in t:
        return {**goal, "sites": codes or None, "peer": None, "hub": False}
    return None


def zone_name(z):
    """Tên một vùng để viết câu: "phòng Kế toán", "Ban giám đốc", "Server Farm" """
    return f"phòng {DEPT_LABELS[z]}" if z in DEPTS and z != "exec" else ZONE_LABELS[z]


def zone_names(zones):
    """Tên các vùng nối bằng dấu phẩy"""
    return ", ".join(zone_name(z) for z in zones)


def sentence(goal):
    """Mục tiêu viết thành một câu ngắn"""
    where = f" giữa {goal['sites'][0]} và {goal['peer']}" if goal.get("peer") else f" tại {', '.join(goal['sites'])}" if goal.get("sites") else ""
    app, who = APPS.get(goal.get("app")), zone_names(goal.get("zones") or ())
    if goal["goal"] == PROTECT:
        return f"Bảo vệ {who}{where}" + (f" trước {zone_names(goal['against'])}" if goal.get("against") else "")
    if goal["goal"] == PRIORITIZE:
        return f"Ưu tiên {f'{app} cho {who}' if app and who else app or who}{where}"
    if goal["goal"] == RESILIENT:
        name = app or who or "Mạng"
        return f"{name[0].upper()}{name[1:]}{where} vẫn chạy khi đứt một đường WAN"
    if goal["goal"] == RESTRAIN:
        return f"Không để {app or who}{where} lấn át lưu lượng khác"
    return "Mục tiêu chưa rõ"


def _zone_buttons(goal, zones):
    """Nút chọn vùng cho phần còn thiếu"""
    return [{"label": ZONE_LABELS[z], "send": zone_name(z)[0].upper() + zone_name(z)[1:], "goal": {**goal, "zones": [z]}} for z in zones]


def question(goal, need, spots, strange=None, zones=DEPTS, guess=None):
    """Câu hỏi lại cho phần còn thiếu -> (câu hỏi, [nút: nhãn, câu gửi, mục tiêu đã điền]); guess: mục tiêu LLM đoán, chờ người dùng xác nhận"""
    if need == "goal":
        kinds = [{"label": LABELS[g].capitalize(), "send": LABELS[g].capitalize(), "goal": {**goal, "goal": g}} for g in GOALS if not guess or g != guess["goal"]]
        if guess:
            return (f"Câu chưa nói rõ mục tiêu. Mình đoán ý bạn là: {sentence(guess)}. Đúng thì bấm nút đầu, không đúng thì chọn loại khác hoặc viết rõ hơn.",
                    [{"label": f"Đúng: {sentence(guess)}", "send": sentence(guess), "goal": guess}, *kinds])
        return "Mình chưa chắc bạn muốn mục tiêu nào. Hệ thống hỗ trợ bốn loại mục tiêu, bạn chọn một:", kinds
    lost = f"Mạng không có phòng \"{strange}\". " if strange else ""
    if need == "zone":
        return lost + "Bạn muốn bảo vệ phòng ban nào?", _zone_buttons(goal, zones)
    if need == "app":
        kind = goal["goal"]
        q = {PRIORITIZE: "Bạn muốn ưu tiên ứng dụng hay phòng ban nào?", RESTRAIN: "Bạn muốn kìm ứng dụng hay nhóm nào?"}.get(kind, "Bạn muốn ứng dụng nào vẫn chạy khi đứt đường?")
        more = _zone_buttons(goal, zones) if kind == PRIORITIZE else _zone_buttons(goal, ["guest"]) if kind == RESTRAIN else []
        return lost + q, [{"label": v, "send": v, "goal": {**goal, "app": k}} for k, v in APPS.items()] + more
    q = "Trụ sở là đầu chung của mọi đường WAN, đường đi được đặt theo từng chi nhánh. Áp cho chi nhánh nào?"
    codes = [(c, f"{c} ({v.get('city')})" if v.get("city") else c) for c, v in sorted((spots or {}).items()) if not v.get("hub")]
    return q, [{"label": n, "send": n, "goal": {**goal, "sites": [c], "hub": False}} for c, n in codes] + [
        {"label": "Mọi chi nhánh", "send": "Mọi chi nhánh", "goal": {**goal, "sites": None, "hub": False}}]


def log(a, said, goal, need):
    """Dòng nhật ký một câu mục tiêu, để đối chiếu phần học máy đọc với phần LLM đoán"""
    print("[mục tiêu]", json.dumps({"hoc_may": a["guess"], "p": round(a["p"], 2), "tu_khoa": a["signs"], "llm": said, "ra": goal, "thieu": need}, ensure_ascii=False), flush=True)
