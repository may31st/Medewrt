"""Blind labelling by the owner (D9, docs/Eval Plan v2 2026-11-25.md 9.4): a sheet without Claude's labels, scores or ranks,
then weighted kappa against Claude's labels.

    python -X utf8 -B blind_sheet.py make  [--n 40]          -> data/golden/sheets/blind-owner-<date>.xlsx
    python -X utf8 -B blind_sheet.py score <sheet.xlsx>      -> kappa, agreement, owner labels in data/golden/v1/human/

The owner's labels never replace Claude's rows: they go to their own file (labeler=owner) and are the anchor for
calibration (kappa >= 0.6 and >= 85% agreement on useful / not useful: Claude labels become official).
"""
import argparse
import json
import random
import sys
from collections import Counter
from datetime import date
from pathlib import Path

import golden

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
SHEETS = golden.GOLDEN / "sheets"
HUMAN = golden.folder() / "human"
LEVELS = {0: "0 · Vô ích", 1: "1 · Thông tin nền", 2: "2 · Tín hiệu thị trường", 3: "3 · Sự kiện hành động được"}
RUBRIC = [
    ("0 · Vô ích", "Lạc đề, ca lâm sàng, chỉ về thai kỳ hoặc chỉ về sơ sinh, chỉ nhắc qua hậu sản. Gói thai sản có kèm chăm sóc sau sinh thì không tính là chỉ thai kỳ.",
     "Đề ôn NCLEX; phim ngắn hư cấu; bài chỉ có hashtag"),
    ("1 · Thông tin nền", "Đội kinh doanh không làm gì được: nghiên cứu; tin y tế, bảo hiểm, quyền sinh sản không đổi dịch vụ, giá hay khách hàng; lớp học, sự kiện cộng đồng, lời khuyên sức khỏe chung; quảng cáo sản phẩm đã có; PR.",
     "Hiến pháp Virginia (hậu sản chỉ là một mục trong danh sách); giải thích trầm cảm sau sinh"),
    ("2 · Tín hiệu thị trường", "Mẹ và gia đình cần gì, chọn gì, trả bao nhiêu, phàn nàn gì về dịch vụ hay sản phẩm sau sinh; xu hướng cung, cầu, giá.",
     "Giá và mức hài lòng ở trung tâm công Taebaek; người nổi tiếng dùng trung tâm cao cấp có giá phòng"),
    ("3 · Sự kiện hành động được", "Dịch vụ, trung tâm, gói, sản phẩm sau sinh mới ra mắt, mở, mở rộng, đóng, đổi giá (kể cả thương hiệu vào thị trường mới); động thái đối thủ, nhà đầu tư; chính sách, trợ cấp, quy định, thanh tra, kế hoạch trung tâm công đã quyết hoặc được cơ quan hay nghị viên đề xuất chính thức.",
     "Trung tâm công Siheung mở cửa kèm giá; nghị viên Seoul đề xuất trung tâm công; Lansinoh ra sản phẩm sau sinh"),
]


def draw(n=40, seed=20261126, version="v1"):
    """Half from the top 10 of SJF / J3BF / R2F, half from the tail; spread over Claude's levels (never shown)."""
    rows = [r for r in golden.load("useful", version) if r.get("split") == "dev0"]
    weeks = golden.weeks(version, "dev0")
    top = set()
    for week, info in weeks.items():
        manifest = json.loads((ROOT / info["report"] / "manifest.json").read_text(encoding="utf-8"))
        for key in ("SJF", "J3BF", "R2F"):
            top |= set(manifest["rankings"].get(key, [])[:10])
    rng = random.Random(seed)
    picked = []
    for group in ([r for r in rows if r["item_id"] in top], [r for r in rows if r["item_id"] not in top]):
        by_level = {lv: [r for r in group if r["label"] == lv] for lv in range(4)}
        for pool in by_level.values():
            rng.shuffle(pool)
        want, k = n // 2, 0
        while sum(1 for r in picked if r in group) < want and any(by_level.values()):
            pool = by_level[k % 4]
            if pool:
                picked.append(pool.pop())
            k += 1
    rng.shuffle(picked)
    return picked


