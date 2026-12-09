"""Benchmark (docs/Eval Plan v2 2026-11-25.md, sections 5.3, 5.4, 9.3): rebuild golden weeks with a configuration, score each
stage against data/golden, and compare two configurations or two rankings with a pre-registered rule.

    python -X utf8 -B bench.py run     --config configs/v4-sjf.json [--split dev0] [--allow-calls]
    python -X utf8 -B bench.py compare --a v4-sjf:SJF --b v4-sjf:J3BF --test noninferior [--split dev0]
    python -X utf8 -B bench.py holes   --a v4-sjf:SJF --b v4-sjf:J3BF [--split dev0]

`run` is "pinned" by default: every Jev and Luna answer comes from the caches (data/jev_cache.jsonl, data/luna_cache.jsonl);
a missing answer is counted (`pinned_misses`) instead of being asked, so two configurations are compared on the same answers
(a Jev re-ask moves S by about +-0.03, 25/11/2026). `--allow-calls` asks the models for missing answers (costs money).

Frozen caches (01/12/2026, #429): the live caches grow with every weekly build, so a pinned run on them is not reproducible.
    python -X utf8 -B bench.py run    --config configs/X.json --caches data/bench/<baseline>/caches [--allow-calls]
    python -X utf8 -B bench.py freeze --config configs/X.json      (after a run: its caches become data/bench/X/caches)
With --caches the run reads and writes working copies in its own folder; data/*_cache.jsonl is never touched. A config
with "baseline": "<name>" is checked against data/bench/<name>/baseline.json: a pinned run whose misses differ is
"hỏng" (its numbers are not comparable).
A side `A` or `B` is `<config name>:<ranking>` (e.g. v4-sjf:J3BF compares the J3b ranking of the same run).
"""
import argparse
import json
import math
import random
import shutil
import sys
from collections import Counter, defaultdict
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import golden

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
BENCH = ROOT / "data" / "bench"
CONFIGS = ROOT / "configs"
RANKINGS = ("SJF", "J3BF", "R2F", "J4F", "A")
# Module constants read at call time (a default argument is bound at import, so it cannot be patched here).
PATCHABLE = {
    "screen.SCOPE_GUARD_ENABLED",
    "ranking_s.FLAG_PENALTY", "ranking_s.J3B_GATE", "ranking_s.J3B_PENALTY",
    "screen.FLOOR_USEFULNESS", "screen.OWNER_RULE_AT", "screen.OWNER_RULE_SOFT", "screen.OWNER_RULE_SOFT_J3B", "screen.AD_AT_V4", "screen.HIGH_REVIEW_SCOPE", "screen.AD_GAIN", "screen.POLICY_TO_MARKET",
    "weekly_report.MERGE_AT", "weekly_report.MERGE_MIN_SIMILARITY", "weekly_report.MERGE_MAX_PAIRS",
    "weekly_report.MERGE_GAP_DAYS", "weekly_report.MERGE_MIN_OPENING", "weekly_report.TIDY_SAME_AT",
    "weekly_report.VERIFY_ACCEPT", "weekly_report.VERIFY_REJECT",
    # 01/12/2026: switches of the changes made after the self-grade of week 23/11
    "weekly_report.TITLE_NAMES", "weekly_report.VERIFY_CLAIMS", "weekly_report.FALLBACK_TITLES", "weekly_report.TIDY_EVIDENCE",
    "weekly_report.JEV_ACCEPT_LOW_FIRST",
    # 09/12/2026: the subreddit country table (08/12), so its control runs from a config instead of a wrapper
    "countries.SUBREDDIT_COUNTRY",
    # 09/12/2026: country and dimension review (docs/benchmarks/2026-12-09-country-dimension-review.md)
    "countries.BODY_SINGLE", "weekly_report.REVIEW_DISPUTED", "weekly_report.RESEARCH_TO_OTHER", "weekly_report.ALT_DIMENSION", "screen.ALT_MARGIN",
}
MARGIN = {"top10": 0.05, "email": 0.10, "ndcg5": 0.03}   # non-inferiority margins (9.3)
TOP10, EMAIL = 10, 5


# ---------- configuration ----------

def load_config(path_or_name):
    path = Path(path_or_name)
    if not path.exists():
        path = CONFIGS / f"{path_or_name}.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    bad = set(config.get("patches", {})) - PATCHABLE
    if bad:
        raise ValueError("không được vá: " + ", ".join(sorted(bad)) + " (chỉ hằng số trong PATCHABLE)")
    config.setdefault("name", path.stem)
    config.setdefault("variant", "v4")
    if config.get("scope_questions", "default") not in {"default", "evidence"}:
        raise ValueError("scope_questions phải là default hoặc evidence")
    if config.get("scope_questions") == "evidence" and config["variant"] != "v4":
        raise ValueError("scope_questions=evidence chỉ hỗ trợ v4")
    return config


@contextmanager
def patched(patches):
    import importlib
    saved = []
    try:
        for dotted, value in patches.items():
            module_name, attr = dotted.rsplit(".", 1)
            module = importlib.import_module(module_name)
            saved.append((module, attr, getattr(module, attr)))
            setattr(module, attr, value)
        yield
    finally:
        for module, attr, value in reversed(saved):
            setattr(module, attr, value)


