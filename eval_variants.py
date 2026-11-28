"""Old (v1) vs new (v2) weekly report on the same weeks: what each change did and whether it was right.

  python -X utf8 -B eval_variants.py draw  <v1 base> <v2 base> <week> ...
      Writes blind review sheets to data/labels/variants-<name>.csv (no column says which version did what):
        verify   stories whose summary one version showed and the other hid -> `faithful` y/n
        merge    every pair the v2 merge joined                               -> `same_event` y/n
        ads      stories flagged as undisclosed advertising by either version  -> `undisclosed_ad` y/n
        rank     top 5 of v1:R2 (sent), v2:R2 and v2:R5 not labelled yet      -> data/labels/rank-<date>-variants.csv
  python -X utf8 -B eval_variants.py score <v1 base> <v2 base> <week> ...
      Reads the filled sheets (data/labels/claude/variants-*.csv and rank labels) and writes
      data/reports/variants-<date>.json with quality, reliability, cost and time per change.
"""
import argparse
import csv
import json
import random
from collections import Counter
from datetime import date
from pathlib import Path

from baseline import evidence_for

ROOT = Path(__file__).resolve().parent
LABELS = ROOT / "data" / "labels"
CLAUDE = LABELS / "claude"
TOP = 5
RANKINGS = (("v1", "R2"), ("v2", "R2"), ("v2", "R5"))


def week_data(base, week):
    folder = Path(base) / week
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    decisions = json.loads((folder / "decisions.json").read_text(encoding="utf-8"))
    merges = json.loads((folder / "merges.json").read_text(encoding="utf-8")) if (folder / "merges.json").exists() else []
    return manifest, decisions, merges


def snapshot_records(manifest, snapshot_dir):
    path = Path(snapshot_dir) / manifest["snapshot"]
    return {json.loads(line)["url"]: json.loads(line) for line in path.open(encoding="utf-8")}


def text_of(record, limit=900):
    text, _ = evidence_for(record) if record else ("", "")
    return " ".join(text.split())[:limit]


def write_sheet(name, rows, fields):
    LABELS.mkdir(parents=True, exist_ok=True)
    random.Random(name).shuffle(rows)
    path = LABELS / f"variants-{name}.csv"
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fields)
        writer.writeheader()
        writer.writerows(rows)
    print(f"{len(rows):4d} rows -> {path}")
    return path


def shown(decision):
    """Was the summary shown in the file? Hidden when a check failed (problems)."""
    return bool(decision.get("draft_shown")) and not decision.get("problems")


def draw(v1, v2, weeks, snapshot_dir):
    from rank_labels import load_labels
    known = {i for folder in (LABELS, CLAUDE) for i, v in load_labels(folder).items() if v is not None}
    verify, merge, ads, rank = [], [], [], []
    for week in weeks:
        m1, d1, _ = week_data(v1, week)
        m2, d2, merges = week_data(v2, week)
        snap = snapshot_records(m1, snapshot_dir)
        by1 = {d["url"]: d for d in d1 if d["route"] == "keep"}
        by2 = {d["url"]: d for d in d2 if d["route"] == "keep"}
        for url in sorted(set(by1) & set(by2)):
            a, b = by1[url], by2[url]
            if a.get("draft_shown") and b.get("draft_shown") and shown(a) != shown(b) \
                    and a["draft_shown"] == b["draft_shown"] and not any("Chưa tóm tắt" in p for p in (a["problems"] or []) + (b["problems"] or [])):
                verify.append(dict(key=f"{week}|{url}", title=a["draft_shown"]["title_vi"], summary=a["draft_shown"]["summary_vi"],
                                   evidence=text_of(snap.get(url), 1500), faithful="", notes=""))
        leads = {}
        for d in d1:
            leads[d["story_id"]] = d["url"]
        for pair in merges:
            a, b = (snap.get(leads.get(s)) for s in pair["stories"])
            merge.append(dict(key=f"{week}|{'|'.join(pair['stories'])}", item_a=text_of(a, 600), item_b=text_of(b, 600),
                              same_event="", notes=""))
        for url in sorted(set(by1) | set(by2)):
            flagged = [d for d in (by1.get(url), by2.get(url)) if d and any("trá hình" in f for f in d.get("flags") or [])]
            if flagged:
                ads.append(dict(key=f"{week}|{url}", title=flagged[0].get("original_title") or "", content=text_of(snap.get(url), 900),
                                undisclosed_ad="", notes=""))
        tops = {name: [] for name in RANKINGS}
        for version, ranking in RANKINGS:
            manifest = m1 if version == "v1" else m2
            tops[(version, ranking)] = manifest["rankings"][ranking][:TOP]
        decisions = {d["item_id"]: d for d in d1 + d2}
        for item in dict.fromkeys(i for top in tops.values() for i in top):
            if item in known:
                continue
            d = decisions[item]
            title = (d.get("draft_shown") or {}).get("title_vi") or d.get("title") or ""
            summary = (d.get("draft_shown") or {}).get("summary_vi") or ""
            rank.append(dict(item_id=item, week=week, title=title, summary=summary, original_title=d.get("original_title") or "",
                             url=d["url"], dimension="", country="", useful="", notes=""))
            known.add(item)
    write_sheet("verify", verify, ["key", "title", "summary", "evidence", "faithful", "notes"])
    write_sheet("merge", merge, ["key", "item_a", "item_b", "same_event", "notes"])
    write_sheet("ads", ads, ["key", "title", "content", "undisclosed_ad", "notes"])
    path = LABELS / f"rank-{date.today()}-variants.csv"
    random.Random(7).shuffle(rank)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, ["item_id", "week", "title", "summary", "original_title", "url", "dimension",
                                         "country", "useful", "notes"])
        writer.writeheader()
        writer.writerows(rank)
    print(f"{len(rank):4d} rows -> {path}")


