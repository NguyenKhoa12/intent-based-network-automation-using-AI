import random
import re

from .features import tokenize

PER_TYPE = 800
PER_KHAC = 600
LOWER_RATE = 0.12

SYN = {
    "pre": ["Hãy ", "Giúp tôi ", "Vui lòng ", "Mình muốn ", "Cần ", "Yêu cầu: ", "Please ", "Tôi muốn ", "Làm ơn "],
    "suf": [".", " nhé", " giúp mình", " ngay", " giúp tôi", "!"],
    "tao": ["Tạo", "Tạo", "Tạo", "Lập", "Thiết lập", "Dựng", "Khởi tạo", "Create", "Cấu hình", "Tạo mới", "Định nghĩa"],
    "cho": ["cho", "cho", "gồm", "cho các máy", "cho máy", "với", "gồm các host", "for", "áp dụng cho", "dành cho",
            "bao gồm", "gồm các máy", "cho các host"],
    "ten": ["tên", "tên", "có tên", "đặt tên", "tên là", "named", "gọi là", "name", "called",
            "đặt là"],
    "phong": ["phòng", "cho phòng", "bộ phận", "của phòng", "nhóm", "department"],
    "gan": ["Gán", "Đưa", "Cho", "Đặt", "Chuyển", "Put", "Assign", "Gom", "Nhóm", "Gộp", "Xếp"],
    "vao": ["vào", "vào", "vào chung", "sang", "to", "into", "in", "vô"],
    "thuoc": ["thuộc", "nằm trong", "ở trong", "dùng chung", "là thành viên của"],
    "chan": ["Chặn", "Chặn", "Chặn", "Block", "Deny", "Cấm", "Ngăn", "Ngăn chặn", "Không cho", "Không cho phép", "Cô lập",
             "Đừng cho", "Đừng để"],
    "truycap": ["truy cập", "truy cập", "kết nối tới", "kết nối đến", "kết nối", "liên lạc với", "gửi gói tin đến", "đến",
                "tới", "ping tới", "to", "access", "nói chuyện với", "đi tới", "vào"],
    "khongduoc": ["không được", "không được phép", "không thể", "cannot", "must not", "bị cấm"],
    "ketnoi": ["kết nối", "lưu lượng", "truy cập", "traffic", "liên lạc", "giao tiếp"],
    "lienlac": ["liên lạc", "nói chuyện", "kết nối với nhau", "liên lạc với nhau", "giao tiếp", "thấy nhau"],
    "lan": ["LAN", "LAN", "LAN", "LAN", "mạng LAN", "LAN mới", "LAN riêng"],
    "lan_x": ["mạng", "mạng riêng cho phòng", "mạng con", "phân đoạn mạng", "mạng cho phòng", "mạng riêng", "phân đoạn"],
    "dai": ["dải", "dải IP", "subnet", "với dải", "dùng dải", "địa chỉ", "with subnet", "mạng", "với dải IP", "IP"],
    "gom": ["gồm", "gồm", "có", "với", "thêm", "with", "kèm"],
    "moi_host": ["host mới", "host mới", "máy mới", "thiết bị mới", "new hosts", "host", "máy trạm mới", "PC mới", "máy"],
    "noi": ["nối vào", "nối vào", "nối với", "nối lên", "gắn vào", "uplink", "connect to", "cắm vào", "kết nối vào",
            "connected to"],
    "them": ["Thêm", "Thêm", "Bổ sung", "Add", "Đưa", "Gắn", "Cho thêm"],
    "them_lc": ["thêm", "thêm", "bổ sung", "add", "có thêm", "nhận thêm"],
    "vao_lan": ["vào", "vào", "sang", "to", "into", "vô", "cho"],
    "chuyen": ["Chuyển", "Đưa", "Di chuyển", "Move"],
    "morong": ["Mở rộng", "Bổ sung cho", "Tăng cho"],
    "thamgia": ["tham gia", "gia nhập", "vào", "join", "nhập vào"],
    "xoa": ["Xóa", "Xóa", "Xoá", "Gỡ bỏ", "Gỡ", "Hủy", "Delete", "Remove", "Bỏ", "Loại bỏ", "Dẹp", "Xóa bỏ",
            "Thu hồi", "Giải tán"],
    "xoa_lc": ["xóa", "xoá", "gỡ bỏ", "hủy", "delete", "bỏ"],
    "tai": ["tại", "tại", "ở", "của", "cho", "at", "for"],
    "moi_cn": ["mọi chi nhánh", "tất cả chi nhánh", "toàn bộ chi nhánh", "all branches", "các chi nhánh", "mọi site"],
    "di": ["đi", "đi", "đi", "đi qua", "đi đường", "chạy qua", "dùng", "dùng đường", "ưu tiên", "ưu tiên đường", "qua", "via",
           "sử dụng", "route qua"],
    "du_phong": ["dự phòng", "dự phòng", "dự phòng", "fallback", "đường dự phòng là", "dự phòng bằng", "phương án dự phòng",
                 "dự phòng qua"],
    "hong": ["hỏng", "lỗi", "sự cố", "down", "gặp sự cố", "chập chờn", "không đạt"],
    "mat": ["mất", "mất kết nối", "hỏng", "lỗi"],
    "chuyen_sang": ["chuyển sang", "chuyển qua", "dùng", "đi", "đổi sang", "sang"],
    "luuluong": ["lưu lượng", "traffic", "các cuộc", "ứng dụng"],
    "uutien": ["Ưu tiên", "Dùng", "Chọn", "Prefer"],
    "tre": ["trễ", "trễ", "độ trễ", "trễ dưới", "độ trễ tối đa", "latency", "delay", "RTT", "trễ không quá", "trễ tối đa"],
    "jitter": ["jitter", "jitter", "jitter dưới", "jitter tối đa", "jitter không quá"],
    "loss": ["mất gói", "mất gói", "tỷ lệ mất gói", "packet loss", "loss", "mất gói dưới", "mất gói không quá"],
    "gioihan": ["Giới hạn", "Giới hạn", "Giới hạn", "Hạn chế", "Limit", "Khống chế", "Đặt giới hạn", "Cấp", "Giới hạn lại"],
    "bangthong": ["băng thông", "băng thông", "tốc độ", "bandwidth", "tốc độ mạng", "băng thông tối đa", "lưu lượng"],
    "con": ["còn", "ở mức", "tối đa", "xuống", "là", "không quá", "ở", "chỉ", ":", "tối đa là"],
    "mbps": ["Mbps", "Mbps", "Mbps", "mbps", "Mb/s", "Mbit/s", "M"],
    "moimay": ["mỗi máy", "mỗi host", "mỗi chiều", "cho mỗi máy", "per host"],
    "dinhtuyen": ["Định tuyến", "Định tuyến", "Định tuyến", "Bật định tuyến", "Thiết lập định tuyến", "Cấu hình định tuyến",
                  "Route", "Routing", "Mở định tuyến", "Tạo định tuyến"],
    "lienlac2": ["liên lạc với", "liên lạc được với", "kết nối với", "kết nối được với", "nói chuyện với", "thông với",
                 "truy cập", "đi sang", "giao tiếp với", "truy cập được"],
    "duoc": ["được", "có thể", "cần", "phải"],
    "giua": ["giữa", "giữa", "cho", "between"],
    "baodam": ["Bảo đảm", "Đảm bảo", "Bảo đảm tối thiểu", "Đảm bảo tối thiểu", "Đảm bảo ít nhất", "Giữ tối thiểu",
               "Guarantee", "Cấp tối thiểu", "Dành tối thiểu"],
    "baodam_lc": ["bảo đảm", "đảm bảo", "bảo đảm tối thiểu", "đảm bảo tối thiểu", "tối thiểu", "ít nhất", "guarantee"],
    "truycap2": ["truy cập", "truy cập", "kết nối tới", "kết nối đến", "kết nối", "đi tới", "vào", "sang", "tới", "access",
                 "mở kết nối tới"],
    "cua": ["của", "trên", "ở", "tới", "đến", "sang", "on", "of"],
    "router": ["Trên router gateway,", "ACL:", "Router gateway:", "Tại gateway,", "ACL trên router:"],
}

