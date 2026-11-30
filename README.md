# MediReport · BC53

MediReport là hệ thống báo cáo tuần bằng tiếng Việt về thị trường ở cữ và chăm sóc mẹ sau sinh. Mỗi sáng thứ Hai, hệ thống thu thập tin từ hơn 580 tuyến nguồn bằng 27 ngôn ngữ, sàng lọc, tóm tắt có kiểm chứng, xếp hạng và gửi email kèm Excel. Hệ thống có dashboard nội bộ và chatbot tra cứu Kite.

Nguyên tắc thiết kế: **dữ liệu và phép tính do mã đảm nhận, phán đoán do Jev, văn bản do Luna**. Jev (TypeSafe) trả xác suất cho các câu hỏi có kiểu. Luna (OpenAI) viết tiếng Việt và xét những ca Jev chưa chắc. Mọi câu trả lời của mô hình đều được lưu đệm, nên dựng lại một tuần gần như không tốn chi phí.

## Luồng xử lý

1. **Thu thập.** `collect.py` chạy các tuyến khai báo trong `sources.json`, gồm RSS, website, tìm kiếm, mạng xã hội, newsletter và dữ liệu mở. Bản ghi được chuẩn hóa và lưu vào SQLite.
2. **Chốt tuần.** Snapshot gồm tin của tuần trước, từ thứ Hai 00:00 đến Chủ nhật 23:59 giờ Việt Nam. Snapshot có thêm tin đến muộn (`weekly_window.py`).
3. **Gộp tin.** Các bài cùng sự kiện được gộp thành một cụm tin (`story.py`).
4. **Sàng lọc.** Câu hỏi Jev và luật định tuyến xét phạm vi và độ hữu ích. Luna rà các ca cần phân xử (`screen.py`, `scope_routing.py`).
5. **Tóm tắt.** Luna viết tóm tắt tiếng Việt. Mỗi con số và trích dẫn được đối chiếu với nguồn trước khi hiển thị.
6. **Xếp hạng.** Áp dụng công thức SJF (`ranking_s.py`).
7. **Đầu ra.** Hệ thống xuất Excel hai sheet và email HTML (`weekly_report.py`, `report_email.py`).
8. **Gửi và đánh giá.** Mỗi địa chỉ nhận một lần cho mỗi kỳ (`report_operations.py`). Sau khi gửi, hệ thống tính SLI tuần (`eval_week.py`).

## Cấu trúc thư mục

| Đường dẫn | Nội dung |
|---|---|
| `collect.py`, `*_sources.py`, `x_scweet.py`, `newsletter_imap.py` | Thu thập và bộ chuyển đổi theo nguồn |
| `record_contract.py`, `raw_store.py`, `language.py`, `countries.py`, `quality.py`, `streams.py`, `relevance.py` | Hợp đồng bản ghi, lưu thô, nhận ngôn ngữ và quốc gia, luồng thị trường/nghiên cứu |
| `route_health.py`, `portfolio.py`, `collection_audit.py`, `youtube_retention.py`, `history_backfill.py` | Sức khỏe tuyến, danh mục nguồn, giới hạn lưu dữ liệu YouTube, dựng tuần cũ |
| `weekly_report.py`, `screen.py`, `scope_routing.py`, `ranking_s.py`, `story.py`, `weekly_window.py` | Lõi báo cáo tuần |
| `jev.py`, `luna.py`, `telemetry.py` | Client mô hình, bộ nhớ đệm và trace Langfuse |
| `report_email.py`, `report_operations.py`, `delivery.py`, `range_report.py` | Email, gửi Gmail, người nhận, báo cáo theo khoảng ngày |
| `dashboard_server.py`, `dashboard_data.py`, `dashboard_auth.py`, `dashboard/` | Dashboard nội bộ: máy chủ HTTP chỉ nghe trên loopback, phân quyền admin/staff |
| `subscriptions.py`, `filters.py`, `scope_review_queue.py`, `url_blocklist.py`, `schedule_admin.py`, `schedule_linux.py` | Lịch cá nhân, bộ lọc, duyệt phạm vi, danh sách chặn, đọc lịch tự động |
| `chatbot.py`, `chat_history.py` | Chatbot Kite: router, tìm kiếm FTS5/vector, kiểm chứng từng ý |
| `golden.py`, `bench.py`, `bench_chat.py`, `eval_week.py`, `auto_audit.py`, `blind_sheet.py`, `scope_eval.py`, `rank_draft.py` | Tập golden, benchmark có cổng hồi quy, SLI tuần, tự kiểm, phiếu chấm mù |
| `baseline.py`, `baseline_report.py`, `screen_luna.py`, `eval_screen.py`, `label_sample.py`, `rank_labels.py`, `rank_shadow_eval.py`, `ranking_a.py` | Đường cũ và công cụ đo, được lõi báo cáo dùng lại |
| `weekly_linux.py`, `deploy/lightsail/` | Lịch tuần trên Ubuntu: hai timer systemd và script điều phối |
| `run_weekly.ps1`, `run_report.ps1`, `run_daily.ps1`, `run_personal_digests.ps1`, `gmail_auth.py` | Lịch tuần trên Windows Task Scheduler, lấy token Gmail |
| `configs/` | Cấu hình biến thể cho `bench.py` |
| `tests/` | Bộ kiểm thử pytest |
| `docs/` | Runbook và ghi chú nghiên cứu nguồn (`docs/research/`) |

