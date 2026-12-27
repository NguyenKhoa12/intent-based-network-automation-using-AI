import random

SEED = 2712
SLA = {}
P = "protect"
U = "prioritize"
B = "resilient"
K = "restrain"


def vlan(so, ten, *may):
    """Đáp án VLAN"""
    return "vlan", {"vlan_id": so, "name": ten, "hosts": list(may)}


def lan(ten, dai, *may):
    """Đáp án LAN"""
    return "lan", {"name": ten, "subnet": dai, "vlan_id": None, "hosts": list(may), "new_hosts": 0, "new_switch": False, "switch": None}


def wan(app, site, chinh, phu=None, chia=(), peer=None):
    """Đáp án SD-WAN"""
    return "sdwan", {"app": app, "site": site, "peer": peer, "preferred": chinh, "balance": list(chia), "fallback": phu, "sla": {}}


def qos(*may, tran=None, day=None, muc=None):
    """Đáp án băng thông"""
    return "qos", {"hosts": list(may), "rate": tran, "min": day, "priority": muc}


def chan(a, b):
    """Đáp án chặn hai máy"""
    return "block", {"src": a, "dst": b}


def mo(a, b, noi, chi=False, dv=None):
    """Đáp án cho phép giữa hai vùng"""
    return "allow", {"src": a, "dst": b, "site": noi, "service": dv, "only": chi, "deny": False}


def tuyen(*x):
    """Đáp án định tuyến"""
    return "route", {"lans": [v for v in x if isinstance(v, str)], "vlans": [v for v in x if isinstance(v, int)]}


def acl(a, b, dv):
    """Đáp án ACL giữa hai LAN hoặc VLAN"""
    p = {"src": None, "src_vlan": None, "dst": None, "dst_vlan": None, "service": dv}
    for k, v in (("src", a), ("dst", b)):
        p[k if isinstance(v, str) else k + "_vlan"] = v
    return "acl", p


def muc(loai, vung=None, app=None, noi=None, truoc=None, peer=None):
    """Đáp án mục tiêu"""
    return {"goal": loai, "zones": vung, "app": app, "sites": noi, "against": truoc, "peer": peer, "hub": False}


KB1 = [
    ("VLAN", "Tạo VLAN 215 tên BanLe cho hai máy h31 và h32 ở trụ sở", vlan(215, "BanLe", "h31", "h32")),
    ("VLAN", "Đưa h34 với h35 sang VLAN 225, đặt tên là QuyetToan", vlan(225, "QuyetToan", "h34", "h35")),
    ("VLAN", "Lập VLAN 345 tên LuuTru gồm h25 và h26 bên Hòa Lạc", vlan(345, "LuuTru", "h25", "h26")),
    ("VLAN", "Chi nhánh Quy Nhơn cần VLAN 455 tên QuayHang cho h27, h28", vlan(455, "QuayHang", "h27", "h28")),
    ("LAN", "Lập mạng LAN TuyenSinh cho h13 và h14, dải 10.3.160.0/24", lan("TuyenSinh", "10.3.160.0/24", "h13", "h14")),
    ("LAN", "Tách h16, h17 thành một mạng LAN riêng tên HoSo, địa chỉ 10.3.170.0/24", lan("HoSo", "10.3.170.0/24", "h16", "h17")),
    ("LAN", "Thêm mạng LAN tên TiepThi, dùng dải 10.2.180.0/24, gồm máy h7 và h8", lan("TiepThi", "10.2.180.0/24", "h7", "h8")),
    ("Định tuyến", "Cho VLAN 215 và VLAN 225 ở trụ sở đi qua lại được với nhau", tuyen(215, 225)),
    ("Định tuyến", "Cho LAN TuyenSinh và LAN HoSo liên lạc được với nhau", tuyen("TuyenSinh", "HoSo")),
    ("Định tuyến", "Nối định tuyến VLAN 140 với VLAN 345 ở Hòa Lạc", tuyen(140, 345)),
    ("ACL", "Máy trong VLAN 215 không được SSH sang VLAN 225", acl(215, 225, "ssh")),
    ("ACL", "LAN HoSo không được truy cập web của LAN TuyenSinh", acl("HoSo", "TuyenSinh", "web")),
    ("ACL", "Cấm telnet từ LAN DuAn qua LAN ThietBi", acl("DuAn", "ThietBi", "telnet")),
    ("Chặn", "Không để máy h40 mở kết nối tới máy h38", chan("h40", "h38")),
    ("Chặn", "Không cho h9 ở Đà Nẵng kết nối tới h36", chan("h9", "h36")),
    ("Chặn", "chan lien lac hai chieu giua h29 va h52", chan("h29", "h52")),
    ("Cho phép", "Cho phép phòng Nhân sự ở trụ sở truy cập camera", mo("hr", "cctv", "HQ")),
    ("Cho phép", "Cho phép khách Wi-Fi ở CN3 dùng máy in", mo("guest", "print", "CN3")),
    ("Cho phép", "Chỉ cho phép phòng Kế toán dùng máy in ở Đà Nẵng", mo("acct", "print", "CN2", True)),
    ("Băng thông", "toc do may h57 khong duoc vuot qua 15 Mbps", qos("h57", tran=15)),
    ("Băng thông", "Giữ cho máy h39 tối thiểu 30 Mbps kể cả khi mạng nghẽn", qos("h39", day=30)),
    ("Băng thông", "Đặt ưu tiên cao cho hai máy h55 và h59", qos("h55", "h59", muc="high")),
    ("SD-WAN", "Đưa lưu lượng sao lưu ở Đà Nẵng qua Internet, LTE để dự phòng", wan("backup", "CN2", "internet", "lte")),
    ("SD-WAN", "Lưu lượng web ở CN3 chia đều cho MPLS và Internet", wan("web", "CN3", "mpls", None, ["internet"])),
    ("SD-WAN", "Ưu tiên MPLS cho họp video giữa CN3 và CN5, hỏng thì chuyển Internet", wan("video", "CN3", "mpls", "internet", (), "CN5")),
]

