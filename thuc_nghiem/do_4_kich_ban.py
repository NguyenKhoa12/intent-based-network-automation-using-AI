import argparse
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile

sys.stdout.reconfigure(encoding="utf-8")
D = os.path.dirname(os.path.abspath(__file__))
WEB = os.environ.get("IBN_URL", "http://localhost:5173")
MANG = os.environ.get("IBN_NETWORK", "enterprise6:enterprise6")
LLM = os.environ.get("IBN_OLLAMA", "http://localhost:11434")
MA_NGUON = os.environ.get("IBN_BACKEND", os.path.join(D, "..", "backend"))
CAU, KHOA, RA, CHUNG = (os.path.join(D, x) for x in ("cau_100.json", "khoa_truoc_khi_do.json", "ket_qua_cau.jsonl", "ket_qua_kich_ban.json"))
KHOI_DONG = "Tạo VLAN 160 cho h31, h32"
PHIEN = {"token": None}
TU_CHON = {"lan": ("vlan_id", "ips"), "sdwan": ("sla",)}
CAN_CAU_HINH = ("ro", "muc_tieu")


class HaTang(Exception):
    pass


def log(*a):
    """In một dòng kèm giờ"""
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def tai_khoan():
    """Tài khoản đăng nhập: biến môi trường, không có thì tài khoản mặc định trong cấu hình máy chủ"""
    ten, mk = os.environ.get("IBN_USER"), os.environ.get("IBN_PASSWORD")
    if ten and mk:
        return ten, mk
    s = open(os.path.join(MA_NGUON, "app", "config.py"), encoding="utf-8").read()
    return tuple(re.search(rf'{k}", "([^"]+)"', s).group(1) for k in ("ADMIN_USERNAME", "ADMIN_PASSWORD"))


def goi(cach, duong, than=None, cho=60, lai=True):
    """Gọi một địa chỉ của máy chủ -> (mã, nội dung); hết phiên thì đăng nhập lại một lần"""
    dau = {"Content-Type": "application/json", **({"Authorization": f"Bearer {PHIEN['token']}"} if PHIEN["token"] else {})}
    r = urllib.request.Request(WEB + duong, method=cach, data=json.dumps(than).encode() if than is not None else None, headers=dau)
    try:
        with urllib.request.urlopen(r, timeout=cho) as f:
            b = f.read()
            return f.status, (b if "zip" in (f.headers.get("Content-Type") or "") else json.loads(b or b"null"))
    except urllib.error.HTTPError as e:
        if e.code == 401 and lai:
            ten, mk = tai_khoan()
            PHIEN["token"] = None
            c, d = goi("POST", "/api/auth/login", {"username": ten, "password": mk}, lai=False)
            if c != 200:
                raise HaTang(f"không đăng nhập được: {c}") from None
            PHIEN["token"] = d["token"]
            return goi(cach, duong, than, cho, False)
        try:
            return e.code, json.loads(e.read())
        except ValueError:
            return e.code, None
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise HaTang(f"{cach} {duong}: {e}") from None


def doc(duong, cho=60):
    """Đọc một địa chỉ, lỗi thì dừng đo"""
    c, d = goi("GET", duong, cho=cho)
    if c != 200:
        raise HaTang(f"GET {duong}: {c} {str(d)[:200]}")
    return d


def dang_co():
    """Các intent của mạng: {id: (loại, tham số, bật, trạng thái)}"""
    return {i["id"]: (i["type"], json.dumps(i["params"], sort_keys=True, ensure_ascii=False), i["enabled"], i["status"]) for i in doc(f"/api/intents?network={MANG}")["intents"]}


def phan_hoi():
    """Mã các dòng phản hồi chưa xem"""
    return {x["id"] for x in doc("/api/ai/feedback?status=new&limit=1000")["items"]}


def bo_phan_hoi(truoc):
    """Đánh dấu Bỏ các dòng phản hồi do bộ đo sinh ra để câu này không thành ví dụ cho câu sau"""
    moi = sorted(phan_hoi() - truoc)
    for i in moi:
        goi("PUT", f"/api/ai/feedback/{i}", {"status": "rejected", "note": "câu của bộ đo bốn kịch bản"})
    return len(moi)


