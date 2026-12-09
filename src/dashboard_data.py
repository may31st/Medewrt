"""Read-only data for the BC53 dashboard (rebuilt 20/11/2026).

Every figure the dashboard shows is computed here from files on disk, and every figure carries where it came from:
the weekly run folders (manifest.json, decisions.json, BC53.xlsx, BC53.eml), the item store (data/items.jsonl),
the collection log (data/collection.sqlite3), route health (data/route_health.json), delivery
(data/delivery.sqlite3), the run logs (data/logs/) and the Windows scheduled tasks named "BC53 *".
"""
import hashlib
import json
import os
import re
import subprocess
import threading
import time
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path, PureWindowsPath

from openpyxl import load_workbook

import countries
import country_catalog as catalog
import report_email
import schedule_linux
import store
import taxonomy

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
REPORTS = ROOT / "reports"
# Official weekly runs win over rebuilt weeks of the same Monday.
# v4/SJF rebuilds of 31/08–26/10 from the full-history snapshots (07/12/2026), preferred over the older v3 rebuilds.
HISTORY_REBUILD = "dashboard-history-2026-09-01"
WEEK_SOURCES = (("weekly", "official"), (HISTORY_REBUILD, "rebuilt"),
                ("backcut-v3", "rebuilt"), ("history-v3", "rebuilt"))
MISSING = "[Chưa có thông tin]"
GROUPS = {"newsletter_website": "Newsletter & website", "web_crawl": "Web crawl định kỳ",
          "search": "Search engine", "social_community": "Mạng xã hội & cộng đồng"}
UNKNOWN_GROUP = "Chưa rõ nhóm nguồn"
GROUP_ORDER = ("Search engine", "Newsletter & website", "Mạng xã hội & cộng đồng", "Web crawl định kỳ")
DIMENSIONS = tuple(taxonomy.dimension_names().values())
SCOPE_KINDS = ("Chỉ ở cữ", "Chỉ chăm sóc sau sinh", "Cả hai")
# collect.py candidate_scopes: the scope of the search query that found an item (not a judgement of its text)
ARTICLE_SCOPES = taxonomy.scope_names()
HEADERS = {"Tiêu đề": "title", "Tóm tắt tiếng Việt": "summary", "Chiều thông tin": "dimension", "Chiều phụ": "dimension_alt", "Phạm vi": "scopes",
           "Quốc gia": "country_cell", "Ngôn ngữ gốc": "language", "Link gốc": "url", "Link cùng nội dung": "links",
           "Ngày đăng": "published", "Ngày thu thập": "observed", "Số nguồn độc lập": "independent",
           "Điểm xếp hạng": "score", "Thông số sản phẩm": "specifications",
           "Chi tiết sản phẩm và dịch vụ": "specifications", "Phản hồi nổi bật": "feedback",
           "Cần kiểm tra": "check", "Luồng thu thập": "groups", "Mã tin": "item_id", "Căn cứ quốc gia": "country_basis_cell"}


def _sheet_row(row):
    """Workbook rows from 26/11/2026 hold real dates and the scope "Cả hai"; older weeks hold ISO text and
    "Ở cữ, Chăm sóc sau sinh". Both read the same."""
    for key in ("published", "observed"):
        if isinstance(row.get(key), (date, datetime)):
            row[key] = row[key].strftime("%Y-%m-%d")
    if row.get("scopes") == "Cả hai":
        row["scopes"] = "Ở cữ, Chăm sóc sau sinh"
    return row
STATE_VI = {"healthy": "Hoạt động tốt", "quiet": "Ít tin", "dormant": "Lâu không có tin", "failing": "Lỗi lặp lại",
            "erroring": "Đang lỗi", "never_run": "Chưa chạy", "disabled": "Đang tắt"}
_lock = threading.Lock()
_cache = {}
_review_workbook_lock = threading.Lock()


def _memo(key, stamp, build):
    with _lock:
        hit = _cache.get(key)
        if hit and hit[0] == stamp:
            return hit[1]
    value = build()
    with _lock:
        _cache[key] = (stamp, value)
    return value


_refreshing = set()


def _memo_stale(key, stamp, build):
    """Like _memo, but once a value exists an expired stamp returns the old value at once and
    rebuilds it in the background (slow sources such as Task Scheduler must not block a page)."""
    with _lock:
        hit = _cache.get(key)
        if hit and (hit[0] == stamp or key in _refreshing):
            return hit[1]
        if hit:
            _refreshing.add(key)

    def refresh():
        try:
            value = build()
            with _lock:
                _cache[key] = (stamp, value)
        finally:
            with _lock:
                _refreshing.discard(key)

    if hit:
        threading.Thread(target=refresh, daemon=True).start()
        return hit[1]
    return _memo(key, stamp, build)


def _mtime(*paths):
    return tuple(p.stat().st_mtime_ns if p.exists() else 0 for p in paths)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def country_name(code):
    return countries.label(code) if code else MISSING


# ---------------------------------------------------------------- weeks

def week_folders():
    found = {}
    for name, kind in WEEK_SOURCES:
        base = REPORTS / name
        if not base.exists():
            continue
        for folder in base.iterdir():
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", folder.name) or folder.name in found:
                continue
            if all((folder / f).exists() for f in ("manifest.json", "decisions.json", "BC53.xlsx")):
                found[folder.name] = (folder, kind)
    return found


def weeks():
    folders = week_folders()
    stamp = tuple(sorted((k, _mtime(v[0] / "manifest.json")) for k, v in folders.items()))

    def build():
        out = []
        for monday, (folder, kind) in sorted(folders.items(), reverse=True):
            m = read_json(folder / "manifest.json")
            out.append(dict(monday=monday, sunday=str(date.fromisoformat(monday) + timedelta(days=6)), kind=kind,
                            folder=folder.relative_to(ROOT).as_posix(), built_at=m.get("built_at"),
                            in_file=m.get("in_file"), stories=m.get("stories"), variant=m.get("variant"),
                            ranking=m.get("official_ranking")))
        return out
    return _memo("weeks", stamp, build)


def week_folder(monday):
    hit = week_folders().get(monday)
    if not hit:
        raise FileNotFoundError(monday)
    return hit


def analysis_week_folder(monday):
    """Dashboard-only replay of a known week, when its artifacts are complete. A week served from the
    full-history rebuild keeps that rebuild: its snapshot covers the whole week, the replay's does not
    (owner choice 07/12/2026 for 26/10: 195 stories instead of 13). A sent week that also has a full-history
    rebuild shows that rebuild as its replay (owner choice 07/12/2026 for 02/11); the sent files stay as they are."""
    released, _ = week_folder(monday)
    if released.parent.name == HISTORY_REBUILD:
        return None
    for folder in (REPORTS / HISTORY_REBUILD / monday, REPORTS / "weekly-analysis" / monday):
        if all((folder / name).is_file() for name in ("manifest.json", "decisions.json", "BC53.xlsx")):
            return folder
    return None


def _list(value, sep):
    return [x.strip() for x in str(value or "").split(sep) if x.strip()]


def scope_kind(scopes):
    """One slice for the scope chart (the slices do not overlap). Filtering by a scope in the Report page is
    inclusive instead: "Ở cữ" shows confinement-only and both, "Chăm sóc sau sinh" postpartum-only and both,
    "Cả hai" only the stories with both (owner rule 25/11/2026)."""
    has_c, has_p = "Ở cữ" in scopes, "Chăm sóc sau sinh" in scopes
    if has_c and has_p:
        return "Cả hai"
    if has_c:
        return "Chỉ ở cữ"
    if has_p:
        return "Chỉ chăm sóc sau sinh"
    return "Chưa rõ"


SNAPSHOT_DIRS = ("weekly", "weekly-paidfill", "weekly-backcut", "weekly-history-v3",
                 "weekly-history-2026", "weekly-history", "weekly-analysis")


def snapshot_records(manifest):
    name, checksum = manifest.get("snapshot"), manifest.get("snapshot_sha256")
    if not name or Path(name).name != name:
        return {}
    from weekly_report import item_id
    for directory in SNAPSHOT_DIRS:
        path = ROOT / "data" / directory / name
        if path.exists():
            raw = path.read_bytes()
            if not checksum or hashlib.sha256(raw).hexdigest() == checksum:
                rows = (json.loads(line) for line in raw.decode("utf-8-sig").split("\n") if line.strip())
                return {item_id(row): row for row in rows}
    return {}


def report_language(value):
    from weekly_report import LANGUAGES_VI
    code = str(value or "").lower().replace("_", "-")
    if code.startswith("tiếng "):
        code = next((k for k, label in LANGUAGES_VI.items() if label.lower() == code), "")
    return {"fil": "tl", "nb": "no", "zh-tw": "zh-hant", "zh-hk": "zh-hant", "zh-cn": "zh-hans"}.get(code, code)


def _report_excel_rows(path):
    """Read the main table and recover original URLs from old and new report files."""
    from openpyxl.utils.cell import range_boundaries

    book = load_workbook(path, data_only=True)
    try:
        if "Danh sách tin" not in book.sheetnames and book.worksheets[0].title == "Tổng hợp kỳ":
            return [()]  # week with no news (01/12/2026): the file has the summary sheet only
        sheet = book.worksheets[0]
        table = sheet.tables.get("DanhSachTin")
        last_row = range_boundaries(table.ref)[3] if table else sheet.max_row
        headers = tuple(cell.value for cell in sheet[1])
        rows = [headers]
        # Since 30/11/2026 a story with several related links opens link 2 from its cell; the whole list follows
        # the table as one block per story (a heading in column A, then one link per row in column B), in table order.
        groups = []
        for r in range(last_row + 1, sheet.max_row + 1):
            if sheet.cell(r, 1).value:
                groups.append([])
            elif groups and (item := sheet.cell(r, 2)).value:
                groups[-1].append(item.hyperlink.target if item.hyperlink else item.value)
        groups = iter(groups)
        for cells in sheet.iter_rows(min_row=2, max_row=last_row):
            values = [cell.value for cell in cells]
            for i, (header, cell) in enumerate(zip(headers, cells)):
                if HEADERS.get(header) not in ("url", "links") or not cell.hyperlink:
                    continue
                link = cell.hyperlink
                if link.target and HEADERS[header] == "links" and "\n" in str(cell.value or ""):
                    values[i] = "\n".join(url for url in next(groups, [link.target]) if url)
                elif link.target:
                    values[i] = link.target
                elif HEADERS[header] == "links" and link.location:
                    group = sheet[link.location.rsplit("!", 1)[-1]].row
                    urls = []
                    for offset, _ in enumerate(cell.value.splitlines(), 1):
                        item = sheet.cell(group + offset, 2)
                        urls.append(item.hyperlink.target if item.hyperlink else item.value)
                    values[i] = "\n".join(url for url in urls if url)
            rows.append(values)
        return rows
    finally:
        book.close()


def _apply_report_review(story, reviewed):
    if not reviewed:
        return
    story["check"] = reviewed["check"]
    if "summary" in reviewed:
        story["summary"] = reviewed["summary"]
        story["evidence"]["verified_by"] = reviewed.get("verified_by") or None
        story["review_pending_summary"] = story["summary"] == MISSING
    if code := reviewed.get("country_code"):
        label = country_name(code)
        story.update(country=label, country_code=code, country_cell=label)
        story["evidence"]["country_basis"] = reviewed["country_basis"]


def _reviewed_sjf(stories, released_inputs, rankings):
    from ranking_s import gate, order
    from weekly_report import tidy_top

    base = rankings.get("SJ") or []
    released = [story["id"] for story in stories]
    if rankings.get("SJF") != released or len(base) != len(released) or set(base) != set(released):
        return None

    duplicates = {story["id"]: story["evidence"]["duplicate_of"] for story in stories
                  if story["evidence"]["duplicate_of"]}
    if not any(gate(tidy_top(base, released_inputs, duplicates, **options), released_inputs) == released
               for options in ({}, {"head": 0})):
        return None

    revised = {story["id"]: dict(released_inputs[story["id"]], summary=story["summary"], country=story["country_code"])
               for story in stories}
    # Keep the released lead of a duplicate cluster when a secondary story gains a verified summary.
    for item in duplicates.keys() & revised.keys():
        revised[item]["summary"] = MISSING
    ranking_inputs = [
        dict(item_id=s["id"], independent=s.get("independent") or 1, scores=s["evidence"].get("scores"),
             lead=released_inputs[s["id"]].get("lead") or dict(published_at=s.get("published"), first_seen_at=s.get("observed")))
        for s in stories
    ]
    ordered = [s["item_id"] for s in order(ranking_inputs, "SJ")]
    scored_set = {s["item_id"] for s in ranking_inputs if (s["scores"] or {}).get("SJ") is not None}
    tidied = tidy_top([item for item in ordered if item in scored_set], revised, duplicates, head=0)
    return gate(tidied, revised) + [item for item in ordered if item not in scored_set]


def bundle(monday, *, analysis=False):
    """One week's report: manifest summary plus the stories in report order, each joined with its evidence."""
    released, kind = week_folder(monday)
    folder = (analysis_week_folder(monday) if analysis else None) or released
    files = [folder / n for n in ("manifest.json", "decisions.json", "BC53.xlsx")]
    review_path = ROOT / "data" / "scope-review" / monday / "reviewed.json"

    def build():
        manifest = read_json(files[0])
        reviews = {}
        if review_path.is_file():
            review = read_json(review_path)
            if review.get("manifest_sha256") == hashlib.sha256(files[0].read_bytes()).hexdigest():
                reviews = review["items"]
        decisions = {d["item_id"]: d for d in read_json(files[1])}
        records = snapshot_records(manifest)
        registry = read_json(ROOT / "sources.json")
        rows = _report_excel_rows(files[2])
        keys = [HEADERS.get(h) for h in rows[0]]
        stories = []
        for rank, values in enumerate(rows[1:], 1):
            row = _sheet_row({k: v for k, v in zip(keys, values) if k})
            d = decisions.get(row.get("item_id")) or {}
            a = d.get("answers") or {}
            scopes = _list(row.get("scopes"), ",")
            code = d.get("country")
            u = a.get("usefulness") or {}
            member_ids = d.get("member_ids") or [row.get("item_id")]
            source_ids = {source for item in member_ids for source in records.get(item, {}).get("source_ids", [])}
            platforms = sorted({report_platform(source, registry) for source in source_ids})
            stories.append(dict(
                id=row.get("item_id"), member_ids=member_ids, platforms=platforms,
                rank=rank, title=row.get("title") or MISSING, analysis=folder != released,
                summary=row.get("summary") or MISSING, dimension=row.get("dimension") or MISSING,
                scopes=scopes, scope_kind=scope_kind(scopes),
                country=country_name(code), country_code=code, country_cell=row.get("country_cell"),
                language=row.get("language"), language_code=report_language(
                    records.get(row.get("item_id"), {}).get("language") or row.get("language")),
                url=row.get("url"), links=_list(row.get("links"), "\n"),
                published=row.get("published"), observed=row.get("observed"), independent=row.get("independent"),
                score=row.get("score"), specifications=row.get("specifications") or "",
                feedback=row.get("feedback") or "", check=_list(row.get("check"), "\n"),
                groups=_list(row.get("groups"), ","),
                themes=themes_of(row),
                evidence=dict(route_reason=d.get("route_reason"), verified_by=d.get("verified_by"),
                              original_title=d.get("original_title"), country_basis=d.get("country_basis"),
                              scope_confinement=a.get("scope_confinement"), scope_postpartum=a.get("scope_postpartum"),
                              usefulness=u.get("score"), usefulness_confidence=u.get("confidence"), j3b=d.get("j3b"),
                              news_event=a.get("news_event"), scores=d.get("scores"), members=len(d.get("member_ids") or []),
                              duplicate_of=d.get("duplicate_of"), jev_verify=d.get("jev_verify"),
                              exclusions={k: a.get(k) for k in ("only_pregnancy", "only_birth_or_newborn", "financial_filing",
                                                                 "cosmetic_surgery", "generic_portal", "workplace_rights")
                                          if a.get(k) is not None})))
        released_inputs = {
            s["id"]: dict(title=s["title"], summary=s["summary"], country=s["country_code"],
                          evidence=decisions.get(s["id"], {}).get("evidence"), lead=records.get(s["id"]))
            for s in stories
        } if reviews and manifest.get("official_ranking") == "SJF" else {}
        for story in stories:
            _apply_report_review(story, reviews.get(story["id"]))
        rankings = manifest.get("rankings") or {}
        by_id = {s["id"]: s for s in stories}
        revised_sjf = _reviewed_sjf(stories, released_inputs, rankings) if released_inputs else None
        if revised_sjf:
            rankings = {**rankings, "SJF": revised_sjf}
            stories = [by_id[i] for i in revised_sjf]
            for rank, story in enumerate(stories, 1):
                story["released_rank"], story["rank"] = story["rank"], rank
        compare = {k: [dict(id=i, title=by_id[i]["title"], country=by_id[i]["country"]) for i in rankings[k][:10] if i in by_id]
                   for k in ("SJF", "J3BF", "R2F", "RDF", "RAF", "R2") if k in rankings}
        if "A" in rankings:
            email = set((manifest.get("ranking_a") or {}).get("email", ()))
            compare["A"] = [dict(id=i, title=decisions[i].get("title"), url=decisions[i].get("url"),
                                 country=country_name(decisions[i].get("country") or decisions[i].get("ranking_a_country")),
                                 email=i in email, **(decisions[i].get("ranking_a") or {}))
                            for i in rankings["A"][:10] if i in decisions]
        overview = manifest.get("overview") or {}
        groups = {}
        for name, c in (overview.get("groups") or {}).items():
            # Items the collector saved without a source group are written as "?" in the manifest.
            name = UNKNOWN_GROUP if name in ("?", "", None) else name
            groups[name] = dict(collected=c.get("thu được", 0), dropped=c.get("bị loại", 0), kept=c.get("còn lại", 0),
                                pending=c.get("chưa xử lý được", 0),
                                reasons={k[7:]: v for k, v in c.items() if k.startswith("loại · ")})
        dropped = [d for d in decisions.values() if d.get("route") != "keep"]
        drop_reasons = Counter(re.sub(r"^(Luna loại):.*", r"\1", d.get("route_reason") or "?") for d in dropped)
        meta = dict(monday=monday, sunday=str(date.fromisoformat(monday) + timedelta(days=6)), kind=kind,
                    folder=folder.relative_to(ROOT).as_posix(), built_at=manifest.get("built_at"),
                    variant=manifest.get("variant"), ranking=manifest.get("official_ranking"), ranking_reviewed=bool(revised_sjf),
                    battery=manifest.get("battery"), rubric=manifest.get("rubric"), jev_model=manifest.get("jev_model"),
                    stories=manifest.get("stories"), in_file=manifest.get("in_file"), routes=manifest.get("routes"),
                    merges=manifest.get("merges"), top_duplicates=manifest.get("top_duplicates"),
                    verified_by=manifest.get("verified_by"), cost_usd=manifest.get("cost_usd"), calls=manifest.get("calls"), luna_classify=manifest.get("luna_classify"),
                    snapshot=manifest.get("snapshot"), stage_ms=manifest.get("stage_ms"),
                    stage_model_costs=manifest.get("stage_model_costs"),
                    groups=groups, drop_reasons=dict(drop_reasons.most_common()),
                    collected=sum(g["collected"] for g in groups.values()), has_eml=(folder / "BC53.eml").is_file(),
                    analysis=folder != released)
        if meta["analysis"]:
            released_groups = (read_json(released / "manifest.json").get("overview") or {}).get("groups") or {}
            meta["released_collected"] = sum(g.get("thu được", 0) for g in released_groups.values())
        return dict(meta=meta, stories=stories, compare=compare)
    return _memo(("bundle", monday, folder), _mtime(*files, review_path, folder / "BC53.eml", released / "manifest.json"), build)


def dashboard_bundle(monday, *, analysis=True):
    from story_review import correction_stamp, with_corrections

    report = bundle(monday, analysis=analysis)
    folder_name = report["meta"].get("folder")
    stamp = correction_stamp()
    if not folder_name or not any(stamp):
        return report
    folder = ROOT / folder_name
    files = [folder / name for name in ("manifest.json", "decisions.json", "BC53.xlsx", "BC53.eml")]
    scope_review = ROOT / "data" / "scope-review" / monday / "reviewed.json"
    return _memo(("dashboard_bundle", monday, folder), stamp + _mtime(*files, scope_review),
                 lambda: with_corrections(monday, folder, report))


def reviewed_download(monday, name, *, analysis=False):
    """Render reviewed downloads in memory, leaving the stored report available for audit."""
    from subscriptions import report_row
    from weekly_report import compose_email, workbook_bytes

    report = dashboard_bundle(monday, analysis=analysis)
    revision = report["meta"].get("review_revision")
    if not revision:
        return None
    folder = ROOT / report["meta"]["folder"]
    day = date.fromisoformat(monday)
    manifest = read_json(folder / "manifest.json")
    rows = [report_row(story) for story in report["stories"]]
    overview = dict(manifest.get("overview") or {},
                    countries=Counter(row["country"] for row in rows),
                    dimensions=Counter(row["dimension"] for row in rows))
    if manifest.get("score_coverage"):
        overview["score_coverage"] = manifest["score_coverage"]
    with _review_workbook_lock:
        attachment = _memo(("reviewed-workbook", folder), revision, lambda: workbook_bytes(day, rows, overview, manifest))
    if name == "BC53.xlsx":
        return attachment
    mail = compose_email(day, rows, overview, attachment)
    if (folder / "BC53.eml").is_file():
        report_email.apply_reviewed_edits(folder, mail)
    return mail.as_bytes()


