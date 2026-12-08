"""Apify actors for platforms without a usable public API (owner decision 19/11/2026, docs/Apify Setup.md).

    apify_facebook  apify/facebook-search-scraper, searchType "posts": public posts that match the query terms
    apify_xhs       socialdatax/socialdatax-xhs-data-api, operation "search_notes": Xiaohongshu notes of the last week

Every run carries maxTotalChargeUsd, so one route can never spend more than its cap. Runs are started, polled and then
read (not run-sync): run-sync waits at most a few minutes, a client timeout made the collector retry and pay twice, and a
run stopped by its own timeout still has its partial dataset, which is kept. Before a run, the account's spend this month is read from /v2/users/me/limits; at or above
BC53_APIFY_MONTHLY_CEILING (default 4.50 USD on the 5 USD free plan) every Apify route stops with an error, so the
weekly run never overdraws the plan. Author names and avatars are not kept.
"""
import hashlib
import json
import os
import re
import sqlite3
import time
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

API = "https://api.apify.com/v2"
FACEBOOK_SEARCH = "apify~facebook-search-scraper"
XHS_SEARCH = "socialdatax~socialdatax-xhs-data-api"
DEFAULT_CEILING = 4.50
WATCH_TOKEN_ENV = "BC53_APIFY_TOKEN_3"
ACCOUNT_LOCKS = Path(__file__).resolve().parents[1] / "data" / "apify-locks"


@contextmanager
def account_slot(token):
    """Hold through the budget check and the actor run on the shared account."""
    key = hashlib.sha256(token.encode()).hexdigest()
    ACCOUNT_LOCKS.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(ACCOUNT_LOCKS / f"{key}.sqlite3", timeout=1800)) as db:
        try:
            db.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            raise ApifyBudget("Không lấy được khóa ngân sách của tài khoản Apify dùng chung.") from exc
        with db:
            yield


def route_slot(token, env):
    watch_key = env.get("BC53_WATCH_APIFY_TOKEN_ENV") or WATCH_TOKEN_ENV
    return account_slot(token) if token == env.get(watch_key) else nullcontext()


def headers(token):
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def monthly_usage(token, fetch):
    """(used USD, plan USD, end of the usage cycle or None)."""
    data = json.loads(fetch(API + "/users/me/limits", headers=headers(token), timeout=30))["data"]
    end = (data.get("monthlyUsageCycle") or {}).get("endAt")
    end = datetime.fromisoformat(end.replace("Z", "+00:00")) if end else None
    return float(data["current"]["monthlyUsageUsd"]), float(data["limits"]["maxMonthlyUsageUsd"]), end


class ApifyBudget(ValueError):
    """The account's monthly ceiling (or the share kept for Monday runs) stops this route. The collector logs it as
    "skipped", not as an error, so route health does not rest a working route because money ran out."""


# Typical cost of one run per mode, measured on 25/11 and 30/11/2026 (Apify usageTotalUsd). A route's own "est_usd"
# wins. Used only to keep money for the remaining Monday runs of the cycle when a mid-week run asks (01/12/2026).
EST_USD = {"apify_naver": 0.08, "apify_instagram": 0.13, "apify_facebook": 0.16, "apify_tiktok": 0.11,
           "apify_threads": 0.10, "apify_xhs": 0.0001, "apify_naver_place": 0.01, "apify_x": 0.06}
RESERVE_MARGIN = 1.2  # estimates are from two runs; leave a fifth more for Mondays
VN = timezone(timedelta(hours=7))


def mondays_left(now, cycle_end):
    """Monday runs (Vietnam dates) after today and up to the end of the usage cycle."""
    if cycle_end is None:
        return 1
    day, last = now.astimezone(VN).date() + timedelta(days=1), cycle_end.astimezone(VN).date()
    return sum(1 for i in range((last - day).days + 1) if (day + timedelta(days=i)).weekday() == 0)


def check_budget(token, fetch, env=None, source=None, now=None):
    """Raise ApifyBudget at or above the ceiling. A mid-week route (source["monday_reserve_usd"] set by the collector)
    runs only if its own cap still leaves the estimated cost of every remaining Monday run of this account."""
    env = os.environ if env is None else env
    used, plan, cycle_end = monthly_usage(token, fetch)
    ceiling = min(float(env.get("BC53_APIFY_MONTHLY_CEILING") or DEFAULT_CEILING), plan)
    if used >= ceiling:
        raise ApifyBudget(f"Apify budget reached: {used:.2f} of {ceiling:.2f} USD this month")
    weekly = float((source or {}).get("monday_reserve_usd") or 0)
    if weekly:
        mondays = mondays_left(now or datetime.now(timezone.utc), cycle_end)
        reserve = weekly * RESERVE_MARGIN * mondays
        own = float(source.get("max_charge_usd") or EST_USD.get(source.get("mode"), 0.2))
        if used + reserve + own > ceiling:
            raise ApifyBudget(f"Apify mid-week run skipped: {used:.2f} used + {reserve:.2f} kept for {mondays} Monday "
                              f"run(s) + {own:.2f} cap > {ceiling:.2f} USD")
    return used, ceiling


