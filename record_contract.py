"""Record contract: every collected row is checked and given the same core fields before it is stored.

Collectors return plain dicts and used to leave `date_basis` and `text_scope` empty for most modes, so a reader
could not tell a feed date from a platform timestamp, or an abstract from a full post. `conform()` runs before
`save()` and again at export (old records get the same defaults without being collected again). It is
idempotent: a row that already conforms comes back unchanged.
"""
import re
from datetime import datetime
from urllib.parse import urlsplit

KINDS = {"article", "research", "research_reference", "post", "comment", "baseline", "announcement",
         "policy_candidate", "filing", "community_candidate", "search_candidate"}
TEXT_SCOPES = {"full", "abstract", "article", "page_snapshot", "search_snippet", "feed_summary", "unspecified", "none"}
RESEARCH = {"crossref", "europe_pmc", "openalex", "jstage", "pubmed", "ndl_search", "clinicaltrials", "medrxiv"}
SOCIAL = {"bluesky_search", "mastodon_tag", "tikhub_tiktok", "apify_tiktok", "apify_facebook", "apify_xhs", "apify_instagram", "apify_threads", "apify_naver", "apify_naver_place", "omkar_tiktok_comments", "youtube_ytdlp",
          "youtube_search", "youtube_feed", "bilibili_search", "dtk_bilibili", "reddit_arctic", "x_recent",
          "threads_search", "naver_cafe"}
# What the published_at value of each mode actually is.
DATE_BASIS = {"rss": "feed_item", "bing_news": "search_result", "gdelt_doc": "search_result", "brave_web": "search_result",
              "naver_news": "search_result", "newsletter_imap": "newsletter_received", "manual": "source_record",
              "govuk_search": "source_record", "web": "listing",
              "openfda_510k": "regulatory_decision", "federal_register": "official_publication"}
# Link text that is a button, not a headline ("Read more" became the title of 25 Medela records).
GENERIC_TITLE = re.compile(
    r"^\W*(read|learn|see|view|find out|discover) more|^\W*(continue|keep) reading|^\W*(more )?details?\W*$|^\W*more\W*$|"
    r"^\W*(mehr( lesen| erfahren)?|weiterlesen)\W*$|^\W*(lire la suite|lire plus|en savoir plus)\W*$|"
    r"^\W*(leggi (tutto|di più|di piu)|scopri di più)\W*$|^\W*(lees meer|meer lezen)\W*$|^\W*(läs mer|les mer|læs mere)\W*$|"
    r"^\W*(xem thêm|đọc tiếp|chi tiết)\W*$|^\W*(더보기|자세히)\W*$|^\W*(続きを読む|もっと見る)\W*$|^\W*(阅读更多|查看更多|閱讀更多)\W*$|"
    r"^\W*(подробнее|читать далее)\W*$|^\W*(baca selengkapnya|selengkapnya)\W*$|^\W*(leer más|ver más|saiba mais|leia mais)\W*$",
    re.I)


def generic_title(title):
    return bool(GENERIC_TITLE.search(" ".join((title or "").split())))


def _valid_date(value):
    try:
        datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return True
    except ValueError:
        return False


def conform(row, mode):
    """Return (row, issues). row is None when the record cannot be stored (no usable URL)."""
    url = row.get("url") or ""
    parts = urlsplit(url)
    if parts.scheme not in {"http", "https"} or not parts.netloc:
        return None, ["invalid_url"]
    row = dict(row)
    issues = []
    title = " ".join(str(row.get("title") or "").split())
    if not title:
        issues.append("missing_title")
    elif generic_title(title):
        row["title_status"] = "generic_link_text"
        issues.append("generic_title")
    if row.get("kind") not in KINDS:
        issues.append("unknown_kind")
    if row.get("published_at"):
        if not _valid_date(row["published_at"]):
            issues.append("unparsed_date")
        if not row.get("date_basis"):
            row["date_basis"] = ("publication_record" if mode in RESEARCH else
                                 "platform_timestamp" if mode in SOCIAL else DATE_BASIS.get(mode, "collector_reported"))
    elif not row.get("date_basis"):
        row["date_basis"] = "unknown"
    if row.get("evidence_excerpt"):
        if not row.get("text_scope"):
            row["text_scope"] = ("abstract" if mode in RESEARCH else "full" if mode in SOCIAL else
                                 "feed_summary" if mode == "rss" else "unspecified")
    elif not row.get("text_scope"):
        row["text_scope"] = "none"
    if row["text_scope"] not in TEXT_SCOPES:
        issues.append("unknown_text_scope")
    return row, issues


def conform_all(rows, mode):
    """Conform a batch; returns (kept rows, {issue: count})."""
    kept, counts = [], {}
    for row in rows:
        fixed, issues = conform(row, mode)
        for issue in issues:
            counts[issue] = counts.get(issue, 0) + 1
        if fixed is not None:
            kept.append(fixed)
    return kept, counts