TEMPLATES = {
    "vlan": [
        "[tao] VLAN {vlan_id} [ten] {vlan_name} [cho] {hosts}",
        "[tao] VLAN {vlan_id} [ten] {vlan_name} [cho] {hosts}",
        "[tao] VLAN {vlan_id} [cho] {hosts}",
        "[tao] VLAN {vlan_id} [ten] {vlan_name}",
        "[tao] VLAN{vlan_id} [cho] {hosts}",
        "[tao] VLAN số {vlan_id} [ten] {vlan_name} [cho] {hosts}",
        "[tao] VLAN có ID {vlan_id} [cho] {hosts}",
        "VLAN {vlan_id} [ten] {vlan_name} [cho] {hosts}",
        "VLAN {vlan_id} [cho] {hosts}",
        "VLAN {vlan_id} [phong] {vlan_name} [cho] {hosts}",
        "[tao] VLAN {vlan_id} [phong] {vlan_name} [cho] {hosts}",
        "[tao] VLAN {vlan_id} ({vlan_name}) [cho] {hosts}",
        "[tao] VLAN {vlan_id} [cho] {hosts}, [ten] {vlan_name}",
        "[gan] {hosts} [vao] VLAN {vlan_id}",
        "[gan] {hosts} [vao] VLAN {vlan_id} [ten] {vlan_name}",
        "{hosts} [thuoc] VLAN {vlan_id}",
        "{hosts} [thuoc] VLAN {vlan_id} [ten] {vlan_name}",
        "[tao] VLAN [ten] {vlan_name} với ID {vlan_id} [cho] {hosts}",
        "Create VLAN {vlan_id} named {vlan_name} for {hosts}",
        "Put {hosts} in VLAN {vlan_id}",
        "[tao] một VLAN mới số {vlan_id} để gom {hosts}, [ten] {vlan_name}",
        "Cần VLAN mới số {vlan_id} [cho] {hosts}, [ten] {vlan_name}",
    ],
    "block": [
        "[chan] {src} [truycap] {dst}",
        "[chan] {src} [truycap] {dst}",
        "{src} [khongduoc] [truycap] {dst}",
        "[chan] [ketnoi] từ {src} đến {dst}",
        "[chan] [ketnoi] từ {src} tới {dst}",
        "[chan] [ketnoi] giữa {src} và {dst}",
        "Cách ly {src} khỏi {dst}",
        "Cách ly {src} với {dst}",
        "Không cho {src} [truycap] {dst}",
        "Không cho phép {src} [truycap] {dst}",
        "Block traffic from {src} to {dst}",
        "Deny {src} to {dst}",
        "[chan] {src} và {dst} [lienlac]",
        "{src} và {dst} không được [lienlac]",
        "[chan] {src} -> {dst}",
        "[chan] truy cập từ {src} vào {dst}",
        "Cấm {src} [truycap] {dst}",
    ],
    "lan": [
        "[tao] [lan] {lan_name} {subnet} [cho] {hosts}",
        "[tao] [lan] {lan_name} {subnet} [cho] {hosts}",
        "[tao] LAN {lan_name} {subnet} VLAN {vlan_id} [cho] {hosts}",
        "[tao] LAN {lan_name} {subnet} [gom] {new_hosts} [moi_host], {new_switch} [noi] {switch}",
        "[tao] LAN {lan_name} {subnet} [gom] {new_hosts} [moi_host], [noi] {switch}",
        "[tao] LAN {lan_name} {subnet} [gom] {new_hosts} [moi_host]",
        "[tao] LAN {lan_name} {subnet} [cho] {hosts} [gom] {new_hosts} [moi_host]",
        "[tao] LAN {lan_name} {subnet} VLAN {vlan_id} [cho] {hosts} [gom] {new_hosts} [moi_host], {new_switch} [noi] {switch}",
        "[tao] LAN {lan_name} {subnet} VLAN {vlan_id} [gom] {new_hosts} [moi_host], [noi] {switch}",
        "[tao] [lan] [ten] {lan_name} [dai] {subnet} [cho] {hosts}",
        "[tao] [lan] [ten] {lan_name} [dai] {subnet} [gom] {hosts} và {new_hosts} [moi_host]",
        "[tao] [lan_x] {lan_name} {subnet} [cho] {hosts}",
        "[tao] [lan_x] {lan_name} [dai] {subnet} [gom] {new_hosts} [moi_host]",
        "[tao] LAN {lan_name} [dai] {subnet} VLAN {vlan_id} [cho] {hosts}",
        "[tao] LAN {lan_name} {subnet} [cho] {hosts}, thêm {new_hosts} [moi_host] và {new_switch} [noi] {switch}",
        "[tao] LAN {lan_name} {subnet} [gom] {new_hosts} [moi_host] và {new_switch} [noi] {switch}",
        "LAN {lan_name} {subnet} [cho] {hosts}",
        "Create LAN {lan_name} {subnet} for {hosts}",
        "Create LAN {lan_name} with subnet {subnet} and {new_hosts} new hosts connected to {switch}",
    ],
    "lan_add": [
        "[them] {new_hosts} [moi_host] [vao_lan] LAN {lan_name}",
        "[them] {new_hosts} [moi_host] [vao_lan] LAN {lan_name}",
        "[them] {hosts} [vao_lan] LAN {lan_name}",
        "[them] {hosts} [vao_lan] LAN {lan_name}",
        "[them] {new_hosts} [moi_host] [vao_lan] LAN {lan_name}, [noi] {switch}",
        "[them] {new_hosts} [moi_host] [vao_lan] LAN {lan_name} [noi] {switch}",
        "[morong] LAN {lan_name} [them_lc] {new_hosts} [moi_host]",
        "[morong] LAN {lan_name} [them_lc] {new_hosts} [moi_host] [noi] {switch}",
        "[morong] LAN {lan_name} [them_lc] {hosts}",
        "Cho {hosts} [thamgia] LAN {lan_name}",
        "[chuyen] {hosts} [vao_lan] LAN {lan_name}",
        "LAN {lan_name} [them_lc] {hosts}",
        "LAN {lan_name} [them_lc] {new_hosts} [moi_host]",
        "Add {hosts} to LAN {lan_name}",
        "Add {new_hosts} new hosts to LAN {lan_name}",
        "[them] {hosts} và {new_hosts} [moi_host] [vao_lan] LAN {lan_name}",
        "[them] vào LAN {lan_name} {new_hosts} [moi_host]",
        "[them] vào LAN {lan_name} {hosts}",
    ],
    "lan_delete": [
        "[xoa] LAN {lan_name}",
        "[xoa] LAN {lan_name}",
        "[xoa] LAN [ten] {lan_name}",
        "[xoa] [lan] {lan_name}",
        "[xoa] LAN {lan_name} đi",
        "[xoa] [lan_x] {lan_name}",
        "Delete LAN {lan_name}",
        "LAN {lan_name}: [xoa_lc]",
        "[xoa] toàn bộ LAN {lan_name}",
        "Không dùng LAN {lan_name} nữa, [xoa_lc] đi",
        "[xoa] intent LAN {lan_name}",
        "Remove the LAN [ten] {lan_name}",
        "LAN {lan_name} không cần nữa, [xoa_lc] đi",
    ],
    "sdwan": [
        "{app} [tai] {site} [di] {preferred}, [du_phong] {fallback}",
        "{app} [tai] {site} [di] {preferred}, [du_phong] {fallback}",
        "{app} [tai] {site} [di] {preferred}, [du_phong] {fallback}, [tre] {latency} ms",
        "{app} [tai] {site} [di] {preferred}, [du_phong] {fallback}, [tre] {latency} ms, [jitter] {jitter} ms, [loss] {loss}%",
        "{app} [tai] [moi_cn] [di] {preferred}, [du_phong] {fallback}",
        "{app} [tai] [moi_cn] [di] {preferred}, [du_phong] {fallback}, [tre] {latency} ms, [jitter] {jitter} ms, [loss] {loss}%",
        "{app} [tai] [moi_cn] [di] {preferred}, [tre] {latency} ms, [jitter] {jitter} ms, [loss] {loss}%",
        "{app} [tai] {site} [di] {preferred}",
        "{app} [tai] {site} [di] {preferred}, [tre] {latency} ms",
        "{app} [tai] {site} [di] {preferred}, [loss] {loss}%",
        "{app} [tai] {site} [di] {preferred}, [du_phong] {fallback}, [jitter] {jitter} ms",
        "{app} [tai] {site} [di] {preferred}, [du_phong] {fallback}, [loss] {loss}%",
        "{app} [tai] {site} [di] {preferred} [du_phong] {fallback} [tre] {latency}ms [jitter] {jitter}ms [loss] {loss}%",
        "{app} [tai] {site} [di] {preferred} [du_phong] {fallback}",
        "{app} [tai] [moi_cn] [di] {preferred}",
        "Cho [luuluong] {app_noall} [tai] {site} [di] {preferred}, nếu {pref_o} [hong] thì [chuyen_sang] {fallback}",
        "{app} [tai] {site} [di] {preferred}, nếu {pref_o} [hong] thì [chuyen_sang] {fallback}",
        "{app} [tai] {site} [di] {preferred}, khi [mat] {pref_o} thì [chuyen_sang] {fallback}",
        "{app} [tai] {site} [di] {preferred}, nếu [hong] thì [chuyen_sang] {fallback}",
        "[uutien] {preferred} cho {app} [tai] {site}, [du_phong] {fallback}",
        "[uutien] {preferred} cho {app} [tai] [moi_cn]",
        "{app} [tai] {site}: {preferred} là đường chính, {fallback} là đường dự phòng",
        "{app} at {site} via {preferred}, fallback {fallback}, latency {latency} ms",
        "{app} at {site} via {preferred}",
        "SD-WAN: {app} [tai] {site} [di] {preferred}, [du_phong] {fallback}",
        "{app} [tai] {site} [di] {preferred} và lấy {fallback} làm dự phòng",
        "Với {site}, cho {app} [di] {preferred}, lấy {fallback} làm dự phòng",
        "[tai] {site}, {app} [di] {preferred}, {fallback} để dự phòng",
        "{app} at {site} via {preferred} with {fallback} as backup",
        "{app} [tai] {site} [di] {preferred} là chính, {fallback} là phụ",
        "Cho {app} của {site} [di] {preferred}, [hong] thì [chuyen_sang] {fallback}",
    ],
    "qos": [
        "[gioihan] [bangthong] {hosts} [con] {rate} [mbps]",
        "[gioihan] [bangthong] {hosts} [con] {rate} [mbps]",
        "[gioihan] [bangthong] của {hosts} [con] {rate} [mbps]",
        "[gioihan] [bangthong] cho {hosts} {rate} [mbps]",
        "[gioihan] [bangthong] {hosts} {rate} [mbps] [moimay]",
        "[gioihan] {hosts} [con] {rate} [mbps]",
        "[gioihan] {hosts} {rate} [mbps]",
        "{hosts} chỉ được dùng tối đa {rate} [mbps]",
        "{hosts} tối đa {rate} [mbps]",
        "[bangthong] tối đa của {hosts} là {rate} [mbps]",
        "[bangthong] của {hosts} không quá {rate} [mbps]",
        "Không cho {hosts} dùng quá {rate} [mbps]",
        "Mỗi máy {hosts} chỉ được {rate} [mbps]",
        "QoS: [gioihan] {hosts} {rate} [mbps]",
        "Rate limit {hosts} to {rate} Mbps",
        "Limit bandwidth of {hosts} to {rate} Mbps",
        "Giảm tốc độ {hosts} xuống {rate} [mbps]",
        "Đặt băng thông tối đa {rate} [mbps] cho {hosts}",
        "Cấp cho {hosts} {rate} [mbps]",
        "[baodam] {min} [mbps] cho {hosts}",
        "[baodam] {min} [mbps] cho {hosts}",
        "[baodam] [bangthong] {min} [mbps] cho {hosts}",
        "{hosts} [baodam_lc] {min} [mbps]",
        "{hosts} luôn có ít nhất {min} [mbps]",
        "Guarantee {min} Mbps for {hosts}",
        "{p_high} {hosts}",
        "{p_high} lưu lượng của {hosts}",
        "{p_high} {hosts}",
        "{p_low} {hosts}",
        "{p_low} lưu lượng của {hosts}",
        "Cho {hosts} {p_low_tail}",
        "Cho {hosts} {p_high_tail}",
        "[baodam] {min} [mbps] cho {hosts}, {p_high_tail}",
        "[gioihan] {hosts} tối đa {rate} [mbps], [baodam_lc] {min} [mbps]",
        "{hosts}: tối đa {rate} [mbps], [baodam_lc] {min} [mbps]",
        "[gioihan] [bangthong] {hosts} {rate} [mbps], {p_low_tail}",
        "QoS cho {hosts}: [baodam_lc] {min} [mbps], {p_high_tail}",
    ],
    "acl": [
        "[chan] {a_src} [truycap2] {a_dst}",
        "[chan] {a_src} [truycap2] {a_dst}",
        "[chan] {a_src} [truycap2] {svc} [cua] {a_dst}",
        "[chan] {a_src} [truycap2] {svc} [cua] {a_dst}",
        "[chan] {a_src} dùng {svc} tới {a_dst}",
        "[chan] {svc} từ {a_src} sang {a_dst}",
        "[chan] {svc} từ {a_src} đến {a_dst}",
        "[chan] {svc} từ {a_src} tới {a_dst}",
        "{a_src} [khongduoc] [truycap2] {a_dst}",
        "{a_src} [khongduoc] {svc} sang {a_dst}",
        "{a_src} [khongduoc] [truycap2] {svc} [cua] {a_dst}",
        "Cấm {a_src} {svc} sang {a_dst}",
        "Không cho {a_src} [truycap2] {a_dst}",
        "Không cho {a_src} [truycap2] {svc} [cua] {a_dst}",
        "[router] [chan] {a_src} [truycap2] {a_dst}",
        "[router] [chan] {svc} từ {a_src} tới {a_dst}",
        "Block {svc} from {a_src} to {a_dst}",
        "Block {a_src} from accessing {a_dst}",
        "Deny {a_src} to {a_dst}",
    ],
    "route": [
        "[dinhtuyen] [giua] LAN {r_lan} và LAN {r_lan}",
        "[dinhtuyen] [giua] LAN {r_lan} và LAN {r_lan}",
        "[dinhtuyen] [giua] LAN {r_lan}, LAN {r_lan} và LAN {r_lan}",
        "[dinhtuyen] [giua] VLAN {r_vlan} và VLAN {r_vlan}",
        "[dinhtuyen] [giua] VLAN {r_vlan} và VLAN {r_vlan}",
        "Cho LAN {r_lan} [lienlac2] LAN {r_lan}",
        "Cho phép LAN {r_lan} [lienlac2] LAN {r_lan}",
        "Cho VLAN {r_vlan} [lienlac2] VLAN {r_vlan}",
        "Cho phép VLAN {r_vlan} [lienlac2] VLAN {r_vlan}",
        "LAN {r_lan} và LAN {r_lan} [duoc] [lienlac]",
        "VLAN {r_vlan} và VLAN {r_vlan} [duoc] [lienlac]",
        "Nối thông LAN {r_lan} với LAN {r_lan}",
        "Nối thông VLAN {r_vlan} với VLAN {r_vlan}",
        "Route between LAN {r_lan} and LAN {r_lan}",
        "Inter-VLAN routing [giua] VLAN {r_vlan} và VLAN {r_vlan}",
        "[dinhtuyen] liên VLAN cho LAN {r_lan} và LAN {r_lan}",
        "Máy LAN {r_lan} [duoc] truy cập LAN {r_lan}",
        "Cho LAN {r_lan} và LAN {r_lan} [lienlac]",
    ],
    "khac": [
        "Băng thông tối thiểu {o_num} Mbps cho LAN {o_name}",
        "Ưu tiên QoS cho {o_app}",
        "Ưu tiên lưu lượng {o_app}",
        "QoS cho {o_host}",
        "Tăng tốc độ cho {o_host}",
        "Tăng băng thông cho {o_host}",
        "Cho phép {o_host} [truycap] {o_host}",
        "Allow {o_host} to {o_host}",
        "Bỏ chặn {o_host} và {o_host}",
        "Mở kết nối giữa {o_host} và {o_host}",
        "Cách ly VLAN {o_num} và VLAN {o_num}",
        "Tách VLAN {o_num} khỏi VLAN {o_num}",
        "Kiểm tra kết nối từ {o_host} tới {o_host}",
        "Ping {o_host} {o_host}",
        "Ping từ {o_host} đến {o_host}",
        "Đo băng thông giữa {o_host} và {o_host}",
        "Khởi động lại switch {o_switch}",
        "Tắt cổng {o_num} trên {o_switch}",
        "Bật STP trên {o_switch}",
        "Tạo tài khoản {o_name}",
        "Sao lưu cấu hình switch {o_switch}",
        "Cập nhật firmware cho {o_switch}",
        "Cấp IP động cho {o_host}",
        "Bật DHCP cho LAN {o_name}",
        "Đổi IP của {o_host} thành {o_subnet}",
        "Đo SLA đường {o_wan}",
        "Giả lập đường {o_wan} trễ {o_num} ms",
        "Tắt liên kết {o_wan}",
        "Rollback về phiên bản {o_num}",
        "Đưa {o_host} ra khỏi LAN {o_name}",
        "Rút {o_host} khỏi LAN {o_name}",
        "Đổi tên LAN {o_name} thành {o_name}",
        "Hạn chế tốc độ của {o_host}",
        "Cho {o_host} và {o_host} liên lạc lại với nhau",
        "Cho {o_host} truy cập lại {o_host}",
        "Đặt địa chỉ IP {o_subnet} cho {o_host}",
        "Xin chào", "Chào bạn", "Hello", "Cảm ơn", "Bạn là ai", "Test", "abc", "Hôm nay trời đẹp quá", "OK",
        "Giúp tôi với", "Hiển thị trạng thái mạng", "Xem danh sách intent", "Liệt kê các VLAN", "Đổi mật khẩu admin",
        "Chạy mạng", "Dừng mạng", "Áp dụng lại toàn bộ intent", "Mạng đang chạy bình thường không",
    ],
}

