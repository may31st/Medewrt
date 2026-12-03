"""Weekly online eval (docs/Eval Plan v2 2026-11-25.md, sections 5.2, 4.3 and 9.5): after a report is built, compute the
week's quality SLIs and draw the labelling sheet for the golden dataset. Reads only; never changes the report or the e-mail.

    python -X utf8 -B eval_week.py --week 2026-11-30 [--report-dir reports/weekly] [--snapshot-dir data/weekly] [--no-sheet]

Writes <report folder>/sli.json and data/golden/sheets/<week>.json; prints one line per SLI with its colour.
"""
import argparse
import json
import random
import sys
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

import store

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
GREEN, YELLOW, RED = "xanh", "vàng", "đỏ"
SHEET_QUOTA = dict(tail_11_30=4, tail_31=6, floor=5, dropped=15, luna_kept=5, merges=10,
                   # 26/11/2026 (non-circular measures): kept stories by keyword tier; pairs the system did not merge
                   kept_random=dict(high=4, medium=3, low=3), near_miss=5, top25_country=5,
                   # 26/11/2026: summaries shown / hidden, country and dimension in the SJF top 80, flags on random kept
                   summary_shown=8, summary_hidden=4, country_dimension=12, flags_random=5)


def paid_groups():
    import dashboard_data as D
    registry = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
    out = {}
    for key, entry in registry.items():
        kind, provider = D.billing_of(entry)
        if kind == "paid" and entry.get("access") not in {"restricted", "pending", "pending_credit", "pending_credentials"}:
            out[key] = "Apify" if provider.startswith("Apify") else provider
    return out


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").split("\n") if line.strip()]


