"""Weekly report window: which stored records belong to the week a report covers.

The Monday report covers the previous week, Monday 00:00 to Sunday 23:59:59 Vietnam time. Collection keeps
running every day and stores everything; the window is applied only when the weekly snapshot is exported, so a
late item is never thrown away at collection time.

A record enters the snapshot of a week when
  published   its publication time falls in the week;
  first_seen  it has no usable publication time and the collector first saw it during the week
              (or before this snapshot was taken, for items found on the Monday morning run);
  late_arrival it was published up to 28 days before the week but first seen only after the previous
              weekly snapshot, so it appeared in no earlier report (needs the previous snapshot time);
  page_change the text of a baseline page (a monitored page with no date) changed during the week.
"""
import json
from datetime import date, datetime, time, timedelta, timezone

VN = timezone(timedelta(hours=7))
LATE_DAYS = 28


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
    """observed_at of the revision where the page's current text first appeared; None if it never changed.

    payloads: [(payload_json, observed_at)] oldest first.
    """
    marks = []
    for payload, observed in payloads:
        data = json.loads(payload)
        marks.append(((data.get("heading_hash"), data.get("main_hash"), data.get("evidence_excerpt")), observed))
    changed = None
    for (previous, _), (current, observed) in zip(marks, marks[1:]):
        # A field that appears for the first time (text capture added later) is not a change of the page.
        if any(old is not None and new is not None and old != new for old, new in zip(previous, current)):
            changed = observed
    return changed


def parse_day(value):
    return date.fromisoformat(value)
