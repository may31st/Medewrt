"""Measure the multi-tier screening against the owner-reviewed labels before turning it on.

  python -X utf8 -B eval_screen.py data/labels/sample-2026-11-18.csv

For every labelled record (y/n) it gets, once, and caches:
  * the new Jev battery (screen.QUESTIONS, one request per record);
  * the old Jev classify question (jev.Jev.ask "classify", the one used until 18/11/2026);
  * Luna's classification with the report rubric (baseline.CLASSIFY_RUBRIC), used for the "luna" route.
Then every routing variant and threshold grid is evaluated offline from those answers, without new calls.
Metrics are weighted back to the store with the sample's population cells (label_sample.py), and also unweighted.
Writes data/reports/screen-eval-<date>.md and .json.
"""
import argparse
import csv
import itertools
import json
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import screen

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
LUNA_CACHE = ROOT / "data" / "luna_classify_cache.jsonl"


def env(name):
    value = os.environ.get(name, "")
    if not value and (ROOT / ".env").exists():
        for line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines():
            if line.startswith(name + "="):
                value = line.split("=", 1)[1].strip()
    return value


def luna_decisions(records):
    """{url: 'keep' | 'review' | 'reject' | 'error' | 'no_evidence'} with a small cache keyed by the evidence."""
    from baseline import CLASSIFY, CLASSIFY_RUBRIC, SPEC, evidence_for
    from luna import Luna, ModelError
    cache = {}
    if LUNA_CACHE.exists():
        for line in LUNA_CACHE.read_text(encoding="utf-8").split("\n"):
            if not line.strip():
                continue
            row = json.loads(line)
            cache[row["key"]] = row["decision"]
    luna = Luna(env("OPENAI_API_KEY"), max_calls=1000)

    def one(record):
        text, level = evidence_for(record)
        if not text:
            return record["url"], "no_evidence"
        key = screen.key_for(SPEC, {"kind": record["kind"], "evidence": text}, "luna-classify")
        if key not in cache:
            try:
                decision = luna.ask("classify", CLASSIFY_RUBRIC, {"evidence": text, "kind": record["kind"]}, CLASSIFY)
            except ModelError:
                return record["url"], "error"
            cache[key] = decision.get("disposition") or ("keep" if decision["scopes"] else "reject")
            with LUNA_CACHE.open("a", encoding="utf-8") as out:
                out.write(json.dumps(dict(key=key, decision=cache[key]), ensure_ascii=False) + "\n")
        return record["url"], cache[key]

    with ThreadPoolExecutor(max_workers=6) as pool:
        result = dict(pool.map(one, records))
    return result, luna.calls


OLD_CACHE = ROOT / "data" / "jev_old_classify_cache.json"


def old_jev(jev, records):
    """The classify question used until 18/11/2026, cached by URL + evidence so reruns cost nothing."""
    from auto_audit import judge
    from baseline import evidence_for
    cache = json.loads(OLD_CACHE.read_text(encoding="utf-8")) if OLD_CACHE.exists() else {}

    def one(record):
        key = screen.key_for(jev.model, evidence_for(record), "old-classify")
        if key not in cache:
            cache[key] = judge(jev, record)[0]
        return record["url"], cache[key]

    with ThreadPoolExecutor(max_workers=8) as pool:
        result = dict(pool.map(one, records))
    OLD_CACHE.write_text(json.dumps(cache), encoding="utf-8")
    return result


def metrics(rows, decide):
    """rows: dicts with label (bool), weight; decide(row) -> True keep / False drop. Weighted and raw."""
    out = {}
    for name, weight in (("raw", lambda r: 1.0), ("weighted", lambda r: r["weight"])):
        tp = sum(weight(r) for r in rows if decide(r) and r["label"])
        fp = sum(weight(r) for r in rows if decide(r) and not r["label"])
        fn = sum(weight(r) for r in rows if not decide(r) and r["label"])
        tn = sum(weight(r) for r in rows if not decide(r) and not r["label"])
        precision = tp / (tp + fp) if tp + fp else None
        recall = tp / (tp + fn) if tp + fn else None
        f1 = 2 * precision * recall / (precision + recall) if precision and recall else None
        out[name] = dict(precision=precision, recall=recall, f1=f1, accuracy=(tp + tn) / (tp + fp + fn + tn))
    return out