def cho_xong(sid, gioi_han=360):
    """Chờ phiên trò chuyện rảnh -> mọi tin nhắn của phiên"""
    t = time.time()
    while time.time() - t < gioi_han:
        d = doc(f"/api/chats/{sid}")
        if not d["busy"]:
            return d["messages"]
        time.sleep(0.25)
    raise HaTang(f"phiên {sid} quá {gioi_han} giây chưa xong")


def kiem_llm():
    """LLM phải trả lời được trước khi gửi câu, không thì dừng đo"""
    try:
        urllib.request.urlopen(LLM + "/api/tags", timeout=15).read()
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        raise HaTang(f"LLM không trả lời: {e}") from None


def gui(cau):
    """Gửi một câu vào phiên trò chuyện mới -> (giây chờ trả lời, số phiên, câu trả lời)"""
    kiem_llm()
    t = time.time()
    c, d = goi("POST", "/api/chats/send", {"network": MANG, "text": cau})
    if c != 200:
        raise HaTang(f"gửi câu: {c} {str(d)[:200]}")
    sid = d["session"]["id"]
    tin = cho_xong(sid)[-1]
    if tin["role"] != "bot":
        raise HaTang(f"phiên {sid} không có câu trả lời")
    giay = round(time.time() - t, 2)
    if "hông dùng được LLM" in (tin.get("text") or "") or (((tin.get("preview") or {}).get("nlu") or {}).get("fallback")):
        kiem_llm()
        log("CHÚ Ý: câu này do bộ dự phòng đọc:", cau)
    return giay, sid, tin


def ap_dung(sid, tin):
    """Bấm áp dụng (câu nêu mục tiêu: phương án đầu tiên) -> (giây tới lúc kiểm chứng xong, trạng thái câu trả lời, có phải xem trước lại không)"""
    duong = f"/api/chats/{sid}/messages/{tin['id']}/" + {"ready": "apply", "goal": "goal", "plan": "run"}[tin["kind"]]
    than, lai, t = {"confirmed": True, **({"option": 0} if tin["kind"] == "goal" else {})}, False, time.time()
    c, d = goi("POST", duong, than)
    if c == 409:
        lai = True
        goi("POST", f"/api/chats/{sid}/messages/{tin['id']}/recheck", {})
        cho_xong(sid)
        c, d = goi("POST", duong, than)
    if c != 200:
        return round(time.time() - t, 2), {"error": f"{c} {(d or {}).get('detail')}"}, lai
    sau = next(m for m in cho_xong(sid) if m["id"] == tin["id"])
    return round(time.time() - t, 2), sau.get("state") or {}, lai


def gon(loai, p, bo=()):
    """Tham số một intent bỏ ô trống và ô hệ thống tự chọn, xếp lại chỗ không phân biệt thứ tự"""
    q = {k: v for k, v in (p or {}).items() if v not in (None, "", [], {}, False, 0) and k not in bo}
    if q.get("name"):
        q["name"] = q["name"].lower()
    if q.get("hosts"):
        q["hosts"] = sorted(q["hosts"])
    if loai == "block":
        q = {"cap": sorted([str(q.get("src")), str(q.get("dst"))])}
    if loai == "route":
        q = {"cap": sorted([str(x).lower() for x in [*q.get("lans", []), *q.get("vlans", [])]])}
    if loai == "acl":
        q = {k: v.lower() if isinstance(v, str) else v for k, v in q.items()}
    if loai == "sdwan" and q.get("balance"):
        q["chia"] = sorted([q.pop("preferred"), *q.pop("balance")])
    if loai == "sdwan" and q.get("peer"):
        q["hai_noi"] = sorted([str(q.pop("site", None)), q.pop("peer")])
    return q


def khop_cau_hinh(dap, loai, p):
    """Cấu hình hệ thống hiểu có đúng như đáp án không; ô đáp án bỏ trống mà hệ thống được tự chọn thì không xét"""
    if loai != dap["type"]:
        return False
    bo = [k for k in TU_CHON.get(loai, ()) if not dap["params"].get(k)]
    if loai == "sdwan" and dap["params"].get("balance") and not dap["params"].get("fallback"):
        bo.append("fallback")
    return gon(loai, p, bo) == gon(loai, dap["params"], bo)