Thư mục `data/` và `reports/` chứa dữ liệu chạy thật và được git bỏ qua.

## Cài đặt

Yêu cầu Python 3.12.

```powershell
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
Copy-Item .env.example .env
python -X utf8 -B dashboard_auth.py set-admin-password
```

Điền các biến cần dùng vào `.env`. Khóa API chỉ đặt trong `.env`, không commit file này. Các nguồn tùy chọn cần thêm thư viện riêng, ví dụ `Scweet` cho X. Nguồn nào thiếu khóa hoặc thiếu thư viện sẽ được bỏ qua và ghi trạng thái `credentials_required`.

## Chạy

```powershell
python -X utf8 -B collect.py list                                  # các tuyến và trạng thái
python -X utf8 -B collect.py run --days 9                          # thu thập
python -X utf8 -B weekly_report.py build --week 2026-11-23         # dựng báo cáo một tuần (ngày thứ Hai)
python -X utf8 -B weekly_report.py send --week 2026-11-23          # gửi cho người nhận đang bật
python -X utf8 -B dashboard_server.py --port 8768                  # dashboard tại http://localhost:8768
```

Đọc JSONL bằng `split("\n")`, không dùng `splitlines()`, vì nội dung bài có thể chứa ký tự phân dòng Unicode.

## Lịch tự động

- **Ubuntu (đang vận hành):** cài các unit trong `deploy/lightsail/` vào `/etc/systemd/system/`, rồi chạy `systemctl daemon-reload` và `systemctl enable --now medireport-cutoff.timer medireport-report.timer`.
  - Thứ Hai 06:00 (giờ Việt Nam): thu thập, chốt và dựng báo cáo.
  - Thứ Hai 09:30: gửi email, chỉ khi snapshot tuần đã được chốt.
  - Hai lượt dùng chung một khóa. Lượt gửi luôn xếp sau lượt chốt. Lượt bị lỡ được chạy bù khi máy khởi động lại.
- **Windows:** dùng `run_weekly.ps1` và `run_report.ps1` với Task Scheduler.

## Kiểm thử và đo

```powershell
python -X utf8 -B -m pytest -q
```

Các bài cần dữ liệu cục bộ sẽ tự bỏ qua khi thiếu dữ liệu. Mọi thay đổi ngưỡng, câu hỏi Jev hoặc công thức xếp hạng được đo bằng `bench.py` trên tập dev, không chỉnh theo tập test.

## Tài liệu

- [Baseline Runbook](docs/Baseline%20Runbook.md)
- [Jev Evaluation Runbook](docs/Jev%20Evaluation%20Runbook.md)
- [Langfuse](docs/Langfuse.md)
- [PRODUCT.md](PRODUCT.md): người dùng và nguyên tắc thiết kế dashboard
- [docs/research/](docs/research/): khảo sát nguồn và công cụ thu thập

Báo cáo và Kite chỉ nêu dữ kiện có nguồn. Hai thành phần này không đưa khuyến nghị chiến lược và không tư vấn y khoa.