def sli(monday, report_dir, snapshot_dir, collection_db=ROOT / "data" / "collection.sqlite3"):
    sunday = monday + timedelta(days=6)
    stem = f"items-{monday}_{sunday}"
    folder = Path(report_dir) / str(monday)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    decisions = json.loads((folder / "decisions.json").read_text(encoding="utf-8"))
    snapshot = read_jsonl(Path(snapshot_dir) / f"{stem}.jsonl")
    groups = paid_groups()
    out = {}

    # 1. paid coverage by day of publication: a day with nothing from an active paid group is red
    days = defaultdict(lambda: [0] * 7)
    for record in snapshot:
        published = str(record.get("published_at") or "")[:10]
        if not published:
            continue
        d = (date.fromisoformat(published) - monday).days
        if 0 <= d <= 6:
            for g in {groups[s] for s in record.get("source_ids") or [] if s in groups}:
                days[g][d] += 1
    empty = {g: [i for i, n in enumerate(v) if n == 0] for g, v in days.items()}
    # thin day: under a quarter of the group's median day (16/11: Apify 5, 5, 11 against a median of 33)
    thin = {g: [i for i, n in enumerate(v) if 0 < n < 0.25 * sorted(v)[3]] for g, v in days.items()}
    active = set(groups.values())
    missing_groups = sorted(active - set(days))
    any_empty = missing_groups or any(empty.values())
    out["paid_by_day"] = dict(value={g: v for g, v in days.items()}, empty_days=empty, thin_days=thin,
                              missing_groups=missing_groups,
                              colour=RED if any_empty else YELLOW if any(thin.values()) else GREEN)

    # 2. paid routes that ran: ok / ran, between the Monday and the snapshot
    until = manifest.get("built_at") or datetime.now().isoformat()
    ran = Counter()
    if store.exists(collection_db):
        with closing(store.connect(collection_db)) as db:  # `with connect()` chỉ commit, không đóng kết nối
            for source_id, status in db.execute("SELECT source_id, status FROM runs WHERE observed_at >= ? AND observed_at <= ?",
                                                (str(monday), until)):
                if source_id in groups and status != "skipped":
                    ran[(groups[source_id], status == "ok")] += 1
    rates = {g: round(ran[(g, True)] / (ran[(g, True)] + ran[(g, False)]), 3)
             for g in active if ran[(g, True)] + ran[(g, False)]}
    low = min(rates.values()) if rates else 0.0
    out["paid_routes_ok"] = dict(value=rates, never_ran=sorted(active - set(rates)),
                                 colour=RED if not rates or low < 0.8 else YELLOW if low < 0.9 else GREEN)

    # 3. records against the average of up to 4 earlier weeks in the same folder
    earlier = []
    for k in range(1, 5):
        m = monday - timedelta(weeks=k)
        p = Path(snapshot_dir) / f"items-{m}_{m + timedelta(days=6)}.jsonl"
        if p.exists():
            earlier.append(sum(1 for line in p.open(encoding="utf-8") if line.strip()))
    ratio = round(len(snapshot) / (sum(earlier) / len(earlier)), 3) if earlier else None
    out["records_vs_4w"] = dict(value=ratio, records=len(snapshot), earlier=earlier,
                                colour=None if ratio is None else RED if ratio < 0.5 else YELLOW if ratio < 0.7 else GREEN)

    # 4. summaries hidden (a check failed) among stories in the file
    kept = [d for d in decisions if d["route"] == "keep"]
    hidden = sum(bool(d.get("problems")) for d in kept)
    share = round(hidden / len(kept), 3) if kept else 0.0
    out["hidden_summaries"] = dict(value=share, hidden=hidden, kept=len(kept),
                                   colour=RED if share > 0.15 else YELLOW if share > 0.08 else GREEN)

    # 5. stories dropped by the usefulness floor
    floor = sum(d["route_reason"].startswith("Ít giá trị") for d in decisions)
    share = round(floor / (floor + len(kept)), 3) if floor + len(kept) else 0.0
    out["floor_dropped"] = dict(value=share, dropped=floor, colour=RED if share > 0.15 else YELLOW if share > 0.10 else GREEN)

    # 6. model cost against earlier reports in the same folder
    cost = round(sum((manifest.get("cost_usd") or {}).values()), 4)
    before = []
    for k in range(1, 5):
        p = Path(report_dir) / str(monday - timedelta(weeks=k)) / "manifest.json"
        if p.exists():
            before.append(sum((json.loads(p.read_text(encoding="utf-8")).get("cost_usd") or {}).values()))
    avg = sum(before) / len(before) if before else None
    out["cost_usd"] = dict(value=cost, avg_4w=round(avg, 4) if avg else None,
                           colour=None if not avg else RED if cost > 3 * avg else YELLOW if cost > 1.5 * avg else GREEN)

    # recorded, no threshold yet (9.5)
    out["info"] = dict(sg_moved=manifest.get("sg_moved"), merges=manifest.get("merges"),
                       top_duplicates=manifest.get("top_duplicates"), in_file=manifest.get("in_file"))
    colours = [v["colour"] for v in out.values() if isinstance(v, dict) and v.get("colour")]
    out["eligible"] = "false" if RED in (out["paid_by_day"]["colour"], out["paid_routes_ok"]["colour"]) else \
        "partial" if YELLOW in (out["paid_by_day"]["colour"], out["paid_routes_ok"]["colour"]) else "true"
    out["worst"] = RED if RED in colours else YELLOW if YELLOW in colours else GREEN
    return out


