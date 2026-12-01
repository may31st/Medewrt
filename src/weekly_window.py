"""Weekly report window: which stored records belong to the week a report covers.

The Monday report covers the previous week, Monday 00:00 to Sunday 23:59:59 Vietnam time. Collection keeps
running every day and stores everything; the window is applied only when the weekly snapshot is exported, so a
late item is never thrown away at collection time.

A record enters the snapshot of a week when
  published   its publication time falls in the week;
  first_seen  it has no usable publication time and the collector first saw it during the week
              (or before this snapshot was taken, for items found on the Monday morning run);
  late_arrival it was published up to 14 days before the week but first seen only after the previous
              weekly snapshot, so it appeared in no earlier report (needs the previous snapshot time);
  page_change the text of a baseline page (a monitored page with no date) changed during the week.

01/12/2026 (week 23-29/11):
  - A publication time more than a day after the collector first saw the item is an update or issue date
    (welt.de comparison pages re-dated every week, journals' issue dates), so first sight is used instead.
  - URLs already in one of the previous weekly snapshots are left out by the exporter (reported_urls), so an
    item is reported once.
  - LATE_DAYS 28 -> 14: Brave's first run (25/11) brought 1,206 items published 02-22/11 into one week; on
    16-22/11, 440 of 442 late arrivals were under 7 days old.
  - A baseline page counts as changed only when its main text differs from every earlier state: a host error page
    that went back to the old text (heracare.vn) or a change of headings only (cdc.gov) is not news.
"""
import json
from datetime import date, datetime, time, timedelta, timezone

VN = timezone(timedelta(hours=7))
LATE_DAYS = 14
UPDATE_SLACK = timedelta(days=1)  # published this much after first sight = an update date
REPORTED_WEEKS = 4


def previous_week(today):
    """(Monday, Sunday) of the week before the one containing `today`."""
    monday = today - timedelta(days=today.weekday()) - timedelta(days=7)
    return monday, monday + timedelta(days=6)


def bounds(first_day, last_day):
    """[first_day 00:00, the day after last_day 00:00) in Vietnam time."""
    return (datetime.combine(first_day, time.min, VN), datetime.combine(last_day + timedelta(days=1), time.min, VN))


def _moment(value):
    if not value:
        return None
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=VN)  # date-only values are Vietnam dates


def window_basis(record, start, end, snapshot_at, previous_cutoff=None):
    """Why the record belongs to [start, end), or None when it does not."""
    published = _moment(record.get("published_at"))
    first_seen = _moment(record.get("first_seen_at"))
    if published and first_seen and published - first_seen > UPDATE_SLACK:
        published = first_seen
    if record.get("kind") == "baseline":
        # When the page text last changed, not when the stored payload last changed (new fields also add revisions).
        changed = _moment(record.get("content_changed_at"))
        return "page_change" if changed and start <= changed < snapshot_at else None
    if published:
        if start <= published < end:
            return "published"
        # Without an earlier snapshot there is no report the item could have missed (first run = backfill).
        if (previous_cutoff and start - timedelta(days=LATE_DAYS) <= published < start
                and first_seen and first_seen >= previous_cutoff):
            return "late_arrival"
        return None
    if first_seen and start <= first_seen < snapshot_at:
        return "first_seen"
    return None


def content_changed_at(payloads):
    """observed_at of the revision where the page's current main text first appeared; None if it never changed.

    payloads: [(payload_json, observed_at)] oldest first. Compared: main_hash and evidence_excerpt (headings alone
    are navigation, 01/12/2026). Two states match when every field present in both is equal, so a field that
    appears for the first time (text capture added later) is not a change. If the current text was already there
    earlier (A -> error page -> A), the page did not change.
    """
    marks = []
    for payload, observed in payloads:
        data = json.loads(payload)
        marks.append(((data.get("main_hash"), data.get("evidence_excerpt")), observed))
    if not marks:
        return None

    def same(a, b):
        return all(x == y for x, y in zip(a, b) if x is not None and y is not None)

    current = marks[-1][0]
    first = next(i for i, (state, _) in enumerate(marks) if same(state, current))
    return marks[first][1] if first > 0 else None


def reported_urls(weekly_dir, start, weeks=REPORTED_WEEKS):
    """URLs in the snapshots of the `weeks` reports before the week that starts at `start` (baseline pages excluded:
    a page that changes again is news again)."""
    from pathlib import Path

    files = []
    for path in Path(weekly_dir).glob("items-????-??-??_????-??-??.jsonl"):
        try:
            last = date.fromisoformat(path.stem.split("_")[1])
        except ValueError:
            continue
        if last < start.astimezone(VN).date():
            files.append((last, path))
    urls = set()
    for _, path in sorted(files)[-weeks:]:
        for line in path.read_text(encoding="utf-8").split("\n"):
            if line.strip():
                record = json.loads(line)
                if record.get("kind") != "baseline":
                    urls.add(record["url"])
    return urls


def parse_day(value):
    return date.fromisoformat(value)
