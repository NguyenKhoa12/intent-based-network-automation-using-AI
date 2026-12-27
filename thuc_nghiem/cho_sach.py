import os
import sys
import time

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import do_4_kich_ban as M


def cho_sach(gioi_han=900):
    """Chờ mạng sạch: đủ dây, 13 intent có sẵn đều tuân thủ, không cảnh báo mở"""
    t, cuoi = time.time(), None
    while time.time() - t < gioi_han:
        try:
            k = M.khoe()
        except (M.HaTang, KeyError) as e:
            k = {"loi": str(e)[:200]}
        if k.get("dang_chay") and not k.get("day_mat") and k.get("tuan_thu") == "compliant" and not k.get("canh_bao_mo"):
            M.log("mạng sạch sau", round(time.time() - t), "giây chờ", k)
            return 0
        cuoi = k
        time.sleep(3)
    M.log("DỪNG vì hạ tầng: chờ quá", gioi_han, "giây mạng vẫn chưa sạch", cuoi)
    return 3


if __name__ == "__main__":
    sys.exit(cho_sach())
