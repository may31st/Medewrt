"""Automatic weekly quality audit, so no one has to label data on every run.

Labels by people are a calibration, not a weekly chore:
  * once, to check the rules and to check the automatic judge (`calibrate` against a labelled CSV);
  * again only when an alert below fires, or when the rules change.

Every weekly run (`weekly`, called by run_weekly.ps1 after the snapshot):
  1. Distribution check, no model: share of high / medium / low and of country confidence per source group,
     compared with the mean of the previous 4 weeks. A jump of more than 15 points is an alert (a route broke,
     a feed changed layout, a query started returning noise).
  2. Judge check, with Jev: a stratified sample (default 36: a third per relevance level) is classified by Jev with
     the report rubric (baseline.CLASSIFY_RUBRIC). Evidence follows the pipeline's permission rule
     (baseline.evidence_for): the title always, the excerpt only for records with model_input_allowed.
     It runs on its own when data/audit_calibration.json exists, agreement with the labels is at least 0.8, and the
     calibration used the current rubric version (baseline.SPEC); otherwise the week runs step 1 only.
     Alert bands come from the calibrated keep-rates (a judge that keeps half of the on-topic titles is normal):
        high   keep-rate more than 0.25 below its calibrated value -> rules let noise in
        low    keep-rate more than 0.25 above its calibrated value -> rules drop on-topic items
     A level needs at least 8 decided samples before it can raise an alert.
  3. A report data/reports/audit-<week>.md and one line in data/audit_history.jsonl.
Cost: Jev bills input tokens only (~$0.042 per million); 36 titles cost well under one cent.

Calibration history
  18/11/2026, rubric v2 (services/products/practice only): agreement 66% and unstable between runs -> not used.
  18/11/2026, rubric v3 (postpartum research also on topic, decision of the report owner): agreement 81-82% in two
  runs, precision 100%, recall ~55% on titles (Jev is cautious with titles, exact with excerpts) -> used.
  18/11/2026, rubric v4 + owner-reviewed labels (13 borderline rows decided by the report owner): agreement 84.5-85.5%
  in two runs, precision 100%, recall 61-62%; keep-rates high 0.44, medium 0.33-0.34, low 0.00 -> used.
  Re-run `calibrate` whenever the rubric, the labels or the model-input permissions change.
"""
import argparse
import csv
import json
import random
import statistics
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
DRIFT = 0.15
MIN_AGREEMENT, MARGIN, MIN_DECIDED = 0.8, 0.25, 8
def _rubric():
    from baseline import CLASSIFY_RUBRIC  # the same definition the report uses
    return CLASSIFY_RUBRIC


def evidence(record):
    from baseline import evidence_for
    return evidence_for(record)


def judge(jev, record):
    """'keep', 'reject', 'uncertain' or 'no_evidence'."""
    from jev import Uncertain
    from luna import ModelError
    text, level = evidence(record)
    if not text:
        return "no_evidence", level
    try:
        decision = jev.ask("classify", _rubric(), {"evidence": text, "kind": record.get("kind")}, None)
    except Uncertain:
        return "uncertain", level
    except ModelError:
        return "error", level
    return ("keep" if decision["scopes"] else "reject"), level


