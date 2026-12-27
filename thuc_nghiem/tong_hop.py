import collections
import json
import math
import os
import re
import statistics as st
import sys

sys.stdout.reconfigure(encoding="utf-8")
D = os.path.dirname(os.path.abspath(__file__))
CAU = {c["ma"]: c for c in json.load(open(os.path.join(D, "cau_100.json"), encoding="utf-8"))}
GHI = [json.loads(x) for x in open(os.path.join(D, "ket_qua_cau.jsonl"), encoding="utf-8")]
CUOI = {k["ma"]: k for k in GHI}
CHUNG = json.load(open(os.path.join(D, "ket_qua_kich_ban.json"), encoding="utf-8"))
CAN = ("ro", "muc_tieu")
TEN_LOAI = {"ro": "Rõ ràng", "thieu": "Thiếu hoặc sai", "sai": "Thiếu hoặc sai", "muc_tieu": "Trừu tượng", "ngoai_le": "Ngoài lề"}
TEN_MT = {"Bảo vệ": "Bảo vệ một nhóm máy", "Ưu tiên": "Ưu tiên ứng dụng hoặc phòng ban", "Vẫn chạy khi đứt đường": "Giữ kết nối khi đứt đường", "Kìm lưu lượng": "Hạn chế phần chiếm mạng"}
TEN_1 = {"Chặn": "Chặn giữa hai máy", "Cho phép": "Cho phép giữa các vùng", "ACL": "ACL theo dịch vụ", "SD-WAN": "Đường SD-WAN"}
SAI = {"2.13": "Số liệu không hợp lệ", "2.17": "Số liệu không hợp lệ", "2.20": "Số liệu không hợp lệ", "2.15": "Máy, nơi hoặc mạng không có thật", "2.19": "Máy, nơi hoặc mạng không có thật", "2.22": "Máy, nơi hoặc mạng không có thật", "2.23": "Máy, nơi hoặc mạng không có thật"}


def nhom(ma):
    """Tên nhóm của một câu trong bảng của kịch bản"""
    c = CAU[ma]
    if c["kb"] == 1:
        return TEN_1.get(c["nhom"], c["nhom"])
    if c["kb"] == 2:
        return "Thiếu một thông tin" if c["loai"] == "thieu" else SAI.get(ma, "Trái quy tắc của mạng")
    return TEN_MT[c["nhom"]] if c["kb"] == 3 else TEN_LOAI[c["loai"]]


def wilson(x, n, z=1.96):
    """Khoảng tin cậy 95% của Wilson, tính bằng phần trăm"""
    p, m = x / n, 1 + z * z / n
    g, r = (p + z * z / (2 * n)) / m, z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / m
    return 100 * (g - r), 100 * (g + r)


def so(x, le=1):
    """Số viết kiểu Việt Nam"""
    s = f"{x:,.{le}f}" if isinstance(x, float) or le == 0 else f"{x:,}"
    return s.replace(",", " ").replace(".", ",").replace(" ", ".")


def ap(k):
    """Câu này có cấu hình được áp dụng và còn tính vào thời gian triển khai không"""
    return bool(k.get("trien_khai_s"))


def so_lenh(k):
    """Số lệnh thật hệ thống đã chạy, bỏ các dòng ghi chú bắt đầu bằng dấu thăng"""
    return sum(not c.lstrip().startswith("#") for c in k.get("lenh") or [])


def do(ds):
    """Năm tiêu chí của một nhóm bản ghi"""
    tk = [k["trien_khai_s"] for k in ds if ap(k)]
    return {"n": len(ds), "ch": sum(k["cau_hinh_s"] for k in ds), "tk": sum(tk), "n_tk": len(tk), "lenh": sum(so_lenh(k) for k in ds), "tu_choi": sum(len(k.get("lenh_bi_tu_choi") or []) for k in ds),
            "lot": sum(CAU[k["ma"]]["loai"] not in CAN and bool(k.get("ids")) for k in ds), "quay_lui": sum(bool(k.get("quay_lui")) for k in ds), "dung": sum(k["dung"] for k in ds),
            "phep_dat": sum(k.get("phep_dat") or 0 for k in ds), "phep": sum(k.get("phep") or 0 for k in ds), "lech": sum(len(k.get("lech") or []) for k in ds)}


def sot_that(c):
    """Các thiết bị còn khác lúc đầu, bỏ dòng tiêu đề ghi giờ sao lưu của bản cấu hình đọc về"""
    r = {}
    for tb, v in (c.get("con_khac_tren_thiet_bi") or {}).items():
        x = {b: [d for d in v.get(b) or [] if "sao lưu lúc" not in d] for b in ("them", "mat")}
        if x["them"] or x["mat"]:
            r[tb] = x
    return r


def kich_ban(kb):
    """Số đo của một kịch bản: cả kịch bản và từng nhóm"""
    ds = [CUOI[m] for m in CAU if m in CUOI and CAU[m]["kb"] == kb]
    g = collections.OrderedDict()
    for k in ds:
        g.setdefault(nhom(k["ma"]), []).append(k)
    c = CHUNG.get(f"kb{kb}") or {}
    sot = len(c.get("khac_ban_dau") or {}) + len(sot_that(c)) + sum(len((k.get("go") or {}).get("khac_ban_dau") or {}) for k in ds)
    return {"ds": ds, "tat_ca": do(ds) if ds else None, "nhom": {t: do(v) for t, v in g.items()}, "sot": sot, "chung": c}


def in_ra():
    """In số đo để đọc nhanh"""
    for kb in (1, 2, 3, 4):
        r = kich_ban(kb)
        if not r["ds"]:
            continue
        a = r["tat_ca"]
        lo, hi = wilson(a["dung"], a["n"])
        print(f"\n=== KỊCH BẢN {kb}: đúng {a['dung']}/{a['n']} = {100 * a['dung'] / a['n']:.0f}% (Wilson {lo:.1f} tới {hi:.1f})")
        print(f"cấu hình tổng {a['ch']:.1f} TB {a['ch'] / a['n']:.2f} | triển khai {a['n_tk']} intent, tổng {a['tk']:.1f} TB {a['tk'] / max(a['n_tk'], 1):.2f} | lệnh {a['lenh']} | từ chối {a['tu_choi']} lọt {a['lot']} quay lui {a['quay_lui']} sót {r['sot']} lệch {a['lech']} | phép {a['phep_dat']}/{a['phep']}")
        for t, v in r["nhom"].items():
            print(f"   {t}: đúng {v['dung']}/{v['n']} | cấu hình {v['ch'] / v['n']:.1f} | triển khai {v['tk'] / v['n_tk']:.1f} ({v['n_tk']})" if v["n_tk"] else f"   {t}: đúng {v['dung']}/{v['n']} | cấu hình {v['ch'] / v['n']:.1f} | không triển khai", f"| lệnh {v['lenh']} | phép {v['phep_dat']}/{v['phep']}")
        for k in r["ds"]:
            if not k["dung"]:
                print("   CHƯA ĐÚNG", k["ma"], k["cau"], "|", k["kieu"], "|", k["nhan_xet"], "|", (k.get("loi_kiem") or k.get("loi") or k.get("tra_loi") or "")[:200])


if __name__ == "__main__":
    in_ra()
    n = [k for k in GHI if k.get("ha_tang") or k.get("bu")]
    print("\nđo bù:", [(k["ma"], k["bu"]["luot_dau"]) for k in n if k.get("bu")])