NAMES = ["KeToan", "KyThuat", "NhanSu", "KinhDoanh", "Marketing", "IT", "HanhChinh", "PhapChe", "BanGiamDoc", "Kho",
         "LeTan", "DuAn", "CSKH", "Sales", "Lab", "DaoTao", "TaiChinh", "Server", "Guest", "Camera", "Wifi", "Khach",
         "SanXuat", "NghienCuu", "QuanLy", "BaoVe", "YTe", "ThuVien", "Dev", "QA", "Ops", "HR", "Finance", "Admin"]
SYLL = ["ke", "toan", "ky", "thuat", "nhan", "su", "kinh", "doanh", "hanh", "chinh", "phap", "che", "du", "an", "dao",
        "tai", "san", "xuat", "nghien", "cuu", "quan", "ly", "bao", "ve", "thu", "vien", "khach", "hang", "van", "phong",
        "giam", "doc", "truyen", "thong", "mua", "ban", "kiem", "dinh", "thiet", "hoc", "vu", "ho", "tro", "ky"]
NUMBER_WORDS = ["một", "hai", "ba", "bốn", "năm", "sáu", "bảy", "tám", "chín", "mười"]
SWITCHES = ["core", "s", "acc", "dist", "agg", "sw", "leaf", "edge", "access"]
APP_FORMS = {
    "voip": ["thoại", "Thoại", "Thoại (VoIP)", "VoIP", "gọi điện", "điện thoại", "SIP", "cuộc gọi thoại", "thoại IP"],
    "video": ["họp video", "Họp video", "video", "họp trực tuyến", "hội nghị truyền hình", "Zoom", "meeting", "video call"],
    "erp": ["ERP", "ERP / nghiệp vụ", "nghiệp vụ", "SAP", "phần mềm ERP", "ứng dụng nghiệp vụ", "hệ thống ERP"],
    "web": ["web", "Web", "HTTP", "HTTPS", "lướt web", "truy cập web", "duyệt web"],
    "backup": ["sao lưu", "Sao lưu dữ liệu", "backup", "sao lưu dữ liệu", "Backup"],
    "all": ["mọi lưu lượng", "Mọi lưu lượng", "tất cả lưu lượng", "toàn bộ lưu lượng", "all traffic", "mọi ứng dụng",
            "lưu lượng mặc định", "Toàn bộ lưu lượng"],
}
WAN_FORMS = {
    "mpls": ["MPLS", "MPLS", "mpls", "kênh MPLS"],
    "internet": ["Internet", "Internet", "internet", "băng rộng", "broadband", "Internet băng rộng", "Internet công cộng"],
    "lte": ["LTE", "LTE", "LTE/4G", "4G", "5G", "di động", "mạng di động", "4G/LTE"],
}
SITE_FORMS = ["CN{n}", "CN{n}", "CN{n}", "CN {n}", "chi nhánh {n}", "Chi nhánh {n}", "branch {n}", "CN-{n}", "cn{n}"]
SITE_NAMES = ["HCM", "HN", "DN", "CT"]
LATENCY = [20, 30, 40, 50, 60, 80, 100, 120, 150, 200, 250, 300, 500]
JITTER = [5, 10, 15, 20, 30, 50, 100]
LOSS = [0.5, 1, 1.5, 2, 3, 5, 10]
SERVICE_FORMS = {
    "web": ["web", "Web", "HTTP", "HTTPS", "trang web"], "ssh": ["SSH", "ssh"], "telnet": ["Telnet", "telnet"],
    "ping": ["ping", "Ping", "ICMP"], "dns": ["DNS", "dns"], "ftp": ["FTP", "ftp"],
    "rdp": ["Remote Desktop", "RDP", "máy tính từ xa", "remote desktop"], "smb": ["chia sẻ file", "SMB", "file share"],
}
PRIO_FORMS = {
    "high": (["Ưu tiên", "Ưu tiên", "Ưu tiên cao cho", "Đặt mức ưu tiên cao cho", "Ưu tiên băng thông cho", "Prioritize",
              "Ưu tiên lưu lượng cho"], ["mức ưu tiên cao", "được ưu tiên", "ưu tiên cao", "high priority"]),
    "low": (["Ưu tiên thấp cho", "Đặt mức ưu tiên thấp cho", "Hạ ưu tiên của", "Low priority for", "Giảm ưu tiên của"],
            ["mức ưu tiên thấp", "ưu tiên thấp", "low priority"]),
}

