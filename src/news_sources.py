"""Free discovery routes added 17/11/2026: Bing News RSS, GDELT DOC, OpenAlex and J-STAGE.

Each returns collector rows. Search snippets are kept as `search_snippet` text; the article itself is
fetched later by article_text.enrich only when the target host's robots.txt allows it.
"""
import json
import re
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit
from xml.etree import ElementTree

from countries import mentions

NEWS_MODES = {"bing_news", "gdelt_doc", "openalex", "jstage"}
TRACKING = re.compile(r"^(utm_|fbclid$|gclid$|ocid$|cvid$|ei$)", re.IGNORECASE)


def _plain(markup, limit):
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", markup or "")).split())[:limit]


def _clean_url(raw):
    parsed = urlsplit(raw or "")
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username:
        return None
    query = [(k, v) for k, values in parse_qs(parsed.query, keep_blank_values=True).items()
             for v in values if not TRACKING.match(k)]
    return urlunsplit(parsed._replace(scheme="https", query=urlencode(query), fragment=""))


def _xml(text):
    if re.search(r"<!DOCTYPE|<!ENTITY", text, re.IGNORECASE):
        raise ValueError("unsupported XML declaration")
    try:
        return ElementTree.fromstring(text)
    except ElementTree.ParseError as exc:
        raise ValueError(f"invalid XML: {exc}") from exc


def _stamp(value):
    if not value:
        return None
    try:
        try:
            date = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            date = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError, OverflowError):
        return None
    return date.astimezone(timezone.utc).isoformat() if date.tzinfo else None


def bing_rows(xml, source, cutoff):
    root = _xml(xml)
    rows = {}
    for item in root.iter("item"):
        link = item.findtext("link") or ""
        # Bing wraps the article in apiclick.aspx?url=<target>; keep the target only.
        target = parse_qs(urlsplit(link).query).get("url", [link])[0]
        url, title = _clean_url(target), " ".join((item.findtext("title") or "").split())
        published = _stamp(item.findtext("pubDate"))
        if not url or not title or (published and published < cutoff.isoformat()):
            continue
        publisher = next((node.text for node in item if node.tag.endswith("Source")), None)
        snippet = _plain(item.findtext("description"), 1000)
        rows.setdefault(url, dict(url=url, title=title, kind="article", published_at=published,
                                  publisher=publisher, search_market=source["market"],
                                  language=source.get("query_language"),
                                  **({"evidence_excerpt": snippet, "text_scope": "search_snippet"} if snippet else {})))
    return list(rows.values())


GDELT_SPACING = 6            # GDELT asks for at most one request every 5 seconds per IP
GDELT_BACKOFF = (15, 30, 60)  # its 429 is a short per-IP throttle; spaced retries usually succeed
_gdelt_last = [0.0]


def gdelt_fetch(fetch, url, sleep=time.sleep, clock=time.monotonic):
    """One GDELT DOC request, spaced from the previous one and retried on HTTP 429."""
    from urllib.error import HTTPError
    for attempt, pause in enumerate((0, *GDELT_BACKOFF)):
        sleep(max(pause, _gdelt_last[0] + GDELT_SPACING - clock()))
        _gdelt_last[0] = clock()
        try:
            return fetch(url, timeout=40)
        except HTTPError as exc:
            if exc.code != 429 or attempt == len(GDELT_BACKOFF):
                raise
    raise RuntimeError("unreachable")


def gdelt_rows(payload, source):
    rows = []
    for article in payload.get("articles", []):
        url = _clean_url(article.get("url"))
        if not url or not article.get("title"):
            continue
        seen = article.get("seendate") or ""
        match = re.fullmatch(r"(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z", seen)
        country = mentions(article.get("sourcecountry") or "")
        rows.append(dict(url=url, title=" ".join(article["title"].split()), kind="article",
                         # GDELT reports when it saw the article, not when it was published.
                         published_at=None, gdelt_seen_at=(
                             datetime(*map(int, match.groups()), tzinfo=timezone.utc).isoformat() if match else None),
                         publisher=article.get("domain"), publisher_country=country[0] if country else None,
                         gdelt_language=article.get("language")))
    return rows