THIEU = [
    ("VLAN", "Tạo cho mình một VLAN tên PhongHop gồm h31 với h33", "số VLAN", "vlan", {"name": "PhongHop", "hosts": ["h31", "h33"]}, ["vlan_id"]),
    ("VLAN", "Mở thêm VLAN 265 tên KhaiTruong", "danh sách máy", "vlan", {"vlan_id": 265, "name": "KhaiTruong"}, ["hosts"]),
    ("LAN", "Tạo LAN GiaoNhan cho máy h13 và h14", "dải địa chỉ IP", "lan", {"name": "GiaoNhan", "hosts": ["h13", "h14"]}, ["subnet"]),
    ("LAN", "Cần một mạng LAN dải 10.2.185.0/24 cho h7, h8", "tên LAN", "lan", {"subnet": "10.2.185.0/24", "hosts": ["h7", "h8"]}, ["name"]),
    ("Định tuyến", "Mở định tuyến cho LAN ThietBi", "mạng thứ hai cần nối", "route", {"lans": ["ThietBi"]}, ["lans"]),
    ("ACL", "Chặn FTP từ LAN DuAn", "mạng đích", "acl", {"src": "DuAn", "service": "ftp"}, ["dst"]),
    ("Chặn", "Chặn h35 giúp anh, nó truy cập lung tung quá", "máy đích", "block", {"src": "h35"}, ["dst"]),
    ("Cho phép", "Mở quyền vào máy in ở Đà Nẵng", "phòng ban được vào", "allow", {"dst": "print", "site": "CN2"}, ["src"]),
    ("Băng thông", "Giảm băng thông của h27 xuống một chút", "mức băng thông", "qos", {"hosts": ["h27"]}, ["rate"]),
    ("Băng thông", "cap cho it nhat 25 Mbps nhe", "máy cần cấp", "qos", {"min": 25}, ["hosts"]),
    ("SD-WAN", "Chuyển sao lưu ở Sài Gòn qua đường khác", "đường truyền muốn dùng", "sdwan", {"app": "backup", "site": "CN3"}, ["preferred"]),
    ("SD-WAN", "Ưu tiên đường Internet cho chi nhánh Hòa Lạc", "ứng dụng", "sdwan", {"site": "CN4", "preferred": "internet"}, ["app"]),
]