DEFAULTS = {
    "vlan": {"vlan_id": None, "name": "", "hosts": []},
    "block": {"src": None, "dst": None},
    "lan": {"name": None, "subnet": None, "vlan_id": None, "hosts": [], "new_hosts": 0, "new_switch": False, "switch": None},
    "lan_add": {"name": None, "hosts": [], "new_hosts": 0, "switch": None},
    "lan_delete": {"name": None},
    "sdwan": {"app": None, "site": None, "preferred": None, "fallback": None,
              "sla": {"latency": None, "jitter": None, "loss": None}},
    "qos": {"hosts": [], "rate": None, "min": None, "priority": None},
    "route": {"lans": [], "vlans": []},
    "acl": {"src": None, "src_vlan": None, "dst": None, "dst_vlan": None, "service": None},
    "khac": None,
}


def _host(r, ctx):
    """Tên máy ngẫu nhiên chưa dùng trong câu"""
    while True:
        h = f"h{r.randint(1, 16) if r.random() < 0.7 else r.randint(17, 60)}"
        if h not in ctx["used"]:
            ctx["used"].add(h)
            return h


def _host_text(r, h):
    """Tên máy viết thường, đôi khi viết hoa"""
    return h.upper() if r.random() < 0.05 else h


def _name(r, ctx):
    """Tên LAN ngẫu nhiên (tên có sẵn, ghép âm tiết, kèm số)"""
    x = r.random()
    if x < 0.5:
        s = r.choice(NAMES)
    elif x < 0.85:
        s = "".join(w.capitalize() for w in r.sample(SYLL, r.choice([2, 2, 3])))
    else:
        s = r.choice(NAMES + ["Phong", "Tang", "Lab", "Khu"]) + str(r.randint(1, 9))
    return s.lower() if ctx["lower"] or r.random() < 0.05 else s


