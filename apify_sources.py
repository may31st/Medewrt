"""Apify actors for platforms without a usable public API (owner decision 19/11/2026, docs/Apify Setup.md).

    apify_facebook  apify/facebook-search-scraper, searchType "posts": public posts that match the query terms
    apify_xhs       socialdatax/socialdatax-xhs-data-api, operation "search_notes": Xiaohongshu notes of the last week

Every run carries maxTotalChargeUsd, so one route can never spend more than its cap. Runs are started, polled and then
read (not run-sync): run-sync waits at most a few minutes, a client timeout made the collector retry and pay twice, and a
run stopped by its own timeout still has its partial dataset, which is kept. Before a run, the account's spend this month is read from /v2/users/me/limits; at or above
BC53_APIFY_MONTHLY_CEILING (default 4.50 USD on the 5 USD free plan) every Apify route stops with an error, so the
weekly run never overdraws the plan. Author names and avatars are not kept.
"""
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode, urlsplit, urlunsplit

API = "https://api.apify.com/v2"
FACEBOOK_SEARCH = "apify~facebook-search-scraper"
XHS_SEARCH = "socialdatax~socialdatax-xhs-data-api"
DEFAULT_CEILING = 4.50


def headers(token):
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def monthly_usage(token, fetch):
    data = json.loads(fetch(API + "/users/me/limits", headers=headers(token), timeout=30))["data"]
    return float(data["current"]["monthlyUsageUsd"]), float(data["limits"]["maxMonthlyUsageUsd"])


def check_budget(token, fetch, env=None):
    env = os.environ if env is None else env
    used, plan = monthly_usage(token, fetch)
    ceiling = min(float(env.get("BC53_APIFY_MONTHLY_CEILING") or DEFAULT_CEILING), plan)
    if used >= ceiling:
        raise ValueError(f"Apify budget reached: {used:.2f} of {ceiling:.2f} USD this month")
    return used, ceiling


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


def facebook_rows(items, cutoff, timestamp):
    rows = {}
    for item in items:
        url = _clean_url(item.get("url"))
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
    check_budget(token, fetch, env)
    terms = list(dict.fromkeys(terms))  # the actor rejects duplicates ("postpartum care" is both en and tl)
    # resultsLimit is for the whole run, not per term (19/11/2026: 27 terms with 1 gave 1 post)
    payload = {"categories": terms, "searchType": "posts", "resultsLimit": int(source.get("per_term", 1)) * len(terms)}
    items = run_actor(FACEBOOK_SEARCH, payload, token, fetch, float(source.get("max_charge_usd", 0.35)))
    return facebook_rows(items, cutoff, timestamp)[:limit]


def apify_xhs(source, terms, token, cutoff, limit, fetch, timestamp, env=None):
    check_budget(token, fetch, env)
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
    check_budget(token, fetch, env)
    hashtags = list(dict.fromkeys(tag.lstrip("#").replace(" ", "") for tag in hashtags))
    payload = {"hashtags": hashtags, "keywordSearch": False, "resultsType": "posts",
               "resultsLimit": int(source.get("per_term", 2))}
    items = run_actor(INSTAGRAM_HASHTAG, payload, token, fetch, float(source.get("max_charge_usd", 0.18)))
    return instagram_rows(items, cutoff, timestamp)[:limit]


def apify_threads(source, terms, token, cutoff, limit, fetch, timestamp, env=None):
    check_budget(token, fetch, env)
    payload = {"mode": "search", "searchQueries": list(dict.fromkeys(terms)), "searchSort": "recent",
               "maxPosts": int(source.get("per_term", 2)), "postedAfter": cutoff.date().isoformat(),
               "includeProfile": False}
    items = run_actor(THREADS_SEARCH, payload, token, fetch, float(source.get("max_charge_usd", 0.32)), timeout=1200)
    return threads_rows(items, cutoff, timestamp)[:limit]


# ---------- Naver (Korea), 19/11/2026: no Naver API key, so Apify account 2 reads Blog, Cafe and Place reviews ----------
NAVER_BLOG_CAFE = "huggable_quote~naver-blog-cafe-scraper"
NAVER_PLACE_REVIEWS = "huggable_quote~naver-place-reviews-scraper"
KST = timezone(timedelta(hours=9))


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
    check_budget(token, fetch, env)
    payload = {"searchKeywords": list(dict.fromkeys(terms)), "searchType": source.get("section", "both"),
               "maxResults": int(source.get("per_term", 8)), "sortBy": "date", "dateFrom": cutoff.date().isoformat(),
               **({"dateTo": source["date_to"]} if source.get("date_to") else {}),  # one-off backfills of a past week
               "scrapeContent": True, "scrapeComments": False, "skipMembersOnlyPosts": True}
    items = run_actor(NAVER_BLOG_CAFE, payload, token, fetch, float(source.get("max_charge_usd", 0.15)))
    return naver_rows(items, cutoff, timestamp)[:limit]


def apify_naver_place(source, terms, token, cutoff, limit, fetch, timestamp, env=None):
    check_budget(token, fetch, env)
    lookback = max(1, (datetime.now(timezone.utc) - cutoff).days)
    payload = {"searchKeywords": list(dict.fromkeys(terms)), "maxPlacesPerKeyword": int(source.get("places_per_term", 5)),
               "maxReviews": int(source.get("per_place", 5)), "maxReviewPages": 1, "reviewSort": "NEWEST",
               "includeVisitorReviews": True, "includeBlogReviews": False, "includeReviewStats": True,
               # The actor remembers what it already delivered: later runs pay only for new reviews.
               "onlyNewReviews": True, "reviewHistoryName": source.get("history_name", "bc53"),
               "newReviewLookbackDays": lookback}
    items = run_actor(NAVER_PLACE_REVIEWS, payload, token, fetch, float(source.get("max_charge_usd", 0.12)))
    return naver_place_rows(items, cutoff, timestamp)[:limit]