def sheet(monday, report_dir, snapshot_dir=ROOT / "data" / "weekly", version="v1", seed=None):
    """Labelling sheet for one week (4.3, MVP of 9.5): holes in the top 10 of every ranking, a random tail, floor drops,
    screening drops, Luna keeps and merges. Stories already labelled in golden are skipped."""
    import golden
    folder = Path(report_dir) / str(monday)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    decisions = {d["item_id"]: d for d in json.loads((folder / "decisions.json").read_text(encoding="utf-8"))}
    merges = json.loads((folder / "merges.json").read_text(encoding="utf-8")) if (folder / "merges.json").exists() else []
    labelled = set(golden.useful_labels(version)) | {r["item_id"] for r in golden.load("scope", version)}
    rng = random.Random(seed if seed is not None else int(monday.strftime("%Y%m%d")))
    rows, pool = [], []

    def add(task, origin, i, **extra):
        d = decisions[i]
        rows.append(dict(task=task, origin=origin, week=str(monday), item_id=i, url=d["url"], title=d.get("title"),
                         original_title=d.get("original_title"), route=d["route"], route_reason=d["route_reason"], **extra))
    for key in ("SJF", "J3BF", "R2F"):
        pool += [i for i in manifest["rankings"].get(key, [])[:10] if i not in pool]
    for i in pool:
        if i not in labelled:
            add("useful", "pool", i)
    official = manifest["rankings"].get("SJF", [])
    free = lambda ids: [i for i in ids if i not in labelled and i not in pool]
    pick = lambda ids, n: rng.sample(ids, min(n, len(ids)))
    for i in pick(free(official[10:30]), SHEET_QUOTA["tail_11_30"]) + pick(free(official[30:]), SHEET_QUOTA["tail_31"]):
        add("useful", "random_tail", i, rank=official.index(i) + 1)
    floor = [i for i, d in decisions.items() if d["route_reason"].startswith("Ít giá trị") and i not in labelled]
    for i in pick(floor, SHEET_QUOTA["floor"]):
        add("useful", "floor", i)
    dropped = [i for i, d in decisions.items() if d["route"] == "drop" and not d["route_reason"].startswith("Ít giá trị")
               and i not in labelled]
    for i in pick(dropped, SHEET_QUOTA["dropped"]):
        add("scope", "dropped", i)
    luna_kept = [i for i, d in decisions.items() if d["route"] == "keep" and i not in labelled
                 and d["route_reason"].startswith(("Jev chưa chắc", "Mức high nhưng"))]
    for i in pick(luna_kept, SHEET_QUOTA["luna_kept"]):
        add("scope", "luna_kept", i)
    for m in pick(merges, SHEET_QUOTA["merges"]):
        rows.append(dict(task="same_event", origin="merge", week=str(monday), stories=m["stories"], jev_p=m["p"]))
    rows += independent_rows(monday, folder, snapshot_dir, decisions, manifest, labelled, rng)
    rows += violation_rows(monday, snapshot_dir, decisions, rng, version)
    rows += content_rows(monday, decisions, manifest, rng, version)
    return rows


def content_rows(monday, decisions, manifest, rng, version="v1"):
    """Summary, country, dimension and random flag rows (26/11/2026). Summaries: some shown in the e-mail (are they true
    to the source?) and some hidden by the checks (were they hidden for nothing?). Country and dimension: stories of the
    SJF top 80. Flags: random kept stories, so a flag the system never raised can still be found missing."""
    import bench
    import golden
    have = {golden.row_id(r) for t in ("summary", "country", "dimension", "flags") for r in golden.load(t, version)}
    rows = []

    def add(task, d, origin, said, **extra):
        row = dict(task=task, week=str(monday), item_id=d["item_id"], url=d["url"], origin=origin, system_said=said,
                   title=d.get("title"), original_title=d.get("original_title"), **extra)
        if golden.row_id(row) not in have:
            rows.append(row)
    kept = [d for d in decisions.values() if d["route"] == "keep"]
    shown = [d for d in kept if bench.summary_shown(d)]
    hidden = [d for d in kept if not bench.summary_shown(d) and (d.get("draft_shown") or {}).get("summary_vi")]
    for group, origin, n in ((shown, "shown", SHEET_QUOTA["summary_shown"]), (hidden, "hidden", SHEET_QUOTA["summary_hidden"])):
        for d in rng.sample(group, min(n, len(group))):
            add("summary", d, origin, origin, summary=d["draft_shown"]["summary_vi"], problems=d.get("problems") or [])
    top = [decisions[i] for i in manifest["rankings"].get("SJF", [])[:80] if i in decisions]
    for d in rng.sample(top, min(SHEET_QUOTA["country_dimension"], len(top))):
        add("country", d, "kept_top80", d.get("country") or "unknown", country_basis=d.get("country_basis"))
        add("dimension", d, "kept_top80", d.get("dimension") or "unknown")
    for d in rng.sample(kept, min(SHEET_QUOTA["flags_random"], len(kept))):
        for name in ("undisclosed_ad", "folk_practice"):
            add("flags", d, "kept_random", "yes" if bench.system_says(name, d) else "no", flag=name)
    return rows