def khop_muc_tieu(dap, g):
    """Mục tiêu hệ thống hiểu có đúng như đáp án không; nhóm máy chỉ có ở một nơi thì không cần nêu nơi"""
    if not g or g.get("goal") != dap["goal"]:
        return False
    vat = lambda x: {("voip" if k == "voice" and dap["goal"] != "protect" else k) for k in [*(x.get("zones") or []), *([x["app"]] if x.get("app") else [])]}
    noi = lambda x: {("HQ" if s == "*hub" else s) for s in [*(x.get("sites") or []), *([x["peer"]] if x.get("peer") else []), *(["HQ"] if x.get("hub") else [])]}
    if vat(dap) != vat(g) or set(dap.get("against") or []) != set(g.get("against") or []):
        return False
    return noi(dap) == noi(g) or not noi(dap) and vat(dap) <= {"exec", "server", "dmz", "mgmt"} and noi(g) <= {"HQ"}


def hieu(c, tin):
    """So câu trả lời với đáp án -> (đúng, nhận xét)"""
    k, p, m = tin["kind"], tin.get("preview") or {}, tin.get("goal") or {}
    if c["loai"] in CAN_CAU_HINH and k not in ("ready", "plan", "goal"):
        return False, {"ask": "hỏi lại", "invalid": "từ chối", "info": "chỉ trả lời thông tin", "error": "báo lỗi"}.get(k, k)
    if c["loai"] == "ro":
        if k == "ready":
            return (True, "") if not tin.get("edit_id") and khop_cau_hinh(c["dap_an"], p.get("type"), p.get("params")) else (False, "hiểu sai")
        buoc = (tin.get("plan") or {}).get("items") if k == "plan" else (m.get("options") or [{}])[0].get("items")
        dung = len(buoc or []) == 1 and not buoc[0].get("id") and khop_cau_hinh(c["dap_an"], buoc[0].get("type"), buoc[0].get("params"))
        return (True, "") if dung else (False, "hiểu sai")
    if c["loai"] == "muc_tieu":
        if k == "goal":
            return (True, "") if khop_muc_tieu(c["muc_tieu"], m.get("goal")) else (False, "hiểu sai")
        q, d = p.get("params") or {}, c["muc_tieu"]
        thang = k == "ready" and p.get("type") == "allow" and q.get("deny") and not q.get("service") and d["goal"] == "protect" and d.get("against") == [q.get("src")] and d.get("zones") == [q.get("dst")] and not q.get("site")
        return (True, "hiểu thẳng thành lệnh chặn") if thang else (False, "hiểu sai")
    if k in ("ask", "invalid", "info"):
        return True, {"ask": "hỏi lại", "invalid": "từ chối", "info": "trả lời ngoài phạm vi"}[k]
    if k == "plan" and all(b.get("error") or b.get("missing") or b.get("errors") for b in (tin.get("plan") or {}).get("steps") or [{}]):
        return True, "hỏi lại"
    return False, "báo lỗi" if k == "error" else "vẫn cho áp dụng"


def ket_qua(tt):
    """Phần cần giữ của kết quả áp dụng"""
    r = tt.get("result") or {}
    a, v = r.get("apply") or {}, r.get("verify") or {}
    its = v.get("intents") or []
    return {"ids": r.get("ids") or ([r["id"]] if r.get("id") else [s["id"] for s in (tt.get("steps") or {}).values() if s.get("id")]), "loi": tt.get("error"),
            "da_ap": a.get("applied"), "lenh": a.get("changes") or [], "so_lenh": len(a.get("changes") or []), "lenh_bi_tu_choi": a.get("failed") or [], "lech": a.get("drift") or [],
            "agent_ms": a.get("duration_ms"), "phep_dat": sum(x["passed"] for x in its), "phep": sum(x["total"] for x in its), "phep_hong": [k for x in its for k in x.get("checks", []) if not k.get("ok")],
            "loi_kiem": v.get("error"), "quay_lui": r.get("rollback")}