def _number(r, v):
    """Số -> chữ trong câu: 60, 0.5 hoặc 0,5."""
    if float(v).is_integer():
        return str(int(v))
    s = str(v)
    return s.replace(".", ",") if r.random() < 0.3 else s


def _wan(r, ctx, slot, gold):
    """Điền đường WAN ngẫu nhiên khác đường ưu tiên"""
    keys = [k for k in WAN_FORMS if k != ctx.get("preferred")]
    k = r.choice(keys)
    ctx[slot] = k
    gold[slot] = k
    return [(r.choice(WAN_FORMS[k]), slot)]


def _sla(slot, pool):
    """Tạo hàm điền một ngưỡng SLA từ danh sách giá trị"""
    def fill(r, ctx, gold):
        """Điền một ngưỡng SLA"""
        v = r.choice(pool) if r.random() < 0.8 else r.randint(1, 400)
        gold["sla"][slot] = float(v)
        return [(_number(r, v), slot)]
    return fill


def _f_hosts(r, ctx, gold):
    """Điền 1–4 tên máy với cách nối khác nhau"""
    k = r.choices([1, 2, 3, 4], [30, 35, 20, 15])[0]
    pieces = []
    for i in range(k):
        if i:
            last = i == k - 1
            pieces.append((r.choice([", ", " và ", " and ", ", ", " "] if last else [", ", ", ", " ", ","]), None))
        h = _host(r, ctx)
        gold["hosts"].append(h)
        pieces.append((_host_text(r, h), "host"))
    return pieces