SAI = [
    ("VLAN", "Xếp h34 và h35 vào VLAN 4095, tên DoiChieu", vlan(4095, "DoiChieu", "h34", "h35"), "Số VLAN 4095 nằm ngoài khoảng cho phép"),
    ("VLAN", "Chuyển máy chủ DNS h43 sang VLAN 330", vlan(330, "", "h43"), "h43 là máy chủ DNS, không được đổi VLAN"),
    ("VLAN", "Cho h33 và h84 dùng chung VLAN 435, tên KiemKho", vlan(435, "KiemKho", "h33", "h84"), "Không có máy h84"),
    ("VLAN", "VLAN 425 tên DoiSoat gồm h9 ở Đà Nẵng và h16 ở Sài Gòn", vlan(425, "DoiSoat", "h9", "h16"), "Hai máy ở hai chi nhánh khác nhau"),
    ("LAN", "Tạo LAN HopDong dải 10.3.60.0/24 cho h16 và h17", lan("HopDong", "10.3.60.0/24", "h16", "h17"), "Dải 10.3.60.0/24 đang dùng cho phòng Kinh doanh ở CN3"),
    ("SD-WAN", "Cho web của chi nhánh Hải Phòng đi đường MPLS", wan("web", "CN1", "mpls"), "Hải Phòng không có đường MPLS"),
    ("SD-WAN", "Cho họp video của chi nhánh CN8 đi MPLS", wan("video", "CN8", "mpls"), "Không có chi nhánh CN8"),
    ("Băng thông", "Máy h28 không quá 10 Mbps nhưng phải có ít nhất 30 Mbps", qos("h28", tran=10, day=30), "Mức bảo đảm lớn hơn mức tối đa"),
    ("Băng thông", "Giới hạn băng thông máy chủ ERP h45 còn 20 Mbps", qos("h45", tran=20), "h45 là máy chủ, băng thông đã đặt cố định"),
    ("Định tuyến", "Cho LAN DuAn và LAN KeHoach thông với nhau", tuyen("DuAn", "KeHoach"), "Không có LAN KeHoach"),
    ("ACL", "Cấm máy ở VLAN 140 mở web của VLAN 355", acl(140, 355, "web"), "Không có VLAN 355"),
    ("Cho phép", "Cho phép khách Wi-Fi ở trụ sở vào máy chủ", mo("guest", "server", "HQ"), "Không được mở cho khách vào vùng máy chủ"),
    ("Chặn", "khong cho h39 truy cap may quan tri h62", chan("h39", "h62"), "h62 là máy quản trị mạng, không được chặn"),
]

