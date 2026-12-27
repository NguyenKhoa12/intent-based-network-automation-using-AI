#!/usr/bin/env python3
import argparse
import getpass
import json
import os
import sys
import time
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from faults import Api, run  # noqa: E402


def log(msg):
    """In một dòng tiến trình kèm giờ"""
    print(msg if msg.startswith("[") else f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def save(path, data):
    """Ghi kết quả đo ra file JSON"""
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def login(args, wait_s=0):
    """Đăng nhập backend; chờ tối đa wait_s giây nếu backend đang khởi động lại"""
    end = time.time() + wait_s
    while True:
        try:
            return Api(args.url, args.user, args.password)
        except RuntimeError as e:
            if time.time() > end:
                raise
            log(f"chưa đăng nhập được ({e}), thử lại sau 30 giây")
            time.sleep(30)


def wait_backend(args):
    """Chờ tới khi backend có API chấm SW01 (đã restart netlab-backend bản mới)"""
    end = time.time() + args.wait_h * 3600
    while True:
        api = login(args, wait_s=args.wait_h * 3600)
        try:
            api.call("GET", "/api/ai/sdwan/eval?since=0&until=1", tries=1)
            return api
        except RuntimeError as e:
            if "HTTP " in str(e) and "HTTP 404" not in str(e):
                return api
        if time.time() > end:
            raise RuntimeError("backend chưa có API /api/ai/sdwan/eval — cần sudo systemctl restart netlab-backend")
        log("backend chưa có API chấm SW01 (chờ restart netlab-backend), kiểm tra lại sau 30 giây")
        time.sleep(30)


def evaluate(args, since, until, train_until, site=None, wan=None):
    """Gọi API chấm SW01 trên một khoảng thời gian (đăng nhập lại nếu phiên hết hạn)"""
    q = {"since": since, "until": until, "train_until": train_until}
    if site:
        q["site"] = site
    if wan:
        q["wan"] = wan
    path = "/api/ai/sdwan/eval?" + urllib.parse.urlencode(q)
    for attempt in range(2):
        try:
            return login(args, wait_s=600).call("GET", path, timeout=900, tries=1)
        except RuntimeError as e:
            if attempt or "HTTP 401" not in str(e):
                return {"error": str(e)}
    return {"error": "không chấm được"}


def line(name, r):
    """Một dòng tóm tắt kết quả chấm ở ngưỡng 0,7"""
    if "error" in r:
        return f"{name}: LỖI {r['error']}"
    t = r["probs"]["0.7"]["total"]
    d = t["by_cause"]["delay"]
    return (f"{name}: {t['onsets']} lần vi phạm, đoán trước {t['detected']} (do trễ/jitter {d['detected']}/{d['onsets']}), "
            f"sớm hơn luật {t['lead_rule_s']} s, báo nhầm {t['false_alarms']} ({t['false_per_h']}/giờ)")


def main(argv=None):
    """Đo SW01: học từ MPLS CN3 xấu dần, thử ở MPLS CN2, chờ mạng bình thường rồi chấm qua API"""
    ap = argparse.ArgumentParser(description="Đo dự đoán vi phạm SLA SD-WAN (SW01) trên mạng đang chạy")
    ap.add_argument("--url", default=os.environ.get("BACKEND_URL", "http://127.0.0.1:8000"))
    ap.add_argument("--user", default=os.environ.get("ADMIN_USERNAME", "admin"))
    ap.add_argument("--password", default=os.environ.get("ADMIN_PASSWORD"))
    ap.add_argument("--train", default=str(HERE / "faults" / "sw01_train.json"))
    ap.add_argument("--test", default=str(HERE / "faults" / "sw01_test.json"))
    ap.add_argument("--site", default="CN2")
    ap.add_argument("--wan", default="mpls")
    ap.add_argument("--normal-min", type=float, default=60, help="số phút mạng chạy bình thường để đếm báo nhầm")
    ap.add_argument("--wait-h", type=float, default=0, help="chờ tối đa bao nhiêu giờ cho backend bản mới")
    ap.add_argument("--phase", choices=["all", "collect", "eval"], default="all")
    ap.add_argument("--out", default="sw01_ket_qua.json")
    args = ap.parse_args(argv)
    args.password = args.password or getpass.getpass(f"Mật khẩu {args.user}: ")
    out = json.loads(Path(args.out).read_text(encoding="utf-8")) if args.phase == "eval" else {"marks": {}}
    m = out["marks"]
    if args.phase in ("all", "collect"):
        api = wait_backend(args) if args.wait_h else login(args)
        m["train_start"] = time.time()
        save(args.out, out)
        log("Bắt đầu kịch bản học (MPLS CN3 xấu dần)")
        out["train_faults"] = run(args.train, api, log=log)
        api = login(args, wait_s=600)
        m["test_start"] = time.time()
        save(args.out, out)
        log("Bắt đầu kịch bản thử (MPLS CN2)")
        out["test_faults"] = run(args.test, api, log=log)
        m["test_end"] = time.time()
        save(args.out, out)
        log(f"Chờ {args.normal_min:.0f} phút mạng chạy bình thường để đếm báo nhầm")
        time.sleep(args.normal_min * 60)
        m["normal_end"] = time.time()
        save(args.out, out)
    if args.phase in ("all", "eval"):
        log("Chấm: học trên số đo trước lúc thử, chấm trên kịch bản thử và giờ bình thường")
        out["result"] = {
            "test": evaluate(args, m["test_start"], m["test_end"], m["test_start"], args.site, args.wan),
            "test_all": evaluate(args, m["test_start"], m["test_end"], m["test_start"]),
            "normal": evaluate(args, m["test_end"] + 120, m["normal_end"], m["test_end"]),
        }
        save(args.out, out)
        for k, r in out["result"].items():
            log(line(k, r))
    log(f"Xong, kết quả ở {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
