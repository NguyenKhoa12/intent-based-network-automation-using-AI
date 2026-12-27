import argparse
import json
import random

from ..parser import IntentError
from ..understand import understand
from . import dataset, evaluate, model, testset


def _train(_args):
    """Dòng lệnh: huấn luyện bộ hiểu câu"""
    m = model.train()
    s = m.meta["seconds"]
    print(f"Đã huấn luyện: {m.meta['sentences']} câu {m.meta['per_type']}")
    print(f"Thời gian: sinh dữ liệu {s['data']} s, phân loại {s['classifier']} s, CRF {s['crf']} s")


def _eval(args):
    """Dòng lệnh: chấm bộ hiểu câu trên tập kiểm tra"""
    extra = testset.load() if args.nguoi else None
    if args.nguoi and not extra:
        print(f"(Chưa có câu người viết nào trong {testset.path()})")
    out = evaluate.evaluate(args.file, args.loi, args.llm, extra)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print(f"\nĐã ghi kết quả vào {args.json}")


def _thu(args):
    """Dòng lệnh: thử bộ hiểu câu với một câu"""
    m = model.get(wait=True)
    if m is None:
        raise SystemExit(f"Không dùng được mô hình học máy: {model.unavailable_reason()}.")
    pred = m.predict(args.cau)
    print(f"Loại: {pred['type']} (độ tin cậy {pred['confidence']:.1%})")
    print("Xác suất:", ", ".join(f"{k} {v:.1%}" for k, v in sorted(pred["probs"].items(), key=lambda x: -x[1])))
    print("Nhãn   :", " ".join(f"{t}/{g}" for (t, _, _), g in zip(pred["tokens"], pred["tags"])) or "(không gán)")
    try:
        type_, params, info = understand(args.cau, "ml")
        print(f"Kết quả: {type_} {json.dumps(params, ensure_ascii=False)}  [{info['label']}]"
              + (f" — {info['note']}" if info["note"] else ""))
    except IntentError as e:
        print(f"Không nhận: {e}")


def _mau(args):
    """Dòng lệnh: in vài câu mẫu sinh ra kèm nhãn"""
    data = dataset.generate()
    for d in random.Random().sample(data, args.n):
        print(f"[{d['type']}] {d['text']}")
        print("   ", " ".join(f"{t}/{g}" for t, g in zip(d["tokens"], d["tags"])))


def _screen(args):
    """SL01 / SL02: bộ lọc và mô hình tách câu xử lý một câu thế nào."""
    from .. import screen
    from . import segment
    r = screen.screen(args.cau) or screen.model(wait=True) and screen.screen(args.cau)
    print("Bộ lọc (SL01):", r)
    segment.warm_up()
    import time
    for _ in range(60):
        segs = segment.segments(args.cau)
        if segs is not None:
            break
        time.sleep(1)
    print("Tách câu (SL02):", segs)


def main():
    """Dòng lệnh của bộ hiểu câu học máy (train, eval, thử, mẫu...)"""
    ap = argparse.ArgumentParser(prog="python3 -m ibn.fulfillment.ingestion.nlu", description="Bộ hiểu câu học máy")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("loc", help="SL01 + SL02: xem bộ lọc và mô hình tách câu xử lý một câu")
    p.add_argument("cau")
    p.set_defaults(fn=_screen)
    sub.add_parser("train", help="huấn luyện lại").set_defaults(fn=_train)
    p = sub.add_parser("eval", help="so sánh quy tắc / học máy / kết hợp")
    p.add_argument("--file", help="tập câu kiểm tra (.jsonl), mặc định test_set.jsonl")
    p.add_argument("--loi", action="store_true", help="in các câu chưa đúng hoàn toàn")
    p.add_argument("--json", help="ghi kết quả đầy đủ ra file JSON")
    p.add_argument("--llm", action="store_true", help="thêm LLM đang chọn ở trang Hệ thống › Mô hình ngôn ngữ (LLM) (gọi API thật)")
    p.add_argument("--nguoi", action="store_true", help="gộp câu người viết nhập trên website (test_set_nguoi.jsonl)")
    p.set_defaults(fn=_eval)
    p = sub.add_parser("thu", help="xem mô hình hiểu một câu")
    p.add_argument("cau")
    p.set_defaults(fn=_thu)
    p = sub.add_parser("mau", help="in câu huấn luyện sinh ngẫu nhiên")
    p.add_argument("n", nargs="?", type=int, default=10)
    p.set_defaults(fn=_mau)
    args = ap.parse_args()
    args.fn(args)


main()