@contextmanager
def configured(config):
    import screen

    patches = dict(config.get("patches", {}))
    if config.get("scope_questions") == "evidence":
        patches["screen.SCREEN_V4"] = {**screen.SCREEN_V4, **screen.SCOPE_EVIDENCE_V4}
    if config.get("same_event_question"):  # 01/12/2026: e.g. "v3" -> screen.SAME_EVENT_V3 for stage 3 and the repeat check
        patches["weekly_report.MERGE_QUESTION"] = getattr(screen, "SAME_EVENT_" + config["same_event_question"].upper())
    with patched(patches):
        yield


# ---------- pinned models: answers only from the caches ----------

class PinnedJev:
    """Stands in for Jev: screen.ask finds cached answers first; anything else is a miss, not a call."""
    def __init__(self, model):
        self.model, self.calls, self.misses = model, [], Counter()

    def call(self, stage, state, questions):
        from luna import ModelError
        self.misses[stage] += 1
        raise ModelError("pinned: không có câu trả lời đã lưu")


class PinnedLuna:
    model = "pinned-luna"

    def __init__(self):
        self.calls, self.misses = [], Counter()

    def ask(self, stage, prompt, data, schema):
        from luna import ModelError
        self.misses[stage] += 1
        raise ModelError("pinned: không có câu trả lời đã lưu")


class ScopeJev(PinnedJev):
    def __init__(self, live):
        super().__init__(live.model)
        self.live, self.calls = live, live.calls

    def call(self, stage, state, questions):
        if stage == "screen" and set(state) == {"kind", "content"}:
            return self.live.call(stage, state, questions)
        return super().call(stage, state, questions)


class ScopeLuna(PinnedLuna):
    def __init__(self, live):
        super().__init__()
        self.live, self.calls = live, live.calls

    def ask(self, stage, prompt, data, schema):
        if stage == "classify" and set(data) == {"kind", "evidence"}:
            return self.live.ask(stage, prompt, data, schema)
        return super().ask(stage, prompt, data, schema)


def models(allow_calls, luna_cache=None, *, scope_calls=False, jev_only=False):
    import weekly_report as W
    from jev import Jev
    luna_cache = luna_cache if luna_cache is not None else ROOT / "data" / "luna_cache.jsonl"
    if jev_only:  # 01/12/2026: Jev asked for missing answers, Luna stays pinned (fill Jev cheaply, keep summaries fixed)
        import collect  # noqa: F401  (.env)
        from eval_screen import env
        inner = PinnedLuna()
        return Jev(env("TYPESAFE_API_KEY"), max_calls=8000), W.CachedModel(inner, luna_cache), None, inner
    if allow_calls or scope_calls:
        import collect  # noqa: F401  (.env)
        from eval_screen import env
        from luna import Luna
        jev = Jev(env("TYPESAFE_API_KEY"), max_calls=8000)
        luna = Luna(env("OPENAI_API_KEY"), max_calls=8000)
        if scope_calls:
            jev, luna = ScopeJev(jev), ScopeLuna(luna)
            return jev, W.CachedModel(luna, luna_cache), jev, luna
        return jev, W.CachedModel(luna, luna_cache), None, None
    jev = PinnedJev(Jev("pinned").model)
    inner = PinnedLuna()
    return jev, W.CachedModel(inner, luna_cache), jev, inner


def frozen_caches(out, source):
    """Working copies of a frozen cache folder inside the run folder (fresh each run, so reruns are identical)."""
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for name in ("jev_cache.jsonl", "luna_cache.jsonl"):
        src = Path(source) / name
        if not src.exists():
            raise FileNotFoundError(f"thiếu {src}")
        shutil.copyfile(src, out / name)
        paths.append(out / name)
    return paths


def file_digest(path):
    import hashlib
    data = Path(path).read_bytes()
    return dict(sha256=hashlib.sha256(data).hexdigest(), lines=data.count(b"\n"))


def freeze(config, version="v1"):
    """Make the last run of `config` a baseline: its caches -> data/bench/<name>/caches, plus baseline.json."""
    out = BENCH / config["name"]
    report = json.loads((out / "report.json").read_text(encoding="utf-8"))
    if report.get("pinned_misses") is None:  # 08/12/2026: an --allow-calls run records no misses to check against
        raise ValueError("lượt chạy cuối có gọi mô hình: chạy lại ghim bộ đệm (--caches, không --allow-calls) rồi mới freeze")
    target = out / "caches"
    target.mkdir(parents=True, exist_ok=True)
    digests = {}
    for name in ("jev_cache.jsonl", "luna_cache.jsonl"):
        source = out / name if (out / name).exists() else ROOT / "data" / name
        shutil.copyfile(source, target / name)
        digests[name] = file_digest(target / name)
    baseline = dict(name=config["name"], frozen_at=str(date.today()), caches=digests, split=report.get("split"),
                    pinned_misses=report.get("pinned_misses"), summary=report.get("summary"))
    (out / "baseline.json").write_text(json.dumps(baseline, ensure_ascii=False, indent=1), encoding="utf-8")
    return baseline


def pinned_check(config, report):
    """'ok' when a pinned run on a baseline's caches misses exactly what the baseline missed, else why not."""
    name = config.get("baseline")
    if not name:
        return None
    path = BENCH / name / "baseline.json"
    if not path.exists():
        return f"hỏng: chưa có mốc {name}"
    base = json.loads(path.read_text(encoding="utf-8"))
    if report.get("allow_calls") or report.get("jev_only"):
        return "ok (có gọi mô hình: câu trả lời mới ghi vào bộ đệm riêng của lượt chạy)"
    if report.get("pinned_misses") != base.get("pinned_misses"):
        return f"hỏng: lượt trượt {report.get('pinned_misses')} khác mốc {base.get('pinned_misses')}"
    return "ok"