def _f_one_host(slot):
    """Tạo hàm điền một tên máy vào trường slot"""
    def fill(r, ctx, gold):
        """Điền một tên máy"""
        h = _host(r, ctx)
        gold[slot] = h
        return [(_host_text(r, h), slot)]
    return fill


def _f_vlan_id(r, ctx, gold):
    """Điền VLAN ID ngẫu nhiên"""
    v = r.randint(1, 20) * 10 if r.random() < 0.6 else r.randint(2, 4094)
    gold["vlan_id"] = v
    return [(str(v), "vlan_id")]


def _f_name(slot):
    """Tạo hàm điền tên LAN"""
    def fill(r, ctx, gold):
        """Điền tên LAN vào mẫu câu"""
        s = _name(r, ctx)
        gold["name"] = s
        return [(s, slot)]
    return fill


def _f_subnet(r, ctx, gold):
    """Điền dải IP riêng ngẫu nhiên"""
    x = r.random()
    if x < 0.5:
        ip, pre = f"192.168.{r.randint(0, 255)}.0", 24
    elif x < 0.75:
        ip, pre = f"10.{r.randint(0, 255)}.{r.randint(0, 255)}.0", r.choice([24, 24, 16, 25, 26])
    else:
        ip, pre = f"172.{r.randint(16, 31)}.{r.randint(0, 255)}.0", r.choice([24, 24, 16, 27, 28])
    gold["subnet"] = f"{ip}/{pre}"
    return [(f"{ip} / {pre}" if r.random() < 0.03 else f"{ip}/{pre}", "subnet")]


