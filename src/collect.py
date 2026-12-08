import argparse
import queue
from concurrent.futures import ThreadPoolExecutor
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from urllib.robotparser import RobotFileParser
from xml.etree import ElementTree


import taxonomy
import store
from apify_sources import ApifyBudget
from article_text import Robots, enrich
from countries import affiliation_country, attribute
from extra_sources import MODES, collect_extra
from news_sources import NEWS_MODES, collect_news
from open_data_sources import OPEN_MODES, collect_open
from record_contract import conform, conform_all, generic_title
from relevance import assess as assess_relevance, gate as relevance_gate
import route_health
import weekly_window
import quality
import raw_store
import streams
import url_blocklist
from collections import Counter

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
for _line in (ROOT / ".env").read_text(encoding="utf-8-sig").splitlines() if (ROOT / ".env").exists() else ():
    # Collector credentials only; report keys stay with report_operations.
    _name, _sep, _value = _line.partition("=")
    if _sep and _name.strip().startswith("BC53_"):
        os.environ.setdefault(_name.strip(), _value.strip())
AGENT = "MediNewsReport/0.1"
NCBI = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/"


# SQLite DDL of the collection store. On PostgreSQL the schema comes from migrations/postgres (0002_collection.sql);
# this text still defines the SQLite file layout, including weekly snapshots taken from PostgreSQL (store.snapshot).
SCHEMA = """
    CREATE TABLE IF NOT EXISTS items (
        url TEXT PRIMARY KEY, last_hash TEXT NOT NULL, observed_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS revisions (
        id INTEGER PRIMARY KEY, url TEXT REFERENCES items(url),
        payload TEXT NOT NULL, observed_at TEXT NOT NULL
    );
    CREATE TABLE IF NOT EXISTS sightings (
        source_id TEXT NOT NULL, scope TEXT NOT NULL,
        url TEXT REFERENCES items(url), last_seen_at TEXT NOT NULL,
        PRIMARY KEY(source_id, scope, url)
    );
    CREATE TABLE IF NOT EXISTS runs (
        id INTEGER PRIMARY KEY, source_id TEXT, observed_at TEXT,
        status TEXT, found INTEGER, added INTEGER, changed INTEGER, detail TEXT
    );
    -- 03/12/2026: "newest revision per URL" (export, route_health) scanned the table once per row: 42.6 s -> 46 ms
    CREATE INDEX IF NOT EXISTS revisions_url_id ON revisions(url, id);
"""


def connect(path, check_same_thread=True):
    # WAL: worker threads read while the main thread writes
    db = store.connect(path, check_same_thread=check_same_thread, foreign_keys=True, wal=True)
    if store.ensure_schema(db, SCHEMA) and "duration_ms" not in store.columns(db, "runs"):
        db.execute("ALTER TABLE runs ADD COLUMN duration_ms INTEGER")
    taxonomy.sync(db)  # 03/12/2026, giai đoạn B: bảng scopes, dimensions, scope_dimensions
    return db


def snapshot_schema():
    """SQLite DDL of a full collection file: the tables above, runs.duration_ms and the taxonomy tables."""
    return SCHEMA + "ALTER TABLE runs ADD COLUMN duration_ms INTEGER;\n" + taxonomy.SCHEMA


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def save(db, source, scope, rows):
    added = changed = 0
    seen = now()
    with db:
        # Read-then-write (last_hash decides whether a revision is added): two collector processes saving the same
        # URL at once both saw "new" and both added a revision (03/12/2026: 6 processes x 300 URLs gave 301-305).
        store.write_lock(db, "collect.save")
        for row in {row["url"]: row for row in rows}.values():
            url = row["url"]
            payload = json.dumps(row, ensure_ascii=False, sort_keys=True)
            digest = hashlib.sha256(payload.encode()).hexdigest()
            previous = db.execute("SELECT last_hash FROM items WHERE url=?", (url,)).fetchone()
            db.execute("INSERT INTO items VALUES (?, ?, ?) ON CONFLICT(url) DO UPDATE "
                       "SET last_hash=excluded.last_hash, observed_at=excluded.observed_at",
                       (url, digest, seen))
            if previous is None or previous[0] != digest:
                db.execute("INSERT INTO revisions(url,payload,observed_at) VALUES (?,?,?)",
                           (url, payload, seen))
                added += previous is None
                changed += previous is not None
            db.execute("INSERT INTO sightings VALUES (?,?,?,?) "
                       "ON CONFLICT(source_id,scope,url) DO UPDATE SET last_seen_at=excluded.last_seen_at",
                       (source, scope, url, seen))
    return added, changed


def plain(markup, limit):
    """Text of an abstract or feed summary: tags become spaces, whitespace collapses."""
    text = unescape(re.sub(r"<[^>]+>", " ", markup or ""))
    return " ".join(text.split())[:limit]


def text_fields(markup, scope, limit=6000):
    text = plain(markup, limit)
    return dict(evidence_excerpt=text, text_scope=scope) if text else {}


# Owner decisions (personal project, no DPO gate): 18/11/2026 text from public sources reached through official
# feeds, APIs or the owner's subscriptions may be sent to the models; 19/11/2026 the DPO gate is removed for text
# gathered with unofficial tools too (yt-dlp, bilibili-api). Platform rules still apply (YouTube data refreshed or
# deleted within 30 days, robots.txt, no anti-bot bypass). A source's own `model_input` always wins.
MODEL_INPUT_ACCESS = {"metadata_allowed", "public_unreviewed", "credentials_required", "gmail_metadata", "unofficial_tool"}


