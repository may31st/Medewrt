"""Build and deliver one report from a completed watch run."""

import argparse
import json
import re
import tempfile
from collections import Counter
from contextlib import closing
from datetime import date, datetime, time, timedelta
from email.message import EmailMessage
from html import escape
from pathlib import Path
from textwrap import shorten
from types import SimpleNamespace

import relevance
import report_operations
import screen
import store
import story
import telemetry
import watchlist
import schedule_linux
import weekly_report as weekly
from report_email import REPORT_EMAIL_POLICY

REPORTS = watchlist.ROOT / "reports" / "watch"
REPORTABLE = {"price_changed", "price_added", "price_removed", "offer_new", "post_new", "content_new"}
SCHEDULE_HOUR = 6
SCHEDULE_WAIT = timedelta(hours=3)
DISCLAIMER = "Nội dung tổng hợp từ các nguồn công khai. Đối chiếu giá, ưu đãi và thông tin với nguồn gốc trước khi sử dụng."


def report_path(run_id):
    if not re.fullmatch(r"[a-f0-9]{32}", run_id):
        raise ValueError("Mã lượt theo dõi không hợp lệ.")
    return REPORTS / run_id


def excel_filename(stamp):
    start = watchlist.watch_week(stamp)
    end = start + timedelta(days=6)
    period = f"{start:%d.%m}–{end:%d.%m.%Y}" if start.year == end.year else f"{start:%d.%m.%Y}–{end:%d.%m.%Y}"
    return f"Lịch theo dõi_Kỳ {period}.xlsx"


def snapshot_records(db, run):
    """Adapt each source to the record contract of the weekly report."""
    posts = {}
    for snapshot in db.execute("SELECT link_id, content FROM watch_snapshots WHERE fetched_at=?", (run["started_at"],)):
        for post in json.loads(snapshot["content"]).get("posts", ()):
            posts[snapshot["link_id"], post["url"]] = post
    events = db.execute(
        "SELECT e.*, t.name AS target_name, l.url AS source_url "
        "FROM watch_events e JOIN watch_targets t ON t.id=e.target_id "
        "LEFT JOIN watch_links l ON l.id=e.link_id "
        "WHERE e.run_id=? ORDER BY e.rowid",
        (run["id"],),
    ).fetchall()
    records, facts = {}, {}
    for event in events:
        kind = event["kind"]
        if kind not in REPORTABLE:
            continue
        before, after = event["before"], event["after"]
        social = kind == "post_new" or (kind == "offer_new" and not after)
        url = watchlist.web_url(event["url"]) or watchlist.web_url(event["source_url"])
        if not url:
            continue
        key = weekly.canonical(url)
        title = watchlist.clean_post_text(event["title"])
        label = watchlist.EVENT_LABELS[kind]
        post = posts.get((event["link_id"], event["url"]), {})
        if social:
            text = watchlist.clean_post_text(post.get("text") or title)
            title = shorten(title, width=140, placeholder="…")
        elif kind.startswith("price_"):
            text = f"{event['target_name']} · {title} · {label}. Giá trước: {before or '—'}. Giá hiện tại: {after or '—'}."
        else:
            text = watchlist.clean_post_text(after or title)
        if not text:
            continue
        if key not in records:
            records[key] = dict(url=url, title=title, kind="post" if social else "announcement",
                                group=["social_community" if social else "web_crawl"], channel=event["target_name"],
                                published_at=post.get("time"), observed_at=event["detected_at"],
                                first_seen_at=event["detected_at"], model_input_allowed=True,
                                text_scope="search_snippet" if social else "page_snapshot", watch_origins=[])
            facts[key] = {}
        facts[key][text] = None
        records[key]["watch_origins"].append({
            field: event[field] for field in ("id", "target_id", "target_name", "kind", "before", "after", "detected_at")
        })
    for key, record in records.items():
        record["evidence_excerpt"] = "\n".join(facts[key])
        record.update(relevance.assess(record))
    rows = list(records.values())
    story_fields = story.cluster(rows)
    return [dict(row, **story_fields.get(row["url"], {})) for row in rows]


def digest_stories(folder, records, rows):
    origins = {weekly.item_id(record): record["watch_origins"] for record in records}
    decisions = json.loads((folder / "decisions.json").read_text(encoding="utf-8"))
    members = {d["item_id"]: d["member_ids"] for d in decisions if d["route"] == "keep"}
    return [
        dict(item_id=r["item_id"], title=watchlist.clean_post_text(r["title"]),
             summary=watchlist.clean_post_text(weekly._shown(r["summary"])), url=r["url"],
             origins=[origin for member_id in members.get(r["item_id"], ()) for origin in origins.get(member_id, ())])
        for r in rows
    ]