def _f_new_hosts(r, ctx, gold):
    """Điền số máy mới (chữ hoặc số)"""
    n = r.randint(1, 9) if r.random() < 0.95 else 10
    gold["new_hosts"] = n
    return [(NUMBER_WORDS[n - 1] if r.random() < 0.25 else str(n), "new_hosts")]


def _f_switch(r, ctx, gold):
    """Điền tên switch ngẫu nhiên"""
    p, n = r.choice(SWITCHES), r.randint(1, 6)
    p = f"c{r.randint(1, 7)}{p}" if r.random() < 0.5 else p
    gold["switch"] = f"{p}{n}"
    return [(f"{p} {n}" if r.random() < 0.15 else f"{p}{n}", "switch")]


def _f_new_switch(r, ctx, gold):
    """Điền cụm từ switch mới"""
    gold["new_switch"] = True
    return [(r.choice(["switch mới", "switch mới", "sw mới", "new switch", "một switch mới", "switch riêng"]), "new_switch")]


def _f_app(allow_all=True):
    """Tạo hàm điền tên ứng dụng (có / không có "mọi ứng dụng")"""
    def fill(r, ctx, gold):
        """Điền tên ứng dụng"""
        k = r.choice([a for a in APP_FORMS if allow_all or a != "all"])
        gold["app"] = k
        return [(r.choice(APP_FORMS[k]), "app")]
    return fill


def _f_site(r, ctx, gold):
    """Điền chi nhánh (CN số hoặc tên site)"""
    if r.random() < 0.05:
        s = r.choice(SITE_NAMES)
        gold["site"] = s
        return [("site ", None), (s, "site")]
    n = r.choice([1, 1, 1, 2, 2, 2, 3, 3, r.randint(4, 9)])
    gold["site"] = f"CN{n}"
    return [(r.choice(SITE_FORMS).format(n=n), "site")]


def _f_rate(r, ctx, gold):
    """Điền băng thông tối đa (Mbps)"""
    v = r.choice([1, 2, 5, 10, 10, 20, 20, 50, 100, 200, 500]) if r.random() < 0.8 else r.randint(1, 1000)
    gold["rate"] = float(v)
    return [(str(v), "rate")]


def _f_min(r, ctx, gold):
    """Điền băng thông bảo đảm (Mbps)"""
    v = r.choice([1, 2, 5, 10, 10, 20, 20, 30, 50]) if r.random() < 0.8 else r.randint(1, 90)
    gold["min"] = float(v)
    return [(str(v), "min")]


def _f_prio(level, tail):
    """Cách nói mức ưu tiên (đầu câu "Ưu tiên ..." hoặc cuối câu "..., ưu tiên cao"): nhãn O, mức lấy theo từ khóa."""
    def fill(r, ctx, gold):
        """Điền mức ưu tiên QoS"""
        gold["priority"] = level
        return [(r.choice(PRIO_FORMS[level][1 if tail else 0]), None)]
    return fill


def _f_acl_side(side):
    """Một phía của ACL: "LAN <tên>" (nhãn <side>_lan) hoặc "VLAN <số>" (nhãn <side>_vlan), không trùng phía kia."""
    def fill(r, ctx, gold):
        """Điền phía nguồn / đích của ACL (LAN hoặc VLAN)"""
        if r.random() < 0.55:
            while True:
                s = _name(r, ctx)
                if s.casefold() != str(gold.get("src") or "").casefold():
                    break
            gold[side] = s
            return [(r.choice(["LAN ", "LAN ", "mạng LAN "]), None), (s, side + "_lan")]
        while True:
            v = r.randint(1, 20) * 10 if r.random() < 0.6 else r.randint(2, 4094)
            if v != gold.get("src_vlan"):
                break
        gold[side + "_vlan"] = v
        return [("VLAN ", None), (str(v), side + "_vlan")]
    return fill


def _f_service(r, ctx, gold):
    """Điền dịch vụ (web, ssh...)"""
    k = r.choice(list(SERVICE_FORMS))
    gold["service"] = k
    return [(r.choice(SERVICE_FORMS[k]), "service")]