def model_input_allowed(record, sources):
    """Permission comes from the registry, never from the record: a source's explicit `model_input` first
    (false, true, or open-access records only), otherwise the source's access level (MODEL_INPUT_ACCESS)."""
    def policy(entry):
        # `model_input_since` (UTC ISO time): records first seen earlier, e.g. under a route's older search terms,
        # fall back to the access level.
        since = entry.get("model_input_since")
        if since and (record.get("first_seen_at") or "") < since:
            return None
        return entry.get("model_input")

    policies = {policy(entry) for entry in sources.values()}
    if False in policies:
        return False
    if True in policies:
        return True
    if "open_access" in policies:
        return record.get("open_access") is True
    return any(entry.get("access") in MODEL_INPUT_ACCESS for entry in sources.values())


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HttpsRedirect(HTTPRedirectHandler):
    """Article pages: follow at most 4 redirects, HTTPS only."""
    max_redirections = 4

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https":
            return None
        url_blocklist.require_allowed(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def get(url, headers=None, *, data=None, timeout=15, follow=False):
    url_blocklist.require_allowed(url)
    target = urlsplit(url)
    local_dtk = (target.scheme == "http" and target.netloc == "127.0.0.1:8766"
                 and target.path.startswith("/api/v1/bilibili/"))
    if target.scheme != "https" and not local_dtk:
        raise ValueError("HTTPS required")
    cached = raw_store.replayed(url) if data is None else None
    if cached is not None:
        return cached
    request = Request(url, data=data, headers={"User-Agent": AGENT, **(headers or {})})
    with build_opener(HttpsRedirect() if follow else NoRedirect()).open(request, timeout=timeout) as res:
        data = res.read(4_000_001)
        if len(data) > 4_000_000:
            raise ValueError("response exceeds 4 MB")
        text = data.decode(res.headers.get_content_charset() or "utf-8", errors="replace")
    raw_store.observe(url, text)
    return text


def get_playwright_page(url):
    url_blocklist.require_allowed(url)
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError as exc:
        raise OSError("Playwright is required for this source") from exc
    target = urlsplit(url)
    if target.scheme != "https":
        raise ValueError("HTTPS required")
    rules = url_blocklist.load()
    blocked_navigation = False
    redirect = None
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(channel="msedge", headless=True)
            try:
                context = browser.new_context(service_workers="block", accept_downloads=False)
                page = context.new_page()
                def handle_route(route):
                    nonlocal blocked_navigation, redirect
                    request = route.request
                    origin = urlsplit(request.url)
                    if url_blocklist.blocked(request.url, rules):
                        if request.is_navigation_request() and request.frame == page.main_frame:
                            blocked_navigation = True
                        route.abort()
                    elif (origin.scheme, origin.netloc) != (target.scheme, target.netloc):
                        route.abort()
                    elif request.resource_type in {"image", "media", "font"}:
                        route.abort()
                    elif (rules.domains or rules.urls) and request.is_navigation_request() and request.frame == page.main_frame:
                        # Playwright only routes the first URL of a redirect chain automatically.
                        try:
                            reply = route.fetch(max_redirects=0, timeout=15000)
                        except Error:
                            route.abort()
                            return
                        location = reply.headers.get("location")
                        if reply.status in {301, 302, 303, 307, 308} and location:
                            redirect = urljoin(request.url, location)
                            route.abort()
                        else:
                            route.fulfill(response=reply)
                    else:
                        route.continue_()
                page.route("**/*", handle_route)
                for _ in range(5):
                    redirect = None
                    try:
                        response = page.goto(url, wait_until="domcontentloaded", timeout=30000)
                    except Error:
                        if not redirect:
                            raise
                    if not redirect:
                        break
                    url_blocklist.require_allowed(redirect)
                    url = redirect
                else:
                    raise OSError("Too many article redirects")
                if response is None:
                    raise OSError("Playwright returned no HTTP response")
                url_blocklist.require_allowed(response.url)
                if response.status != 200:
                    raise HTTPError(url, response.status, response.status_text, None, None)
                if target.path == "/robots.txt":
                    return response.text()
                html = page.content()
                if len(html.encode("utf-8")) > 4_000_000:
                    raise ValueError("rendered page exceeds 4 MB")
                return html
            finally:
                browser.close()
    except Error as exc:
        if blocked_navigation:
            raise url_blocklist.BlockedURL("URL nằm trong danh sách Block.") from exc
        raise OSError(str(exc).splitlines()[0]) from exc


def curl_command():
    """curl.exe on Windows (the system curl, not PowerShell's alias), plain curl on Linux (Lightsail)."""
    return shutil.which("curl.exe") or shutil.which("curl") or "curl"


def get_web(url, source):
    if source.get("transport") == "playwright":
        return get_playwright_page(url)
    if source.get("transport") != "windows_curl":
        return get(url, follow=source.get("follow_redirects", False))
    url_blocklist.require_allowed(url)
    if urlsplit(url).scheme != "https":
        raise ValueError("HTTPS required")
    try:
        result = subprocess.run(
            [curl_command(), "--silent", "--show-error", "--proto", "=https",
             "--max-time", "15", "--max-filesize", "4000000", "--user-agent", AGENT,
             "--write-out", "\n%{http_code}", "--", url],
            capture_output=True, timeout=20, check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise OSError("web request timed out") from exc
    body, _, status = result.stdout.rpartition(b"\n")
    if not result.returncode and status == b"404":
        raise HTTPError(url, 404, "Not Found", None, None)
    if result.returncode or status != b"200":
        raise OSError(f"web request failed ({status.decode(errors='replace')})")
    return body.decode("utf-8-sig", errors="replace")


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []
        self.headings = []
        self.main_depth = 0
        self.hidden_depth = 0
        self.main_text = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag == "main":
            self.main_depth += 1
        if tag in {"script", "style", "template", "noscript", "nav", "footer", "svg"}:
            self.hidden_depth += 1
        if tag in {"a", "h1", "h2", "h3", "title"}:
            self.current = (tag, dict(attrs).get("href"), [])

    def handle_data(self, data):
        if self.main_depth and not self.hidden_depth and data.strip():
            self.main_text.append(data)
        if self.current:
            self.current[2].append(data)

    def handle_endtag(self, tag):
        if tag == "main":
            self.main_depth = max(0, self.main_depth - 1)
        if tag in {"script", "style", "template", "noscript", "nav", "footer", "svg"}:
            self.hidden_depth = max(0, self.hidden_depth - 1)
        if self.current and self.current[0] == tag:
            _, href, parts = self.current
            value = " ".join(" ".join(parts).split())
            if href and value:
                self.links.append((href, value))
            elif tag != "a" and value:
                self.headings.append(value)
            self.current = None


def web_rows(source, html):
    page = Page()
    page.feed(html)
    base = source["url"]
    if source["kind"] == "baseline":
        if not page.headings and not source.get("snapshot_label"):
            raise ValueError("page headings not found")
        row = dict(url=base, title=source.get("snapshot_label") or page.headings[0],
                   kind="baseline", published_at=None,
                   heading_hash=hashlib.sha256("\n".join(page.headings).encode()).hexdigest())
        if source.get("fingerprint_main") and page.main_text:
            normalized = " ".join(" ".join(page.main_text).split())
            row["main_hash"] = hashlib.sha256(normalized.encode()).hexdigest()
        if source.get("snapshot_text", True):
            # Text of the page body, so a change can be read as a diff instead of a new hash.
            from article_text import extract
            page_text = extract(html, base)
            if page_text:
                row.update(evidence_excerpt=page_text["text"], text_scope="page_snapshot")
        return [row]
    rows = {}
    keywords = [word.casefold() for word in source.get("keywords", [])]
    for href, title in page.links:
        if keywords and not any(word in title.casefold() for word in keywords):
            continue
        target = urlsplit(urljoin(base, href))
        if (target.scheme == "https" and target.netloc == urlsplit(base).netloc
                and target.path.startswith(source["prefix"])
                and target.path.rstrip("/") != source["prefix"].rstrip("/")):
            url = urlunsplit(("https", target.netloc, target.path.rstrip("/"), "", ""))
            title = " ".join(title.split())
            current = rows.get(url)
            # A card often links twice: headline and "Read more". Keep the headline whichever comes first.
            if current is None or (generic_title(current["title"]) and title and not generic_title(title)):
                rows[url] = dict(url=url, title=title, kind=source["kind"], published_at=None)
    if not rows:
        raise ValueError("no matching links; check page layout")
    return list(rows.values())


def pubmed_rows(response):
    result = response["result"]
    rows = []
    for pmid in result["uids"]:
        item = result[pmid]
        raw = item.get("pubdate") or None
        date = None
        if raw and re.fullmatch(r"\d{4} [A-Za-z]{3} \d{1,2}", raw):
            try:
                date = datetime.strptime(raw, "%Y %b %d").date().isoformat()
            except ValueError:
                pass
        rows.append(dict(url=f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/", native_id=pmid,
                         title=item["title"], kind="research", published_at=date,
                         source_date_raw=raw, journal=item.get("source"),
                         doi=next((x["value"] for x in item.get("articleids", [])
                                   if x["idtype"] == "doi"), None)))
    return rows


def europe_pmc_rows(response):
    rows = []
    for item in response["resultList"]["result"]:
        journal = ((item.get("journalInfo") or {}).get("journal") or {}).get("title")
        rows.append(dict(
            url=f'https://pubmed.ncbi.nlm.nih.gov/{item["pmid"]}/', native_id=item["pmid"],
            title=item["title"], kind="research", published_at=item.get("firstPublicationDate"),
            journal=journal or item.get("journalTitle"), doi=item.get("doi"),
            first_indexed_at=item.get("firstIndexDate"),
            # Addresses can carry author e-mails; keep only the country derived from them.
            affiliation_country=affiliation_country(item.get("affiliation")),
            open_access=item.get("isOpenAccess") == "Y", license=item.get("license"),
            **text_fields(item.get("abstractText"), "abstract")))
    return rows


def rss_rows(source, xml):
    if re.search(r"<!DOCTYPE|<!ENTITY", xml, re.IGNORECASE):
        raise ValueError("feed contains an unsupported XML declaration")
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise ValueError(f"invalid feed XML: {exc}") from exc
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]
    if root.tag not in {"rss", "RDF", "feed"}:
        raise ValueError("response is not RSS or Atom")
    keywords = [word.casefold() for word in source.get("keywords", [])]
    rows = {}
    for item in root.findall(".//item") + root.findall("./entry"):
        title = " ".join((item.findtext("title") or "").split())
        link = next((node.get("href") or node.text for node in item.findall("link")
                     if node.get("rel", "alternate") == "alternate"
                     and (node.get("href") or node.text)), None)
        if not title or not link:
            continue
        target = urlsplit(urljoin(source["url"], link.strip()))
        if target.scheme not in {"http", "https"} or not target.hostname or target.username:
            continue
        description = item.findtext("description") or item.findtext("summary") or ""
        if keywords and not any(word in f"{title} {description}".casefold() for word in keywords):
            continue
        raw = item.findtext("pubDate") or item.findtext("published") or item.findtext("date")
        published = None
        if raw:
            try:
                try:
                    date = parsedate_to_datetime(raw)
                except ValueError:
                    date = datetime.fromisoformat(raw)
                if date.tzinfo is None and source.get("utc_offset_hours") is not None:
                    # Feeds such as ibabynews give local time without a zone; the registry states the zone.
                    date = date.replace(tzinfo=timezone(timedelta(hours=source["utc_offset_hours"])))
                if date.tzinfo is not None:
                    published = date.astimezone(timezone.utc).isoformat()
                elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
                    published = date.date().isoformat()
            except (TypeError, ValueError, OverflowError):
                pass
        url = urlunsplit(target._replace(fragment=""))
        rows.setdefault(url, dict(url=url, title=title, kind="article",
                                  native_id=item.findtext("guid") or item.findtext("id"),
                                  published_at=published, source_date_raw=raw,
                                  **text_fields(description, "feed_summary", 2000)))
    return list(rows.values())


def recent_timestamp(value, cutoff):
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if stamp.tzinfo is None or stamp < cutoff:
            return None
        return stamp.astimezone(timezone.utc).isoformat()
    except ValueError:
        return None


def govuk_rows(response, source, cutoff):
    rows = []
    keywords = [word.casefold() for word in source["keywords"]]
    for entry in response["results"]:
        path, title = entry.get("link", ""), entry.get("title", "")
        if not path.startswith(("/government/", "/guidance/")) or not title:
            continue
        if not any(word in title.casefold() for word in keywords):
            continue
        stamp = recent_timestamp(entry.get("public_timestamp"), cutoff)
        if stamp is None:
            continue
        url = "https://www.gov.uk" + path
        if url in source.get("exclude_urls", []):
            continue
        rows.append(dict(url=url, title=title, kind="policy_candidate",
                         published_at=None, source_updated_at=stamp))
    return rows


def mastodon_rows(response, source, cutoff):
    if not isinstance(response, list):
        raise ValueError("invalid Mastodon timeline payload")
    rows = []
    keywords = [word.casefold() for word in source.get("keywords", [])]
    for entry in response:
        if entry.get("visibility") != "public" or entry.get("sensitive") or entry.get("reblog"):
            continue
        stamp = recent_timestamp(entry.get("created_at"), cutoff)
        url = entry.get("url") or entry.get("uri") or ""
        parsed = urlsplit(url)
        if not stamp or parsed.scheme != "https" or not parsed.hostname or parsed.username:
            continue
        content = entry.get("content") or ""
        if keywords and not any(word in content.casefold() for word in keywords):
            continue
        parent = entry.get("in_reply_to_id")
        rows.append(dict(url=urlunsplit(parsed._replace(fragment="")),
                         title="Mastodon public post",
                         kind="comment" if parent else "post", native_id=entry["id"],
                         parent_native_id=parent, published_at=stamp,
                         language=entry.get("language"),
                         content_hash=hashlib.sha256(content.encode()).hexdigest(),
                         **text_fields(content, "full", 3000)))
    return rows


# Routes whose upstream can filter or page back to a past window. RSS, Bing News, Mastodon tags, YouTube
# channel feeds and listing pages only expose recent items, so a past window cannot be rebuilt from them.
HISTORY_MODES = {"europe_pmc", "crossref", "openalex", "gdelt_doc", "jstage", "govuk_search", "bluesky_search",
                 "bilibili_search", "youtube_ytdlp", "reddit_arctic",
                 "brave_web"}  # 25/11/2026: Brave searches an exact date range (freshness=YYYY-MM-DDtoYYYY-MM-DD)


def collect(source, days, limit, historical=None):
    if source["mode"] in OPEN_MODES:
        return collect_open(source, days, limit, get)
    if source["mode"] in NEWS_MODES:
        return collect_news(source, days, limit, get)
    if source["mode"] in MODES:
        return collect_extra(source, days, limit, get)
    if source["mode"] in {"govuk_search", "mastodon_tag"}:
        cutoff = datetime.now(timezone.utc) - timedelta(days=days)
        if source["mode"] == "govuk_search":
            until = f",to:{source['window'][1].date()}" if source.get("window") else ""
            query = urlencode(dict(q=source["query"], count=max(limit, 50),
                                   filter_public_timestamp=f"from:{cutoff.date()}{until}",
                                   fields="title,link,public_timestamp"))
            response = json.loads(get("https://www.gov.uk/api/search.json?" + query))
            return govuk_rows(response, source, cutoff)[:limit]
        tag = source["tag"]
        host = source.get("instance", "mastodon.social")
        if not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", host):
            raise ValueError("invalid Mastodon instance")
        if not re.fullmatch(r"\w{1,64}", tag):
            raise ValueError("invalid Mastodon hashtag")
        query = urlencode(dict(limit=40))
        response = json.loads(get(f"https://{host}/api/v1/timelines/tag/{quote(tag, safe='')}?{query}"))
        rows = mastodon_rows(response, source, cutoff)[:limit]
        ids_with_replies = {str(entry.get("id")) for entry in response if entry.get("replies_count")}
        rules = url_blocklist.load()
        parents = [row for row in rows if row["kind"] == "post" and not url_blocklist.blocked(row["url"], rules)
                   and row["native_id"] in ids_with_replies and row["native_id"].isdigit()]
        for parent in parents[:2]:
            if len(rows) >= limit:
                break
            status_id = parent["native_id"]
            context = json.loads(get(f"https://{host}/api/v1/statuses/{status_id}/context"))
            replies = mastodon_rows(context["descendants"], dict(source, keywords=[]), cutoff)
            rows.extend(row for row in replies if row["parent_native_id"] == status_id)
        return list({row["url"]: row for row in rows}.values())[:limit]

    if source["mode"] == "rss":
        rows = rss_rows(source, get(source["url"], follow=source.get("follow_redirects", False)))
        cutoff_date = (datetime.now(timezone.utc) - timedelta(days=days - 1)).date().isoformat()
        return [row for row in rows
                if row["published_at"] is None or row["published_at"][:10] >= cutoff_date][:limit]
    if source["mode"] == "crossref":
        cutoff = datetime.now(timezone.utc).date()
        start = cutoff - timedelta(days=days - 1)
        if historical:
            start, cutoff = historical
        query = urlencode({
            "query.bibliographic": source["query"], "rows": min(limit * 3, 100) if source.get("keywords") else limit,
            "filter": f"from-pub-date:{start},until-pub-date:{cutoff},type:journal-article",
            "select": "DOI,title,published,container-title,abstract",
        })
        items = json.loads(get("https://api.crossref.org/works?" + query))["message"]["items"]
        keywords = [word.casefold() for word in source.get("keywords", [])]
        rows = []
        for item in items:
            if not item.get("title"):
                continue
            # Crossref ranks by loose word overlap, so "confinement" alone returns physics and chemistry.
            searchable = f'{item["title"][0]} {item.get("abstract") or ""}'.casefold()
            if keywords and not any(word in searchable for word in keywords):
                continue
            doi = item["DOI"].lower()
            parts = item.get("published", {}).get("date-parts", [[]])[0]
            date = datetime(*parts).date().isoformat() if len(parts) == 3 else None
            rows.append(dict(url=f"https://doi.org/{doi}", title=plain(item["title"][0], 500),
                             kind="research", published_at=date, doi=doi,
                             source_date_raw="-".join(f"{part:02d}" for part in parts) or None,
                             journal=next(iter(item.get("container-title", [])), None),
                             **text_fields(item.get("abstract"), "abstract")))
        return rows[:limit]
    if source["mode"] == "europe_pmc":
        cutoff = datetime.now(timezone.utc).date()
        start = cutoff - timedelta(days=days - 1)
        term = f'({source["query"]}) AND SRC:MED AND FIRST_IDATE:[{start} TO {cutoff}]'
        if historical:
            start, cutoff = historical
            term = f'({source["query"]}) AND SRC:MED AND FIRST_PDATE:[{start} TO {cutoff}]'
        query = urlencode(dict(query=term, format="json", pageSize=limit, resultType="core"))
        response = json.loads(get("https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + query))
        return europe_pmc_rows(response)
    if source["mode"] == "pubmed":
        query = urlencode(dict(db="pubmed", term=source["query"], retmode="json",
                               reldate=days, datetype="edat", retmax=limit, sort="pub_date"))
        ids = json.loads(get(NCBI + "esearch.fcgi?" + query))["esearchresult"]["idlist"]
        if not ids:
            return []
        time.sleep(0.4)
        query = urlencode(dict(db="pubmed", id=",".join(ids), retmode="json"))
        return pubmed_rows(json.loads(get(NCBI + "esummary.fcgi?" + query)))
    url = source["url"]
    robots = RobotFileParser()
    try:
        robots_text = get_web(f"https://{urlsplit(url).netloc}/robots.txt", source)
    except HTTPError as exc:
        if exc.code != 404:
            raise
        robots_text = ""
    robots.parse(robots_text.splitlines())
    if not robots.can_fetch(AGENT, url):
        raise ValueError("robots.txt disallows access")
    delay = robots.crawl_delay(AGENT) or 0
    if delay > 60:
        # Respect the site's pace instead of blocking the whole run (Songpa asks for 3600 s).
        raise ValueError(f"robots.txt crawl-delay {delay}s is too long for a scheduled run")
    time.sleep(max(1, delay))
    html = get_web(url, source)
    if source.get("expected_page_text") and source["expected_page_text"] not in html:
        raise ValueError("expected catalogue title not found")
    return web_rows(source, html)[:limit]


def manual_rows(path, source):
    with path.open(encoding="utf-8-sig", newline="") as file:
        rows = []
        for row in csv.DictReader(file):
            url = urlsplit(row["url"].strip())
            if url.scheme != "https" or url.netloc not in source["hosts"]:
                raise ValueError("URL does not match source")
            date = row["published_at"].strip()
            if date:
                date = datetime.strptime(date, "%Y-%m-%d").date().isoformat()
            title = row["title"].strip()
            if not title:
                raise ValueError("title is required")
            rows.append(dict(url=urlunsplit(url._replace(fragment="")), title=title,
                             kind=source["kind"], published_at=date or None))
    return rows


def stored_text(db, urls):
    """Text fields already stored for these URLs, so a rerun without text does not overwrite them."""
    keep = ("evidence_excerpt", "text_scope", "text_status", "search_snippet", "date_basis")
    found = {}
    for url in urls:
        latest = db.execute("SELECT payload FROM revisions WHERE url=? ORDER BY id DESC LIMIT 1", (url,)).fetchone()
        if latest:
            payload = json.loads(latest[0])
            if payload.get("text_scope") == "article":
                found[url] = {key: payload[key] for key in keep if key in payload}
                if payload.get("date_basis") == "page_metadata":
                    found[url]["published_at"] = payload.get("published_at")
                if payload.get("title_basis") == "page_metadata":
                    found[url].update({key: payload[key] for key in ("title", "link_text", "title_basis")})
    return found


def in_window(row, window):
    stamp = row.get("published_at")
    if not stamp:
        return row.get("kind") == "baseline"
    try:
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        return False
    if moment.tzinfo is None:  # date-only values are local dates in Vietnam time
        moment = moment.replace(tzinfo=timezone(timedelta(hours=7)))
    return window[0] <= moment < window[1]


def run_source(db, source, days, limit, historical, robots):
    """Collect one route; one retry on timeouts and dropped connections."""
    rules = url_blocklist.load()
    if any(url_blocklist.blocked(url, rules) for url in route_targets(source)):
        raise url_blocklist.BlockedURL("Tuyến bị chặn trong danh sách Block.")
    # A route may cap its own volume (e.g. X: one account's daily limit is shared by all X routes).
    limit = min(limit, int(source.get("max_items") or limit))
    window = None
    if historical and source["mode"] not in {"europe_pmc", "crossref"}:
        # Window in Vietnam time, [first day 00:00, day after last day 00:00).
        vn = timezone(timedelta(hours=7))
        window = (datetime.combine(historical[0], datetime.min.time(), vn),
                  datetime.combine(historical[1] + timedelta(days=1), datetime.min.time(), vn))
        source = dict(source, window=window)
        days = (datetime.now(timezone.utc) - window[0]).days + 1
        historical = None
    if source["mode"] == "youtube_ytdlp":
        # 01/12/2026: yt-dlp opens every search result one by one (about 3 s each) to read its date; the YouTube
        # host is the collector's longest serial lane (1,081 s on 30/11). Videos already stored are not opened
        # again: the snapshot reads them from the store, so only their view counts stop refreshing.
        source = dict(source, known_urls={url for url, in db.execute(
            "SELECT url FROM items WHERE url LIKE 'https://www.youtube.com/watch?v=%' AND url NOT LIKE '%&lc=%'")})
    for attempt in (1, 2):
        try:
            rows = collect(source, days, limit, historical) if historical else collect(source, days, limit)
            if window:
                rows = [row for row in rows if in_window(row, window)]
            break
        except (TimeoutError, ConnectionError, URLError) as exc:
            if attempt == 2 or isinstance(exc, HTTPError):
                raise
            time.sleep(5)
    rules = url_blocklist.load()
    rows = [row for row in rows if not url_blocklist.blocked(row.get("url"), rules)]
    if not source.get("fetch_text"):
        return rows
    known = stored_text(db, [row["url"] for row in rows])
    for row in rows:
        stored = dict(known.get(row["url"], {}))
        if row.get("published_at"):
            stored.pop("published_at", None)
            stored.pop("date_basis", None)
        row.update(stored)
    render = get_playwright_page if source.get("render_fallback") else None
    raw_store.enrich_phase()  # article pages are not kept in the raw tier
    rows, stats = enrich(rows, lambda url: get(url, timeout=20, follow=True), known=set(known),
                         limit=source.get("text_limit", 8), robots=robots, render=render)
    return rows + [stats]


HOST_BY_MODE = {
    "bing_news": "bing.com", "gdelt_doc": "gdeltproject.org", "crossref": "crossref.org", "europe_pmc": "ebi.ac.uk",
    "openalex": "openalex.org", "jstage": "jstage.jst.go.jp", "pubmed": "ncbi.nlm.nih.gov", "ndl_search": "ndl.go.jp",
    "youtube_ytdlp": "youtube.com", "youtube_feed": "youtube.com", "youtube_search": "googleapis.com",
    "bluesky_search": "bsky.app", "omkar_tiktok_comments": "tiktok.com",
    "apify_tiktok": "apify.com", "apify_facebook": "apify.com", "apify_xhs": "apify.com", "bilibili_search": "bilibili.com", "dtk_bilibili": "bilibili.com",
    "reddit_arctic": "arctic-shift.photon-reddit.com", "newsletter_imap": "imap.gmail.com",
    "clinicaltrials": "clinicaltrials.gov", "openfda_510k": "fda.gov", "federal_register": "federalregister.gov",
    "medrxiv": "biorxiv.org", "govuk_search": "gov.uk", "brave_web": "brave.com", "x_recent": "x.com",
    "threads_search": "threads.net", "naver_news": "naver.com", "naver_cafe": "naver.com"}
SECOND_LEVEL = {"co", "com", "org", "gov", "ac", "or", "ne", "go", "net", "edu"}
PLATFORM_BY_MODE = {
    "apify_facebook": "facebook.com", "apify_instagram": "instagram.com", "apify_naver": "naver.com",
    "apify_naver_place": "naver.com", "apify_threads": "threads.net", "apify_x": "x.com", "apify_tiktok": "tiktok.com",
    "apify_xhs": "xiaohongshu.com", "reddit_arctic": "reddit.com",
    "youtube_search": "youtube.com",
}


def route_targets(source):
    mode = source["mode"]
    if mode in {"web", "rss", "manual"}:
        yield source.get("url")
    for key in ("publisher_url", "signup_url", "video_url"):
        yield source.get(key)
    host = (source.get("instance", "mastodon.social") if mode == "mastodon_tag"
            else PLATFORM_BY_MODE.get(mode, HOST_BY_MODE.get(mode)))
    if host:
        yield f"https://{host}"
    if mode == "youtube_feed" and source.get("channel_id"):
        yield f"https://youtube.com/channel/{source['channel_id']}"
    if mode == "youtube_ytdlp":
        yield "https://youtube.com/results"


def host_key(source):
    """The server a route talks to; routes with the same key never run at the same time."""
    if source.get("transport") == "playwright" or source.get("render_fallback"):
        return "playwright"  # one browser at a time
    if str(source.get("mode", "")).startswith("apify_"):
        # Apify runs actors on its own servers: platforms run side by side (up to 5 jobs per account),
        # routes of one platform and account one after another.
        return f"apify.com/{source['mode']}/{source.get('token_env', 'BC53_APIFY_TOKEN')}"
    if source.get("mode") == "mastodon_tag":
        return source.get("instance", "mastodon.social")
    if source.get("mode") in HOST_BY_MODE:
        return HOST_BY_MODE[source["mode"]]
    labels = (urlsplit(source.get("url") or "").hostname or source.get("mode") or "?").lower().split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in SECOND_LEVEL:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def source_enabled(source):
    if source["mode"] == "manual":
        return False
    if source["access"] in {"metadata_allowed", "public_unreviewed", "unofficial_tool"}:
        return True
    tokens = {"apify_tiktok": ("BC53_APIFY_TOKEN",), "apify_facebook": ("BC53_APIFY_TOKEN",),
              "apify_xhs": ("BC53_APIFY_TOKEN",), "apify_instagram": ("BC53_APIFY_TOKEN",),
              "apify_threads": ("BC53_APIFY_TOKEN",), "apify_x": ("BC53_APIFY_TOKEN",), "apify_naver": ("BC53_APIFY_TOKEN",),
              "apify_naver_place": ("BC53_APIFY_TOKEN",),
              "newsletter_imap": ("BC53_GMAIL_APP_PASSWORD",), "youtube_search": ("BC53_YOUTUBE_KEY",),
              "naver_news": ("BC53_NAVER_ID", "BC53_NAVER_KEY"), "naver_cafe": ("BC53_NAVER_ID", "BC53_NAVER_KEY"),
              "brave_web": ("BC53_BRAVE_KEY",), "x_recent": ("BC53_X_AUTH_TOKEN",)}.get(source["mode"])
    if source["mode"] == "newsletter_imap" and source["access"] == "credentials_required":
        # App password (IMAP) or the read-only OAuth token of the newsletter inbox (Gmail API), 19/11/2026.
        oauth = all(os.environ.get(name, "").strip() for name in
                    ("BC53_NEWSLETTER_OAUTH_REFRESH_TOKEN", "BC53_GMAIL_OAUTH_CLIENT_ID", "BC53_GMAIL_OAUTH_CLIENT_SECRET"))
        return oauth or bool(os.environ.get("BC53_GMAIL_APP_PASSWORD", "").strip())
    if tokens and source.get("token_env"):
        tokens = (source["token_env"],)  # e.g. a second Apify account (BC53_APIFY_TOKEN_2)
    return (source["access"] == "credentials_required" and tokens is not None
            and all(os.environ.get(name, "").strip() for name in tokens))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["list", "run", "import", "export"])
    parser.add_argument("--source", action="append")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--output", type=Path, help="Đường dẫn riêng cho snapshot export")
    parser.add_argument("--days", type=int, default=14, choices=range(1, 91), metavar="1..90")
    parser.add_argument("--limit", type=int, default=25, choices=range(1, 101), metavar="1..100")
    parser.add_argument("--registry", type=Path, default=ROOT / "sources.json")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--historical-from", type=datetime.fromisoformat)
    parser.add_argument("--historical-through", type=datetime.fromisoformat)
    parser.add_argument("--include-dormant", action="store_true", help="Chạy cả tuyến đang nghỉ (dormant/failing)")
    parser.add_argument("--midweek", action="store_true",
                        help="Lượt giữa tuần: chỉ tuyến có \"midweek\": true, giữ ngân sách Apify cho các lượt thứ Hai")
    parser.add_argument("--workers", type=int, default=6, help="Số máy chủ được thu song song (mỗi máy chủ một tuyến)")
    parser.add_argument("--replay-raw", metavar="YYYY-MM-DD", help="Chạy lại bộ phân tích từ dữ liệu thô của ngày này")
    parser.add_argument("--window-from", type=weekly_window.parse_day, help="export: ngày đầu cửa sổ báo cáo (giờ VN)")
    parser.add_argument("--window-through", type=weekly_window.parse_day, help="export: ngày cuối cửa sổ báo cáo")
    parser.add_argument("--exclude-reported", action="store_true",
                        help="export tuần: bỏ URL đã có trong 4 bản chốt tuần trước (data/weekly)")
    parser.add_argument("--research-cap", type=float, default=streams.RESEARCH_CAP,
                        help="export với cửa sổ: tỉ trọng tối đa của luồng nghiên cứu trong snapshot (0..1)")
    parser.add_argument("--previous-cutoff", type=datetime.fromisoformat,
                        help="export: thời điểm chụp snapshot tuần trước (để nhận bài đến muộn)")
    args = parser.parse_args()
    window = None
    if args.window_from or args.window_through:
        if args.action != "export" or not args.window_from or not args.window_through or args.window_from > args.window_through:
            parser.error("invalid report window")
        window = weekly_window.bounds(args.window_from, args.window_through)
    historical = None
    if args.historical_from or args.historical_through:
        if args.action != "run" or not args.historical_from or not args.historical_through or args.historical_from > args.historical_through:
            parser.error("invalid historical window")
        historical = (args.historical_from.date(), args.historical_through.date())
    registry = json.loads(args.registry.read_text(encoding="utf-8-sig"))
    unknown = set(args.source or []) - set(registry)
    if unknown:
        parser.error(f"unknown source: {', '.join(sorted(unknown))}")
    selected = [(key, registry[key]) for key in (args.source or registry)]
    if args.midweek:
        # 01/12/2026: Apify routes of high value also run on Thursday; each one keeps the estimated cost of the
        # cycle's remaining Monday runs on its account (apify_sources.check_budget).
        if args.action != "run":
            parser.error("--midweek only applies to run")
        from apify_sources import monday_reserves
        reserves = monday_reserves(registry)
        selected = [(key, dict(entry, monday_reserve_usd=reserves.get(entry.get("token_env", "BC53_APIFY_TOKEN"), 0.0)))
                    for key, entry in selected if entry.get("midweek")]
    # Full runs skip routes the health check marked dormant or failing, except for a weekly probe.
    # Routes named with --source always run.
    resting, health = set(), {}
    if args.action == "run" and not historical:
        health = route_health.load_states(args.data_dir)
    if args.action == "run" and not args.source and not args.include_dormant and not historical:
        resting = {key for key, state in health.items() if route_health.should_rest(state)}
    if historical:
        # Wayback (archived web pages) was removed on 19/11/2026: two backfills got 0 pages (HTTP 429). Web pages
        # have no history before the weekly runs began storing them.
        selected = [(key, entry) for key, entry in selected if entry["mode"] in HISTORY_MODES]
    if args.action == "list":
        for key, entry in selected:
            print(key, entry["scope"], entry["mode"], entry["access"])
        return 0
    if args.action == "import" and (len(args.source or []) != 1 or not args.input):
        parser.error("import requires one --source and --input")
    args.data_dir.mkdir(parents=True, exist_ok=True)
    with closing(connect(args.data_dir / "collection.sqlite3")) as db:
        if args.action == "export":
            db.execute("BEGIN")
            snapshot_at = datetime.now(timezone.utc)
            previous_cutoff = args.previous_cutoff
            if previous_cutoff and previous_cutoff.tzinfo is None:
                previous_cutoff = previous_cutoff.replace(tzinfo=weekly_window.VN)
            written = Counter()
            records = []
            for url, payload, timestamp, first_seen in db.execute(
                "SELECT r.url,r.payload,r.observed_at,(SELECT min(observed_at) FROM revisions WHERE url=r.url) "
                "FROM revisions r WHERE r.id=(SELECT max(id) FROM revisions WHERE url=r.url) ORDER BY r.url"
            ):
                if True:  # keeps the per-record block at its original indentation
                    origins = db.execute("SELECT source_id,scope FROM sightings WHERE url=?", (url,)).fetchall()
                    source_ids = sorted({key for key, _ in origins})
                    source_groups = {key: registry.get(key, {}).get("source_group") for key in source_ids}
                    sources = {key: registry.get(key, {}) for key in source_ids}
                    # Same contract as at collection time, so old records get date_basis/text_scope too.
                    stored, _ = conform(json.loads(payload), next((e.get("mode") for e in sources.values() if e.get("mode")), ""))
                    stored.update(assess_relevance(stored))
                    record = dict(stored, observed_at=timestamp, first_seen_at=first_seen,
                                  model_input_allowed=model_input_allowed(dict(stored, first_seen_at=first_seen), sources),
                                  terms_reviewed=all(entry.get("access") == "metadata_allowed" for entry in sources.values()),
                                  **attribute(stored, sources),
                                  candidate_scopes=sorted({scope for _, scope in origins}),
                                  source_ids=source_ids,
                                  group=sorted({group for group in source_groups.values() if group}),
                                  source_provenance=[dict(source_id=key, source_group=group,
                                                          query_language=registry.get(key, {}).get("query_language"))
                                                     for key, group in source_groups.items()])
                    query_languages = {entry.get("query_language") for entry in sources.values()} - {None}
                    if not record.get("language") and len(query_languages) == 1 and record.get("text_scope") == "full":
                        # Social text found by a single-language query; marked so it is not mistaken for detection.
                        record.update(language=query_languages.pop(), language_basis="query")
                    if record.get("kind") == "baseline":
                        record["content_changed_at"] = weekly_window.content_changed_at(db.execute(
                            "SELECT payload, observed_at FROM revisions WHERE url=? ORDER BY id", (url,)).fetchall())
                    records.append(record)
            # Language, comment relevance and story clusters need the whole store, so they run after the loop.
            # Clusters are built on every record before the report window is applied, so a story keeps its id.
            quality.finalize(records)
            for record in records:
                record["stream"] = streams.stream(record)
            extra = []
            if window:
                selected_records = []
                # 01/12/2026: a weekly snapshot reports an item once (re-dated pages and journal issue dates came
                # back every week). Range reports and backfills leave this off and keep every item of their window.
                weekly_dir = args.data_dir / "weekly"
                reported = (weekly_window.reported_urls(weekly_dir, window[0])
                            if args.exclude_reported and weekly_dir.is_dir() else set())
                for record in records:
                    basis = weekly_window.window_basis(record, *window, snapshot_at, previous_cutoff)
                    if basis is not None and basis != "page_change" and record["url"] in reported:
                        written["already_reported"] += 1
                        continue
                    if basis is not None:
                        record["window_basis"] = basis
                        selected_records.append(record)
                # Research is its own stream with a share cap, so papers do not crowd out market signals;
                # research above the cap goes to a side file, nothing is dropped.
                records, extra = streams.cap_research(selected_records, args.research_cap)
                skipped = written.pop("already_reported", 0)
                written.update(Counter(record["window_basis"] for record in records))
            output_path = args.output or args.data_dir / "items.jsonl"
            with output_path.open("w", encoding="utf-8") as output:
                for record in records:
                    output.write(json.dumps(record, ensure_ascii=False) + "\n")
            if window:
                extra_path = output_path.with_name(output_path.stem + ".research-extra.jsonl")
                with extra_path.open("w", encoding="utf-8") as output:
                    for record in extra:
                        output.write(json.dumps(record, ensure_ascii=False) + "\n")
                manifest = dict(window_from=window[0].isoformat(), window_until=window[1].isoformat(),
                                snapshot_at=snapshot_at.isoformat(timespec="seconds"),
                                previous_cutoff=previous_cutoff.isoformat() if previous_cutoff else None,
                                records=sum(written.values()), by_basis=dict(written),
                                by_stream=dict(Counter(record["stream"] for record in records)),
                                research_cap=args.research_cap, research_extra=len(extra), already_reported=skipped)
                output_path.with_suffix(".manifest.json").write_text(
                    json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
                print("window export", manifest)
            return 0
        failed = []
        robots = Robots(lambda url: get(url, timeout=20))
        raw_root = args.data_dir / "raw"
        if args.action == "run" and not args.replay_raw:
            raw_store.purge(raw_root)
        db_path = args.data_dir / "collection.sqlite3"

        def fetch_route(key, source):
            """Network part of one route. Runs in a worker thread with its own read connection."""
            started = time.monotonic()
            reader = connect(db_path, check_same_thread=False)
            raw_store.begin(key, raw_root, args.replay_raw)
            try:
                days = route_health.catch_up_days(health.get(key, {}), args.days)
                # Replay never fetches articles, but still merges the text already stored (text_limit=0).
                source = dict(source, text_limit=0) if args.replay_raw else source
                rows = run_source(reader, source, days, args.limit, historical, robots)
                if args.replay_raw:
                    # Keep the text_status of the last real fetch, so a replay does not count as a change.
                    for row in rows:
                        latest = row.get("url") and reader.execute(
                            "SELECT payload FROM revisions WHERE url=? ORDER BY id DESC LIMIT 1", (row["url"],)).fetchone()
                        if latest and not row.get("text_status") and json.loads(latest[0]).get("text_status"):
                            row["text_status"] = json.loads(latest[0])["text_status"]
                detail = f"catch_up_days={days}" if days != args.days else ""
                if source.get("fetch_text"):
                    detail = (detail + " text " + " ".join(f"{k}={v}" for k, v in rows.pop().items())).strip()
                kept = raw_store.end()
                return key, rows, (detail + (f" raw={kept}" if kept else "")).strip(), None, started
            except Exception as exc:  # one broken route must not stop the others
                raw_store.end()
                return key, None, "", exc, started
            finally:
                reader.close()

        def finish(key, source, rows, status, detail, error, started):
            """Contract, topic gate, save and run log: always on the main thread (single writer)."""
            counts = (0, 0, 0)
            try:
                if error is not None:
                    raise error
                rules = url_blocklist.load()
                if any(url_blocklist.blocked(url, rules) for url in route_targets(source)):
                    raise url_blocklist.BlockedURL("Tuyến bị chặn trong danh sách Block.")
                rows, issues = conform_all(rows, source["mode"])
                rows = [row for row in rows if not url_blocklist.blocked(row["url"], rules)]
                if issues:
                    detail = (detail + " contract " + " ".join(f"{k}={v}" for k, v in sorted(issues.items()))).strip()
                if source.get("min_relevance"):
                    # Topic gate for general feeds (set by portfolio.py): off-topic rows are not stored at all.
                    rows, gated = relevance_gate(rows, source["min_relevance"])
                    if gated:
                        detail = (detail + f" gated_low={gated}").strip()
                counts = (len(rows), *save(db, key, source["scope"], rows))
            except (url_blocklist.BlockedURL, ApifyBudget) as exc:
                status, detail = "skipped", str(exc)
            except Exception as exc:
                status, detail = "error", f"{type(exc).__name__}: {exc}"[:300]
                failed.append(key)
            with db:
                db.execute("INSERT INTO runs(source_id,observed_at,status,found,added,changed,detail,duration_ms) "
                           "VALUES (?,?,?,?,?,?,?,?)",
                           (key, now(), status, *counts, detail, int((time.monotonic() - started) * 1000)))
            print(key, status, f"found={counts[0]} added={counts[1]} changed={counts[2]}", detail, flush=True)

        network = []
        for key, source in selected:
            started = time.monotonic()
            if args.action == "import" and source["mode"] == "manual":
                try:
                    finish(key, source, manual_rows(args.input, source), "ok", "", None, started)
                except Exception as exc:
                    finish(key, source, None, "ok", "", exc, started)
            elif key in resting and source_enabled(source):
                finish(key, source, [], "resting", "route_health: dormant or failing; next probe due later", None, started)
            elif args.action == "run" and source_enabled(source):
                network.append((key, source))
            else:
                finish(key, source, [], "skipped",
                       f"tắt trong sources.json: {source.get('disabled_reason') or 'restricted'}"
                       if source.get("access") == "restricted"
                       else "missing BC53_APIFY_TOKEN" if source["mode"].startswith("apify_")
                       else "missing BC53_X_AUTH_TOKEN" if source["mode"] == "x_recent"
                       else "manual input or metadata permission pending", None, started)
        # Routes of one host run one after another (politeness, rate limits); different hosts run in parallel.
        # The longest host groups start first, from the durations of the last run.
        groups = {}
        for key, source in network:
            groups.setdefault(host_key(source), []).append((key, source))
        last = dict(db.execute("SELECT source_id, duration_ms FROM runs r WHERE id=(SELECT max(id) FROM runs "
                               "WHERE source_id=r.source_id AND duration_ms IS NOT NULL)"))
        ordered = sorted(groups.values(), key=lambda g: -sum(last.get(k) or 30_000 for k, _ in g))
        results = queue.Queue()

        def run_group(group):
            for key, source in group:
                results.put((source, *fetch_route(key, source)))

        workers = 1 if historical else max(1, args.workers)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(run_group, group) for group in ordered]
            for _ in range(len(network)):
                source, key, rows, detail, error, started = results.get()
                finish(key, source, rows, "ok", detail, error, started)
            for future in futures:
                future.result()
        return int(bool(failed))


if __name__ == "__main__":
    import telemetry

    if os.environ.get("BC53_TRACE_ID") and os.environ.get("BC53_TRACE_PARENT"):
        # The weekly/range parent already times this collector command.
        raise SystemExit(main())
    telemetry.configure()
    with telemetry.run("medireport-collection"):
        code = main()
        telemetry.stage("Kết quả thu thập", exit_code=code or 0)
    raise SystemExit(code)


