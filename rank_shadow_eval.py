"""Run J4F on a frozen weekly report and grade pooled top-10 stories blind."""
import argparse
import csv
import hashlib
import json
import random
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import bench
import collect  # loads .env for the configured adapters
import screen
import weekly_report as weekly
from baseline_report import save_atomic
from eval_screen import env
from jev import Jev
from luna import Luna, ModelError

METHODS = ("SJF", "J3BF", "J4F")
GRADING = """Bạn là người chấm độc lập cho báo cáo tuần về thị trường ở cữ và chăm sóc mẹ sau sinh.
Đọc bằng chứng gốc được cung cấp. Chấm trọng tâm và giá trị của sự kiện với Khối Kinh doanh.
0 nếu lạc đề, chỉ nhắc thoáng qua hoặc vô ích. 1 nếu là kiến thức nền, giới thiệu dịch vụ đang có,
quảng bá không có thay đổi cụ thể, hoặc một việc hành chính gián tiếp, chẳng hạn phí đỗ xe cho nhiều ngành.
2 nếu có tín hiệu cụ thể về khách hàng, cung cầu, giá, nhu cầu, lựa chọn hoặc trải nghiệm dịch vụ hậu sản.
3 nếu có thay đổi thị trường đáng theo dõi trong kỳ, chẳng hạn mở, mở rộng, đóng, đổi giá sản phẩm/dịch vụ
hoặc quyết định hay đề xuất chính thức trực tiếp về postpartum care. Đề xuất vẫn là đề xuất.
Ngày đăng riêng lẻ không chứng minh ngày sự kiện. Giữ mức 1 cho việc cũ được đăng lại không có diễn biến mới.
Nếu nguồn không đủ để chấm bất kỳ mức nào, trả -1. Giải thích ngắn bằng tiếng Việt, dựa trên đoạn nguồn."""
GRADE_SCHEMA = {
    "type": "object",
    "properties": {"grade": {"type": "integer", "enum": [-1, 0, 1, 2, 3]}, "reason": {"type": "string"}},
    "required": ["grade", "reason"],
    "additionalProperties": False,
}