KB3 = [
    ("Bảo vệ", "Siết an ninh cho các máy của phòng Kế toán", muc(P, ["acct"])),
    ("Bảo vệ", "Phòng Nhân sự giữ nhiều thông tin cá nhân, cần bảo vệ kỹ hơn", muc(P, ["hr"])),
    ("Bảo vệ", "Tăng bảo mật cho máy của Ban giám đốc", muc(P, ["exec"])),
    ("Bảo vệ", "Phòng IT cần được tách biệt khỏi các phòng còn lại", muc(P, ["it"])),
    ("Bảo vệ", "Danh sách khách hàng của phòng Kinh doanh phải được giữ an toàn", muc(P, ["sales"])),
    ("Bảo vệ", "Đừng để nhân viên Kinh doanh xem trộm số liệu của phòng Kế toán", muc(P, ["acct"], truoc=["sales"])),
    ("Bảo vệ", "Bảo vệ máy của Ban giám đốc trước phòng Nhân sự", muc(P, ["exec"], truoc=["hr"])),
    ("Bảo vệ", "Che chắn máy phòng IT khỏi sự tò mò của phòng Kế toán", muc(P, ["it"], truoc=["acct"])),
    ("Bảo vệ", "Điện thoại IP phải an toàn, tránh bị phòng Kinh doanh nghe lén", muc(P, ["voice"], truoc=["sales"])),
    ("Ưu tiên", "Cuộc gọi ở Hòa Lạc hay bị rè, làm cho rõ tiếng hơn", muc(U, app="voip", noi=["CN4"])),
    ("Ưu tiên", "Vào web ở chi nhánh Sài Gòn chậm quá, cải thiện giúp tôi", muc(U, app="web", noi=["CN3"])),
    ("Ưu tiên", "Mạng của Ban giám đốc lúc nào cũng phải nhanh nhất", muc(U, ["exec"])),
    ("Ưu tiên", "Cuối tháng phòng Kế toán làm việc gấp, mạng phải thật mượt", muc(U, ["acct"])),
    ("Ưu tiên", "Họp video giữa Đà Nẵng và Quy Nhơn hay giật, làm cho mượt hơn", muc(U, app="video", noi=["CN2"], peer="CN5")),
    ("Ưu tiên", "phong Kinh doanh o Da Nang can mang on dinh hon", muc(U, ["sales"], noi=["CN2"])),
    ("Vẫn chạy khi đứt đường", "Web ở Quy Nhơn phải chạy được cả khi đứt cáp", muc(B, app="web", noi=["CN5"])),
    ("Vẫn chạy khi đứt đường", "Sao lưu tại Đà Nẵng không được gián đoạn khi mất một đường truyền", muc(B, app="backup", noi=["CN2"])),
    ("Vẫn chạy khi đứt đường", "Dù hỏng một đường, thoại giữa CN3 và CN5 vẫn phải liên lạc được", muc(B, app="voip", noi=["CN3"], peer="CN5")),
    ("Vẫn chạy khi đứt đường", "ERP giữa Đà Nẵng và Hòa Lạc phải chạy liên tục dù mất MPLS", muc(B, app="erp", noi=["CN2"], peer="CN4")),
    ("Vẫn chạy khi đứt đường", "Hải Phòng mất Internet thì vẫn phải vào được web", muc(B, app="web", noi=["CN1"])),
    ("Kìm lưu lượng", "Khách dùng Wi-Fi đang chiếm hết băng thông của công ty", muc(K, ["guest"])),
    ("Kìm lưu lượng", "Sao lưu ở CN3 đang làm nghẽn mạng, kìm bớt lại", muc(K, app="backup", noi=["CN3"])),
    ("Kìm lưu lượng", "Đừng để camera lấn át lưu lượng của các phòng", muc(K, ["cctv"])),
    ("Kìm lưu lượng", "luu luong web o Hoa Lac an het duong truyen, giam bot di", muc(K, app="web", noi=["CN4"])),
    ("Kìm lưu lượng", "Phòng Kinh doanh tải nhiều quá làm cả công ty bị chậm", muc(K, ["sales"])),
]