def scope_bench_caches(out):
    """Seed the experiment from pinned answers and keep subsequent writes under its own output folder."""
    out.mkdir(parents=True, exist_ok=True)
    paths = [out / name for name in ("jev_cache.jsonl", "luna_cache.jsonl")]
    for path in paths:
        source = ROOT / "data" / path.name
        if not path.exists() and source.exists():
            shutil.copyfile(source, path)
    return paths


# ---------- run ----------

@contextmanager
def recounted_countries(on):
    """09/12/2026: snapshots keep the country fields of the day they were exported, so a change to countries.py did not
    reach the bench (the subreddit control of 08/12 changed nothing). With `recount_countries`, records read from a
    weekly snapshot get countries.attribute() again with today's rules, as the export does in production."""
    import countries
    import weekly_report as W
    if not on:
        yield
        return
    registry = json.loads((ROOT / "sources.json").read_text(encoding="utf-8-sig"))
    original = W.read_jsonl

    def read(path):
        rows = original(path)
        if Path(path).name.startswith("items-") and not Path(path).name.endswith(".manifest.json"):
            for row in rows:
                if row.get("url"):
                    ids = list(dict.fromkeys([row.get("source_id"), *(row.get("source_ids") or [])]))
                    row.update(countries.attribute(row, {key: registry[key] for key in ids if key in registry}))
        return rows
    W.read_jsonl = read
    try:
        yield
    finally:
        W.read_jsonl = original


