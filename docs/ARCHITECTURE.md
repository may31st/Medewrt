# Kiến trúc MediReport

Tài liệu mô tả luồng dữ liệu, vai trò của từng mô hình, các lớp kiểm soát chất lượng và cách triển khai. Số liệu đo nằm trong [EVALUATION.md](EVALUATION.md).

## Nguyên tắc

| Thành phần | Đảm nhận | Không đảm nhận |
|---|---|---|
| Mã | Thu thập, chuẩn hóa, gộp, đếm, cắt tuần, đối chiếu số và trích dẫn với nguồn, xếp hạng theo công thức | Phán đoán ngữ nghĩa |
| Jev (TypeSafe) | Trả xác suất cho câu hỏi có kiểu: cùng sự kiện, đúng phạm vi, hữu ích, tóm tắt có đúng nguồn | Viết văn bản |
| Luna (OpenAI) | Viết tóm tắt tiếng Việt, xét các ca Jev chưa chắc, rà cờ ở nhóm tin vào email | Quyết định cuối cùng khi bộ kiểm của mã đã bác |

Mọi lời gọi mô hình đi qua bộ nhớ đệm (`data/jev_cache.jsonl`, `data/luna_cache.jsonl`). Nhờ vậy, dựng lại một tuần cho ra cùng kết quả và gần như không tốn chi phí, và benchmark chạy lại được với 0 USD.

## Luồng tám khâu

```mermaid
flowchart LR
    A[sources.json<br/>~580 tuyến, 27 ngôn ngữ] --> B[1. Thu thập<br/>collect.py]
    B --> C[(collection.sqlite3)]
    C --> D[2. Chốt tuần<br/>weekly_window.py]
    D --> E[3. Gộp sự kiện<br/>Jev same_event]
    E --> F[4. Sàng lọc<br/>Jev + luật + Luna]
    F --> G[5. Tóm tắt<br/>Luna viết, mã + Jev kiểm]
    G --> H[6. Quốc gia, chiều, cờ]
    H --> I[7. Xếp hạng SJF<br/>ranking_s.py]
    I --> J[8. Excel + email<br/>Gmail API]
    J --> K[Dashboard + Kite]
```

| Khâu | Module | Đầu ra |
|---|---|---|
| 1. Thu thập | `collect.py` và các bộ chuyển đổi `*_sources.py` | Bản ghi chuẩn hóa trong SQLite. Có chống trùng theo URL, lưu phiên bản và lưu thô 28 ngày. |
| 2. Chốt tuần | `weekly_window.py`, `relevance.py` | Snapshot thứ Hai–Chủ nhật (giờ Việt Nam) kèm tin đến muộn. Manifest ghi mốc chốt. |
| 3. Gộp sự kiện | `weekly_report.py`, `story.py` | Cụm tin. Hai bài được gộp khi Jev đánh giá cùng sự kiện với xác suất ≥ 0,7. |
| 4. Sàng lọc | `screen.py`, `scope_routing.py` | Quyết định giữ hoặc loại kèm lý do. Luna phân xử các ca nằm giữa hai ngưỡng. |
| 5. Tóm tắt | `weekly_report.py` | Tóm tắt tiếng Việt. Tóm tắt nào không qua kiểm chứng sẽ bị ẩn và thay bằng tiêu đề gốc. |
| 6. Gắn nhãn | `countries.py`, `screen.py` | Quốc gia kèm căn cứ, chiều thông tin, cờ cần kiểm tra. |
| 7. Xếp hạng | `ranking_s.py` | Thứ tự SJF: điểm hữu ích trừ phạt cờ. Khi bằng điểm, ưu tiên số nguồn độc lập rồi đến thời điểm đăng. |
| 8. Phát hành | `report_email.py`, `report_operations.py` | `BC53.xlsx` và `BC53.eml`. Mỗi địa chỉ nhận một lần cho mỗi kỳ. |

## Kiểm soát chất lượng đầu ra mô hình

- **Số và trích dẫn:** mọi con số trong tóm tắt phải xuất hiện trong đoạn nguồn. Trích dẫn phải khớp nguyên văn. Mã kiểm hai điều này trước khi Jev kiểm chứng.
- **Viết lại có giới hạn:** khi bản nháp bị bác, Luna được viết lại đúng một lần với các đoạn nguồn được chỉ định. Bản viết lại vẫn phải qua kiểm chứng.
- **Chống chèn lệnh:** prompt yêu cầu bỏ qua mọi hướng dẫn nằm trong nội dung thu thập. Nội dung nguồn chỉ được dùng làm dữ kiện.
- **Phạm vi nội dung:** báo cáo và Kite chỉ nêu dữ kiện có nguồn, không đưa khuyến nghị chiến lược và không tư vấn y khoa. Kite từ chối câu hỏi sức khỏe.
- **Kite:** router phân loại ý định, tìm kiếm FTS5 kết hợp vector, Jev xếp lại. Câu trả lời được tách thành từng ý; mỗi ý ghi rõ nguồn hỗ trợ và được kiểm chứng riêng.

## Quan sát vận hành

- `telemetry.py` tạo mỗi tuần một trace Langfuse, đi từ thu thập đến gửi email. Mỗi bước ghi thời lượng và mã thoát. Thiếu khóa Langfuse thì các bước vẫn chạy bình thường.
- Manifest của từng tuần ghi chi phí Jev và Luna, số tin qua mỗi khâu và nguồn của snapshot.
- Dashboard hiển thị Quy trình, Lịch sử chạy, sức khỏe tuyến và điểm nghẽn.

## Triển khai

```mermaid
flowchart LR
    U[Người dùng] -->|HTTPS| C[Caddy]
    C -->|127.0.0.1:8768| D[dashboard_server.py]
    T1[timer thứ Hai 06:00] --> W1[weekly_linux.py cutoff]
    T2[timer thứ Hai 09:30] --> W2[weekly_linux.py send]
    W1 --> FS[(data/, reports/)]
    W2 --> G[Gmail API]
    D --> FS
```

- Máy chủ Ubuntu chạy dashboard dưới systemd, chỉ nghe trên loopback. Caddy lo HTTPS, nén và chặn POST khác nguồn.
- Hai timer systemd chạy lịch tuần. Chúng dùng chung một khóa tệp, lượt gửi xếp sau lượt chốt, và lượt bị lỡ được chạy bù.
- Lượt gửi từ chối chạy khi tuần chưa được chốt.
- Chi tiết cài đặt: [deploy/lightsail/README.md](../deploy/lightsail/README.md).

## Bảo mật

- Khóa API chỉ đặt trong `.env`, không commit.
- Phiên đăng nhập lưu băm SHA-256 của token. Cookie dùng HttpOnly và SameSite=Lax; khi đi qua Caddy thì thêm Secure.
- Có hai vai trò. Admin dùng mật khẩu, được băm PBKDF2. Staff đăng nhập bằng Google, chỉ khi Gmail đó đã được bật trong mục Kho tài khoản.
- Máy chủ từ chối yêu cầu có Host không phải loopback. Yêu cầu ghi phải có Origin khớp.