def monday_reserves(registry):
    """{token_env: estimated USD of one Monday run of all enabled Apify routes on that account}."""
    out = {}
    for source in registry.values():
        mode = str(source.get("mode") or "")
        if mode.startswith("apify_") and source.get("access") != "restricted":
            account = source.get("token_env", "BC53_APIFY_TOKEN")
            out[account] = out.get(account, 0.0) + float(source.get("est_usd") or EST_USD.get(mode, 0.2))
    return out


FINISHED_WITH_DATA = {"SUCCEEDED", "TIMED-OUT", "ABORTED"}


def run_actor(actor, payload, token, fetch, cap_usd, timeout=600, poll=10, fields=None):
    """Start the actor, wait for it, return its dataset items. Errors are ValueError (never retried by the
    collector), so a slow run is not started and paid for twice."""
    query = urlencode({"timeout": timeout, "maxTotalChargeUsd": f"{cap_usd:.2f}", "restartOnError": "false"})
    run = json.loads(fetch(f"{API}/acts/{actor}/runs?{query}", data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                           headers=headers(token), timeout=60))["data"]
    deadline = time.monotonic() + timeout + 120
    while run.get("status") in {"READY", "RUNNING"} and time.monotonic() < deadline:
        time.sleep(poll)
        run = json.loads(fetch(f"{API}/actor-runs/{run['id']}", headers=headers(token), timeout=30))["data"]
    status = run.get("status")
    if status not in FINISHED_WITH_DATA:
        raise ValueError(f"Apify run {run.get('id')} ended {status}")
    params = {"clean": "true", "format": "json", **({"fields": fields} if fields else {})}
    items = json.loads(fetch(f"{API}/datasets/{run['defaultDatasetId']}/items?{urlencode(params)}",
                             headers=headers(token), timeout=120))
    if not isinstance(items, list):
        raise ValueError("unexpected Apify dataset response")
    return items


def _clean_url(url):
    parts = urlsplit(url or "")
    return urlunsplit(parts._replace(query="", fragment="")) if parts.scheme == "https" else None


def _iso(seconds):
    try:
        return datetime.fromtimestamp(int(seconds), timezone.utc).isoformat()
    except (TypeError, ValueError, OSError):
        return None


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


FACEBOOK_ID_PAGES = {"/permalink.php", "/story.php"}


def facebook_url(raw):
    """Canonical post URL. permalink.php / story.php carry the post in story_fbid and id: dropping the query
    (01/12/2026) had merged 8 different posts into one record, each new one overwriting the last."""
    url = _clean_url(raw)
    parts = urlsplit(raw or "")
    if url and parts.path in FACEBOOK_ID_PAGES:
        keep = [(k, v) for k, v in parse_qsl(parts.query) if k in {"story_fbid", "id"}]
        if not any(k == "story_fbid" for k, _ in keep):
            return None
        url = urlunsplit(urlsplit(url)._replace(query=urlencode(sorted(keep))))
    return url


def facebook_rows(items, cutoff, timestamp):
    rows = {}
    for item in items:
        url = facebook_url(item.get("url"))
        if not url or not re.match(r"https://(www\.|m\.)?facebook\.com/", url):
            continue
        published = timestamp(item.get("time"), cutoff) or timestamp(_iso(item.get("timestamp")), cutoff)
        text = (item.get("text") or "").strip()
        if not published or not text:
            continue
        rows[url] = dict(url=url, title="Facebook public post", kind="post", native_id=str(item.get("postId") or ""),
                         published_at=published, evidence_excerpt=text, like_count=_int(item.get("likes")),
                         share_count=_int(item.get("shares")), sponsored=bool(item.get("paidPartnership")))
    return list(rows.values())