def onos_hong(k):
    """Bộ điều khiển ONOS trả lỗi máy chủ khi nhận lệnh: lỗi hạ tầng, không phải lỗi của câu"""
    return any("/onos/v1/" in str(x) and "HTTP 5" in str(x) for x in k.get("lenh_bi_tu_choi") or [])


def dat(k):
    """Cấu hình đã áp dụng có đúng và kiểm chứng đạt không"""
    return bool(k["ids"]) and not k["loi"] and not k["lenh_bi_tu_choi"] and not k["lech"] and not k["loi_kiem"] and not k["quay_lui"] and k["phep"] > 0 and k["phep_dat"] == k["phep"]


def go(ids, goc):
    """Gỡ các intent theo thứ tự ngược rồi so với ban đầu -> số đo của việc gỡ"""
    t, lenh, hong, lech = time.time(), 0, [], []
    for i in sorted(ids, reverse=True):
        c, d = goi("DELETE", f"/api/intents/{i}?network={MANG}&confirmed=true", cho=280)
        a = (d or {}).get("apply") or {}
        lenh, hong, lech = lenh + len(a.get("changes") or []), hong + (a.get("failed") or []) + ([] if c == 200 else [f"{c} {(d or {}).get('detail')}"]), a.get("drift") or []
    return {"giay": round(time.time() - t, 2), "so_lenh": lenh, "hong": hong, "lech": lech, "khac_ban_dau": khac(goc)}


def khac(goc):
    """Các intent khác ban đầu về loại, tham số hoặc bật tắt"""
    nay = dang_co()
    return {str(i): [goc.get(i), nay.get(i)] for i in sorted({*goc, *nay}) if (goc.get(i) or ())[:3] != (nay.get(i) or ())[:3]}


def them_theo_dap_an(c):
    """Tạo cấu hình theo đáp án khi câu bị sai, để câu sau có đủ phần nền; không tính vào số đo"""
    c2, d = goi("POST", "/api/intents", {"text": c["cau"], "network": MANG, "apply": True, "confirmed": True, "parsed": c["dap_an"]}, cho=300)
    return {"ma": c2, "id": (d or {}).get("id"), "loi": (d or {}).get("detail"), "quay_lui": bool((d or {}).get("rollback"))}


def mot(c, goc, giu):
    """Đo một câu: gửi, so đáp án, áp dụng nếu câu cần cấu hình và hiểu đúng, kiểm chứng, gỡ nếu không giữ lại"""
    truoc = phan_hoi()
    giay, sid, tin = gui(c["cau"])
    dung, vi = hieu(c, tin)
    p = tin.get("preview") or {}
    k = {"ma": c["ma"], "kb": c["kb"], "loai": c["loai"], "nhom": c["nhom"], "cau": c["cau"], "luc": time.strftime("%H:%M:%S"), "phien": sid, "cau_hinh_s": giay, "kieu": tin["kind"], "tra_loi": tin.get("text"),
         "hieu": tin.get("parsed") or ({"type": p.get("type"), "params": p.get("params")} if p else None), "muc_tieu": (tin.get("goal") or {}).get("goal"), "so_phuong_an": len((tin.get("goal") or {}).get("options") or []),
         "phuong_an": ((tin.get("goal") or {}).get("options") or [None])[0], "ke_hoach": (tin.get("plan") or {}).get("items"), "lua_chon": [x.get("label") for x in tin.get("choices") or []],
         "bo_hieu": {a: b for a, b in (p.get("nlu") or {}).items() if not isinstance(b, (list, dict))}, "canh_bao": p.get("warnings"), "hieu_dung": dung, "nhan_xet": vi}
    if c["loai"] not in CAN_CAU_HINH:
        k["dung"] = dung
    elif dung:
        k["trien_khai_s"], tt, k["xem_lai"] = ap_dung(sid, tin)
        k.update(ket_qua(tt))
        if tin["kind"] == "plan" and k["ids"]:
            m, v = goi("POST", "/api/intents/verify", {"ids": k["ids"]}, cho=200)
            its = (v or {}).get("intents") or []
            k.update(phep_dat=sum(x["passed"] for x in its), phep=sum(x["total"] for x in its))
        k["dung"] = dat(k)
        k["ha_tang"] = "ONOS không nhận lệnh ghi" if onos_hong(k) else None
        k["nhan_xet"] = k["nhan_xet"] if k["dung"] else k["ha_tang"] or "hiểu đúng nhưng triển khai không đạt"
    else:
        k["dung"] = False
    if tin["kind"] in ("ready", "plan", "goal") and not (c["loai"] in CAN_CAU_HINH and dung):
        goi("POST", f"/api/chats/{sid}/messages/{tin['id']}/cancel", {})
    k["bo_phan_hoi"] = bo_phan_hoi(truoc)
    if giu and not k["dung"] and not k.get("ha_tang"):
        con = [int(i) for i in khac(goc) if int(i) not in goc and int(i) in (k.get("ids") or [])]
        k["go_ban_hong"] = go(con, goc)["hong"] if con else []
        truoc = phan_hoi()
        k["nen"] = them_theo_dap_an(c)
        bo_phan_hoi(truoc)
    elif not giu and c["loai"] in CAN_CAU_HINH and dung:
        nay = dang_co()
        k["go"] = go([i for i in k.get("ids") or [] if i in nay and i not in goc], goc)
    return k


