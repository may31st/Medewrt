# Đánh giá và benchmark

Mọi thay đổi về ngưỡng, câu hỏi Jev, prompt hoặc công thức xếp hạng đều được đo trước khi đưa vào vận hành. Tài liệu này mô tả cách đo. Kết quả chi tiết của từng lượt đo nằm trong thư mục nội bộ `docs/benchmarks/`, không có trong repo.

## Tập dữ liệu

| Tập | Dùng cho | Ghi chú |
|---|---|---|
| Golden v1 (`golden.py`) | Nhãn phạm vi, hữu ích, cùng sự kiện, tóm tắt đúng nguồn | Mỗi nhãn được gán sau khi đọc bài gốc. Chỉ thêm dòng mới; muốn sửa thì thêm dòng có `supersedes`. |
| dev-0 | Tinh chỉnh ngưỡng và câu hỏi | Các tuần đã có nhãn |
| test | Xác nhận cuối | Bắt đầu từ tuần 30/11/2026. Chấm mù sau 4 tuần, không tinh chỉnh trên tập này |
| Phiếu chấm mù (`blind_sheet.py`) | Chấm hữu ích mà người chấm không biết tin đến từ cách xếp hạng nào | |

## Benchmark có cổng hồi quy

```powershell
python -X utf8 -B src/bench.py --help
```

- Mỗi cấu hình trong `configs/*.json` là một biến thể, ví dụ ngưỡng gộp tin hoặc cổng phạm vi.
- `bench.py` dựng lại các tuần từ snapshot đã chốt và dùng câu trả lời mô hình đã lưu đệm, nên lượt đo lặp lại cho cùng kết quả với chi phí 0 USD. Chỉ khi cho phép gọi mô hình mới phát sinh chi phí.
- Chỉ số gồm:
  - Sàng lọc: tỷ lệ giữ nhầm và loại oan theo nhãn phạm vi.
  - Xếp hạng: độ chính xác của nhóm email và top 10, nDCG@5.
  - Tóm tắt: tỷ lệ tóm tắt hiển thị sai nguồn.
  - Chi phí cho mỗi tuần.
- Khoảng tin cậy được tính bằng bootstrap. Một biến thể chỉ thay bản đang chạy khi vượt cổng hồi quy và hơn bản đang chạy quá mức chênh tối thiểu đặt trước.

## Kite

`bench_chat.py` đo router, độ liên quan khi tìm kiếm (nDCG@10) và tỷ lệ ý được kiểm chứng trên bộ câu hỏi cố định. Bộ này đo hai biến thể: có Jev xếp lại và chỉ dùng Luna.

## Theo dõi hằng tuần

Sau mỗi lượt gửi, `eval_week.py` tính SLI tuần và xuất phiếu gán nhãn golden cho tuần đó. `auto_audit.py` so phân phối của tuần với 4 tuần trước để phát hiện trôi dữ liệu.

## Kết quả mốc (dev-0, 25–26/11/2026)

| Hạng mục | Kết quả |
|---|---|
| Sàng lọc v4 | Giữ nhầm 0,07; loại oan 0,02; 274 bài bẫy chỉ lọt 7 |
| Xếp hạng SJF | Nhóm email 0,867; top 10 0,867; nDCG@5 0,874 |
| Tóm tắt | 0/24 tóm tắt đang hiện sai nguồn |
| Kite (bản có Jev) | nDCG@10 0,885 trên test3 |

Các số này đo trên dev-0. Số đo trên tập test sẽ được bổ sung sau đợt chấm mù.