def xhs_rows(items, cutoff, timestamp):
    rows = {}
    for item in items:
        note_id = str(item.get("note_id") or "")
        if not re.fullmatch(r"[0-9a-f]{24}", note_id):
            continue
        published = timestamp(_iso(item.get("publish_time")), cutoff)
        title, summary = (item.get("title") or "").strip(), (item.get("summary") or "").strip()
        if not published or not (title or summary):
            continue
        rows[note_id] = dict(url=f"https://www.xiaohongshu.com/explore/{note_id}", title=title or "Xiaohongshu note",
                             kind="post", native_id=note_id, published_at=published, language="zh",
                             evidence_excerpt="\n".join(x for x in (title, summary) if x),
                             like_count=_int(item.get("like_count")), comment_count=_int(item.get("comment_count")),
                             share_count=_int(item.get("share_count")),
                             sponsored=bool(item.get("is_ad") or item.get("is_cooperation_note")))
    return list(rows.values())


def apify_facebook(source, terms, token, cutoff, limit, fetch, timestamp, env=None):
    check_budget(token, fetch, env, source)
    terms = list(dict.fromkeys(terms))  # the actor rejects duplicates ("postpartum care" is both en and tl)
    # resultsLimit is for the whole run, not per term (19/11/2026: 27 terms with 1 gave 1 post)
    payload = {"categories": terms, "searchType": "posts", "resultsLimit": int(source.get("per_term", 1)) * len(terms)}
    items = run_actor(FACEBOOK_SEARCH, payload, token, fetch, float(source.get("max_charge_usd", 0.35)))
    return facebook_rows(items, cutoff, timestamp)[:limit]


def apify_xhs(source, terms, token, cutoff, limit, fetch, timestamp, env=None):
    check_budget(token, fetch, env, source)
    terms = list(dict.fromkeys(terms))
    rows, per_term = [], int(source.get("per_term", 10))
    cap = float(source.get("max_charge_usd", 0.12)) / max(1, len(terms))
    for term in terms:
        payload = {"operation": "search_notes", "keyword": term, "page_token": "", "sort_type": "time_descending",
                   "note_type": "all", "max_items": per_term, "auto_paginate": True,
                   # the actor only knows day / week / half_year: wider look-backs ask for half a year, newest first
                   "publish_time_range": "week" if (datetime.now(timezone.utc) - cutoff).days <= 7 else "half_year"}
        rows += xhs_rows(run_actor(XHS_SEARCH, payload, token, fetch, max(cap, 0.02)), cutoff, timestamp)
    return list({row["url"]: row for row in rows}.values())[:limit]


INSTAGRAM_HASHTAG = "apify~instagram-hashtag-scraper"
THREADS_SEARCH = "automation-lab~threads-scraper"


def instagram_rows(items, cutoff, timestamp):
    """Hashtag pages list recent posts (19/11/2026: keyword search returned months-old top posts instead)."""
    rows = {}
    for item in items:
        code = item.get("shortCode") or ""
        if not re.fullmatch(r"[A-Za-z0-9_-]{5,40}", code):
            continue
        published = timestamp(item.get("timestamp"), cutoff)
        caption = (item.get("caption") or "").strip()
        if not published or not caption:
            continue
        likes = _int(item.get("likesCount"))
        url = f"https://www.instagram.com/p/{code}/"
        rows[url] = dict(url=url, title="Instagram public post", kind="post", native_id=str(item.get("id") or code),
                         published_at=published, evidence_excerpt=caption,
                         like_count=likes if likes is not None and likes >= 0 else None,
                         comment_count=_int(item.get("commentsCount")), sponsored=bool(item.get("paidPartnership")))
    return list(rows.values())


def threads_rows(items, cutoff, timestamp):
    rows = {}
    for item in items:
        url = _clean_url(item.get("url"))
        if not url or not re.fullmatch(r"https://(www\.)?threads\.(com|net)/(t|@[A-Za-z0-9._]+/post)/[A-Za-z0-9_-]+/?", url):
            continue
        published = timestamp(_iso(item.get("timestamp")), cutoff)
        text = (item.get("text") or "").strip()
        if not published or not text or item.get("isRepost"):
            continue
        rows[url] = dict(url=url, title="Threads public post", kind="comment" if item.get("isReply") else "post",
                         native_id=str(item.get("postId") or item.get("code") or ""), published_at=published,
                         language=item.get("language"), evidence_excerpt=text, like_count=_int(item.get("likeCount")),
                         comment_count=_int(item.get("replyCount")), share_count=_int(item.get("repostCount")),
                         sponsored=bool(item.get("isPaidPartnership")))
    return list(rows.values())


