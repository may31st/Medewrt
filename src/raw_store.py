"""Raw tier: the discovery responses of each route, kept 28 days so a parser fix can be replayed without refetching.

Three tiers (Phase 3):
  raw         data/raw/<YYYY-MM-DD>/<route>.jsonl.gz   responses as received (this module), 28 days
  normalized  data/collection.sqlite3                   rows after parsing + record contract (revisions keep history)
  curated     data/items.jsonl, data/weekly/*.jsonl     export with quality fields, weekly windows, research cap

What is captured: responses fetched through collect.get while a route discovers items (feeds, search and API
answers). Not captured: article pages fetched for text enrichment (copies of whole articles are not kept), mail
(newsletter_imap), and tools that do their own networking (yt-dlp, bilibili-api, Playwright, curl).
Secrets never reach disk: query parameters that look like keys or tokens are replaced by REDACTED, headers are not
stored. 28 days is below the 30-day limit of the YouTube API policies, so raw API answers obey it too.

Replay: `collect.py run --replay-raw YYYY-MM-DD` serves every discovery request from that day's raw files
instead of the network; a request that was not captured fails the route with "not in raw store".
"""
import gzip
import json
import re
import shutil
import threading
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

RETENTION_DAYS = 28
MAX_BODY = 2_000_000
SECRET = re.compile(r"key|token|secret|password|signature|sig$|auth", re.I)
_local = threading.local()


class ReplayMiss(OSError):
    pass


def redact(url):
    parts = urlsplit(url)
    query = [(k, "REDACTED" if SECRET.search(k) else v) for k, v in parse_qsl(parts.query, keep_blank_values=True)]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))


TIMESTAMP = re.compile(r"\d{4}-?\d{2}-?\d{2}(?:[T ]?\d{2}(?::?\d{2}){1,2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?")


def match_key(url):
    """Replay key: the redacted URL with dates and times blanked, since look-back windows move with the clock."""
    from urllib.parse import unquote
    return TIMESTAMP.sub("<t>", unquote(redact(url)))


def begin(route, root, replay=None):
    """Start capturing (or replaying) discovery responses for `route` in this thread."""
    _local.route, _local.root, _local.phase = route, Path(root), "discover"
    _local.captured = []
    _local.replay = load(Path(root), replay, route) if replay else None


def enrich_phase():
    if getattr(_local, "route", None):
        _local.phase = "enrich"


def end():
    """Write what the route fetched; returns the number of responses kept."""
    route, captured = getattr(_local, "route", None), getattr(_local, "captured", [])
    replaying = getattr(_local, "replay", None) is not None
    _local.route, _local.replay, _local.phase = None, None, None
    if not route or not captured or replaying:
        return 0
    folder = _local.root / date.today().isoformat()
    folder.mkdir(parents=True, exist_ok=True)
    with gzip.open(folder / f"{route}.jsonl.gz", "at", encoding="utf-8") as handle:
        for item in captured:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")
    return len(captured)


def replayed(url):
    """Body of `url` from the replay store, or None when not replaying."""
    store = getattr(_local, "replay", None)
    if store is None or getattr(_local, "phase", None) != "discover":
        return None
    key = match_key(url)
    if key not in store:
        raise ReplayMiss(f"not in raw store: {key[:120]}")
    return store[key]


def observe(url, body):
    if getattr(_local, "route", None) and _local.phase == "discover" and getattr(_local, "replay", None) is None:
        _local.captured.append(dict(url=redact(url), fetched_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                    body=body[:MAX_BODY], truncated=len(body) > MAX_BODY))


def load(root, day, route):
    path = Path(root) / day / f"{route}.jsonl.gz"
    if not path.exists():
        return {}
    with gzip.open(path, "rt", encoding="utf-8") as handle:
        return {match_key(item["url"]): item["body"] for item in map(json.loads, handle)}


def purge(root, today=None):
    """Delete day folders older than RETENTION_DAYS; returns how many were removed."""
    today = today or date.today()
    removed = 0
    for folder in Path(root).glob("????-??-??"):
        try:
            day = date.fromisoformat(folder.name)
        except ValueError:
            continue
        if today - day > timedelta(days=RETENTION_DAYS):
            shutil.rmtree(folder)
            removed += 1
    return removed
