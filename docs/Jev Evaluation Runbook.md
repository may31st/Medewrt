# Jev Evaluation Runbook

Bản không dùng Jev vẫn là cấu hình mặc định. Cùng bộ thu, schema, kỳ, điểm xếp hạng, Excel và email xem trước. Cấu hình chỉ đổi nơi chạy lọc/phân loại và kiểm chứng. GPT-6 Luna luôn viết bản tóm tắt.

| Cấu hình | CLI | Lọc, phân loại | Kiểm chứng |
| --- | --- | --- | --- |
| A | baseline | Luna | Luna |
| B | jev-classify | Jev | Luna |
| C | jev-verify | Luna | Jev |
| D | jev | Jev | Jev |

## Chạy thử nghiệm ghép cặp

Chọn một snapshot đã được phép gửi tới cả hai nhà cung cấp. Thay đường dẫn ở lệnh đầu bằng snapshot đã duyệt. Các bước dưới đây dùng PowerShell 7 và lấy khóa vào biến môi trường của phiên hiện tại.

```powershell
Set-Location D:\MediNewsReport
$env:OPENAI_API_KEY = Read-Host "OpenAI API key" -MaskInput
$env:TYPESAFE_API_KEY = Read-Host "TypeSafe API key" -MaskInput
python -X utf8 -B src/baseline.py --week-end 2026-11-09 --profile baseline --input data/approved-eval-snapshot.jsonl --out reports/abc53-a
foreach ($profile in "jev-classify", "jev-verify", "jev") {
    python -X utf8 -B src/baseline.py --week-end 2026-11-09 --profile $profile --input reports/abc53-a/input.json --out "reports/abc53-$profile"
    if ($LASTEXITCODE -ne 0) { Write-Warning "Kiểm tra lượt chạy $profile" }
}
python -X utf8 -B src/compare_runs.py reports/abc53-a reports/abc53-jev-classify reports/abc53-jev-verify reports/abc53-jev --out reports/abc53-comparison.json
Remove-Item Env:OPENAI_API_KEY,Env:TYPESAFE_API_KEY
```

Mỗi lượt tạo thư mục mới. Trình đối chiếu yêu cầu cùng hash snapshot, kỳ, rubric, độ phủ nguồn đầu vào và tập ID. JSON so sánh có quyết định khác nhau theo mục, chi phí ước tính, thời gian và số fallback. Đối soát chi phí từ usage với hóa đơn. Trace Langfuse tùy chọn dùng cấu hình trong Baseline Runbook.

## Ngưỡng, giới hạn và đánh giá

Model Jev mặc định ghim jev-1.14.0. Có thể chỉ định --jev-model. Ngưỡng thử --jev-threshold mặc định 0,65, áp dụng trước khi chuyển Luna. Khâu kiểm chứng lưu phán đoán hỗ trợ, mâu thuẫn hoặc thiếu bằng chứng theo trường; điểm Jev dùng để định tuyến, điểm ranking giữ nguyên. Chạm giới hạn số lần gọi, mất quyền hoặc lỗi sau retry được ghi vào usage và đường xử lý fallback/QC. Ngân sách --max-calls dùng chung hai nhà cung cấp trong mỗi lượt chạy, kể cả retry.

Kết quả chạy thử kỹ thuật dùng để xác minh tích hợp. Cần tập nhãn do QC duyệt, chia theo sự kiện và ngôn ngữ, để hiệu chỉnh ngưỡng và tính recall, macro-F1, lỗi claim lọt qua, phút QC và chi phí trên tin đạt. So sánh theo khâu cần dùng chung đoạn nguồn và cùng bản nháp cho verifier. Sau khi chốt ngưỡng mới chạy holdout độc lập. Email đầu ra là bản xem trước dành cho QC.
