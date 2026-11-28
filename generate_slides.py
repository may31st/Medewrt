import base64
import os

with open('D:/MediNewsReport/extracted_images/logo_clean_b64.txt', 'r') as f:
    logo_b64 = f.read().strip()

logo_data_url = f"data:image/png;base64,{logo_b64}"

html_content = f'''<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>BC53 · Luồng MVP End-to-End Theo Dõi Thị Trường Ở Cữ & Chăm Sóc Sau Sinh</title>
<style>
  :root {{
    --bg-canvas: #0F172A;
    --slide-bg: #FFFFFF;
    --slide-dark-bg: #0D0E11;
    --text-primary: #0F172A;
    --text-muted: #64748B;
    --text-subtle: #94A3B8;
    --card-bg: #F8FAFC;
    --card-border: #E2E8F0;
    --accent-blue: #1E3A8A;
    --accent-cobalt: #2563EB;
    --accent-slate: #475569;
    --accent-gold: #B45309;
    --accent-amber: #D97706;
    --accent-red: #DC2626;
    --accent-teal: #0891B2;
    --brand-teal: #00828A;
    --tag-bg: #111827;
  }}

  * {{
    box-sizing: border-box;
    margin: 0;
    padding: 0;
  }}

  body {{
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
    background-color: var(--bg-canvas);
    color: var(--text-primary);
    min-height: 100vh;
    display: flex;
    flex-direction: column;
    align-items: center;
    justify-content: center;
    overflow-x: hidden;
  }}

  /* Toolbar */
  .toolbar {{
    position: fixed;
    bottom: 20px;
    z-index: 100;
    background: rgba(15, 23, 42, 0.85);
    backdrop-filter: blur(12px);
    border: 1px solid rgba(255, 255, 255, 0.15);
    padding: 8px 18px;
    border-radius: 9999px;
    display: flex;
    align-items: center;
    gap: 14px;
    box-shadow: 0 10px 25px -5px rgba(0, 0, 0, 0.5);
  }}

  .toolbar button {{
    background: transparent;
    border: none;
    color: #F8FAFC;
    font-size: 14px;
    font-weight: 500;
    padding: 6px 12px;
    border-radius: 6px;
    cursor: pointer;
    transition: all 0.15s ease;
    display: flex;
    align-items: center;
    gap: 6px;
  }}

  .toolbar button:hover {{
    background: rgba(255, 255, 255, 0.15);
    color: #FFFFFF;
  }}

  .toolbar .counter {{
    color: #94A3B8;
    font-size: 13px;
    font-weight: 600;
    letter-spacing: 0.05em;
    min-width: 65px;
    text-align: center;
  }}

  /* Slide Viewport */
  .deck-container {{
    width: 100%;
    max-width: 1240px;
    padding: 20px;
    display: flex;
    justify-content: center;
    align-items: center;
  }}

  .slide {{
    width: 100%;
    aspect-ratio: 16 / 9;
    background: var(--slide-bg);
    border-radius: 14px;
    box-shadow: 0 25px 50px -12px rgba(0, 0, 0, 0.5);
    display: none;
    flex-direction: column;
    padding: 40px 52px 30px 52px;
    position: relative;
    overflow: hidden;
  }}

  .slide.active {{
    display: flex;
  }}

  .slide.dark-theme {{
    background: var(--slide-dark-bg);
    color: #FFFFFF;
  }}

  /* Top Bar */
  .slide-header {{
    display: flex;
    justify-content: space-between;
    align-items: center;
    margin-bottom: 24px;
    height: 38px;
  }}

  .header-left {{
    display: flex;
    align-items: center;
    gap: 12px;
  }}

  .header-logo {{
    height: 32px;
    width: auto;
    object-fit: contain;
  }}

  .breadcrumb {{
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--accent-gold);
    display: flex;
    align-items: center;
    gap: 8px;
  }}

  .dark-theme .breadcrumb {{
    color: #93C5FD;
  }}

  .header-badge {{
    background: var(--tag-bg);
    color: #FFFFFF;
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    padding: 6px 14px;
    border-radius: 9999px;
  }}

  .dark-theme .header-badge {{
    background: rgba(255, 255, 255, 0.12);
    color: #E2E8F0;
  }}

  /* Titles */
  .title-group {{
    margin-bottom: 20px;
  }}

  .slide-title {{
    font-size: 32px;
    font-weight: 800;
    letter-spacing: -0.025em;
    line-height: 1.25;
    color: var(--text-primary);
    margin-bottom: 8px;
  }}

  .dark-theme .slide-title {{
    color: #FFFFFF;
  }}

  .slide-subtitle {{
    font-size: 15px;
    color: var(--text-muted);
    line-height: 1.45;
  }}

  .dark-theme .slide-subtitle {{
    color: #94A3B8;
  }}

  /* Main Canvas Area */
  .slide-body {{
    flex: 1;
    display: flex;
    flex-direction: column;
    justify-content: flex-start;
    position: relative;
    min-height: 0;
  }}

  /* Cards & Layout Grid */
  .grid-2 {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 20px;
    height: 100%;
  }}

  .grid-3 {{
    display: grid;
    grid-template-columns: 1fr 1fr 1fr;
    gap: 16px;
    height: 100%;
  }}

  .grid-4 {{
    display: grid;
    grid-template-columns: 1fr 1fr;
    grid-template-rows: 1fr 1fr;
    gap: 16px;
    height: 100%;
  }}

  .grid-split-64 {{
    display: grid;
    grid-template-columns: 1.5fr 1fr;
    gap: 22px;
    height: 100%;
  }}

  .card {{
    background: var(--card-bg);
    border: 1px solid var(--card-border);
    border-radius: 12px;
    padding: 18px 22px;
    display: flex;
    flex-direction: column;
    justify-content: flex-start;
  }}

  .card.highlight {{
    border-color: var(--accent-cobalt);
    background: #F0F7FF;
  }}

  .card.warm {{
    background: #FDFBF7;
    border-color: #FDE68A;
  }}

  .card-header {{
    display: flex;
    align-items: center;
    gap: 10px;
    margin-bottom: 10px;
  }}

  .card-dot {{
    width: 9px;
    height: 9px;
    border-radius: 50%;
    background: var(--accent-cobalt);
    flex-shrink: 0;
  }}

  .card-dot.gold {{ background: var(--accent-amber); }}
  .card-dot.slate {{ background: var(--accent-slate); }}
  .card-dot.red {{ background: var(--accent-red); }}
  .card-dot.teal {{ background: var(--brand-teal); }}

  .card-title {{
    font-size: 16px;
    font-weight: 700;
    color: var(--text-primary);
  }}

  .card-desc {{
    font-size: 13.5px;
    color: var(--text-muted);
    line-height: 1.5;
  }}

  .card-list {{
    list-style: none;
    margin-top: 8px;
  }}

  .card-list li {{
    font-size: 13px;
    color: #334155;
    line-height: 1.6;
    position: relative;
    padding-left: 14px;
    margin-bottom: 4px;
  }}

  .card-list li::before {{
    content: "•";
    position: absolute;
    left: 0;
    color: var(--text-subtle);
  }}

  /* Pipeline Steps Horizontal */
  .pipeline-steps {{
    display: grid;
    grid-template-columns: repeat(6, 1fr);
    gap: 10px;
    margin-top: 10px;
    height: 100%;
  }}

  .step-box {{
    background: var(--card-bg);
    border: 1px solid var(--card-border);
    border-radius: 10px;
    padding: 14px 12px;
    display: flex;
    flex-direction: column;
    position: relative;
  }}

  .step-num {{
    font-size: 11px;
    font-weight: 800;
    color: var(--accent-cobalt);
    margin-bottom: 6px;
    text-transform: uppercase;
    letter-spacing: 0.05em;
  }}

  .step-name {{
    font-size: 13.5px;
    font-weight: 700;
    color: var(--text-primary);
    margin-bottom: 8px;
    line-height: 1.3;
  }}

  .step-details {{
    font-size: 11.5px;
    color: var(--text-muted);
    line-height: 1.45;
  }}

  /* Bottom Punchline Takeaway */
  .punchline {{
    margin-top: 18px;
    padding-top: 10px;
    font-size: 14px;
    font-weight: 700;
    color: var(--accent-blue);
    line-height: 1.4;
  }}

  .dark-theme .punchline {{
    color: #60A5FA;
  }}

  /* Footer Zone */
  .slide-footer {{
    margin-top: 16px;
    padding-top: 12px;
    border-top: 1px solid var(--card-border);
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: 12px;
    color: var(--text-subtle);
  }}

  .dark-theme .slide-footer {{
    border-top-color: rgba(255, 255, 255, 0.1);
    color: #64748B;
  }}

  /* Metrics Pills */
  .metric-badge {{
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 12px;
    font-weight: 600;
    padding: 4px 10px;
    border-radius: 6px;
    background: #EEF2F6;
    color: #1E293B;
  }}

  /* Cover Specific */
  .cover-grid {{
    display: grid;
    grid-template-columns: 1.6fr 1fr;
    gap: 40px;
    align-items: center;
    height: 100%;
  }}

  .cover-logo-big {{
    max-height: 240px;
    width: auto;
    object-fit: contain;
    filter: drop-shadow(0 15px 30px rgba(0, 130, 138, 0.15));
  }}

  .cover-tag {{
    font-size: 13px;
    font-weight: 800;
    letter-spacing: 0.1em;
    color: var(--brand-teal);
    text-transform: uppercase;
    margin-bottom: 12px;
  }}

  .cover-title {{
    font-size: 40px;
    font-weight: 900;
    line-height: 1.15;
    letter-spacing: -0.03em;
    color: var(--text-primary);
    margin-bottom: 16px;
  }}

  .cover-desc {{
    font-size: 16px;
    color: var(--text-muted);
    line-height: 1.55;
    margin-bottom: 24px;
  }}

  .cover-meta {{
    display: flex;
    gap: 20px;
    font-size: 12.5px;
    color: #475569;
    border-top: 1px solid #E2E8F0;
    padding-top: 14px;
  }}

  /* Section Divider Specific */
  .section-huge-num {{
    font-size: 110px;
    font-weight: 900;
    line-height: 1;
    color: #38BDF8;
    margin-bottom: 16px;
    letter-spacing: -0.05em;
  }}

  .table-clean {{
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
  }}

  .table-clean th {{
    text-align: left;
    padding: 8px 12px;
    background: #F1F5F9;
    color: #475569;
    font-weight: 700;
    border-bottom: 2px solid #E2E8F0;
  }}

  .table-clean td {{
    padding: 10px 12px;
    border-bottom: 1px solid #E2E8F0;
    color: #1E293B;
  }}

  /* Code Box */
  .code-box {{
    background: #0F172A;
    color: #F8FAFC;
    border-radius: 8px;
    padding: 12px 14px;
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    font-size: 12px;
    line-height: 1.5;
    overflow-x: auto;
  }}

  /* Formula Callout Box */
  .formula-box {{
    background: #0F172A;
    color: #38BDF8;
    border-radius: 8px;
    padding: 12px 16px;
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    font-size: 14.5px;
    font-weight: 700;
    letter-spacing: 0.02em;
    margin-bottom: 12px;
    border-left: 4px solid #38BDF8;
  }}

  /* Print Styles */
  @media print {{
    body {{
      background: white !important;
      padding: 0 !important;
    }}
    .toolbar {{
      display: none !important;
    }}
    .deck-container {{
      max-width: 100% !important;
      padding: 0 !important;
      display: block !important;
    }}
    .slide {{
      display: flex !important;
      page-break-after: always !important;
      width: 100vw !important;
      height: 56.25vw !important;
      box-shadow: none !important;
      border-radius: 0 !important;
    }}
  }}
</style>
</head>
<body>

<div class="deck-container">

  <!-- ==================== SLIDE 1 ==================== -->
  <div class="slide active" id="slide-1">
    <div class="slide-header">
      <div class="header-left">
        <img src="{logo_data_url}" class="header-logo" alt="Logo">
        <span class="breadcrumb">VMEC · AI-RPT-BC02</span>
      </div>
      <div class="header-badge">MVP END-TO-END FLOW · v1.1</div>
    </div>
    <div class="slide-body">
      <div class="cover-grid">
        <div>
          <div class="cover-tag">Khối Kinh Doanh · Pilot Q4/2026</div>
          <div class="cover-title">BC53: Hệ thống tự động theo dõi thị trường ở cữ & chăm sóc sau sinh</div>
          <div class="cover-desc">
            Tự động thu thập đa kênh, khử trùng đa ngôn ngữ, tóm tắt có neo bằng chứng và phân phối báo cáo định kỳ cho Khối Kinh doanh.
          </div>
          <div style="display: flex; gap: 12px; margin-bottom: 24px;">
            <div class="metric-badge" style="background: #EFF6FF; color: #1D4ED8; font-weight: 700;">2 Phạm vi độc lập</div>
            <div class="metric-badge" style="background: #FEF3C7; color: #B45309; font-weight: 700;">4 Chiều thông tin BRD</div>
            <div class="metric-badge" style="background: #F0FDF4; color: #15803D; font-weight: 700;">100% Có link & ngày đăng</div>
          </div>
          <div class="cover-meta">
            <div><strong>Tác giả:</strong> Team Data & AI (VSF)</div>
            <div><strong>Business Owner:</strong> Vũ Công Xuân Minh</div>
            <div><strong>BA:</strong> Thái Thiện Hưng; Nguyễn Trọng Thiên Khôi</div>
          </div>
        </div>
        <div style="display: flex; justify-content: center; align-items: center;">
          <img src="{logo_data_url}" class="cover-logo-big" alt="MediNews Logo">
        </div>
      </div>
    </div>
    <div class="slide-footer">
      <div>BC53 · Báo cáo cập nhật xu hướng thị trường</div>
      <div>1 / 15</div>
    </div>
  </div>

  <!-- ==================== SLIDE 2 ==================== -->
  <div class="slide" id="slide-2">
    <div class="slide-header">
      <div class="header-left">
        <img src="{logo_data_url}" class="header-logo" alt="Logo">
        <span class="breadcrumb">01 · BỐI CẢNH & BÀI TOÁN</span>
      </div>
      <div class="header-badge">VẤN ĐỀ VẬN HÀNH</div>
    </div>
    <div class="title-group">
      <div class="slide-title">Thông tin thị trường rải rác 4 ngôn ngữ, lẫn tin rác và không định kỳ</div>
      <div class="slide-subtitle">Khối Kinh doanh cần cập nhật liên tục nhưng quy trình thủ công hiện tại tốn nguồn lực và dễ bỏ sót xu hướng quốc tế.</div>
    </div>
    <div class="slide-body">
      <div class="grid-3">
        <div class="card">
          <div class="card-header">
            <span class="card-dot"></span>
            <div class="card-title">Đa nền tảng & Đa ngôn ngữ</div>
          </div>
          <div class="card-desc">
            Dữ liệu ở cữ và phục hồi sau sinh nằm rải rác trên website, báo cáo nghiên cứu, cẩm nang bệnh viện và mạng xã hội.
          </div>
          <ul class="card-list">
            <li>Nguồn tin chủ đạo ở Trung Quốc, Hàn Quốc, Nhật Bản, Singapore.</li>
            <li>Rào cản ngôn ngữ khiến việc tìm kiếm thủ công mất nhiều thời gian và dễ thiếu sót.</li>
          </ul>
        </div>
        <div class="card">
          <div class="card-header">
            <span class="card-dot red"></span>
            <div class="card-title">Nhiều nguồn kém tin cậy</div>
          </div>
          <div class="card-desc">
            Không gian mạng tràn ngập các bài viết quảng cáo trá hình (seeding) và kiêng cữ dân gian chưa được y khoa kiểm chứng.
          </div>
          <ul class="card-list">
            <li>Dễ gây hiểu nhầm về nhu cầu thực tế nếu không sàng lọc.</li>
            <li>Rủi ro sử dụng sai thông tin cho định hướng sản phẩm và dịch vụ.</li>
          </ul>
        </div>
        <div class="card">
          <div class="card-header">
            <span class="card-dot gold"></span>
            <div class="card-title">Chưa có quy trình định kỳ</div>
          </div>
          <div class="card-desc">
            Hoàn toàn phụ thuộc vào việc cá nhân tự tìm khi có nhu cầu phát sinh, thông tin không có tính hệ thống.
          </div>
          <ul class="card-list">
            <li>Không có mốc chốt dữ liệu (cutoff) cố định hằng tuần.</li>
            <li>Không lưu trữ được lịch sử biến động giá và mô hình dịch vụ theo thời gian.</li>
          </ul>
        </div>
      </div>
      <div class="punchline">
        Không có công cụ tự động hóa, đội ngũ kinh doanh mất hàng giờ mỗi tuần nhưng vẫn bỏ sót biến động giá và mô hình mới từ các thị trường dẫn đầu.
      </div>
    </div>
    <div class="slide-footer">
      <div>01 · Bối cảnh & Mục tiêu</div>
      <div>2 / 15</div>
    </div>
  </div>

  <!-- ==================== SLIDE 3 ==================== -->
  <div class="slide" id="slide-3">
    <div class="slide-header">
      <div class="header-left">
        <img src="{logo_data_url}" class="header-logo" alt="Logo">
        <span class="breadcrumb">01 · PHẠM VI THEO DÕI</span>
      </div>
      <div class="header-badge">CHUẨN HÓA DANH MỤC</div>
    </div>
    <div class="title-group">
      <div class="slide-title">Theo dõi trên 2 phạm vi độc lập và 4 chiều thông tin nghiệp vụ</div>
      <div class="slide-subtitle">Gắn nhãn đa chiều để lọc đúng tin giá trị, không nhầm lẫn giữa ở cữ lưu trú và sản phẩm tiêu dùng mẹ bé phổ thông.</div>
    </div>
    <div class="slide-body">
      <div class="grid-2">
        <div class="card highlight">
          <div class="card-header">
            <span class="card-dot"></span>
            <div class="card-title">Trục 1: Hai Phạm Vi Theo Dõi</div>
          </div>
          <div class="card-desc" style="margin-bottom: 8px;">Mỗi tin hợp lệ được phân định rõ vào một hoặc cả hai phạm vi:</div>
          <div style="background: #FFFFFF; border: 1px solid #BFDBFE; border-radius: 8px; padding: 10px; margin-bottom: 8px;">
            <div style="font-weight: 700; color: #1E3A8A; font-size: 13.5px;">1. Ở cữ (Postpartum Confinement)</div>
            <div style="font-size: 12px; color: #475569; margin-top: 3px;">Mô hình trung tâm ở cữ lưu trú, gói ở cữ tại nhà, tập tục và xu hướng văn hóa ở cữ trong nước & quốc tế.</div>
          </div>
          <div style="background: #FFFFFF; border: 1px solid #BFDBFE; border-radius: 8px; padding: 10px;">
            <div style="font-weight: 700; color: #1E3A8A; font-size: 13.5px;">2. Dịch vụ & Sản phẩm chăm sóc sau sinh</div>
            <div style="font-size: 12px; color: #475569; margin-top: 3px;">Phục hồi sàn chậu, tư vấn nuôi con bằng sữa mẹ, máy hút sữa thông minh, nền tảng app theo dõi sức khỏe mẹ sau sinh.</div>
          </div>
        </div>
        <div class="card">
          <div class="card-header">
            <span class="card-dot gold"></span>
            <div class="card-title">Trục 2: Bốn Chiều Thông Tin (BRD 3.3)</div>
          </div>
          <ul class="card-list" style="margin-top: 4px;">
            <li><strong>Dịch vụ mới:</strong> Ra mắt gói ở cữ, mô hình nghỉ dưỡng kết hợp y tế, dịch vụ chăm sóc tại nhà.</li>
            <li><strong>Nhu cầu khách hàng:</strong> Hành vi chi tiêu, phản hồi thực tế, băn khoăn về chi phí/chất lượng.</li>
            <li><strong>Sản phẩm & công nghệ:</strong> Thiết bị phục hồi, giải pháp công nghệ số hỗ trợ mẹ và bé.</li>
            <li><strong>Thị trường & chuyên môn:</strong> Báo cáo ngành, số liệu khảo sát, chính sách bảo hiểm và hỗ trợ sau sinh.</li>
          </ul>
          <div style="margin-top: 10px; padding: 8px 12px; background: #FFF1F2; border-left: 3px solid #E11D48; border-radius: 4px; font-size: 11.5px; color: #9F1239;">
            <strong>Ranh giới MVP:</strong> Chỉ xử lý văn bản (text), không OCR ảnh/video; Không đưa khuyến nghị chiến lược hay chẩn đoán y khoa.
          </div>
        </div>
      </div>
      <div class="punchline">
        Một cập nhật có thể thuộc cả 2 phạm vi nhưng chỉ xuất hiện 1 lần duy nhất trong báo cáo, loại bỏ hoàn toàn hiện tượng trùng lặp.
      </div>
    </div>
    <div class="slide-footer">
      <div>01 · Bối cảnh & Mục tiêu</div>
      <div>3 / 15</div>
    </div>
  </div>

  <!-- ==================== SLIDE 4 ==================== -->
  <div class="slide dark-theme" id="slide-4">
    <div class="slide-header">
      <div class="header-left">
        <img src="{logo_data_url}" class="header-logo" alt="Logo" style="filter: brightness(0) invert(1);">
        <span class="breadcrumb">02 · KIẾN TRÚC & LUỒNG XỬ LÝ</span>
      </div>
      <div class="header-badge">SYSTEM ARCHITECTURE</div>
    </div>
    <div class="slide-body" style="justify-content: center; align-items: flex-start; padding-left: 20px;">
      <div class="section-huge-num">02</div>
      <div class="slide-title" style="font-size: 42px; margin-bottom: 14px;">Kiến Trúc & Luồng Dữ Liệu End-to-End</div>
      <div class="slide-subtitle" style="font-size: 18px; max-width: 800px; color: #94A3B8;">
        Từ thu thập tự động 4 luồng nguồn, chuẩn hóa đa ngôn ngữ, lọc cụm sự kiện đến kiểm chứng claim có neo bằng chứng và xuất bản file định kỳ.
      </div>
    </div>
    <div class="slide-footer">
      <div>02 · Luồng MVP End-to-End</div>
      <div>4 / 15</div>
    </div>
  </div>

  <!-- ==================== SLIDE 5 ==================== -->
  <div class="slide" id="slide-5">
    <div class="slide-header">
      <div class="header-left">
        <img src="{logo_data_url}" class="header-logo" alt="Logo">
        <span class="breadcrumb">02 · KIẾN TRÚC & LUỒNG XỬ LÝ</span>
      </div>
      <div class="header-badge">PIPELINE 6 BƯỚC KHÉP KÍN</div>
    </div>
    <div class="title-group">
      <div class="slide-title">6 bước khép kín từ nguồn tin thô đến hộp thư Khối Kinh doanh</div>
      <div class="slide-subtitle">Thiết kế tách rời module (Adapter → Store → Curate → Model → Rank → Delivery), vận hành hoàn toàn tự động theo lịch tuần.</div>
    </div>
    <div class="slide-body">
      <div class="pipeline-steps">
        <div class="step-box">
          <div class="step-num">Bước 1</div>
          <div class="step-name">Thu Thập (Ingest)</div>
          <div class="step-details">
            Lấy dữ liệu từ 4 luồng theo lịch. Kiểm tra quyền, robots.txt, lưu snapshot thô và checkpoint stream.
          </div>
        </div>
        <div class="step-box">
          <div class="step-num">Bước 2</div>
          <div class="step-name">Chuẩn Hóa (Normalize)</div>
          <div class="step-details">
            Trích xuất text, URL canonical, ngày đăng, tác giả. Gán ContentItem & Revision hash để theo dõi phiên bản.
          </div>
        </div>
        <div class="step-box">
          <div class="step-num">Bước 3</div>
          <div class="step-name">Lọc & Gộp (Curate)</div>
          <div class="step-details">
            Khử trùng URL/DOI, loại bỏ rác/seeding. Gộp cụm sự kiện (Cluster) và phát hiện cập nhật mới trên bài cũ.
          </div>
        </div>
        <div class="step-box">
          <div class="step-num">Bước 4</div>
          <div class="step-name">Soạn Tin (Draft)</div>
          <div class="step-details">
            LLM đọc bài đa ngôn ngữ, tóm tắt 2-3 câu tiếng Việt súc tích. Tách claims nguyên tử kèm locator trỏ vào bài gốc.
          </div>
        </div>
        <div class="step-box">
          <div class="step-num">Bước 5</div>
          <div class="step-name">Kiểm Chứng & Rank</div>
          <div class="step-details">
            Đối soát claim với nguồn. Chấm điểm xếp hạng R2 (Ích lợi + Bằng chứng + Nguồn độc lập - Phạt quảng cáo).
          </div>
        </div>
        <div class="step-box" style="border-color: #93C5FD; background: #F0F7FF;">
          <div class="step-num" style="color: #1D4ED8;">Bước 6</div>
          <div class="step-name">Xuất Bản & Gửi</div>
          <div class="step-details">
            Đóng băng manifest, xuất Excel 2 sheet và tạo email Top 5. Gửi qua Transactional Outbox, chống gửi lặp.
          </div>
        </div>
      </div>
      <div class="punchline">
        Mỗi kỳ báo cáo có mốc khóa (cutoff) cố định và manifest đóng băng, bảo đảm 100% khả năng truy vết và tái hiện kết quả.
      </div>
    </div>
    <div class="slide-footer">
      <div>02 · Luồng MVP End-to-End</div>
      <div>5 / 15</div>
    </div>
  </div>

  <!-- ==================== SLIDE 6 ==================== -->
  <div class="slide" id="slide-6">
    <div class="slide-header">
      <div class="header-left">
        <img src="{logo_data_url}" class="header-logo" alt="Logo">
        <span class="breadcrumb">02 · BƯỚC 1: THU THẬP NGUỒN</span>
      </div>
      <div class="header-badge">INGEST ENGINE</div>
    </div>
    <div class="title-group">
      <div class="slide-title">Thu thập đa luồng có kiểm soát quyền truy cập và chính sách lưu trữ</div>
      <div class="slide-subtitle">Mỗi nguồn có `source_id`, chính sách bản quyền (policy version) và cơ chế đọc bù (lookback) tránh mất tin.</div>
    </div>
    <div class="slide-body">
      <div class="grid-4">
        <div class="card">
          <div class="card-header">
            <span class="card-dot"></span>
            <div class="card-title">Luồng 1: Newsletter & Email</div>
          </div>
          <div class="card-desc">
            Hộp thư dự án đặt trong <code>BC53_NEWSLETTER_ADDRESS</code> đọc các bản tin đã đăng ký: Femtech Insider, Substack, công bố Saint Bella qua HKEX.
          </div>
          <div style="font-size: 12px; color: #475569; margin-top: 6px;">
            • Cơ chế: Đọc định kỳ 08:00 mỗi ngày, quét lại 14 ngày để bắt thư đến trễ.
          </div>
        </div>
        <div class="card">
          <div class="card-header">
            <span class="card-dot teal"></span>
            <div class="card-title">Luồng 2: Web Crawl Định Kỳ</div>
          </div>
          <div class="card-desc">
            Theo dõi trang dịch vụ & giá: Casa de Mother, Care With Love, Vinmec Vinnest, Singjoy (Singapore), Sunway (Malaysia).
          </div>
          <div style="font-size: 12px; color: #475569; margin-top: 6px;">
            • Cơ chế: Kiểm tra <code>robots.txt</code>, bám sát thay đổi tiêu đề/giá, không crawl ồ ạt.
          </div>
        </div>
        <div class="card">
          <div class="card-header">
            <span class="card-dot gold"></span>
            <div class="card-title">Luồng 3: Search Engine & Nghiên Cứu</div>
          </div>
          <div class="card-desc">
            Tìm kiếm bài viết y khoa và thị trường qua Europe PMC REST API, PubMed, Naver Hub và Brave Search API.
          </div>
          <div style="font-size: 12px; color: #475569; margin-top: 6px;">
            • Cơ chế: Bộ từ khóa có phiên bản (VI, EN, ZH, KO, JA); snippet là chỉ mục mở bài gốc.
          </div>
        </div>
        <div class="card">
          <div class="card-header">
            <span class="card-dot slate"></span>
            <div class="card-title">Luồng 4: Mạng Xã Hội & Cộng Đồng</div>
          </div>
          <div class="card-desc">
            Khảo sát các luồng thảo luận trên Naver Cafe, Xiaohongshu, Mamari QA, YouTube commentThreads qua kênh được cấp quyền.
          </div>
          <div style="font-size: 12px; color: #475569; margin-top: 6px;">
            • Cơ chế: Chỉ lấy văn bản bình luận, loại bỏ định danh cá nhân (PII), bảo vệ quyền riêng tư.
          </div>
        </div>
      </div>
      <div class="punchline">
        Tuân thủ nghiêm ngặt robots.txt và quy định DPO/VinSOC: Chỉ lấy dữ liệu công khai được phép, không vượt rào bảo mật hay lưu dữ liệu cá nhân.
      </div>
    </div>
    <div class="slide-footer">
      <div>02 · Luồng MVP End-to-End</div>
      <div>6 / 15</div>
    </div>
  </div>

  <!-- ==================== SLIDE 7 ==================== -->
  <div class="slide" id="slide-7">
    <div class="slide-header">
      <div class="header-left">
        <img src="{logo_data_url}" class="header-logo" alt="Logo">
        <span class="breadcrumb">02 · BƯỚC 2 & 3: CHUẨN HÓA DỮ LIỆU</span>
      </div>
      <div class="header-badge">DEDUPLICATION & CLUSTERING</div>
    </div>
    <div class="title-group">
      <div class="slide-title">Khử trùng 3 cấp độ: Bỏ tin rác, gộp sự kiện và theo dõi bài cũ</div>
      <div class="slide-subtitle">Phân biệt rõ ràng giữa bài đăng lại (repost), nguồn độc lập xác nhận và thảo luận cộng đồng mới phát sinh.</div>
    </div>
    <div class="slide-body">
      <div class="grid-3">
        <div class="card">
          <div class="card-header">
            <span class="card-dot"></span>
            <div class="card-title">Cấp 1: Trùng Lặp Xác Định</div>
          </div>
          <div class="card-desc">
            Khử trùng tự động bằng quy tắc mã hóa tuyệt đối trước khi tiêu tốn chi phí gọi mô hình AI.
          </div>
          <ul class="card-list">
            <li>Làm sạch URL (xóa tracking UTM, fbclid...).</li>
            <li>Trùng DOI đối với nghiên cứu khoa học.</li>
            <li>So khớp mã băm nội dung <code>SHA-256</code>.</li>
            <li>Cùng 1 bài qua RSS và Search chỉ tạo 1 bản ghi duy nhất.</li>
          </ul>
        </div>
        <div class="card highlight">
          <div class="card-header">
            <span class="card-dot"></span>
            <div class="card-title">Cấp 2: Gộp Cụm Sự Kiện (Cluster)</div>
          </div>
          <div class="card-desc">
            Nhiều đơn vị báo chí cùng đưa tin về 1 thông cáo báo chí hoặc lễ khai trương chuỗi ở cữ.
          </div>
          <ul class="card-list">
            <li>Nhận diện theo thực thể, thời gian và địa điểm.</li>
            <li>Gộp thành 1 <code>EventCluster</code> thống nhất.</li>
            <li>Bảo toàn toàn bộ danh sách đường dẫn gốc làm bằng chứng đối chứng đa nguồn.</li>
          </ul>
        </div>
        <div class="card warm">
          <div class="card-header">
            <span class="card-dot gold"></span>
            <div class="card-title">Cấp 3: Bài Cũ Có Thảo Luận Mới</div>
          </div>
          <div class="card-desc">
            Bài viết đăng 1 tháng trước nhưng tuần này xuất hiện 5 bình luận mới hỏi về giá hoặc phàn nàn dịch vụ.
          </div>
          <ul class="card-list">
            <li>Xác lập mốc phát sinh riêng cho bình luận.</li>
            <li>Tạo một <code>EventUpdate</code> mới gắn với ID bài cha.</li>
            <li>Tránh bỏ sót các tín hiệu nhu cầu khách hàng quan trọng.</li>
          </ul>
        </div>
      </div>
      <div class="punchline">
        Loại bỏ hoàn toàn hiện tượng 1 sự kiện xuất hiện nhiều lần làm loãng báo cáo của người dùng, nhưng không bỏ sót cập nhật giá trị.
      </div>
    </div>
    <div class="slide-footer">
      <div>02 · Luồng MVP End-to-End</div>
      <div>7 / 15</div>
    </div>
  </div>

  <!-- ==================== SLIDE 8 ==================== -->
  <div class="slide" id="slide-8">
    <div class="slide-header">
      <div class="header-left">
        <img src="{logo_data_url}" class="header-logo" alt="Logo">
        <span class="breadcrumb">02 · BƯỚC 4 & 5: AI & KIỂM CHỨNG</span>
      </div>
      <div class="header-badge">EVIDENCE-BASED AI</div>
    </div>
    <div class="title-group">
      <div class="slide-title">Tóm tắt tiếng Việt có neo bằng chứng: Không ảo giác, không phóng đại</div>
      <div class="slide-subtitle">Tách biệt khâu sinh nội dung (LLM) và khâu phán đoán kiểm chứng (Verifier), bảo đảm tính khách quan và chính xác tuyệt đối.</div>
    </div>
    <div class="slide-body">
      <div class="grid-split-64">
        <div class="card">
          <div class="card-header">
            <span class="card-dot teal"></span>
            <div class="card-title">Cấu Trúc Một Mục Tin Soạn Thảo (ReportItemDraft)</div>
          </div>
          <div style="background: #FFFFFF; border: 1px solid #E2E8F0; border-radius: 8px; padding: 12px; margin-top: 6px;">
            <div style="font-weight: 700; color: #0F172A; font-size: 14px; margin-bottom: 4px;">
              [Dịch vụ mới] Casa de Mother ra mắt gói ở cữ chuẩn y khoa tại TP.HCM
            </div>
            <div style="font-size: 13px; color: #334155; line-height: 1.5; margin-bottom: 8px;">
              Nhà cung cấp giới thiệu gói lưu trú 14 và 28 ngày với chi phí từ 120 triệu đồng, tích hợp bác sĩ sản nhi thăm khám hằng ngày. Ba bình luận mới phản ánh mức giá cao hơn 20% so với mặt bằng chung.
            </div>
            <div style="font-size: 12px; color: #64748B; background: #F8FAFC; padding: 6px 10px; border-radius: 6px;">
              <strong>Bằng chứng (Claims):</strong> Claim 1: Gói 14-28 ngày (Locator: §2) • Claim 2: Giá từ 120tr (Locator: §4) • Claim 3: Phản hồi giá cao (Locator: Comment #3, #7).
            </div>
          </div>
        </div>
        <div class="card">
          <div class="card-header">
            <span class="card-dot red"></span>
            <div class="card-title">Bộ Quy Tắc Kiểm Chứng (Verifier Rules)</div>
          </div>
          <ul class="card-list">
            <li><strong>Neo đoạn văn bản:</strong> Mọi con số, đơn vị tiền tệ, tính năng dịch vụ bắt buộc phải trỏ được vào đoạn trích nguồn gốc.</li>
            <li><strong>Không tư vấn y khoa:</strong> Không trình bày kiêng cữ dân gian như khuyến cáo khoa học.</li>
            <li><strong>Xử lý mâu thuẫn:</strong> Nếu hai nguồn đưa số liệu khác nhau, ghi nhận cả hai giá trị và gắn cờ <em>"Cần kiểm tra"</em>.</li>
            <li><strong>Khuyết thiếu dữ liệu:</strong> Ghi rõ <em>"[Chưa có thông tin]"</em> thay vì tự phỏng đoán.</li>
          </ul>
        </div>
      </div>
      <div class="punchline">
        Đầu ra của AI luôn đi kèm bằng chứng có thể nhấp vào kiểm tra ngay, bảo đảm tính trung thực cho các quyết định kinh doanh.
      </div>
    </div>
    <div class="slide-footer">
      <div>02 · Luồng MVP End-to-End</div>
      <div>8 / 15</div>
    </div>
  </div>

  <!-- ==================== SLIDE 9 ==================== -->
  <div class="slide" id="slide-9">
    <div class="slide-header">
      <div class="header-left">
        <img src="{logo_data_url}" class="header-logo" alt="Logo">
        <span class="breadcrumb">03 · CÔNG NGHỆ JEV SYSTEM ONE</span>
      </div>
      <div class="header-badge">TYPE-SAFE PROBABILITIES</div>
    </div>
    <div class="title-group">
      <div class="slide-title">Cách dự án dùng Jev: Phối hợp Noul (nhị phân độc lập) & Choice (phân loại)</div>
      <div class="slide-subtitle">Sử dụng API <code>POST /v1/systemone</code> với mô hình <code>jev-1.14.0</code> để đưa ra phán đoán có kiểu và đo lường xác suất toán học.</div>
    </div>
    <div class="slide-body">
      <div class="grid-2">
        <div class="card highlight">
          <div class="card-header">
            <span class="card-dot"></span>
            <div class="card-title">1. Câu hỏi 'Noul': Đa Nhãn Độc Lập cho 2 Phạm Vi</div>
          </div>
          <div class="card-desc">
            Vì một tin có thể <strong>vừa thuộc Ở cữ vừa thuộc Chăm sóc sau sinh</strong>, dự án không dùng Choice loại trừ lẫn nhau mà dùng 2 câu hỏi Noul riêng biệt:
          </div>
          <div class="code-box" style="margin: 8px 0;">
questions = {{<br>
&nbsp;&nbsp;"confinement": {{"type": "noul", "instructions": "Thuộc phạm vi ở cữ?"}},<br>
&nbsp;&nbsp;"postpartum_care": {{"type": "noul", "instructions": "Thuộc chăm sóc sau sinh?"}}<br>
}}
          </div>
          <ul class="card-list" style="font-size: 12.5px;">
            <li><strong>Ngưỡng $P \ge 0.65$:</strong> Xác nhận gán nhãn phạm vi.</li>
            <li><strong>Vùng không chắc chắn (Uncertain):</strong> Nếu $0.35 < P < 0.65$, Jev bắn lỗi <code>Uncertain</code> để kích hoạt fallback sang LLM hoặc chuyển người duyệt.</li>
          </ul>
        </div>
        <div class="card warm">
          <div class="card-header">
            <span class="card-dot gold"></span>
            <div class="card-title">2. Câu hỏi 'Choice': Phân Bổ Chiều & Kiểm Chứng</div>
          </div>
          <div class="card-desc">
            Dùng Choice khi các phương án có tính loại trừ lẫn nhau và tổng xác suất $\sum P_i \approx 1.0$:
          </div>
          <div style="background: #FFFFFF; border: 1px solid #FDE68A; border-radius: 8px; padding: 10px; margin-top: 6px;">
            <div style="font-weight: 700; color: #B45309; font-size: 13px;">Gắn 1 Chiều thông tin BRD duy nhất</div>
            <div style="font-size: 12px; color: #475569;">Options: <code>services | demand | products | market | none</code>. Yêu cầu $P \ge \max(0.75, \text{{threshold}})$.</div>
          </div>
          <div style="background: #FFFFFF; border: 1px solid #FDE68A; border-radius: 8px; padding: 10px; margin-top: 6px;">
            <div style="font-weight: 700; color: #B45309; font-size: 13px;">Kiểm chứng Claim từng trường (Verify)</div>
            <div style="font-size: 12px; color: #475569;">Criteria: <code>supported | contradicted | insufficient</code>. Yêu cầu khắt khe $P \ge \max(0.85, \text{{threshold}})$. Bất kỳ trường nào bị <em>contradicted</em> sẽ gắn cờ ngay.</div>
          </div>
        </div>
      </div>
      <div class="punchline">
        Noul giải quyết bài toán đa nhãn độc lập (1 tin có thể thuộc cả 2 phạm vi), trong khi Choice bảo đảm tính chặt chẽ khi phân bổ chiều và đối soát claim.
      </div>
    </div>
    <div class="slide-footer">
      <div>03 · Thực nghiệm & Đánh giá</div>
      <div>9 / 15</div>
    </div>
  </div>

  <!-- ==================== SLIDE 10 ==================== -->
  <div class="slide" id="slide-10">
    <div class="slide-header">
      <div class="header-left">
        <img src="{logo_data_url}" class="header-logo" alt="Logo">
        <span class="breadcrumb">03 · KIẾN TRÚC KHÔNG DÙNG JEV</span>
      </div>
      <div class="header-badge">BASELINE & RESILIENCE</div>
    </div>
    <div class="title-group">
      <div class="slide-title">Khi không dùng Jev: Chiến lược GPT-6 Luna Baseline & Fallback an toàn</div>
      <div class="slide-subtitle">Cấu hình mặc định (Baseline) bảo đảm hệ thống vận hành trơn tru 100% kể cả khi không có kết nối Jev hoặc API gặp sự cố.</div>
    </div>
    <div class="slide-body">
      <div class="grid-3">
        <div class="card">
          <div class="card-header">
            <span class="card-dot teal"></span>
            <div class="card-title">1. GPT-6 Luna Structured Output</div>
          </div>
          <div class="card-desc">
            Trong cấu hình Baseline, GPT-6 Luna đảm nhiệm toàn bộ khâu phân loại bằng Structured Outputs:
          </div>
          <ul class="card-list">
            <li>Ép schema JSON chặt chẽ: trả về <code>scopes</code>, <code>dimension</code>, <code>reason</code>, <code>disposition</code>.</li>
            <li>Đọc trực tiếp metadata và đoạn trích nguồn gốc đa ngôn ngữ (VI, EN, ZH, KO, JA).</li>
          </ul>
        </div>
        <div class="card highlight">
          <div class="card-header">
            <span class="card-dot"></span>
            <div class="card-title">2. Luna Luôn Đảm Nhiệm Viết Bản Thảo</div>
          </div>
          <div class="card-desc">
            Dù có bật Jev hay không, Jev chỉ làm nhiệm vụ phán đoán có kiểu. GPT-6 Luna luôn là động cơ sinh nội dung:
          </div>
          <ul class="card-list">
            <li>Soạn tiêu đề và tóm tắt 2-3 câu tiếng Việt thuần thục.</li>
            <li>Trích xuất nguyên văn câu trích chứng cứ (<code>evidence_quote</code>).</li>
            <li>Kiểm chứng logic đối chiếu với đoạn trích nguồn gốc.</li>
          </ul>
        </div>
        <div class="card">
          <div class="card-header">
            <span class="card-dot red"></span>
            <div class="card-title">3. Cơ Chế Fallback Liền Mạch</div>
          </div>
          <div class="card-desc">
            Nếu chạy profile Jev mà gặp lỗi mạng, rate-limit 429, hoặc điểm rơi vào vùng <code>Uncertain</code>:
          </div>
          <ul class="card-list">
            <li>Hệ thống tự động chuyển fallback sang Luna mà không ngắt pipeline.</li>
            <li>Ghi nhận rõ ràng <code>fallback_reason</code> trong manifest và log truy vết để kiểm tra sau kỳ.</li>
          </ul>
        </div>
      </div>
      <div class="punchline">
        Kiến trúc tách rời độc lập: Hệ thống không bị khóa chặt vào một nhà cung cấp; Baseline GPT-6 Luna luôn sẵn sàng vận hành ổn định trong mọi tình huống.
      </div>
    </div>
    <div class="slide-footer">
      <div>03 · Thực nghiệm & Đánh giá</div>
      <div>10 / 15</div>
    </div>
  </div>

  <!-- ==================== SLIDE 11 ==================== -->
  <div class="slide" id="slide-11">
    <div class="slide-header">
      <div class="header-left">
        <img src="{logo_data_url}" class="header-logo" alt="Logo">
        <span class="breadcrumb">03 · THỰC NGHIỆM ĐỐI CHỨNG</span>
      </div>
      <div class="header-badge">BENCHMARK MATRIX A/B/C/D</div>
    </div>
    <div class="title-group">
      <div class="slide-title">Thiết kế ma trận đối chứng A/B/C/D để tối ưu chi phí và độ chính xác</div>
      <div class="slide-subtitle">Đánh giá định lượng vai trò của TypeSafe Jev (System One) trong phân loại và kiểm chứng claim so với baseline LLM.</div>
    </div>
    <div class="slide-body">
      <div class="grid-split-64">
        <div class="card" style="padding: 12px 16px;">
          <table class="table-clean">
            <thead>
              <tr>
                <th>Cấu hình</th>
                <th>Khâu Lọc & Phân loại</th>
                <th>Khâu Kiểm chứng Claim</th>
                <th>Soạn thảo nội dung</th>
              </tr>
            </thead>
            <tbody>
              <tr style="background: #EFF6FF;">
                <td><strong>A (Baseline)</strong></td>
                <td>LLM Structured Output</td>
                <td>LLM theo Rubric</td>
                <td>GPT-6 Luna cố định</td>
              </tr>
              <tr>
                <td><strong>B</strong></td>
                <td>Jev System One</td>
                <td>LLM theo Rubric</td>
                <td>GPT-6 Luna cố định</td>
              </tr>
              <tr>
                <td><strong>C</strong></td>
                <td>LLM Structured Output</td>
                <td>Jev System One</td>
                <td>GPT-6 Luna cố định</td>
              </tr>
              <tr>
                <td><strong>D (Full Jev)</strong></td>
                <td>Jev System One</td>
                <td>Jev System One</td>
                <td>GPT-6 Luna cố định</td>
              </tr>
            </tbody>
          </table>
          <div style="font-size: 11.5px; color: #64748B; margin-top: 8px;">
            * Chạy ghép cặp trên cùng 1 snapshot đầu vào và cùng 1 bộ rubric nghiệp vụ đã đóng băng.
          </div>
        </div>
        <div class="card highlight">
          <div class="card-header">
            <span class="card-dot"></span>
            <div class="card-title">4 Tiêu Chí Quyết Định Chọn Model</div>
          </div>
          <ul class="card-list">
            <li><strong>Recall tin liên quan:</strong> Mức suy giảm không vượt quá 2% so với baseline A.</li>
            <li><strong>Chặn claim sai lệch:</strong> Tỷ lệ lọt claim sai hoặc phóng đại gần như bằng 0.</li>
            <li><strong>Giảm công duyệt (QC Time):</strong> Giảm ít nhất 15% thời gian rà soát thủ công của con người.</li>
            <li><strong>Tối ưu chi phí token:</strong> Chi phí trên mỗi tin đạt chuẩn phải thấp hơn hoặc tương đương baseline.</li>
          </ul>
        </div>
      </div>
      <div class="punchline">
        Chỉ kích hoạt Jev ở khâu chứng minh được hiệu quả vượt trội; hệ thống luôn duy trì fallback tự động về Baseline LLM khi có sự cố.
      </div>
    </div>
    <div class="slide-footer">
      <div>03 · Thực nghiệm & Đánh giá</div>
      <div>11 / 15</div>
    </div>
  </div>

  <!-- ==================== SLIDE 12 (NEW: RANKING FORMULA) ==================== -->
  <div class="slide" id="slide-12" style="padding: 28px 52px 20px;">
    <div class="slide-header">
      <div class="header-left">
        <img src="{logo_data_url}" class="header-logo" alt="Logo">
        <span class="breadcrumb">03 · THUẬT TOÁN XẾP HẠNG</span>
      </div>
      <div class="header-badge">RANKING FORMULA R2</div>
    </div>
    <div class="title-group" style="margin-bottom: 10px;">
      <div class="slide-title" style="font-size: 24px; margin-bottom: 4px;">Công thức Ranking R2 & Cơ chế xếp hạng tin đa nguồn</div>
      <div class="slide-subtitle" style="font-size: 13.5px;">Xếp hạng dựa trên giá trị nghiệp vụ thực tế (Ích lợi + Bằng chứng + Nhóm nguồn độc lập) thay vì thiên lệch theo ngày đăng.</div>
    </div>
    <div class="slide-body">
      <div class="formula-box" style="padding: 8px 14px; font-size: 13px; margin-bottom: 8px;">
        R2 = 45 × (U / 3) + 40 × (E / 3) + 15 × [min(max(L - 1, 0), 2) / 2] - 20 × P
      </div>
      <div class="grid-2" style="gap: 14px;">
        <div class="card" style="padding: 12px 16px;">
          <div class="card-header" style="margin-bottom: 6px;">
            <span class="card-dot"></span>
            <div class="card-title" style="font-size: 13.5px;">4 Thành Tố Cốt Lõi Trong Điểm R2 (Thang 100)</div>
          </div>
          <ul class="card-list" style="font-size: 11.5px; line-height: 1.45;">
            <li style="margin-bottom: 3px;"><strong>U (Ích lợi - Utility, 0–3, 45%):</strong> 0: Không giá trị • 1: Có ngữ cảnh • 2: Có giá/diễn biến • 3: Đột phá thị trường.</li>
            <li style="margin-bottom: 3px;"><strong>E (Bằng chứng - Evidence, 0–3, 40%):</strong> 0: Chưa kiểm chứng • 1: Gián tiếp • 2: Trích đoạn hỗ trợ • 3: Nguồn trực tiếp.</li>
            <li style="margin-bottom: 3px;"><strong>L (Nhóm xuất xứ độc lập, Tối đa 15%):</strong> Chỉ cộng điểm khi có ≥2 nguồn độc lập. 10 báo repost chỉ tính L=1, chặn spam.</li>
            <li style="margin-bottom: 2px;"><strong>P (Điểm phạt - Penalty, 0–1, Trừ 20đ):</strong> Phạt tin quảng cáo trá hình hoặc kiêng cữ phản khoa học (gắn cờ kiểm tra).</li>
          </ul>
        </div>
        <div class="card highlight" style="padding: 12px 16px;">
          <div class="card-header" style="margin-bottom: 6px;">
            <span class="card-dot gold"></span>
            <div class="card-title" style="font-size: 13.5px;">Quy Trình 4 Bước Xếp Hạng Tuyển Chọn Top 5</div>
          </div>
          <ul class="card-list" style="font-size: 11.5px; line-height: 1.45;">
            <li style="margin-bottom: 3px;"><strong>1. Cổng điều kiện (Gating):</strong> Chỉ chấm tin thuộc kỳ <code>[start, cutoff)</code>, có tin mới và claim đạt chuẩn không bị chặn.</li>
            <li style="margin-bottom: 3px;"><strong>2. Gom nhóm xuất xứ (Origin Grouping):</strong> Bóc tách quan hệ xuất bản để phân biệt bài gốc với bài dẫn lại.</li>
            <li style="margin-bottom: 3px;"><strong>3. Phân xử hòa điểm (Tie-break):</strong> Khóa thứ tự xác định: <code>Score DESC → Evidence DESC → Item_ID ASC</code>.</li>
            <li style="margin-bottom: 2px;"><strong>4. Đa dạng hóa Top 5 (Diversity):</strong> Top 5 bản tin tuần bảo đảm bao phủ cả 2 phạm vi (Ở cữ & Sau sinh).</li>
          </ul>
        </div>
      </div>
      <div class="punchline" style="margin-top: 8px; font-size: 11.5px; padding: 7px 12px;">
        Ranking theo R2 giúp tin nghiên cứu khoa học hoặc thông báo giá chính thức từ 1 nguồn uy tín vẫn được ưu tiên lên hàng đầu, không bị áp đảo bởi tin báo chí đăng lại.
      </div>
    </div>
    <div class="slide-footer">
      <div>03 · Thực nghiệm & Đánh giá</div>
      <div>12 / 15</div>
    </div>
  </div>

  <!-- ==================== SLIDE 13 ==================== -->
  <div class="slide" id="slide-13">
    <div class="slide-header">
      <div class="header-left">
        <img src="{logo_data_url}" class="header-logo" alt="Logo">
        <span class="breadcrumb">03 · ĐẦU RA BÁO CÁO</span>
      </div>
      <div class="header-badge">DELIVERABLES BRD 3.2</div>
    </div>
    <div class="title-group">
      <div class="slide-title">Đầu ra kép phục vụ Khối Kinh doanh: Email tuần Top 5 và File Excel 2 sheet</div>
      <div class="slide-subtitle">Xếp hạng theo giá trị nghiệp vụ (R2 Rubric: Ích lợi + Bằng chứng + Nguồn độc lập) thay vì chỉ nhìn vào ngày đăng.</div>
    </div>
    <div class="slide-body">
      <div class="grid-2">
        <div class="card">
          <div class="card-header">
            <span class="card-dot gold"></span>
            <div class="card-title">Kênh 1: Email Xem Trước & Bản Tin Tuần</div>
          </div>
          <div class="card-desc">
            Gửi vào sáng thứ Hai hằng tuần cho danh sách người nhận thuộc Khối Kinh doanh và các bên liên quan.
          </div>
          <ul class="card-list">
            <li><strong>Top 5 tin nổi bật nhất:</strong> Chọn lọc theo điểm R2 cao nhất trong kỳ.</li>
            <li>Mỗi tin có: Tiêu đề súc tích, tóm tắt tiếng Việt, nhãn phạm vi & chiều thông tin, link gốc truy cập trực tiếp.</li>
            <li><strong>Thống kê nhanh:</strong> Tổng số tin thu thập được trong tuần theo 2 phạm vi.</li>
            <li>Đính kèm trực tiếp file Excel chi tiết của kỳ.</li>
          </ul>
        </div>
        <div class="card highlight">
          <div class="card-header">
            <span class="card-dot"></span>
            <div class="card-title">Kênh 2: File Excel Báo Cáo Chuẩn (2 Sheet)</div>
          </div>
          <div class="card-desc">
            File Excel cấu trúc chuẩn phục vụ việc lưu trữ, tra cứu và phân tích chuyên sâu:
          </div>
          <div style="background: #FFFFFF; border: 1px solid #BFDBFE; border-radius: 8px; padding: 10px; margin-top: 6px; margin-bottom: 6px;">
            <div style="font-weight: 700; color: #1E3A8A; font-size: 13px;">Sheet 1: Danh sách tin chi tiết</div>
            <div style="font-size: 11.5px; color: #475569;">Xếp theo điểm từ cao xuống thấp. Tiêu đề, tóm tắt, phạm vi, chiều, quốc gia, link gốc, ngày đăng, điểm xếp hạng, cờ kiểm tra kèm lý do.</div>
          </div>
          <div style="background: #FFFFFF; border: 1px solid #BFDBFE; border-radius: 8px; padding: 10px;">
            <div style="font-weight: 700; color: #1E3A8A; font-size: 13px;">Sheet 2: Tổng hợp kỳ</div>
            <div style="font-size: 11.5px; color: #475569;">Thống kê số lượng tin theo 4 chiều, theo quốc gia, tỷ lệ tin bị loại, và tình trạng độ phủ của các nguồn dữ liệu trong kỳ.</div>
          </div>
        </div>
      </div>
      <div class="punchline">
        Người dùng chỉ mất 3 phút đọc email để nắm bắt xu hướng tuần, và mở Excel khi cần phân tích chuyên sâu cho các dự án kinh doanh.
      </div>
    </div>
    <div class="slide-footer">
      <div>03 · Đầu ra báo cáo</div>
      <div>13 / 15</div>
    </div>
  </div>

  <!-- ==================== SLIDE 14 ==================== -->
  <div class="slide" id="slide-14">
    <div class="slide-header">
      <div class="header-left">
        <img src="{logo_data_url}" class="header-logo" alt="Logo">
        <span class="breadcrumb">04 · VẬN HÀNH & ĐỘ TIN CẬY</span>
      </div>
      <div class="header-badge">RELIABILITY & RISK CONTROL</div>
    </div>
    <div class="title-group">
      <div class="slide-title">Kiểm soát 5 rủi ro vận hành then chốt để đảm bảo tính ổn định</div>
      <div class="slide-subtitle">Hệ thống có cơ chế tự phục hồi, cảnh báo sớm và phân biệt rành mạch giữa sự cố kỹ thuật và kỳ báo cáo không có tin mới.</div>
    </div>
    <div class="slide-body">
      <div class="grid-4">
        <div class="card">
          <div class="card-header">
            <span class="card-dot red"></span>
            <div class="card-title">1. Nguồn lỗi / Chặn mạng</div>
          </div>
          <div class="card-desc">
            Một nguồn bị lỗi 429 hoặc đổi layout không được làm hỏng toàn bộ pipeline.
          </div>
          <div style="font-size: 12px; color: #475569; margin-top: 6px;">
            • Ghi trạng thái kỳ là <code>partial</code>, lưu log lỗi và kích hoạt lịch quét bù độc lập cho nguồn đó.
          </div>
        </div>
        <div class="card">
          <div class="card-header">
            <span class="card-dot gold"></span>
            <div class="card-title">2. Tuần không có tin mới</div>
          </div>
          <div class="card-desc">
            Không tự bịa tin khi không có diễn biến thực tế đạt chuẩn chất lượng.
          </div>
          <div style="font-size: 12px; color: #475569; margin-top: 6px;">
            • Gửi email thông báo tuần trống, gộp dữ liệu sang kỳ kế tiếp; đảm bảo tối thiểu 1 file/tháng theo BRD.
          </div>
        </div>
        <div class="card">
          <div class="card-header">
            <span class="card-dot slate"></span>
            <div class="card-title">3. Tin mâu thuẫn số liệu</div>
          </div>
          <div class="card-desc">
            Hai bài báo đưa thông tin trái ngược về giá phòng hoặc chính sách bảo hiểm.
          </div>
          <div style="font-size: 12px; color: #475569; margin-top: 6px;">
            • Trình bày cả 2 giá trị kèm đường dẫn từng nguồn, gắn cờ <em>"Cần kiểm tra"</em> để người dùng tự xác nhận.
          </div>
        </div>
        <div class="card">
          <div class="card-header">
            <span class="card-dot teal"></span>
            <div class="card-title">4. Chống gửi trùng email</div>
          </div>
          <div class="card-desc">
            Tránh trường hợp worker khởi động lại gửi nhiều email cùng 1 kỳ báo cáo.
          </div>
          <div style="font-size: 12px; color: #475569; margin-top: 6px;">
            • Khóa logic (Idempotency key) và Transactional Outbox trong DB, bảo đảm mỗi kỳ chỉ phát hành 1 lần duy nhất.
          </div>
        </div>
      </div>
      <div class="punchline">
        Hệ thống được thiết kế để tự phục hồi và cảnh báo sớm, không bao giờ "âm thầm" làm mất dữ liệu hoặc gửi sai thông tin.
      </div>
    </div>
    <div class="slide-footer">
      <div>04 · Vận hành & Quản trị rủi ro</div>
      <div>14 / 15</div>
    </div>
  </div>

  <!-- ==================== SLIDE 15 ==================== -->
  <div class="slide" id="slide-15">
    <div class="slide-header">
      <div class="header-left">
        <img src="{logo_data_url}" class="header-logo" alt="Logo">
        <span class="breadcrumb">04 · LỘ TRÌNH TRIỂN KHAI</span>
      </div>
      <div class="header-badge">ROADMAP M0 - M3</div>
    </div>
    <div class="title-group">
      <div class="slide-title">Lộ trình 4 giai đoạn từ PoC đến Bàn giao vận hành cho Khối Kinh doanh</div>
      <div class="slide-subtitle">Các mốc nghiệm thu rõ ràng, đo lường bằng số liệu thực tế trước khi chuyển giao chính thức cho người dùng.</div>
    </div>
    <div class="slide-body">
      <div style="display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; height: 100%;">
        <div class="card">
          <div style="font-size: 12px; font-weight: 800; color: #64748B; margin-bottom: 4px;">MỐC M0</div>
          <div class="card-title" style="margin-bottom: 8px;">Chốt Tiêu Chí & Gold Dataset</div>
          <div class="card-desc" style="font-size: 12.5px;">
            • BA/BO phê duyệt ranh giới 2 phạm vi và 4 chiều.<br>
            • Xây dựng bộ test fixture đa ngôn ngữ (VI/EN/ZH/KO/JA).<br>
            • Chốt danh mục nguồn bắt buộc.
          </div>
          <div style="margin-top: auto; padding-top: 8px; font-size: 11.5px; font-weight: 700; color: #16A34A;">Đã hoàn thành</div>
        </div>
        <div class="card highlight">
          <div style="font-size: 12px; font-weight: 800; color: #1D4ED8; margin-bottom: 4px;">MỐC M1</div>
          <div class="card-title" style="margin-bottom: 8px;">Lát Cắt Local 2 Kỳ Báo Cáo</div>
          <div class="card-desc" style="font-size: 12.5px;">
            • Chạy thông suốt pipeline từ CLI với SQLite / PostgreSQL.<br>
            • Kiểm thử khử trùng, phát hiện update bài cũ.<br>
            • Xuất bản Excel 2 sheet và Email preview chuẩn.
          </div>
          <div style="margin-top: auto; padding-top: 8px; font-size: 11.5px; font-weight: 700; color: #2563EB;">Đang triển khai</div>
        </div>
        <div class="card">
          <div style="font-size: 12px; font-weight: 800; color: #B45309; margin-bottom: 4px;">MỐC M2</div>
          <div class="card-title" style="margin-bottom: 8px;">Nguồn Live & Benchmark Jev</div>
          <div class="card-desc" style="font-size: 12.5px;">
            • Bật nguồn live được cấp quyền (Gmail, Web, PubMed).<br>
            • Chạy đối chứng ma trận A/B/C/D đo lường hiệu năng Jev.<br>
            • Chốt chính sách xếp hạng R2 theo phản hồi người đọc.
          </div>
          <div style="margin-top: auto; padding-top: 8px; font-size: 11.5px; font-weight: 700; color: #64748B;">Kế hoạch kế tiếp</div>
        </div>
        <div class="card">
          <div style="font-size: 12px; font-weight: 800; color: #64748B; margin-bottom: 4px;">MỐC M3</div>
          <div class="card-title" style="margin-bottom: 8px;">Pilot 3 Kỳ & Bàn Giao Vận Hành</div>
          <div class="card-desc" style="font-size: 12.5px;">
            • Khởi chạy Web Dashboard nội bộ & Worker theo lịch.<br>
            • Vận hành 3 kỳ thật có QC giám sát chất lượng.<br>
            • Nghiệm thu toàn diện theo BRD FR-01 → FR-07.
          </div>
          <div style="margin-top: auto; padding-top: 8px; font-size: 11.5px; font-weight: 700; color: #64748B;">Mục tiêu kết thúc</div>
        </div>
      </div>
      <div class="punchline">
        Sẵn sàng chạy thử nghiệm 2 kỳ local và kết nối các nguồn live đầu tiên ngay sau khi nhận phê duyệt từ Business Owner.
      </div>
    </div>
    <div class="slide-footer">
      <div>04 · Lộ trình triển khai</div>
      <div>15 / 15</div>
    </div>
  </div>

</div>

<!-- Navigation Controls -->
<div class="toolbar">
  <button id="prevBtn" title="Previous Slide (Phím mũi tên trái)">‹ Trước</button>
  <span class="counter" id="slideCounter">1 / 15</span>
  <button id="nextBtn" title="Next Slide (Phím mũi tên phải hoặc Space)">Sau ›</button>
  <div style="width: 1px; height: 16px; background: rgba(255,255,255,0.2);"></div>
  <button id="fullscreenBtn" title="Toàn màn hình (F)">Toàn màn hình</button>
  <button id="printBtn" title="Xuất PDF / In (Ctrl+P)">Xuất PDF</button>
</div>

<script>
  let currentSlide = 1;
  const totalSlides = 15;

  function showSlide(n) {{
    if (n < 1) n = 1;
    if (n > totalSlides) n = totalSlides;
    currentSlide = n;

    document.querySelectorAll('.slide').forEach((slide, idx) => {{
      slide.classList.toggle('active', (idx + 1) === currentSlide);
    }});

    document.getElementById('slideCounter').textContent = `${{currentSlide}} / ${{totalSlides}}`;
    document.getElementById('prevBtn').disabled = (currentSlide === 1);
    document.getElementById('nextBtn').disabled = (currentSlide === totalSlides);
  }}

  document.getElementById('prevBtn').addEventListener('click', () => showSlide(currentSlide - 1));
  document.getElementById('nextBtn').addEventListener('click', () => showSlide(currentSlide + 1));

  document.getElementById('fullscreenBtn').addEventListener('click', () => {{
    if (!document.fullscreenElement) {{
      document.documentElement.requestFullscreen().catch(() => {{}});
    }} else {{
      document.exitFullscreen().catch(() => {{}});
    }}
  }});

  document.getElementById('printBtn').addEventListener('click', () => {{
    window.print();
  }});

  document.addEventListener('keydown', (e) => {{
    if (e.key === 'ArrowRight' || e.key === ' ' || e.key === 'PageDown') {{
      e.preventDefault();
      showSlide(currentSlide + 1);
    }} else if (e.key === 'ArrowLeft' || e.key === 'PageUp') {{
      e.preventDefault();
      showSlide(currentSlide - 1);
    }} else if (e.key === 'Home') {{
      e.preventDefault();
      showSlide(1);
    }} else if (e.key === 'End') {{
      e.preventDefault();
      showSlide(totalSlides);
    }} else if (e.key.toLowerCase() === 'f') {{
      if (!document.fullscreenElement) {{
        document.documentElement.requestFullscreen().catch(() => {{}});
      }} else {{
        document.exitFullscreen().catch(() => {{}});
      }}
    }}
  }});

  showSlide(1);
</script>

</body>
</html>
'''

output_path = 'D:/MediNewsReport/slides_mvp_presentation.html'
with open(output_path, 'w', encoding='utf-8') as f:
    f.write(html_content)

print(f"Updated 15-slide presentation at: {output_path}")