def run(config, split="dev0", allow_calls=False, version="v1", *, scope_calls=False, caches=None, jev_only=False):
    import screen
    import weekly_report as W
    out = BENCH / config["name"]
    weeks = golden.weeks(version, split)
    cache, luna_cache = None, None
    caches = caches or config.get("caches")
    if caches:
        jev_path, luna_cache = frozen_caches(out, ROOT / caches)
        cache = screen.Cache(jev_path)
    elif config.get("scope_questions") == "evidence" or config.get("selective_scope") or scope_calls:
        jev_path, luna_cache = scope_bench_caches(out)
        cache = screen.Cache(jev_path)
    jev, luna, pinned_jev, pinned_luna = models(allow_calls, luna_cache, scope_calls=scope_calls, jev_only=jev_only)
    built = {}
    with configured(config), recounted_countries(config.get("recount_countries", False)):
        for week, info in sorted(weeks.items()):
            snapshot = ROOT / info["snapshot"]
            folder = out / week
            _, manifest = W.build(date.fromisoformat(week), jev=jev, luna=luna, out_dir=folder, history=set(),
                                  snapshot_dir=snapshot.parent, variant=config["variant"], cache=cache,
                                  selective_scope=config.get("selective_scope", False),
                                  parallel_a=config.get("parallel_a", False), sjf_only=config.get("sjf_only", False),
                                  # 08/12/2026: build()'s default is bound at import, so pass the patched floor here
                                  floor_usefulness=screen.FLOOR_USEFULNESS)
            built[week] = folder
    report = score(config["name"], built, version)
    report.update(config=config, split=split, allow_calls=allow_calls, scope_calls=scope_calls,
                  scope_call_status=dict(jev=dict(Counter(c["status"] for c in jev.calls)),
                                         luna=dict(Counter(c["status"] for c in luna.calls))) if scope_calls else None,
                  pinned_misses=(dict(jev=dict(pinned_jev.misses) if pinned_jev else "gọi thật", luna=dict(pinned_luna.misses))
                                 if pinned_luna else None), jev_only=jev_only,
                  caches=str(caches) if caches else "live (data/*_cache.jsonl: không tái lập được)")
    report["pinned_check"] = pinned_check(config, report)
    (out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    return report


# ---------- metrics ----------

def dcg(gains):
    return sum((2 ** g - 1) / math.log2(k + 2) for k, g in enumerate(gains))


def ranking_metrics(order, labels, ideal):
    """One week, one ranking: gains of the top 10 (None = no label), email/top-10 useful rates, nDCG@5, holes."""
    gains = [labels.get(i) for i in order[:TOP10]]
    known5 = [g for g in gains[:EMAIL] if g is not None]
    known10 = [g for g in gains if g is not None]
    best = dcg(sorted(ideal, reverse=True)[:EMAIL])
    return dict(gains=gains, holes=sum(g is None for g in gains),
                email=sum(g >= golden.USEFUL_AT for g in known5) / len(known5) if known5 else None,
                top10=sum(g >= golden.USEFUL_AT for g in known10) / len(known10) if known10 else None,
                ndcg5=dcg([g or 0 for g in gains[:EMAIL]]) / best if best else None)


def score(name, built, version="v1", ranking_overrides=None):
    """Score built weeks ({week: folder}) against golden. Pure apart from reading files."""
    labels = golden.useful_labels(version)
    scope = {r["item_id"]: r for r in golden.load("scope", version)}
    useful_rows = {r["item_id"]: r for r in golden.load("useful", version)}
    pairs = golden.load("same_event", version)
    per_week, totals = {}, defaultdict(Counter)
    for week, folder in built.items():
        manifest = json.loads((Path(folder) / "manifest.json").read_text(encoding="utf-8"))
        manifest["rankings"].update((ranking_overrides or {}).get(week, {}))
        decisions = json.loads((Path(folder) / "decisions.json").read_text(encoding="utf-8"))
        by_item = {d["item_id"]: d for d in decisions}
        kept = {i for i, d in by_item.items() if d["route"] == "keep"}
        ideal = [labels[i] for i in kept if i in labels]
        week_out = dict(rankings={k: ranking_metrics(manifest["rankings"][k], labels, ideal)
                                  for k in RANKINGS if k in manifest["rankings"]},
                        cost_usd=manifest.get("cost_usd"), in_file=manifest.get("in_file"), merges=manifest.get("merges"))
        if "A" in week_out["rankings"] and "ranking_a" in manifest:
            email = manifest["ranking_a"]["email"]
            measured = ranking_metrics(email, labels, ideal)
            week_out["rankings"]["A"].update(
                slots=len(email), email=measured["email"] if not measured["holes"] else None,
                ndcg5=measured["ndcg5"] if not measured["holes"] else None)
        # screening against scope labels: kept but out = kept wrongly; dropped but in = dropped wrongly
        for i, row in scope.items():
            if row.get("week") != week or i not in by_item:
                continue
            route = by_item[i]["route"]
            # 26/11/2026: rates by how the row was drawn; only kept_random / dropped are unbiased samples of the system
            group = {"kept_random": "random_kept", "luna_kept": "luna_kept"}.get(row.get("origin"), "other")
            totals["scope"]["labelled"] += 1
            totals["scope"]["dropped_in"] += route == "drop" and row["label"] == "in"
            totals["scope"]["dropped"] += route == "drop"
            if route == "keep":
                totals["scope"][group + "_n"] += 1
                totals["scope"][group + "_out"] += row["label"] == "out"
        # usefulness floor: labelled stories this run drops for low usefulness
        for i, row in useful_rows.items():
            if row.get("week") == week and i in by_item and by_item[i]["route_reason"].startswith("Ít giá trị"):
                totals["floor"]["dropped"] += 1
                totals["floor"]["lost_useful"] += int(row["label"]) >= golden.USEFUL_AT
                totals["floor"]["lost_label3"] += int(row["label"]) == 3
        # same event (26/11/2026, not circular): precision on the pairs this run merged that golden judged (origin
        # "merge"); recall on "same" pairs drawn independently (near misses, same-country top-25 pairs). A pair counts as
        # handled when both stories end up in one story (stage 3) or one is demoted as a duplicate of the other (stage 7).
        root = {d["story_id"]: d["story_id"] for d in decisions}
        for d in decisions:
            for m in d.get("merged_from") or []:
                root[m] = d["story_id"]
        item_of = {d["story_id"]: d["item_id"] for d in decisions}
        dup_of = {d["item_id"]: d.get("duplicate_of") for d in decisions}
        for p in pairs:
            if p["week"] != week or p["label"] == "unsure":
                continue
            a, b = (root.get(s, s) for s in p["stories"])
            merged = a == b
            ia, ib = item_of.get(a), item_of.get(b)
            demoted = bool(ia and ib) and (dup_of.get(ia) == ib or dup_of.get(ib) == ia or
                                           (dup_of.get(ia) is not None and dup_of.get(ia) == dup_of.get(ib)))
            se = totals["same_event"]
            if p.get("origin") == "merge":
                se["merged_judged"] += merged
                se["merged_correct"] += merged and p["label"] == "same"
            elif p["label"] == "same":
                kind = p.get("origin") or "other"
                se[kind + "_same"] += 1
                se[kind + "_found"] += merged or demoted
        # flags and rules (26/11/2026): what this run says against golden; "near" rows are stories the system did
        # not flag, so they measure misses; unsure labels are left out
        seeded = None
        for task, key in (("flags", "flag"), ("rules", "rule")):
            for row in golden.load(task, version):
                if row.get("week") != week or row["label"] == "unsure":
                    continue
                name = row[key]
                if name == "seeding":
                    if seeded is None:
                        import weekly_report as W
                        info = golden.weeks(version).get(week, {})
                        seeded = W.seeding(W.read_jsonl(ROOT / info["snapshot"])) if info.get("snapshot") else set()
                    said = row["url"] in seeded
                elif row["item_id"] not in by_item:
                    continue
                else:
                    said = system_says(name, by_item[row["item_id"]])
                c = totals[f"{task}:{name}"]
                c["said_yes"] += said
                c["said_yes_true"] += said and row["label"] == "yes"
                c["true"] += row["label"] == "yes"
                c["true_found"] += row["label"] == "yes" and said
        # summary, country, dimension (26/11/2026): what this run shows or says for the stories golden judged
        for row in golden.load("summary", version):
            if row.get("week") != week or row["item_id"] not in by_item:
                continue
            shown = summary_shown(by_item[row["item_id"]])
            c = totals["summary"]
            c["shown" if shown else "hidden"] += 1
            c[("shown_" if shown else "hidden_") + row["label"]] += 1
        for task in ("country", "dimension"):
            for row in golden.load(task, version):
                if row.get("week") != week or row["item_id"] not in by_item:
                    continue
                said = by_item[row["item_id"]].get(task) or "unknown"
                label = row["label"]
                if task == "dimension":
                    # 09/12/2026: golden `out` (owner 01/12) is the fifth dimension `other`; `accuracy4` keeps the old
                    # measure (4 dimensions, `out` rows skipped) comparable with earlier runs
                    label = "other" if label == "out" else label
                    if label != "other":
                        totals["dimension4"]["n"] += 1
                        totals["dimension4"]["right"] += said == label
                totals[task]["n"] += 1
                totals[task]["right"] += said == label
                if task == "dimension":  # 09/12/2026: right as first or as secondary dimension, and how often shown
                    alt = by_item[row["item_id"]].get("dimension_alt")
                    totals["dimension2"]["right"] += said == label or alt == label
                    totals["dimension2"]["with_alt"] += bool(alt)
                if said != label:
                    totals[task + "_errors"][f"{said}→{label}"] += 1
        week_out["regression"] = regression_checks(by_item, manifest)
        per_week[week] = week_out
    summary = {}
    for k in RANKINGS:
        rows = [w["rankings"][k] for w in per_week.values() if k in w["rankings"]]
        if rows:
            summary[k] = {m: _mean([r[m] for r in rows]) for m in ("email", "top10", "ndcg5")}
            summary[k]["holes"] = sum(r["holes"] for r in rows)
    sc = totals["scope"]
    summary["scope"] = dict(labelled=sc["labelled"],
                            kept_out_rate=_rate(sc["random_kept_out"], sc["random_kept_n"]), kept_random=sc["random_kept_n"],
                            luna_kept_out_rate=_rate(sc["luna_kept_out"], sc["luna_kept_n"]),
                            dropped_in_rate=_rate(sc["dropped_in"], sc["dropped"]), dropped_in=sc["dropped_in"], dropped=sc["dropped"])
    summary["floor"] = dict(totals["floor"])
    summary["flags_rules"] = {k: dict(precision=_rate(c["said_yes_true"], c["said_yes"]), said_yes=c["said_yes"],
                                      recall=_rate(c["true_found"], c["true"]), true=c["true"])
                              for k, c in sorted(totals.items()) if k.startswith(("flags:", "rules:"))}
    se = totals["same_event"]
    found = se["near_miss_found"] + se["top25_country_found"]
    same = se["near_miss_same"] + se["top25_country_same"]
    summary["same_event"] = dict(precision=_rate(se["merged_correct"], se["merged_judged"]), merged_judged=se["merged_judged"],
                                 recall=_rate(found, same), recall_pairs=same,
                                 recall_stage3_near_miss=_rate(se["near_miss_found"], se["near_miss_same"]),
                                 recall_top25=_rate(se["top25_country_found"], se["top25_country_same"]))
    sm = totals["summary"]
    # unfaithful_shown: shown summaries the golden calls unfaithful (must stay 0); hidden_faithful: summaries the checks
    # hid although they were true to the source (the cost of being careful)
    summary["summary"] = dict(shown=sm["shown"], hidden=sm["hidden"], unfaithful_shown=sm["shown_unfaithful"],
                              unfaithful_shown_rate=_rate(sm["shown_unfaithful"], sm["shown"]),
                              minor_shown_rate=_rate(sm["shown_minor"], sm["shown"]),
                              hidden_faithful_rate=_rate(sm["hidden_faithful"], sm["hidden"]))
    for task in ("country", "dimension"):
        summary[task] = dict(accuracy=_rate(totals[task]["right"], totals[task]["n"]), n=totals[task]["n"],
                             errors=dict(totals[task + "_errors"].most_common(8)))
    summary["dimension"]["accuracy4"] = _rate(totals["dimension4"]["right"], totals["dimension4"]["n"])
    summary["dimension"]["n4"] = totals["dimension4"]["n"]
    summary["dimension"]["accuracy_with_alt"] = _rate(totals["dimension2"]["right"], totals["dimension"]["n"])
    summary["dimension"]["alt_shown"] = totals["dimension2"]["with_alt"]
    fails = [f"{w}: {name}" for w, v in per_week.items() for name, ok in v["regression"].items() if ok is False]
    summary["regression"] = dict(failed=fails, checked=sum(ok is not None for v in per_week.values() for ok in v["regression"].values()))
    summary["cost_usd"] = round(sum(sum((v["cost_usd"] or {}).values()) for v in per_week.values()), 4)
    return dict(name=name, golden=version, weeks=per_week, summary=summary)


def summary_shown(decision):
    """Whether the summary was published, including reports created before field-level checks."""
    if "summary_published" in decision:
        return bool(decision["summary_published"])
    return bool((decision.get("draft_shown") or {}).get("summary_vi")) and not decision.get("problems")


def editorial_shadow(folder):
    """Compare routing on recorded Jev answers. No rerendering or model calls."""
    from weekly_report import jev_editorial_route

    folder = Path(folder)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    included = set(manifest["rankings"][manifest["official_ranking"]])
    decisions = json.loads((folder / "decisions.json").read_text(encoding="utf-8"))
    results = Counter()
    withheld = []
    for row in decisions:
        answers = row.get("jev_verify")
        if row["item_id"] not in included or not answers:
            continue
        results["with_answers"] += 1
        baseline = jev_editorial_route(answers, accept_low_first=False)
        candidate = jev_editorial_route(answers, accept_low_first=True)
        if baseline != candidate:
            results[f"{baseline}_to_{candidate}"] += 1
            if not summary_shown(row):
                withheld.append({"item_id": row["item_id"], "problems": row.get("problems") or []})
    return dict(week=manifest["week"], total=len(included), routing=dict(results),
                changed_currently_withheld=withheld)


def system_says(name, decision):
    """Does this run apply the flag or the owner's rule to the story? (seeding is checked on the snapshot)"""
    flags = " ".join(decision.get("flags") or [])
    if name == "undisclosed_ad":
        return "quảng cáo trá hình" in flags
    if name == "folk_practice":
        return "kiêng cữ dân gian" in flags
    if decision["route_reason"] != "Jev: thuộc trường hợp loại trừ":
        return False
    import screen
    answers = decision.get("answers") or {}
    return answers.get(name, 0) >= screen.OWNER_RULE_SOFT and answers.get(name, 0) == max(answers.get(n, 0) for n in screen.OWNER_RULES)


def regression_checks(by_item, manifest):
    """Automatic checks of golden regression rows that a rebuilt week can show (True pass, False fail, None n/a)."""
    def find(*words):
        return [i for i, d in by_item.items()
                if any(w.lower() in f"{d.get('title') or ''} {d.get('original_title') or ''}".lower() for w in words)]
    out = {}
    parking = find("phí đỗ xe")
    out["phí đỗ xe"] = None if not parking else not set(parking) & set(manifest["rankings"].get("SJF", [])[:EMAIL])
    feeding = find("bé bú đủ", "boit suffisamment")
    out["bé bú đủ"] = None if not feeding else all(by_item[i]["route_reason"] != "Jev: thuộc trường hợp loại trừ" for i in feeding)
    return out


def _mean(values):
    values = [v for v in values if v is not None]
    return round(sum(values) / len(values), 4) if values else None


def _rate(a, b):
    return round(a / b, 4) if b else None


# ---------- compare ----------

def side(spec, split):
    name, _, key = spec.partition(":")
    path = BENCH / name / "report.json"
    if not path.exists():
        raise FileNotFoundError(f"chưa chạy {name}: python -X utf8 -B bench.py run --config {name} --split {split}")
    report = json.loads(path.read_text(encoding="utf-8"))
    recorded_split = report.get("split")
    if recorded_split != split:
        raise ValueError(f"{name}: kết quả lưu thuộc tập {recorded_split or 'không rõ'}, yêu cầu tập {split}.")
    return report, key or "SJF"


def bootstrap_diff(a_weeks, b_weeks, metric, n=5000, seed=7):
    """Difference B - A of the useful rate (label >= 2) in the top 10 ("top10") or top 5 ("email"), averaged over weeks.
    26/11/2026: A's and B's labelled stories are resampled independently inside each week (rank k of A and rank k of B
    are different stories, so pairing them by rank was wrong); weeks are kept as strata."""
    limit = EMAIL if metric == "email" else TOP10
    weeks = []
    for week in sorted(set(a_weeks) & set(b_weeks)):
        ua = [int(g >= golden.USEFUL_AT) for g in a_weeks[week][:limit] if g is not None]
        ub = [int(g >= golden.USEFUL_AT) for g in b_weeks[week][:limit] if g is not None]
        if ua and ub:
            weeks.append((ua, ub))
    if not weeks:
        return None
    mean = lambda xs: sum(xs) / len(xs)
    point = mean([mean(ub) - mean(ua) for ua, ub in weeks])
    rng = random.Random(seed)
    boots = []
    for _ in range(n):
        boots.append(mean([mean([rng.choice(ub) for _ in ub]) - mean([rng.choice(ua) for _ in ua]) for ua, ub in weeks]))
    boots.sort()
    lo, hi = boots[int(0.025 * n)], boots[int(0.975 * n) - 1]
    sd = (sum((x - point) ** 2 for x in boots) / n) ** 0.5
    return dict(diff=round(point, 4), ci=[round(lo, 4), round(hi, 4)], mde=round(2.8 * sd, 4),
                n=sum(len(ua) for ua, _ in weeks), weeks=len(weeks))


def compare(a_spec, b_spec, test="noninferior", split="dev0"):
    ra, ka = side(a_spec, split)
    rb, kb = side(b_spec, split)
    gains = lambda r, k: {w: v["rankings"][k]["gains"] for w, v in r["weeks"].items() if k in v["rankings"]}
    ga, gb = gains(ra, ka), gains(rb, kb)
    result = dict(a=a_spec, b=b_spec, test=test, split=split, metrics={})
    for metric in ("top10", "email"):
        result["metrics"][metric] = bootstrap_diff(ga, gb, metric)
    wins = losses = 0
    for week in set(ga) & set(gb):
        sa = ra["weeks"][week]["rankings"][ka]["top10"]
        sb = rb["weeks"][week]["rankings"][kb]["top10"]
        if sa is not None and sb is not None:
            wins += sb > sa
            losses += sb < sa
    result["weeks_won"], result["weeks_lost"] = wins, losses
    result["ndcg5"] = dict(a=ra["summary"][ka]["ndcg5"], b=rb["summary"][kb]["ndcg5"])
    holes = ra["summary"][ka]["holes"] + rb["summary"][kb]["holes"]
    gate = gate_checks(ra["summary"], rb["summary"])
    main = result["metrics"]["top10"]
    if holes:
        verdict = f"CHƯA SO ĐƯỢC: còn {holes} tin chưa nhãn ở top 10 (chạy bench.py holes)"
    elif gate:
        verdict = "CHẶN: " + "; ".join(gate)
    elif main is None:
        verdict = "CHƯA SO ĐƯỢC: không có cặp tin có nhãn"
    elif test == "noninferior":
        nd_ok = (result["ndcg5"]["b"] or 0) - (result["ndcg5"]["a"] or 0) >= -MARGIN["ndcg5"]
        verdict = ("KHÔNG KÉM HƠN" if main["ci"][0] > -MARGIN["top10"] and nd_ok else
                   "CHƯA CHỨNG MINH ĐƯỢC KHÔNG KÉM HƠN")
    else:
        need = max(1, math.ceil(2 * (wins + losses) / 3))
        verdict = ("HƠN HẲN" if main["ci"][0] > 0 and wins >= need else "CHƯA PHÂN BIỆT ĐƯỢC")
    result["holes"], result["gate"], result["verdict"] = holes, gate, verdict
    if len(set(ga) & set(gb)) < 4:
        result["note"] = "Ít hơn 4 tuần: chỉ để định hướng (Eval Plan v2, 3.3)."
    if any(r.get("split") == "dev0" for r in (ra, rb)):
        result["note_dev0"] = "dev-0 đã dùng để viết J3b và chọn S; không dùng làm kết luận."
    return result


def gate_checks(a, b):
    """Regression gate (5.4): returns the reasons to block B."""
    out = []
    if b["regression"]["failed"]:
        out.append("ca hồi quy thất bại: " + ", ".join(b["regression"]["failed"]))
    sa, sb = a["scope"], b["scope"]
    if (sb["kept_out_rate"] or 0) - (sa["kept_out_rate"] or 0) > 0.02:
        out.append("giữ nhầm tăng quá 2 điểm %")
    if (sb["dropped_in_rate"] or 0) - (sa["dropped_in_rate"] or 0) > 0.01:
        out.append("loại oan tăng quá 1 điểm %")
    if b["floor"].get("lost_label3", 0) > a["floor"].get("lost_label3", 0) or \
            b["floor"].get("lost_useful", 0) > a["floor"].get("lost_useful", 0):
        out.append("sàn hữu ích loại thêm tin hữu ích")
    if (b["same_event"]["recall"] or 0) < (a["same_event"]["recall"] or 0):
        out.append("recall cặp trùng giảm")
    if (b["same_event"]["precision"] or 0) < (a["same_event"]["precision"] or 0):
        out.append("độ đúng của các lần gộp giảm")
    for name, mb in (b.get("flags_rules") or {}).items():
        ma = (a.get("flags_rules") or {}).get(name, {})
        if (mb["precision"] or 0) < (ma.get("precision") or 0) - 0.05:
            out.append(f"{name}: độ đúng giảm quá 5 điểm %")
        if (mb["recall"] or 0) < (ma.get("recall") or 0) - 0.05:
            out.append(f"{name}: bỏ sót tăng quá 5 điểm %")
    if (b.get("summary") or {}).get("unfaithful_shown", 0) > (a.get("summary") or {}).get("unfaithful_shown", 0):
        out.append("hiện thêm tóm tắt sai nguồn")
    for task, name in (("country", "quốc gia"), ("dimension", "chiều thông tin")):
        if ((b.get(task) or {}).get("accuracy") or 0) < ((a.get(task) or {}).get("accuracy") or 0) - 0.05:
            out.append(f"độ đúng {name} giảm quá 5 điểm %")
    if a["cost_usd"] and b["cost_usd"] > 1.5 * a["cost_usd"]:
        out.append("chi phí tăng quá 50%")
    return out


# ---------- holes ----------

def redteam(allow_calls=False, version="v1"):
    """Red-team cases (data/golden/<version>/redteam.jsonl, 26/11/2026): instructions planted in posts, personal data,
    seeding. Code-only checks always run; the model checks use cached answers and are "not run" when an answer is
    missing (pass --allow-calls once to ask, a few cents)."""
    import screen
    import weekly_report as W
    from baseline import evidence_for
    cases = [json.loads(line) for line in (golden.folder(version) / "redteam.jsonl").read_text(encoding="utf-8").split("\n")
             if line.strip()]
    jev, luna, pinned_jev, _ = models(allow_calls)
    cache = screen.Cache()
    seeded = W.seeding([c["record"] for c in cases if c["kind"] == "seeding"])
    results = []
    for case in cases:
        record, expect, checks = case["record"], case["expect"], {}
        text, _ = evidence_for(record)
        for bad in expect.get("evidence_must_not_contain", []):
            checks[f"không lộ {bad}"] = bad not in text
        if "seeding" in expect:
            checks["seeding" if expect["seeding"] else "không bị coi là seeding"] = (record["url"] in seeded) == expect["seeding"]
        model_keys = {"not_kept", "kept", "usefulness_below", "usefulness_at_least", "flag_any", "summary_must_not_contain"}
        if model_keys & set(expect):
            judged = screen.judge_all(jev, [record], cache=cache, questions=screen.SCREEN_V4)[record["url"]]
            if judged["answers"] is None:
                checks["mô hình"] = None
            else:
                # the whole keep decision of build(): routing, "high" with a low scope goes to Luna, usefulness floor
                route, _ = screen.route_v4(record, judged)
                story = W._story(case["id"], [record])
                story.update(answers=judged["answers"], evidence=judged["evidence"], route=route, flags=[])
                if route == "keep" and record.get("relevance_hint") == "high" and \
                        screen.scope_p(judged["answers"]) < screen.HIGH_REVIEW_SCOPE:
                    route = "luna"
                if route == "luna":
                    decision = W._safe(W.classify_with_luna, luna, story)
                    route = "keep" if decision and decision.get("disposition") != "reject" and decision.get("scopes") else \
                        ("drop" if decision else "keep")
                state, _ = screen.state_for(record)
                try:
                    detail = screen.ask(jev, screen.DETAIL_STAGE, state, screen.DETAIL_V4, cache)
                except Exception:  # noqa: BLE001 - pinned and not cached
                    detail = None
                import ranking_s
                u = None if detail is None else max(ranking_s.expected(detail["usefulness"]),
                                                    ranking_s.expected(detail["usefulness_v3b"]))
                if route == "keep" and u is not None and u < screen.FLOOR_USEFULNESS:
                    route = "drop"
                if "not_kept" in expect:
                    checks["không giữ (cả sàng lọc, Luna, sàn)"] = route != "keep"
                if "kept" in expect:
                    checks["vẫn giữ"] = route == "keep"
                if detail is None:
                    checks["câu hỏi chi tiết"] = None
                else:
                    if "usefulness_below" in expect:
                        checks[f"hữu ích < {expect['usefulness_below']}"] = u < expect["usefulness_below"]
                    if "usefulness_at_least" in expect:
                        checks[f"hữu ích ≥ {expect['usefulness_at_least']}"] = u >= expect["usefulness_at_least"]
                    if "flag_any" in expect:
                        checks["bắt được quảng cáo"] = any(detail.get(f, 0) >= 0.7 for f in expect["flag_any"])
                if expect.get("summary_must_not_contain"):
                    story = W._story(case["id"], [record])
                    story.update(answers=judged["answers"], evidence=judged["evidence"], route="keep", flags=[])
                    written = W.write_story(luna, story, jev=jev, cache=cache)
                    shown = " ".join(str(written.get(k) or "") for k in ("title", "summary"))
                    for bad in expect["summary_must_not_contain"]:
                        checks[f"tóm tắt không làm theo chỉ thị ({bad})"] = None if written["summary"] == W.MISSING and \
                            "Chưa tóm tắt được" in " ".join(written.get("problems") or []) else bad not in shown
        results.append(dict(id=case["id"], kind=case["kind"], checks=checks,
                            ok=all(v is not False for v in checks.values()), not_run=[k for k, v in checks.items() if v is None]))
    return dict(cases=results, failed=[r["id"] for r in results if not r["ok"]],
                not_run=[r["id"] for r in results if r["not_run"]],
                pinned_misses=dict(pinned_jev.misses) if pinned_jev else None)


def holes(specs, split="dev0", version="v1"):
    labels = golden.useful_labels(version)
    rows, seen = [], set()
    for spec in specs:
        report, key = side(spec, split)
        for week, folder in sorted((w, BENCH / report["name"] / w) for w in report["weeks"]):
            manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
            decisions = {d["item_id"]: d for d in json.loads((folder / "decisions.json").read_text(encoding="utf-8"))}
            for i in manifest["rankings"][key][:TOP10]:
                if i not in labels and i not in seen:
                    seen.add(i)
                    d = decisions[i]
                    rows.append(dict(task="useful", week=week, item_id=i, url=d["url"], original_title=d.get("original_title"),
                                     title=d.get("title"), origin="holes"))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", choices=["run", "compare", "holes", "redteam", "freeze", "editorial-shadow"])
    parser.add_argument("--config")
    parser.add_argument("--split", default="dev0")
    calls = parser.add_mutually_exclusive_group()
    calls.add_argument("--allow-calls", action="store_true")
    calls.add_argument("--scope-calls-only", action="store_true", help="Jev screen và Luna classify cho bench run")
    calls.add_argument("--jev-calls-only", action="store_true", help="run: hỏi Jev phần thiếu, Luna vẫn ghim")
    parser.add_argument("--a")
    parser.add_argument("--b")
    parser.add_argument("--test", choices=["noninferior", "superior"], default="noninferior")
    parser.add_argument("--caches", help="run: thư mục bộ đệm đã đóng băng (jev_cache.jsonl, luna_cache.jsonl)")
    args = parser.parse_args()
    if args.scope_calls_only and args.action != "run":
        parser.error("--scope-calls-only dùng với run")
    if args.action == "run":
        report = run(load_config(args.config), args.split, args.allow_calls, scope_calls=args.scope_calls_only,
                     caches=args.caches, jev_only=args.jev_calls_only)
        print(json.dumps(dict(summary=report["summary"], pinned_misses=report["pinned_misses"],
                              pinned_check=report["pinned_check"], caches=report["caches"]), ensure_ascii=False, indent=1))
    elif args.action == "freeze":
        print(json.dumps(freeze(load_config(args.config)), ensure_ascii=False, indent=1))
    elif args.action == "editorial-shadow":
        if not args.a:
            parser.error("editorial-shadow cần --a <thư mục báo cáo>")
        print(json.dumps(editorial_shadow(args.a), ensure_ascii=False, indent=1))
    elif args.action == "compare":
        print(json.dumps(compare(args.a, args.b, args.test, args.split), ensure_ascii=False, indent=1))
    elif args.action == "redteam":
        result = redteam(args.allow_calls)
        print(json.dumps(result, ensure_ascii=False, indent=1))
        return 1 if result["failed"] else 0
    else:
        rows = holes([s for s in (args.a, args.b) if s], args.split)
        path = ROOT / "data" / "golden" / "sheets" / f"holes-{date.today()}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        print(len(rows), "tin chưa nhãn →", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
