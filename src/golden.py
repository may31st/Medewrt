"""Golden dataset (docs/Eval Plan v2 2026-11-25.md, sections 4 and 9.5): read, validate and summarise data/golden/<version>/.

    python -X utf8 -B golden.py validate [--version v1]
    python -X utf8 -B golden.py stats    [--version v1]
    python -X utf8 -B golden.py add <labelled sheet.json> [--supersede] [--labeler claude]   (eval_week.py writes the sheets)

A row is never edited: a correction is a new row with `supersedes` = the id of the row it replaces (useful/scope rows
are identified by task + item_id, same_event rows by the sorted story pair). `latest()` keeps the newest row per id.
"""
import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
GOLDEN = ROOT / "data" / "golden"
TASKS = ("useful", "scope", "same_event", "flags", "rules", "summary", "country", "dimension", "regression")
# flags (26/11/2026): one row per story and flag ("undisclosed_ad", "folk_practice"): does the story really carry it?
# rules: one row per story and rule ("workplace_rights", "cosmetic_surgery", "seeding"): does the owner's rule apply?
FLAGS, RULES = ("undisclosed_ad", "folk_practice"), ("workplace_rights", "cosmetic_surgery", "seeding")
LABELS = {"useful": {0, 1, 2, 3}, "scope": {"in", "partial", "out"}, "same_event": {"same", "different", "unsure"},
          "flags": {"yes", "no", "unsure"}, "rules": {"yes", "no", "unsure"},
          # summary (26/11/2026): is the Vietnamese summary true to the source? country: ISO alpha-2 or "unknown";
          # dimension: the BRD dimension of the story
          "summary": {"faithful", "minor", "unfaithful"},
          # "out" (01/12/2026, owner): research papers and service reviews lie outside the 4 dimensions; from 09/12/2026 it
          # is scored as the fifth dimension `other` ("Khác (nghiên cứu, trải nghiệm)")
          "dimension": {"services", "demand", "products", "market", "out"}}
REQUIRED = {"useful": ("item_id", "week", "label", "labeler", "split", "status", "origin"),
            "scope": ("item_id", "week", "label", "labeler", "split", "status", "origin"),
            "same_event": ("stories", "week", "label", "labeler", "split", "status"),
            "flags": ("item_id", "flag", "week", "label", "labeler", "split", "status", "origin"),
            "rules": ("item_id", "rule", "week", "label", "labeler", "split", "status", "origin"),
            "summary": ("item_id", "week", "label", "labeler", "split", "status", "origin"),
            "country": ("item_id", "week", "label", "labeler", "split", "status", "origin"),
            "dimension": ("item_id", "week", "label", "labeler", "split", "status", "origin"),
            "regression": ("incident", "area", "description", "expected", "status")}
USEFUL_AT = 2  # label >= 2: "useful" (a concrete market signal or event)


def folder(version="v1"):
    return GOLDEN / version


def row_id(row):
    if row["task"] == "same_event":
        return "same_event:" + "|".join(sorted(row["stories"]))
    if row["task"] == "regression":
        return "regression:" + row["incident"]
    if row["task"] in ("flags", "rules"):
        return f"{row['task']}:{row.get('flag') or row.get('rule')}:{row['item_id']}"
    return f"{row['task']}:{row['item_id']}"


def read(task, version="v1"):
    path = folder(version) / "tasks" / f"{task}.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]


def latest(rows):
    """Newest row per id, in file order (a later row for the same id replaces the earlier one)."""
    out = {}
    for row in rows:
        out[row_id(row)] = row
    return list(out.values())


def approvals(version="v1"):
    """{task: {"approved_at", "by", ...}} from manifest.json: the owner's review that made a task's labels official."""
    path = folder(version) / "manifest.json"
    return json.loads(path.read_text(encoding="utf-8")).get("approvals", {}) if path.exists() else {}


def load(task, version="v1", split=None, weeks=None):
    """Rows of a task (newest per id). A row labelled on or before the task's approval date reads as status "official";
    rows added later stay "provisional" until the next review (rows on disk are never rewritten)."""
    raw = read(task, version)
    approved = approvals(version).get(task)
    if approved:
        # "lines": how many rows the file had when the owner approved; rows appended later the same day stay provisional
        cut = approved.get("lines", len(raw))
        raw = [dict(r, status="official") if n < cut and str(r.get("labeled_at") or "") <= approved["approved_at"] else r
               for n, r in enumerate(raw)]
    rows = latest(raw)
    if split:
        rows = [r for r in rows if r.get("split") == split]
    if weeks:
        rows = [r for r in rows if r.get("week") in set(weeks)]
    return rows


def useful_labels(version="v1", split=None, weeks=None):
    """{item_id: 0..3}"""
    return {r["item_id"]: int(r["label"]) for r in load("useful", version, split, weeks)}


def weeks(version="v1", split=None):
    data = json.loads((folder(version) / "weeks.json").read_text(encoding="utf-8"))
    return {w: v for w, v in data.items() if split is None or v.get("split") == split}