def violation_rows(monday, snapshot_dir, decisions, rng, version="v1"):
    """Flags and owner rules (26/11/2026): what the system flagged or excluded, plus near misses it did not, and every
    seeding drop. Rows carry `system_said` so golden can measure both precision and misses."""
    import golden
    import weekly_report as W
    have = {golden.row_id(r) for t in ("flags", "rules") for r in golden.load(t, version)}
    rows = []

    def add(task, name, d, said, origin):
        row = dict(task=task, week=str(monday), item_id=d["item_id"], url=d["url"], origin=origin, system_said=said,
                   title=d.get("title"), original_title=d.get("original_title"), route_reason=d.get("route_reason"))
        row["flag" if task == "flags" else "rule"] = name
        if golden.row_id(row) not in have:
            rows.append(row)
    decided = list(decisions.values())
    answers = lambda d, k: (d.get("answers") or {}).get(k, 0) if isinstance(d.get("answers"), dict) else 0
    flagged = lambda d, text: any(text in f for f in d.get("flags") or [])
    ad_yes = [d for d in decided if flagged(d, "quảng cáo trá hình")]
    ad_near = [d for d in decided if d["route"] == "keep" and not flagged(d, "quảng cáo trá hình")
               and (0.4 <= answers(d, "undisclosed_ad") < 0.7 or (answers(d, "undisclosed_ad") >= 0.7 and answers(d, "promotes_for_gain") < 0.2))]
    folk_yes = [d for d in decided if flagged(d, "kiêng cữ dân gian")]
    folk_near = [d for d in decided if d["route"] == "keep" and 0.4 <= answers(d, "folk_practice") < 0.7]
    for d in rng.sample(ad_yes, min(8, len(ad_yes))):
        add("flags", "undisclosed_ad", d, "yes", "flagged")
    for d in rng.sample(ad_near, min(4, len(ad_near))):
        add("flags", "undisclosed_ad", d, "no", "near")
    for d in rng.sample(folk_yes, min(5, len(folk_yes))):
        add("flags", "folk_practice", d, "yes", "flagged")
    for d in rng.sample(folk_near, min(2, len(folk_near))):
        add("flags", "folk_practice", d, "no", "near")
    for d in decided:
        if d["route_reason"] == "Jev: thuộc trường hợp loại trừ":
            add("rules", "workplace_rights" if answers(d, "workplace_rights") >= 0.85 else "cosmetic_surgery", d, "yes", "excluded")
    near = [(n, d) for d in decided if d["route_reason"] != "Jev: thuộc trường hợp loại trừ"
            for n in ("workplace_rights", "cosmetic_surgery") if 0.5 <= answers(d, n) < 0.85]
    for n, d in rng.sample(near, min(3, len(near))):
        add("rules", n, d, "no", "near")
    records = read_jsonl(Path(snapshot_dir) / f"items-{monday}_{monday + timedelta(days=6)}.jsonl")
    seeded = W.seeding(records)
    for r in records:
        if r["url"] in seeded:
            add("rules", "seeding", dict(item_id=W.item_id(r), url=r["url"], title=None, original_title=r.get("title"),
                                         route_reason="seeding"), "yes", "seeding")
    return rows