def _f_route_lan(r, ctx, gold):
    """Một LAN của intent định tuyến (câu có hai LAN trở lên, không trùng tên)."""
    while True:
        s = _name(r, ctx)
        if s.casefold() not in {x.casefold() for x in gold["lans"]}:
            break
    gold["lans"].append(s)
    return [(s, "lan_name")]


def _f_route_vlan(r, ctx, gold):
    """Điền một VLAN chưa có trong danh sách định tuyến"""
    while True:
        v = r.randint(1, 20) * 10 if r.random() < 0.6 else r.randint(2, 4094)
        if v not in gold["vlans"]:
            break
    gold["vlans"].append(v)
    return [(str(v), "vlan_id")]


def _f_pref_o(r, ctx, gold):
    """Nhắc lại đường ưu tiên trong vế điều kiện ("nếu MPLS hỏng"): không phải tham số."""
    return [(r.choice(WAN_FORMS[ctx["preferred"]]), None)]


def _o(make):
    """Bọc hàm sinh chữ thành mảnh câu không gán nhãn"""
    return lambda r, ctx, gold: [(make(r, ctx), None)]


FILL = {
    "hosts": _f_hosts,
    "src": _f_one_host("src"),
    "dst": _f_one_host("dst"),
    "vlan_id": _f_vlan_id,
    "vlan_name": _f_name("vlan_name"),
    "lan_name": _f_name("lan_name"),
    "subnet": _f_subnet,
    "new_hosts": _f_new_hosts,
    "switch": _f_switch,
    "new_switch": _f_new_switch,
    "app": _f_app(),
    "app_noall": _f_app(allow_all=False),
    "site": _f_site,
    "preferred": lambda r, ctx, gold: _wan(r, ctx, "preferred", gold),
    "fallback": lambda r, ctx, gold: _wan(r, ctx, "fallback", gold),
    "pref_o": _f_pref_o,
    "rate": _f_rate,
    "r_lan": _f_route_lan,
    "r_vlan": _f_route_vlan,
    "min": _f_min,
    "p_high": _f_prio("high", False),
    "p_low": _f_prio("low", False),
    "p_high_tail": _f_prio("high", True),
    "p_low_tail": _f_prio("low", True),
    "a_src": _f_acl_side("src"),
    "a_dst": _f_acl_side("dst"),
    "svc": _f_service,
    "latency": _sla("latency", LATENCY),
    "jitter": _sla("jitter", JITTER),
    "loss": _sla("loss", LOSS),
    "o_host": _o(lambda r, ctx: _host(r, ctx)),
    "o_num": _o(lambda r, ctx: str(r.choice([10, 20, 30, 50, 100, r.randint(1, 500)]))),
    "o_name": _o(_name),
    "o_switch": _o(lambda r, ctx: f"{r.choice(SWITCHES)}{r.randint(1, 6)}"),
    "o_app": _o(lambda r, ctx: r.choice(r.choice(list(APP_FORMS.values())))),
    "o_wan": _o(lambda r, ctx: r.choice(r.choice(list(WAN_FORMS.values())))),
    "o_subnet": _o(lambda r, ctx: f"192.168.{r.randint(0, 255)}.{r.randint(1, 254)}"),
}
PART_RE = re.compile(r"\{(\w+)\}|\[(\w+)\]")


def _copy(d):
    """Sao chép sâu dict tham số"""
    return None if d is None else {k: (_copy(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v)
                                   for k, v in d.items()}


def render(template, kind, r):
    """Một mẫu -> một câu có nhãn: {"text", "type", "tokens", "tags", "params"}."""
    ctx = {"lower": r.random() < LOWER_RATE, "used": set()}
    gold = _copy(DEFAULTS[kind])
    pieces, pos = [], 0
    for m in PART_RE.finditer(template):
        if m.start() > pos:
            pieces.append((template[pos:m.start()], None))
        if m.group(1):
            pieces += FILL[m.group(1)](r, ctx, gold)
        else:
            pieces.append((r.choice(SYN[m.group(2)]), None))
        pos = m.end()
    pieces.append((template[pos:], None))
    if r.random() < 0.2:
        first = pieces[0][0]
        pieces[0] = (first[:1].lower() + first[1:], pieces[0][1])
        pieces.insert(0, (r.choice(SYN["pre"]), None))
    if r.random() < 0.15:
        pieces.append((r.choice(SYN["suf"]), None))
    if ctx["lower"]:
        pieces = [(t.lower(), s) for t, s in pieces]

    text, spans = "", []
    for t, s in pieces:
        if s:
            spans.append((len(text), len(text) + len(t), s))
        text += t
    tokens, tags, prev = [], [], None
    for tok, a, b in tokenize(text):
        k = next((i for i, (s0, s1, _) in enumerate(spans) if a < s1 and b > s0), None)
        tokens.append(tok)
        tags.append("O" if k is None else ("I-" if k == prev else "B-") + spans[k][2])
        prev = k
    return {"text": text, "type": kind, "tokens": tokens, "tags": tags, "params": gold}


def generate(seed=0):
    """Toàn bộ dữ liệu huấn luyện: PER_TYPE câu mỗi loại intent (chia đều các mẫu), PER_KHAC câu ngoài phạm vi."""
    r = random.Random(seed)
    out = []
    for kind, temps in TEMPLATES.items():
        total = PER_KHAC if kind == "khac" else PER_TYPE
        fixed = [t for t in temps if not PART_RE.search(t)]
        free = [t for t in temps if t not in fixed]
        for t in fixed:
            out += [render(t, kind, r) for _ in range(3)]
        for i in range(total - 3 * len(fixed)):
            out.append(render(free[i % len(free)], kind, r))
    return out