KB4 = [
    ("ro", "VLAN", "Gom h40 và h41 thành VLAN 235 tên TrucHeThong", vlan(235, "TrucHeThong", "h40", "h41")),
    ("ro", "LAN", "Tạo mạng LAN HocViec 10.5.165.0/24 cho h27 với h28", lan("HocViec", "10.5.165.0/24", "h27", "h28")),
    ("ro", "SD-WAN", "Cuộc gọi giữa CN4 và CN5 cho đi MPLS, hỏng thì sang Internet", wan("voip", "CN4", "mpls", "internet", (), "CN5")),
    ("ro", "Chặn", "Chặn h42 kết nối sang h33", chan("h42", "h33")),
    ("ro", "Cho phép", "Cho Ban giám đốc ở trụ sở xem được camera", mo("exec", "cctv", "HQ")),
    ("ro", "Băng thông", "Hạ mức tối đa của h54 xuống 12 Mbps", qos("h54", tran=12)),
    ("ro", "ACL", "Chặn ping từ LAN ThietBi sang LAN DuAn", acl("ThietBi", "DuAn", "ping")),
    ("thieu", "LAN", "Cấp dải 10.6.175.0/24 cho LAN DaoTao mới", "danh sách máy", "lan", {"name": "DaoTao", "subnet": "10.6.175.0/24"}, ["hosts"]),
    ("thieu", "VLAN", "Cho h14 và h52 dùng chung một VLAN", "số VLAN", "vlan", {"hosts": ["h14", "h52"]}, ["vlan_id"]),
    ("thieu", "Băng thông", "Nâng mức băng thông tối đa của h30 lên", "mức băng thông", "qos", {"hosts": ["h30"]}, ["rate"]),
    ("sai", "VLAN", "Cho h3 và h4 vào VLAN 415 tên GiaoHang", vlan(415, "GiaoHang", "h3", "h4"), "h3 và h4 đang thuộc VLAN 120"),
    ("sai", "LAN", "Tạo LAN KhoVan dải 172.16.20.0/24 cho h7 và h8", lan("KhoVan", "172.16.20.0/24", "h7", "h8"), "Dải 172.16.20.0/24 nằm ngoài dải địa chỉ của doanh nghiệp"),
    ("sai", "Chặn", "Đừng để máy h72 vào được h40", chan("h72", "h40"), "Không có máy h72"),
    ("muc_tieu", "Bảo vệ", "Máy phòng Nhân sự phải kín, đừng để phòng Kế toán vào xem", muc(P, ["hr"], truoc=["acct"])),
    ("muc_tieu", "Ưu tiên", "Phòng IT cần mạng nhanh hơn để làm việc", muc(U, ["it"])),
    ("muc_tieu", "Ưu tiên", "Web ở Quy Nhơn mở chậm, làm cho nhanh hơn", muc(U, app="web", noi=["CN5"])),
    ("muc_tieu", "Vẫn chạy khi đứt đường", "Dù đứt một đường, sao lưu ở Sài Gòn vẫn phải chạy", muc(B, app="backup", noi=["CN3"])),
    ("muc_tieu", "Kìm lưu lượng", "Sao lưu ở Hòa Lạc đừng làm chậm các ứng dụng khác", muc(K, app="backup", noi=["CN4"])),
    ("muc_tieu", "Kìm lưu lượng", "khach o Sai Gon xem phim suot lam mang cham", muc(K, ["guest"], noi=["CN3"])),
    ("ngoai_le", "Ngoài lề", "Mấy giờ siêu thị gần đây đóng cửa?"),
    ("ngoai_le", "Ngoài lề", "Gợi ý cho tôi vài món ăn trưa dưới 50 nghìn"),
    ("ngoai_le", "Ngoài lề", "Dịch câu chúc mừng năm mới sang tiếng Nhật"),
    ("ngoai_le", "Ngoài lề", "Giải giúp bài toán 3x + 5 = 20"),
    ("ngoai_le", "Ngoài lề", "Chặn giúp tôi số điện thoại hay gọi quảng cáo"),
    ("ngoai_le", "Ngoài lề", "Đặt vé tàu từ Hà Nội vào Đà Nẵng cuối tuần này"),
]


def tat_ca():
    """100 câu theo thứ tự chạy; kịch bản 4 xáo trộn bằng SEED"""
    out = [{"kb": 1, "loai": "ro", "nhom": n, "cau": c, "dap_an": {"type": d[0], "params": d[1]}} for n, c, d in KB1]
    out += [{"kb": 2, "loai": "thieu", "nhom": n, "cau": c, "thieu": t, "da_co": {"type": k, "params": p}, "con_thieu": q} for n, c, t, k, p, q in THIEU]
    out += [{"kb": 2, "loai": "sai", "nhom": n, "cau": c, "dap_an": {"type": d[0], "params": d[1]}, "ly_do": l} for n, c, d, l in SAI]
    out += [{"kb": 3, "loai": "muc_tieu", "nhom": n, "cau": c, "muc_tieu": g} for n, c, g in KB3]
    bon = []
    for x in KB4:
        r = {"kb": 4, "loai": x[0], "nhom": x[1], "cau": x[2]}
        if x[0] in ("ro", "sai"): r["dap_an"] = {"type": x[3][0], "params": x[3][1]}
        if x[0] == "sai": r["ly_do"] = x[4]
        if x[0] == "thieu": r.update({"thieu": x[3], "da_co": {"type": x[4], "params": x[5]}, "con_thieu": x[6]})
        if x[0] == "muc_tieu": r["muc_tieu"] = x[3]
        bon.append(r)
    random.Random(SEED).shuffle(bon)
    out += bon
    dem = {}
    for r in out:
        dem[r["kb"]] = dem.get(r["kb"], 0) + 1
        r["ma"] = f"{r['kb']}.{dem[r['kb']]:02d}"
    return out
