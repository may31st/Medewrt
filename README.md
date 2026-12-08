# MediReport · BC53

[![CI](https://github.com/may31st/Medewrt/actions/workflows/ci.yml/badge.svg)](https://github.com/may31st/Medewrt/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)

MediReport là hệ thống báo cáo tuần bằng tiếng Việt về thị trường ở cữ và chăm sóc mẹ sau sinh. Mỗi sáng thứ Hai, hệ thống thu thập tin từ hơn 580 tuyến nguồn bằng 27 ngôn ngữ, sàng lọc, tóm tắt có kiểm chứng, xếp hạng và gửi email kèm Excel. Hệ thống có dashboard nội bộ và chatbot tra cứu Kite.

Nguyên tắc thiết kế: **dữ liệu và phép tính do mã đảm nhận, phán đoán do Jev, văn bản do Luna**. Jev (TypeSafe) trả xác suất cho các câu hỏi có kiểu. Luna (OpenAI) viết tiếng Việt và xét những ca Jev chưa chắc. Mọi câu trả lời của mô hình đều được lưu đệm, nên dựng lại một tuần gần như không tốn chi phí.

Đọc thêm: [Kiến trúc](docs/ARCHITECTURE.md) · [Đánh giá và benchmark](docs/EVALUATION.md) · [Triển khai](deploy/lightsail/README.md)

## Luồng xử lý

1. **Thu thập.** `collect.py` chạy các tuyến khai báo trong `sources.json`, gồm RSS, website, tìm kiếm, mạng xã hội, newsletter và dữ liệu mở. Bản ghi được chuẩn hóa và lưu vào cơ sở dữ liệu (PostgreSQL trên máy chủ, SQLite khi chạy cục bộ; xem [Lưu trữ](#lưu-trữ)).
2. **Chốt tuần.** Snapshot gồm tin của tuần trước, từ thứ Hai 00:00 đến Chủ nhật 23:59 giờ Việt Nam. Snapshot có thêm tin đến muộn (`weekly_window.py`).
3. **Gộp tin.** Các bài cùng sự kiện được gộp thành một cụm tin (`story.py`).
4. **Sàng lọc.** Câu hỏi Jev và luật định tuyến xét phạm vi và độ hữu ích. Luna rà các ca cần phân xử (`screen.py`, `scope_routing.py`).
5. **Tóm tắt.** Luna viết tóm tắt tiếng Việt. Mỗi con số và trích dẫn được đối chiếu với nguồn trước khi hiển thị.
6. **Xếp hạng.** Áp dụng công thức SJF (`ranking_s.py`).
7. **Đầu ra.** Hệ thống xuất Excel hai sheet và email HTML (`weekly_report.py`, `report_email.py`).
8. **Gửi và đánh giá.** Mỗi địa chỉ nhận một lần cho mỗi kỳ (`report_operations.py`). Sau khi gửi, hệ thống tính SLI tuần (`eval_week.py`).

## Cấu trúc thư mục

```
├── src/                  Mã nguồn Python (chạy bằng python src/<module>.py từ thư mục gốc)
├── dashboard/            Giao diện web của dashboard (HTML, JS, CSS, ảnh)
├── tests/                Bộ kiểm thử pytest
├── configs/              Cấu hình biến thể cho bench.py, mẫu CSV nhập HKEX
├── migrations/postgres/  Migration PostgreSQL theo thứ tự số (src/migrate.py)
├── deploy/lightsail/     Unit systemd, cấu hình PostgreSQL và sao lưu trên Ubuntu
├── deploy/postgres/      docker-compose cho PostgreSQL cục bộ (chạy test)
├── scripts/windows/      Script PowerShell cho Task Scheduler
├── docs/                 Runbook và khảo sát nguồn (docs/research/)
├── sources.json          Danh mục tuyến thu thập
├── pyproject.toml        Thông tin dự án và cấu hình pytest
└── requirements*.txt     Thư viện chạy và thư viện kiểm thử
```

Các module trong `src/` theo nhóm:

| Nhóm | Module |
|---|---|
| Thu thập | `collect`, `*_sources`, `social_free`, `article_text`, `pacing`, `x_scweet`, `newsletter_imap`, `record_contract`, `raw_store`, `language`, `countries`, `quality`, `streams`, `relevance`, `route_health`, `portfolio`, `collection_audit`, `youtube_retention`, `history_backfill` |
| Báo cáo tuần | `weekly_report`, `screen`, `scope_routing`, `ranking_s`, `story`, `weekly_window`, `report_email`, `report_operations`, `delivery`, `range_report` |
| Mô hình | `jev`, `luna`, `telemetry` |
| Dashboard | `dashboard_server`, `dashboard_data`, `dashboard_auth`, `subscriptions`, `story_review`, `filters`, `scope_review_queue`, `url_blocklist`, `schedule_admin`, `schedule_linux`, `country_catalog` |
| Theo dõi đối thủ | `watchlist`, `watch_report` |
| Kite | `chatbot`, `chat_history` |
| Đo lường | `golden`, `bench`, `bench_chat`, `eval_week`, `auto_audit`, `blind_sheet`, `scope_eval`, `rank_draft`, `compare_runs` |
| Đường cũ còn được dùng lại | `baseline`, `baseline_report`, `screen_luna`, `eval_screen`, `label_sample`, `rank_labels`, `rank_shadow_eval`, `ranking_a` |
| Lưu trữ | `store`, `taxonomy`, `migrate`, `sqlite_to_pg`, `shadow_week`, `pg_parity` |
| Vận hành | `weekly_linux`, `gmail_auth` |

Thư mục `data/` và `reports/` chứa dữ liệu chạy thật và được git bỏ qua.

## Cài đặt

Yêu cầu Python 3.12.

```powershell
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
Copy-Item .env.example .env
python -X utf8 -B src/dashboard_auth.py set-admin-password
```

Điền các biến cần dùng vào `.env`. Khóa API chỉ đặt trong `.env`, không commit file này. Các nguồn tùy chọn cần khóa hoặc thư viện riêng, ví dụ token Apify cho X, TikTok và Facebook. Nguồn nào thiếu khóa hoặc thiếu thư viện sẽ được bỏ qua và ghi trạng thái `credentials_required`.

## Chạy

```powershell
python -X utf8 -B src/collect.py list                                  # các tuyến và trạng thái
python -X utf8 -B src/collect.py run --days 9                          # thu thập
python -X utf8 -B src/weekly_report.py build --week 2026-11-23         # dựng báo cáo một tuần (ngày thứ Hai)
python -X utf8 -B src/weekly_report.py send --week 2026-11-23          # gửi cho người nhận đang bật
python -X utf8 -B src/dashboard_server.py --port 8768                  # dashboard tại http://localhost:8768
```

Đọc JSONL bằng `split("\n")`, không dùng `splitlines()`, vì nội dung bài có thể chứa ký tự phân dòng Unicode.

## Lịch tự động

- **Ubuntu (đang vận hành):** sáu timer systemd trong `deploy/lightsail/`, giờ Việt Nam; xem [hướng dẫn triển khai](deploy/lightsail/README.md).
  - Thứ Hai 06:00: thu thập, chốt tuần và dựng báo cáo (`medireport-cutoff`).
  - Thứ Hai 09:30: gửi email, chỉ khi tuần đã được chốt (`medireport-report`).
  - Thứ Năm 06:00: thu thập giữa tuần (`medireport-midweek`).
  - Thứ Hai và thứ Năm 06:00: lượt Theo dõi đối thủ (`medireport-watch`).
  - Mỗi 15 phút: gửi Lịch riêng đến hạn (`medireport-digests`).
  - Hằng ngày 03:30: sao lưu PostgreSQL bằng `pg_dump`, giữ 7 bản (`medireport-pgdump`).
- **Windows:** `scripts/windows/run_weekly.ps1` và `scripts/windows/run_report.ps1` với Task Scheduler.

## Lưu trữ

Mọi module mở cơ sở dữ liệu qua `src/store.py`. Biến `MEDIREPORT_DB` (trong `.env` hoặc môi trường) chọn backend:

- `postgres`: máy chủ chạy PostgreSQL 16 từ 08/12/2026. Mỗi miền dữ liệu là một schema, gồm thu thập, gửi, ứng dụng, Kite, theo dõi và duyệt cờ. Schema được dựng bằng `python -X utf8 -B src/migrate.py`.
- `sqlite` (mặc định): mỗi miền là một file trong `data/`, dùng khi chạy cục bộ.

`src/sqlite_to_pg.py` chuyển dữ liệu giữa hai backend và kiểm số dòng. `src/pg_parity.py` so kết quả dashboard trên hai backend. Cách quay lại SQLite ghi trong [hướng dẫn triển khai](deploy/lightsail/README.md).

## Kiểm thử và đo

```powershell
python -X utf8 -B -m pytest -q
```

Test chạy trên SQLite. Khi đặt `MEDIREPORT_TEST_DATABASE_URL`, các test hai backend chạy thêm trên PostgreSQL. CI dựng sẵn một PostgreSQL cho việc này.

Các bài cần dữ liệu cục bộ sẽ tự bỏ qua khi thiếu dữ liệu. GitHub Actions chạy bộ test này mỗi lần push lên `main` và với mọi pull request. Mọi thay đổi ngưỡng, câu hỏi Jev hoặc công thức xếp hạng được đo bằng `src/bench.py` trên tập dev, không chỉnh theo tập test.

## Tài liệu

- [Kiến trúc](docs/ARCHITECTURE.md): luồng dữ liệu, vai trò mô hình, kiểm soát đầu ra, triển khai, bảo mật
- [Đánh giá và benchmark](docs/EVALUATION.md): tập golden, cổng hồi quy, chỉ số
- [Triển khai trên Ubuntu](deploy/lightsail/README.md)
- [Baseline Runbook](docs/Baseline%20Runbook.md), [Jev Evaluation Runbook](docs/Jev%20Evaluation%20Runbook.md), [Langfuse](docs/Langfuse.md)
- [PRODUCT.md](PRODUCT.md): người dùng và nguyên tắc thiết kế dashboard
- [docs/research/](docs/research/): khảo sát nguồn và công cụ thu thập

Báo cáo và Kite chỉ nêu dữ kiện có nguồn. Hai thành phần này không đưa khuyến nghị chiến lược và không tư vấn y khoa.
