# Langfuse Cloud cho BC53

Từ 19/11/2026, mỗi lần dựng báo cáo có thể gửi dấu vết sang Langfuse Cloud. Mã nằm ở `telemetry.py` và chỉ dùng thư viện chuẩn của Python, không cần cài SDK. Dữ liệu đi theo chuẩn OpenTelemetry (OTLP/HTTP JSON) tới `/api/public/otel/v1/traces`, đăng nhập Basic bằng cặp khóa public/secret, kèm header `x-langfuse-ingestion-version: 4` để hiện ngay.

## Cài đặt (một lần)

1. Tạo tài khoản và một project trên https://cloud.langfuse.com (EU) hoặc https://us.cloud.langfuse.com (US).
2. Vào **Project settings → API keys**, tạo cặp khóa.
3. Thêm vào `.env`:

```
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
LANGFUSE_BASE_URL=https://cloud.langfuse.com
```

`LANGFUSE_BASE_URL` có thể bỏ trống nếu project ở EU. Project ở US thì ghi `https://us.cloud.langfuse.com`. Tên cũ `LANGFUSE_HOST` vẫn được đọc.

Tùy chọn thêm:

| Biến | Tác dụng |
|---|---|
| `BC53_LANGFUSE=0` | Tắt hẳn, không cần xóa khóa |
| `BC53_LANGFUSE_CONTENT=0` | Chỉ gửi số liệu (mô hình, token, chi phí, thời gian, trạng thái), không gửi prompt và câu trả lời |

Không có khóa thì hệ thống chạy như cũ và không gửi gì.

## Những gì được gửi

- **Một trace cho mỗi lần chạy:**
  - `weekly_report.py build/send` tạo trace `bc53-weekly-build`;
  - `baseline.py` tạo trace `bc53-baseline-report`.
- **Thông tin gắn với trace:**
  - session `week-<thứ Hai>`, nên các lần dựng cùng tuần (v1, v2, Luna) nằm chung một session để so sánh;
  - tag `variant:v1|v2` và `judge:jev|luna`;
  - đầu ra là tóm tắt: số tin vào file, phân luồng, chi phí, số lượt gọi và top 5 của bảng xếp hạng chính thức.
- **Mỗi lượt gọi mô hình là một generation** (cả lượt thử lại):
  - Luna (`gpt-6-luna`): token vào, token cache, token ra, chi phí, temperature, `response_id`.
  - Jev (`jev-1.14.0`): token vào, chi phí, trạng thái tài liệu và danh sách câu hỏi, câu trả lời Noul/Score.
  - Tên generation là tên bước: `screen`, `classify`, `draft`, `verify`, `same_event`, `rerank`…
  - Lượt lỗi (429, mạng, sai cấu trúc) được đánh dấu mức ERROR.
- **Không được gửi:**
  - câu trả lời lấy lại từ bộ nhớ đệm (`data/luna_cache.jsonl`, `data/jev_cache.jsonl`), vì đó không phải lượt gọi mô hình;
  - khóa `.env`.
- **Văn bản dài** (prompt, trích đoạn) bị cắt ở 12.000 ký tự.
- **Dữ liệu cá nhân:** trích đoạn gửi đi là bản đã che (email, số điện thoại, @tên) giống bản gửi cho mô hình. Nếu không muốn bất kỳ nội dung nào lên Langfuse, đặt `BC53_LANGFUSE_CONTENT=0`.

## Cả lượt chạy tuần (từ 26/11/2026)

- **Một trace `medireport-weekly-run` mỗi tuần,** session `week-<thứ Hai>`, tag `weekly-run`. Trace gồm hai phần:
  - "09:00 · Thu thập & dựng báo cáo" do `run_weekly.ps1` mở (luôn mở trace mới);
  - "10:00 · Gửi email & đánh giá" do `run_report.ps1` mở, nhập vào trace của tuần nếu trace được mở chưa quá 20 giờ, nếu không thì mở trace riêng.
- **Mỗi bước là một mục con:** thu thập, dọn dữ liệu YouTube, xuất kho, cắt tuần, sức khỏe tuyến, danh mục nguồn, tự kiểm, dựng báo cáo, gửi email, đánh giá tuần. Bước có mã thoát khác 0 hiện mức WARNING; phần có mã thoát khác 0 hiện mức ERROR.
- **Bước thu thập** có thêm một mục cho mỗi nhóm nguồn (YouTube yt-dlp, Apify, X, RSS…), lấy từ bảng `runs` của `collection.sqlite3`: từ lúc tuyến đầu tiên bắt đầu tới lúc tuyến cuối cùng xong, số tuyến, số lượt lỗi, số bài mới. Không gửi từng tuyến; thời gian từng tuyến xem ở trang Run history.
- **Dựng báo cáo** (`medireport-weekly-build`) nằm dưới bước của nó, chia thành các khâu: đọc snapshot & gộp tin, sàng lọc, J3b (nếu có), viết & kiểm chứng tóm tắt, quốc gia, xếp hạng, xuất Excel & email. Lượt gọi Jev và Luna nằm dưới khâu đã gọi chúng.
- **Cách hoạt động:** script PowerShell gọi `python src/telemetry.py open|step|close`. `step` chạy lệnh, ghi đầu ra vào log như cũ, và truyền `BC53_TRACE_ID` / `BC53_TRACE_PARENT` cho lệnh con. Trạng thái của tuần nằm ở `data/logs/trace-<tuần>.json`.
- **Không có khóa** (hoặc `BC53_LANGFUSE=0`): `step` chỉ chạy lệnh. Lỗi gửi lên Langfuse không bao giờ đổi mã thoát của bước.
- **Xem trên Langfuse:** mở trace `medireport-weekly-run` rồi chọn chế độ timeline để thấy khâu nào chậm nhất. Khoảng trống giữa hai phần là thời gian chờ tới lịch 10:00.

## Kiểm tra

- Dòng in cuối của `weekly_report.py build` có trường `langfuse`, ví dụ `"enabled, 412 spans sent"`.
- `manifest.json` ghi trạng thái lúc dựng xong.
- **Khi gửi lỗi** (sai khóa, mất mạng), trạng thái có dạng `"enabled, 0 spans sent, 3 export errors (last: HTTP 401)"`, còn báo cáo vẫn dựng bình thường.
- **Test:** `python -X utf8 -B -m unittest test_telemetry` (dùng bộ gửi giả, không gọi mạng).

## Gợi ý dùng trên Langfuse

- **So sánh bản:** lọc theo tag `variant:v2` hoặc `judge:luna`; mở session của một tuần để thấy ba lần dựng cạnh nhau.
- **Tìm lỗi:** lọc theo level ERROR, hoặc theo generation `verify` có `status_message`.
- **Theo dõi chi phí:** dùng tab Cost theo model (Luna và Jev) để đối chiếu với `cost_usd` trong manifest.