def email_preview(monday, *, analysis=False, reviewed=False):
    if reviewed:
        payload = reviewed_download(monday, "BC53.eml", analysis=analysis)
        if payload is not None:
            return report_email.preview_bytes(payload)
    if analysis:
        folder = analysis_week_folder(monday)
        if folder is None:
            raise FileNotFoundError("Bản phân tích không tồn tại.")
    else:
        folder, _ = week_folder(monday)
    return report_email.preview(folder)


def save_email(monday, subject, body, revision):
    if not isinstance(monday, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", monday):
        raise ValueError("Hãy chọn một tuần báo cáo hợp lệ.")
    folder, _ = week_folder(monday)
    return report_email.save(folder, subject, body, revision)


# ---------------------------------------------------------------- overview

OVERVIEW_START = "2026-09-01"
OVERVIEW_BACKFILL_THROUGH = "2026-11-08"
OVERVIEW_BACKFILL_DIRS = (ROOT / "data" / "weekly-history-2026", ROOT / "data" / "weekly-paidfill")


def _overview_start(monday):
    """The day a week counts from on the Overview: the week across OVERVIEW_START starts there (31/08 → 01/09),
    so the chart, the month list and the month filter all put it in September."""
    sunday = str(date.fromisoformat(monday) + timedelta(days=6))
    return OVERVIEW_START if monday < OVERVIEW_START <= sunday else monday


def _week_report_urls(monday):
    """URLs in the snapshot of every report version of a week (sent, rebuilt, replay). 08/12/2026: the week
    02/11 shows its full-history rebuild, but the articles collected live that week still count."""
    manifests = [folder / "manifest.json" for folder in
                 [REPORTS / name / monday for name, _ in WEEK_SOURCES] + [REPORTS / "weekly-analysis" / monday]]
    manifests = [m for m in manifests if m.is_file()]

    def build():
        return set().union(*({r["url"] for r in snapshot_records(read_json(m)).values()} for m in manifests))
    return _memo(("week-report-urls", monday), (tuple(map(str, manifests)), _mtime(*manifests)), build)


def _overview_backfill():
    # The second directory contains mixed snapshots. Count only the Brave results from those files.
    files = [(manifest, manifest.with_name(manifest.name.replace(".manifest.json", ".jsonl")))
             for folder in OVERVIEW_BACKFILL_DIRS
             for manifest in sorted(folder.glob("items-????-??-??_????-??-??.manifest.json"))]
    stamp = tuple((path, _mtime(path, snapshot, snapshot.with_suffix(".research-extra.jsonl"))) for path, snapshot in files)

    def build():
        urls = {}
        for path, snapshot in files:
            if not snapshot.exists():
                continue
            manifest = read_json(path)
            origin = manifest.get("origin")
            if origin not in ("history_backfill", "official_plus_brave"):
                continue
            monday = path.name[6:16]
            sunday = date.fromisoformat(monday) + timedelta(days=6)
            sunday_iso = sunday.isoformat()
            if not OVERVIEW_START <= sunday_iso <= OVERVIEW_BACKFILL_THROUGH:
                continue
            if manifest["window_until"][:10] <= sunday_iso:
                continue
            week_urls = urls.setdefault(monday, set())
            for input_path in (snapshot, snapshot.with_suffix(".research-extra.jsonl")):
                if not input_path.exists():
                    continue
                for line in input_path.read_text(encoding="utf-8-sig").split("\n"):
                    if not line.strip():
                        continue
                    row = json.loads(line)
                    if row.get("window_basis") == "first_seen":
                        continue
                    if origin == "official_plus_brave" and not any(s.startswith("D05-brave-") for s in row.get("source_ids", [])):
                        continue
                    if monday < OVERVIEW_START and _local_day(row.get("published_at")) < OVERVIEW_START:
                        continue
                    week_urls.add(row["url"])
        return urls

    return _memo("overview-backfill", stamp, build)


def _period(spec):
    all_weeks = weeks()
    if not all_weeks:
        return [], "Chưa có tuần nào", None
    official = [w for w in all_weeks if w["kind"] == "official"] or all_weeks
    if spec in (None, "", "latest"):
        w = official[0]
        return [w["monday"]], f"Tuần {_vn(w['monday'])} – {_vn(w['sunday'])}", ("week", w["monday"])
    kind, _, value = spec.partition(":")
    if kind == "week":
        w = next((w for w in all_weeks if w["monday"] == value), None)
        if not w:
            raise FileNotFoundError(value)
        return [value], f"Tuần {_vn(w['monday'])} – {_vn(w['sunday'])}", ("week", value)
    if kind == "month":
        chosen = [w["monday"] for w in all_weeks if _overview_start(w["monday"]).startswith(value)]
        if not chosen:
            raise FileNotFoundError(value)
        y, m = value.split("-")
        return chosen, f"Tháng {int(m)}/{y} · {len(chosen)} tuần", ("month", value)
    if kind == "all":
        return [w["monday"] for w in all_weeks], f"Toàn bộ · {len(all_weeks)} tuần", ("all", None)
    raise ValueError(spec)


def _vn(iso):
    d = date.fromisoformat(iso[:10])
    return f"{d.day:02d}/{d.month:02d}/{d.year}"


def _previous(key):
    all_weeks = [w["monday"] for w in sorted(weeks(), key=lambda w: w["monday"])]
    if key[0] == "week":
        prev = str(date.fromisoformat(key[1]) - timedelta(days=7))
        return [prev] if prev in all_weeks else None
    if key[0] == "month":
        y, m = map(int, key[1].split("-"))
        p = f"{y - (m == 1)}-{12 if m == 1 else m - 1:02d}"
        chosen = [w for w in all_weeks if w.startswith(p)]
        return chosen or None
    return None


def _totals(mondays):
    stories, meta = [], []
    for monday in mondays:
        b = dashboard_bundle(monday)
        meta.append(b["meta"])
        for s in b["stories"]:
            stories.append(dict(s, week=monday))
    return stories, meta


def _overview_sent_mail(key):
    from delivery import delivery_history

    if key is None:
        return 0, None
    kind, period = key
    days = [_local_day(stamp) for stamp in delivery_history()]
    if kind == "all":
        return len(days), None
    if kind == "week":
        start = date.fromisoformat(period)
        before, end = start - timedelta(days=7), start + timedelta(days=7)
    else:
        start = date.fromisoformat(f"{period}-01")
        before = (start - timedelta(days=1)).replace(day=1)
        end = (start + timedelta(days=32)).replace(day=1)
    past, first, after = before.isoformat(), start.isoformat(), end.isoformat()
    return sum(first <= day < after for day in days), sum(past <= day < first for day in days)


def overview(spec):
    mondays, label, key = _period(spec)
    stories, metas = _totals(mondays)
    prev = _previous(key) if key else None
    pstories, pmetas = _totals(prev) if prev else ([], [])
    n = len(stories)

    def share(c):
        return round(100 * c / n) if n else 0
    countries_ = Counter(s["country"] for s in stories)
    pcountries = Counter(s["country"] for s in pstories)
    dims = Counter(s["dimension"] for s in stories)
    scopes = Counter(s["scope_kind"] for s in stories)
    confinement = sum(1 for s in stories if "Ở cữ" in s["scopes"])
    groups = defaultdict(lambda: Counter())
    for m in metas:
        for g, c in m["groups"].items():
            groups[g]["collected"] += c["collected"]
            groups[g]["kept"] += c["kept"]
    week_list = ", ".join(_vn(m) for m in mondays[:3]) + ("…" if len(mondays) > 3 else "")
    source_note = (f"BC53.xlsx tuần {week_list}" if len(mondays) == 1 else f"BC53.xlsx của {len(mondays)} tuần")
    sent, sent_prev = _overview_sent_mail(key)
    has_analysis = any(m.get("analysis") for m in metas)
    kpis = [
        dict(id="in_file", label="Tin trong báo cáo", value=n, prev=len(pstories) if prev else None,
             evidence=dict(page="report", note=f"Đếm dòng sheet “Danh sách tin”, {source_note}")),
        dict(id="screened", label="Tin đã sàng lọc", value=sum(m["stories"] or 0 for m in metas),
             prev=sum(m["stories"] or 0 for m in pmetas) if prev else None,
             evidence=dict(page="report", tab="funnel", note="manifest.json → stories (sau khi gộp tin cùng sự kiện)")),
        dict(id="collected", label="Bài đầu vào" if has_analysis else "Bài thu được trong kỳ", value=sum(m["collected"] for m in metas),
             prev=sum(m["collected"] for m in pmetas) if prev else None,
             evidence=dict(page="report", tab="funnel", note="manifest.json → overview.groups, cột “thu được”: cộng theo nhóm nguồn "
                           "(bài hai nhóm cùng tìm thấy tính hai lần) và gồm bài loại vì lạc chủ đề lúc thu; trang Quy trình đếm "
                           "mỗi bài một lần trong bản chốt tuần.")),
        dict(id="countries", label="Quốc gia có tin", value=len([c for c in countries_ if c != MISSING]),
             prev=len([c for c in pcountries if c != MISSING]) if prev else None,
             evidence=dict(page="report", note="Quốc gia khác nhau trong danh sách tin; tin chưa rõ quốc gia không tính")),
        dict(id="mail_sent", label="Mail đã gửi", value=sent, prev=sent_prev,
             evidence=dict(note="Đếm thư gửi thành công theo ngày gửi thực tế, giờ Việt Nam. Mỗi thư gửi lại cũng được tính.")),
    ]
    findings = []
    known = [(c, v) for c, v in countries_.most_common() if c != MISSING]
    if known:
        c, v = known[0]
        findings.append(dict(text=f"{c} có nhiều tin nhất: {v} tin, {share(v)}% báo cáo.",
                             filter=dict(country=c), note=source_note))
    if dims:
        d, v = dims.most_common(1)[0]
        # "Phần lớn" only above half; 40% is the largest share, not a majority (UX review 08/12/2026).
        lead = "Chiều thông tin chiếm phần lớn" if 2 * v > n else "Chiều thông tin nhiều tin nhất"
        findings.append(dict(text=f"{lead}: {d}, {v} tin ({share(v)}%).",
                             filter=dict(dimension=d), note=source_note))
    if n:
        # 09/12/2026 (UX review 7): say the count is inclusive, as the scope chart's slices are not
        findings.append(dict(text=f"Tin có phạm vi ở cữ (gồm cả tin Cả hai): {confinement} tin ({share(confinement)}%); "
                                  f"trong đó {scopes.get('Cả hai', 0)} tin vừa ở cữ vừa chăm sóc sau sinh.",
                             filter=dict(scope="Ở cữ"), note=source_note))
    if prev and pstories:
        pn = len(pstories)
        moves = sorted(((round(100 * countries_[c] / n - 100 * pcountries.get(c, 0) / pn), c)
                        for c in countries_ if c != MISSING), reverse=True)
        if moves and moves[0][0] >= 3:
            delta, c = moves[0]
            findings.append(dict(text=f"Tỷ trọng tăng nhiều nhất so với kỳ trước: {c}, từ "
                                      f"{round(100 * pcountries.get(c, 0) / pn)}% ({pcountries.get(c, 0)}/{pn} tin) lên "
                                      f"{share(countries_[c])}% ({countries_[c]}/{n} tin).",
                                 filter=dict(country=c), note=f"So với {len(prev)} tuần liền trước; so theo tỷ trọng vì số tin mỗi kỳ khác nhau"))
    unknown = countries_.get(MISSING, 0)
    if unknown:
        findings.append(dict(text=f"{unknown} tin ({share(unknown)}%) chưa xác định được quốc gia.",
                             filter=dict(country=MISSING), note="Cột “Quốc gia” ghi [Chưa có thông tin]"))
    include_all = key == ("all", None)
    top = []
    for monday in mondays[:(3 if include_all else 6)]:
        for s in dashboard_bundle(monday)["stories"][: (5 if len(mondays) == 1 else 1)]:
            top.append(dict(s, week=monday))
    trend, months = [], {}
    reports = {w["monday"]: w for w in weeks()}
    backfill = _overview_backfill()
    report_metrics = ("in_file", "stories", "collected", "confinement", "postpartum")
    for monday in sorted(reports.keys() | backfill.keys()):
        sunday = str(date.fromisoformat(monday) + timedelta(days=6))
        start = _overview_start(monday)
        if start < OVERVIEW_START and not include_all:
            continue
        w = reports.get(monday)
        urls = backfill.get(monday)
        row = dict.fromkeys(report_metrics + ("countries", "kind"))
        row.update(monday=monday, start=start, sunday=sunday, selected=monday in mondays,
                   collected=len(urls) if urls is not None else None)
        month = start[:7]
        m = months.setdefault(month, dict.fromkeys(report_metrics, None) |
                              dict(month=month, names=set(), weeks=0, collected_weeks=0, selected=False))
        if w:
            b = dashboard_bundle(monday)
            meta = b["meta"]
            if urls is None:
                row["collected"] = b["meta"]["collected"]
            else:
                row["collected"] = len(_week_report_urls(monday) | urls)
            names = {x["country"] for x in b["stories"] if x["country"] != MISSING}
            row.update(in_file=meta["in_file"] or 0, stories=meta["stories"] or 0, countries=len(names), kind=w["kind"],
                       confinement=sum("Ở cữ" in x["scopes"] for x in b["stories"]),
                       postpartum=sum("Chăm sóc sau sinh" in x["scopes"] for x in b["stories"]))
            m["names"] |= names
            m["weeks"] += 1
        for metric in report_metrics:
            if row[metric] is not None:
                m[metric] = (m[metric] or 0) + row[metric]
        m["collected_weeks"] += row["collected"] is not None
        m["selected"] = m["selected"] or row["selected"]
        trend.append(row)
    trend_months = [dict({k: v for k, v in m.items() if k != "names"}, countries=len(m["names"])) for m in months.values()]
    return dict(
        label=label, key=list(key) if key else None, mondays=mondays, kinds=sorted({m["kind"] for m in metas}),
        analysis=has_analysis, released_collected=metas[0].get("released_collected") if len(metas) == 1 else None,
        built_at=max((m["built_at"] or "" for m in metas), default=None), prev=prev,
        kpis=kpis, findings=findings, top=top, trend=trend, trend_months=trend_months,
        dimensions=[dict(name=d, value=dims.get(d, 0)) for d in DIMENSIONS],
        scopes=[dict(name=k, value=scopes.get(k, 0)) for k in SCOPE_KINDS + ("Chưa rõ",)
                if k != "Chưa rõ" or scopes.get(k)],
        countries=[dict(name=c, value=v) for c, v in countries_.most_common() if c != MISSING][:10],
        unknown_country=unknown,
        groups=[dict(name=g, collected=groups[g]["collected"], kept=groups[g]["kept"]) for g in GROUP_ORDER if g in groups],
        evidence_note=source_note)


def periods():
    all_weeks = weeks()
    months = sorted({_overview_start(w["monday"])[:7] for w in all_weeks}, reverse=True)
    return dict(weeks=all_weeks, months=months,
                latest=next((w["monday"] for w in all_weeks if w["kind"] == "official"), None))


# ---------------------------------------------------------------- storage

def sources():
    registry = read_json(ROOT / "sources.json")
    health_path = ROOT / "data" / "route_health.json"
    health = read_json(health_path) if health_path.exists() else {"routes": {}}
    db = ROOT / "data" / "collection.sqlite3"

    def build():
        routes = []
        for key, row in registry.items():
            h = health["routes"].get(key, {})
            routes.append(dict(
                id=key, group=GROUPS.get(row.get("source_group"), row.get("source_group") or "?"), mode=row.get("mode"),
                scope=row.get("scope"), market=row.get("market"), language=row.get("query_language"),
                access=row.get("access"), publisher=row.get("publisher"), url=row.get("url") or row.get("publisher_url"),
                query=(row.get("query") if isinstance(row.get("query"), str) else None),
                state=h.get("state") or ("disabled" if row.get("access") in ("disabled",) else "never_run"),
                last_status=h.get("last_status"), last_attempt_at=h.get("last_attempt_at"), last_ok_at=h.get("last_ok_at"),
                items=h.get("items", 0), relevant=h.get("relevant_items", 0), high=h.get("high_items", 0),
                relevance_rate=h.get("relevance_rate"), median_duration_s=h.get("median_duration_s"),
                attempts=h.get("attempts", 0)))
        daily = defaultdict(lambda: Counter())
        status_daily = defaultdict(lambda: Counter())
        since = (datetime.now(timezone.utc) - timedelta(days=14)).isoformat()
        group_of = {k: GROUPS.get(v.get("source_group"), "?") for k, v in registry.items()}
        if store.exists(db):
            with closing(store.connect(db, readonly=True)) as c:
                for source, stamp, status, found in c.execute(
                        "SELECT source_id, observed_at, status, found FROM runs WHERE observed_at >= ?", (since,)):
                    day = _local_day(stamp)
                    daily[day][group_of.get(source, "?")] += found or 0
                    status_daily[day][status] += 1
        days = sorted(daily)
        return dict(
            generated_at=health.get("generated_at"), routes=routes,
            states=[dict(name=STATE_VI.get(k, k), key=k, value=v) for k, v in Counter(r["state"] for r in routes).most_common()],
            by_group=[dict(name=g, routes=sum(1 for r in routes if r["group"] == g),
                           active=sum(1 for r in routes if r["group"] == g and r["state"] in ("healthy", "quiet")),
                           relevant=sum(r["relevant"] for r in routes if r["group"] == g)) for g in GROUP_ORDER],
            daily=dict(days=days, series=[dict(name=g, values=[daily[d][g] for d in days]) for g in GROUP_ORDER]),
            run_status=dict(days=sorted(status_daily), series=[
                dict(name=name, values=[status_daily[d][key] for d in sorted(status_daily)])
                for key, name in (("ok", "Thành công"), ("error", "Lỗi"), ("skipped", "Bỏ qua"))]))
    return _memo("sources", _mtime(ROOT / "sources.json", health_path) + store.stamp(db), build)


def _local_day(stamp):
    try:
        t = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        return (t.astimezone(timezone(timedelta(hours=7)))).date().isoformat()
    except ValueError:
        return str(stamp)[:10]


def _jsonish(value):
    if isinstance(value, str) and value[:1] in "[{":
        try:
            return json.loads(value.replace("'", '"').replace("None", "null").replace("True", "true").replace("False", "false"))
        except ValueError:
            return value
    return value


def articles():
    path = ROOT / "data" / "items.jsonl"

    def build():
        in_report = {}
        for w in sorted(weeks(), key=lambda w: w["monday"]):
            for s in bundle(w["monday"])["stories"]:
                for url in [s["url"], *s["links"]]:
                    in_report.setdefault(url, dict(week=w["monday"], id=s["id"], rank=s["rank"], scopes=s["scopes"]))
        rows = []
        with path.open(encoding="utf-8") as lines:
            for line in lines:
                if not line.strip():
                    continue
                r = json.loads(line)
                groups = _jsonish(r.get("group")) or []
                groups = groups if isinstance(groups, list) else [groups]
                sources_ = _jsonish(r.get("source_ids")) or []
                report = in_report.get(r.get("url"))
                if report:  # the scope judged for the report wins over the query that found the item
                    scopes, scope_basis = report["scopes"], "report"
                else:
                    candidates = _jsonish(r.get("candidate_scopes")) or []
                    candidates = candidates if isinstance(candidates, list) else [candidates]
                    scopes = [ARTICLE_SCOPES[c] for c in ARTICLE_SCOPES if c in candidates]
                    scope_basis = "query"
                rows.append(dict(
                    url=r.get("url"), title=r.get("title") or r.get("url"), kind=r.get("kind"),
                    published=(r.get("published_at") or "")[:10] or None, seen=(r.get("first_seen_at") or "")[:10] or None,
                    relevance=r.get("relevance_hint") or "low", language=r.get("language"),
                    country=country_name(r.get("country")) if r.get("country") not in (None, "None") else MISSING,
                    groups=[GROUPS.get(g, g) for g in groups], sources=sources_ if isinstance(sources_, list) else [sources_],
                    excerpt=(r.get("evidence_excerpt") or "")[:600], report=report,
                    scopes=scopes, scope_kind=scope_kind(scopes), scope_basis=scope_basis))
        rows.sort(key=lambda r: r["seen"] or "", reverse=True)
        per_week = Counter()
        for r in rows:
            if r["seen"]:
                d = date.fromisoformat(r["seen"])
                per_week[str(d - timedelta(days=d.weekday()))] += 1
        return dict(rows=rows, total=len(rows),
                    relevance=[dict(name=k, value=sum(1 for r in rows if r["relevance"] == k)) for k in ("high", "medium", "low")],
                    languages=[dict(name=k or "?", value=v) for k, v in Counter(r["language"] for r in rows).most_common(10)],
                    per_week=[dict(monday=k, value=v) for k, v in sorted(per_week.items())],
                    in_report=sum(1 for r in rows if r["report"]))
    stamp = _mtime(path) + tuple(_mtime(ROOT / w["folder"] / "BC53.xlsx") for w in weeks())
    return _memo("articles", stamp, build)


def page_rows(rows, requested, size):
    pages = max(1, (len(rows) + size - 1) // size)
    page = min(pages, max(1, int(requested or 1)))
    return dict(rows=rows[(page - 1) * size:page * size], page=page, pages=pages, matched=len(rows))


def article_page(args):
    result = articles()
    rows = result["rows"]

    def week_of(row):
        # A publication date after first sight is an issue date (journals print future issues); use first sight.
        published, seen = row["published"], row["seen"]
        value = published if published and (not seen or published <= seen) else seen
        if not value:
            return None
        try:
            day = date.fromisoformat(value)
        except ValueError:
            return None
        return str(day - timedelta(days=day.weekday()))

    weeks = [week_of(row) for row in rows]
    options = sorted({week for week in weeks if week}, reverse=True)
    selected = args.get("week") if args.get("week") in options else None
    query = args.get("q", "").lower()
    exact = [(key, args[key]) for key in ("relevance", "language", "country") if args.get(key)]
    group, scope = args.get("group"), args.get("scope")
    matched = [
        row for row, week in zip(rows, weeks)
        if (not selected or week == selected)
        and (not query or query in f'{row["title"]} {row["url"]}'.lower())
        and all(row[key] == value for key, value in exact)
        and (not group or group in row["groups"])
        and (not args.get("in_report") or row["report"])
        and (not scope or (row["scope_kind"] == scope if scope == "Cả hai" else scope in row["scopes"]))
    ]
    return {
        **{key: value for key, value in result.items() if key != "rows"},
        **page_rows(matched, args.get("page"), 40),
        "weeks": options, "selected_week": selected,
        "groups": sorted({group for row in rows for group in row["groups"]}),
        "country_counts": Counter(row["country"] for row in rows),
    }


# ---------------------------------------------------------------- system

TASK_NOTES = {
    "BC53 weekly cut-off": "Thu thập lần cuối và chốt dữ liệu tuần trước (run_weekly.ps1).",
    "BC53 weekly report": "Dựng báo cáo nếu chưa có, rồi gửi email cho người nhận đang bật (run_report.ps1).",
    "BC53 watch": "Mục Theo dõi: đọc website, Facebook, TikTok của các đối tượng và ghi thay đổi (run_watch.ps1).",
}
TASK_LABELS = {"BC53 watch": "Lịch theo dõi"}
TASK_DAYS = ("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
RESULT_VI = {0: "Thành công", 267011: "Chưa chạy lần nào", 267009: "Đang chạy", 267014: "Đã bị dừng",
             1: "Lỗi (mã 1)", 2147942402: "Không tìm thấy tệp",
             0xC000013A: "Bị ngắt giữa chừng", 0x800710E0: "Windows từ chối chạy tác vụ"}


def schedules():
    if os.name != "nt":
        return schedule_linux.read()
    def build():
        script = ("Get-ScheduledTask -TaskName 'BC53*' | ForEach-Object { $i = $_ | Get-ScheduledTaskInfo; "
                  "[pscustomobject]@{name=$_.TaskName; state=[string]$_.State; "
                  "next=if($i.NextRunTime){$i.NextRunTime.ToString('o')}else{$null}; "
                  "last=if($i.LastRunTime -and $i.LastRunTime.Year -gt 2000){$i.LastRunTime.ToString('o')}else{$null}; "
                  "result=$i.LastTaskResult; action=(($_.Actions | ForEach-Object { $_.Arguments }) -join ' '); "
                  "triggers=(($_.Triggers | ForEach-Object { $_.CimClass.CimClassName + '|' + $_.StartBoundary + '|' + "
                  "[string][int]$_.DaysOfWeek })) } } | ConvertTo-Json -Depth 3")
        try:
            out = subprocess.run(["powershell", "-NoProfile", "-Command", script], capture_output=True, text=True,
                                 timeout=30, encoding="utf-8", errors="replace").stdout.strip()
            data = json.loads(out) if out else []
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return dict(tasks=[], error="Không đọc được Task Scheduler.")
        data = data if isinstance(data, list) else [data]
        tasks = []
        for t in data:
            trig = str(t.get("triggers") or "")
            kind = "weekly" if "Weekly" in trig else "once" if "TimeTrigger" in trig else "other"
            trigger = re.fullmatch(r"(?:MSFT_TaskWeeklyTrigger|MSFT_TaskTimeTrigger)\|(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2})[^|]*\|(\d+)", trig)
            schedule = None
            if trigger:
                day, clock, mask = trigger.groups()
                schedule = dict(date=day, time=clock, days=[name for bit, name in enumerate(TASK_DAYS) if int(mask) & (1 << bit)])
            script_name = re.search(r"(\w+\.ps1)", t.get("action") or "")
            week = re.search(r"-WeekStart (\d{4}-\d{2}-\d{2})", t.get("action") or "")
            # Windows keeps the old task names ("BC53 …"); the dashboard shows them under the product name.
            # A disabled task still reports a NextRunTime; it will not run, so show no next run.
            upcoming = t.get("next") if t.get("state") != "Disabled" else None
            tasks.append(dict(name=t.get("name"), label=TASK_LABELS.get(t.get("name")) or (t.get("name") or "").replace("BC53", "MediReport", 1), state=t.get("state"), next=upcoming, last=t.get("last"),
                              result=t.get("result"), result_vi=RESULT_VI.get(t.get("result"), f"Mã {t.get('result')}"),
                              kind=kind, schedule=schedule, script=script_name.group(1) if script_name else None,
                              week=week.group(1) if week else None,
                              note=TASK_NOTES.get(t.get("name")) or (("Thu thập và chốt dữ liệu một lần" if "cut-off" in (t.get("name") or "")
                                                             else "Gửi báo cáo một lần") if "once" in (t.get("name") or "") else "")))
        tasks.sort(key=lambda t: t["next"] or "9999")
        return dict(tasks=tasks, read_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return _memo_stale("schedules", int(time.time() // 30), build)


def _parse_ts(value):
    """PowerShell writes 7 fraction digits; Python wants at most 6."""
    return datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", r"\1", value))


def _run_week(stamp):
    day = date.fromisoformat(_local_day(stamp))
    return (day - timedelta(days=day.weekday())).isoformat()


LOG_LINE = re.compile(r"^(START|DONE|COLLECT|REPORT|BUILD|SEND|EXPORT)\b(.*)$")


def _measure(line, week):
    if not line.startswith("MEASURE "):
        return None
    try:
        row = json.loads(line.removeprefix("MEASURE "))
        if (row["week"] != week or row["key"] not in ("collect", "snapshot", "build", "send")
                or not isinstance(row["ms"], int) or row["ms"] < 0 or not isinstance(row["exit"], int)):
            return None
        start, end = _parse_ts(row["started"]), _parse_ts(row["finished"])
        if start.tzinfo is None or end.tzinfo is None or end < start:
            return None
        return row
    except (ValueError, KeyError, TypeError):
        return None


def _report_week(window):
    week = (window or "").partition("..")[0]
    try:
        day = date.fromisoformat(week)
        if not day.weekday() and window in (week, f"{week}..{day + timedelta(days=6)}"):
            return day.isoformat()
    except ValueError:
        pass
    return None


def _collection_bounds(run):
    measure = run.get("measurements", {}).get("collect")
    if measure:
        return _parse_ts(measure["started"]), _parse_ts(measure["finished"])
    return _parse_ts(run["started"]), _parse_ts(run["finished"])


def run_history():
    logs = ROOT / "data" / "logs"
    paths = sorted(logs.glob("*.log")) if logs.exists() else []
    manual = ROOT / "data" / "manual_runs"
    jobs = sorted([*manual.glob("*-build.json"), *manual.glob("*-send.json")])
    reports = weeks()

    def build():
        runs = []
        for path in paths:
            kind = path.stem.split("-")[0]
            current = None
            for raw in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
                line = raw.strip()
                m = LOG_LINE.match(line)
                if not m:
                    if current and (measure := _measure(line, current["report_week"])):
                        current["measurements"][measure["key"]] = measure
                        current["steps"][measure["key"]] = measure["exit"]
                    continue
                word, rest = m.groups()
                stamp = re.search(r"(\d{4}-\d{2}-\d{2}T[\d:.]+[+-]\d{2}:\d{2})", rest)
                if word == "START":
                    window = re.search(r"window=(\S+)", rest) or re.search(r"week=(\S+)", rest)
                    window = window.group(1) if window else None
                    starts_build = rest.lstrip().startswith("build ")
                    current = dict(kind=kind, log=path.name, started=stamp.group(1) if stamp else None,
                                   targeted="scope=routes" in rest.split(),
                                   window=window, report_week=_report_week(window), measurements={}, steps={}, finished=None)
                    runs.append(current)
                elif current is not None:
                    exit_ = re.search(r"exit=(-?\d+)", rest)
                    if word != "DONE" and exit_:
                        step = "report" if word == "BUILD" else word.lower()
                        current["steps"][step] = int(exit_.group(1))
                        if starts_build and word == "BUILD" and int(exit_.group(1)) == 0 and stamp:
                            current["build_finished"] = stamp.group(1)
                    if word == "DONE":
                        current["finished"] = stamp.group(1) if stamp else None
                        if exit_:
                            step = "collect" if kind == "collection" else "done"
                            current["steps"][step] = int(exit_.group(1))
                        e = re.search(r"export_exit=(-?\d+)", rest)
                        if e:
                            current["steps"]["export"] = int(e.group(1))
        for path in jobs:
            try:
                job = read_json(path)
                if job.get("scope", "week") != "week" or not _report_week(job.get("week")):
                    continue
                log = path.with_suffix(".log")
                lines = log.read_text(encoding="utf-8-sig", errors="replace").splitlines() if log.exists() else []
            except (OSError, ValueError):
                continue
            measures = {row["key"]: row for line in lines if (row := _measure(line.strip(), job["week"]))}
            kind = path.stem.rsplit("-", 1)[-1]
            step = "send" if kind == "send" else "report"
            steps = {step: job["exit"]} if job.get("exit") is not None else {}
            runs.append(dict(kind=kind, log=log.name, started=job.get("started"), finished=job.get("finished"),
                             targeted=False, window=job["week"], report_week=job["week"], steps=steps, measurements=measures))
        for r in runs:
            r["run_week"] = _run_week(r["started"]) if r["started"] else None
            if r["started"] and r["finished"]:
                a, b = (_parse_ts(x) for x in (r["started"], r["finished"]))
                r["minutes"] = round((b - a).total_seconds() / 60, 1)
            else:
                r["minutes"] = None
            r["ok"] = r["finished"] is not None and all(v == 0 for k, v in r["steps"].items() if k != "collect")
            r["collection_minutes"] = None
            if r["started"] and r["finished"] and "collect" in r["steps"]:
                start, end = _collection_bounds(r)
                collect = r["measurements"].get("collect")
                seconds = collect["ms"] / 1000 if collect else (end - start).total_seconds()
                r["collection_minutes"] = round(seconds / 60, 1)
        # Items each finished run brought in (owner 26/11): route results logged between its START and DONE.
        if store.exists(db):
            with closing(store.connect(db, readonly=True)) as c:
                for r in runs:
                    r["found"] = r["added"] = r["routes"] = None
                    if not (r["started"] and r["finished"] and "collect" in r["steps"]):
                        continue
                    a, b = (x.astimezone(timezone.utc).isoformat(timespec="seconds") for x in _collection_bounds(r))
                    routes, found, added = c.execute("SELECT COUNT(*), SUM(found), SUM(added) FROM runs WHERE observed_at BETWEEN ? AND ?",
                                                     (a, b)).fetchone()
                    if routes:
                        r.update(routes=routes, found=found or 0, added=added or 0)
        runs.sort(key=lambda r: _parse_ts(r["started"]) if r["started"] else datetime.min.replace(tzinfo=timezone.utc), reverse=True)
        costs = []
        for w in sorted(reports, key=lambda w: w["monday"]):
            m = bundle(w["monday"])["meta"]
            c = m.get("cost_usd") or {}
            if c.get("jev") is not None and c.get("luna") is not None:
                costs.append(dict(monday=w["monday"], kind=w["kind"], jev=c["jev"], luna=c["luna"],
                                  calls=m.get("calls"), built_at=m.get("built_at")))
        return dict(runs=runs, costs=costs)
    db = ROOT / "data" / "collection.sqlite3"
    job_logs = [path.with_suffix(".log") for path in jobs]
    manifests = [ROOT / w["folder"] / "manifest.json" for w in reports]
    return _memo("runs", _mtime(*paths, *jobs, *job_logs, *manifests) + store.stamp(db), build)


def run_history_view(week=None, started=None, *, all_weeks=False):
    history = run_history()
    weeks_with_runs = {r["report_week"] for r in history["runs"] if r["report_week"]}
    available = sorted(weeks_with_runs | {w["monday"] for w in weeks()}, reverse=True)
    selected = week if week in available else next(iter(available), None)
    if all_weeks:
        selected = None
    return dict(history, weeks=available, week=selected,
                profile=collection_profile(report_week=selected, started=started, allow_targeted=True))


def recipients_view():
    from delivery import DATABASE, recipient_settings
    people = recipient_settings()
    attempts = defaultdict(list)
    if store.exists(DATABASE):
        with closing(store.connect(DATABASE)) as db:
            for run_id, email, state in db.execute("SELECT run_id, email, state FROM send_attempts ORDER BY run_id DESC"):
                attempts[email].append(dict(run=run_id, state=state))
            sent = [s for (s,) in db.execute("SELECT sent_at FROM deliveries ORDER BY sent_at DESC")]
    else:
        sent = []
    try:
        import report_operations
        sender = report_operations.sender_address() if report_operations.mail_ready() else None
    except Exception:  # noqa: BLE001 - the page still lists recipients when mail is not configured
        sender = None
    return dict(recipients=[dict(p, attempts=attempts.get(p["email"], [])[:8]) for p in people],
                sender=sender, deliveries=sent[:20])


# ---------------------------------------------------------------- bottlenecks (20/11/2026)
# Each page shows where the pipeline is stuck right now and why, computed from the same files as its figures.
# Item: level ("bad" nghẽn, "warn" cần theo dõi, "good" ổn), where, why, evidence (file/table), link (page + params).

PLATFORM = {
    "x_recent": "X (Scweet)", "youtube_ytdlp": "YouTube (yt-dlp)", "youtube_search": "YouTube API", "youtube_feed": "YouTube RSS",
    "apify_threads": "Threads (Apify)", "apify_x": "X (Apify)", "apify_tiktok": "TikTok (Apify)", "apify_facebook": "Facebook (Apify)",
    "apify_instagram": "Instagram (Apify)", "apify_xhs": "Xiaohongshu (Apify)", "apify_naver": "Naver (Apify)",
    "apify_naver_place": "Naver Place (Apify)", "reddit_arctic": "Reddit",
    "bing_news": "Bing News", "rss": "RSS", "web": "Web crawl", "bluesky_search": "Bluesky", "openalex": "OpenAlex",
    "gdelt_doc": "GDELT", "naver_news": "Naver News", "naver_cafe": "Naver Cafe", "bilibili_search": "Bilibili",
}


def platform_of(source_id, registry):
    mode = (registry.get(source_id) or {}).get("mode")
    if not mode and "-x-" in source_id:
        mode = "x_recent"
    return PLATFORM.get(mode, mode or "Khác")


def report_platform(source_id, registry):
    mode = (registry.get(source_id) or {}).get("mode", "")
    if mode.startswith("youtube_"):
        return "YouTube"
    if mode == "apify_tiktok":
        return "TikTok"
    if mode in {"apify_naver", "apify_naver_place", "naver_news", "naver_cafe"}:
        return "Naver"
    label = platform_of(source_id, registry)
    names = {"brave_web": "Brave Search", "newsletter_imap": "Gmail", "europe_pmc": "Europe PMC",
             "crossref": "Crossref", "mastodon_tag": "Mastodon"}
    return names.get(label, label.split(" (", 1)[0])


def _error_kind(detail):
    d = detail or ""
    for key, label in (("ACCOUNTS_EXHAUSTED", "tài khoản X hết lượt"), ("AccountPool", "tài khoản X hết lượt"),
                       ("402", "hết tiền/hết hạn mức (HTTP 402)"), ("429", "bị giới hạn tốc độ (HTTP 429)"),
                       ("403", "bị chặn (HTTP 403)"), ("CERTIFICATE", "lỗi chứng chỉ SSL"), ("timed out", "quá thời gian chờ"),
                       ("Timeout", "quá thời gian chờ"), ("Scweet failed", "Scweet lỗi khi đọc X")):
        if key in d:
            return label
    return (d.split(":")[0] or "lỗi khác")[:60]


def _collection_timeline(origin, intervals):
    """Merge overlapping intervals per platform while preserving idle gaps."""
    grouped = defaultdict(list)
    duration = 0
    for start, end, platform in sorted(intervals):
        left = round(max(0, (start - origin).total_seconds()), 3)
        right = round((end - origin).total_seconds(), 3)
        if right <= left:
            continue
        lane = grouped[platform]
        if lane and left <= lane[-1][1]:
            lane[-1][1] = max(lane[-1][1], right)
        else:
            lane.append([left, right])
        duration = max(duration, right)
    return duration, dict(grouped)


def collection_profile(week=None, *, report_week=None, started=None, allow_targeted=False):
    """Profile a selected collection or the latest full collection in the requested week."""
    from collect import host_key

    candidates = [r for r in run_history()["runs"] if "collect" in r["steps"]
                  and r["started"] and r["finished"] and (not week or r["run_week"] == week)
                  and (not report_week or r["report_week"] == report_week)]
    if started:
        run = next((r for r in candidates if r["started"] == started), None)
    else:
        run = next((r for r in candidates if not r["targeted"]), candidates[0] if (week or allow_targeted) and candidates else None)
    db = ROOT / "data" / "collection.sqlite3"
    if not run or not store.exists(db):
        return None
    registry = read_json(ROOT / "sources.json")
    origin, finished = _collection_bounds(run)
    start, end = (stamp.astimezone(timezone.utc).isoformat(timespec="seconds") for stamp in (origin, finished))
    per = defaultdict(lambda: dict(minutes=0.0, routes=0, found=0, errors=0, kinds=Counter()))
    groups = defaultdict(Counter)
    intervals = []
    with closing(store.connect(db, readonly=True)) as c:
        for source, status, found, ms, detail, observed in c.execute(
                "SELECT source_id, status, found, duration_ms, detail, observed_at FROM runs WHERE observed_at BETWEEN ? AND ?", (start, end)):
            platform = platform_of(source, registry)
            p = per[platform]
            route = registry.get(source)
            if route and status in ("ok", "error") and ms:
                group = host_key(route)
                label = group
                if group.startswith("apify.com/"):
                    label = f"Apify · {platform.removesuffix(' (Apify)')}"  # accounts are not shown (01/12/2026)
                elif group == "playwright":
                    label = "Trình duyệt Playwright"
                groups[platform][label] += 1
                finish = _parse_ts(observed)
                intervals.append((finish - timedelta(milliseconds=ms), finish, platform))
            p["minutes"] += (ms or 0) / 60000
            p["routes"] += 1
            p["found"] += found or 0
            if status == "error":
                p["errors"] += 1
                p["kinds"][_error_kind(detail)] += 1
    duration, timeline = _collection_timeline(origin, intervals)
    total = sum(p["minutes"] for p in per.values()) or 1
    rows = sorted(({"name": k, "routes": v["routes"], "found": v["found"], "errors": v["errors"],
                    "minutes": round(v["minutes"], 1), "share": round(100 * v["minutes"] / total),
                    "kinds": dict(v["kinds"].most_common(3)), "groups": dict(groups[k].most_common()),
                    "segments": timeline.get(k, [])} for k, v in per.items()), key=lambda r: -r["minutes"])
    return dict(run=run, platforms=rows, route_minutes=round(total, 1), timeline_seconds=duration)


def _vnf(x):
    return f"{x:.1f}".replace(".", ",")


FIXES = (
    ("Thu thập ·", "Giãn nhịp gọi và không chạy nhiều tuyến cùng một máy chủ liền nhau (lỗi 429); tuyến lỗi ở mọi lượt thì tắt "
                   "hoặc đổi nguồn trong Kho nguồn. Nền tảng tốn nhiều thời gian mà ít bài: giảm số bài tối đa mỗi tuyến."),
    ("Thu thập", "Chạy lượt thu thập đầy đủ ở Chạy thủ công rồi xem lại trang Lịch sử chạy."),
    ("Tuyến lỗi", "Mở Kho nguồn, lọc “Đang lỗi”, đọc lỗi của lượt gần nhất, rồi sửa khóa, giãn nhịp gọi hoặc tắt tuyến."),
    ("Tuyến lâu không có tin", "Đổi từ khóa sang thuật ngữ địa phương hoặc tắt tuyến để bớt thời gian chạy."),
    ("Năng suất", "Giữ các tuyến có nhiều bài liên quan, tắt tuyến cả tháng không ra bài; thay trang không liên quan bằng nguồn chuyên ngành."),
    ("Lịch thứ Hai", "Xem thời lượng thu thập ở Lịch sử chạy và khoảng cách giữa lịch chốt dữ liệu và lịch gửi ở Lịch tự động."),
    ("Lịch ·", "Xem nhật ký lần chạy trên Lightsail (journalctl của unit medireport tương ứng), sửa rồi chạy lại ở Chạy thủ công."),
    ("Sàng lọc ·", "Đọc mẫu tin bị loại ở tab Phễu sàng lọc; nhóm nguồn bị loại gần hết thì siết từ khóa lúc thu hoặc tắt tuyến lạc đề."),
    ("Viết tóm tắt", "Mở Kiểm tra, nhóm cờ “Kiểm chứng nội dung”: đối chiếu với bài gốc rồi xác nhận hoặc sửa tóm tắt."),
    ("Gán quốc gia", "Mở Kiểm tra, nhóm cờ “Nguồn và quốc gia”, gán nước cho các tin có căn cứ."),
    ("Gắn chủ đề", "Bổ sung từ khóa cho các tin chưa khớp chủ đề (THEMES trong dashboard_data.py)."),
    ("Mốc so sánh", "Chờ đủ 4 tuần chạy chính thức liền nhau; trước đó xu hướng chỉ để tham khảo."),
    ("Hồ sơ quốc gia", "Mở Hồ sơ quốc gia của nước đó và bấm “Lập hồ sơ” hoặc “Cập nhật hồ sơ” (khoảng 0,001 USD mỗi nước)."),
    ("Gửi email", "Kiểm tra tài khoản gửi và người nhận ở Kho tài khoản; gửi lại cho địa chỉ lỗi ở Chạy thủ công."),
    ("Kho tin ·", "Siết từ khóa hoặc lọc lúc thu ở các tuyến trả nhiều tin mức thấp."),
    ("Từ kho tới báo cáo", "Không cần sửa: phần lớn tin bị loại đúng ở khâu sàng lọc. Chỉ xem lại nếu tin đúng bị loại (tab Phễu sàng lọc)."),
    ("Chạy tay", "Đợi tác vụ xong, hoặc đọc nhật ký ở Chạy thủ công rồi chạy lại."),
    ("Kiểm tra", "Mở Kiểm tra, hàng “Cần xử lý”: tin xếp hạng cao ở trên, xử lý từ trên xuống."),
    ("Theo dõi", "Mở đối tượng ở trang Theo dõi, bấm “Kiểm tra lại” cho link lỗi; link bị chặn lâu dài thì thay link khác."),
    ("Lịch theo dõi", "Kiểm tra unit medireport-watch trên Lightsail (systemctl list-timers)."),
)


def _fix_for(where):
    return next((text for prefix, text in FIXES if (where or "").startswith(prefix)), None)


def _item(level, where, why, evidence, link=None):
    return dict(level=level, where=where, why=why, evidence=evidence, fix=_fix_for(where),
                link=dict(page=link[0], params=link[1]) if link else None)


def _collect_items():
    return _collection_bottlenecks(collection_profile())


def _collection_bottlenecks(prof):
    if not prof:
        return [_item("warn", "Thu thập", "Chưa có lượt chạy đầy đủ nào trong log để đo.", "data/logs/weekly-*.log")]
    out = []
    top = prof["platforms"][0]
    run = prof["run"]
    out.append(_item("bad" if top["share"] >= 30 else "warn", f"Thu thập · {top['name']}",
                     f"Chiếm {_vnf(top['minutes'])} phút-tuyến ({top['share']}% thời gian thu thập) mà chỉ ra {top['found']} bài"
                     + (f"; {top['errors']}/{top['routes']} tuyến lỗi ({', '.join(top['kinds'])})" if top["errors"] else "")
                     + f". Cả lượt mất {_vnf(run['minutes'])} phút (các tuyến chạy song song).",
                     f"collection.sqlite3 → runs.duration_ms, lượt {run['started'][:16].replace('T', ' ')}", ("history", {})))
    broken = [p for p in prof["platforms"] if p["errors"] and p["errors"] >= p["routes"] * 0.5 and p is not top]
    for p in broken[:2]:
        out.append(_item("bad", f"Thu thập · {p['name']}", f"{p['errors']}/{p['routes']} tuyến lỗi: {', '.join(p['kinds'])}. "
                         f"Nền tảng này gần như không mang về bài nào ({p['found']} bài).",
                         "collection.sqlite3 → runs.status, runs.detail", ("sources", {"state": "failing,erroring"})))
    return out


def _ts(value):
    return datetime.fromisoformat(re.sub(r"(\.\d{6})\d+", lambda m: m.group(1), value))


def _schedule_items():
    out = []
    prof = collection_profile()
    tasks = schedules().get("tasks") or []
    cut = next((t for t in tasks if t["name"] == "BC53 weekly cut-off"), None)
    rep = next((t for t in tasks if t["name"] == "BC53 weekly report"), None)
    if cut and rep and cut["next"] and rep["next"] and prof and prof["run"]["minutes"]:
        gap = (_ts(rep["next"]) - _ts(cut["next"])).total_seconds() / 60
        m = prof["run"]["minutes"]
        if m >= gap:
            out.append(_item("bad", "Lịch thứ Hai",
                             f"Lượt thu thập đầy đủ gần nhất mất {_vnf(m)} phút, nhưng lịch gửi chạy {int(gap)} phút sau lịch thu thập. "
                             "Nếu lượt thu thập chưa xong, tác vụ gửi có thể dựng báo cáo khi dữ liệu tuần chưa chốt.",
                             "Task Scheduler + data/logs/weekly-*.log", ("schedules", {})))
        elif m >= gap * 0.75:
            out.append(_item("warn", "Lịch thứ Hai",
                             f"Lượt thu thập gần nhất mất {_vnf(m)}/{int(gap)} phút cho phép; còn ít biên.", "data/logs/weekly-*.log", ("schedules", {})))
    for t in tasks:
        if t["result"] not in (0, 267011, 267009, None):
            out.append(_item("bad", f"Lịch · {t['label']}", f"Lần chạy trước báo: {t['result_vi']}.", "Task Scheduler → LastTaskResult", ("schedules", {})))
    return out


DROP_REASON = {"screening": "Jev/Luna đánh giá ngoài phạm vi hoặc ít giá trị", "published_before": "đăng trước kỳ",
               "seeding": "bài seeding", "vượt giới hạn nghiên cứu": "vượt giới hạn tin nghiên cứu"}
PLANNED_DROP = "lạc chủ đề lúc thu"  # filtered on purpose at collection time: by design, not a bottleneck


def _screen_items(monday, *, analysis=True):
    b = bundle(monday, analysis=analysis)
    m = b["meta"]
    out = []
    rows = []
    for g, c in m["groups"].items():
        planned = (c.get("reasons") or {}).get(PLANNED_DROP, 0)
        collected, dropped = c["collected"] - planned, c["dropped"] - planned
        reasons = {k: v for k, v in (c.get("reasons") or {}).items() if k != PLANNED_DROP}
        if collected >= 10 and not g.startswith("Chưa rõ"):  # rebuilt weeks lack the group of old rows
            rows.append((g, collected, dropped, reasons, planned))
    rows.sort(key=lambda r: -(r[2] / r[1]))
    if rows and rows[0][2] / rows[0][1] >= 0.6:
        g, collected, dropped, reasons, planned = rows[0]
        rate = round(100 * dropped / collected)
        reason = max(reasons.items(), key=lambda kv: kv[1]) if reasons else None
        out.append(_item("bad" if rate >= 90 else "warn", f"Sàng lọc · {g}",
                         f"{rate}% bài của nhóm này bị loại ở khâu sàng lọc ({dropped}/{collected})"
                         + (f", chủ yếu vì {DROP_REASON.get(reason[0], reason[0])} ({reason[1]} bài)" if reason else "")
                         + (f". Không tính {planned} bài đã lọc lúc thu theo thiết kế." if planned else "."),
                         f"manifest.json tuần {_vn(monday)} → overview.groups", ("report", {"period": f"week:{monday}", "tab": "funnel"})))
    unverified = sum(1 for s in b["stories"] if any("chưa được xác minh" in c or "Chưa tóm tắt" in c for c in s["check"]))
    week_link = {"period": f"week:{monday}"}
    if unverified:
        out.append(_item("warn" if unverified / max(1, len(b["stories"])) < 0.1 else "bad", "Viết tóm tắt",
                         f"{unverified} tin bị ẩn tóm tắt vì kiểm chứng không qua; các tin này bị đẩy xuống dưới top.",
                         f"BC53.xlsx tuần {_vn(monday)} → cột “Cần kiểm tra”", ("review", {"week": monday})))
    unknown = sum(1 for s in b["stories"] if s["country"] == MISSING)
    if unknown and unknown / max(1, len(b["stories"])) >= 0.08:
        out.append(_item("warn", "Gán quốc gia", f"{unknown} tin ({round(100 * unknown / len(b['stories']))}%) chưa xác định được quốc gia; "
                         "biểu đồ quốc gia thiếu phần này.", f"BC53.xlsx tuần {_vn(monday)} → cột “Quốc gia”",
                         ("report", dict(week_link, country=MISSING))))
    return out


def _delivery_items():
    view = recipients_view()
    out = []
    if not view["sender"]:
        out.append(_item("bad", "Gửi email", "Chưa cấu hình tài khoản gửi (Gmail OAuth hoặc SMTP), lịch gửi tự động sẽ không gửi được.", ".env → Gmail", ("accounts", {})))
    enabled = [r for r in view["recipients"] if r["enabled"]]
    if not enabled:
        out.append(_item("bad", "Gửi email", "Không có người nhận nào đang bật.", "delivery.sqlite3 → recipients", ("accounts", {})))
    failed = [(r["email"], r["attempts"][0]["run"]) for r in enabled
              if r["attempts"] and r["attempts"][0]["state"] not in ("sent", "pending")]
    if failed:
        out.append(_item("bad", "Gửi email", f"{len(failed)} địa chỉ có lần gửi gần nhất không thành công, ví dụ {failed[0][0]} ({failed[0][1]}).",
                         "delivery.sqlite3 → send_attempts", ("accounts", {})))
    if not view["deliveries"] and enabled and view["sender"]:
        out.append(_item("warn", "Gửi email", "Chưa có lần gửi báo cáo nào được ghi nhận; lần gửi đầu tiên sẽ cho biết đường gửi đã ổn chưa.",
                         "delivery.sqlite3 → deliveries, send_attempts", ("accounts", {})))
    return out


def _watch_items():
    """Điểm nghẽn của mục Theo dõi: link bị chặn hoặc lỗi, Lịch theo dõi lâu chưa chạy (04/12/2026)."""
    import watchlist
    view = watchlist.overview()
    if not view["targets"]:
        return []
    out = []
    blocked = [(t["name"], l) for t in view["targets"] if t["active"] for l in t["links"] if l["level"] == "blocked"]
    if blocked:
        name, link = blocked[0]
        out.append(_item("warn", "Theo dõi", f"{len(blocked)} link không lấy được dữ liệu, ví dụ {name}: {link['reason']}",
                         "watch.sqlite3 → watch_links", ("watch", {})))
    run = view["last_run"]
    if run is None:
        out.append(_item("warn", "Lịch theo dõi", "Lịch theo dõi chưa chạy lượt nào; các link chưa được kiểm.",
                         "watch.sqlite3 → watch_runs", ("watch", {})))
    elif datetime.fromisoformat(run["started_at"]) < datetime.now(timezone.utc) - timedelta(days=8):
        out.append(_item("warn", "Lịch theo dõi", f"Lượt gần nhất từ {run['started_at'][:10]}, quá một tuần.",
                         "watch.sqlite3 → watch_runs", ("watch", {})))
    return out


def _source_items():
    s = sources()
    registry = read_json(ROOT / "sources.json")
    out = []
    bad = [r for r in s["routes"] if r["state"] in ("failing", "erroring")]
    if bad:
        by = Counter(platform_of(r["id"], registry) for r in bad)
        name, n = by.most_common(1)[0]
        prof = collection_profile()
        kinds = next((p["kinds"] for p in (prof or {}).get("platforms", []) if p["name"] == name), {})
        cause = f" Lỗi ở lượt chạy gần nhất: {', '.join(f'{k} ({v} lần)' for k, v in kinds.items())}." if kinds else ""
        out.append(_item("bad", f"Tuyến lỗi · {name}", f"{len(bad)} tuyến đang lỗi, nhiều nhất là {name} ({n} tuyến).{cause} "
                         "Tuyến lỗi tốn thời gian chạy mà không mang về bài.", "route_health.json → state; collection.sqlite3 → runs.detail",
                         ("sources", {"state": "failing,erroring"})))
    dormant = [r for r in s["routes"] if r["state"] == "dormant"]
    if dormant:
        out.append(_item("warn", "Tuyến lâu không có tin", f"{len(dormant)} tuyến chạy được nhưng lâu không tìm thấy bài; nên đổi truy vấn hoặc tắt.",
                         "route_health.json → state = dormant", ("sources", {"state": "dormant"})))
    groups = [g for g in s["by_group"] if g["routes"]]
    low = min(groups, key=lambda g: g["relevant"] / g["routes"], default=None)
    if low and low["relevant"] / low["routes"] < 2:
        out.append(_item("warn", f"Năng suất · {low['name']}", f"{low['routes']} tuyến chỉ mang về {low['relevant']} bài liên quan "
                         f"(khoảng {_vnf(low['relevant'] / low['routes'])} bài/tuyến) từ trước đến nay.", "route_health.json → relevant_items",
                         ("sources", {"group": low["name"]})))
    return out


def _article_items():
    a = articles()
    out = []
    low = next(x["value"] for x in a["relevance"] if x["name"] == "low")
    if a["total"] and low / a["total"] >= 0.3:
        by = Counter(g for r in a["rows"] if r["relevance"] == "low" for g in r["groups"])
        g, n = by.most_common(1)[0] if by else ("?", 0)
        out.append(_item("warn", f"Kho tin · {g}", f"{round(100 * low / a['total'])}% kho ({low} tin) ở mức liên quan thấp; "
                         f"nhóm “{g}” góp nhiều nhất ({n} tin). Các tin này gần như luôn bị loại ở khâu sàng lọc.",
                         "items.jsonl → relevance_hint", ("articles", {"relevance": "low", "group": g})))
    share = a["in_report"] / a["total"] if a["total"] else 0
    out.append(_item("warn" if share < 0.2 else "good", "Từ kho tới báo cáo",
                     f"{a['in_report']}/{a['total']} tin ({round(100 * share)}%) từng vào một báo cáo. Phần còn lại bị loại, nằm ngoài cửa sổ tuần, "
                     "hoặc thuộc tuần chưa dựng.", "items.jsonl ↔ BC53.xlsx các tuần", ("articles", {"in_report": "1"})))
    return out


def _job_items():
    jobs_dir = ROOT / "data" / "manual_runs"
    jobs = []
    if jobs_dir.exists():
        for p in sorted(jobs_dir.glob("*.json"), reverse=True)[:5]:
            try:
                jobs.append(json.loads(p.read_text(encoding="utf-8")))
            except ValueError:
                continue
    running = next((j for j in jobs if j.get("finished") is None), None)
    if running:
        return [_item("warn", f"Chạy tay · {running['label']}", f"Đang chạy từ {running['started'][11:16]} UTC; tác vụ khác phải đợi.",
                      f"data/manual_runs/{running['log']}", ("runs", {}))]
    failed = next((j for j in jobs if j.get("exit") not in (0, None)), None)
    if failed:
        return [_item("bad", f"Chạy tay · {failed['label']}", f"Lần chạy tuần {_vn(failed['week'])} kết thúc với mã lỗi {failed['exit']}.",
                      f"data/manual_runs/{failed['log']}", ("runs", {}))]
    return []


def _trend_items(week=None):
    t = trends(week)
    out = []
    if t["stories"] and t["untagged"] / t["stories"] >= 0.25:
        out.append(_item("warn", "Gắn chủ đề", f"{t['untagged']}/{t['stories']} tin tuần này ({round(100 * t['untagged'] / t['stories'])}%) "
                         "không khớp chủ đề nào trong bộ từ khóa, nên không được tính vào xu hướng.", "dashboard_data.THEMES",
                         ("trends", {"week": t["week"]})))
    if len(t["base_weeks"]) < 4 or (t["base_weeks"] and (date.fromisoformat(t["week"]) - date.fromisoformat(t["base_weeks"][0])).days > 35):
        out.append(_item("warn", "Mốc so sánh", f"Tuần này được so với {len(t['base_weeks'])} tuần có dữ liệu trước đó "
                         f"({', '.join(_vn(w) for w in t['base_weeks'])}); các tuần này không liền nhau nên xu hướng chỉ mang tính tham khảo.",
                         "reports/*/manifest.json", ("trends", {})))
    return out


def _country_items():
    latest = periods()["latest"]
    b = bundle(latest)
    unknown = sum(1 for s in b["stories"] if s["country"] == MISSING)
    if unknown:
        return [_item("warn", "Gán quốc gia", f"{unknown} tin tuần {_vn(latest)} chưa có quốc gia nên không xuất hiện trong xu hướng theo nước.",
                      f"BC53.xlsx tuần {_vn(latest)} → cột “Quốc gia”", ("report", {"period": f"week:{latest}", "country": MISSING}))]
    return []


PROFILE_STALE_NEW = 5  # new stories since the profile before the bell calls it stale (and at least 20% more)


def _profile_items():
    # Recounted at most once a minute, or when a profile is saved: 0,3 s per bell otherwise.
    stamp = (_mtime(PROFILE_PATH) if PROFILE_PATH.exists() else 0, int(time.time() // 60))
    return _memo("profile-bell", stamp, _profile_bell)


def _profile_bell():
    cache = _profile_cache()
    eligible = [c["name"] for c in country_trends()["countries"] if c["total"] >= 3]
    missing = [c for c in eligible if c not in cache]
    counts = Counter(s["country"] for s in _all_stories() if s["id"])
    stale = []
    for c in eligible:
        if c in cache:
            built = int(cache[c].get("inputs") or 0)
            new = counts[c] - built
            if new >= max(PROFILE_STALE_NEW, 0.2 * built):
                stale.append(c)
    stale.sort(key=lambda c: -(counts[c] - int(cache[c].get("inputs") or 0)))
    out = []
    if missing:
        out.append(_item("warn", "Hồ sơ quốc gia", f"{len(missing)}/{len(eligible)} nước đủ dữ liệu (từ 3 tin) chưa có hồ sơ, ví dụ "
                         f"{', '.join(missing[:3])}.", "data/country_profiles.json", ("profiles", {"country": missing[0]})))
    if stale:
        out.append(_item("warn", "Hồ sơ quốc gia", f"{len(stale)} hồ sơ có nhiều tin mới chưa đưa vào (từ {PROFILE_STALE_NEW} tin "
                         f"và 20% trở lên): {', '.join(stale[:3])}.",
                         "data/country_profiles.json → digest", ("profiles", {"country": stale[0]})))
    return out


def _review_items(week):
    import story_review
    view = story_review.view({"week": week, "kind": "action", "status": "pending"})
    pending = view["counts"]["pending"]
    if not pending:
        return []
    return [_item("warn", "Kiểm tra", f"{pending} tin tuần {_vn(week)} có cờ cần người đối chiếu.",
                  "Trang Kiểm tra → hàng “Cần xử lý”", ("review", {"week": week}))]


def _kite_items():
    """Kite (chatbot): độ trễ p90 và tỷ lệ câu không trả lời được, tính từ data/chat/log.jsonl."""
    path = ROOT / "data" / "chat" / "log.jsonl"
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()] if path.exists() else []
    fresh = [r for r in rows if not r.get("cached") and r.get("elapsed_ms") is not None]
    if not fresh:
        return []
    ms = sorted(r["elapsed_ms"] for r in fresh)
    p90 = ms[min(len(ms) - 1, int(0.9 * len(ms)))]
    empty = sum(1 for r in rows if (r.get("notice") or "").startswith(MISSING))
    out = [_item("warn" if p90 > 12000 else "good", "Kite · độ trễ",
                 f"p90 {p90 / 1000:.1f} giây trên {len(fresh)} câu không lấy từ bộ nhớ đệm (mục tiêu dưới 12 giây).",
                 "data/chat/log.jsonl → elapsed_ms")]
    if rows:
        share = 100 * empty / len(rows)
        out.append(_item("warn" if share > 30 else "good", "Kite · câu không có dữ liệu",
                         f"{empty}/{len(rows)} câu ({share:.0f}%) trả lời “{MISSING}”. Xem các câu này để biết nên thêm nguồn nào.",
                         "data/chat/log.jsonl → notice"))
    return out


NO_CHECKS = {"block", "pipeline", "subscriptions"}  # pages with no bottleneck of their own (08/12/2026)


def bottlenecks(page, week=None):
    known = [w["monday"] for w in periods()["weeks"]]
    latest = periods()["latest"]
    week = week if week in known else latest
    builders = {
        "overview": lambda: _collect_items()[:1] + _schedule_items()[:1] + (_screen_items(week)[:1] if week else []) + _delivery_items()[:1],
        "report": lambda: _screen_items(week) if week else [],
        "sources": lambda: _source_items() + _collect_items()[1:],
        "articles": _article_items,
        "accounts": _delivery_items,
        "watch": _watch_items,
        "schedules": _schedule_items,
        "runs": lambda: _job_items() + _schedule_items()[:1],
        "history": _collect_items,
        "trends": lambda: _trend_items(week),
        "countries": _country_items,
        "profiles": _profile_items,
        "kite": _kite_items,
        "review": lambda: _review_items(week) if week else [],
        **{name: list for name in NO_CHECKS},
    }
    if page not in builders:
        raise ValueError(page)
    items = builders[page]()
    order = {"bad": 0, "warn": 1, "good": 2}
    items.sort(key=lambda i: order[i["level"]])
    return dict(page=page, week=week, checks=page not in NO_CHECKS, items=items,
                checked_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))


# ---------------------------------------------------------------- paid vs free sources (20/11/2026)
# Apify is the only paid provider (TikHub removed from the system 04/12/2026).
# Brave Search, YouTube Data API and Naver API use their free allowances.
# Apify costs are real: each Apify actor run (usageTotalUsd) is matched to the route whose collection run covers it in time.

QUOTA_FREE = {"youtube_search": "YouTube Data API", "naver_news": "Naver API", "naver_cafe": "Naver API",
              "brave_web": "Brave Search API"}
MODE_ACTOR = {
    "apify_tiktok": "clockworks/free-tiktok-scraper", "apify_facebook": "apify/facebook-search-scraper",
    "apify_xhs": "socialdatax/socialdatax-xhs-data-api", "apify_instagram": "apify/instagram-hashtag-scraper",
    "apify_threads": "automation-lab/threads-scraper", "apify_x": "kaitoeasyapi/twitter-x-data-tweet-scraper-pay-per-result-cheapest", "apify_naver": "huggable_quote/naver-blog-cafe-scraper",
    "apify_naver_place": "huggable_quote/naver-place-reviews-scraper",
}
# Costs are read from every account; the dashboard shows Apify as one provider, not per account (owner, 01/12/2026).
APIFY_ACCOUNTS = ("BC53_APIFY_TOKEN", "BC53_APIFY_TOKEN_2", "BC53_APIFY_TOKEN_3")
_ACTOR_NAMES = {}  # actor id -> "user/name"; ids never change, so this lives for the whole server run


def billing_of(row):
    mode = row.get("mode") or ""
    if mode.startswith("apify_"):
        return "paid", "Apify"
    if mode in QUOTA_FREE:
        return "free", f"{QUOTA_FREE[mode]} (hạn mức miễn phí)"
    return "free", None


def _apify_get(token, path):
    import urllib.request
    request = urllib.request.Request("https://api.apify.com/v2" + path, headers={"Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)["data"]


def apify_accounts():
    """Per account: this month's usage and plan, and its actor runs (newest 1000) with actor names. Cached 10 minutes."""
    def build():
        from eval_screen import env
        out = {}
        for name in APIFY_ACCOUNTS:
            token = env(name)
            if not token:
                out[name] = dict(error="chưa cấu hình")
                continue
            try:
                limits = _apify_get(token, "/users/me/limits")
                history = _apify_get(token, "/actor-runs?desc=1&limit=1000")
                runs = history["items"]
                names = _ACTOR_NAMES
                for act in {r["actId"] for r in runs} - set(names):
                    try:
                        a = _apify_get(token, f"/acts/{act}")
                        names[act] = f"{a.get('username')}/{a.get('name')}"
                    except Exception:  # noqa: BLE001 - a deleted actor keeps its id
                        names[act] = act
                ceiling = min(float(env("BC53_APIFY_MONTHLY_CEILING") or 4.5), float(limits["limits"]["maxMonthlyUsageUsd"]))
                out[name] = dict(used=float(limits["current"]["monthlyUsageUsd"]), plan=float(limits["limits"]["maxMonthlyUsageUsd"]),
                                 ceiling=ceiling, truncated=history.get("total", len(runs)) > len(runs), cycle_end=(limits.get("monthlyUsageCycle") or {}).get("endAt"),
                                 runs=[dict(actor=names.get(r["actId"], r["actId"]), started=r.get("startedAt"),
                                            usd=r.get("usageTotalUsd"), status=r.get("status")) for r in runs])
            except Exception as exc:  # noqa: BLE001 - the page still shows routes when Apify cannot be reached
                out[name] = dict(error=f"không đọc được Apify ({type(exc).__name__})")
        return out
    return _memo_stale("apify", int(time.time() // 600), build)


def apify_total(accounts):
    """All Apify accounts as one line: summed use, ceiling and plan; the earliest cycle end (next reset)."""
    read = [v for v in accounts.values() if not v.get("error")]
    if not read:
        return dict(name="Apify", error="không đọc được Apify")
    return dict(name="Apify", used=round(sum(v["used"] for v in read), 4), ceiling=round(sum(v["ceiling"] for v in read), 2),
                plan=round(sum(v["plan"] for v in read), 2), error=None,
                cycle_end=min((v["cycle_end"] for v in read if v.get("cycle_end")), default=None))


def route_costs():
    """{route_id: {last_usd, last_at, d30_usd, runs}} for Apify routes. Each Apify actor run is given to exactly one
    route run: the one on the same account and actor whose time span contains the run's start (closest start wins)."""
    registry = read_json(ROOT / "sources.json")
    accounts = apify_accounts()
    db = ROOT / "data" / "collection.sqlite3"
    since = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
    spans = defaultdict(list)  # (account, actor) -> [(start, end, source, observed)]
    with closing(store.connect(db, readonly=True)) as c:
        for source, observed, ms in c.execute("SELECT source_id, observed_at, duration_ms FROM runs WHERE observed_at >= ? AND "
                                              "status != 'skipped'", (since,)):
            row = registry.get(source) or {}
            if not (row.get("mode") or "").startswith("apify_"):
                continue
            end = datetime.fromisoformat(observed)
            spans[(row.get("token_env") or "BC53_APIFY_TOKEN", MODE_ACTOR.get(row["mode"]))].append(
                (end - timedelta(milliseconds=ms or 0), end, source, observed))
    per = defaultdict(lambda: defaultdict(float))  # source -> observed -> usd
    for account, data in accounts.items():
        for run in data.get("runs", []):
            if not run["started"] or not run["usd"]:
                continue
            started = datetime.fromisoformat(run["started"].replace("Z", "+00:00"))
            candidates = [sp for sp in spans.get((account, run["actor"]), [])
                          if sp[0] - timedelta(seconds=20) <= started <= sp[1]]
            if candidates:
                best = min(candidates, key=lambda sp: abs((started - sp[0]).total_seconds()))
                per[best[2]][best[3]] += run["usd"]
    out = {}
    for source in {sp[2] for v in spans.values() for sp in v}:
        runs = sorted(per[source].items())
        out[source] = dict(d30_usd=round(sum(u for _, u in runs), 4), runs=len(runs),
                           last_usd=round(runs[-1][1], 4) if runs else 0.0, last_at=runs[-1][0] if runs else None)
    return out


def sources_view():
    base = sources()
    registry = read_json(ROOT / "sources.json")
    costs = route_costs()
    routes = []
    for r in base["routes"]:
        row = registry.get(r["id"]) or {}
        billing, provider = billing_of(row)
        c = costs.get(r["id"]) or {}
        routes.append(dict(r, billing=billing, provider=provider, cap_usd=row.get("max_charge_usd"),
                           last_usd=c.get("last_usd"), last_cost_at=c.get("last_at"), d30_usd=c.get("d30_usd"), paid_runs=c.get("runs")))
    accounts = apify_accounts()
    acct = [apify_total(accounts)]
    by_platform = defaultdict(float)
    for r in routes:
        if r["billing"] == "paid" and r["d30_usd"]:
            by_platform[platform_of(r["id"], registry)] += r["d30_usd"]
    others = []
    return dict(base, routes=routes, accounts=acct, others=others,
                paid_by_platform=[dict(name=k, value=round(v, 3)) for k, v in sorted(by_platform.items(), key=lambda kv: -kv[1])],
                paid_routes=sum(1 for r in routes if r["billing"] == "paid"), free_routes=sum(1 for r in routes if r["billing"] == "free"))


# ---------------------------------------------------------------- trending (20/11/2026)
# Themes are matched in code on each story's Vietnamese title + summary + specifications (no model call), so every
# count links to the stories that carry the theme. Country profiles are written by Luna only from that country's
# stories, every point cites story ids, and the result is cached in data/country_profiles.json.

THEMES = (
    ("centres", "Trung tâm ở cữ & cơ sở chăm sóc sau sinh", ("trung tâm ở cữ", "trung tâm chăm sóc sau sinh", "cơ sở ở cữ",
                                                           "cơ sở chăm sóc sau sinh", "산후조리원", "月子中心", "月子會所", "kraamhotel")),
    ("public", "Ở cữ công lập, trợ cấp & miễn phí", ("công lập", "trợ cấp", "hỗ trợ chi phí", "miễn phí cho", "phiếu hỗ trợ", "voucher",
                                                    "bảo hiểm chi trả", "trung tâm hậu sản công", "cơ sở ở cữ công",
                                                    "ngân sách nhà nước", "ngân sách địa phương", "ngân sách thành phố")),
    ("policy", "Chính sách, luật & đề xuất", ("dự luật", "chính sách", "luật ", "quy định", "nghị viên", "quốc hội", "chính phủ", "bộ y tế", "đề xuất")),
    ("price", "Giá & chi phí dịch vụ", ("giá dịch vụ", "mức giá", "giá gói", "giá từ", "giá khoảng", "giá cả", "giá bán", "giá phòng",
                                       "chi phí", "mức phí", "trọn gói", "triệu đồng", "nhân dân tệ", " won", " yên", " usd")),
    ("pump", "Máy hút sữa & thiết bị", ("máy hút sữa", "máy tiệt trùng", "máy hâm sữa", "thiết bị đeo", "thiết bị theo dõi",
                                       "thiết bị y tế", "ứng dụng theo dõi", "ứng dụng di động", "ứng dụng cho con bú",
                                       "cho ứng dụng", "kết hợp ứng dụng", "nền tảng số", "công nghệ số")),
    ("feeding", "Cho con bú & sữa mẹ", ("cho con bú", "sữa mẹ", "nuôi con bằng sữa", "tiết sữa", "gọi sữa")),
    ("mental", "Sức khỏe tinh thần sau sinh", ("trầm cảm", "sức khỏe tâm thần", "sức khỏe tinh thần", "lo âu", "tâm lý")),
    ("recovery", "Phục hồi cơ thể sau sinh", ("sàn chậu", "phục hồi", "cơ bụng", "vóc dáng", "giảm cân", "sẹo mổ")),
    ("food", "Dinh dưỡng & món ăn ở cữ", ("món ăn", "dinh dưỡng", "thực đơn", "món canh", "ăn uống", "bữa ăn")),
    ("custom", "Tập tục & kiêng cữ", ("kiêng", "tập tục", "truyền thống", "phong tục", "dân gian", "quan niệm")),
    ("premium", "Khách sạn & dịch vụ cao cấp", ("khách sạn", "cao cấp", "resort", "hạng sang")),
    ("homecare", "Hộ sinh, doula & chăm sóc tại nhà", ("doula", "nữ hộ sinh", "hộ sinh", "tại nhà", "thăm khám")),
    ("nanny", "Bảo mẫu & người chăm ở cữ", ("bảo mẫu", "nguyệt tẩu", "người chăm sóc sau sinh", "giúp việc")),
    ("research", "Nghiên cứu khoa học", ("nhà nghiên cứu", "nhóm nghiên cứu", "nghiên cứu cho thấy", "kết quả nghiên cứu",
                                        "nghiên cứu được công bố", "thử nghiệm lâm sàng", "tạp chí", "phân tích tổng hợp",
                                        "tổng quan hệ thống")),
    ("complication", "Biến chứng & sức khỏe người mẹ", ("biến chứng", "băng huyết", "tử vong mẹ", "tiền sản giật", "nhiễm trùng")),
    ("leave", "Nghỉ thai sản & việc làm", ("nghỉ phép", "nghỉ thai sản", "nghỉ sinh", "đi làm lại")),
)
THEME_NAME = {k: n for k, n, _ in THEMES}
# 03/12/2026 (v2): “thiết bị”, “ứng dụng”, “công nghệ”, “miễn phí” và “nghiên cứu” đứng riêng gắn nhầm khoảng 3–4/8 tin mẫu.
# “nghiên cứu” trong tóm tắt thường là trích dẫn hoặc nghĩa “xem xét”, nên chỉ tính khi nằm trong tiêu đề.
# Đo trên tuần 16/11 (chưa dùng để chỉnh): public 10/10 tin bị bỏ là gắn nhầm, pump 9/10. Đổi bộ từ khóa thì tăng
# THEMES_VERSION để chỉ mục Kite gắn lại chủ đề.
THEMES_VERSION = "themes-v2-2026-12-03"
TITLE_THEMES = {"research": ("nghiên cứu", "báo cáo ca", "tỷ lệ hiện mắc", "yếu tố liên quan", "mối liên hệ giữa",
                             "hiệu quả của", "thử nghiệm", "tổng quan hệ thống")}
LANG_OF = {"VN": "vi", "JP": "ja", "KR": "ko", "CN": "zh", "TW": "zh-Hant", "HK": "zh-Hant", "MO": "zh-Hant",
           "US": "en", "GB": "en", "AU": "en", "CA": "en", "IE": "en", "NZ": "en", "SG": "en", "IN": "en", "ZA": "en",
           "NG": "en", "KE": "en", "PK": "en", "MX": "es", "ES": "es", "CO": "es", "AR": "es", "CL": "es", "PE": "es",
           "BR": "pt", "PT": "pt", "FR": "fr", "DE": "de", "AT": "de", "CH": "de", "NL": "nl", "BE": "nl", "IT": "it",
           "RU": "ru", "TH": "th", "ID": "id", "MY": "ms", "PH": "tl", "IL": "he", "SE": "sv", "HR": "hr", "TR": "tr",
           "AE": "ar", "SA": "ar", "EG": "ar", "DK": "da", "NO": "no", "LT": "lt", "LV": "lv", "CZ": "cs"}


def themes_of(story):
    text = " ".join(str(story.get(k) or "") for k in ("title", "summary", "specifications")).lower()
    text = text.replace("đánh giá", " ")  # "đánh giá" (review) is not a price
    title = str(story.get("title") or "").lower()
    return [k for k, _, words in THEMES
            if any(w in text for w in words) or any(w in title for w in TITLE_THEMES.get(k, ()))]


def _all_stories(*, analysis=False):
    report_weeks = sorted(weeks(), key=lambda w: w["monday"])

    def build():
        out = []
        for w in report_weeks:
            report = dashboard_bundle(w["monday"]) if analysis else bundle(w["monday"])
            for s in report["stories"]:
                out.append(dict(s, week=w["monday"], themes=themes_of(s), analysis=report["meta"]["analysis"]))
        return out

    folders = [(analysis_week_folder(w["monday"]) if analysis else None) or ROOT / w["folder"] for w in report_weeks]
    stamp = tuple((folder, _mtime(folder / "manifest.json", folder / "BC53.xlsx", folder / "decisions.json"))
                  for folder in folders)
    if analysis:
        from story_review import correction_stamp
        scope_reviews = [ROOT / "data" / "scope-review" / w["monday"] / "reviewed.json" for w in report_weeks]
        stamp += correction_stamp() + _mtime(*scope_reviews)
    return _memo(("all_stories", analysis), stamp, build)


def _story_ref(s):
    return dict(id=s["id"], week=s["week"], rank=s["rank"], title=s["title"], country=s["country"], dimension=s["dimension"],
                url=s["url"], score=s["score"], analysis=s.get("analysis", False))


def trends(week=None):
    all_weeks = sorted(w["monday"] for w in weeks())
    if not all_weeks:
        return dict(weeks=[], themes=[])
    week = week or periods()["latest"] or all_weeks[-1]
    if week not in all_weeks:
        raise FileNotFoundError(week)
    base_weeks = [w for w in all_weeks if w < week][-4:]
    stories = _all_stories(analysis=True)
    now = [s for s in stories if s["week"] == week]
    base = [s for s in stories if s["week"] in base_weeks]
    n, nb = len(now), len(base)
    rows = []
    for key, name, _ in THEMES:
        c = sum(1 for s in now if key in s["themes"])
        cb = sum(1 for s in base if key in s["themes"])
        share = 100 * c / n if n else 0
        share_b = 100 * cb / nb if nb else None
        delta = None if share_b is None else share - share_b
        status = ("new" if c and not cb and nb else "up" if delta is not None and delta >= 3 and c >= 3
                  else "down" if delta is not None and delta <= -3 else "steady")
        top = sorted((s for s in now if key in s["themes"]), key=lambda s: s["rank"])[:3]
        rows.append(dict(key=key, name=name, count=c, share=round(share, 1), base_count=cb,
                         base_share=None if share_b is None else round(share_b, 1),
                         delta=None if delta is None else round(delta, 1), status=status, top=[_story_ref(s) for s in top]))
    rows.sort(key=lambda r: (-(r["delta"] if r["delta"] is not None else 0), -r["count"]))
    def mix(group, field):
        c = Counter(s[field] for s in group)
        return {k: round(100 * v / len(group), 1) for k, v in c.items()} if group else {}
    dims_now, dims_base = mix(now, "dimension"), mix(base, "dimension")
    countries_now = Counter(s["country"] for s in now if s["country"] != MISSING)
    countries_base = Counter(s["country"] for s in base if s["country"] != MISSING)
    rising = sorted(((round(100 * v / n - (100 * countries_base.get(c, 0) / nb if nb else 0), 1), c, v)
                     for c, v in countries_now.items()), reverse=True)[:8] if n else []
    series_weeks = all_weeks[-12:]
    top_keys = [r["key"] for r in sorted(rows, key=lambda r: -r["count"])[:5]]
    per_week = {w: [s for s in stories if s["week"] == w] for w in series_weeks}
    series = [dict(key=k, name=THEME_NAME[k], values=[round(100 * sum(1 for s in per_week[w] if k in s["themes"]) / len(per_week[w]), 1)
                                                      if per_week[w] else 0 for w in series_weeks]) for k in top_keys]
    return dict(week=week, base_weeks=base_weeks, stories=n, base_stories=nb, themes=rows,
                analysis=any(s["analysis"] for s in now),
                untagged=sum(1 for s in now if not s["themes"]),
                dimensions=[dict(name=d, now=dims_now.get(d, 0), base=dims_base.get(d, 0)) for d in DIMENSIONS],
                rising_countries=[dict(name=c, delta=d, count=v, base_count=countries_base.get(c, 0)) for d, c, v in rising],
                theme_series=dict(weeks=series_weeks, series=series),
                weeks=[w for w in reversed(all_weeks)])


def country_trends(country=None):
    all_weeks = sorted(w["monday"] for w in weeks())
    stories = [s for s in _all_stories(analysis=True) if s["country"] != MISSING]
    latest = periods()["latest"] or all_weeks[-1]
    base_weeks = [w for w in all_weeks if w < latest][-4:]
    by_country = defaultdict(list)
    for s in stories:
        by_country[s["country"]].append(s)
    # Weekly volume swings with collection changes (30 → 973 stories), so change is measured as share of all stories
    # of the week (unknown country included), in percentage points, the same as trends()["rising_countries"] (03/12/2026).
    every = _all_stories(analysis=True)
    n_now = sum(1 for s in every if s["week"] == latest)
    n_base = sum(1 for s in every if s["week"] in base_weeks)
    rows = []
    for c, items in by_country.items():
        now = sum(1 for s in items if s["week"] == latest)
        base = sum(1 for s in items if s["week"] in base_weeks)
        share = 100 * now / n_now if n_now else 0
        base_share = 100 * base / n_base if n_base else None
        theme = Counter(t for s in items for t in s["themes"]).most_common(1)
        rows.append(dict(name=c, code=items[0].get("country_code"), total=len(items), weeks=len({s["week"] for s in items}),
                         latest=now, share=round(share, 1), base_share=None if base_share is None else round(base_share, 1),
                         change=None if base_share is None else round(share - base_share, 1),
                         confinement=sum(1 for s in items if "Ở cữ" in s["scopes"]),
                         top_theme=THEME_NAME[theme[0][0]] if theme else None))
    rows.sort(key=lambda r: (-r["latest"], -r["total"]))
    country = country or (rows[0]["name"] if rows else None)
    detail = None
    if country in by_country:
        items = sorted(by_country[country], key=lambda s: (s["week"], -s["rank"]), reverse=True)
        detail = dict(
            name=country, total=len(items),
            weekly=[dict(monday=w, count=sum(1 for s in items if s["week"] == w)) for w in all_weeks],
            dimensions=[dict(name=d, value=sum(1 for s in items if s["dimension"] == d)) for d in DIMENSIONS],
            scopes=[dict(name=k, value=n) for k in SCOPE_KINDS + ("Chưa rõ",)
                    for n in [sum(1 for s in items if s["scope_kind"] == k)] if k != "Chưa rõ" or n],
            themes=[dict(name=THEME_NAME[k], key=k, value=v) for k, v in Counter(t for s in items for t in s["themes"]).most_common(8)],
            recent=[_story_ref(s) for s in sorted(items, key=lambda s: (s["week"], s["score"] or 0), reverse=True)[:8]])
    return dict(latest=latest, base_weeks=base_weeks, countries=rows, detail=detail,
                analysis=any(s["analysis"] for s in stories))


PROFILE_PATH = ROOT / "data" / "country_profiles.json"
POLICY_SECTION = catalog.POLICY
PROFILE_SECTIONS = catalog.SECTIONS


def _profile_inputs(country):
    by_id = {s["id"]: s for s in _all_stories() if s["country"] == country and s["id"]}
    return by_id, catalog.digest(catalog.source_stamps(by_id.values()))


def _profile_cache():
    return read_json(PROFILE_PATH) if PROFILE_PATH.exists() else {}


def _policy_points(sections):
    return next((sec["points"] for sec in sections if sec["name"] == POLICY_SECTION), [])


SERVICE_THEMES = {"centres", "homecare", "nanny", "premium"}
NOT_SERVICE_PRICE = re.compile(r"bảo hiểm|chi trả|khấu trừ|học phí|học viên|khóa (?:học|đào tạo)|thuế|lương|doanh thu|"
                               r"ngân sách|vận hành|quyên góp|tiền mừng|vaccine|tiêm|\blỗ\b|\blãi\b|tỷ giá|quy đổi|"
                               r"tổng số tiền|đặt cọc", re.IGNORECASE)


def _with_ranges(row):
    """“3.600–15.000 nhân dân tệ”: bộ trích chỉ lấy số sau; giữ cả khoảng để không hiểu nhầm là một mức giá."""
    shown = []
    for amount in row["amounts"]:
        m = re.search(r"(\d[\d.,]*(?:\s*(?:triệu|nghìn|vạn|万|만))?)\s*[–-]\s*" + re.escape(amount), row["text"])
        shown.append(f"{m[1]}–{amount}" if m else amount)
    # "US$2,250" và "2,250–US$4,500" là cùng một khoảng: bỏ số đứng riêng đã nằm ở đầu khoảng.
    bare = lambda a: re.sub(r"^\D+", "", a)
    shown = [a for a in shown if not any(b != a and "–" in b and b.startswith(bare(a)) for b in shown)]
    return dict(row, amounts=list(dict.fromkeys(shown)))
CURRENCIES = (("won", r"won|₩|원"), ("yên", r"yên|yen|円|¥"), ("nhân dân tệ", r"nhân dân tệ|NDT|CNY|元|(?<!Đài )tệ"),
              ("Đài tệ", r"NT\$|Đài tệ"), ("đồng", r"đồng|VNĐ|VND"), ("euro", r"euro|EUR|€"), ("bảng Anh", r"bảng Anh|£"),
              ("USD", r"USD|US\$|đô la|đô|\$"))


def _currency(amount):
    """Đơn vị tiền của một số tiền đã trích (để chỉ so khoảng giá trong cùng một đơn vị)."""
    return next((name for name, pattern in CURRENCIES if re.search(pattern, amount, re.IGNORECASE)), None)


def country_profile(country):
    from extra_sources import TERMS
    stories = [s for s in _all_stories() if s["country"] == country]
    if not stories:
        raise FileNotFoundError(country)
    code = stories[0].get("country_code")
    lang = LANG_OF.get(code or "")
    terms = list(TERMS.get(lang, ())) if lang else []
    by_id, digest = _profile_inputs(country)
    cached = _profile_cache().get(country)
    profile = None
    if cached:
        points = [p for sec in cached["sections"] for p in sec["points"]]
        highlights = cached.get("highlights")
        if highlights is None:
            highlights = [p for sec in cached["sections"]
                          if (p := next((p for p in sec["points"] if any(i in by_id for i in p["sources"])), None))][:2]
        pending = cached.get("pending", [])
        history = [entry for p in points for entry in p.get("history", [])]
        cited_ids = {i for p in [*highlights, *points, *history, *pending] for i in p["sources"]}
        policy_last_week = max((by_id[i]["week"] for p in _policy_points(cached["sections"])
                                for i in p["sources"] if i in by_id), default=None)
        public = {key: value for key, value in cached.items() if key != "processed"}
        profile = dict(public, stale=cached.get("digest") != digest, highlights=highlights, pending=pending,
                       refs={i: _story_ref(by_id[i]) for i in sorted(cited_ids) if i in by_id},
                       policy_last_week=policy_last_week)
    # Giá và mức hỗ trợ (03/12/2026): cùng bộ trích bằng mã của Kite (chatbot.price_rows, đo trong bench_chat), số giữ
    # nguyên văn như trong tin, không quy đổi; tin mới nhất trước.
    from chatbot import AMOUNT, _amount_value, price_rows
    by_story = {s["id"]: s for s in stories}
    newest = sorted(stories, key=lambda s: (catalog._date(s), s["week"], -int(s["rank"] or 0)), reverse=True)

    def priced(rows):
        out = []
        for row in rows:
            story = by_story[row["id"]]
            first = row["amounts"][0]
            out.append(dict(row, date=catalog._date(story), ref=_story_ref(story), value=_amount_value(first),
                            currency=_currency(first), survey="%" in row["text"]))
        return out

    prices = priced(price_rows(newest))
    # Bảng “Dịch vụ và giá”: câu nêu giá trong tin về cơ sở/dịch vụ chăm sóc, trích từng tin (không bị giới hạn 25 câu
    # mới nhất). Câu khảo sát (%), bảo hiểm, học phí, thuế, quyên góp, vận hành… không phải giá dịch vụ nên bị bỏ.
    # Không tính khoảng giá hay trung vị: đo trên 5 nước (03/12/2026) các số này lẫn phí bảo hiểm, quyên góp, chi phí
    # vận hành nên một con số tổng hợp sẽ gây hiểu nhầm.
    service_stories = [s for s in newest if SERVICE_THEMES & set(s["themes"]) and "research" not in s["themes"]]
    service_prices = [_with_ranges(r) for r in priced(row for story in service_stories for row in price_rows([story]))
                      if r["kind"] == "Giá / phí" and not r["survey"]
                      and not NOT_SERVICE_PRICE.search(r["text"] + " " + by_story[r["id"]]["title"])][:40]
    demand = Counter(t for s in stories if s["dimension"] == "Nhu cầu khách hàng" for t in s["themes"])
    if profile:
        for sec in profile["sections"]:
            for point in sec["points"]:
                point["amounts"] = list(dict.fromkeys(m.group().strip() for m in AMOUNT.finditer(point["text"])))
        # Ô “Hỗ trợ của nhà nước”: mức cao nhất trong các mục chính sách của danh mục (đã có nguồn), cùng một đơn vị tiền.
        support = [(_amount_value(a), a, point) for sec in profile["sections"] if sec["name"] == POLICY_SECTION
                   for point in sec["points"] for a in point["amounts"] if _currency(a)]
        if support:
            main = Counter(_currency(a) for _, a, _ in support).most_common(1)[0][0]
            value, amount, point = max((x for x in support if _currency(x[1]) == main), key=lambda x: x[0] or 0)
            profile["support"] = dict(amount=amount, source=next(iter(point["sources"]), None), places=len(
                {p["context"] or p["id"] for _, a, p in support if _currency(a) == main}))
    counts = Counter(s["country"] for s in _all_stories() if s["country"] != MISSING)
    # Country picker counts come from the same stories as the profile itself, so "Hàn Quốc (360)" matches the page (03/12/2026).
    choices = [dict(name=c, total=n) for c, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])) if n >= 3]
    return dict(
        name=country, code=code, language=lang, terms=terms, countries=sorted(counts), choices=choices,
        stats=dict(total=len(stories), weeks=len({s["week"] for s in stories}),
                   first=min(s["week"] for s in stories), last=max(s["week"] for s in stories),
                   confinement=sum(1 for s in stories if "Ở cữ" in s["scopes"]),
                   postpartum=sum(1 for s in stories if "Chăm sóc sau sinh" in s["scopes"])),
        dimensions=[dict(name=d, value=sum(1 for s in stories if s["dimension"] == d)) for d in DIMENSIONS],
        themes=[dict(name=THEME_NAME[k], key=k, value=v) for k, v in Counter(t for s in stories for t in s["themes"]).most_common(6)],
        profile=profile, prices=prices, service_prices=service_prices,
        demand=[dict(key=k, name=THEME_NAME[k], value=v) for k, v in demand.most_common()],
        demand_total=sum(1 for s in stories if s["dimension"] == "Nhu cầu khách hàng"),
        inputs=len(by_id), enough=len(by_id) >= 3)


def build_country_profile(country, *, review=None):
    """Persist updates to the local catalogue, serialized with other edits."""
    with _profile_lock:
        by_id, _ = _profile_inputs(country)
        if len(by_id) < 3:
            raise ValueError("Quốc gia này có dưới 3 tin, chưa đủ để lập hồ sơ.")
        cached = _profile_cache().get(country, {})
        updated = catalog.update(cached, by_id, review)
        if updated is not cached:
            _save_profile(country, updated)
    return country_profile(country)


_profile_lock = threading.Lock()


def _save_profile(country, entry):
    cache = _profile_cache()
    cache[country] = entry
    tmp = PROFILE_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(PROFILE_PATH)


# ---------------------------------------------------------------- pipeline (20/11/2026)
# One entry per stage: the method in use, its steps, this week's results (computed), the stage's bottleneck (computed),
# and the methods compared so far. Comparison figures are copied from the measurement documents named in `source`.

def _alt(name, status, result, source):
    return dict(name=name, status=status, result=result, source=source)


# Display copy for the stage cards. Comparison rows give method, status, measured result and cost.
PIPELINE_CARDS = {
    "collect": (
        "Danh mục nguồn và truy vấn", "Bài mới trong kho và nhật ký thu thập",
        "Tìm bài theo danh mục nguồn. Với X, gộp từ khóa nhiều ngôn ngữ vào 4 truy vấn.",
        "Tốc độ và số bài đo trên cả lượt thu ngày 19/11 và 25/11. Chi phí trong bảng chỉ tính API X.",
        [("X: 54 tuyến tìm riêng", "dropped", "65 phút, 1.242 bài mới", "0 USD API X"),
         ("X: 4 truy vấn gộp", "current", "21,5 phút, 1.315 bài mới", "0 USD API X")],
    ),
    "snapshot": (
        "Bài trong kho và khoảng ngày chọn", "Bản chốt của kỳ, kèm mức liên quan theo từ khóa",
        "Lấy bài trong khoảng ngày của kỳ và đánh dấu mức liên quan theo từ khóa.",
        "Khâu chốt dùng mã. Chi phí dựng nội dung tính ở lượt dựng.",
        [("Theo tuần", "current", "Chốt từ thứ Hai đến Chủ nhật", "0 USD tiền mô hình"),
         ("Theo khoảng ngày", "optional", "Kỳ 17–19/11 có 1.619 bài trong bản chốt", "0 USD tiền mô hình")],
    ),
    "merge": (
        "Bài trong bản chốt", "Tin đại diện cho từng sự kiện, kèm các nguồn liên quan",
        "Tìm các bài có dấu hiệu trùng. Jev kiểm tra chúng có nói về cùng một sự kiện.",
        "V1 đo trên 8 tuần. Hai mốc 11 và 68 đo ở kỳ 16/11. Chi phí V4 đo trên 6 cặp giả lập.",
        [("V1 · Nhóm bài theo mã", "dropped", "0 cặp trong mẫu 8 tuần", "0 USD tiền mô hình"),
         ("V4 · Xét cả mạng xã hội", "current", "Từ 11 lên 68 lần gộp khi bỏ tiêu đề mặc định", "0,000136 USD")],
    ),
    "screen": (
        "Tin sau gộp và mức liên quan theo từ khóa", "Tin được giữ hoặc loại, kèm lý do",
        "Jev hỏi 4 câu trước. Tin được giữ mới cần thêm 12 câu. Ca chưa rõ chuyển Luna.",
        "Chi phí Jev trên cùng 6 tin giả lập. Luna xử lý ca chưa rõ được tính riêng.",
        [("V3 · Một lượt chấm", "dropped", "20 câu cho mọi tin", "0,000356 USD"),
         ("V4 · Hai tầng", "current", "4 câu cho mọi tin, thêm 12 câu cho tin giữ", "0,000168 USD tầng đầu · 0,000543 USD nếu cả 6 tin đi tiếp")],
    ),
    "write": (
        "Tin được giữ và nguồn đi kèm", "Tóm tắt tiếng Việt hoặc cờ cần kiểm tra",
        "Luna viết tóm tắt. Jev kiểm tra theo nguồn và chuyển trường hợp chưa rõ cho Luna xét lại.",
        "Kết quả chất lượng đo trên 8 tuần tháng 3–4. Chi phí kiểm chứng đo trên 6 cặp giả lập.",
        [("Luna tự kiểm", "dropped", "Ẩn nhầm 9 bản đúng, hiện 0 bản sai", "0,000333 USD"),
         ("Jev kiểm trước, Luna xét lại", "current", "Ẩn nhầm 3 bản đúng, hiện 1 bản sai", "0,000225 USD")],
    ),
    "classify": (
        "Tin giữ và căn cứ trong nguồn", "Quốc gia, chiều thông tin và cờ",
        "Xác định quốc gia từ nguồn, chọn chiều theo trọng tâm của tin và gắn cờ tin cần xem kỹ.",
        "Chi phí các câu về cờ đo trên 6 tin giả lập. Trên mẫu 36 tin đối chiếu, quốc gia đúng 27/36, chiều đúng 29/36.",
        [("V1 · Một câu hỏi", "dropped", "Đúng 5 trong 11 cờ đã gắn", "0,0000305 USD"),
         ("V3 · Xét thêm lợi ích quảng bá", "dropped", "Bắt đủ 12 quảng cáo, gắn nhầm 4 cờ", "0,0000421 USD"),
         ("V4 · Viết rõ tiêu chí", "current", "85% cờ gắn đúng, bắt 77% quảng cáo thật", "0,0000713 USD")],
    ),
    "rank": (
        "Tin đã xử lý và điểm đánh giá", "Danh sách đã xếp và nhóm 5 tin đầu cho email",
        "Dùng công thức A: ưu tiên điểm hữu ích rồi hạ bản trùng và áp quy tắc chọn 5 tin đầu.",
        "Cùng mẫu 3 tuần. Jev kiểm trùng dùng chung, có một lượt ghi 0,00702 USD.",
        [("A · Ưu tiên điểm hữu ích", "current", "86,7% tin hữu ích ở cả nhóm 5 tin (13/15) và 10 tin đầu (26/30). Điểm thứ tự nhóm 5 tin: 87,4/100", "0 USD thêm cho công thức"),
         ("B · Cộng điểm theo 5 tiêu chí", "shadow", "80% tin hữu ích ở cả nhóm 5 tin (12/15) và 10 tin đầu (24/30). Điểm thứ tự nhóm 5 tin: 71,0/100", "0 USD thêm cho công thức")],
    ),
    "deliver": (
        "Danh sách đã xếp và người nhận", "Tệp Excel, email và lịch sử gửi",
        "Tạo Excel và email từ danh sách đã xếp. Gửi qua Gmail API và ghi lại từng lượt gửi.",
        None,
        [("Báo cáo tuần", "current", "Kỳ 09/11 và 16/11 gửi lần đầu tới 5 người mỗi kỳ", "0 USD tiền mô hình"),
         ("Báo cáo theo khoảng ngày", "optional", "Kỳ 17–19/11 gửi tới 4 người. Tin vẫn có thể vào báo cáo tuần.", "0 USD tiền mô hình")],
    ),
}

PIPELINE_RESULT_LABELS = {
    "Lượt đầy đủ gần nhất": "Thời gian lượt thu gần nhất",
    "Bài tìm thấy": "Bài tìm thấy trong lượt",
    "Bài trong cửa sổ tuần": "Bài trong bản chốt tuần (mỗi bài một lần)",
    "Mức high": "Mức từ khóa cao", "Mức medium": "Mức từ khóa vừa", "Mức low": "Mức từ khóa thấp",
    "Giữ": "Tin được giữ", "Loại": "Tin bị loại",
    "Jev kiểm chứng": "Tin Jev kiểm chứng",
    "Xếp hạng chính thức": "Công thức của kỳ", "Tin trong file": "Tin trong Excel",
}


def pipeline(report_week=None, *, compact=False):
    available = [w["monday"] for w in weeks() if w["kind"] == "official" or analysis_week_folder(w["monday"])]
    if report_week is not None and report_week not in available:
        raise FileNotFoundError(report_week)
    selected = report_week or (available[0] if available else None)
    if not selected:
        return dict(week=None, stages=[])
    b = bundle(selected, analysis=True)
    m = b["meta"]
    analysis = m["analysis"]
    prof = collection_profile(report_week=selected)
    routes = m.get("routes") or {}
    verified = m.get("verified_by") or {}
    cost = m.get("cost_usd") or {}
    unknown = sum(1 for s in b["stories"] if s["country"] == MISSING)
    hidden = sum(s["summary"] == MISSING for s in b["stories"])
    dims = Counter(s["dimension"] for s in b["stories"])
    view = recipients_view()
    from report_operations import delivery_states
    from weekly_report import run_id

    sent = sum(state == "sent" for state in delivery_states(run_id(selected)).values())
    snapshot_dir = ("weekly-history-2026" if m["folder"].startswith(f"reports/{HISTORY_REBUILD}/")
                    else "weekly-analysis" if analysis else "weekly")
    snap = ROOT / "data" / snapshot_dir / (m.get("snapshot") or "")
    tiers = Counter()
    if snap.is_file():
        with snap.open(encoding="utf-8") as lines:
            for line in lines:
                if line.strip():
                    tiers[json.loads(line).get("relevance_hint") or "low"] += 1
    snapshot_count = sum(tiers.values()) if snap.is_file() else None
    week = _vn(selected)
    collect_b = _collection_bottlenecks(prof) if prof else []
    screen_b = _screen_items(selected, analysis=analysis)
    sched_b = _schedule_items()
    deliver_b = _delivery_items()

    def first(items, *pred):
        items = [i for i in items if all(p(i) for p in pred)]
        return items[0] if items else None

    stages = [
        dict(key="collect", name="Thu thập",
             method="collect.py chạy 584 tuyến trong 4 nhóm nguồn, 27 ngôn ngữ. Các tuyến khác máy chủ chạy song song "
                    "(6 luồng), cùng máy chủ chạy lần lượt. Mạng xã hội khó đọc dùng Apify; X dùng Scweet "
                    "với cookie tài khoản; YouTube dùng yt-dlp và API.",
             steps=["Đọc sources.json, bỏ tuyến đang tắt hoặc thiếu khóa", "Mỗi tuyến tìm theo từ khóa ở cữ / chăm sóc sau sinh của ngôn ngữ đó",
                    "Chuẩn hóa bản ghi, che danh tính tác giả", "Lưu vào collection.sqlite3 (items, revisions, sightings, runs)",
                    "Tính sức khỏe tuyến vào route_health.json"],
             results=[("Lượt đầy đủ của kỳ", f"{_vnf(prof['run']['collection_minutes'])} phút" if prof else "—"),
                      ("Bài thêm vào kho", str(prof["run"]["added"]) if prof and prof["run"].get("added") is not None else "—"),
                      ("Bài tìm thấy", str(sum(p["found"] for p in prof["platforms"])) if prof else "—"),
                      ("Tuyến lỗi", str(sum(p["errors"] for p in prof["platforms"])) if prof else "—")],
             result_source="data/logs/weekly-*.log, data/logs/collection-*.log, collection.sqlite3 → runs",
             bottleneck=first(collect_b),
             compare=[
                 _alt("X: 54 tuyến tìm theo từng ngôn ngữ", "dropped", "62,7 phút-tuyến cho 97 bài; 27 tuyến lỗi vì tài khoản hết lượt (lượt 19/11)", "docs/NoteUpdate.md · 20/11 (rạng sáng, tiếp)"),
                 _alt("X: 4 tuyến gộp truy vấn OR nhiều ngôn ngữ", "current", "Thử 1 tuyến: 44 tweet trong khoảng 3 phút; dự kiến nhóm X còn khoảng 12 phút", "docs/NoteUpdate.md · việc 85, 86"),
                 _alt("TikTok qua TikTok-Api (tự chạy)", "dropped", "Bị TikTok chặn ở mọi cách chạy (EmptyResponse); đã hoàn tác", "docs/NoteUpdate.md · 19/11"),
                 _alt("TikTok qua TikHub", "dropped", "14 tuyến lỗi HTTP 402 (hết số dư) ở mọi lượt", "collection.sqlite3 → runs.detail"),
                 _alt("TikTok qua Apify", "current", "Khoảng 0,17 USD mỗi tuyến mỗi lượt, có trần chi phí mỗi lượt", "Apify /v2/actor-runs"),
                 _alt("Wayback Machine cho bài cũ", "dropped", "Treo lượt thu thập khoảng 2 giờ vì HTTP 429; đã gỡ hẳn", "docs/NoteUpdate.md · 19/11"),
             ]),
        dict(key="snapshot", name="Chốt dữ liệu tuần",
             method="weekly_window.py cắt bài theo cửa sổ thứ Hai 00:00 đến Chủ nhật 23:59:59 giờ Việt Nam, rồi gắn mức liên quan "
                    "bằng bộ từ khóa lexicon_v5 (high / medium / low).",
             steps=["Lấy bài có ngày đăng (hoặc ngày thấy lần đầu) trong tuần", "Gắn mức từ khóa: high nếu thuật ngữ sau sinh nằm ở tiêu đề hoặc 400 ký tự đầu",
                    "Ghi tệp items-<tuần>.jsonl và manifest, sao lưu một bản"],
             results=[("Bài trong cửa sổ tuần", str(snapshot_count) if snapshot_count is not None else "—"),
                      ("Mức high", str(tiers.get("high", 0))), ("Mức medium", str(tiers.get("medium", 0))), ("Mức low", str(tiers.get("low", 0)))],
             result_source=f"data/{snapshot_dir}/{m.get('snapshot')}. Mỗi bài đếm một lần. Số “Bài đầu vào” ở Tổng quan cộng theo "
                           "nhóm nguồn (bài hai nhóm cùng tìm thấy tính hai lần) và gồm bài bị loại vì lạc chủ đề ngay lúc thu, nên lớn hơn.",
             bottleneck=first(screen_b, lambda i: i["where"].startswith("Sàng lọc")) and dict(
                 level="warn", where="Từ khóa lúc thu", why="Nhiều bài lạc chủ đề lọt vào ngay từ lúc thu (tuyến newsletter, OpenAlex): "
                 "khâu sàng lọc phải loại lại. Xem điểm nghẽn ở khâu Sàng lọc.", evidence="manifest.json → overview.groups", link=None),
             compare=[
                 _alt("Mức high (từ khóa ở đầu bài)", "current", "Đúng 194, nửa vời 39, sai 44 trên bài đã đọc lại", "docs/Filter Audit 2026-11-19.md"),
                 _alt("Mức medium (từ khóa sâu trong bài hoặc từ lân cận)", "current", "Đúng 32, nửa vời 1, sai 2", "docs/Filter Audit 2026-11-19.md"),
             ]),
        dict(key="merge", name="Gộp tin cùng sự kiện",
             method="J2: Jev hỏi “hai bài có cùng một sự kiện không?” cho các cặp cùng ngôn ngữ, đăng cách nhau ≤ 10 ngày và có chữ giống "
                    "nhau; gộp khi ≥ 0,85. Xét cả bài mạng xã hội (trừ bài nghiên cứu).",
             steps=["Chọn cặp ứng viên bằng độ giống trigram ≥ 0,12 (tối đa 800 cặp)", "Jev trả xác suất cùng sự kiện", "Gộp nhóm, tin dẫn đầu giữ các link còn lại"],
             results=[("Bài trong bản chốt", str(snapshot_count) if snapshot_count is not None else "—"), ("Tin sau gộp", str(m.get("stories") or "—")), ("Lần gộp", str(m.get("merges") or 0))],
             result_source=f"Bản chốt và manifest.json tuần {week} → merges, stories",
             bottleneck=None,
             compare=[
                 _alt("v1: chỉ gộp bài loại “tin tức”", "dropped", "Gộp 0 cặp trên 8 tuần; 4 ô top 5 bị bản trùng chiếm", "docs/System Upgrade 2026-11-19.md"),
                 _alt("v3: gộp cả bài mạng xã hội", "current", "Gộp 64 cặp trên 8 tuần, đọc lại không thấy cặp sai; 0 ô top 5 bị trùng", "docs/System Upgrade 2026-11-19.md"),
             ]),
        dict(key="screen", name="Sàng lọc phạm vi",
             method="Mức từ khóa + Jev (2 câu phạm vi; từ 25/11 chỉ còn 2 luật loại trừ của chủ dự án, ngưỡng 0,85 cho mọi mức). high: giữ, "
                    "trừ khi Jev chấm phạm vi thấp; medium: giữ khi phạm vi ≥ 0,7; low: chỉ giữ khi ≥ 0,85. Ca giữa chừng chuyển Luna phân loại.",
             steps=["Jev trả lời bộ câu hỏi screen-v4 (15 câu; trước 25/11 là screen-v3, 20 câu) cho từng tin", "Áp ngưỡng theo mức từ khóa", "Tin chưa chắc chuyển Luna (giữ / loại / xem lại)",
                    "Gắn phạm vi, chiều thông tin và cờ (quảng cáo trá hình, kiêng cữ dân gian)"],
             results=[("Giữ", str(routes.get("keep", 0))), ("Loại", str(routes.get("drop", 0))), ("Thiếu nội dung", str(routes.get("no_evidence", 0))),
                      ("Chuyển Luna", str(m.get("luna_classify") or 0))],
             result_source=f"manifest.json tuần {week} → routes, luna_classify",
             bottleneck=first(screen_b, lambda i: i["where"].startswith("Sàng lọc")),
             compare=[
                 _alt("Jev v1", "dropped", "Thử bài lạc đề: giữ 7/171 bài bẫy từ khóa (4 đúng, 2 nửa vời, 1 sai), không loại oan bài đúng", "docs/Filter Audit 2026-11-19.md"),
                 _alt("Jev v2", "dropped", "Như v1 trên phép thử lạc đề", "docs/Filter Audit 2026-11-19.md"),
                 _alt("Chỉ dùng Luna", "tested", "Giữ 7/171 (3 đúng, 1 nửa vời, 3 sai), loại oan 1 bài đúng", "docs/Filter Audit 2026-11-19.md"),
                 _alt("v3: thêm luật high mà phạm vi < 0,5 thì Luna xét", "current", "Chặn thêm 13 tin sai, ảnh hưởng 1 tin đúng (mô phỏng 312 tin); tin sai vẫn giữ 46 → 40", "docs/System Upgrade 2026-11-19.md"),
             ]),
        dict(key="write", name="Viết tóm tắt & kiểm chứng",
             method="Luna viết tiêu đề, tóm tắt, thông số, phản hồi bằng tiếng Việt. J1: Jev kiểm chứng trước bằng 3 câu (chi tiết không có trong "
                    "nguồn, mâu thuẫn, nói quá); Luna chỉ xét lại ca 0,3–0,7. Không qua kiểm chứng thì ẩn tóm tắt.",
             steps=["Luna viết bản nháp từ đoạn trích và các nguồn cùng sự kiện", "Kiểm tra bằng mã (độ dài, ký tự lạ, số liệu)", "Jev kiểm chứng; ca lưng chừng chuyển Luna",
                    "Không đạt thì ghi “Cần kiểm tra” và ẩn tóm tắt"],
             results=[("Jev kiểm chứng", str(verified.get("jev", 0))), ("Luna xét lại", str(sum(v for k, v in verified.items() if k.startswith("luna")))),
                      ("Tóm tắt không hiển thị", str(hidden))],
             result_source=f"manifest.json tuần {week} → verified_by; BC53.xlsx → ô “Tóm tắt tiếng Việt”",
             bottleneck=first(screen_b, lambda i: i["where"] == "Viết tóm tắt"),
             compare=[
                 _alt("v1: Luna tự kiểm chứng", "dropped", "Ẩn nhầm 9 tóm tắt đúng, hiện 0 tóm tắt sai (8 tuần)", "docs/Variant Comparison 2026-03-04.md"),
                 _alt("J1: Jev kiểm chứng trước", "current", "Ẩn nhầm 3, hiện 1 tóm tắt sai; rẻ hơn khoảng 11%", "docs/Variant Comparison 2026-03-04.md"),
                 _alt("Viết bằng Gemini 3.5 Flash-Lite", "tested", "57,5% bản được cả hai bên kiểm chứng chấp nhận (Luna 85%); thua 38/40 lần chấm mù", "docs/Draft Model Comparison 2026-11-18.md"),
                 _alt("Viết bằng Gemini 3.1 Flash-Lite", "tested", "55% được cả hai bên chấp nhận", "docs/Draft Model Comparison 2026-11-18.md"),
             ]),
        dict(key="classify", name="Quốc gia & chiều thông tin",
             method="Quốc gia: tên miền, nhà xuất bản, dấu hiệu trong bài (thành phố, tiền tệ, cơ quan) và quốc gia Luna chỉ ra khi viết nháp. "
                    "Chiều thông tin: 4 câu Jev, cộng luật policy_action (tin chính sách chuyển sang “Thị trường & chuyên môn”); "
                    "bài nghiên cứu vào chiều “Khác (nghiên cứu, trải nghiệm)” (từ 09/12/2026).",
             steps=["Gắn quốc gia theo thứ tự căn cứ mạnh đến yếu", "Không đủ căn cứ thì để trống, không đoán theo ngôn ngữ", "Chọn chiều thông tin theo câu trả lời Jev cao nhất, áp luật chính sách"],
             results=[("Chưa rõ quốc gia", f"{unknown} tin ({round(100 * unknown / max(1, len(b['stories'])))}%)")] +
                     [(d, str(dims.get(d, 0))) for d in DIMENSIONS],
             result_source=f"BC53.xlsx tuần {week} → “Quốc gia”, “Chiều thông tin”",
             bottleneck=first(screen_b, lambda i: i["where"] == "Gán quốc gia"),
             compare=[
                 _alt("v1: không có luật chính sách", "dropped", "11 tin chính sách bị gắn nhầm “Dịch vụ mới”", "docs/System Upgrade 2026-11-19.md"),
                 _alt("v3: policy_action ≥ 0,8", "current", "Còn 3 tin nhầm; sửa 7/11, không làm sai tin nào trong 17 tin đúng", "docs/System Upgrade 2026-11-19.md"),
                 _alt("Bluesky tiếng Bồ Đào Nha mặc định Bồ Đào Nha", "dropped", "46 tin bị gắn Bồ Đào Nha, phần lớn thật ra là Brazil", "docs/System Upgrade 2026-11-19.md"),
             ]),
        dict(key="rank", name="Xếp hạng",
             method="Từ 25/11: S = kỳ vọng mức hữu ích của Jev (0–3) − 0,3 nếu bị gắn cờ, trừ thêm 1 nếu câu J3b < 1,5; hòa thì nhiều nguồn hơn, "
                    "mới hơn. Rồi dọn top 25 như R2F (hạ tin trùng sự kiện, hạ tin bị ẩn tóm tắt, top 5 tối đa 2 tin mỗi nước) và cổng SG: tin có "
                    "điểm luật âm trên tiêu đề + tóm tắt tiếng Việt không được ở top 5. Báo cáo mới chỉ dùng SJF. "
                    "Các phương án từng thử được giữ trong lịch sử để đối chiếu.",
             steps=["Jev chấm hữu ích, độ cụ thể, tin tức", "Hỏi thêm câu J3b và tính S, J3b, R2", "Jev hỏi “cùng sự kiện?” trong top 25 và hạ bản trùng",
                    "Áp giới hạn 2 tin mỗi nước trong top 5", "Cổng SG: đẩy tin có điểm luật âm ra khỏi top 5"],
             results=[("Xếp hạng chính thức", m.get("ranking") or "—"), ("Bản trùng bị hạ", str(m.get("top_duplicates") if m.get("top_duplicates") is not None else "—")),
                      ("Tin trong file", str(m.get("in_file") or 0))],
             result_source=f"manifest.json tuần {week} → official_ranking, rankings",
             bottleneck=dict(level="warn", where="Nhãn đánh giá", why="Công thức A và B đang được so bằng bộ nhãn tham chiếu. "
                             "Cần thêm các kỳ mới và đánh giá trực tiếp từ người đọc.", evidence="data/bench/v4-sjf/report.json",
                             link=dict(page="report", params={"tab": "compare"})),
             compare=[
                 _alt("R0 theo BRD (độ mới + số nguồn)", "tested", "nDCG@5 0,388 (3 tuần)", "docs/Report Phase 2026-11-18.md"),
                 _alt("R2", "current", "nDCG@5 0,811 trên 11 tuần v3", "docs/Ranking Evaluation 2026-11-20.md"),
                 _alt("R5 (Jev xếp lại top 20)", "dropped", "0,863 so với 0,939 của R2; thua 6/8 tuần", "docs/Variant Comparison 2026-03-04.md"),
                 _alt("RD (thay độ cụ thể bằng P(U=3))", "shadow", "0,859; thắng 6, thua 5 tuần", "docs/Ranking Evaluation 2026-11-20.md"),
                 _alt("RA (45·U/3 + 20·P(U=3) …)", "shadow", "0,882; thắng 5, thua 5 tuần", "docs/Ranking Evaluation 2026-11-20.md"),
             ]),
        dict(key="deliver", name="Xuất báo cáo & gửi",
             method="weekly_report.py viết BC53.xlsx (2 sheet) và BC53.eml; gửi qua Gmail API (OAuth, chỉ quyền gửi) cho người nhận đang bật. "
                    "Task Scheduler vận hành lịch thu thập, chốt tuần và gửi email vào thứ Hai. Xem giờ ở trang Lịch tự động.",
             steps=["Ghi Excel: danh sách tin và tổng hợp kỳ", "Ghi email có top tin và Excel đính kèm", "Gửi mỗi người nhận một lần cho mỗi tuần (send_attempts)"],
             results=[("Người nhận đang bật", str(sum(1 for r in view["recipients"] if r["enabled"]))),
                      ("Người nhận bản đã phát hành" if analysis else "Người đã nhận kỳ này", str(sent)),
                      ("Tin trong Excel", str(m.get("in_file") or 0))],
             result_source=f"delivery.sqlite3 → recipients, send_attempts; manifest.json tuần {week} → in_file",
             bottleneck=first(sched_b) or first(deliver_b),
             compare=[
                 _alt("Gmail API (OAuth, quyền gửi)", "current", "Thư thử gửi thành công ngày 19/11", "docs/NoteUpdate.md · 19/11"),
                 _alt("SMTP với mật khẩu ứng dụng", "tested", "Còn trong code làm đường dự phòng", "src/report_operations.py"),
             ]),
    ]
    analysis_methods = {
        "collect": "Dùng lại dữ liệu của kỳ đã thu. Thời gian và tình trạng tuyến lấy từ nhật ký thu thập gốc.",
        "snapshot": "Đọc bản chốt dùng làm đầu vào của lần phân tích lại.",
        "merge": "Jev dùng câu gộp v3 để xác định hai bài nói về cùng một sự kiện.",
        "screen": "Jev và Luna sàng lọc phạm vi. Bản phân tích áp sàn hữu ích 1,7.",
        "write": "Luna viết tiêu đề và tóm tắt theo prompt v2b. Hệ thống kiểm số, nguồn và khẳng định trong tóm tắt.",
        "classify": "Gắn quốc gia theo căn cứ trong bài và nguồn; xét thêm địa danh và dữ liệu kênh YouTube khi có.",
        "rank": "Xếp hạng theo SJF và hạ tin cũ hoặc lặp kỳ trước trong nhóm nổi bật.",
        "deliver": "Excel dùng bản phân tích lại. Số người nhận và email thuộc bản đã phát hành.",
    }
    for st in stages:
        input_text, output_text, method, scope, comparison = PIPELINE_CARDS[st["key"]]
        results = st["results"]
        if analysis:
            method = analysis_methods[st["key"]]
        if st["key"] == "rank" and not analysis:
            label, ranking = results[0]
            results = [(label, {"SJF": "A", "R2F": "B"}.get(ranking, ranking)), results[1]]
        st["card"] = dict(key=st["key"], name=st["name"], input=input_text, output=output_text, method=method,
                          scope=scope, comparison=comparison, result_source=st["result_source"],
                          results=[(PIPELINE_RESULT_LABELS.get(label, label), value) for label, value in results],
                          bottleneck=st["bottleneck"])
    if compact:
        return dict(week=selected, analysis=analysis, stages=[st["card"] for st in stages])
    for st in stages:
        st.update(STAGE_DOCS[st["key"]])
        if st["bottleneck"] and not st["bottleneck"].get("fix"):
            st["bottleneck"] = dict(st["bottleneck"], fix=_fix_for(st["bottleneck"]["where"]))
        if st["key"] == "snapshot":
            st["definitions"] = [dict(d, count=tiers.get(d["key"], 0)) for d in TIER_DEFS]
    return dict(week=selected, weeks=available, analysis=analysis, stages=stages, timing=_pipeline_timing(selected, m, prof, snap),
                summary=_pipeline_summary(selected, m, prof, hidden, snapshot_count, cost))


# ---------------------------------------------------------------- pipeline documentation (20/11/2026)

TIER_DEFS = (
    dict(key="high", name="high · rất liên quan",
         means="Có thuật ngữ chuyên về sau sinh hoặc ở cữ (postpartum, 月子, 산후, ở cữ, Wochenbett…) trong tiêu đề hoặc 400 ký tự đầu của bài.",
         then="Khâu 4 giữ mặc định. Jev chấm phạm vi dưới 0,5 thì Luna xét lại; phạm vi dưới 0,15 hoặc loại trừ từ 0,85 thì loại.",
         accuracy="Trên 277 bài đã đọc lại (8 tuần tháng 3–4): đúng 70%, nửa vời 14%, sai 16%. Sai chủ yếu do bẫy từ khóa (từ như “confinement” nằm trong ngữ cảnh khác)."),
    dict(key="medium", name="medium · liên quan một phần",
         means="Chỉ có từ lân cận (cho con bú, sơ sinh, mang thai…), hoặc có thuật ngữ chuyên biệt nhưng nằm sâu hơn 400 ký tự (trong 3.000 ký tự đầu).",
         then="Khâu 4 chỉ giữ khi Jev chấm phạm vi từ 0,7 và loại trừ dưới 0,5; loại khi phạm vi từ 0,3 trở xuống hoặc loại trừ từ 0,7; còn lại Luna xét.",
         accuracy="Trên 35 bài đã đọc lại: đúng 91%, nửa vời 3%, sai 6%. Nhóm này nhỏ nên số đo còn nhiều nhiễu."),
    dict(key="low", name="low · gần như không liên quan",
         means="Không có từ nào ở trên trong 3.000 ký tự đầu.",
         then="Khâu 4 chỉ giữ khi Jev chấm phạm vi từ 0,85. Phần lớn bị loại.",
         accuracy="Chưa đo riêng mức này. Tuần 09/11 có 61 bài low bị loại và 2 bài low được giữ vì Jev chấm cao."),
)

STAGE_DOCS = {
    "collect": dict(
        basis="Số tuyến, số bài và số lỗi đếm từ bảng runs trong collection.sqlite3, trong khoảng từ START đến DONE của lượt chạy tuần ghi ở data/logs. "
              "Thời gian cả lượt là DONE trừ START; phút-tuyến là tổng thời gian của từng tuyến.",
        how="Mỗi tuyến gọi API hoặc trang của nguồn bằng từ khóa của ngôn ngữ đó rồi ghi một dòng vào runs (ok, error hoặc skipped, kèm số bài tìm thấy). "
            "Tuyến cần khóa mà thiếu khóa thì bỏ qua. Nhiều tuyến chạy song song nên phút-tuyến lớn hơn thời gian thật.",
        wrong=["“Bài tìm thấy” gồm bài lạc đề và bài trùng giữa các tuyến, chưa phải bài hữu ích.",
               "Tuyến lỗi vẫn được đếm là đã chạy nhưng cho 0 bài, nên số bài thấp hơn khả năng thật của nguồn.",
               "X đi qua tài khoản cá nhân nên bị giới hạn lượt; hết lượt thì mọi tuyến X còn lại không ra bài.",
               "Nguồn đổi giao diện, đổi giới hạn hoặc hết số dư làm tuyến lỗi mà không báo trước."],
        fix=["Gộp truy vấn X thành 4 tuyến (đã làm), đo lại ở lượt 23/11.", "Đã gỡ TikHub (04/12/2026), giãn nhịp tuyến OpenAlex.", "Theo dõi cột “Lý do lỗi” ở Run history sau mỗi lượt."]),
    "snapshot": dict(
        basis="Số bài đếm từ tệp data/weekly/items-<tuần>.jsonl, trường relevance_hint do relevance.py (bộ từ khóa lexicon_v5) gắn khi xuất tuần.",
        how="Cắt bài theo ngày đăng (hoặc ngày thấy lần đầu nếu thiếu) trong cửa sổ thứ Hai 00:00 đến Chủ nhật 23:59:59 giờ Việt Nam. "
            "Rồi tìm thuật ngữ trong tiêu đề và 3.000 ký tự đầu của bài để gắn mức. Bước này rất rẻ và không loại bài nào.",
        wrong=["Từ khóa không hiểu ngữ cảnh: bài lạc đề có từ khóa vẫn được gắn high (bẫy từ khóa).",
               "Bài đúng chủ đề nhưng dùng từ lạ hoặc thiếu từ khóa của ngôn ngữ đó sẽ bị gắn low.",
               "Bài thiếu ngày đăng dùng ngày thấy lần đầu nên có thể rơi sang tuần khác."],
        fix=["Siết từ khóa ở tuyến lạc đề.", "Bổ sung thuật ngữ cho ngôn ngữ còn thiếu bài.", "Mức chỉ là gợi ý: khâu 4 (Jev) mới quyết định giữ hay loại."]),
    "merge": dict(
        basis="Số lần gộp là trường merges và số tin sau gộp là stories trong manifest.json của tuần; từng cặp ghi ở merges.json.",
        how="Với các cặp bài cùng ngôn ngữ, đăng cách nhau tối đa 10 ngày và có đoạn đầu giống nhau (trigram từ 0,12), Jev trả xác suất “cùng một sự kiện”. "
            "Từ 0,85 thì gộp thành một tin, tin dẫn đầu giữ các link còn lại.",
        wrong=["Hai bài khác ngôn ngữ không được so ở khâu này, nên bản trùng khác ngôn ngữ vẫn lọt xuống khâu 7.",
               "Hai bài cùng chủ đề nhưng khác sự kiện có thể bị gộp (chưa thấy trong 31 cặp đã đọc lại).",
               "Cặp cách nhau hơn 10 ngày hoặc ít chữ giống nhau không được xét, nên bị bỏ sót."],
        fix=["Khâu 7 đã hạ bản trùng bằng tiêu đề và tóm tắt tiếng Việt, so được cả bài khác ngôn ngữ (R2F).", "Đọc mẫu vài cặp bị gộp mỗi tuần để chắc không gộp nhầm."]),
    "screen": dict(
        basis="Giữ / loại đếm từ decisions.json (route và route_reason). Độ đúng lấy từ lần tự đọc lại 312 bài được giữ trong 8 tuần: "
              "đúng 72%, nửa vời 13%, sai 15% (docs/Filter Audit 2026-11-19.md).",
        how="Jev trả lời bộ câu hỏi screen-v4 cho từng tin (hai câu phạm vi, hai luật loại trừ của chủ dự án; trước 25/11 là screen-v3 "
            "với sáu câu loại trừ), mỗi câu là một xác suất từ 0 đến 1. "
            "Ngưỡng áp theo mức từ khóa ở khâu 2. Ca lưng chừng chuyển Luna phân loại thành giữ, loại hoặc xem lại.",
        wrong=["Bài ngắn hoặc chỉ có tiêu đề: Jev thiếu căn cứ nên chấm phạm vi thiếu chính xác.",
               "Bài nói nhiều chủ đề (cổng thông tin, tin tổng hợp) khiến câu phạm vi cao dù chỉ nhắc thoáng qua.",
               "Ngưỡng là con số chọn tay: ngưỡng thấp giữ nhầm, ngưỡng cao loại oan. Với v3, 40/46 tin sai đã đọc lại vẫn bị giữ.",
               "Bẫy từ khóa ở khâu 2 làm số bài đến khâu này nhiều hơn mức cần."],
        fix=["Lọc chủ đề ngay lúc thu cho tuyến newsletter và OpenAlex.", "Đọc mẫu 30 tin được giữ mỗi tuần và ghi tin sai để chỉnh ngưỡng.", "Giữ luật high mà phạm vi dưới 0,5 thì Luna xét (đã làm)."]),
    "write": dict(
        basis="Số lần kiểm chứng lấy từ manifest.json (verified_by); số tóm tắt bị ẩn đếm từ cột “Cần kiểm tra” của BC53.xlsx; chi phí từ cost_usd. "
              "Độ đúng lấy từ phép so v1 và v2 trên 8 tuần (docs/Variant Comparison 2026-03-04.md).",
        how="Luna viết bản nháp từ đoạn trích và các nguồn cùng sự kiện, rồi kiểm tra bằng mã (độ dài, ký tự lạ, số liệu). "
            "Jev trả lời ba câu: có chi tiết nguồn không có, có mâu thuẫn nguồn, có nói quá. Điểm lưng chừng (0,3–0,7) chuyển Luna xét. Không đạt thì ẩn tóm tắt.",
        wrong=["Nguồn bị ngắt giữa chừng: tóm tắt đúng nhưng Jev thấy “chi tiết nguồn không có” nên bị ẩn nhầm.",
               "Hiện tóm tắt sai khi lỗi nằm ở chi tiết nhỏ mà cả ba câu kiểm chứng không bắt được (1 ca trong 8 tuần).",
               "Dịch từ ngôn ngữ ít gặp có thể sai tên riêng hoặc đơn vị; kiểm chứng chỉ so với đoạn trích đã đưa vào."],
        fix=["Mở các tin có “Cần kiểm tra” và đối chiếu nguồn; nếu hay đúng thì nới ngưỡng kiểm chứng.", "Tăng độ dài đoạn trích đưa vào khi nguồn bị ngắt.", "Giữ Luna xét lại ca lưng chừng."]),
    "classify": dict(
        basis="Quốc gia và căn cứ (country_basis) lấy từ decisions.json; chiều thông tin lấy từ cột “Chiều thông tin” của BC53.xlsx.",
        how="Quốc gia: ưu tiên tên miền và nhà xuất bản, rồi dấu hiệu trong bài (thành phố, tiền tệ, cơ quan), rồi nước Luna chỉ ra khi viết nháp; "
            "không đủ căn cứ thì để trống, không đoán theo ngôn ngữ. Chiều thông tin: câu Jev cao nhất trong 4 câu, kèm luật tin chính sách.",
        wrong=["Bài nói về nước này nhưng đăng ở nước khác (ví dụ Jicca Nakano ở Tokyo bị gán Pháp, việc 88).",
               "Bài chung chung, không có dấu hiệu nước, nên để trống (11% tuần này).",
               "Tin chính sách bị xếp “Dịch vụ mới” khi bài nói đến dịch vụ; luật policy_action đã sửa phần lớn."],
        fix=["Bổ sung dấu hiệu nước vào countries.py cho các tin còn trống.", "Sửa quy tắc nhận nước từ thân bài (việc 88).", "Đọc mẫu cột “Quốc gia” khi thêm nguồn mới."]),
    "rank": dict(
        basis="Công thức đo bằng nDCG@5 trên 11 tuần với nhãn mức hữu ích do Claude chấm (docs/Ranking Evaluation 2026-11-20.md). "
              "Thứ tự từng tuần ghi ở manifest.json → rankings.",
        how="Jev chấm mức hữu ích (0–3), độ cụ thể và tin tức cho từng tin. R2 cộng các điểm này với số nguồn độc lập và độ mới, trừ điểm nếu nghi quảng cáo. "
            "Sau đó dọn top 25: hạ bản trùng sự kiện, hạ tin bị ẩn tóm tắt, mỗi nước tối đa 2 tin trong top 5.",
        wrong=["Nhãn do Claude chấm, chưa phải người đọc của Khối Kinh doanh, nên “đúng” theo nhãn chưa chắc đúng theo người đọc.",
               "Chỉ có khoảng 30 nhãn mỗi lần nên chênh vài điểm nDCG có thể là nhiễu.",
               "Độ cụ thể gần như không tương quan với nhãn (−0,03), làm R2 kém hơn dùng riêng điểm hữu ích."],
        fix=["Đo các công thức đối chứng bằng benchmark riêng.", "Nhờ người đọc gán nhãn 30 tin đầu mỗi tuần.", "Theo dõi bản trùng còn sót ở top 10."]),
    "deliver": dict(
        basis="Số người nhận từ delivery.sqlite3 (recipients), số lần gửi từ deliveries và send_attempts; lịch từ Windows Task Scheduler.",
        how="weekly_report.py ghi BC53.xlsx và BC53.eml, rồi gửi qua Gmail API (OAuth, chỉ quyền gửi) cho từng người nhận đang bật. "
            "Mỗi địa chỉ chỉ nhận một lần cho mỗi tuần.",
        wrong=["Lượt thu thập chưa xong khi lịch gửi chạy: báo cáo dựng khi dữ liệu tuần chưa chốt.",
               "Token Gmail hết hạn hoặc bị thu hồi nên không gửi được.",
               "Địa chỉ người nhận sai hoặc bị đánh dấu thư rác."],
        fix=["Kiểm tra khoảng cách giữa lịch thu thập và lịch gửi.", "Gửi thử một lần tới chính mình trước thứ Hai.", "Kiểm tra send_attempts ngay sau lượt gửi."]),
}


def _pipeline_apify_cost(spans, accounts):
    """Metered use of project Apify actors within the logged collection windows."""
    if not spans or any("runs" not in accounts.get(key, {}) for key in APIFY_ACCOUNTS):
        return None, 0
    windows = [(_parse_ts(start), _parse_ts(end)) for start, end in spans]
    first_start = min(start for start, _ in windows)
    selected = []
    for key in APIFY_ACCOUNTS:
        account = accounts[key]
        dated = [(_parse_ts(r["started"]), r) for r in account["runs"] if r["started"]]
        if account.get("truncated") and min((started for started, _ in dated), default=first_start) >= first_start:
            return None, 0
        selected.extend(run for started, run in dated if run["actor"] in MODE_ACTOR.values()
                        and any(lo <= started <= hi for lo, hi in windows))
    finished = {"SUCCEEDED", "FAILED", "TIMED-OUT", "ABORTED"}
    if any(r["usd"] is None or r["status"] not in finished for r in selected):
        return None, len(selected)
    return sum((Decimal(str(r["usd"])) for r in selected), Decimal(0)), len(selected)


def _logged_weekly_build_costs(week):
    log_root = ROOT / "data"
    paths = [*(log_root / "logs").glob("weekly-*.log"), *(log_root / "logs").glob("report-*.log"),
             *(log_root / "manual_runs").glob("*.log")]
    for path in sorted(paths):
        for raw in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            line = raw.strip()
            if not line.startswith('{"folder":'):
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            folder = PureWindowsPath(row["folder"])
            costs = row.get("cost_usd") or {}
            if folder.parts[-3:] == ("reports", "weekly", week) and all(costs.get(k) is not None for k in ("jev", "luna")):
                yield path.name, Decimal(str(costs["jev"])), Decimal(str(costs["luna"]))


def _pipeline_usd(amount, *, places=4):
    """09/12/2026 (UX review 24): at most 4 decimals ("0,033935454 USD" read as noise); a non-zero amount that rounds to
    zero shows as "< 0,0001 USD"."""
    if amount is None:
        return "Chưa đủ dữ liệu"
    text = f"{amount:.{places}f}".rstrip("0").rstrip(".")
    if amount and text in ("0", "-0"):
        return "< 0," + "0" * (places - 1) + "1 USD"
    return text.replace(".", ",") + " USD"


def _pipeline_model_cost_measurements(week, meta):
    source = "Tiền theo token của khâu trong manifest.json"
    measurements = meta.get("stage_model_costs")
    if measurements is not None:
        return measurements, source
    if meta.get("analysis"):
        archive = ROOT / "docs" / "benchmarks" / f"{week}-analysis-model-cost.json"
        manifest = ROOT / meta["folder"] / "manifest.json"
        if archive.is_file() and manifest.is_file():
            record = read_json(archive)
            if record.get("manifest_sha256") == hashlib.sha256(manifest.read_bytes()).hexdigest():
                return record["stages"], record["source"]
    return {}, source


def _pipeline_stage_costs(measurements, apify, apify_source, *, measured_source="Tiền theo token của khâu trong manifest.json"):
    results = {
        "collect": dict(label="Chi phí Apify", value=_pipeline_usd(apify),
                        source=f"{apify_source}. Chi phí mô hình ở khâu thu thập là 0 USD. Số Apify chưa gồm Brave."),
    }
    notes = {
        "snapshot": "Chốt bằng mã, không gọi mô hình.",
        "classify": "Quốc gia dùng căn cứ có sẵn và tra cứu nguồn. Chi phí mô hình dùng chung đã tính ở sàng lọc và viết.",
        "deliver": "Xuất Excel và gửi Gmail không gọi mô hình. Nhật ký Gmail không ghi phí theo từng thư.",
    }
    for key in PIPELINE_CARDS:
        if key == "collect":
            continue
        measured = measurements.get(key)
        if measured is None:
            value = "0 USD" if key in notes else "Chưa đo riêng"
            source = notes.get(key, "Manifest của bản này chỉ ghi tổng tiền mô hình.")
        else:
            amount = Decimal(str(measured["usd"]))
            missing = measured["missing_usage"]
            value = _pipeline_usd(amount)
            calls = measured.get("calls")
            source = f"{measured_source} · {calls} lượt gọi." if calls is not None else f"{measured_source}."
            if key in notes:
                source += f" {notes[key]}"
            if missing:
                value = f"Tạm tính {value}" if amount else "Chưa đủ dữ liệu"
                source += f" Thiếu dữ liệu chi phí của {missing} lượt gọi."
        results[key] = dict(label="Chi phí", value=value, source=source)
    return results


def _stage_duration(ms):
    if ms < 1000:
        return f"{ms} ms"
    seconds = round(ms / 1000, 1)
    if seconds < 60:
        return f"{seconds:g}".replace(".", ",") + " giây"
    minutes, seconds = divmod(round(ms / 1000), 60)
    return f"{minutes} phút {seconds:02d} giây"


def _archived_snapshot_timing(week, manifest):
    """Restore the export interval only for the matching original snapshot manifest."""
    archive = ROOT / "docs" / "benchmarks" / f"{week}-pipeline-stage-times.json"
    if not (archive.is_file() and manifest.is_file()):
        return None
    raw = manifest.read_bytes()
    timing = read_json(archive).get("snapshot_timings", {}).get(hashlib.sha256(raw).hexdigest())
    if timing:
        start = _parse_ts(json.loads(raw)["snapshot_at"])
        end = _parse_ts(timing["finished"])
        if start <= end:
            return start, end, round((end - start).total_seconds() * 1000)
    return None


def _pipeline_timing(week, meta, profile, snapshot):
    archive = ROOT / "docs" / "benchmarks" / f"{week}-pipeline-stage-times.json"
    old = read_json(archive) if not meta.get("analysis") and archive.is_file() else {}
    stages = {
        key: value if key == "deliver" and value.startswith("Xuất ") else value.partition(" · ")[0]
        for key, value in old.get("stages", {}).items()
    }
    if stages.get("snapshot", "").startswith("Mốc bản chốt"):
        stages["snapshot"] = "Chưa đo thời lượng"
    measures = [m for run in run_history()["runs"] if run["report_week"] == week
                for m in run["measurements"].values() if m["exit"] == 0]
    if profile:
        collect = profile["run"]["measurements"].get("collect")
        if collect:
            stages["collect"] = _stage_duration(collect["ms"])
        else:
            stages.setdefault("collect", f"{_vnf(profile['run']['collection_minutes'])} phút")

    if snapshot.is_file():
        manifest = snapshot.with_suffix(".manifest.json")
        stamp = read_json(manifest).get("snapshot_at") if manifest.is_file() else None
        if stamp:
            at = _parse_ts(stamp)
            cut = next((m for m in measures if m["key"] == "snapshot"
                        and _parse_ts(m["started"]) <= at <= _parse_ts(m["finished"])), None)
            if cut:
                stages["snapshot"] = _stage_duration(cut["ms"])
            elif known := _archived_snapshot_timing(week, manifest):
                stages["snapshot"] = f"Khoảng {_stage_duration(known[2])}"
            else:
                stages.setdefault("snapshot", "Chưa đo thời lượng")

    stages_ms = meta.get("stage_ms") or {}
    for key in ("merge", "screen", "write", "classify", "rank"):
        if key in stages_ms:
            stages[key] = _stage_duration(stages_ms[key])

    sends = [m for m in measures if not meta.get("analysis") and m["key"] == "send" and m.get("sent")]
    sent = None
    if sends:
        from delivery import delivery_history
        from weekly_report import run_id
        first = next(iter(delivery_history(run_id=run_id(week))), None)
        if first:
            at = _parse_ts(first)
            sent = next((m for m in sends if _parse_ts(m["started"]) <= at <= _parse_ts(m["finished"])), None)
    if "export" in stages_ms or sent:
        parts = []
        if "export" in stages_ms:
            parts.append(f"Xuất {_stage_duration(stages_ms['export'])}")
        if sent:
            parts.append(f"Gửi {_stage_duration(sent['ms'])}")
        stages["deliver"] = " · ".join(parts)
    run_date = _local_day(meta["built_at"]) if meta.get("built_at") else old.get("run_date")
    return dict(stages=stages, run_date=run_date) if stages else None


def _pipeline_elapsed_to_send(week, runs, released):
    """Cộng thời lượng của các bước thuộc lượt phát hành đầu tiên."""
    from delivery import delivery_history
    from weekly_report import run_id

    sent = sorted(_parse_ts(stamp) for stamp in delivery_history(run_id=run_id(week)))
    if not sent:
        return "—", "Chưa có mail gửi thành công cho kỳ này"
    first_mail = sent[0]
    runs = [r for r in runs if r["report_week"] == week]
    measures = [m for r in runs for m in r["measurements"].values() if m["exit"] == 0]

    def bounds(m):
        return _parse_ts(m["started"]), _parse_ts(m["finished"])

    sends = [(a, b, m["ms"], m["sent"]) for m in measures if m["key"] == "send" and m.get("sent")
             for a, b in [bounds(m)] if a <= first_mail <= b]
    if not sends:
        for r in runs:
            if r["steps"].get("send") != 0 or not (r["started"] and r["finished"]):
                continue
            a = _parse_ts(r.get("build_finished") or r["started"])
            b = _parse_ts(r["finished"])
            # Manual job metadata has only second precision.
            limit = b + timedelta(seconds=1) if r["kind"] == "send" else b
            if a <= first_mail <= limit:
                batch = [stamp for stamp in sent if stamp <= limit]
                sends.append((a, batch[-1], round((batch[-1] - a).total_seconds() * 1000), len(batch)))
    if not sends:
        return "—", "Chưa đo được thời lượng lượt gửi mail đầu tiên"
    send_start, _, send_ms, recipients = max(sends)

    builds = [(b, a, m["ms"]) for m in measures if m["key"] == "build"
              for a, b in [bounds(m)] if b <= send_start]
    for r in runs:
        if not r["started"] or r["steps"].get("report") != 0:
            continue
        end = r.get("build_finished") or (r["finished"] if r["kind"] == "build" else None)
        if end:
            a, b = _parse_ts(r["started"]), _parse_ts(end)
            if a <= b <= send_start:
                builds.append((b, a, round((b - a).total_seconds() * 1000)))
    if released.get("built_at") and released.get("stage_ms"):
        b = _parse_ts(released["built_at"])
        ms = sum(released["stage_ms"].values())
        if b <= send_start and not any(start <= b <= end for end, start, _ in builds):
            builds.append((b, b - timedelta(milliseconds=ms), ms))
    if not builds:
        return "—", "Chưa đo được thời lượng dựng bản đã gửi"
    _, build_start, build_ms = max(builds)

    collects = [(a, b, r["measurements"].get("collect")) for r in runs
                if not r["targeted"] and r["started"] and r["finished"] and "collect" in r["steps"]
                for a, b in [_collection_bounds(r)] if a <= b <= build_start]
    if not collects:
        return "—", "Chưa đo được thời lượng thu thập trước khi dựng báo cáo"
    a, b, collect = max(collects, key=lambda row: row[0])
    collect_ms = collect["ms"] if collect else round((b - a).total_seconds() * 1000)
    snapshots = [(end, m["ms"]) for m in measures if m["key"] == "snapshot"
                 for start, end in [bounds(m)] if b <= start <= end <= build_start]
    source = (f"Thu thập {_stage_duration(collect_ms)} · Dựng {_stage_duration(build_ms)} · "
              f"Gửi {recipients} mail lượt đầu {_stage_duration(send_ms)}")
    snapshot_ms = 0
    estimated_snapshot = False
    if snapshots:
        _, snapshot_ms = max(snapshots)
        source += f" · Chốt {_stage_duration(snapshot_ms)}"
    else:
        name = released.get("snapshot")
        manifest = (ROOT / "data" / "weekly" / name).with_suffix(".manifest.json") if name else None
        archived = _archived_snapshot_timing(week, manifest) if manifest else None
        if archived and b <= archived[0] <= archived[1] <= build_start:
            snapshot_ms = archived[2]
            estimated_snapshot = True
            source += f" · Chốt khoảng {_stage_duration(snapshot_ms)} của bản đã gửi"
        else:
            source += " · Chưa đo riêng bước chốt"
    hours, seconds = divmod(round((collect_ms + snapshot_ms + build_ms + send_ms) / 1000), 3600)
    minutes, seconds = divmod(seconds, 60)
    duration = (f"{hours} giờ " if hours else "") + f"{minutes} phút {seconds} giây"
    if estimated_snapshot:
        duration = "Khoảng " + duration
    return duration, source


def _pipeline_summary(week, m, prof, hidden, snapshot_count, cost):
    runs = run_history()["runs"]
    collections = [(r, tuple(stamp.isoformat() for stamp in _collection_bounds(r))) for r in runs
                   if r["report_week"] == week and r["started"] and r["finished"] and "collect" in r["steps"]]
    released = bundle(week)["meta"] if m.get("analysis") else m
    elapsed, elapsed_source = _pipeline_elapsed_to_send(week, runs, released)
    spans = [span for _, span in collections]
    apify, actors = _pipeline_apify_cost(spans, apify_accounts()) if spans else (None, 0)
    builds = list(_logged_weekly_build_costs(week))
    models = sum((jev + luna for _, jev, luna in builds), Decimal(0)) if builds else None
    current = sum((Decimal(str(cost[k])) for k in ("jev", "luna")), Decimal(0)) if all(cost.get(k) is not None for k in ("jev", "luna")) else None
    subtotal = apify + models if apify is not None and models is not None else None
    model_source = f"{len(builds)} lượt dựng · nhật ký tuần và lượt chạy tay" if builds else "Chưa có nhật ký dựng kèm chi phí"
    apify_source = (f"{actors} tác vụ trong {len(spans)} lượt thu có nhật ký"
                    if apify is not None else "Thiếu dữ liệu Apify hoặc nhật ký lượt thu")
    cost_rows = [
        ("Apify · lượt thu của kỳ", _pipeline_usd(apify), apify_source),
        ("Mô hình · lượt dựng có nhật ký", _pipeline_usd(models), model_source),
        ("Mô hình · bản hiện tại", _pipeline_usd(current), "Chi phí tính theo token trong manifest.json"),
        ("Cộng các lượt đo được", _pipeline_usd(subtotal), "Apify + mô hình trong nhật ký lượt dựng"),
    ]
    in_file, stories = m.get("in_file") or 0, m.get("stories") or 0
    kept = (m.get("routes") or {}).get("keep", 0)
    top = prof["platforms"][0] if prof and prof["platforms"] else None
    slow_note = f"{top['name']} · {top['share']}%" if top else "—"
    funnel = [dict(name="Bài trong bản chốt", value=snapshot_count)] if snapshot_count is not None else []
    funnel += [dict(name="Tin sau gộp", value=stories), dict(name="Giữ sau sàng lọc", value=kept),
               dict(name="Tin trong Excel", value=in_file)]
    effect_rows = [
        ("Tin trong Excel / bài trong bản chốt", f"{_vnf(100 * in_file / snapshot_count)}%" if snapshot_count else "—",
         f"{in_file} tin trong Excel / {snapshot_count} bài trong bản chốt" if snapshot_count else "Bản chốt và Excel của kỳ"),
        ("Tóm tắt không hiển thị", f"{hidden} / {in_file} tin", "Đếm ô tóm tắt chưa có nội dung trong Excel"),
    ]
    bench_path = ROOT / "data" / "bench" / "v4-sjf" / "report.json"
    if bench_path.is_file():
        bench = read_json(bench_path)
        metrics = bench["summary"]
        sample = ", ".join(_vn(w)[:5] for w in bench["weeks"])
        a, b = metrics["SJF"], metrics["R2F"]
        effect_rows.extend([
            ("Tin hữu ích trong 5 tin đầu", f"A {_vnf(100 * a['email'])}% · B {_vnf(100 * b['email'])}%", f"Bộ nhãn của 3 tuần {sample}"),
            ("Điểm thứ tự 5 tin đầu", f"A {_vnf(100 * a['ndcg5'])}/100 · B {_vnf(100 * b['ndcg5'])}/100", f"Cùng bộ nhãn 3 tuần {sample}"),
        ])
    measurements, measured_source = _pipeline_model_cost_measurements(week, m)
    return dict(
        week=week,
        cost=dict(rows=cost_rows, stages=_pipeline_stage_costs(measurements, apify, apify_source, measured_source=measured_source),
                  note="Apify ghi nhận tiền sử dụng. Tiền mô hình tính theo token. Tổng chưa gồm Brave và các lượt thiếu nhật ký."),
        speed=dict(
            rows=[("Thời gian chạy từ thu thập đến gửi mail", elapsed, elapsed_source),
                  ("Lượt thu thập đầy đủ của kỳ", f"{_vnf(prof['run']['collection_minutes'])} phút" if prof else "—",
                   "Thời lượng thu thập theo nhật ký của kỳ"),
                  ("Nền tảng tốn nhiều thời gian tuyến nhất", slow_note, "Tỷ trọng theo tổng thời gian của các tuyến")],
            note="Tổng thời gian chạy bỏ qua khoảng chờ giữa các bước. Các tuyến có thể chạy song song."),
        effect=dict(funnel=funnel, rows=effect_rows, note="Hai chỉ số xếp hạng dùng bộ nhãn đối chiếu. Các số còn lại thuộc kỳ đang xem."))