def read_sheet(name, column):
    path = CLAUDE / f"variants-{name}.csv"
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as handle:
        return {r["key"]: r[column].strip().lower() for r in csv.DictReader(handle) if r[column].strip()}


def score(v1, v2, weeks):
    from rank_labels import CLAUDE_LABELS, dcg, load_labels
    labels = load_labels(CLAUDE_LABELS)
    faithful, same, ad = read_sheet("verify", "faithful"), read_sheet("merge", "same_event"), read_sheet("ads", "undisclosed_ad")
    out = dict(weeks=weeks, per_week=[], verify=Counter(), merge=Counter(), ads=Counter(), rank={}, totals={})
    ndcg = {f"{v}:{r}": [] for v, r in RANKINGS}
    for week in weeks:
        m1, d1, _ = week_data(v1, week)
        m2, d2, merges = week_data(v2, week)
        by1 = {d["url"]: d for d in d1 if d["route"] == "keep"}
        by2 = {d["url"]: d for d in d2 if d["route"] == "keep"}
        row = dict(week=week, stories=(m1["stories"], m2["stories"]), in_file=(m1["in_file"], m2["in_file"]),
                   hidden=(sum(not shown(d) for d in by1.values()), sum(not shown(d) for d in by2.values())),
                   merges=len(merges), verified_by=m2.get("verified_by"),
                   cost=(m1["cost_usd"], m2["cost_usd"]), calls=(m1["calls"], m2["calls"]),
                   jev_errors=(m1.get("jev_errors"), m2.get("jev_errors")),
                   ads=(sum(any("trá hình" in f for f in d.get("flags") or []) for d in by1.values()),
                        sum(any("trá hình" in f for f in d.get("flags") or []) for d in by2.values())))
        # verification: who was right on the stories where the two versions disagree
        for url in set(by1) & set(by2):
            a, b = by1[url], by2[url]
            verdict = faithful.get(f"{week}|{url}")
            if verdict and shown(a) != shown(b):
                right = "v1" if shown(a) == (verdict == "y") else "v2"
                out["verify"][f"right_{right}"] += 1
                out["verify"][f"faithful_{verdict}"] += 1
        for pair in merges:
            verdict = same.get(f"{week}|{'|'.join(pair['stories'])}")
            out["merge"][verdict or "unlabelled"] += 1
        for url in set(by1) | set(by2):
            verdict = ad.get(f"{week}|{url}")
            if not verdict:
                continue
            for name, d in (("v1", by1.get(url)), ("v2", by2.get(url))):
                flagged = bool(d) and any("trá hình" in f for f in d.get("flags") or [])
                out["ads"][f"{name}_{'tp' if flagged and verdict == 'y' else 'fp' if flagged else 'fn' if verdict == 'y' else 'tn'}"] += 1
        pool = {}
        for version, ranking in RANKINGS:
            manifest = m1 if version == "v1" else m2
            for item in manifest["rankings"][ranking]:
                if labels.get(item) is not None:
                    pool[item] = labels[item]
        ideal = dcg(sorted(pool.values(), reverse=True)[:TOP])
        for version, ranking in RANKINGS:
            manifest = m1 if version == "v1" else m2
            top = manifest["rankings"][ranking][:TOP]
            value = round(dcg([labels.get(i) or 0 for i in top]) / ideal, 3) if ideal else None
            ndcg[f"{version}:{ranking}"].append(value)
            row[f"ndcg {version}:{ranking}"] = (value, sum(labels.get(i) is None for i in top))
        out["per_week"].append(row)
    for name, values in ndcg.items():
        good = [v for v in values if v is not None]
        out["rank"][name] = dict(mean=round(sum(good) / len(good), 3) if good else None, weeks=values)
    base = ndcg["v1:R2"]
    out["rank"]["wins v2:R5 > v1:R2"] = sum(a is not None and b is not None and b > a for a, b in zip(base, ndcg["v2:R5"]))
    out["rank"]["wins v2:R2 > v1:R2"] = sum(a is not None and b is not None and b > a for a, b in zip(base, ndcg["v2:R2"]))
    out["rank"]["ties v2:R5 = v1:R2"] = sum(a is not None and a == b for a, b in zip(base, ndcg["v2:R5"]))
    for key in ("verify", "merge", "ads"):
        out[key] = dict(out[key])
    path = ROOT / "data" / "reports" / f"variants-{date.today()}.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps({k: out[k] for k in ("verify", "merge", "ads", "rank")}, ensure_ascii=False, indent=1))
    print("->", path)
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["draw", "score"])
    parser.add_argument("v1", type=Path)
    parser.add_argument("v2", type=Path)
    parser.add_argument("weeks", nargs="+")
    parser.add_argument("--snapshot-dir", type=Path, default=ROOT / "data" / "weekly-history")
    args = parser.parse_args()
    if args.action == "draw":
        draw(args.v1, args.v2, args.weeks, args.snapshot_dir)
    else:
        score(args.v1, args.v2, args.weeks)


if __name__ == "__main__":
    main()