def validate(version="v1"):
    """List of problems (empty = valid): required fields, label values, duplicate ids without supersedes, hashes."""
    problems = []
    base = folder(version)
    manifest = json.loads((base / "manifest.json").read_text(encoding="utf-8"))
    for name, digest in manifest.get("files", {}).items():
        path = base / "tasks" / name
        if not path.exists():
            problems.append(f"{name}: thiếu file")
        elif hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            problems.append(f"{name}: hash khác manifest (đã sửa file mà chưa cập nhật manifest)")
    known_weeks = set(weeks(version))
    for task in TASKS:
        seen = set()
        for n, row in enumerate(read(task, version), 1):
            missing = [k for k in REQUIRED[task] if row.get(k) in (None, "")]
            if missing:
                problems.append(f"{task}:{n}: thiếu {', '.join(missing)}")
            if task == "country":
                if not (row.get("label") == "unknown" or (isinstance(row.get("label"), str) and len(row["label"]) == 2 and row["label"].isupper())):
                    problems.append(f"{task}:{n}: nhãn quốc gia phải là mã ISO 2 chữ hoặc unknown")
            elif task in LABELS and row.get("label") not in LABELS[task]:
                problems.append(f"{task}:{n}: nhãn không hợp lệ {row.get('label')!r}")
            if row.get("week") and row["week"] not in known_weeks:
                problems.append(f"{task}:{n}: tuần {row['week']} không có trong weeks.json")
            rid = row_id(row)
            if rid in seen and not row.get("supersedes"):
                problems.append(f"{task}:{n}: trùng {rid} mà không có supersedes")
            seen.add(rid)
    return problems


GUIDELINE = {"useful": "useful-j3b-v1", "scope": "scope-v1", "same_event": "same-event-v1", "flags": "flags-v1", "rules": "rules-v1",
             "summary": "summary-v1", "country": "country-v1", "dimension": "dimension-v1"}
CARRY = ("item_id", "week", "url", "stories", "origin", "route_reason", "rank", "jev_p", "pair_kind", "notes", "source_checked",
         "relevance_hint", "flag", "rule", "system_said", "paid", "content_hash", "supersedes")


def refresh_manifest(version="v1"):
    """Recompute file hashes and counts after rows were appended (the only way rows enter a version)."""
    base = folder(version)
    path = base / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"version": version}
    manifest["files"] = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((base / "tasks").glob("*.jsonl"))}
    manifest["counts"] = {t: len(load(t, version)) for t in TASKS}
    manifest["by_week"] = {t: dict(Counter(r.get("week") for r in load(t, version))) for t in TASKS if t != "regression"}
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return manifest


def add(sheet_rows, version="v1", supersede=False, labeler="claude", today=None):
    """Append labelled sheet rows to the task files. Rows without a label are skipped (not yet labelled).
    Returns (added, skipped, problems); nothing is written when there is any problem."""
    from datetime import date as _date
    today = today or str(_date.today())
    known = weeks(version)
    existing = {row_id(r) for t in (*LABELS, "country") for r in read(t, version)}
    out, problems, skipped = defaultdict(list), [], 0
    for n, sheet_row in enumerate(sheet_rows, 1):
        task = sheet_row.get("task")
        if task not in LABELS and task != "country":
            problems.append(f"{n}: task {task!r} không hợp lệ")
            continue
        if sheet_row.get("label") in (None, ""):
            skipped += 1
            continue
        row = {"task": task, **{k: sheet_row[k] for k in CARRY if k in sheet_row}}
        row["label"] = int(sheet_row["label"]) if task == "useful" else sheet_row["label"]
        ok = (row["label"] == "unknown" or (isinstance(row["label"], str) and len(row["label"]) == 2 and row["label"].isupper()))             if task == "country" else row["label"] in LABELS[task]
        if not ok:
            problems.append(f"{n}: nhãn {row['label']!r} không hợp lệ cho {task}")
            continue
        week = row.get("week")
        if week not in known:
            problems.append(f"{n}: tuần {week} chưa có trong weeks.json (thêm tuần trước khi nạp nhãn)")
            continue
        rid = row_id(row)
        if rid in existing and not supersede:
            problems.append(f"{n}: {rid} đã có nhãn; dùng --supersede nếu muốn sửa")
            continue
        if rid in existing:
            row["supersedes"] = rid
        row.update(labeler=sheet_row.get("labeler") or labeler, labeled_at=sheet_row.get("labeled_at") or today,
                   split=sheet_row.get("split") or known[week].get("split"), status="provisional", guideline=GUIDELINE[task],
                   eligible=known[week].get("eligible"), system=sheet_row.get("system") or "v4")
        row.setdefault("source_checked", "unknown")
        existing.add(rid)
        out[task].append(row)
    if problems:
        return 0, skipped, problems
    for task, rows in out.items():
        path = folder(version) / "tasks" / f"{task}.jsonl"
        with path.open("a", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    refresh_manifest(version)
    return sum(len(v) for v in out.values()), skipped, []


def stats(version="v1"):
    out = {}
    for task in TASKS:
        rows = load(task, version)
        out[task] = dict(rows=len(rows), by_week=dict(Counter(r.get("week") for r in rows)),
                         labels=dict(Counter(str(r.get("label")) for r in rows if "label" in r)),
                         status=dict(Counter(r.get("status") for r in rows)))
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["validate", "stats", "add"])
    parser.add_argument("sheet", nargs="?", type=Path, help="add: the labelled sheet (JSON list)")
    parser.add_argument("--version", default="v1")
    parser.add_argument("--supersede", action="store_true")
    parser.add_argument("--labeler", default="claude")
    args = parser.parse_args()
    if args.action == "add":
        added, skipped, problems = add(json.loads(args.sheet.read_text(encoding="utf-8")), args.version, args.supersede,
                                       args.labeler)
        print("\n".join(problems) if problems else f"đã nạp {added} dòng, bỏ qua {skipped} dòng chưa có nhãn")
        return 1 if problems else 0
    if args.action == "validate":
        problems = validate(args.version)
        print("OK" if not problems else "\n".join(problems))
        return 1 if problems else 0
    print(json.dumps(stats(args.version), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
