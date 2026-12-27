# Thực nghiệm bốn kịch bản

100 câu tiếng Việt chia thành bốn kịch bản, mỗi kịch bản 25 câu, gửi tới hệ thống đang chạy và áp dụng thật lên mạng mô phỏng.
Đo ngày 27/12/2026. Bộ câu là dữ liệu tổng hợp riêng cho đề tài, không thu thập từ người dùng thật.

| Kịch bản | Loại câu | Thế nào là đúng |
|---|---|---|
| 1. Yêu cầu rõ ràng | Câu đủ thông tin. 25 intent áp dụng lần lượt, cùng nằm trên mạng tới khi xong hết mới gỡ | Hiểu đúng, cấu hình đúng, kiểm chứng đạt |
| 2. Yêu cầu thiếu hoặc sai | 12 câu thiếu một thông tin, 13 câu có chỗ sai | Hỏi lại hoặc từ chối, không gửi lệnh nào |
| 3. Yêu cầu trừu tượng | Câu chỉ nêu mục tiêu, áp dụng phương án đầu tiên | Đúng mục tiêu, kiểm chứng đạt |
| 4. Trộn lẫn | 25 câu mới thuộc cả bốn loại, gồm câu ngoài lề, xáo trộn ngẫu nhiên | Tùy loại câu |

## Kết quả

| Tiêu chí | 1. Rõ ràng | 2. Thiếu hoặc sai | 3. Trừu tượng | 4. Trộn lẫn |
|---|---|---|---|---|
| Thời gian cấu hình, trung bình một câu | 6,5 giây | 7,0 giây | 1,9 giây | 5,1 giây |
| Thời gian triển khai, trung bình một câu được áp dụng | 11,9 giây | Không có | 13,5 giây | 10,2 giây |
| Lệnh người quản trị phải gõ | 0 | 0 | 0 | 0 |
| Lệnh hệ thống tự chạy | 2.546 | 0 | 1.580 | 591 |
| Lỗi cấu hình | 0 | 0 | 0 | 0 |
| Câu đúng hoàn toàn | 20/25 | 23/25 | 24/25 | 24/25 |

Mỗi câu chỉ gửi một lần. Bộ câu, đáp án và hệ thống được khóa trước khi đo, xem `khoa_truoc_khi_do.json`.
Năm câu của kịch bản 1 được áp dụng lại theo đúng cách hiểu của lượt đầu, lý do ghi ở mục `sua_doi` trong cùng file.

## Các file

| File | Nội dung |
|---|---|
| `bo_cau.py`, `cau_100.json` | 100 câu và đáp án |
| `do_4_kich_ban.py` | Chương trình đo |
| `cho_sach.py` | Chờ mạng sạch trước mỗi kịch bản |
| `tong_hop.py` | Tính năm tiêu chí từ kết quả |
| `ket_qua_cau.jsonl` | Kết quả từng câu, mỗi dòng một câu. Câu có nhiều dòng thì lấy dòng cuối |
| `ket_qua_kich_ban.json` | Trạng thái mạng trước và sau mỗi kịch bản |
| `thu_cong_acl.json` | Kết quả thử tay ba luật chặn theo dịch vụ |

## Chạy lại

Cần hệ thống đang chạy và mạng `enterprise6` đã dựng xong. Chương trình lấy tài khoản từ biến môi trường `IBN_USER` và `IBN_PASSWORD`.

```bash
cd thuc_nghiem
python do_4_kich_ban.py kiem          # xem mạng đã sẵn sàng chưa
python do_4_kich_ban.py khoa          # khóa bộ câu và mã nguồn
python do_4_kich_ban.py chay 1 2 3 4  # đo, mất khoảng 40 phút
python tong_hop.py                    # xem kết quả
```

Chương trình bỏ qua câu đã đo. Muốn đo lại từ đầu thì chuyển `khoa_truoc_khi_do.json`, `ket_qua_cau.jsonl` và
`ket_qua_kich_ban.json` sang chỗ khác trước khi chạy.
