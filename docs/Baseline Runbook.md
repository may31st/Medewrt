# Baseline Runbook

Bản baseline BC53 dùng GPT-6 Luna trên Responses API. Luồng đọc bản xuất của bộ thu, cố định đầu vào theo lượt chạy, lọc kỳ theo giờ Việt Nam, chuẩn URL và gộp DOI, phân loại hai phạm vi và bốn chiều, viết bản tóm tắt tiếng Việt, kiểm trích dẫn rồi dùng Luna kiểm chứng nội dung. Báo cáo tạo bản xem trước để QC kiểm tra trước khi phát hành.

## Chạy trên Windows

Cài Python 3.12 và openpyxl. Mở PowerShell 7 tại thư mục dự án.

```powershell
python -m pip install "openpyxl>=3.1,<4"
$env:OPENAI_API_KEY = Read-Host "OpenAI API key" -MaskInput
python -X utf8 -B src/baseline.py --week-end 2026-11-09 --input data/items.jsonl
Remove-Item Env:OPENAI_API_KEY
```

Mốc kết thúc luôn là thứ Hai. Nếu bỏ --week-end, chương trình dùng thứ Hai gần nhất theo giờ Việt Nam. Có thể thêm --collect để gọi bộ thu CLI rồi xuất dữ liệu trước bước xử lý. Tuyến Gmail tiếp tục chạy qua automation Codex, hãy bảo đảm dữ liệu Gmail của kỳ đã vào kho trước khi lập báo cáo. Dùng snapshot cục bộ khi chạy lại để giữ cùng đầu vào.

Trước khi chạy với dữ liệu thật, kiểm tra quyền dùng metadata và đoạn nguồn cho API model. Mỗi lần gọi model chỉ nhận bằng chứng văn bản, loại mục và bản tóm tắt cần kiểm chứng tùy bước. Bình luận và bài cộng đồng chỉ có metadata sẽ chờ đoạn nguồn. Đoạn bổ sung chỉ được dùng khi bản ghi có evidence_excerpt và model_input_allowed bằng true. Không đánh dấu quyền từ đầu ra model.

## Đầu ra

- BC53.xlsx gồm Danh sách tin và Tổng hợp kỳ. Các mục cần kiểm tra có cờ và lý do, email chỉ chọn tối đa 5 mục đã qua kiểm tra tự động. Mức bằng chứng chỉ tiêu đề được ghi riêng.
- BC53.eml chứa email xem trước và đính kèm đúng bản Excel, để QC xem trước.
- manifest.json chứa mã lượt chạy, kỳ, hash snapshot, model, số mục, độ phủ và chi phí ước tính.
- decisions.json và usage.jsonl lưu quyết định và số liệu theo lần gọi. input.json lưu snapshot đầu vào. Cần quản lý quyền truy cập thư mục reports theo dữ liệu gốc.
- Độ phủ unknown hoặc partial cần được người duyệt xem trước khi kết luận tuần trống. Khi lỗi model, lệnh trả mã 1 và vẫn tạo báo cáo có cờ.

Đơn giá theo GPT-6 Luna Standard tại ngày 13/11/2026. Chi phí mỗi lượt gọi lấy từ token thực tế, phân biệt input, cache read, cache write và output. Số lần thiếu usage được ghi riêng. Chi phí hiện chỉ gồm model, chưa gồm nguồn dữ liệu, hạ tầng và công duyệt. Đối soát số tiền với hệ thống billing khi dùng thực tế. [Bảng giá Luna](https://developers.openai.com/api/docs/models/gpt-6-luna)

Langfuse là tùy chọn, không cần cài SDK: thêm LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY (và LANGFUSE_BASE_URL nếu project ở US) vào .env. Mỗi lượt chạy là một trace, mỗi lượt gọi Luna/Jev là một generation có token, chi phí và nội dung; BC53_LANGFUSE_CONTENT=0 chỉ gửi số liệu, BC53_LANGFUSE=0 tắt hẳn. Chi tiết trong [Langfuse.md](Langfuse.md).

## Phạm vi baseline

Gộp chính xác theo URL chuẩn hóa hoặc DOI. Điểm thử nghiệm dựa vào mức bằng chứng và loại mục, chưa ước lượng được số nguồn độc lập, điểm độ mới không được cộng. Trạng thái qua kiểm tra tự động dành cho bản xem trước. Gộp theo sự kiện, trích bằng chứng toàn văn, so sánh snapshot bảng giá, xử lý dữ liệu đến muộn và luồng duyệt/gửi mail thực tế là các phần tiếp theo.

```powershell
python -X utf8 -B -m unittest discover -q
```