def apify_instagram(source, hashtags, token, cutoff, limit, fetch, timestamp, env=None):
    check_budget(token, fetch, env, source)
    hashtags = list(dict.fromkeys(tag.lstrip("#").replace(" ", "") for tag in hashtags))
    payload = {"hashtags": hashtags, "keywordSearch": False, "resultsType": "posts",
               "resultsLimit": int(source.get("per_term", 2))}
    items = run_actor(INSTAGRAM_HASHTAG, payload, token, fetch, float(source.get("max_charge_usd", 0.18)))
    return instagram_rows(items, cutoff, timestamp)[:limit]


def apify_threads(source, terms, token, cutoff, limit, fetch, timestamp, env=None):
    check_budget(token, fetch, env, source)
    payload = {"mode": "search", "searchQueries": list(dict.fromkeys(terms)), "searchSort": "recent",
               "maxPosts": int(source.get("per_term", 2)), "postedAfter": cutoff.date().isoformat(),
               "includeProfile": False}
    items = run_actor(THREADS_SEARCH, payload, token, fetch, float(source.get("max_charge_usd", 0.32)), timeout=1200)
    return threads_rows(items, cutoff, timestamp)[:limit]


# ---------- X (Twitter), 08/12/2026: Scweet lost both X accounts (403 from 25/11); Apify actor, pay per tweet ----------
# kaitoeasyapi tweet scraper: 0.14 USD per 1,000 tweets on the free plan, no start or compute fee (pricing 25/11/2026).
# Each search term returns at least 20 tweets ("maxItems" is a floor, not a cap).
X_SEARCH = "kaitoeasyapi~twitter-x-data-tweet-scraper-pay-per-result-cheapest"
X_FIELDS = "type,id,url,text,createdAt,lang,isReply,isRetweet,isQuote,inReplyToId,retweetCount,replyCount,likeCount,quoteCount,viewCount"


