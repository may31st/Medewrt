"""Compare weekly BC53 profiles using the same frozen input and rubric."""
import argparse
import json
from pathlib import Path


def read_run(folder):
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    records = json.loads((folder / "decisions.json").read_text(encoding="utf-8"))
    decisions = {row["item_id"]: row for row in records}
    if len(decisions) != len(records):
        raise ValueError("Trùng ID trong quyết định")
    return manifest, decisions


def compare(folders):
    runs = [read_run(folder) for folder in folders]
    base, base_rows = runs[0]
    if base["profile"] != "baseline":
        raise ValueError("Lượt đầu tiên phải là baseline")
    comparisons = []
    for manifest, rows in runs[1:]:
        for key in ("snapshot_sha256", "start", "end_exclusive", "rubric"):
            if base[key] != manifest[key]:
                raise ValueError(f"Hai lượt chạy khác {key}")
        if base.get("source_coverage", base["coverage"]) != manifest.get("source_coverage", manifest["coverage"]):
            raise ValueError("Hai lượt chạy khác độ phủ nguồn đầu vào")
        if base.get("history_sha256") != manifest.get("history_sha256"):
            raise ValueError("Hai lượt chạy khác lịch sử phát hành")
        if rows.keys() != base_rows.keys():
            raise ValueError("Hai lượt chạy khác tập mục báo cáo")
        changes = []
        for item_id, row in rows.items():
            original = base_rows[item_id]
            fields = ("status", "scopes", "dimension", "verification", "title", "summary")
            different = [field for field in fields if original.get(field) != row.get(field)]
            if different:
                changes.append({"item_id": item_id, "url": row["url"], "changed_fields": different,
                                "baseline": {f: original.get(f) for f in fields},
                                "candidate": {f: row.get(f) for f in fields}})
        summaries = [manifest["estimated_model_usd"], base["estimated_model_usd"]]
        complete = not (manifest["missing_usage_attempts"] or base["missing_usage_attempts"])
        delta = round(summaries[0] - summaries[1], 12) if complete and None not in summaries else None
        comparisons.append(dict(profile=manifest["profile"], run_id=manifest["run_id"], stats=manifest["stats"],
                                estimated_model_usd=summaries[0], cost_delta_usd=delta,
                                elapsed_seconds=manifest["elapsed_seconds"], fallbacks=len(manifest["fallbacks"]),
                                coverage=manifest["coverage"],
                                missing_usage_attempts=manifest["missing_usage_attempts"], changed_items=changes))
    return {"snapshot_sha256": base["snapshot_sha256"], "baseline": base, "comparisons": comparisons}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("runs", nargs="+", type=Path, metavar="RUN_FOLDER")
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    if len(args.runs) < 2:
        parser.error("Cần ít nhất baseline và một cấu hình Jev")
    try:
        output = json.dumps(compare(args.runs), ensure_ascii=False, indent=2)
        if args.out:
            with args.out.open("x", encoding="utf-8") as file:
                file.write(output + "\n")
        else:
            print(output)
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(2, f"{exc}\n")


if __name__ == "__main__":
    main()