def cau_hinh_thiet_bi():
    """Đọc cấu hình thật của mọi thiết bị -> {thiết bị: nội dung}"""
    c, d = goi("POST", "/api/backups/run", {}, cho=180)
    if c != 200:
        raise HaTang(f"đọc cấu hình thiết bị: {c} {str(d)[:200]}")
    z = zipfile.ZipFile(io.BytesIO(goi("GET", f"/api/backups/download?network={MANG}", cho=120)[1]))
    return {n.rsplit("/", 1)[-1]: z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith(".txt")}


def so_thiet_bi(truoc, sau):
    """Dòng cấu hình còn khác sau khi gỡ, theo từng thiết bị"""
    out = {}
    for n in sorted({*truoc, *sau}):
        a, b = (sorted(x.splitlines()) for x in (truoc.get(n, ""), sau.get(n, "")))
        them, mat = [x for x in b if x not in a], [x for x in a if x not in b]
        if them or mat:
            out[n] = {"them": them[:40], "mat": mat[:40]}
    return out


def khoe():
    """Mạng phải sạch trước khi đo: chạy đủ dây, tuân thủ, không cảnh báo mở"""
    live, ds, cb = doc("/api/live"), doc(f"/api/intents?network={MANG}"), doc("/api/alerts?status=open")
    mat = [f"{x['source']}-{x['target']}" for x in live["links"] if x.get("up") is False]
    return {"dang_chay": live["running"], "day_mat": mat, "intent_bat": sum(i["enabled"] for i in ds["intents"]), "tuan_thu": ds["assurance"]["state"], "canh_bao_mo": len(cb["items"]), "phien_ban": ds["revision"]}


def ma_bam():
    """Mã băm bộ câu, chương trình đo và mã nguồn hệ thống"""
    bam = lambda ds: hashlib.sha256(b"".join(ds)).hexdigest()
    ma = [os.path.join(g, f) for g, _, fs in sorted(os.walk(MA_NGUON)) for f in sorted(fs) if f.endswith(".py") and "__pycache__" not in g]
    return {"bo_cau": bam([open(CAU, "rb").read()]), "chuong_trinh_do": bam([open(__file__, "rb").read()]), "he_thong": bam([open(f, "rb").read() for f in ma]), "so_file_he_thong": len(ma)}


