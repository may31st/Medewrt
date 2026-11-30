"""Replay the scope experiment on the immutable 16–22 November development week."""

import argparse
import hashlib
import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import bench
import screen
import weekly_report as weekly
from rank_shadow_eval import frozen_stories
from scope_routing import ask_luna, first_route, review_evidence

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
WEEK = "2026-11-16"


def review_scope(lead, members, judged, luna):
    route, reason = first_route(lead, judged)
    if reason == "Jev: thuộc trường hợp loại trừ":
        return dict(route="drop", reason=reason, checked=0)
    guard = screen.scope_guard_reason(lead)
    lead_text, alternate = review_evidence(lead, members)
    if route == "keep" and judged["answers"] is not None and guard is None and lead_text:
        return dict(route="keep", reason=reason, checked=0)

    return ask_luna(luna, lead, lead_text, alternate)


def consensus_route(guard, jev_route, reviewed_route, checked, has_alternate, *, score):
    if guard:
        if not has_alternate or (reviewed_route == "drop" and checked > 1):
            return "drop"
        return "keep_flagged"
    if reviewed_route == "drop" and (jev_route != "drop" or (checked and score > screen.THRESHOLDS_V4["drop"])):
        return "keep_flagged"
    return reviewed_route


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def run(*, scope_calls=False, workers=8):
    folder = ROOT / "reports" / "weekly" / WEEK
    manifest = read_json(folder / "manifest.json")
    baseline = read_json(folder / "decisions.json")
    snapshot = next((p for p in (ROOT / "data").glob(f"weekly*/{manifest['snapshot']}")
                     if hashlib.sha256(p.read_bytes()).hexdigest() == manifest["snapshot_sha256"]), None)
    if snapshot is None:
        raise ValueError("Không tìm được snapshot khớp báo cáo đã lưu")
    stories = frozen_stories(snapshot, manifest, baseline)
    records = {weekly.item_id(row): row for row in weekly.read_jsonl(snapshot)}
    kept = {row["item_id"]: row for row in baseline if row["route"] == "keep"}
    reference = read_json(bench.BENCH / "v4-scope-guard-review" / "frozen-2026-11-16-audit.json")
    outside = {row["url"] for key in ("excluded_detail", "confirmed_not_excluded") for row in reference[key]}
    useful_file = bench.BENCH / "usefulness-audit-2026-11-16" / "ket-qua-973-tin.jsonl"
    useful = {row["item_id"] for row in weekly.read_jsonl(useful_file) if row["useful"] is True}

    config = bench.load_config("v4-scope-evidence")
    out = bench.BENCH / f"{config['name']}-frozen"
    jev_path, luna_path = bench.scope_bench_caches(out)
    jev, luna, jev_calls, luna_calls = bench.models(False, luna_path, scope_calls=scope_calls)
    with bench.configured(config):
        judged = screen.judge_all(jev, [story["lead"] for story in stories.values()], cache=screen.Cache(jev_path),
                                  workers=workers, questions=screen.SCREEN_V4)

    def audit(story):
        item = story["item_id"]
        lead = story["lead"]
        result = judged[lead["url"]]
        answers = result["answers"]
        original = kept[item]
        members = [records[i] for i in original["member_ids"]]
        raw, reason = first_route(lead, result)
        refined = review_scope(lead, members, result, luna) if answers is not None else None
        guard = screen.scope_guard_reason(lead)
        score = screen.scope_p(answers) if answers is not None else None
        hybrid = consensus_route(guard, raw, refined["route"], refined["checked"],
                                 review_evidence(lead, members)[1] is not None, score=score) if refined else "unmeasured"
        return dict(item_id=item, title=story["title"], url=lead["url"],
                    known_out=lead["url"] in outside, known_useful=item in useful,
                    guard=guard, evidence=result["evidence"],
                    previous_score=screen.scope_p(original["answers"]) if original["answers"] is not None else None,
                    score=score,
                    before_luna=raw if answers is not None else "unmeasured",
                    before_luna_reason=reason if answers is not None else result["error"], review=refined,
                    consensus_route=hybrid)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        rows = list(pool.map(audit, stories.values()))
    groups = {"all": rows, "known_out": [row for row in rows if row["known_out"]],
              "known_useful": [row for row in rows if row["known_useful"]]}
    summary = {name: {"items": len(group), "before_luna": dict(Counter(row["before_luna"] for row in group)),
                      "after_review": dict(Counter((row["review"] or {}).get("route", "unmeasured") for row in group)),
                      "consensus": dict(Counter(row["consensus_route"] for row in group))}
               for name, group in groups.items()}
    report = dict(snapshot_sha256=manifest["snapshot_sha256"], summary=summary, rows=rows,
                  scope_calls=scope_calls, pinned_misses=dict(jev=dict(jev_calls.misses), luna=dict(luna_calls.misses)),
                  statuses=dict(jev=dict(Counter(row["status"] for row in jev.calls)),
                                luna=dict(Counter(row["status"] for row in luna.calls))))
    filename = "frozen-2026-11-16.json" if scope_calls else "frozen-2026-11-16-pinned.json"
    (out / filename).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope-calls-only", action="store_true")
    args = parser.parse_args()
    report = run(scope_calls=args.scope_calls_only)
    print(json.dumps({key: report[key] for key in ("summary", "pinned_misses", "statuses")}, ensure_ascii=False, indent=2))