def make(n=40, version="v1"):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.worksheet.datavalidation import DataValidation
    picked = draw(n, version=version)
    decisions = {}
    for week, info in golden.weeks(version, "dev0").items():
        for d in json.loads((ROOT / info["report"] / "decisions.json").read_text(encoding="utf-8")):
            decisions[d["item_id"]] = d
    wb = Workbook()
    ws = wb.active
    ws.title = "Chấm"
    head = ["STT", "Tuần", "Tiêu đề gốc", "Tóm tắt tiếng Việt (do Luna viết)", "Link nguồn", "Nhãn của bạn (0–3)", "Ghi chú (tùy chọn)"]
    ws.append(head)
    for k, r in enumerate(picked, 1):
        d = decisions.get(r["item_id"], {})
        summary = (d.get("draft_shown") or {}).get("summary_vi") or "(không có tóm tắt: xem link)"
        ws.append([k, r["week"], d.get("original_title") or d.get("title") or "", summary, r["url"], None, None])
        ws.cell(row=k + 1, column=5).hyperlink = r["url"]
    widths = (6, 11, 45, 80, 40, 24, 30)
    for col, width in enumerate(widths, 1):
        ws.column_dimensions[chr(64 + col)].width = width
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="DDEBF7")
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        row[5].fill = PatternFill("solid", fgColor="FFF2CC")
    dv = DataValidation(type="list", formula1='"' + ",".join(LEVELS.values()) + '"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f"F2:F{len(picked) + 1}")
    ws.freeze_panes = "A2"
    guide = wb.create_sheet("Hướng dẫn")
    guide.append(["Câu hỏi: tin này hữu ích thế nào cho Khối Kinh doanh của công ty bán dịch vụ ở cữ và chăm sóc sau sinh, để biết thị trường đang đổi gì?"])
    guide.append(["Mở link nguồn nếu cần; chấm theo sự kiện trong tin, không theo cách viết tóm tắt. Chọn một mức ở cột F. Không có đáp án nào được hiện trong file."])
    guide.append([])
    guide.append(["Mức", "Nghĩa", "Ví dụ"])
    for row in RUBRIC:
        guide.append(list(row))
    guide.column_dimensions["A"].width, guide.column_dimensions["B"].width, guide.column_dimensions["C"].width = 26, 90, 60
    for row in guide.iter_rows(min_row=4):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    key = wb.create_sheet("_id")
    key.append(["STT", "item_id"])
    for k, r in enumerate(picked, 1):
        key.append([k, r["item_id"]])
    key.sheet_state = "veryHidden"   # the key holds ids only, never Claude's labels
    SHEETS.mkdir(parents=True, exist_ok=True)
    path = SHEETS / f"blind-owner-{date.today()}.xlsx"
    wb.save(path)
    return path, len(picked)


def weighted_kappa(a, b, k=4):
    """Quadratic-weighted Cohen kappa for ordinal labels 0..k-1."""
    n = len(a)
    if not n:
        return None
    obs = [[0] * k for _ in range(k)]
    for x, y in zip(a, b):
        obs[x][y] += 1
    ra, rb = [sum(obs[i]) for i in range(k)], [sum(obs[i][j] for i in range(k)) for j in range(k)]
    w = [[(i - j) ** 2 / (k - 1) ** 2 for j in range(k)] for i in range(k)]
    num = sum(w[i][j] * obs[i][j] for i in range(k) for j in range(k))
    den = sum(w[i][j] * ra[i] * rb[j] / n for i in range(k) for j in range(k))
    return round(1 - num / den, 3) if den else None


def score(path, version="v1"):
    from openpyxl import load_workbook
    wb = load_workbook(path)
    ids = {row[0]: row[1] for row in wb["_id"].iter_rows(min_row=2, values_only=True)}
    owner = {}
    for row in wb["Chấm"].iter_rows(min_row=2, values_only=True):
        stt, value, note = row[0], row[5], row[6]
        if value in (None, ""):
            continue
        level = int(str(value).strip()[0])
        owner[ids[stt]] = (level, note or "")
    claude = golden.useful_labels(version)
    pairs = [(claude[i], lv) for i, (lv, _) in owner.items() if i in claude]
    a, b = [p[0] for p in pairs], [p[1] for p in pairs]
    agree = sum((x >= golden.USEFUL_AT) == (y >= golden.USEFUL_AT) for x, y in pairs) / len(pairs) if pairs else None
    kappa = weighted_kappa(a, b)
    HUMAN.mkdir(parents=True, exist_ok=True)
    out = HUMAN / "useful-owner.jsonl"
    with out.open("a", encoding="utf-8") as handle:
        for item, (level, note) in owner.items():
            handle.write(json.dumps(dict(task="useful", item_id=item, label=level, labeler="owner", labeled_at=str(date.today()),
                                         origin="blind_owner", sheet=Path(path).name, notes=note), ensure_ascii=False) + "\n")
    passed = kappa is not None and kappa >= 0.6 and agree is not None and agree >= 0.85
    return dict(labelled=len(owner), compared=len(pairs), kappa=kappa, agreement_useful=round(agree, 3) if agree is not None else None,
                exact=round(sum(x == y for x, y in pairs) / len(pairs), 3) if pairs else None,
                confusion=dict(Counter(f"Claude {x} → bạn {y}" for x, y in pairs if x != y)),
                passed=passed, saved=str(out))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["make", "score"])
    parser.add_argument("sheet", nargs="?", type=Path)
    parser.add_argument("--n", type=int, default=40)
    args = parser.parse_args()
    if args.action == "make":
        path, n = make(args.n)
        print(f"{n} tin → {path}")
    else:
        print(json.dumps(score(args.sheet), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
