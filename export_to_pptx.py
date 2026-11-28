import os
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.enum.text import PP_ALIGN
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE

def create_deck():
    prs = Presentation()
    prs.slide_width = Inches(13.333)
    prs.slide_height = Inches(7.5)
    blank_layout = prs.slide_layouts[6]
    
    logo_path = 'D:/MediNewsReport/logo_mother_baby_clean.png'
    
    # Colors
    c_white = RGBColor(255, 255, 255)
    c_dark_bg = RGBColor(13, 14, 17)
    c_text_dark = RGBColor(15, 23, 42)
    c_text_muted = RGBColor(100, 116, 139)
    c_card_bg = RGBColor(248, 250, 252)
    c_card_border = RGBColor(226, 232, 240)
    c_blue = RGBColor(30, 58, 138)
    c_cobalt = RGBColor(37, 99, 235)
    c_gold = RGBColor(180, 83, 9)
    c_amber = RGBColor(217, 119, 6)
    c_red = RGBColor(220, 38, 38)
    c_teal = RGBColor(0, 130, 138)
    c_ice_blue = RGBColor(56, 189, 248)
    c_pill_bg = RGBColor(17, 24, 39)
    
    def add_header(slide, breadcrumb_text, badge_text, dark=False):
        # Logo
        if os.path.exists(logo_path):
            slide.shapes.add_picture(logo_path, Inches(0.8), Inches(0.4), height=Inches(0.45))
        
        # Breadcrumb
        tb = slide.shapes.add_textbox(Inches(1.4), Inches(0.4), Inches(6.0), Inches(0.45))
        tf = tb.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.text = breadcrumb_text
        p.font.size = Pt(11)
        p.font.bold = True
        p.font.color.rgb = c_ice_blue if dark else c_gold
        
        # Badge
        badge_box = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(9.5), Inches(0.4), Inches(3.0), Inches(0.38))
        badge_box.fill.solid()
        badge_box.fill.fore_color.rgb = RGBColor(255, 255, 255) if dark else c_pill_bg
        badge_box.line.color.rgb = RGBColor(255, 255, 255) if dark else c_pill_bg
        p_badge = badge_box.text_frame.paragraphs[0]
        p_badge.text = badge_text
        p_badge.font.size = Pt(9.5)
        p_badge.font.bold = True
        p_badge.alignment = PP_ALIGN.CENTER
        p_badge.font.color.rgb = c_dark_bg if dark else c_white

    def add_titles(slide, title_text, subtitle_text, dark=False):
        tb = slide.shapes.add_textbox(Inches(0.8), Inches(1.0), Inches(11.7), Inches(1.2))
        tf = tb.text_frame
        tf.word_wrap = True
        p_title = tf.paragraphs[0]
        p_title.text = title_text
        p_title.font.size = Pt(22)
        p_title.font.bold = True
        p_title.font.color.rgb = c_white if dark else c_text_dark
        
        p_sub = tf.add_paragraph()
        p_sub.text = subtitle_text
        p_sub.font.size = Pt(12)
        p_sub.font.color.rgb = RGBColor(148, 163, 184) if dark else c_text_muted

    def add_footer(slide, section_text, page_str, dark=False):
        # 1px border line
        line = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(0.8), Inches(6.9), Inches(11.73), Inches(0.01))
        line.fill.solid()
        line.fill.fore_color.rgb = RGBColor(50, 60, 75) if dark else c_card_border
        line.line.fill.background()
        
        tb = slide.shapes.add_textbox(Inches(0.8), Inches(6.95), Inches(6.0), Inches(0.3))
        p = tb.text_frame.paragraphs[0]
        p.text = section_text
        p.font.size = Pt(9.5)
        p.font.color.rgb = RGBColor(100, 116, 139) if dark else c_text_muted
        
        tb_page = slide.shapes.add_textbox(Inches(10.5), Inches(6.95), Inches(2.0), Inches(0.3))
        p_page = tb_page.text_frame.paragraphs[0]
        p_page.text = page_str
        p_page.font.size = Pt(9.5)
        p_page.alignment = PP_ALIGN.RIGHT
        p_page.font.color.rgb = RGBColor(100, 116, 139) if dark else c_text_muted

    def add_punchline(slide, punch_text, dark=False):
        tb = slide.shapes.add_textbox(Inches(0.8), Inches(6.45), Inches(11.7), Inches(0.4))
        p = tb.text_frame.paragraphs[0]
        p.text = punch_text
        p.font.size = Pt(11.5)
        p.font.bold = True
        p.font.color.rgb = c_ice_blue if dark else c_blue

    # ==================== SLIDE 1 ====================
    s1 = prs.slides.add_slide(blank_layout)
    add_header(s1, "VMEC · AI-RPT-BC02", "MVP END-TO-END FLOW · v1.1")
    # Left content
    tb1 = s1.shapes.add_textbox(Inches(0.8), Inches(1.3), Inches(8.0), Inches(4.5))
    tf1 = tb1.text_frame
    tf1.word_wrap = True
    p = tf1.paragraphs[0]
    p.text = "KHỐI KINH DOANH · PILOT Q4/2026"
    p.font.size = Pt(11)
    p.font.bold = True
    p.font.color.rgb = c_teal
    
    p = tf1.add_paragraph()
    p.text = "BC53: Hệ thống tự động theo dõi thị trường ở cữ & chăm sóc sau sinh"
    p.font.size = Pt(28)
    p.font.bold = True
    p.font.color.rgb = c_text_dark
    
    p = tf1.add_paragraph()
    p.text = "Tự động thu thập đa kênh, khử trùng đa ngôn ngữ, tóm tắt có neo bằng chứng và phân phối báo cáo định kỳ cho Khối Kinh doanh."
    p.font.size = Pt(13.5)
    p.font.color.rgb = c_text_muted
    
    p = tf1.add_paragraph()
    p.text = "• 2 Phạm vi độc lập   • 4 Chiều thông tin BRD   • 100% Tin có link & ngày đăng"
    p.font.size = Pt(12)
    p.font.bold = True
    p.font.color.rgb = c_blue
    
    p = tf1.add_paragraph()
    p.text = "Tác giả: Team Data & AI (VSF)  |  Business Owner: Vũ Công Xuân Minh  |  BA: Thái Thiện Hưng; Nguyễn Trọng Thiên Khôi"
    p.font.size = Pt(10.5)
    p.font.color.rgb = c_text_muted
    
    if os.path.exists(logo_path):
        s1.shapes.add_picture(logo_path, Inches(9.5), Inches(1.8), height=Inches(3.8))
    add_footer(s1, "BC53 · Báo cáo cập nhật xu hướng thị trường", "1 / 15")

    # ==================== SLIDE 2 ====================
    s2 = prs.slides.add_slide(blank_layout)
    add_header(s2, "01 · BỐI CẢNH & BÀI TOÁN", "VẤN ĐỀ VẬN HÀNH")
    add_titles(s2, "Thông tin thị trường rải rác 4 ngôn ngữ, lẫn tin rác và không định kỳ",
               "Khối Kinh doanh cần cập nhật liên tục nhưng quy trình thủ công hiện tại tốn nguồn lực và dễ bỏ sót xu hướng quốc tế.")
    
    card_data_s2 = [
        ("Đa nền tảng & Đa ngôn ngữ", ["Dữ liệu ở cữ nằm rải rác trên website, báo cáo nghiên cứu, cẩm nang bệnh viện và MXH.", "Nguồn tin chủ đạo ở Trung Quốc, Hàn Quốc, Nhật Bản, Singapore.", "Rào cản ngôn ngữ khiến tìm kiếm thủ công mất nhiều thời gian, dễ thiếu sót."], c_cobalt),
        ("Nhiều nguồn kém tin cậy", ["Không gian mạng tràn ngập bài quảng cáo trá hình (seeding).", "Nhiều tập tục kiêng cữ dân gian chưa được kiểm chứng y khoa.", "Rủi ro dùng sai thông tin cho định hướng sản phẩm và chiến lược."], c_red),
        ("Chưa có quy trình định kỳ", ["Hoàn toàn phụ thuộc vào việc cá nhân tự tìm kiếm khi phát sinh nhu cầu.", "Không có mốc chốt dữ liệu (cutoff) cố định hằng tuần.", "Không lưu trữ được lịch sử biến động giá và mô hình dịch vụ theo thời gian."], c_amber)
    ]
    for i, (title, bullets, dot_col) in enumerate(card_data_s2):
        x = Inches(0.8 + i * 4.0)
        card = s2.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, x, Inches(2.4), Inches(3.7), Inches(3.8))
        card.fill.solid()
        card.fill.fore_color.rgb = c_card_bg
        card.line.color.rgb = c_card_border
        tf = card.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.text = title
        p.font.size = Pt(13)
        p.font.bold = True
        p.font.color.rgb = dot_col
        for b in bullets:
            p_b = tf.add_paragraph()
            p_b.text = "• " + b
            p_b.font.size = Pt(10.5)
            p_b.font.color.rgb = c_text_dark
            
    add_punchline(s2, "Không có công cụ tự động hóa, đội ngũ kinh doanh mất hàng giờ mỗi tuần nhưng vẫn bỏ sót biến động giá và mô hình mới.")
    add_footer(s2, "01 · Bối cảnh & Mục tiêu", "2 / 15")

    # ==================== SLIDE 3 ====================
    s3 = prs.slides.add_slide(blank_layout)
    add_header(s3, "01 · PHẠM VI THEO DÕI", "CHUẨN HÓA DANH MỤC")
    add_titles(s3, "Theo dõi trên 2 phạm vi độc lập và 4 chiều thông tin nghiệp vụ",
               "Gắn nhãn đa chiều để lọc đúng tin giá trị, không nhầm lẫn giữa ở cữ lưu trú và sản phẩm tiêu dùng mẹ bé phổ thông.")
    
    # Left Card
    c1 = s3.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.8), Inches(2.4), Inches(5.7), Inches(3.8))
    c1.fill.solid()
    c1.fill.fore_color.rgb = RGBColor(240, 247, 255)
    c1.line.color.rgb = c_cobalt
    tf1 = c1.text_frame
    tf1.word_wrap = True
    p = tf1.paragraphs[0]
    p.text = "Trục 1: Hai Phạm Vi Theo Dõi Độc Lập"
    p.font.size = Pt(14)
    p.font.bold = True
    p.font.color.rgb = c_blue
    
    p = tf1.add_paragraph()
    p.text = "1. Ở cữ (Postpartum Confinement):"
    p.font.bold = True
    p.font.size = Pt(11.5)
    p.font.color.rgb = c_text_dark
    p = tf1.add_paragraph()
    p.text = "Mô hình trung tâm ở cữ lưu trú, gói ở cữ tại nhà, tập tục và xu hướng văn hóa ở cữ trong nước & quốc tế."
    p.font.size = Pt(10.5)
    p.font.color.rgb = c_text_muted
    
    p = tf1.add_paragraph()
    p.text = "2. Dịch vụ & Sản phẩm chăm sóc sau sinh:"
    p.font.bold = True
    p.font.size = Pt(11.5)
    p.font.color.rgb = c_text_dark
    p = tf1.add_paragraph()
    p.text = "Phục hồi sàn chậu, tư vấn nuôi con bằng sữa mẹ, máy hút sữa thông minh, nền tảng app theo dõi sức khỏe mẹ sau sinh."
    p.font.size = Pt(10.5)
    p.font.color.rgb = c_text_muted

    # Right Card
    c2 = s3.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(6.8), Inches(2.4), Inches(5.7), Inches(3.8))
    c2.fill.solid()
    c2.fill.fore_color.rgb = c_card_bg
    c2.line.color.rgb = c_card_border
    tf2 = c2.text_frame
    tf2.word_wrap = True
    p = tf2.paragraphs[0]
    p.text = "Trục 2: Bốn Chiều Thông Tin (BRD 3.3)"
    p.font.size = Pt(14)
    p.font.bold = True
    p.font.color.rgb = c_gold
    
    dims = [
        "Dịch vụ mới: Ra mắt gói ở cữ, mô hình nghỉ dưỡng kết hợp y tế, chăm sóc tại nhà.",
        "Nhu cầu khách hàng: Hành vi chi tiêu, phản hồi thực tế, băn khoăn giá/chất lượng.",
        "Sản phẩm & công nghệ: Thiết bị phục hồi, giải pháp công nghệ số hỗ trợ sau sinh.",
        "Thị trường & chuyên môn: Báo cáo ngành, số liệu khảo sát, chính sách bảo hiểm."
    ]
    for d in dims:
        p = tf2.add_paragraph()
        p.text = "• " + d
        p.font.size = Pt(10.5)
        p.font.color.rgb = c_text_dark
        
    p = tf2.add_paragraph()
    p.text = "Ranh giới MVP: Chỉ xử lý text, không OCR ảnh/video; Không đưa khuyến nghị chiến lược hay tư vấn y khoa."
    p.font.size = Pt(10)
    p.font.italic = True
    p.font.color.rgb = c_red
    
    add_punchline(s3, "Một cập nhật có thể thuộc cả 2 phạm vi nhưng chỉ xuất hiện 1 lần duy nhất trong báo cáo, loại bỏ hoàn toàn trùng lặp.")
    add_footer(s3, "01 · Bối cảnh & Mục tiêu", "3 / 15")

    # ==================== SLIDE 4 (SECTION DIVIDER) ====================
    s4 = prs.slides.add_slide(blank_layout)
    bg4 = s4.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, Inches(13.333), Inches(7.5))
    bg4.fill.solid()
    bg4.fill.fore_color.rgb = c_dark_bg
    bg4.line.fill.background()
    add_header(s4, "02 · KIẾN TRÚC & LUỒNG XỬ LÝ", "SYSTEM ARCHITECTURE", dark=True)
    
    tb4 = s4.shapes.add_textbox(Inches(1.2), Inches(2.0), Inches(11.0), Inches(4.0))
    tf4 = tb4.text_frame
    tf4.word_wrap = True
    p = tf4.paragraphs[0]
    p.text = "02"
    p.font.size = Pt(80)
    p.font.bold = True
    p.font.color.rgb = c_ice_blue
    
    p = tf4.add_paragraph()
    p.text = "Kiến Trúc & Luồng Dữ Liệu End-to-End"
    p.font.size = Pt(32)
    p.font.bold = True
    p.font.color.rgb = c_white
    
    p = tf4.add_paragraph()
    p.text = "Từ thu thập tự động 4 luồng nguồn, chuẩn hóa đa ngôn ngữ, lọc cụm sự kiện đến kiểm chứng claim có neo bằng chứng và xuất bản file định kỳ."
    p.font.size = Pt(14)
    p.font.color.rgb = RGBColor(148, 163, 184)
    add_footer(s4, "02 · Luồng MVP End-to-End", "4 / 15", dark=True)

    # ==================== SLIDE 5 ====================
    s5 = prs.slides.add_slide(blank_layout)
    add_header(s5, "02 · KIẾN TRÚC & LUỒNG XỬ LÝ", "PIPELINE 6 BƯỚC KHÉP KÍN")
    add_titles(s5, "6 bước khép kín từ nguồn tin thô đến hộp thư Khối Kinh doanh",
               "Thiết kế tách rời module (Adapter → Store → Curate → Model → Rank → Delivery), vận hành hoàn toàn tự động theo lịch tuần.")
    
    steps = [
        ("Bước 1", "Thu Thập (Ingest)", "Lấy 4 luồng nguồn theo lịch. Kiểm tra quyền, robots.txt, lưu snapshot & checkpoint."),
        ("Bước 2", "Chuẩn Hóa (Normalize)", "Trích xuất text, URL canonical, ngày đăng. Gán ContentItem & Revision hash."),
        ("Bước 3", "Lọc & Gộp (Curate)", "Khử trùng URL/DOI, bỏ rác/seeding. Gộp EventCluster & phát hiện update bài cũ."),
        ("Bước 4", "Soạn Tin (Draft)", "LLM tóm tắt 2-3 câu tiếng Việt súc tích. Tách atomic claims kèm locator nguồn gốc."),
        ("Bước 5", "Kiểm Chứng & Rank", "Đối soát claim với nguồn. Chấm điểm xếp hạng R2 (Ích lợi + Bằng chứng - Phạt)."),
        ("Bước 6", "Xuất Bản & Gửi", "Đóng băng manifest, xuất Excel 2 sheet & email Top 5. Gửi qua Transactional Outbox.")
    ]
    for i, (s_num, s_name, s_desc) in enumerate(steps):
        x = Inches(0.8 + i * 1.98)
        sb = s5.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, x, Inches(2.4), Inches(1.85), Inches(3.8))
        sb.fill.solid()
        sb.fill.fore_color.rgb = RGBColor(240, 247, 255) if i == 5 else c_card_bg
        sb.line.color.rgb = c_cobalt if i == 5 else c_card_border
        tf = sb.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.text = s_num
        p.font.size = Pt(10)
        p.font.bold = True
        p.font.color.rgb = c_cobalt
        p = tf.add_paragraph()
        p.text = s_name
        p.font.size = Pt(11.5)
        p.font.bold = True
        p.font.color.rgb = c_text_dark
        p = tf.add_paragraph()
        p.text = s_desc
        p.font.size = Pt(9.5)
        p.font.color.rgb = c_text_muted
        
    add_punchline(s5, "Mỗi kỳ báo cáo có mốc khóa (cutoff) cố định và manifest đóng băng, bảo đảm 100% khả năng truy vết và tái hiện kết quả.")
    add_footer(s5, "02 · Luồng MVP End-to-End", "5 / 15")

    # ==================== SLIDE 6 ====================
    s6 = prs.slides.add_slide(blank_layout)
    add_header(s6, "02 · BƯỚC 1: THU THẬP NGUỒN", "INGEST ENGINE")
    add_titles(s6, "Thu thập đa luồng có kiểm soát quyền truy cập và chính sách lưu trữ",
               "Mỗi nguồn có source_id, chính sách bản quyền (policy version) và cơ chế đọc bù (lookback) tránh mất tin.")
    
    channels = [
        ("Luồng 1: Newsletter & Email", "Hộp thư dự án đặt trong BC53_NEWSLETTER_ADDRESS đọc bản tin đã đăng ký: Femtech Insider, Substack, công bố Saint Bella qua HKEX.\n\n• Cơ chế: Đọc lúc 08:00 mỗi ngày, quét lại 14 ngày để bắt thư đến trễ.", c_cobalt),
        ("Luồng 2: Web Crawl Định Kỳ", "Theo dõi trang dịch vụ & giá: Casa de Mother, Care With Love, Vinmec Vinnest, Singjoy (Singapore), Sunway (Malaysia).\n\n• Cơ chế: Kiểm tra robots.txt, bám sát thay đổi tiêu đề/giá, không crawl ồ ạt.", c_teal),
        ("Luồng 3: Search Engine & Nghiên Cứu", "Tìm kiếm bài viết y khoa & thị trường qua Europe PMC REST API, PubMed, Naver Hub và Brave Search API.\n\n• Cơ chế: Bộ từ khóa có phiên bản (VI, EN, ZH, KO, JA); snippet là chỉ mục mở bài gốc.", c_gold),
        ("Luồng 4: Mạng Xã Hội & Cộng Đồng", "Khảo sát luồng thảo luận trên Naver Cafe, Xiaohongshu, Mamari QA, YouTube commentThreads qua kênh được cấp quyền.\n\n• Cơ chế: Chỉ lấy văn bản bình luận, loại bỏ định danh cá nhân (PII), bảo vệ quyền riêng tư.", c_amber)
    ]
    for i, (title, desc, col) in enumerate(channels):
        row = i // 2
        col_idx = i % 2
        x = Inches(0.8 + col_idx * 6.0)
        y = Inches(2.4 + row * 2.0)
        card = s6.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, x, y, Inches(5.7), Inches(1.85))
        card.fill.solid()
        card.fill.fore_color.rgb = c_card_bg
        card.line.color.rgb = c_card_border
        tf = card.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.text = title
        p.font.size = Pt(12.5)
        p.font.bold = True
        p.font.color.rgb = col
        p = tf.add_paragraph()
        p.text = desc
        p.font.size = Pt(10)
        p.font.color.rgb = c_text_dark
        
    add_punchline(s6, "Tuân thủ nghiêm ngặt robots.txt và DPO/VinSOC: Chỉ lấy dữ liệu công khai được phép, không vượt rào bảo mật hay lưu dữ liệu cá nhân.")
    add_footer(s6, "02 · Luồng MVP End-to-End", "6 / 15")

    # ==================== SLIDE 7 ====================
    s7 = prs.slides.add_slide(blank_layout)
    add_header(s7, "02 · BƯỚC 2 & 3: CHUẨN HÓA DỮ LIỆU", "DEDUPLICATION & CLUSTERING")
    add_titles(s7, "Khử trùng 3 cấp độ: Bỏ tin rác, gộp sự kiện và theo dõi bài cũ",
               "Phân biệt rõ ràng giữa bài đăng lại (repost), nguồn độc lập xác nhận và thảo luận cộng đồng mới phát sinh.")
    
    dedup_cards = [
        ("Cấp 1: Trùng Lặp Xác Định", ["Khử trùng tự động bằng quy tắc mã hóa tuyệt đối trước khi gọi AI.", "Làm sạch URL (xóa tracking UTM, fbclid...).", "So khớp mã DOI nghiên cứu khoa học.", "So khớp mã băm nội dung SHA-256."], c_cobalt),
        ("Cấp 2: Gộp Cụm Sự Kiện (Cluster)", ["Nhiều đơn vị báo chí cùng đưa tin về 1 thông cáo báo chí hoặc lễ khai trương chuỗi ở cữ.", "Nhận diện theo thực thể, thời gian và địa điểm.", "Gộp thành 1 EventCluster thống nhất.", "Bảo toàn đủ danh sách link gốc đối chứng."], c_blue),
        ("Cấp 3: Bài Cũ Có Thảo Luận Mới", ["Bài viết đăng 1 tháng trước nhưng tuần này xuất hiện bình luận mới hỏi về giá hoặc phàn nàn.", "Xác lập mốc phát sinh riêng cho bình luận.", "Tạo EventUpdate mới gắn với ID bài cha.", "Tránh bỏ sót tín hiệu nhu cầu quan trọng."], c_amber)
    ]
    for i, (title, bullets, col) in enumerate(dedup_cards):
        x = Inches(0.8 + i * 4.0)
        card = s7.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, x, Inches(2.4), Inches(3.7), Inches(3.8))
        card.fill.solid()
        card.fill.fore_color.rgb = c_card_bg
        card.line.color.rgb = c_card_border
        tf = card.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.text = title
        p.font.size = Pt(13)
        p.font.bold = True
        p.font.color.rgb = col
        for b in bullets:
            p_b = tf.add_paragraph()
            p_b.text = "• " + b
            p_b.font.size = Pt(10.5)
            p_b.font.color.rgb = c_text_dark
            
    add_punchline(s7, "Loại bỏ hoàn toàn hiện tượng 1 sự kiện xuất hiện nhiều lần làm loãng báo cáo, nhưng không bỏ sót cập nhật giá trị.")
    add_footer(s7, "02 · Luồng MVP End-to-End", "7 / 15")

    # ==================== SLIDE 8 ====================
    s8 = prs.slides.add_slide(blank_layout)
    add_header(s8, "02 · BƯỚC 4 & 5: AI & KIỂM CHỨNG", "EVIDENCE-BASED AI")
    add_titles(s8, "Tóm tắt tiếng Việt có neo bằng chứng: Không ảo giác, không phóng đại",
               "Tách biệt khâu sinh nội dung (LLM) và khâu phán đoán kiểm chứng (Verifier), bảo đảm tính khách quan và chính xác tuyệt đối.")
    
    # Left Card
    c1 = s8.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.8), Inches(2.4), Inches(6.8), Inches(3.8))
    c1.fill.solid()
    c1.fill.fore_color.rgb = c_card_bg
    c1.line.color.rgb = c_card_border
    tf1 = c1.text_frame
    tf1.word_wrap = True
    p = tf1.paragraphs[0]
    p.text = "Cấu Trúc Một Mục Tin Soạn Thảo (ReportItemDraft)"
    p.font.size = Pt(13.5)
    p.font.bold = True
    p.font.color.rgb = c_teal
    
    p = tf1.add_paragraph()
    p.text = "[Dịch vụ mới] Casa de Mother ra mắt gói ở cữ chuẩn y khoa tại TP.HCM"
    p.font.bold = True
    p.font.size = Pt(11.5)
    p.font.color.rgb = c_text_dark
    p = tf1.add_paragraph()
    p.text = "Nhà cung cấp giới thiệu gói lưu trú 14 và 28 ngày với chi phí từ 120 triệu đồng, tích hợp bác sĩ sản nhi thăm khám hằng ngày. Ba bình luận mới phản ánh mức giá cao hơn 20% so với mặt bằng chung."
    p.font.size = Pt(10.5)
    p.font.color.rgb = c_text_dark
    p = tf1.add_paragraph()
    p.text = "Bằng chứng (Claims): Claim 1: Gói 14-28 ngày (Locator: §2) • Claim 2: Giá từ 120tr (Locator: §4) • Claim 3: Phản hồi giá cao (Locator: Comment #3, #7)."
    p.font.size = Pt(10)
    p.font.color.rgb = c_text_muted

    # Right Card
    c2 = s8.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(7.8), Inches(2.4), Inches(4.7), Inches(3.8))
    c2.fill.solid()
    c2.fill.fore_color.rgb = c_card_bg
    c2.line.color.rgb = c_card_border
    tf2 = c2.text_frame
    tf2.word_wrap = True
    p = tf2.paragraphs[0]
    p.text = "Bộ Quy Tắc Kiểm Chứng (Verifier Rules)"
    p.font.size = Pt(13.5)
    p.font.bold = True
    p.font.color.rgb = c_red
    
    rules = [
        "Neo đoạn văn bản: Mọi con số, giá tiền, tính năng bắt buộc trỏ vào đoạn trích nguồn gốc.",
        "Không tư vấn y khoa: Không trình bày kiêng cữ dân gian như khuyến cáo khoa học.",
        "Xử lý mâu thuẫn: Nếu 2 nguồn đưa số liệu khác nhau, ghi nhận cả hai và gắn cờ Cần kiểm tra.",
        "Khuyết thiếu dữ liệu: Ghi rõ [Chưa có thông tin] thay vì tự phỏng đoán."
    ]
    for r in rules:
        p = tf2.add_paragraph()
        p.text = "• " + r
        p.font.size = Pt(10.5)
        p.font.color.rgb = c_text_dark
        
    add_punchline(s8, "Đầu ra của AI luôn đi kèm bằng chứng có thể nhấp vào kiểm tra ngay, bảo đảm tính trung thực cho các quyết định kinh doanh.")
    add_footer(s8, "02 · Luồng MVP End-to-End", "8 / 15")

    # ==================== SLIDE 9 (NEW: HOW JEV IS USED) ====================
    s9 = prs.slides.add_slide(blank_layout)
    add_header(s9, "03 · CÔNG NGHỆ JEV SYSTEM ONE", "TYPE-SAFE PROBABILITIES")
    add_titles(s9, "Cách dự án dùng Jev: Phối hợp Noul (nhị phân độc lập) & Choice (phân loại)",
               "Sử dụng API POST /v1/systemone với mô hình jev-1.14.0 để đưa ra phán đoán có kiểu và đo lường xác suất toán học.")
    
    # Left Card: Noul
    c1 = s9.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.8), Inches(2.4), Inches(5.7), Inches(3.8))
    c1.fill.solid()
    c1.fill.fore_color.rgb = RGBColor(240, 247, 255)
    c1.line.color.rgb = c_cobalt
    tf1 = c1.text_frame
    tf1.word_wrap = True
    p = tf1.paragraphs[0]
    p.text = "1. Câu hỏi 'Noul': Đa Nhãn Độc Lập cho 2 Phạm Vi"
    p.font.size = Pt(13.5)
    p.font.bold = True
    p.font.color.rgb = c_blue
    
    p = tf1.add_paragraph()
    p.text = "Vì 1 tin có thể VỪA thuộc Ở cữ VỪA thuộc Chăm sóc sau sinh, dự án dùng 2 câu hỏi Noul nhị phân riêng biệt:"
    p.font.size = Pt(10.5)
    p.font.color.rgb = c_text_dark
    
    p = tf1.add_paragraph()
    p.text = "confinement: {type: 'noul', instructions: 'Thuộc ở cữ?'}\npostpartum_care: {type: 'noul', instructions: 'Thuộc chăm sóc sau sinh?'}"
    p.font.size = Pt(10)
    p.font.bold = True
    p.font.color.rgb = RGBColor(15, 23, 42)
    
    p = tf1.add_paragraph()
    p.text = "• Ngưỡng P >= 0.65: Xác nhận gắn nhãn phạm vi.\n• Vùng không chắc (Uncertain): Nếu 0.35 < P < 0.65, Jev bắn lỗi Uncertain để chuyển fallback sang LLM hoặc người duyệt."
    p.font.size = Pt(10)
    p.font.color.rgb = c_text_muted

    # Right Card: Choice
    c2 = s9.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(6.8), Inches(2.4), Inches(5.7), Inches(3.8))
    c2.fill.solid()
    c2.fill.fore_color.rgb = RGBColor(253, 251, 247)
    c2.line.color.rgb = RGBColor(253, 230, 138)
    tf2 = c2.text_frame
    tf2.word_wrap = True
    p = tf2.paragraphs[0]
    p.text = "2. Câu hỏi 'Choice': Phân Bổ Chiều & Kiểm Chứng"
    p.font.size = Pt(13.5)
    p.font.bold = True
    p.font.color.rgb = c_gold
    
    p = tf2.add_paragraph()
    p.text = "Dùng Choice khi các phương án có tính loại trừ lẫn nhau và tổng xác suất sum(P_i) ~ 1.0:"
    p.font.size = Pt(10.5)
    p.font.color.rgb = c_text_dark
    
    p = tf2.add_paragraph()
    p.text = "A. Gắn 1 Chiều thông tin BRD duy nhất:\nOptions: services | demand | products | market | none\nYêu cầu P >= max(0.75, threshold)."
    p.font.size = Pt(10)
    p.font.color.rgb = c_text_dark
    
    p = tf2.add_paragraph()
    p.text = "B. Kiểm chứng Claim từng trường (Verify):\nCriteria: supported | contradicted | insufficient\nYêu cầu P >= max(0.85, threshold). Bất kỳ trường nào bị contradicted sẽ gắn cờ kiểm tra ngay."
    p.font.size = Pt(10)
    p.font.color.rgb = c_text_dark
    
    add_punchline(s9, "Noul giải quyết bài toán đa nhãn độc lập (1 tin có cả 2 nhãn), trong khi Choice bảo đảm tính chặt chẽ khi phân bổ chiều và đối soát claim.")
    add_footer(s9, "03 · Thực nghiệm & Đánh giá", "9 / 15")

    # ==================== SLIDE 10 (NEW: WITHOUT JEV / BASELINE) ====================
    s10 = prs.slides.add_slide(blank_layout)
    add_header(s10, "03 · KIẾN TRÚC KHÔNG DÙNG JEV", "BASELINE & RESILIENCE")
    add_titles(s10, "Khi không dùng Jev: Chiến lược GPT-6 Luna Baseline & Fallback an toàn",
               "Cấu hình mặc định (Baseline) bảo đảm hệ thống vận hành trơn tru 100% kể cả khi không có kết nối Jev hoặc API gặp sự cố.")
    
    non_jev_cards = [
        ("1. GPT-6 Luna Structured Output", ["Trong cấu hình Baseline, GPT-6 Luna đảm nhiệm khâu lọc & gắn chiều.", "Ép schema JSON chặt chẽ: trả về scopes, dimension, reason, disposition.", "Đọc trực tiếp metadata & đoạn trích văn bản đa ngôn ngữ (VI, EN, ZH, KO, JA)."], c_teal),
        ("2. Luna Luôn Đảm Nhiệm Soạn Thảo", ["Dù có bật Jev hay không, Jev chỉ làm nhiệm vụ phán đoán có kiểu.", "GPT-6 Luna LUÔN là động cơ sinh nội dung.", "Soạn tiêu đề & tóm tắt 2-3 câu tiếng Việt.", "Trích xuất nguyên văn câu trích chứng cứ (evidence_quote) và đối chiếu logic."], c_blue),
        ("3. Cơ Chế Fallback Liền Mạch", ["Khi chạy profile Jev mà gặp lỗi mạng, rate-limit 429, hoặc rơi vào vùng Uncertain.", "Pipeline tự động bắt lỗi và chuyển hướng sang Luna mà không ngắt quy trình.", "Ghi nhận rõ ràng fallback_reason trong manifest và log truy vết."], c_red)
    ]
    for i, (title, bullets, col) in enumerate(non_jev_cards):
        x = Inches(0.8 + i * 4.0)
        card = s10.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, x, Inches(2.4), Inches(3.7), Inches(3.8))
        card.fill.solid()
        card.fill.fore_color.rgb = c_card_bg
        card.line.color.rgb = c_card_border
        tf = card.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.text = title
        p.font.size = Pt(12.5)
        p.font.bold = True
        p.font.color.rgb = col
        for b in bullets:
            p_b = tf.add_paragraph()
            p_b.text = "• " + b
            p_b.font.size = Pt(10)
            p_b.font.color.rgb = c_text_dark
            
    add_punchline(s10, "Kiến trúc tách rời độc lập: Hệ thống không bị khóa vào nhà cung cấp; Baseline GPT-6 Luna luôn sẵn sàng vận hành ổn định.")
    add_footer(s10, "03 · Thực nghiệm & Đánh giá", "10 / 15")

    # ==================== SLIDE 11 ====================
    s11 = prs.slides.add_slide(blank_layout)
    add_header(s11, "03 · THỰC NGHIỆM ĐỐI CHỨNG", "BENCHMARK MATRIX A/B/C/D")
    add_titles(s11, "Thiết kế ma trận đối chứng A/B/C/D để tối ưu chi phí và độ chính xác",
               "Đánh giá định lượng vai trò của TypeSafe Jev (System One) trong phân loại và kiểm chứng claim so với baseline LLM.")
    
    # Left: Table
    c1 = s11.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.8), Inches(2.4), Inches(6.8), Inches(3.8))
    c1.fill.solid()
    c1.fill.fore_color.rgb = c_card_bg
    c1.line.color.rgb = c_card_border
    tf1 = c1.text_frame
    tf1.word_wrap = True
    p = tf1.paragraphs[0]
    p.text = "Ma Trận Thử Nghiệm Ghép Cặp (A/B/C/D)"
    p.font.size = Pt(13.5)
    p.font.bold = True
    p.font.color.rgb = c_text_dark
    
    rows = [
        ("A (Baseline)", "LLM Structured Output", "LLM theo Rubric", "GPT-6 Luna"),
        ("B (Jev-Classify)", "Jev System One", "LLM theo Rubric", "GPT-6 Luna"),
        ("C (Jev-Verify)", "LLM Structured Output", "Jev System One", "GPT-6 Luna"),
        ("D (Full Jev)", "Jev System One", "Jev System One", "GPT-6 Luna")
    ]
    for r in rows:
        p = tf1.add_paragraph()
        p.text = f"• {r[0]}: Lọc={r[1]} | Verify={r[2]} | Soạn={r[3]}"
        p.font.size = Pt(9.5)
        p.font.color.rgb = c_text_dark
    p = tf1.add_paragraph()
    p.text = "* Chạy trên cùng 1 snapshot đầu vào và cùng 1 bộ rubric nghiệp vụ đã đóng băng."
    p.font.size = Pt(9)
    p.font.italic = True
    p.font.color.rgb = c_text_muted

    # Right: Criteria
    c2 = s11.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(7.8), Inches(2.4), Inches(4.7), Inches(3.8))
    c2.fill.solid()
    c2.fill.fore_color.rgb = RGBColor(240, 247, 255)
    c2.line.color.rgb = c_cobalt
    tf2 = c2.text_frame
    tf2.word_wrap = True
    p = tf2.paragraphs[0]
    p.text = "4 Tiêu Chí Quyết Định Chọn Model"
    p.font.size = Pt(13.5)
    p.font.bold = True
    p.font.color.rgb = c_blue
    
    crit = [
        "Recall tin liên quan: Mức suy giảm không vượt quá 2% so với baseline A.",
        "Chặn claim sai lệch: Tỷ lệ lọt claim sai hoặc phóng đại gần như bằng 0.",
        "Giảm công duyệt (QC Time): Giảm ít nhất 15% thời gian rà soát thủ công.",
        "Tối ưu chi phí token: Chi phí/tin đạt chuẩn thấp hơn hoặc tương đương baseline."
    ]
    for cr in crit:
        p = tf2.add_paragraph()
        p.text = "• " + cr
        p.font.size = Pt(10)
        p.font.color.rgb = c_text_dark
        
    add_punchline(s11, "Chỉ kích hoạt Jev ở khâu chứng minh được hiệu quả vượt trội; hệ thống luôn duy trì fallback tự động về Baseline LLM khi có sự cố.")
    add_footer(s11, "03 · Thực nghiệm & Đánh giá", "11 / 15")

    # ==================== SLIDE 12 ====================
    s12 = prs.slides.add_slide(blank_layout)
    add_header(s12, "03 · THUẬT TOÁN XẾP HẠNG", "RANKING FORMULA R2")
    add_titles(s12, "Chính sách xếp hạng R2: Chấm điểm tin theo giá trị kinh doanh thực tế",
               "Công thức kết hợp 4 trọng số: Ích lợi (U), Bằng chứng (E), Đa nguồn xác thực (L) và Phạt tin phản cảm/seeding (P).")
    
    # Formula box across top
    form_box = s12.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.8), Inches(2.35), Inches(11.7), Inches(0.85))
    form_box.fill.solid()
    form_box.fill.fore_color.rgb = RGBColor(238, 242, 255)
    form_box.line.color.rgb = c_cobalt
    tf_f = form_box.text_frame
    tf_f.word_wrap = True
    p = tf_f.paragraphs[0]
    p.text = "CÔNG THỨC:  Score(R2) = 45 × (U / 3) + 40 × (E / 3) + 15 × [min(max(L - 1, 0), 2) / 2] - 20 × P"
    p.font.size = Pt(13)
    p.font.bold = True
    p.font.color.rgb = c_blue
    p.alignment = PP_ALIGN.CENTER
    
    p2 = tf_f.add_paragraph()
    p2.text = "Gating: Loại tin U=0 hoặc E=0  |  Tie-break: score DESC, evidence_grade DESC, item_id ASC  |  Diversity: Giữ tối thiểu 1 tin mỗi scope trong Top 5"
    p2.font.size = Pt(9.5)
    p2.font.color.rgb = c_text_muted
    p2.alignment = PP_ALIGN.CENTER

    # 4 Cards below formula
    cards_r2 = [
        ("45% · ÍCH LỢI (U: 0-3)", c_gold, [
            "Tác động kinh doanh trực tiếp:",
            "• Điểm 3: Tiềm năng tạo doanh thu, đối thủ ra mắt gói mới, thay đổi chính sách/BH.",
            "• Điểm 2: Xu hướng nhu cầu người tiêu dùng, khảo sát thị trường có insight tốt.",
            "• Điểm 1: Tin tham khảo chung, ít tác động trực tiếp tới quyết định kinh doanh."
        ]),
        ("40% · BẰNG CHỨNG (E: 0-3)", c_blue, [
            "Tính xác thực & Dẫn chứng:",
            "• Điểm 3: Báo cáo tài chính, số liệu lâm sàng, phát biểu đại diện chính thức.",
            "• Điểm 2: Bài phân tích có nguồn tin rõ ràng, số liệu định tính đáng tin.",
            "• Điểm 1: Bài viết chung chung không trích dẫn, tổng hợp ý kiến cá nhân."
        ]),
        ("15% · ĐA NGUỒN (L: count)", c_teal, [
            "Xác thực chéo độc lập:",
            "• 1 nguồn độc lập = 0 điểm cộng (vẫn có thể đứng Top nếu U, E cao).",
            "• 2 nguồn độc lập = 7.5 điểm (xác thực chéo tin cậy).",
            "• ≥3 nguồn độc lập = 15 điểm tối đa. Tránh spam sao chép nội dung."
        ]),
        ("-20đ · PHẠT ĐIỂM (P: 0-1)", c_red, [
            "Trừ điểm rủi ro & Seeding:",
            "• P = 1 (-20đ): Mẹo kiêng cữ dân gian phản khoa học (nằm than, kiêng tắm...).",
            "• P = 1 (-20đ): Bài PR trá hình, quảng cáo dịch vụ lộ liễu không số liệu.",
            "• Tự động gắn cờ QC cần kiểm tra trước khi xuất bản."
        ])
    ]
    for i, (title, col, bullets) in enumerate(cards_r2):
        x = Inches(0.8 + i * 2.98)
        card = s12.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, x, Inches(3.35), Inches(2.8), Inches(2.85))
        card.fill.solid()
        card.fill.fore_color.rgb = c_card_bg
        card.line.color.rgb = col
        tf = card.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.text = title
        p.font.size = Pt(11)
        p.font.bold = True
        p.font.color.rgb = col
        for b in bullets:
            p = tf.add_paragraph()
            p.text = b
            p.font.size = Pt(9)
            p.font.color.rgb = c_text_dark
            
    add_punchline(s12, "Quy trình 4 bước: Gating (loại tin dưới chuẩn) → Gộp nguồn độc lập (L) → Chấm điểm R2 & Tie-break → Cân bằng đa dạng 2 phạm vi.")
    add_footer(s12, "03 · Thuật toán xếp hạng", "12 / 15")

    # ==================== SLIDE 13 ====================
    s13 = prs.slides.add_slide(blank_layout)
    add_header(s13, "03 · ĐẦU RA BÁO CÁO", "DELIVERABLES BRD 3.2")
    add_titles(s13, "Đầu ra kép phục vụ Khối Kinh doanh: Email tuần Top 5 và File Excel 2 sheet",
               "Xếp hạng theo giá trị nghiệp vụ (R2 Rubric: Ích lợi + Bằng chứng + Nguồn độc lập) thay vì chỉ nhìn vào ngày đăng.")
    
    # Left Card
    c1 = s13.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(0.8), Inches(2.4), Inches(5.7), Inches(3.8))
    c1.fill.solid()
    c1.fill.fore_color.rgb = c_card_bg
    c1.line.color.rgb = c_card_border
    tf1 = c1.text_frame
    tf1.word_wrap = True
    p = tf1.paragraphs[0]
    p.text = "Kênh 1: Email Xem Trước & Bản Tin Tuần"
    p.font.size = Pt(13.5)
    p.font.bold = True
    p.font.color.rgb = c_gold
    
    bullets_email = [
        "Gửi vào sáng thứ Hai hằng tuần cho danh sách người nhận Khối Kinh doanh.",
        "Top 5 tin nổi bật nhất: Chọn lọc theo điểm R2 cao nhất trong kỳ.",
        "Mỗi tin có: Tiêu đề thuần Việt, tóm tắt 2-3 câu, nhãn phạm vi & chiều, link gốc truy cập trực tiếp.",
        "Thống kê tổng số tin thu thập được trong tuần theo 2 phạm vi.",
        "Đính kèm trực tiếp file Excel chi tiết của kỳ."
    ]
    for b in bullets_email:
        p = tf1.add_paragraph()
        p.text = "• " + b
        p.font.size = Pt(10.5)
        p.font.color.rgb = c_text_dark

    # Right Card
    c2 = s13.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, Inches(6.8), Inches(2.4), Inches(5.7), Inches(3.8))
    c2.fill.solid()
    c2.fill.fore_color.rgb = RGBColor(240, 247, 255)
    c2.line.color.rgb = c_cobalt
    tf2 = c2.text_frame
    tf2.word_wrap = True
    p = tf2.paragraphs[0]
    p.text = "Kênh 2: File Excel Báo Cáo Chuẩn (2 Sheet)"
    p.font.size = Pt(13.5)
    p.font.bold = True
    p.font.color.rgb = c_blue
    
    p = tf2.add_paragraph()
    p.text = "Sheet 1: Danh sách tin chi tiết:"
    p.font.bold = True
    p.font.size = Pt(11)
    p.font.color.rgb = c_text_dark
    p = tf2.add_paragraph()
    p.text = "Xếp theo điểm từ cao xuống thấp. Tiêu đề, tóm tắt tiếng Việt, phạm vi, chiều, quốc gia, link gốc, ngày đăng, điểm xếp hạng, cờ kiểm tra kèm lý do."
    p.font.size = Pt(10)
    p.font.color.rgb = c_text_muted
    
    p = tf2.add_paragraph()
    p.text = "Sheet 2: Tổng hợp kỳ:"
    p.font.bold = True
    p.font.size = Pt(11)
    p.font.color.rgb = c_text_dark
    p = tf2.add_paragraph()
    p.text = "Thống kê số lượng tin theo 4 chiều, theo quốc gia, tỷ lệ tin bị loại, và tình trạng độ phủ của các nguồn dữ liệu trong kỳ."
    p.font.size = Pt(10)
    p.font.color.rgb = c_text_muted
    
    add_punchline(s13, "Người dùng chỉ mất 3 phút đọc email để nắm bắt xu hướng tuần, và mở Excel khi cần phân tích chuyên sâu cho các dự án kinh doanh.")
    add_footer(s13, "03 · Đầu ra báo cáo", "13 / 15")

    # ==================== SLIDE 14 ====================
    s14 = prs.slides.add_slide(blank_layout)
    add_header(s14, "04 · VẬN HÀNH & ĐỘ TIN CẬY", "RELIABILITY & RISK CONTROL")
    add_titles(s14, "Kiểm soát 5 rủi ro vận hành then chốt để đảm bảo tính ổn định",
               "Hệ thống có cơ chế tự phục hồi, cảnh báo sớm và phân biệt rành mạch giữa sự cố kỹ thuật và kỳ báo cáo không có tin mới.")
    
    risks = [
        ("1. Nguồn lỗi / Chặn mạng", "Một nguồn bị lỗi 429 hoặc đổi layout không làm hỏng pipeline.\n• Ghi trạng thái partial, kích hoạt lịch quét bù độc lập cho nguồn đó.", c_red),
        ("2. Tuần không có tin mới", "Không tự bịa tin khi không có diễn biến thực tế đạt chuẩn.\n• Gửi email thông báo tuần trống, gộp sang kỳ sau (đảm bảo >= 1 file/tháng).", c_gold),
        ("3. Tin mâu thuẫn số liệu", "Hai bài báo đưa thông tin trái ngược về giá phòng hoặc chính sách.\n• Trình bày cả 2 giá trị kèm link đối chứng, gắn cờ Cần kiểm tra.", c_amber),
        ("4. Chống gửi trùng email", "Tránh trường hợp worker khởi động lại gửi nhiều email cùng kỳ.\n• Khóa logic (Idempotency key) và Transactional Outbox trong DB.", c_teal)
    ]
    for i, (title, desc, col) in enumerate(risks):
        row = i // 2
        col_idx = i % 2
        x = Inches(0.8 + col_idx * 6.0)
        y = Inches(2.4 + row * 2.0)
        card = s14.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, x, y, Inches(5.7), Inches(1.85))
        card.fill.solid()
        card.fill.fore_color.rgb = c_card_bg
        card.line.color.rgb = c_card_border
        tf = card.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.text = title
        p.font.size = Pt(12.5)
        p.font.bold = True
        p.font.color.rgb = col
        p = tf.add_paragraph()
        p.text = desc
        p.font.size = Pt(10)
        p.font.color.rgb = c_text_dark
        
    add_punchline(s14, "Hệ thống được thiết kế để tự phục hồi và cảnh báo sớm, không bao giờ 'âm thầm' làm mất dữ liệu hoặc gửi sai thông tin.")
    add_footer(s14, "04 · Vận hành & Quản trị rủi ro", "14 / 15")

    # ==================== SLIDE 15 ====================
    s15 = prs.slides.add_slide(blank_layout)
    add_header(s15, "04 · LỘ TRÌNH TRIỂN KHAI", "ROADMAP M0 - M3")
    add_titles(s15, "Lộ trình 4 giai đoạn từ PoC đến Bàn giao vận hành cho Khối Kinh doanh",
               "Các mốc nghiệm thu rõ ràng, đo lường bằng số liệu thực tế trước khi chuyển giao chính thức cho người dùng.")
    
    milestones = [
        ("MỐC M0", "Chốt Tiêu Chí & Gold Data", "• BA/BO phê duyệt ranh giới 2 phạm vi và 4 chiều.\n• Xây dựng bộ test fixture đa ngôn ngữ (VI/EN/ZH/KO/JA).\n• Chốt danh mục nguồn bắt buộc.", "Đã hoàn thành", RGBColor(22, 163, 74)),
        ("MỐC M1", "Lát Cắt Local 2 Kỳ", "• Chạy pipeline thông suốt từ CLI với SQLite / PostgreSQL.\n• Kiểm thử khử trùng, phát hiện update bài cũ.\n• Xuất bản Excel 2 sheet & Email preview.", "Đang triển khai", c_cobalt),
        ("MỐC M2", "Nguồn Live & Benchmark", "• Bật nguồn live được cấp quyền (Gmail, Web, PubMed).\n• Đo ma trận đối chứng A/B/C/D hiệu năng Jev.\n• Chốt chính sách xếp hạng R2 theo phản hồi.", "Kế hoạch kế tiếp", c_gold),
        ("MỐC M3", "Pilot 3 Kỳ & Bàn Giao", "• Khởi chạy Web Dashboard nội bộ & Worker theo lịch.\n• Vận hành 3 kỳ thật có QC giám sát chất lượng.\n• Nghiệm thu toàn diện theo BRD FR-01 -> FR-07.", "Mục tiêu kết thúc", c_text_muted)
    ]
    for i, (m_tag, m_title, m_desc, m_stat, m_col) in enumerate(milestones):
        x = Inches(0.8 + i * 2.98)
        card = s15.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, x, Inches(2.4), Inches(2.8), Inches(3.8))
        card.fill.solid()
        card.fill.fore_color.rgb = RGBColor(240, 247, 255) if i == 1 else c_card_bg
        card.line.color.rgb = c_cobalt if i == 1 else c_card_border
        tf = card.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.text = m_tag
        p.font.size = Pt(10)
        p.font.bold = True
        p.font.color.rgb = m_col
        p = tf.add_paragraph()
        p.text = m_title
        p.font.size = Pt(11.5)
        p.font.bold = True
        p.font.color.rgb = c_text_dark
        p = tf.add_paragraph()
        p.text = m_desc
        p.font.size = Pt(9.5)
        p.font.color.rgb = c_text_muted
        p = tf.add_paragraph()
        p.text = f"Trạng thái: {m_stat}"
        p.font.size = Pt(9.5)
        p.font.bold = True
        p.font.color.rgb = m_col
        
    add_punchline(s15, "Sẵn sàng chạy thử nghiệm 2 kỳ local và kết nối các nguồn live đầu tiên ngay sau khi nhận phê duyệt từ Business Owner.")
    add_footer(s15, "04 · Lộ trình triển khai", "15 / 15")

    # Save presentation
    output_pptx = 'D:/MediNewsReport/BC53_MVP_Presentation.pptx'
    prs.save(output_pptx)
    print(f"Exported PowerPoint deck to: {output_pptx}")

if __name__ == '__main__':
    create_deck()