def independent_rows(monday, folder, snapshot_dir, decisions, manifest, labelled, rng):
    """Samples the system did not choose (26/11/2026), so that kept-wrongly and merge recall are not measured only on
    the system's own picks: kept stories by keyword tier, near-miss stage-3 pairs, same-country pairs in the top 25."""
    import bench
    import screen
    import weekly_report as W
    from jev import Jev
    rows = []
    snapshot = read_jsonl(Path(snapshot_dir) / f"items-{monday}_{monday + timedelta(days=6)}.jsonl")
    tier = {r["url"]: r.get("relevance_hint") or "unknown" for r in snapshot}
    kept = defaultdict(list)
    for i, d in decisions.items():
        if d["route"] == "keep" and i not in labelled:
            kept[tier.get(d["url"], "unknown")].append(i)
    for level, n in SHEET_QUOTA["kept_random"].items():
        for i in rng.sample(kept[level], min(n, len(kept[level]))):
            d = decisions[i]
            rows.append(dict(task="scope", origin="kept_random", relevance_hint=level, week=str(monday), item_id=i, url=d["url"],
                             title=d.get("title"), original_title=d.get("original_title"), route=d["route"],
                             route_reason=d["route_reason"]))
    # near misses: stage-3 candidates Jev answered below the merge threshold (answers read from the cache, never asked)
    blocklist = W.load_blocklist()
    seeded = W.seeding(snapshot)
    usable = [r for r in snapshot if not W.blocked(r["url"], blocklist) and r["url"] not in seeded and r.get("kind") != "baseline"]
    story_list = W.stories(usable)
    jev, cache = bench.PinnedJev(Jev("pinned").model), screen.Cache()
    near = []
    for similarity, a, b in W.merge_candidates(story_list, social=True):
        try:
            p = screen.ask(jev, "same_event", {"item_a": a[1], "item_b": b[1]}, W.MERGE_QUESTION, cache)["same_event"]
        except Exception:  # noqa: BLE001 - not in the cache: not a near miss we can show
            continue
        if 0.5 <= p < W.MERGE_AT:
            near.append(dict(task="same_event", origin="near_miss", pair_kind="stage3", week=str(monday),
                             stories=[a[0]["story_id"], b[0]["story_id"]], jev_p=round(p, 3), similarity=round(similarity, 3),
                             text_a=" ".join(a[1].split())[:400], text_b=" ".join(b[1].split())[:400]))
    rows += rng.sample(near, min(SHEET_QUOTA["near_miss"], len(near)))
    # same country in the official top 25, drawn without looking at whether the system merged or demoted them
    # (26/11/2026: leaving out the demoted pairs made the top-25 recall look worse than it is)
    top = [decisions[i] for i in manifest["rankings"].get("SJF", [])[:25] if i in decisions]
    pairs = [(x, y) for k, x in enumerate(top) for y in top[k + 1:]
             if x.get("country") and x.get("country") == y.get("country")]
    for x, y in rng.sample(pairs, min(SHEET_QUOTA["top25_country"], len(pairs))):
        rows.append(dict(task="same_event", origin="top25_country", pair_kind="cross_language" if x.get("original_title") and
                         y.get("original_title") and _lang(x) != _lang(y) else "same_country", week=str(monday),
                         stories=[x["story_id"], y["story_id"]], text_a=f"{x.get('title')} | {x.get('original_title')} | {x['url']}",
                         text_b=f"{y.get('title')} | {y.get('original_title')} | {y['url']}"))
    return rows


def _lang(decision):
    """Rough script of the original title (enough to tell cross-language pairs apart)."""
    title = decision.get("original_title") or ""
    for name, lo, hi in (("ko", 0xAC00, 0xD7A3), ("ja", 0x3040, 0x30FF), ("zh", 0x4E00, 0x9FFF), ("th", 0x0E00, 0x0E7F),
                         ("ar", 0x0600, 0x06FF), ("he", 0x0590, 0x05FF), ("ru", 0x0400, 0x04FF)):
        if any(lo <= ord(c) <= hi for c in title):
            return name
    return "latin"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--week", type=date.fromisoformat, required=True, help="Monday of the report week")
    parser.add_argument("--report-dir", type=Path, default=ROOT / "reports" / "weekly")
    parser.add_argument("--snapshot-dir", type=Path, default=ROOT / "data" / "weekly")
    parser.add_argument("--no-sheet", action="store_true")
    args = parser.parse_args()
    if args.week.weekday():
        parser.error("--week phải là thứ Hai")
    result = sli(args.week, args.report_dir, args.snapshot_dir)
    folder = args.report_dir / str(args.week)
    (folder / "sli.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    for name, value in result.items():
        if isinstance(value, dict) and "colour" in value:
            print(f"{name:18} {str(value['colour']):5} {json.dumps(value['value'], ensure_ascii=False)[:120]}")
    print("eligible:", result["eligible"], "| worst:", result["worst"])
    if not args.no_sheet:
        rows = sheet(args.week, args.report_dir, args.snapshot_dir)
        path = ROOT / "data" / "golden" / "sheets" / f"{args.week}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        print(len(rows), "dòng phiếu chấm →", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
