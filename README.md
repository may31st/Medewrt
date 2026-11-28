# MediNewsReport · Thu thập BC53

Python 3.12, thư viện chuẩn. Chạy từ thư mục dự án.

```powershell
python collect.py list
python collect.py run --source D02-confinement --source D02-postpartum --days 14
python collect.py export
```

Europe PMC (D02) lấy metadata bài có PMID, tối đa 25 kết quả mỗi truy vấn theo mặc định và dùng ngày vào chỉ mục để quét bù. API PubMed trực tiếp (D01) chuyển hướng đến trang hạn chế truy cập khi thử từ môi trường này. Mỗi lần chạy có thể đọc lại bài cũ. Dữ liệu nằm trong `data/collection.sqlite3`, bản xuất mới nhất nằm trong `data/items.jsonl`. Kiểm tra `found`, `added`, `changed` và trạng thái theo nguồn. Lỗi một nguồn được ghi riêng, tiến trình trả mã 1 nếu có lỗi. Bản ghi dùng URL để chống trùng, lưu phiên bản thay đổi và ghi các nguồn/phạm vi phát hiện. Nhãn phạm vi xuất ra là ứng viên để duyệt.

## Cấu hình cục bộ

```powershell
Copy-Item .env.example .env
python -m pip install -r requirements-collect.txt
python -X utf8 -B dashboard_auth.py set-admin-password
```

Điền các biến cần dùng trong `.env`. Thêm người nhận báo cáo và tài khoản staff trên trang Accounts của dashboard.

Chạy kiểm thử bằng `python -X utf8 -B -m pytest -q`. Các bài cần báo cáo, dữ liệu thu thập hoặc bộ đánh giá nội bộ sẽ được bỏ qua nếu thiếu dữ liệu cục bộ.

## Bạn cần thực hiện

1. **Gmail dự án.** Đặt địa chỉ hộp thư nhận bản tin qua `BC53_NEWSLETTER_ADDRESS`. Bộ thu hỗ trợ Gmail OAuth chỉ đọc (`BC53_NEWSLETTER_OAUTH_REFRESH_TOKEN`) hoặc IMAP (`BC53_GMAIL_APP_PASSWORD`). Đặt `BC53_GMAIL_ADDRESS` cho hộp thư gửi báo cáo. Có thể nhập công bố HKEX từ CSV bằng `python collect.py import --source F14 --input hkex-template.csv`.

2. **Website.** Xác nhận điều khoản hoặc quyền thu thập metadata định kỳ cho từng nguồn W02, W03, F10, F11. Sau khi xác nhận, ghi ngày và căn cứ vào registry, đổi `access` của đúng nguồn thành `metadata_allowed`, rồi thử riêng nguồn đó, ví dụ `python collect.py run --source W02`. Chương trình kiểm tra robots.txt và báo lỗi khi gặp redirect hoặc trang đổi cấu trúc. Chỉ đổi sang URL đích đã xác nhận nếu trang chuyển hướng. W02/W03 ghi mốc tiêu đề và dấu vân tay các heading. Thay đổi chỉ là tín hiệu để kiểm tra bằng tay. F10/F11 lưu tiêu đề và link ứng viên từ trang danh sách. Ngày chưa xác minh để trống.

3. **Duyệt pilot.** Mở bản xuất, kiểm tra một mẫu theo hai phạm vi và ghi tin sai chủ đề, thiếu ngày hoặc trùng cùng sự kiện. Hai nguồn cùng đưa tin về một sự kiện có URL khác nhau cần bước gộp theo sự kiện sau pilot. Bình luận cộng đồng cần một tuyến truy cập được cấp quyền trước khi kết nối.

Nghiệm thu vòng đầu bằng một lần lấy thành công cho mỗi phạm vi, sau đó chạy lại và kiểm tra số tin mới, thay đổi và nguồn lỗi. Tăng độ phủ từ danh mục sau khi biết hiệu suất của vòng đầu.

## Báo cáo baseline

Xem [Baseline Runbook](docs/Baseline%20Runbook.md) để chạy GPT-6 Luna, xuất Excel và email xem trước, và đọc số liệu chi phí.

Xem [Jev Evaluation Runbook](docs/Jev%20Evaluation%20Runbook.md) để chạy cấu hình A/B/C/D và đối chiếu cùng snapshot.

## Dashboard nội bộ

Chạy `python -X utf8 -B dashboard_server.py` từ thư mục dự án rồi mở [MediReport](http://localhost:8768).
Dashboard đọc các cặp Luna và Jev đã lưu trong reports có cùng snapshot, kỳ và rubric. Bộ chọn kỳ mặc định mở kết quả V2 gần nhất. Có thể tra cứu, đối chiếu từng mục và tải Excel hoặc email xem trước. Mục Nguồn dữ liệu hiển thị số tuyến theo cấu hình hiện tại.

## Chạy và gửi báo cáo từ dashboard

Mở trang [Chạy và gửi báo cáo](http://localhost:8768/#/runs). Chọn kỳ đã kết thúc, cách lấy dữ liệu và luồng xử lý. Chế độ thu mới quét các tuyến CLI đang khả dụng rồi lấy snapshot kho. Kỳ báo cáo lọc theo ngày đăng, với dữ liệu chưa rõ ngày đăng được đưa vào xét duyệt theo thời điểm quan sát. Newsletter dùng dữ liệu đã nhập từ kết nối Codex.

Khởi động máy chủ trong PowerShell với các biến môi trường của cùng phiên. Nhập mật khẩu ứng dụng Gmail của tài khoản dự án sau khi bật xác minh hai bước theo [hướng dẫn Google](https://support.google.com/mail/answer/185833). Tùy chọn Jev cần thêm biến `TYPESAFE_API_KEY`.

```powershell
cd D:/MediNewsReport
$env:OPENAI_API_KEY = Read-Host 'OpenAI API key' -MaskInput
$env:BC53_GMAIL_APP_PASSWORD = Read-Host 'Gmail app password' -MaskInput
python dashboard_server.py
```

Tải Excel để kiểm tra hai sheet rồi bấm **Gửi qua Gmail**. Hệ thống lấy danh sách đang bật lúc gửi và ghi nhận riêng từng địa chỉ sau khi Gmail chấp nhận thư. Với trạng thái chưa rõ kết quả, kiểm tra hộp thư Đã gửi của tài khoản dự án trước khi xử lý tiếp.