def approved_digest(run_id):
    try:
        manifest = json.loads((report_path(run_id) / "manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(manifest, dict) and manifest.get("run_id") == run_id and manifest.get("official_ranking") == "SJF":
        stories = manifest.get("digest_stories")
        if isinstance(stories, list):
            return stories
    return None


def digest_weeks():
    return sorted({watchlist.watch_week(r["started_at"]).isoformat() for r in completed_runs()
                   if approved_digest(r["id"]) is not None}, reverse=True)


def completed_runs(start=None, end=None):
    sql = "SELECT id, started_at FROM watch_runs WHERE status IN ('ok','partial') AND finished_at IS NOT NULL"
    args = ()
    if start is not None:
        sql += " AND started_at>=? AND started_at<?"
        args = (start.isoformat(), end.isoformat())
    try:
        with closing(watchlist.connect()) as db:
            return db.execute(sql + " ORDER BY started_at", args).fetchall()
    except (OSError, store.DatabaseError):
        return []


def digest_for_week(week, ids, *, due=None, now=None):
    """Read finalized Watch stories. Scheduled delivery waits for the Monday scan that closes the period."""
    monday = date.fromisoformat(str(week))
    start = datetime.combine(monday + timedelta(days=1), time.min, watchlist.VN)
    end = start + timedelta(days=7)
    slot = deadline = None
    if due is not None:
        clock = schedule_linux.monday_watch_time()
        scheduled = time.fromisoformat(clock) if clock else time(SCHEDULE_HOUR)
        slot = datetime.combine(start.date() + timedelta(days=6), scheduled, watchlist.VN)
        deadline = slot + SCHEDULE_WAIT
        end = min(end, max(due, deadline))
    events, ready = [], False
    selected = set(ids)
    for run in completed_runs(start, end):
        stories = approved_digest(run["id"])
        if stories is None:
            continue
        ready |= slot is None or datetime.fromisoformat(run["started_at"]) >= slot
        for row in stories:
            sources = [o for o in row["origins"] if "*" in selected or o["target_id"] in selected]
            if not sources:
                continue
            first = sources[0]
            kinds = {o["kind"] for o in sources}
            label = watchlist.EVENT_LABELS.get(first["kind"], first["kind"]) if len(kinds) == 1 else "Thay đổi"
            before, after = (first["before"], first["after"]) if len(sources) == 1 else ("", "")
            events.append(dict(title=row["title"], summary=row["summary"], url=row["url"], label=label,
                               kind=first["kind"] if len(kinds) == 1 else "change",
                               target_name=", ".join(dict.fromkeys(o["target_name"] for o in sources)),
                               before=before, after=after, detected_at=first["detected_at"]))
    if ready:
        return "ready", events
    current = now or datetime.now(watchlist.VN)
    return ("waiting" if deadline and current < deadline else "unavailable"), []


def coverage(summary):
    line = f"Đã kiểm {summary.get('websites', 0)} website và {summary.get('social', 0)} liên kết mạng xã hội."
    if summary.get("errors"):
        line += f" Có {summary['errors']} liên kết có lỗi hoặc thiếu dữ liệu."
    if summary.get("notes"):
        line += " Một số nguồn mạng xã hội có thể chưa được thu thập."
    return line


def compose(rows, top, label, checked, score_note, attachment, filename):
    intro = (f"Lượt theo dõi có {len(rows)} tin qua sàng lọc. "
             "Danh sách đầy đủ có trong file Excel đính kèm."
             if rows else "Lượt theo dõi chưa ghi nhận thay đổi phù hợp để báo cáo.")
    heading = "Tin nổi bật"
    plain = [weekly.GREETING, "", intro, checked, ""]
    p = "margin:0 0 10px;font-size:14px;line-height:1.6;color:#1f2a44;"
    body = f'<p style="{p}">{escape(weekly.GREETING)}</p><p style="{p}">{escape(intro)}</p>'
    body += f'<p style="{p}">{escape(checked)}</p>'
    if score_note:
        plain.append(score_note)
        body += f'<p style="{p}">{escape(score_note)}</p>'
    if top:
        plain.extend([heading, ""])
        for i, row in enumerate(top, 1):
            plain.extend([f"{i}. {row['title']}", " · ".join(v for _, v in weekly._meta(row)),
                          row["summary"], f"Nguồn: {row['url'] or '—'}", ""])
        body += f'<h2 style="font-size:16px;color:#1f2a44;">{heading}</h2>'
        body += weekly.story_table_html(top)
    plain.extend(["", *weekly.SIGNATURE, "", DISCLAIMER, weekly.AUTO_NOTE])
    body += f'<p style="{p}margin-top:18px;">{weekly.SIGNATURE[0]}<br><b>{weekly.SIGNATURE[1]}</b></p>'
    message = EmailMessage(policy=REPORT_EMAIL_POLICY)
    message["Subject"] = f"[MediReport] Lịch theo dõi | {label}"
    message.set_content("\n".join(plain))
    message.add_alternative(weekly.email_document(
        intro, "MEDIREPORT · LỊCH THEO DÕI", "Báo cáo đối tượng theo dõi", label, body, disclaimer=DISCLAIMER,
    ), subtype="html")
    message.add_attachment(attachment, maintype="application", subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           filename=filename)
    return message


def official_models(count):
    if not count:
        empty = SimpleNamespace(model="Jev", calls=[])
        return dict(jev=empty, luna=empty, cache=screen.Cache(None))
    from eval_screen import env
    from jev import Jev
    from luna import Luna

    limit = weekly.call_budget(count)
    key = env("TYPESAFE_API_KEY")
    cache = watchlist.ROOT / "data" / "watch-model-cache"
    return dict(jev=Jev(key, max_calls=limit), detail_jev=Jev(key, max_calls=limit),
                scope_jev=Jev(key, max_calls=limit), cache=screen.Cache(cache / "jev.jsonl"),
                luna=weekly.CachedModel(Luna(env("OPENAI_API_KEY"), max_calls=limit), cache / "luna.jsonl"))


def build(run_id, *, model_options=None):
    folder = report_path(run_id)
    if (folder / "manifest.json").is_file():
        return folder
    with closing(watchlist.connect()) as db:
        run = db.execute("SELECT * FROM watch_runs WHERE id=?", (run_id,)).fetchone()
        if not run or not run["finished_at"] or run["status"] not in ("ok", "partial"):
            raise ValueError("Cần một lượt theo dõi đã hoàn tất để dựng báo cáo.")
        records = snapshot_records(db, run)
    started = datetime.fromisoformat(run["started_at"]).astimezone(watchlist.VN)
    monday = watchlist.watch_week(run["started_at"])
    label = f"Lượt {started:%H:%M %d/%m/%Y}"
    checked = coverage(json.loads(run["summary"]))
    filename = excel_filename(run["started_at"])
    REPORTS.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=REPORTS, prefix=".build-") as temporary:
        staged = Path(temporary) / run_id
        staged.mkdir()
        snapshot, snapshot_manifest, _ = weekly.snapshot_paths(monday, staged)
        snapshot.write_text("".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records),
                            encoding="utf-8")
        start = datetime.combine(monday + timedelta(days=1), datetime.min.time(), watchlist.VN)
        snapshot_manifest.write_text(json.dumps(dict(window_from=start.isoformat(),
                                                     window_until=(start + timedelta(days=7)).isoformat(),
                                                     snapshot_at=started.isoformat())), encoding="utf-8")

        def export(folder, period, rows, overview, manifest):
            top, note = weekly._email_selection(rows, overview)
            attachment = weekly.write_workbook(folder, period, rows, overview, manifest, filename)
            message = compose(rows, top, label, checked, note, attachment, filename)
            weekly.save_atomic(folder / "QuanTam.eml", message.as_bytes())
            manifest.update(run_id=run_id, started_at=run["started_at"], finished_at=run["finished_at"],
                            status=run["status"], total=len(rows), attachment=filename,
                            top=[row["item_id"] for row in top],
                            digest_stories=digest_stories(folder, records, rows))

        clients = (model_options or official_models)(len(records))
        telemetry.configure()
        with telemetry.run("medireport-watch-build", session_id=f"watch-{run_id}",
                           metadata=dict(week=str(monday), candidates=len(records))) as trace:
            _, manifest = weekly.build(monday, **clients, out_dir=staged, snapshot_dir=staged, history=set(), gated={},
                                       workers=2, sjf_only=True, floor_usefulness=None, export=export)
            trace.output = dict(in_file=manifest["in_file"], calls=manifest["calls"], cost_usd=manifest["cost_usd"])
        try:
            staged.rename(folder)
        except OSError:
            if not (folder / "manifest.json").is_file():
                raise
    return folder


def send(run_id):
    folder = report_path(run_id)
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if not manifest["total"]:
        return {"skipped_empty": 1}
    states = report_operations.deliver(
        f"watch-{run_id}", (folder / "QuanTam.eml").read_bytes(), (), record_published=False,
    )
    return dict(Counter(states.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("build", "send"))
    parser.add_argument("run_id")
    args = parser.parse_args()
    if args.action == "build":
        print(build(args.run_id))
        return 0
    result = send(args.run_id)
    print(json.dumps(result))
    return int(bool(result.get("failed") or result.get("unknown")))


if __name__ == "__main__":
    raise SystemExit(main())
