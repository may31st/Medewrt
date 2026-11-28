"""Write the two BC53 workbook sheets and a MIME email preview."""
from collections import Counter
from email.message import EmailMessage
from pathlib import Path
from tempfile import NamedTemporaryFile
from zipfile import ZipFile

from openpyxl import Workbook

from countries import label as country_label
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.utils import get_column_letter

COLUMNS = (
    ("Trạng thái", "status", 18), ("Tiêu đề", "title", 49), ("Tóm tắt tiếng Việt", "summary", 65),
    ("Phạm vi", "scopes", 30), ("Chiều thông tin", "dimension", 25),
    ("Quốc gia", "country", 15), ("Ngôn ngữ gốc", "language", 14),
    ("Ngày công bố", "published", 22), ("Thời điểm thu", "observed", 24),
    ("URL gốc", "url", 45), ("URL cùng nội dung", "links", 45), ("Nhóm nguồn", "group", 23),
    ("Số nguồn độc lập đã xác minh", "independent", 17), ("Điểm", "score", 9),
    ("Trích dẫn", "quote", 45), ("Mức bằng chứng", "evidence_level", 17),
    ("Thông số", "specifications", 30), ("Phản hồi", "feedback", 30), ("Cần kiểm tra", "reason", 42),
)
SCOPES_VI = {"confinement": "Ở cữ", "postpartum_care": "Dịch vụ, sản phẩm chăm sóc sau sinh"}
DIMENSIONS_VI = {"services": "Dịch vụ mới", "demand": "Nhu cầu khách hàng",
                 "products": "Sản phẩm & công nghệ", "market": "Thị trường & chuyên môn"}


def append_text(sheet, values):
    sheet.append([ILLEGAL_CHARACTERS_RE.sub("", x) if isinstance(x, str) else x for x in values])
    for cell in sheet[sheet.max_row]:
        if isinstance(cell.value, str):
            cell.data_type = "s"
        cell.alignment = Alignment(vertical="top", wrap_text=True)


def format_sheet(sheet, widths):
    sheet.freeze_panes = "B2"
    for cell in sheet[1]:
        cell.fill = PatternFill("solid", fgColor="17534D")
        cell.font = Font(color="FFFFFF", bold=True)
    for i, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(i)].width = width


def save_atomic(path, data):
    with NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        local = Path(temporary.name)
        temporary.write(data)
    try:
        local.replace(path)
    finally:
        local.unlink(missing_ok=True)


def write_report(folder, manifest, approved, review, *, recipients=()):
    book = Workbook()
    sheet = book.active
    sheet.title = "Danh sách tin"
    append_text(sheet, [label for label, _, _ in COLUMNS])
    for item in approved + review:
        row = dict(item, status="Qua kiểm tra tự động" if item["status"] == "approved" else "Cần xác minh",
                   scopes=", ".join(SCOPES_VI[s] for s in item["scopes"]),
                   dimension=DIMENSIONS_VI.get(item["dimension"], ""), country=country_label(item.get("country")),
                   evidence_level={"excerpt": "Đoạn nguồn", "title": "Chỉ tiêu đề"}.get(item["evidence_level"], ""))
        append_text(sheet, ["\n".join(row[key]) if isinstance(row.get(key), list) else row.get(key)
                            for _, key, _ in COLUMNS])
        sheet.cell(sheet.max_row, 10).hyperlink = item["url"]
        sheet.cell(sheet.max_row, 10).style = "Hyperlink"
    sheet.auto_filter.ref = sheet.dimensions
    format_sheet(sheet, [width for _, _, width in COLUMNS])

    overview = book.create_sheet("Tổng hợp kỳ")
    append_text(overview, ["Chỉ số", "Giá trị"])
    labels = {"input":"Bản ghi đầu vào", "approved":"Qua kiểm tra tự động", "review":"Cần xác minh",
              "rejected":"Ngoài phạm vi", "baseline":"Dữ liệu nền", "outside_period":"Ngoài kỳ",
              "previously_published":"Đã phát hành", "merged":"Bản ghi đã gộp", "model_errors":"Lỗi model"}
    for label, value in (("Từ ngày", manifest["start"]), ("Đến trước ngày", manifest["end_exclusive"]),
                         ("Độ phủ", manifest["coverage"]), ("Cấu hình", manifest["profile"]),
                         ("Model viết", manifest["model"]), ("Model Jev", manifest["jev_model"]),
                         ("Lần chuyển về Luna", len(manifest["fallbacks"])),
                         ("Chi phí model ước tính (USD)", manifest["estimated_model_usd"]),
                         ("Lần gọi thiếu usage", manifest["missing_usage_attempts"])):
        append_text(overview, [label, value])
    for key, value in manifest["stats"].items():
        append_text(overview, [labels[key], value])
    for label, field in (("Chiều", "dimension"), ("Quốc gia", "country")):
        for value, count in sorted(Counter(item.get(field) or "Chưa xác định" for item in approved).items()):
            append_text(overview, [f"{label} · {DIMENSIONS_VI.get(value) or country_label(value)}", count])
    for scope, total in sorted(Counter(scope for item in approved for scope in item["scopes"]).items()):
        append_text(overview, [f"Phạm vi · {SCOPES_VI.get(scope, scope)}", total])
    for group, counts in manifest["by_group"].items():
        for key, count in counts.items():
            append_text(overview, [f"{group} · {labels[key]}", count])
    format_sheet(overview, [55, 30])

    with NamedTemporaryFile(dir=folder, suffix=".xlsx", delete=False) as temporary:
        path = Path(temporary.name)
    try:
        book.save(path)
        with ZipFile(path) as archive:
            if archive.testzip():
                raise OSError("File Excel không hợp lệ")
        attachment = path.read_bytes()
    finally:
        path.unlink(missing_ok=True)

    coverage = {"ok": "Đã xác nhận độ phủ", "partial": "Thiếu độ phủ hoặc có lỗi xử lý",
                "unknown": "Chưa xác nhận đủ độ phủ nguồn"}
    lines = [f"Kỳ từ {manifest['start']} đến trước {manifest['end_exclusive']} (giờ Việt Nam).",
             f"{len(approved)} mục qua kiểm tra tự động, {len(review)} mục cần xác minh.",
             coverage[manifest["coverage"]] + "."]
    for scope, total in sorted(Counter(scope for item in approved for scope in item["scopes"]).items()):
        lines.append(f"{SCOPES_VI.get(scope, scope)} · {total} tin qua kiểm tra")
    for key, total in sorted(Counter(item["dimension"] for item in approved if item["dimension"]).items()):
        lines.append(f"{DIMENSIONS_VI.get(key, key)} · {total} tin")
    if not approved:
        lines.append("Chưa có mục đủ điều kiện trong lượt xử lý này.")
    for index, item in enumerate(approved[:5], 1):
        lines.extend(("", f"{index}. {item['title']}", item["summary"], item["url"]))
    email = EmailMessage()
    email["Subject"] = f"[XEM TRƯỚC] MediReport | {manifest['profile']} | Kỳ {manifest['end_exclusive']}"
    if recipients:
        email["Bcc"] = ", ".join(recipients)
    email.set_content("\n".join(lines))
    email.add_attachment(attachment, maintype="application",
                         subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename="BC53.xlsx")
    save_atomic(folder / "BC53.xlsx", attachment)
    save_atomic(folder / "BC53.eml", email.as_bytes())