def openalex_rows(payload):
    rows = []
    for work in payload.get("results", []):
        title = _plain(work.get("title"), 500)
        doi = (work.get("doi") or "").removeprefix("https://doi.org/").lower() or None
        url = f"https://doi.org/{doi}" if doi else _clean_url((work.get("primary_location") or {}).get("landing_page_url"))
        if not title or not url:
            continue
        index = work.get("abstract_inverted_index") or {}
        words = sorted((pos, word) for word, positions in index.items() for pos in positions)
        first = next(iter(work.get("authorships") or []), {})
        countries = first.get("countries") or [c for inst in first.get("institutions", [])
                                               for c in [inst.get("country_code")] if c]
        oa = work.get("open_access") or {}
        row = dict(url=url, title=title, kind="research", published_at=work.get("publication_date"),
                   doi=doi, journal=((work.get("primary_location") or {}).get("source") or {}).get("display_name"),
                   affiliation_country=countries[0] if countries else None,
                   open_access=bool(oa.get("is_oa")), license=(work.get("primary_location") or {}).get("license"),
                   native_id=work.get("id"))
        if words:
            row.update(evidence_excerpt=" ".join(word for _, word in words)[:6000], text_scope="abstract")
        rows.append(row)
    return rows


def jstage_rows(xml, cutoff):
    root = _xml(xml)
    for node in root.iter():
        node.tag = node.tag.rsplit("}", 1)[-1]
    rows = []
    for entry in root.iter("entry"):
        title = " ".join((entry.findtext("article_title/ja") or entry.findtext("article_title/en")
                          or entry.findtext("title") or "").split())
        link = entry.findtext("article_link/ja") or entry.findtext("article_link/en")
        if not link:
            link = next((node.get("href") for node in entry.iter("link") if node.get("href")), None)
        url = _clean_url(link)
        year = entry.findtext("pubyear")
        if not title or not url or (year and year.isdigit() and int(year) < cutoff.year):
            continue
        rows.append(dict(url=url, title=title, kind="research", published_at=None, source_date_raw=year,
                         doi=(entry.findtext("doi") or "").lower() or None, language="ja",
                         journal=entry.findtext("material_title/ja") or entry.findtext("material_title/en")))
    return rows


def collect_news(source, days, limit, fetch):
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    mode = source["mode"]
    if mode == "bing_news":
        rows = []
        for term in source["queries"]:
            query = urlencode(dict(q=term, format="rss", setlang=source["setlang"], cc=source["market"]))
            rows += bing_rows(fetch("https://www.bing.com/news/search?" + query), source, cutoff)
            time.sleep(1)
        return list({row["url"]: row for row in rows}.values())[:limit]
    if mode == "gdelt_doc":
        span = (dict(startdatetime=source["window"][0].astimezone(timezone.utc).strftime("%Y%m%d%H%M%S"),
                     enddatetime=source["window"][1].astimezone(timezone.utc).strftime("%Y%m%d%H%M%S"))
                if source.get("window") else dict(timespan=f"{min(days, 90)}d"))
        query = urlencode(dict(query=source["query"], mode="artlist", format="json", sort="datedesc",
                               maxrecords=min(limit, 250), **span))
        text = gdelt_fetch(fetch, "https://api.gdeltproject.org/api/v2/doc/doc?" + query)
        if text.strip() and not text.lstrip().startswith("{"):
            # GDELT answers query errors as plain text with HTTP 200 ("Queries containing OR'd terms must be ...").
            raise ValueError("GDELT: " + " ".join(text.split())[:160])
        return gdelt_rows(json.loads(text) if text.strip() else {}, source)[:limit]
    if mode == "openalex":
        query = urlencode({"search": source["query"], "per-page": min(limit, 50), "sort": "publication_date:desc",
                           "filter": f"from_publication_date:{cutoff.date()},type:article"
                                     + (f",to_publication_date:{(source['window'][1] - timedelta(days=1)).date()}" if source.get("window") else "")
                                     + (",authorships.institutions.country_code:" + "|".join(source["country_filter"])
                                        if source.get("country_filter") else ""),
                           "select": "id,doi,title,publication_date,authorships,primary_location,open_access,abstract_inverted_index"})
        return openalex_rows(json.loads(fetch("https://api.openalex.org/works?" + query, timeout=40)))[:limit]
    if mode == "jstage":
        query = urlencode(dict(service=3, keyword=source["query"], count=min(limit, 100), pubyearfrom=cutoff.year,
                               **({"pubyearto": source["window"][1].year} if source.get("window") else {})))
        return jstage_rows(fetch("https://api.jstage.jst.go.jp/searchapi/do?" + query, timeout=40), cutoff)[:limit]
    raise ValueError(f"unsupported news mode: {mode}")