def pct(x):
    return "" if x is None else f"{x:.0%}"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("labels", type=Path)
    parser.add_argument("--items", type=Path, default=ROOT / "data" / "items.jsonl")
    args = parser.parse_args()
    from jev import Jev
    items = {json.loads(line)["url"]: json.loads(line) for line in args.items.open(encoding="utf-8")}
    with args.labels.open(encoding="utf-8-sig", newline="") as handle:
        labelled = [r for r in csv.DictReader(handle) if r["label_relevant"].strip().lower() in {"y", "n"}
                    and r["url"] in items]
    population = json.loads(args.labels.with_suffix(".population.json").read_text(encoding="utf-8"))
    cells = Counter((r["group"], r["relevance_hint"]) for r in labelled)
    records = [items[r["url"]] for r in labelled]

    jev = Jev(env("TYPESAFE_API_KEY"), max_calls=2000)
    judged = screen.judge_all(jev, records)
    battery_calls = [c for c in jev.calls if c["stage"] == "screen"]
    old = old_jev(jev, records)
    old_calls = [c for c in jev.calls if c["stage"] == "classify"]
    luna, luna_calls = luna_decisions(records)

    rows = []
    for label_row, record in zip(labelled, records):
        rows.append(dict(url=record["url"], label=label_row["label_relevant"].strip().lower() == "y",
                         weight=population.get(f"{label_row['group']}|{label_row['relevance_hint']}", 0)
                         / cells[(label_row["group"], label_row["relevance_hint"])],
                         tier=record.get("relevance_hint"), parent=record.get("parent_relevance_hint"),
                         record=record, judged=judged[record["url"]], old=old[record["url"]],
                         luna=luna[record["url"]], kind=record.get("kind")))

    def tier_of(r):
        return "medium" if r["tier"] == "low" and r["parent"] == "high" else r["tier"]

    def luna_keep(r):
        return r["luna"] in {"keep", "review"}  # review ends up in the file with a "Cần kiểm tra" flag

    def new_route(t):
        def decide(r):
            route, _ = screen.route(r["record"], r["judged"], t)
            return route == "keep" or (route == "luna" and luna_keep(r))
        return decide

    def old_plan(r):
        tier = tier_of(r)
        if tier == "high":
            return True
        if tier == "low":
            return False
        return r["old"] == "keep" or (r["old"] in {"uncertain", "error"} and luna_keep(r))

    def new_battery_old_routing(r):
        tier = tier_of(r)
        if tier == "high":
            return True
        if tier == "low":
            return False
        route, _ = screen.route(r["record"], r["judged"], screen.THRESHOLDS)
        return route == "keep" or (route == "luna" and luna_keep(r))

    def needs_luna(name, r):
        tier = tier_of(r)
        if name.startswith("D"):
            return True
        if name.startswith("C"):
            return tier == "medium" and r["old"] in {"uncertain", "error"}
        if name.startswith("F"):
            return tier == "medium" and screen.route(r["record"], r["judged"], screen.THRESHOLDS)[0] == "luna"
        if name.startswith("E"):
            return screen.route(r["record"], r["judged"], screen.THRESHOLDS)[0] == "luna"
        return False

    variants = {
        "A · rules: high only": lambda r: tier_of(r) == "high",
        "B · rules: high + medium": lambda r: tier_of(r) in {"high", "medium"},
        "C · kế hoạch trước: high vào thẳng, medium → Jev cũ (chưa chắc → Luna), low loại": old_plan,
        "D · Luna phân loại mọi mục": luna_keep,
        "E · Jev mới, ngưỡng khởi điểm": new_route(screen.THRESHOLDS),
        "F · Jev mới chỉ cho medium (định tuyến như C)": new_battery_old_routing,
    }
    evidence_rows = [r for r in rows if r["judged"]["evidence"] != "none"]
    results = {name: metrics(evidence_rows, fn) for name, fn in variants.items()}
    luna_load = {name: sum(needs_luna(name, r) for r in evidence_rows) for name in variants}

    def route_counts(t):
        return Counter(screen.route(r["record"], r["judged"], t)[0] for r in rows)

    # Threshold grid, evaluated offline. Objective: weighted F1, then fewer Luna calls.
    grid = []
    for keep, drop, high_drop, high_ex, low_keep in itertools.product(
            (0.5, 0.6, 0.7, 0.8), (0.2, 0.3, 0.4), (0.05, 0.15, 0.3), (0.7, 0.85, 0.95), (0.7, 0.85, 0.95)):
        if drop >= keep:
            continue
        t = dict(screen.THRESHOLDS, keep=keep, drop=drop, high_drop_scope=high_drop, high_exclude=high_ex, low_keep=low_keep)
        m = metrics(evidence_rows, new_route(t))["weighted"]
        grid.append(dict(t=t, **m, luna=route_counts(t)["luna"]))
    grid.sort(key=lambda g: (-(g["f1"] or 0), g["luna"]))
    best = grid[0]

    old_counts = Counter(r["old"] for r in rows)
    decided_old = [r for r in rows if r["old"] in {"keep", "reject"}]
    old_agree = sum((r["old"] == "keep") == r["label"] for r in decided_old) / len(decided_old) if decided_old else None

    def battery_alone(r):
        a = r["judged"]["answers"]
        return bool(a) and screen.scope_p(a) >= 0.5 and screen.exclusion_p(a) < 0.5
    judged_rows = [r for r in rows if r["judged"]["answers"]]
    new_agree = sum(battery_alone(r) == r["label"] for r in judged_rows) / len(judged_rows) if judged_rows else None
    uncertain_new = sum(0.3 < screen.scope_p(r["judged"]["answers"]) < 0.7 for r in judged_rows)

    def tokens(calls):
        values = sorted(c["usage"].get("input_tokens", 0) for c in calls if c.get("usage"))
        return values[len(values) // 2] if values else None

    def ms(calls):
        values = sorted(c["elapsed_ms"] for c in calls if c.get("elapsed_ms") is not None)
        return values[len(values) // 2] if values else None

    def usd(calls):
        return round(sum(c.get("estimated_usd") or 0 for c in calls), 6)

    by_tier = {}
    for tier in ("high", "medium", "low"):
        subset = [r for r in evidence_rows if tier_of(r) == tier]
        by_tier[tier] = dict(n=len(subset), on_topic=sum(r["label"] for r in subset),
                             new=metrics(subset, new_route(best["t"]))["raw"],
                             routes=dict(Counter(screen.route(r["record"], r["judged"], best["t"])[0] for r in subset)))

    errors = [dict(url=r["url"], tier=r["tier"], label=r["label"], title=(r["record"].get("title") or "")[:120],
                   scope=round(screen.scope_p(r["judged"]["answers"]), 2) if r["judged"]["answers"] else None,
                   exclude=round(screen.exclusion_p(r["judged"]["answers"]), 2) if r["judged"]["answers"] else None,
                   route=screen.route(r["record"], r["judged"], best["t"])[0], luna=r["luna"])
              for r in evidence_rows if new_route(best["t"])(r) != r["label"]]
    no_evidence = dict(n=len(rows) - len(evidence_rows), on_topic=sum(r["label"] for r in rows if r["judged"]["evidence"] == "none"))

    summary = dict(date=str(date.today()), labels=str(args.labels.name), rows=len(rows),
                   on_topic=sum(r["label"] for r in rows),
                   evidence=dict(Counter(r["judged"]["evidence"] for r in rows)),
                   variants=results, luna_load=luna_load, no_evidence=no_evidence, best_thresholds=best["t"], best=dict((k, best[k]) for k in ("precision", "recall", "f1", "luna")),
                   default_routes=dict(route_counts(screen.THRESHOLDS)), best_routes=dict(route_counts(best["t"])),
                   by_tier=by_tier, old_jev=dict(counts=dict(old_counts), agreement_decided=old_agree),
                   new_jev=dict(agreement=new_agree, judged=len(judged_rows), uncertain_scope=uncertain_new),
                   luna=dict(Counter(r["luna"] for r in rows)),
                   cost=dict(battery_usd=usd(battery_calls), battery_tokens_median=tokens(battery_calls),
                             battery_ms_median=ms(battery_calls), battery_calls=len(battery_calls),
                             old_usd=usd(old_calls), old_tokens_median=tokens(old_calls), old_ms_median=ms(old_calls),
                             luna_usd=usd(luna_calls), luna_calls=len(luna_calls), luna_ms_median=ms(luna_calls)),
                   grid_top=[dict(t={k: g["t"][k] for k in ("keep", "drop", "high_drop_scope", "high_exclude", "low_keep")},
                                  precision=g["precision"], recall=g["recall"], f1=g["f1"], luna=g["luna"]) for g in grid[:10]],
                   errors=errors)
    out = ROOT / "data" / "reports" / f"screen-eval-{date.today()}"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")

    lines = [f"# Đo sàng lọc nhiều tầng · {date.today()}", "",
             f"Nhãn: `{args.labels.name}`, {len(rows)} dòng có y/n, {summary['on_topic']} đúng chủ đề. "
             f"Bằng chứng gửi mô hình: {summary['evidence']}.", "",
             f"So trên {len(evidence_rows)} mục có bằng chứng; {no_evidence['n']} mục không có bằng chứng "
             f"({no_evidence['on_topic']} đúng chủ đề) không mô hình nào xét được nên để riêng.", "",
             "| Phương án | Độ chính xác (quy về kho) | Độ phủ (quy về kho) | F1 | Độ chính xác (mẫu) | Độ phủ (mẫu) | Lần gọi Luna |",
             "|---|---:|---:|---:|---:|---:|---:|"]
    for name, m in results.items():
        lines.append(f"| {name} | {pct(m['weighted']['precision'])} | {pct(m['weighted']['recall'])} | "
                     f"{pct(m['weighted']['f1'])} | {pct(m['raw']['precision'])} | {pct(m['raw']['recall'])} | {luna_load[name]} |")
    lines += ["", f"Ngưỡng tốt nhất trên lưới ({len(grid)} tổ hợp, F1 quy về kho, hòa thì ít lần gọi Luna hơn): "
              f"`{ {k: best['t'][k] for k in ('keep', 'drop', 'high_drop_scope', 'high_exclude', 'low_keep')} }` → "
              f"độ chính xác {pct(best['precision'])}, độ phủ {pct(best['recall'])}, F1 {pct(best['f1'])}, "
              f"{best['luna']} mục chuyển Luna.", "",
              f"Tuyến với ngưỡng khởi điểm: {summary['default_routes']}; với ngưỡng tốt nhất: {summary['best_routes']}.", "",
              "| Tầng | n | Đúng chủ đề | Độ chính xác | Độ phủ | Tuyến |", "|---|---:|---:|---:|---:|---|"]
    for tier, v in by_tier.items():
        lines.append(f"| {tier} | {v['n']} | {v['on_topic']} | {pct(v['new']['precision'])} | {pct(v['new']['recall'])} | {v['routes']} |")
    c = summary["cost"]
    lines += ["", f"Jev cũ (câu phân loại): {dict(old_counts)}, khớp nhãn trên mục đã quyết {pct(old_agree)}.",
              f"Jev mới, dùng riêng (phạm vi ≥ 0,5 và không loại trừ): khớp nhãn {pct(new_agree)} trên {len(judged_rows)} mục; "
              f"{uncertain_new} mục có phạm vi trong vùng 0,3–0,7.", "",
              f"Chi phí: bộ câu hỏi mới ${c['battery_usd']} cho {c['battery_calls']} lần gọi, trung vị {c['battery_tokens_median']} "
              f"token và {c['battery_ms_median']} ms mỗi lần; Jev cũ ${c['old_usd']}, trung vị {c['old_tokens_median']} token, "
              f"{c['old_ms_median']} ms; Luna ${c['luna_usd']} cho {c['luna_calls']} lần, trung vị {c['luna_ms_median']} ms.", "",
              f"Mục sai với ngưỡng tốt nhất ({len(errors)}):", ""]
    for e in errors:
        lines.append(f"- [{e['tier']}] nhãn {'y' if e['label'] else 'n'} · phạm vi {e['scope']} · loại trừ {e['exclude']} · "
                     f"{e['route']} · Luna {e['luna']} · {e['title']}")
    out.with_suffix(".md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines[:20]))
    print("->", out.with_suffix(".md"))


if __name__ == "__main__":
    main()
