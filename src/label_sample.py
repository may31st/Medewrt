"""Labelled samples to measure the quality fields instead of trusting them.

  python -X utf8 -B label_sample.py draw  [--per-cell 12] [--seed 7]
      Writes data/labels/sample-<date>.csv: a stratified sample (source group x relevance hint), so rare cells are
      measured too. Open it in Excel and fill three columns for each row:
        label_relevant   y / n      same definition as the report rubric (baseline.CLASSIFY_RUBRIC, v3): services,
                                    products, policy, experience, or research / clinical practice about the mother's
                                    care and health after birth; pregnancy-, birth-, IVF- or newborn-only items are n
        label_country    ISO code   the country the item is about (blank = cannot tell)
        label_language   code       only if `language` is wrong
  python -X utf8 -B label_sample.py score data/labels/sample-<date>.csv
      Prints precision of each relevance level, the share of on-topic items the "low" level would drop (estimated
      from the sample, weighted back to the store), and country accuracy by `country_basis` / confidence.
"""
import argparse
import csv
import json
import random
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
FIELDS = ["url", "group", "kind", "relevance_hint", "relevance_terms", "country", "country_basis", "country_confidence",
          "language", "title", "excerpt", "label_relevant", "label_country", "label_language", "notes"]


def load(path):
    return [json.loads(line) for line in path.open(encoding="utf-8")]


def draw(records, per_cell, seed):
    cells = defaultdict(list)
    for record in records:
        cells[((record.get("group") or ["?"])[0], record.get("relevance_hint"))].append(record)
    rng = random.Random(seed)
    sample = []
    for key in sorted(cells, key=str):
        members = cells[key]
        for record in rng.sample(members, min(per_cell, len(members))):
            sample.append(dict(url=record["url"], group=key[0], kind=record.get("kind"), relevance_hint=key[1],
                               relevance_terms=" ".join(record.get("relevance_terms") or []),
                               country=record.get("country") or "", country_basis=record.get("country_basis"),
                               country_confidence=record.get("country_confidence") or "",
                               language=record.get("language") or "", title=(record.get("title") or "")[:200],
                               excerpt=" ".join((record.get("evidence_excerpt") or "").split())[:400],
                               label_relevant="", label_country="", label_language="", notes=""))
    return sample, {f"{k[0]}|{k[1]}": len(v) for k, v in cells.items()}


def score(rows, population, current=None):
    """`current` (url -> export record) re-scores the labels against today's rules; weights still follow the cells
    the sample was drawn from."""
    for row in rows:
        row["sample_cell"] = row["relevance_hint"]
        record = (current or {}).get(row["url"])
        if record:
            row.update(relevance_hint=record.get("relevance_hint"), country=record.get("country") or "",
                       country_basis=record.get("country_basis"), country_confidence=record.get("country_confidence") or "")
    labelled = [r for r in rows if r["label_relevant"].strip().lower() in {"y", "n"}]
    print(f"labelled {len(labelled)} of {len(rows)} rows")
    by_level = defaultdict(Counter)
    weighted = Counter()
    cell_sizes = Counter((r["group"], r["sample_cell"]) for r in labelled)
    for row in labelled:
        relevant = row["label_relevant"].strip().lower() == "y"
        by_level[row["relevance_hint"]][relevant] += 1
        weight = population.get(f"{row['group']}|{row['sample_cell']}", 0) / cell_sizes[(row["group"], row["sample_cell"])]
        weighted[(row["relevance_hint"], relevant)] += weight
    for level in ("high", "medium", "low"):
        counts = by_level[level]
        total = counts[True] + counts[False]
        if total:
            print(f"  {level:6} precision {counts[True] / total:.0%}  (n={total})")
    on_topic = sum(v for (level, relevant), v in weighted.items() if relevant)
    if on_topic:
        lost = sum(v for (level, relevant), v in weighted.items() if relevant and level == "low")
        print(f"  on-topic items that 'low' would drop (weighted to the store): {lost / on_topic:.0%}")
    countries = defaultdict(Counter)
    for row in rows:
        truth = row["label_country"].strip().upper()
        if truth:
            countries[(row["country_basis"], row["country_confidence"])][truth == (row["country"] or "").upper()] += 1
    for key, counts in sorted(countries.items(), key=str):
        total = counts[True] + counts[False]
        print(f"  country {key[0]:13} {key[1] or '-':6} accuracy {counts[True] / total:.0%} (n={total})")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["draw", "score"])
    parser.add_argument("path", nargs="?", type=Path)
    parser.add_argument("--items", type=Path, default=ROOT / "data" / "items.jsonl")
    parser.add_argument("--per-cell", type=int, default=12)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--as-drawn", action="store_true", help="score the hints stored in the CSV, not today's export")
    args = parser.parse_args()
    out_dir = ROOT / "data" / "labels"
    if args.action == "draw":
        sample, population = draw(load(args.items), args.per_cell, args.seed)
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"sample-{date.today()}.csv"
        with path.open("w", encoding="utf-8-sig", newline="") as handle:  # BOM so Excel reads UTF-8
            writer = csv.DictWriter(handle, FIELDS)
            writer.writeheader()
            writer.writerows(sample)
        path.with_suffix(".population.json").write_text(json.dumps(population, ensure_ascii=False, indent=1), encoding="utf-8")
        print(len(sample), "rows ->", path)
    else:
        with args.path.open(encoding="utf-8-sig", newline="") as handle:
            rows = list(csv.DictReader(handle))
        population = json.loads(args.path.with_suffix(".population.json").read_text(encoding="utf-8"))
        current = None if args.as_drawn else {r["url"]: r for r in load(args.items)}
        score(rows, population, current)


if __name__ == "__main__":
    main()