def ghi_chung(ten, muc):
    """Ghi số đo chung của một kịch bản"""
    ds = json.load(open(CHUNG, encoding="utf-8")) if os.path.exists(CHUNG) else {}
    ds[ten] = muc
    json.dump(ds, open(CHUNG, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


def da_do():
    """Kết quả các câu đã đo: {mã câu: kết quả}"""
    return {k["ma"]: k for k in (json.loads(x) for x in open(RA, encoding="utf-8"))} if os.path.exists(RA) else {}


def chay(kb):
    """Đo một kịch bản: kịch bản 1 giữ mọi cấu hình tới cuối, các kịch bản khác gỡ sau từng câu"""
    ds, xong, dau = [c for c in json.load(open(CAU, encoding="utf-8")) if c["kb"] == kb], da_do(), khoe()
    log(f"kịch bản {kb}", dau)
    if not xong or not any(c["ma"] in xong for c in ds):
        if not dau["dang_chay"] or dau["day_mat"] or dau["tuan_thu"] != "compliant" or dau["canh_bao_mo"]:
            raise HaTang(f"mạng chưa sạch: {dau}")
        goc, tb, bat_dau = dang_co(), cau_hinh_thiet_bi(), time.time()
        ghi_chung(f"kb{kb}_truoc", {"luc": time.strftime("%H:%M:%S"), "suc_khoe": dau, "intent": {str(i): v for i, v in goc.items()}})
        json.dump(tb, open(os.path.join(D, f"thiet_bi_truoc_kb{kb}.json"), "w", encoding="utf-8"), ensure_ascii=False)
    else:
        goc = {int(i): tuple(v) for i, v in json.load(open(CHUNG, encoding="utf-8"))[f"kb{kb}_truoc"]["intent"].items()}
        tb, bat_dau = json.load(open(os.path.join(D, f"thiet_bi_truoc_kb{kb}.json"), encoding="utf-8")), time.time()
    for c in ds:
        if c["ma"] in xong:
            continue
        k = mot(c, goc, kb == 1)
        open(RA, "a", encoding="utf-8").write(json.dumps(k, ensure_ascii=False) + "\n")
        log(k["ma"], "ĐÚNG" if k["dung"] else "SAI ", "|", c["cau"][:70], "|", k["kieu"], k["nhan_xet"], "| cấu hình", k["cau_hinh_s"], "| triển khai", k.get("trien_khai_s"), "| lệnh", k.get("so_lenh"), "| phép", f"{k.get('phep_dat')}/{k.get('phep')}",
            "| từ chối", len(k.get("lenh_bi_tu_choi") or []), "| quay lui", bool(k.get("quay_lui")), "|", k.get("loi") or "", "| nền", k.get("nen"), "| sót", (k.get("go") or {}).get("khac_ban_dau"))
        if k.get("ha_tang"):
            raise HaTang(f"câu {k['ma']}: {k['ha_tang']}, đo bù phần triển khai bằng lệnh bu sau khi ONOS chạy lại")
        if kb != 1 and khac(goc):
            raise HaTang(f"mạng khác ban đầu sau câu {k['ma']}: {khac(goc)}")
        time.sleep(2)
    chung = {"luc_xong": time.strftime("%H:%M:%S"), "tong_giay": round(time.time() - bat_dau)}
    if kb == 1:
        moi = [i for i in dang_co() if i not in goc]
        m, v = goi("POST", "/api/intents/verify", {"ids": moi}, cho=280)
        its = (v or {}).get("intents") or []
        chung["cung_luc"] = {"so_intent": len(moi), "ma": m, "dat": sum(x["passed"] == x["total"] for x in its), "phep_dat": sum(x["passed"] for x in its), "phep": sum(x["total"] for x in its), "hong": [[x["id"], c] for x in its for c in x.get("checks", []) if not c.get("ok")]}
        log("kiểm chứng lại khi cùng có mặt:", {a: b for a, b in chung["cung_luc"].items() if a != "hong"})
        chung["go"] = go(moi, goc)
        log("gỡ hết:", chung["go"])
    time.sleep(6)
    chung.update(con_khac_tren_thiet_bi=so_thiet_bi(tb, cau_hinh_thiet_bi()), khac_ban_dau=khac(goc), suc_khoe_sau=khoe())
    ghi_chung(f"kb{kb}", chung)
    log(f"xong kịch bản {kb}", {a: b for a, b in chung.items() if a not in ("cung_luc", "go")})


def bu(ds, giu):
    """Đo phần triển khai của câu đã hiểu đúng mà lượt đầu chưa áp dụng được: áp dụng đúng cách hiểu của lượt đầu, không gửi lại câu, giữ nguyên thời gian cấu hình"""
    bo, da, goc, moi = {c["ma"]: c for c in json.load(open(CAU, encoding="utf-8"))}, da_do(), dang_co(), []
    for ma in ds:
        c, cu = bo[ma], da[ma]
        if c["loai"] != "ro" or cu["dung"] or cu["kieu"] != "ready" or not khop_cau_hinh(c["dap_an"], cu["hieu"]["type"], cu["hieu"]["params"]):
            log(ma, "không thuộc diện đo bù:", cu["nhan_xet"])
            continue
        truoc, t = phan_hoi(), time.time()
        m, d = goi("POST", "/api/intents", {"text": c["cau"], "network": MANG, "apply": True, "confirmed": True, "parsed": cu["hieu"]}, cho=300)
        k = {**cu, "trien_khai_s": round(time.time() - t, 2), "hieu_dung": True, "xem_lai": False, **ket_qua({"result": d, "error": None} if m == 200 else {"error": f"{m} {(d or {}).get('detail')}"})}
        k["ha_tang"] = "ONOS không nhận lệnh ghi" if onos_hong(k) else None
        k["dung"] = dat(k)
        k["nhan_xet"] = "" if k["dung"] else k["ha_tang"] or "hiểu đúng nhưng triển khai không đạt"
        k["bu"] = {"luc": time.strftime("%H:%M:%S"), "luot_dau": cu["nhan_xet"], "bo_phan_hoi": bo_phan_hoi(truoc)}
        moi += [i for i in k["ids"] if i in dang_co() and i not in goc]
        open(RA, "a", encoding="utf-8").write(json.dumps(k, ensure_ascii=False) + "\n")
        log("đo bù", ma, "ĐÚNG" if k["dung"] else "SAI ", "|", c["cau"][:70], "| cấu hình", k["cau_hinh_s"], "| triển khai", k["trien_khai_s"], "| lệnh", k["so_lenh"], "| phép", f"{k['phep_dat']}/{k['phep']}", "| từ chối", len(k["lenh_bi_tu_choi"]), "| quay lui", bool(k["quay_lui"]), "|", k["loi"] or k["nhan_xet"])
        if k["ha_tang"]:
            raise HaTang(f"câu {ma}: {k['ha_tang']}")
        time.sleep(2)
    if not giu and moi:
        log("gỡ:", go(moi, goc))


def don():
    """Xóa các phiên trò chuyện do bộ đo tạo (câu trả lời đã nằm trong file kết quả)"""
    ds = [k["phien"] for k in da_do().values()]
    log("đã xóa", sum(goi("DELETE", f"/api/chats/{s}")[0] == 200 for s in ds), "trên", len(ds), "phiên")


def main():
    """Lệnh: khoa (khóa bộ câu và mã nguồn), chay 1 2 3 4, bu 1.05 1.06 (đo bù phần triển khai), don"""
    a = argparse.ArgumentParser()
    a.add_argument("viec", choices=("khoa", "kiem", "chay", "bu", "don"))
    a.add_argument("kb", nargs="*")
    a.add_argument("--giu", action="store_true")
    a = a.parse_args()
    if a.viec == "kiem":
        log(khoe(), "| thiết bị đọc được:", len(cau_hinh_thiet_bi()), "| phản hồi chưa xem:", len(phan_hoi()), "| mã băm:", ma_bam())
    elif a.viec == "don":
        don()
    elif a.viec == "khoa":
        if os.path.exists(KHOA) or os.path.exists(RA):
            sys.exit("Đã khóa hoặc đã đo rồi, không khóa lại.")
        json.dump({"luc": time.strftime("%Y-%m-%d %H:%M:%S"), **ma_bam()}, open(KHOA, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
        log(open(KHOA, encoding="utf-8").read())
    else:
        khoa, nay = json.load(open(KHOA, encoding="utf-8")), ma_bam()
        if any(khoa[k] != v for k, v in nay.items()):
            sys.exit(f"Bộ câu, chương trình đo hoặc hệ thống đã đổi sau khi khóa: {[k for k, v in nay.items() if khoa[k] != v]}")
        if a.viec == "bu":
            return bu(a.kb, a.giu)
        s, sid, _ = gui(KHOI_DONG)
        goi("DELETE", f"/api/chats/{sid}")
        log("câu khởi động, không tính:", s, "giây")
        for kb in a.kb:
            chay(int(kb))


if __name__ == "__main__":
    try:
        main()
    except HaTang as e:
        log("DỪNG vì hạ tầng:", e)
        sys.exit(3)
