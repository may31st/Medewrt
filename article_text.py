"""Fetch article bodies for discovered links: robots.txt first, plain HTTPS, Playwright only when configured."""
import json
import time
from url_blocklist import BlockedURL
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from record_contract import generic_title

AGENT = "MediNewsReport/0.1"
TEXT_LIMIT = 8000


def extract(html, url):
    """Main text and metadata with trafilatura; None when the page has no article body."""
    import trafilatura
    result = trafilatura.extract(html, url=url, output_format="json", with_metadata=True,
                                 include_comments=False, include_tables=True, favor_precision=True)
    if not result:
        return None
    data = json.loads(result)
    text = " ".join((data.get("text") or "").split())
    if len(text) < 200:
        return None
    return dict(text=text[:TEXT_LIMIT], date=data.get("date"), title=data.get("title"),
                language=data.get("language"), sitename=data.get("sitename"))


class Robots:
    """robots.txt cache per host for one collector run."""

    def __init__(self, fetch):
        import threading
        self.fetch, self.cache, self.lock = fetch, {}, threading.Lock()

    def allows(self, url):
        host = urlsplit(url).netloc
        with self.lock:
            cached = self.cache.get(host)
        if cached is None:
            parser = RobotFileParser()
            try:
                parser.parse(self.fetch(f"https://{host}/robots.txt").splitlines())
            except HTTPError as exc:
                if exc.code in (401, 403):
                    parser.disallow_all = True
                else:  # 404 and server errors: RFC 9309 treats a missing file as allow-all
                    parser.parse([])
            except (OSError, ValueError, URLError):
                parser.disallow_all = True  # unreachable robots: do not guess
            with self.lock:
                cached = self.cache.setdefault(host, parser)
        return cached.can_fetch(AGENT, url)


def enrich(rows, fetch, *, known, limit, robots, render=None, delay=1.0):
    """Add evidence_excerpt and a verified date to rows that lack text.

    `known` holds URLs whose stored record already has full text, so reruns do not refetch them.
    Returns (rows, stats); failures leave the row unchanged with a `text_status`.
    """
    stats = dict(attempted=0, extracted=0, robots_blocked=0, failed=0, no_body=0)
    blocked_urls = set()
    for row in rows:
        if stats["attempted"] >= limit:
            break
        if (row.get("text_scope") in {"full", "abstract", "article"} or row["url"] in known) and not generic_title(row.get("title")):
            continue
        if not robots.allows(row["url"]):
            row["text_status"] = "robots_disallow"
            stats["robots_blocked"] += 1
            continue
        stats["attempted"] += 1
        try:
            html = fetch(row["url"])
            page = extract(html, row["url"])
            if page is None and render:
                page = extract(render(row["url"]), row["url"])
        except BlockedURL:
            blocked_urls.add(row["url"])
            stats["blocklist"] = len(blocked_urls)
            continue
        except (OSError, ValueError, HTTPError) as exc:
            row["text_status"] = f"fetch_error:{type(exc).__name__}"
            stats["failed"] += 1
            continue
        finally:
            time.sleep(delay)
        if page is None:
            row["text_status"] = "no_article_body"
            stats["no_body"] += 1
            continue
        if row.get("evidence_excerpt"):
            row["search_snippet"] = row["evidence_excerpt"]
        row.update(evidence_excerpt=page["text"], text_scope="article", text_status="ok")
        if page.get("title") and generic_title(row.get("title")):
            # Listing link text was a button ("Read more"); the article's own title is the headline.
            row.update(title=" ".join(page["title"].split())[:300], link_text=row.get("title"), title_basis="page_metadata")
        if page.get("date") and not row.get("published_at"):
            row.update(published_at=page["date"], date_basis="page_metadata")
        if page.get("language") and not row.get("language"):
            row["language"] = page["language"]
        stats["extracted"] += 1
    return [row for row in rows if row["url"] not in blocked_urls] if blocked_urls else rows, stats