def write_json(path, data):
    save_atomic(path, (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def frozen_stories(snapshot, manifest, decisions):
    source = snapshot.read_bytes()
    if hashlib.sha256(source).hexdigest() != manifest["snapshot_sha256"]:
        raise ValueError("Snapshot không khớp SHA-256 của manifest")
    records = [json.loads(line) for line in source.decode("utf-8-sig").split("\n") if line.strip()]
    by_url = {r["url"]: r for r in records}
    saved_order = manifest["rankings"]["SJF"]
    kept = {d["item_id"]: d for d in decisions if d["route"] == "keep"}
    if len(saved_order) != len(kept) or any(set(manifest["rankings"][k]) != kept.keys() for k in METHODS[:2]):
        raise ValueError("Công thức gốc không khớp tập tin giữ của quyết định đã lưu")
    by_id = {weekly.item_id(r): r for r in records}
    stories = {}
    for item in saved_order:
        d = kept[item]
        answers = d.get("answers")
        members = [by_id[i] for i in d["member_ids"]]
        stories[item] = dict(item_id=item, lead=by_url[d["url"]], title=d["title"], country=d["country"],
                             evidence=d["evidence"], scores={}, independent=weekly.independent_sources(members),
                             flags_jev=screen.flags_v4(answers) if answers else [],
                             summary=(d.get("draft_shown") or {}).get("summary_vi") if not d.get("problems") else None)
    return stories


def blind_pool(rankings, stories):
    pool = sorted({i for key in METHODS for i in rankings[key][:bench.TOP10]})
    random.Random(20261128).shuffle(pool)
    return [
        dict(code=f"B{n:02d}", item_id=i, url=stories[i]["lead"]["url"], title=stories[i]["lead"].get("title"),
             evidence=(screen.state_for(stories[i]["lead"])[0] or {}).get("content", ""),
             published_at=stories[i]["lead"].get("published_at"))
        for n, i in enumerate(pool, 1)
    ]


def run(folder, snapshot, out, workers=12):
    if folder.resolve() == out.resolve():
        raise ValueError("Cần thư mục đo riêng với báo cáo gốc")
    if (out / "report.json").exists():
        raise ValueError("Phép đo đã hoàn tất. Dùng thư mục khác nếu cần chấm lại.")
    out.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    decisions = json.loads((folder / "decisions.json").read_text(encoding="utf-8"))
    stories = frozen_stories(snapshot, manifest, decisions)
    start, end = manifest["overview"]["window"]
    window = dict(window_from=start, window_until=end)
    jev = Jev(env("TYPESAFE_API_KEY"), max_calls=len(stories) * 4 + 1200)
    ranking, count = weekly.rank_shadow(jev, list(stories.values()), screen.Cache(out / "jev-cache.jsonl"),
                                        window, date.fromisoformat(end[:10]), workers)
    if count != len(stories):
        statuses = dict(Counter(call["status"] for call in jev.calls))
        raise ValueError(f"J4F có {count}/{len(stories)} câu trả lời. Trạng thái {statuses}")
    rankings = {k: manifest["rankings"][k] for k in METHODS[:2]} | {"J4F": ranking}
    write_json(out / "rankings.json", rankings)
    pool = blind_pool(rankings, stories)
    with (out / "blind.csv").open("w", encoding="utf-8-sig", newline="") as f:
        fields = ("code", "title", "evidence", "published_at", "url")
        writer = csv.DictWriter(f, fieldnames=(*fields, "grade", "reason"), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(pool)
    luna = Luna(env("OPENAI_API_KEY"), max_calls=len(pool) * 2)

    def grade(row):
        try:
            return luna.ask("blind_rank_grade", GRADING, window | {k: row[k] for k in ("evidence", "published_at")},
                            GRADE_SCHEMA, max_output_tokens=350)
        except ModelError as error:
            return dict(grade=-1, reason=str(error))

    with ThreadPoolExecutor(max_workers=workers) as executor:
        grades = list(executor.map(grade, pool))
    labels = {row["item_id"]: g["grade"] for row, g in zip(pool, grades) if 0 <= g["grade"] <= 3}
    report = dict(week=manifest["week"], window=window, snapshot_sha256=manifest["snapshot_sha256"], candidates=count,
                  labeler="gpt-6-luna", evidence="stored_excerpt", n_pool=len(pool), n_labelled=len(labels),
                  cost_usd=dict(jev=weekly._usd(jev.calls), luna=weekly._usd(luna.calls)))
    report["methods"] = {}
    for key, order in rankings.items():
        metrics = bench.ranking_metrics(order, labels, list(labels.values()))
        if metrics["holes"]:
            metrics["top10"] = None
        if any(i not in labels for i in order[:bench.EMAIL]):
            metrics["email"] = metrics["ndcg5"] = None
        metrics["top10_rows"] = [dict(item_id=i, title=stories[i]["title"], label=labels.get(i),
                                      j4=stories[i]["scores"]["J4"]) for i in order[:bench.TOP10]]
        report["methods"][key] = metrics
    report["watch"] = [dict(item_id=i, title=stories[i]["title"], j4=stories[i]["scores"]["J4"],
                            ranks={k: order.index(i) + 1 for k, order in rankings.items()})
                       for i in stories if i.startswith(("e997c703", "9cb37193", "827c8366", "94fd37bc"))]
    write_json(out / "blind-grades.json", [dict(code=r["code"], item_id=r["item_id"], **g) for r, g in zip(pool, grades)])
    write_json(out / "report.json", report)
    print(json.dumps({k: v for k, v in report.items() if k != "methods"} |
                     {"methods": {k: {a: b for a, b in v.items() if a != "top10_rows"} for k, v in report["methods"].items()}},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.report, args.snapshot, args.output)