def x_date(value):
    """X API style "Tue Dec 08 07:12:33 +0000 2026" -> ISO 8601; ISO input passes through."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.strptime(value.strip(), "%a %b %d %H:%M:%S %z %Y").isoformat()
    except ValueError:
        return value


def x_rows(items, cutoff, timestamp):
    rows = {}
    for item in items:
        post_id = str(item.get("id") or "")
        if not post_id.isdigit() or item.get("isRetweet") or (item.get("type") not in (None, "tweet")):
            continue
        published = timestamp(x_date(item.get("createdAt")), cutoff)
        text = (item.get("text") or "").strip()
        if not published or not text:
            continue
        # Author handles are not kept: the status URL works without them (same rule as the Scweet route).
        url = f"https://x.com/i/web/status/{post_id}"
        parent = str(item.get("inReplyToId") or "") if item.get("isReply") else ""
        rows[url] = dict(url=url, title="X public post", kind="comment" if item.get("isReply") else "post",
                         native_id=post_id, parent_native_id=parent if parent.isdigit() else None,
                         published_at=published, language=item.get("lang") if item.get("lang") not in (None, "", "und", "zxx") else None,
                         evidence_excerpt=text, like_count=_int(item.get("likeCount")),
                         comment_count=_int(item.get("replyCount")), share_count=_int(item.get("retweetCount")))
    return list(rows.values())


def apify_x(source, terms, token, cutoff, limit, fetch, timestamp, env=None):
    check_budget(token, fetch, env, source)
    window = f" since:{cutoff.date().isoformat()}" + (f" until:{source['date_to']}" if source.get("date_to") else "")
    # 08/12/2026: "産後ケア" alone fills 20 latest tweets in two hours; a like floor spreads the take over the window.
    if int(source.get("min_faves") or 0) > 0:
        window = f" min_faves:{int(source['min_faves'])}" + window
    payload = {"searchTerms": [f"({term}) -filter:retweets{window}" for term in dict.fromkeys(terms)],
               "maxItems": max(20, int(source.get("per_term", 50))), "queryType": "Latest"}
    items = run_actor(X_SEARCH, payload, token, fetch, float(source.get("max_charge_usd", 0.10)), fields=X_FIELDS)
    return x_rows(items, cutoff, timestamp)[:limit]


# ---------- Naver (Korea), 19/11/2026: no Naver API key, so Apify account 2 reads Blog, Cafe and Place reviews ----------
NAVER_BLOG_CAFE = "huggable_quote~naver-blog-cafe-scraper"
NAVER_PLACE_REVIEWS = "huggable_quote~naver-place-reviews-scraper"
KST = timezone(timedelta(hours=9))
NAVER_FIELDS = ("url,title,content,description,date,likeCount,commentCount,sponsored,affiliate,disclosureText,"
                "selfPaidClaim,type")


def naver_date(value):
    """'2026. 11. 20. 0:27' (blog, Korea time) or ISO (cafe) -> ISO with zone."""
    text = str(value or "").strip()
    match = re.fullmatch(r"(\d{4})\. ?(\d{1,2})\. ?(\d{1,2})\.(?: ?(\d{1,2}):(\d{2}))?", text)
    if match:
        year, month, day, hour, minute = (int(x) if x else 0 for x in match.groups())
        return datetime(year, month, day, hour, minute, tzinfo=KST).isoformat()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):  # Place review dates have no time or zone: Korea midnight
        return datetime.fromisoformat(text).replace(tzinfo=KST).isoformat()
    return text or None


def naver_rows(items, cutoff, timestamp):
    rows = {}
    for item in items:
        url = _clean_url(item.get("url"))
        if not url or not re.match(r"https://(m\.)?(blog|cafe)\.naver\.com/", url):
            continue
        published = timestamp(naver_date(item.get("date")), cutoff)
        title, content = (item.get("title") or "").strip(), (item.get("content") or item.get("description") or "").strip()
        if not published or not (title or content):
            continue
        rows[url] = dict(url=url, title=title or "Naver post", kind="post", published_at=published, language="ko",
                         evidence_excerpt="\n".join(x for x in (title, content[:4000]) if x),
                         like_count=_int(item.get("likeCount")), comment_count=_int(item.get("commentCount")),
                         sponsored=bool(item.get("sponsored") or item.get("affiliate") or item.get("disclosureText")),
                         self_paid=bool(item.get("selfPaidClaim")), platform_section=item.get("type"))
    return list(rows.values())


def naver_place_rows(items, cutoff, timestamp):
    """Visitor reviews of places (e.g. 산후조리원): one record per review, the place name in the title."""
    rows = {}
    for item in items:
        place, review_id = str(item.get("placeId") or ""), str(item.get("reviewId") or "")
        text = (item.get("reviewText") or "").strip()
        published = timestamp(naver_date(item.get("reviewDate")), cutoff)
        if not re.fullmatch(r"\d{5,15}", place) or not review_id or not text or not published:
            continue
        url = f"https://pcmap.place.naver.com/place/{place}/review/visitor#{review_id}"
        name = (item.get("placeName") or "").strip()
        rows[url] = dict(url=url, title=f"{name} 방문자 리뷰" if name else "Naver Place review", kind="comment",
                         native_id=review_id, parent_native_id=place, published_at=published, language="ko",
                         evidence_excerpt=(f"{name} · {item.get('placeCategory') or ''} · {item.get('placeAddress') or ''}\n"
                                           f"{text}").strip(),
                         rating=_int(item.get("reviewRating")), place_name=name, place_reviews=_int(item.get("placeTotalReviews")))
    return list(rows.values())


def apify_naver(source, terms, token, cutoff, limit, fetch, timestamp, env=None):
    check_budget(token, fetch, env, source)
    payload = {"searchKeywords": list(dict.fromkeys(terms)), "searchType": source.get("section", "both"),
               "maxResults": int(source.get("per_term", 8)), "sortBy": "date", "dateFrom": cutoff.date().isoformat(),
               **({"dateTo": source["date_to"]} if source.get("date_to") else {}),  # one-off backfills of a past week
               "scrapeContent": True, "scrapeComments": False, "skipMembersOnlyPosts": True}
    # 30/11/2026: the full dataset (page HTML and media lists) passed the collector's 4 MB response limit; only the
    # fields naver_rows reads are downloaded.
    items = run_actor(NAVER_BLOG_CAFE, payload, token, fetch, float(source.get("max_charge_usd", 0.15)), fields=NAVER_FIELDS)
    return naver_rows(items, cutoff, timestamp)[:limit]


def apify_naver_place(source, terms, token, cutoff, limit, fetch, timestamp, env=None):
    check_budget(token, fetch, env, source)
    lookback = max(1, (datetime.now(timezone.utc) - cutoff).days)
    payload = {"searchKeywords": list(dict.fromkeys(terms)), "maxPlacesPerKeyword": int(source.get("places_per_term", 5)),
               "maxReviews": int(source.get("per_place", 5)), "maxReviewPages": 1, "reviewSort": "NEWEST",
               "includeVisitorReviews": True, "includeBlogReviews": False, "includeReviewStats": True,
               # The actor remembers what it already delivered: later runs pay only for new reviews.
               "onlyNewReviews": True, "reviewHistoryName": source.get("history_name", "bc53"),
               "newReviewLookbackDays": lookback}
    items = run_actor(NAVER_PLACE_REVIEWS, payload, token, fetch, float(source.get("max_charge_usd", 0.12)))
    return naver_place_rows(items, cutoff, timestamp)[:limit]
