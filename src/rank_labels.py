"""Blind, pooled usefulness labels to choose the ranking by measurement (nDCG@5), with as little labelling as possible.

  python -X utf8 -B rank_labels.py draw  reports/weekly-backcut/2026-10-26 reports/weekly-backcut/2026-11-02 ...
      For each report folder, pools the top 5 of every ranking saved in manifest.json (R0 BRD, R1 rules, R2 Jev
      composite, R3 R2 + diversity), drops stories already labelled in any earlier file, shuffles them and writes
      data/labels/rank-<date>.csv without scores or ranking names (blind). Fill `useful` with 0-3:
         0  không dùng được (lạc đề, rác, trùng)
         1  biết thêm cũng được, không làm gì với nó
         2  hữu ích: một tín hiệu thị trường cụ thể (nhu cầu, phản hồi, xu hướng)
         3  rất hữu ích: sự kiện cần biết ngay (dịch vụ, sản phẩm, giá, đối thủ, chính sách mới)
      Labels are kept by item_id, so a new ranking later only needs labels for stories nobody has labelled yet.
  python -X utf8 -B rank_labels.py score reports/weekly-backcut/2026-10-26 ...
      nDCG@5 of every ranking per week (gain 2^label - 1; the ideal order uses every labelled story of the week),
      the number of weeks each ranking beats R0, and how many top-5 stories are still unlabelled.
Decision rule (docs/BC53 Review và Kế hoạch triển khai v2.md, Sổ minh chứng): a ranking replaces the current one
only if its mean nDCG@5 is higher and it wins at least 4 of 6 weeks; otherwise keep the simpler one.
"""
import argparse
import csv
import json
import math
import random
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
LABELS = ROOT / "data" / "labels"
FIELDS = ["item_id", "week", "title", "summary", "original_title", "url", "dimension", "country", "useful", "notes"]
TOP = 5
# Owner decision 18/11/2026: Claude's labels are trusted for choosing the ranking (no human agreement check).
# Claude fills a copy of each drawn file here; scoring reads this folder unless --labels says otherwise.
CLAUDE_LABELS = LABELS / "claude"


def load_labels(folder=LABELS):
    labels = {}
    for path in sorted(Path(folder).glob("rank-*.csv")):
        with path.open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                value = (row.get("useful") or "").strip()
                if value in {"0", "1", "2", "3"}:
                    labels[row["item_id"]] = int(value)
                else:
                    labels.setdefault(row["item_id"], None)
    return labels


def week_data(folder):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    decisions = {d["item_id"]: d for d in json.loads((folder / "decisions.json").read_text(encoding="utf-8"))}
    return manifest, decisions


def draw(folders, seed):
    known = {i for folder in (LABELS, CLAUDE_LABELS) for i, v in load_labels(folder).items() if v is not None}
    rows = []
    for folder in folders:
        manifest, decisions = week_data(folder)
        pool = []
        for ranking in manifest["rankings"].values():
            for item in ranking[:TOP]:
                if item not in pool and item not in known:
                    pool.append(item)
        for item in pool:
            d = decisions[item]
            rows.append(dict(item_id=item, week=manifest["week"], title=d.get("title") or "", summary="",
                             original_title=d.get("original_title") or "", url=d["url"], dimension="", country="",
                             useful="", notes=""))
    # Vietnamese summary, dimension and country from the workbook rows of the same report
    from openpyxl import load_workbook
    for folder in folders:
        book = load_workbook(folder / "BC53.xlsx", read_only=True)
        try:
            values = list(book["Danh sách tin"].values) if "Danh sách tin" in book.sheetnames else [("Mã tin",)]
        finally:
            book.close()
        header = {name: i for i, name in enumerate(values[0])}
        item_col = header["Mã tin"]
        by_id = {v[item_col]: v for v in values[1:] if v[item_col]}
        for row in rows:
            v = by_id.get(row["item_id"])
            if v:
                row.update(title=v[header["Tiêu đề"]], summary=v[header["Tóm tắt tiếng Việt"]],
                           dimension=v[header["Chiều thông tin"]], country=v[header["Quốc gia"]])
    random.Random(seed).shuffle(rows)
    path = LABELS / f"rank-{date.today()}.csv"
    if path.exists():
        path = LABELS / f"rank-{date.today()}-{random.Random().randrange(1000):03d}.csv"
    LABELS.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows)} stories to label -> {path}")
    return path


def dcg(gains):
    return sum((2 ** g - 1) / math.log2(i + 2) for i, g in enumerate(gains))


def score(folders, labels_dir=CLAUDE_LABELS):
    labels = load_labels(labels_dir)
    table, wins = [], {}
    for folder in folders:
        manifest, _ = week_data(folder)
        rankings = manifest["rankings"]
        labelled = [labels[i] for r in rankings.values() for i in r if labels.get(i) is not None]
        ideal = dcg(sorted({i: labels[i] for r in rankings.values() for i in r if labels.get(i) is not None}.values(),
                           reverse=True)[:TOP])
        row = dict(week=manifest["week"])
        for name, ranking in rankings.items():
            top = ranking[:TOP]
            missing = sum(labels.get(i) is None for i in top)
            row[name] = (round(dcg([labels.get(i) or 0 for i in top]) / ideal, 3) if ideal else None, missing)
        table.append(row)
        if labelled:
            for name in rankings:
                if name != "R0" and row[name][0] is not None and row["R0"][0] is not None:
                    wins.setdefault(name, 0)
                    wins[name] += row[name][0] > row["R0"][0]
    names = sorted({k for row in table for k in row if k != "week"})
    print("| Tuần | " + " | ".join(names) + " |")
    print("|---|" + "---:|" * len(names))
    for row in table:
        print(f"| {row['week']} | " + " | ".join(
            f"{row[n][0]}" + (f" ({row[n][1]} chưa chấm)" if row[n][1] else "") for n in names) + " |")
    means = {n: [row[n][0] for row in table if row[n][0] is not None] for n in names}
    print("| Trung bình | " + " | ".join(f"{sum(v) / len(v):.3f}" if v else "" for v in means.values()) + " |")
    print("Số tuần thắng R0:", wins, "trên", len(table), "tuần")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["draw", "score"])
    parser.add_argument("folders", nargs="+", type=Path)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--labels", type=Path, default=CLAUDE_LABELS,
                        help="score: folder of rank-*.csv label files (default data/labels/claude; data/labels = owner's)")
    args = parser.parse_args()
    if args.action == "draw":
        draw(args.folders, args.seed)
    else:
        score(args.folders, args.labels)


if __name__ == "__main__":
    main()
