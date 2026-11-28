# Kiểm tra công cụ thu thập mạng xã hội và NAVER

Ngày 12/11/2026. Báo cáo dựa trên tài liệu upstream, mã gói đã cài và kiểm thử cục bộ.

| Công cụ | Kết quả kiểm tra | Cách dùng cho MediNewsReport |
|---|---|---|
| [TikHub SDK](https://github.com/TikHub/TikHub-API-Python-SDK) | Cài 2.2.0. Endpoint health công khai trả HTTP 200. SDK qua 20 truy vấn từ khóa và 3 lượt lấy bình luận với HTTP giả lập. | Thử đầu tiên cho TikTok, Douyin và Xiaohongshu. Dùng API thương mại, cần khóa và xác nhận giá từng endpoint. |
| [NAVER Search MCP](https://github.com/isnow890/naver-search-mcp) | Gói 1.0.55 khởi động qua stdio với khóa giả, trả danh sách 18 tool, gồm search_news và search_cafearticle, cả hai có tham số query. | Dùng MCP để dò nguồn tương tác. Collector đã gọi NAVER API HUB trực tiếp, hợp với job tự động và dùng cùng loại khóa. |
| [Evil0ctal Douyin TikTok Download API](https://github.com/Evil0ctal/Douyin_TikTok_Download_API) | DTK 5.1.11 đã được thử trên demo công khai. Đọc bình luận theo ID hoạt động với Douyin, TikTok và Bilibili; tìm video theo từ khóa hoạt động trên Bilibili. | Ứng viên tự lưu trữ miễn phí để bổ sung metadata bình luận cho ID đã biết, hoặc tìm video Bilibili. Xem kết quả thử bên dưới. |
| [Scweet](https://github.com/Altimis/Scweet) | X/Twitter. Đợt trước cài 5.8.2 và kiểm tra truy vấn đa ngôn ngữ cục bộ. | Dự phòng cho X nếu có truy cập hợp lệ. Collector hiện có đường gọi X API trực tiếp. |
| [xiaohongshu-cli](https://github.com/jackwener/xiaohongshu-cli) | Repo mô tả tìm note và đọc bình luận, phụ thuộc xác thực phiên/cookie. | Đối chiếu thủ công vài kết quả tiếng Trung với tài khoản đã được cấp quyền. Kiểm tra tài liệu upstream, chưa chạy với phiên thật. |
| [Agent-Reach](https://github.com/Panniantong/Agent-Reach) | Điều phối các công cụ con. Xiaohongshu cần đăng nhập, X được ghi là thử nghiệm. | Hữu ích để khám phá hoặc chẩn đoán. Kiểm tra tài liệu upstream, chưa cài chuỗi công cụ. |
| [XHS-Downloader](https://github.com/JoeanAmier/XHS-Downloader) | API/MCP tài liệu hóa đọc chi tiết từ URL đã biết. Chức năng tự đọc cookie từ trình duyệt được đánh dấu đã hỏng. | Chỉ cân nhắc bổ sung metadata cho URL đã biết, với download=false. Kiểm tra tài liệu upstream, chưa chạy collector của repo. |
| [JustOneAPI Xiaohongshu](https://github.com/justoneapi-labs/xiaohongshu-api) | Chạy 5 test offline tại commit fe4139bcc665da29d54a67021fa924c55949ba42. Mẫu hỗ trợ tìm, chi tiết, bình luận, trả lời. Token nằm trong query string. | Ứng viên đối chứng Xiaohongshu. Cần JUSTONEAPI_TOKEN, kiểm tra giá và che URL khỏi log khi gọi. |

[TikTok Research API](https://developers.tiktok.com/products/research-api/) có tìm video và đọc bình luận cho tổ chức/dự án nghiên cứu đủ điều kiện. Khả năng sử dụng cho bản tin kinh doanh của dự án phụ thuộc mục đích đã được TikTok phê duyệt.

## Chạy thử TikHub

Cài gói ghim bằng python -m pip install tikhub==2.2.0 trong môi trường Python riêng.

    python D:/MediNewsReport/probe_tikhub.py --self-test
    python D:/MediNewsReport/probe_tikhub.py --platform tiktok --scope confinement --language vi
    python D:/MediNewsReport/probe_tikhub.py --platform douyin --scope confinement
    python D:/MediNewsReport/probe_tikhub.py --platform xiaohongshu --scope postpartum_care

Lệnh gọi thật đọc TIKHUB_API_KEY từ môi trường. Mỗi lượt gọi đúng một endpoint dữ liệu, không tự retry. Dùng --post-id ID thay --scope để thử đọc bình luận cho một bài đã xác minh, kể cả bài đăng tuần trước. Lệnh chỉ xuất cấu trúc phản hồi, số phần tử quan sát được và thời gian. Phản hồi upstream có thể có lỗi bên trong data dù wrapper báo thành công, nên cần xem số liệu và kiểm tra mẫu trước khi nhập kho.

- TikTok dùng hai scope với vi, ja, ko, en, es, de, zh, fr và tham số vùng tương ứng. Douyin và Xiaohongshu dùng tiếng Trung. NAVER dùng tiếng Hàn, ví dụ 산후조리원 và 산후 회복.
- Đợt thật đầu tiên chạy một trang mỗi truy vấn và một trang bình luận cho một bài đã xác minh trên mỗi nền tảng. Có thể chạy Xiaohongshu bằng cả TikHub và JustOneAPI với cùng từ khóa và cùng thời điểm.
- Đối chiếu số kết quả đúng scope, số URL mở được, ID và thời điểm hợp lệ, tỷ lệ trùng, số bình luận mới có ID cha, độ đầy đủ chỉ số tương tác, độ trễ và phí thực tế trên mỗi kết quả đạt. Đọc mẫu trên nền tảng để gắn nhãn mức độ phù hợp. Tài liệu [tính giá TikHub](https://docs.tikhub.io/186826052e0) áp giá theo endpoint và lượng request.
- Khi có phản hồi thật, ánh xạ các trường đã xác minh vào bản ghi của nhóm social_community. Dùng thời điểm của bình luận để đối chiếu mốc gửi mail trước đó và dùng ID bài cha để gom về bài gốc.
- Khi có khóa NAVER API HUB, đặt BC53_NAVER_ID và BC53_NAVER_KEY cho job hiện tại. Bản MCP dùng hai tên NCP_APIGW_API_KEY_ID và NCP_APIGW_API_KEY cho cùng loại khóa. Tham khảo [NAVER API HUB](https://api.ncloud-docs.com/docs/naver-api-hub-overview).

## Kiểm tra kho chính

11 test dự án qua. Audit đọc SQLite và JSONL ghi nhận 129 URL duy nhất. Lượt gần nhất của 44 nguồn đang bật đều báo OK. Kho có 3 bản ghi nhóm newsletter_website qua RSS, 18 web crawl, 42 search và 66 social community (57 bài, 9 bình luận). Số bản ghi social từ truy vấn tiếng Việt đang là 0. Số liệu phản ánh lượt đã lưu trong kho. Bài thử SDK và MCP lần này chưa xác thực truy vấn thật vì các biến khóa chưa có.

## Kiểm chứng DTK 5.1.11 ngày 12/11/2026

Đã cài từ commit 3c045e1 trong môi trường Python tạm trên Windows. Kiểm tra thật qua [demo chính thức](https://demo.douyin.wtf/) phiên bản 5.1.11, dùng tài khoản demo công khai, chỉ đọc. Máy có Docker CLI nhưng Docker Engine chưa chạy, nên kết quả mạng phản ánh máy chủ demo.

| Kiểm tra | Kết quả |
|---|---|
| Douyin đọc bình luận theo ID mẫu của repo | HTTP 200, trả 3 bình luận. |
| TikTok đọc bình luận theo ID mẫu của repo | HTTP 200, trả 2 bình luận. |
| TikTok tìm bài với postpartum care | HTTP 503, IDENTITY_LOGIN_REQUIRED. Tài khoản demo của DTK không thay thế phiên đăng nhập TikTok. |
| Douyin tìm bài với 坐月子 | HTTP 400, UNSUPPORTED_CONTENT. |
| Bilibili tìm bài với 坐月子 | HTTP 200, 5 kết quả, cả 5 có cụm từ trong tiêu đề và có ngày. Đọc bình luận của một video trả HTTP 200 và 0 mục. |
| Bilibili tìm bài với 产后护理 | HTTP 200, 4 kết quả, 1 có cụm từ trong tiêu đề và có ngày. Đọc bình luận của video đó trả HTTP 200 và 2 mục. |

Phản hồi bình luận có comment_id, content_id, parent_id, created_at, digg_count và reply_count. Có thể thử cập nhật bình luận mới từ danh sách video đã biết và lưu metadata tối thiểu theo mốc thời gian. Mẫu Douyin/TikTok chứng minh endpoint hoạt động với hai video cụ thể. Độ phủ, phân trang và độ ổn định của bản tự lưu trữ chưa được đo. Upstream mô tả giới hạn bình luận Bilibili ở chế độ khách và không khuyến nghị dùng demo làm backend chạy định kỳ. Kết quả demo chưa nhập kho chính. [Giới hạn nền tảng và demo](https://github.com/Evil0ctal/Douyin_TikTok_Download_API#-what-it-can-fetch)

Lượt lặp lại Bilibili trả 6 kết quả khớp cụm từ có URL, đều mang ngày 12/11/2026. Đây là mẫu nhỏ của một ngày.

Kiểm thử cục bộ với khóa test tạm có 527 test trọng tâm qua, gồm parser, truy vấn và quyền demo. Bộ unit/replay đầy đủ lần đầu có 3.564 test qua, 81 fail và 2 error. Sau khi đặt khóa test, chạy lại các ca chưa qua còn 74 fail, tập trung vào script cài đặt, backup và transcriber trên môi trường Windows. Chưa xác minh bộ đầy đủ trong môi trường Linux theo CI.