def sample(records, size, seed):
    rng = random.Random(seed)
    per_level = max(1, size // 3)
    picked = []
    for level in ("high", "medium", "low"):
        pool = [r for r in records if r.get("relevance_hint") == level and evidence(r)[0]]
        picked += rng.sample(pool, min(per_level, len(pool)))
    return picked


def distribution(records):
    out = defaultdict(Counter)
    for record in records:
        for group in record.get("group") or ["?"]:
            out[group][f"rel:{record.get('relevance_hint')}"] += 1
            out[group][f"country:{record.get('country_confidence') or 'none'}"] += 1
            out[group]["n"] += 1
    return {g: {k: round(v / c["n"], 3) for k, v in c.items() if k != "n"} | {"n": c["n"]} for g, c in out.items()}


def drift_alerts(current, history):
    alerts = []
    previous = [h["distribution"] for h in history[-4:] if h.get("distribution")]
    for group, shares in current.items():
        for key, value in shares.items():
            if key == "n":
                continue
            past = [p.get(group, {}).get(key) for p in previous if p.get(group, {}).get(key) is not None]
            if len(past) >= 2 and abs(value - statistics.mean(past)) > DRIFT:
                alerts.append(f"{group}: {key} {value:.0%} (4 tuần trước trung bình {statistics.mean(past):.0%})")
    return alerts


def _pct(value):
    return "" if value is None else f"{value:.0%}"


def keep_rates(results):
    rates = {}
    for level in ("high", "medium", "low"):
        decided = [r for r in results if r["hint"] == level and r["verdict"] in {"keep", "reject"}]
        rates[level] = round(sum(r["verdict"] == "keep" for r in decided) / len(decided), 2) if decided else None
    return rates


def weekly(snapshot, size, seed, jev, history_path, report_dir, calibration=None):
    records = [json.loads(line) for line in snapshot.read_text(encoding="utf-8").split("\n") if line.strip()]
    history = ([json.loads(line) for line in history_path.read_text(encoding="utf-8").split("\n") if line.strip()]
               if history_path.exists() else [])
    week = snapshot.stem.removeprefix("items-")
    history = [h for h in history if h.get("week") != week]  # a rerun of a week replaces that week's line
    dist = distribution(records)
    alerts = drift_alerts(dist, history)
    volumes = [h["records"] for h in history[-4:]]
    if len(volumes) >= 2 and len(records) < 0.5 * statistics.mean(volumes):
        alerts.append(f"Snapshot chỉ có {len(records)} bản ghi, dưới một nửa trung bình 4 tuần trước ({statistics.mean(volumes):.0f})")
    results = []
    if jev:
        for record in sample(records, size, seed):
            verdict, level = judge(jev, record)
            results.append(dict(url=record["url"], hint=record.get("relevance_hint"), verdict=verdict, evidence=level))
    rates = keep_rates(results)
    band = thresholds(calibration)
    decided = Counter(r["hint"] for r in results if r["verdict"] in {"keep", "reject"})
    if band and rates.get("high") is not None and decided["high"] >= MIN_DECIDED and rates["high"] < band["high_min"]:
        alerts.append(f"Jev giữ {rates['high']:.0%} mục high (ngưỡng {band['high_min']:.0%}): luật đang cho nhiễu lọt vào")
    if band and rates.get("low") is not None and decided["low"] >= MIN_DECIDED and rates["low"] > band["low_max"]:
        alerts.append(f"Jev giữ {rates['low']:.0%} mục low (ngưỡng {band['low_max']:.0%}): luật đang bỏ sót bài đúng chủ đề")
    cost = round(sum(c.get("estimated_usd") or 0 for c in (jev.calls if jev else [])), 6)
    entry = dict(week=week, audited_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 records=len(records), sample=len(results), verdicts=dict(Counter(r["verdict"] for r in results)),
                 keep_rates=rates, alerts=alerts, cost_usd=cost, distribution=dist)
    history_path.write_text("".join(json.dumps(h, ensure_ascii=False) + "\n" for h in history + [entry]), encoding="utf-8")
    report_dir.mkdir(parents=True, exist_ok=True)
    path = report_dir / f"audit-{entry['week']}.md"
    lines = [f"# Tự kiểm chất lượng · tuần {entry['week']}", "",
             "**Cảnh báo:** " + ("không có" if not alerts else ""), *[f"- {a}" for a in alerts], "",
             f"Snapshot {len(records)} bản ghi. Jev chấm {len(results)} mẫu, chi phí ước tính ${cost}.", "",
             "| Mức | Jev giữ | Ngưỡng |", "|---|---:|---|",
             f"| high | {_pct(rates['high'])} | {'≥ ' + _pct(band['high_min']) if band else ''} |",
             f"| medium | {_pct(rates['medium'])} | theo dõi |",
             f"| low | {_pct(rates['low'])} | {'≤ ' + _pct(band['low_max']) if band else ''} |", "",
             f"Kết quả Jev: {dict(Counter(r['verdict'] for r in results)) or 'không chạy (chưa có hiệu chỉnh đạt yêu cầu, xem data/audit_calibration.json)'}.",
             "Bằng chứng gửi Jev theo cùng quy tắc với quy trình báo cáo: tiêu đề, và trích đoạn chỉ khi nguồn cho phép."]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("audit", entry["week"], "alerts", len(alerts), "->", path)
    return entry


def calibrate(labels, items, jev, out_path):
    """Agreement of Jev with human labels, and Jev's keep-rate per relevance level, saved for the weekly audit."""
    rows = [r for r in csv.DictReader(labels.open(encoding="utf-8-sig", newline=""))
            if r["label_relevant"].strip().lower() in {"y", "n"} and r["url"] in items]
    results = []
    for row in rows:
        record = items[row["url"]]
        verdict, level = judge(jev, record)
        results.append(dict(verdict=verdict, label=row["label_relevant"].strip().lower(), evidence=level,
                            hint=record.get("relevance_hint")))
    decided = [r for r in results if r["verdict"] in {"keep", "reject"}]
    agree = sum((r["verdict"] == "keep") == (r["label"] == "y") for r in decided)
    keep_y = sum(r["verdict"] == "keep" and r["label"] == "y" for r in decided)
    kept = sum(r["verdict"] == "keep" for r in decided)
    positives = sum(r["label"] == "y" for r in decided)
    calibration = dict(calibrated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), labels=str(labels.name),
                       rows=len(rows), decided=len(decided), agreement=round(agree / len(decided), 3) if decided else None,
                       precision=round(keep_y / kept, 3) if kept else None,
                       recall=round(keep_y / positives, 3) if positives else None,
                       keep_rates=keep_rates(results), undecided=dict(Counter(r["verdict"] for r in results
                                                                              if r["verdict"] not in {"keep", "reject"})),
                       cost_usd=round(sum(c.get("estimated_usd") or 0 for c in jev.calls), 6))
    from baseline import SPEC
    calibration["rubric"] = SPEC
    out_path.write_text(json.dumps(calibration, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(calibration, ensure_ascii=False))
    return calibration


def thresholds(calibration):
    """Alert bands around the calibrated keep-rates; None when the judge is not good enough to use."""
    if not calibration or (calibration.get("agreement") or 0) < MIN_AGREEMENT:
        return None
    rates = calibration["keep_rates"]
    return dict(high_min=round(max(0.0, (rates.get("high") or 0) - MARGIN), 2),
                low_max=round(min(1.0, (rates.get("low") or 0) + MARGIN), 2))


def main():
    import os
    import collect  # noqa: F401  (loads .env for BC53_* names)
    from jev import Jev
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["weekly", "calibrate"])
    parser.add_argument("path", type=Path, help="weekly: snapshot .jsonl · calibrate: labelled .csv")
    parser.add_argument("--items", type=Path, default=ROOT / "data" / "items.jsonl")
    parser.add_argument("--size", type=int, default=36)
    parser.add_argument("--seed", type=int, default=11)
    parser.add_argument("--no-jev", action="store_true", help="weekly: skip the Jev sample even when calibrated")
    args = parser.parse_args()
    key = os.environ.get("TYPESAFE_API_KEY") or next(
        (line.split("=", 1)[1].strip() for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines()
         if line.startswith("TYPESAFE_API_KEY=")), "")
    calibration_path = ROOT / "data" / "audit_calibration.json"
    calibration = json.loads(calibration_path.read_text(encoding="utf-8")) if calibration_path.exists() else None
    # Weekly: Jev judges only when a calibration exists, reached the agreement bar, and used the current rubric.
    from baseline import SPEC
    usable = thresholds(calibration) is not None and calibration.get("rubric") == SPEC
    jev = Jev(key, max_calls=400) if key and (args.action == "calibrate" or (usable and not args.no_jev)) else None
    if args.action == "calibrate":
        if not jev:
            raise SystemExit("TYPESAFE_API_KEY missing")
        items = {json.loads(line)["url"]: json.loads(line) for line in args.items.open(encoding="utf-8")}
        calibrate(args.path, items, jev, calibration_path)
    else:
        weekly(args.path, args.size, args.seed, jev, ROOT / "data" / "audit_history.jsonl", ROOT / "data" / "reports",
               calibration if usable else None)


if __name__ == "__main__":
    main()
