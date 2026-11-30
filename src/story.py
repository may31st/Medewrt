"""Story clusters: the same news or paper found through several routes or outlets becomes one story.

Why: the store de-duplicated only by URL, so a syndicated wire story, an article found by Bing and by RSS under
different URLs, or a paper indexed by Crossref, Europe PMC and OpenAlex counted as several items. The number of
independent origins of a story is the strongest ranking signal we have, and it needs these clusters.

Rules (deliberately strict; a missed merge costs less than a false one):
  * same DOI                                  -> same story (research found in several databases)
  * same canonical URL                        -> same story (tracking parameters, www, m., amp, trailing slash)
  * titles with character-trigram Jaccard >= 0.72, both titles at least 25 characters, same `kind` family,
    and published within 10 days of each other -> same story (works for every script, CJK included)
Social posts and comments are never merged by text: short posts share wording without being the same story.

Origins: one origin per registrable domain (vnexpress.net, nhs.uk ...); for research the DOI is the origin, so
three databases indexing one paper count once.
"""
import hashlib
import re
import unicodedata
from datetime import datetime, timedelta
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

THRESHOLD = 0.72
MIN_TITLE = 25
MAX_GAP = timedelta(days=10)
TEXT_KINDS = {"article": "news", "announcement": "news", "policy_candidate": "news", "filing": "news",
              "research": "research", "research_reference": "research"}
SECOND_LEVEL = {"co", "com", "org", "net", "gov", "edu", "ac", "or", "ne", "go", "gob", "nhs"}
TRACKING = re.compile(r"^(utm_|mc_|fbclid|gclid|ocid|cmpid|ref|src|source|output|amp)", re.I)


def canonical_url(url):
    parts = urlsplit(url or "")
    host = (parts.hostname or "").lower()
    for prefix in ("www.", "m.", "amp.", "mobile."):
        if host.startswith(prefix):
            host = host[len(prefix):]
    path = re.sub(r"/(amp|amp\.html)$", "", parts.path.rstrip("/")).rstrip("/") or "/"
    query = urlencode(sorted((k, v) for k, v in parse_qsl(parts.query) if not TRACKING.match(k)))
    return urlunsplit(("https", host, path, query, ""))


def registrable_domain(url):
    host = (urlsplit(url or "").hostname or "").lower()
    labels = host.split(".")
    if len(labels) >= 3 and labels[-2] in SECOND_LEVEL and len(labels[-1]) == 2:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def normalized_title(title):
    text = unicodedata.normalize("NFKC", title or "").casefold()
    # Drop a trailing " - Outlet" / " | Outlet" suffix that search engines and feeds append.
    text = re.sub(r"\s+[-|–—]\s+[^-|–—]{2,40}$", "", text)
    return " ".join(re.sub(r"[^\w]+", " ", text).split())


def trigrams(text):
    padded = f" {text} "
    return {padded[i:i + 3] for i in range(len(padded) - 2)}


MONTHS = re.compile(r"\b(jan(uary)?|feb(ruary)?|mar(ch)?|apr(il)?|may|june?|july?|aug(ust)?|sep(tember)?|oct(ober)?|"
                    r"nov(ember)?|dec(ember)?|tháng \d+|q[1-4])\b")


def markers(title):
    """Numbers and month names: two releases of a series ("July 2026" / "June 2026") are different stories."""
    return frozenset(re.findall(r"\d+", title)) | frozenset(m.group(0) for m in MONTHS.finditer(title))


def jaccard(a, b):
    return len(a & b) / len(a | b) if a and b else 0.0


def _date(value):
    try:
        return datetime.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def origin(record):
    doi = (record.get("doi") or "").lower()
    return f"doi:{doi}" if doi else registrable_domain(record.get("url"))


def cluster(records):
    """Return {url: story fields}. `records` are export records (url, title, kind, published_at, doi ...)."""
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    by_key = {}
    texts = []
    for record in records:
        url = record["url"]
        find(url)
        keys = [("url", canonical_url(url))]
        if record.get("doi"):
            keys.append(("doi", record["doi"].lower()))
        for key in keys:
            if key in by_key:
                union(url, by_key[key])
            else:
                by_key[key] = url
        family = TEXT_KINDS.get(record.get("kind"))
        title = normalized_title(record.get("title"))
        if family and len(title) >= MIN_TITLE and record.get("title_status") != "generic_link_text":
            texts.append((url, family, trigrams(title), len(title), _date(record.get("published_at")), markers(title)))
    # All pairs within a family, pruned by length ratio; fine for the few thousand records of a weekly window.
    texts.sort(key=lambda item: (item[1], item[3]))
    for i, (url, family, grams, length, day, marks) in enumerate(texts):
        for other_url, other_family, other_grams, other_length, other_day, other_marks in texts[i + 1:]:
            if other_family != family or other_length > length / THRESHOLD:
                break
            if (day and other_day and abs(day - other_day) > MAX_GAP) or marks != other_marks:
                continue
            if jaccard(grams, other_grams) >= THRESHOLD:
                union(url, other_url)
    members = {}
    for record in records:
        members.setdefault(find(record["url"]), []).append(record)
    out = {}
    for root, group in members.items():
        origins = sorted({origin(r) for r in group})
        sources = sorted({s for r in group for s in r.get("source_ids") or []})
        fields = dict(story_id=hashlib.sha1(root.encode()).hexdigest()[:12], story_size=len(group),
                      story_origins=len(origins), story_source_ids=len(sources))
        for record in group:
            out[record["url"]] = fields
    return out
