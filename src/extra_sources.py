"""Localized discovery for BC53. Social adapters retain metadata only."""
import hashlib
import json
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit, urlunsplit
from xml.etree import ElementTree

from apify_sources import (apify_facebook, apify_instagram, apify_naver, apify_naver_place, apify_threads, apify_xhs,
                           check_budget)
from tiktok_sources import apify_search, omkar_comments
from social_free import FREE_MODES, bilibili_search, reddit_arctic, youtube_ytdlp
from tikhub_sources import tikhub_tiktok
from newsletter_imap import collect_newsletter
import url_blocklist


TERMS = {
    "vi": ("ở cữ", "chăm sóc sau sinh"),
    "ja": ("産後ケア 宿泊", "産後ケア"),
    "ko": ("산후조리원", "산후 회복"),
    "en": ("postpartum confinement", "postpartum care"),
    "es": ("cuarentena posparto", "cuidados posparto"),
    "de": ("Wochenbettbetreuung", "Wochenbettpflege"),
    "zh": ("坐月子", "产后护理"),
    "fr": ("repos post-partum", "soins post-partum"),
    # v2 (19/11/2026): every language of the Bing market list, so global platforms are searched in all of them.
    # Terms come from the queries already reviewed for Bing and YouTube in that language.
    "pt": ("puerpério", "cuidados pós-parto"),
    "nl": ("kraamhotel", "kraamzorg"),
    "cs": ("šestinedělí", "poporodní péče"),
    "it": ("puerperio", "assistenza post parto"),
    "ru": ("послеродовой период", "уход после родов"),
    "th": ("อยู่ไฟ", "หลังคลอด"),  # long phrases found nothing on X in 30 days
    "id": ("nifas", "perawatan pasca melahirkan"),
    "ms": ("berpantang", "pusat berpantang"),
    "tl": ("bagong panganak", "postpartum care"),
    "he": ("מלון יולדות", "טיפול לאחר לידה"),
    "sv": ("BB-vård", "eftervård efter förlossning"),
    "hr": ("babinje", "njega nakon poroda"),
    "tr": ("lohusalık", "lohusa bakımı"),
    "ar": ("النفاس", "بعد الولادة"),  # idem
    "da": ("barselsophold", "barsel efter fødsel"),
    "no": ("barseltid", "barselomsorg"),
    "lt": ("pogimdyminis laikotarpis", "priežiūra po gimdymo"),
    "lv": ("pēcdzemdību periods", "aprūpe pēc dzemdībām"),
    "zh-Hant": ("月子中心", "產後護理"),
}
# Instagram searches hashtags (no spaces): one confinement and one care hashtag per language (19/11/2026).
HASHTAGS = {
    "vi": ("ởcữ", "chămsócsausinh"), "ja": ("産後ケア", "産後ママ"), "ko": ("산후조리원", "산후관리"),
    "en": ("confinementcentre", "postpartumcare"), "es": ("cuarentenaposparto", "posparto"),
    "de": ("wochenbett", "wochenbettzeit"), "zh": ("坐月子", "月子中心"), "fr": ("suitesdecouches", "postpartum"),
    "pt": ("puerperio", "posparto"), "nl": ("kraamzorg", "kraamtijd"), "cs": ("šestinedělí", "poporodnipece"),
    "it": ("puerperio", "postparto"), "ru": ("послеродовойпериод", "послеродовоевосстановление"),
    "th": ("อยู่ไฟ", "หลังคลอด"), "id": ("nifas", "pascamelahirkan"), "ms": ("berpantang", "pantang"),
    "tl": ("bagongpanganak", "postpartumph"), "he": ("יולדות", "אחרילידה"), "sv": ("efterförlossningen", "bbvård"),
    "hr": ("babinje", "nakonporoda"), "tr": ("lohusa", "lohusalık"), "ar": ("النفاس", "بعد_الولادة"),
    "da": ("barsel", "efterfødsel"), "no": ("barseltid", "etterfødsel"), "lt": ("pogimdymo", "pogimdyminis"),
    "lv": ("pēcdzemdību", "pecdzemdibu"), "zh-Hant": ("坐月子", "產後護理"),
}
# Platform language codes where they differ from the keys above.
PLATFORM_LANG = {"zh-Hant": "zh"}
MODES = {"bluesky_search", "ndl_search", "naver_news", "naver_cafe", "brave_web", "x_recent", "youtube_search", "youtube_feed", "threads_search", "dtk_bilibili",
         "omkar_tiktok_comments", "apify_tiktok", "apify_facebook", "apify_xhs", "apify_instagram", "apify_threads", "apify_naver", "apify_naver_place", "tikhub_tiktok", "newsletter_imap"} | FREE_MODES


def localized(scope, language):
    if scope not in {"confinement", "postpartum_care"}:
        raise ValueError("unsupported query scope")
    return TERMS[language][scope == "postpartum_care"]


def timestamp(value, cutoff):
    if not isinstance(value, str):
        return None
    try:
        try:
            date = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            date = parsedate_to_datetime(value)
        if date.tzinfo and cutoff <= date <= datetime.now(timezone.utc) + timedelta(minutes=5):
            return date.astimezone(timezone.utc).isoformat()
    except (TypeError, ValueError, OverflowError):
        pass
    return None


def brave_rows(news, web, cutoff, lang):
    """Brave news and web results -> records; news first, one row per URL, only results dated inside the window."""
    rows, seen = [], set()
    for kind, items in (("article", news), ("search_candidate", web)):
        for item in items or []:
            url = public_url(item.get("url"))
            title = unescape(re.sub("<[^>]+>", "", item.get("title") or "")).strip()
            age = item.get("page_age")
            if isinstance(age, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?", age):
                age += "+00:00"  # Brave gives page_age without a zone
            date = timestamp(age, cutoff)
            if not url or not title or url in seen or not date:
                continue
            seen.add(url)
            parts = [item.get("description") or ""] + list(item.get("extra_snippets") or [])
            excerpt = " ".join(unescape(re.sub("<[^>]+>", "", " ".join(parts))).split())[:3000]
            rows.append(dict(url=url, title=title, kind=kind, published_at=date, language=lang,
                             api_source="brave_search_api", **(dict(evidence_excerpt=excerpt) if excerpt else {})))
    return rows


def public_url(raw):
    if not isinstance(raw, str):
        return None
    parsed = urlsplit(raw)
    if parsed.scheme in {"http", "https"} and parsed.hostname and not parsed.username:
        return urlunsplit(parsed._replace(fragment=""))
    return None


def bluesky_rows(payload, terms, cutoff):
    rows = []
    for entry in payload["posts"]:
        record = entry.get("record", {})
        uri = entry.get("uri", "")
        match = re.fullmatch(r"at://(did:[a-z]+:[a-zA-Z0-9.:%_-]+)/app\.bsky\.feed\.post/([a-zA-Z0-9_-]+)", uri)
        stamp = timestamp(record.get("createdAt"), cutoff)
        text = record.get("text") or ""
        if not match or not stamp or entry.get("labels") or record.get("labels"):
            continue
        if not any(term.casefold() in text.casefold() for term in terms):
            continue
        did, post_id = match.groups()
        parent = ((record.get("reply") or {}).get("parent") or {}).get("uri")
        rows.append(dict(url=f"https://bsky.app/profile/{did}/post/{post_id}",
                         title="Bluesky public post", kind="comment" if parent else "post",
                         native_id=uri, parent_native_id=parent, published_at=stamp,
                         language=next(iter(record.get("langs") or []), None),
                         content_hash=hashlib.sha256(text.encode()).hexdigest(),
                         **({"evidence_excerpt": " ".join(text.split())[:3000], "text_scope": "full"} if text.strip() else {})))
    return rows


def ndl_rows(xml):
    if re.search(r"<!DOCTYPE|<!ENTITY", xml, re.IGNORECASE):
        raise ValueError("unsupported XML declaration")
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise ValueError("invalid NDL XML") from exc
    if root.tag != "rss":
        raise ValueError("unexpected NDL payload")
    rows = []
    for item in root.findall("./channel/item"):
        url, title = public_url(item.findtext("link")), item.findtext("title")
        if not url or not title:
            continue
        date = item.findtext("{http://purl.org/dc/elements/1.1/}date")
        rows.append(dict(url=url, title=title, kind="research_reference",
                         published_at=None, source_date_raw=date, language="ja"))
    return rows


def require_keys(env, *names):
    if any(not env.get(name) for name in names):
        raise ValueError("missing credentials: " + ", ".join(names))
    return [env[name] for name in names]


def youtube_feed_rows(xml, channel_id, keywords, cutoff):
    if re.search(r"<!DOCTYPE|<!ENTITY", xml, re.IGNORECASE):
        raise ValueError("unsupported XML declaration")
    try:
        root = ElementTree.fromstring(xml)
    except ElementTree.ParseError as exc:
        raise ValueError("invalid YouTube Atom") from exc
    ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015",
          "media": "http://search.yahoo.com/mrss/"}
    if root.tag != "{" + ns["a"] + "}feed":
        raise ValueError("unexpected YouTube feed payload")
    rows = []
    for entry in root.findall("a:entry", ns):
        video_id = entry.findtext("yt:videoId", "", ns)
        if (not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id)
                or entry.findtext("yt:channelId", "", ns) != channel_id):
            continue
        title = entry.findtext("a:title", "", ns).strip()
        stamp = timestamp(entry.findtext("a:published", "", ns), cutoff)
        description = " ".join((entry.findtext("media:group/media:description", "", ns) or "").split())
        if stamp and any(term.casefold() in f"{title} {description}".casefold() for term in keywords):
            rows.append(dict(url=f"https://www.youtube.com/watch?v={video_id}", title=title,
                             kind="post", native_id=video_id, published_at=stamp,
                             **({"evidence_excerpt": description[:3000], "text_scope": "full"} if description else {})))
    return rows


X_EXHAUSTED = False  # set for the rest of a collector run when Scweet reports every X account rate-limited
SCWEET_PYTHON = Path(__file__).resolve().parents[1] / ".scweet" / ".venv" / "Scripts" / "python.exe"


def x_scweet(term, lang, cutoff, limit, env, raw=False):
    """X search through Scweet in its own environment (x_scweet.py), with the account cookie BC53_X_AUTH_TOKEN."""
    if not SCWEET_PYTHON.exists():
        raise ValueError("Scweet is not installed: python -m venv .scweet/.venv; .scweet/.venv/Scripts/python -m pip install Scweet")
    args = json.dumps(dict(term=term, lang=lang, since=cutoff.date().isoformat(), limit=limit, raw=raw), ensure_ascii=False)
    global X_EXHAUSTED
    if X_EXHAUSTED:
        # 20/11/2026: once every X account is rate-limited, the other X routes of the run are skipped at once
        # instead of waiting about 2 minutes each for Scweet to give up.
        raise ValueError("X accounts rate-limited earlier in this run; skipped")
    child_env = {**os.environ, **{name: value for name, value in env.items() if name.startswith("BC53_X_AUTH_TOKEN")},
                 "PYTHONIOENCODING": "utf-8"}
    script = Path(__file__).resolve().parent / "x_scweet.py"
    done = subprocess.run([str(SCWEET_PYTHON), "-X", "utf8", "-B", str(script), args], capture_output=True,
                          text=True, encoding="utf-8", timeout=600, env=child_env)
    if done.returncode == 3:
        X_EXHAUSTED = True
        raise ValueError("Scweet: every X account is rate-limited (AccountPoolExhausted)")
    if done.returncode:
        raise ValueError("Scweet failed: " + (done.stderr.strip().splitlines() or ["no output"])[-1][:200])
    lines = [line for line in done.stdout.splitlines() if line.startswith("[")]
    rows = json.loads(lines[-1]) if lines else []
    return [row for row in rows if timestamp(row.get("published_at"), cutoff)][:limit]


def collect_extra(source, days, limit, fetch, env=None):
    env = os.environ if env is None else env
    mode = source["mode"]
    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    if mode == "omkar_tiktok_comments":
        return omkar_comments(source["video_url"], cutoff, limit, timestamp)
    if mode == "newsletter_imap":
        return collect_newsletter(source, cutoff, limit, env)
    if mode == "bilibili_search":
        return bilibili_search(source, cutoff, limit)
    if mode == "youtube_ytdlp":
        return youtube_ytdlp(source, cutoff, limit)
    if mode == "reddit_arctic":
        return reddit_arctic(source, cutoff, limit, fetch)
    if mode == "tikhub_tiktok":
        key, = require_keys(env, "BC53_TIKHUB_KEY")
        return tikhub_tiktok(source, key, cutoff, limit, fetch)
    if mode == "apify_tiktok":
        token, = require_keys(env, source.get("token_env", "BC53_APIFY_TOKEN"))  # one Apify account per route
        check_budget(token, fetch, env, source)
        queries = [localized(source["scope"], lang) for lang in source["query_languages"]]
        return apify_search(queries, token, cutoff, limit, fetch, timestamp,
                            per_query=int(source.get("per_term", 1)), cap_usd=float(source.get("max_charge_usd", 0.15)),
                            date_filter="PAST_WEEK" if days <= 9 else "PAST_MONTH" if days <= 31 else "LAST_3_MONTHS")
    if mode in {"apify_facebook", "apify_xhs", "apify_instagram", "apify_threads", "apify_naver", "apify_naver_place"}:
        token, = require_keys(env, source.get("token_env", "BC53_APIFY_TOKEN"))  # one Apify account per route
        if mode == "apify_instagram":
            terms = source.get("queries") or [HASHTAGS[lang][source["scope"] == "postpartum_care"]
                                              for lang in source["query_languages"]]
        else:
            terms = source.get("queries") or [localized(source["scope"], lang) for lang in source["query_languages"]]
        run = {"apify_facebook": apify_facebook, "apify_xhs": apify_xhs, "apify_instagram": apify_instagram,
               "apify_threads": apify_threads, "apify_naver": apify_naver, "apify_naver_place": apify_naver_place}[mode]
        return run(source, terms, token, cutoff, limit, fetch, timestamp, env)
    if mode == "youtube_feed":
        channel_id = source["channel_id"]
        if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", channel_id):
            raise ValueError("invalid YouTube channel ID")
        xml = fetch("https://www.youtube.com/feeds/videos.xml?" + urlencode({"channel_id": channel_id}))
        return youtube_feed_rows(xml, channel_id, source["keywords"], cutoff)[:limit]
    lang = source["query_language"]
    if (mode.startswith("naver_") and lang != "ko") or (mode == "ndl_search" and lang != "ja"):
        raise ValueError("source requires a local-language query")
    term = source.get("query") or localized(source["scope"], lang)
    if mode.startswith("naver_") and not re.search("[가-힣]", term):
        raise ValueError("NAVER query must contain Korean text")

    def request(base, params, headers=None):
        url = base + "?" + urlencode(params)
        return fetch(url, headers=headers) if headers else fetch(url)

    if mode == "dtk_bilibili":
        if lang != "zh":
            raise ValueError("Bilibili uses Chinese search terms")
        key = env.get("BC53_DTK_API_KEY", "").strip()
        if not key:
            key_path = Path(__file__).resolve().parents[1] / ".dtk" / "collector.key"
            if key_path.is_file():
                key = key_path.read_text(encoding="utf-8").strip()
        if not key:
            raise ValueError("missing local DTK collector key")
        base = "http://127.0.0.1:8766/api/v1/bilibili"
        headers = {"X-API-Key": key}

        def dtk_items(endpoint, params):
            raw = request(base + endpoint, {**params, "wait": 10}, headers)
            result = json.loads(raw)
            data = result.get("data")
            if result.get("success") is not True or not isinstance(data, dict) or not isinstance(data.get("items"), list):
                raise ValueError("DTK did not return a completed list")
            return data["items"]

        rows = []
        for item in dtk_items("/search/posts", {"keyword": term, "count": min(limit, 20)}):
            video_id = str(item.get("content_id", ""))
            title = item.get("title") or ""
            stamp = timestamp(item.get("created_at"), cutoff)
            if not re.fullmatch(r"BV[0-9A-Za-z]{10}", video_id) or not stamp:
                continue
            if term not in title or item.get("is_private") or item.get("is_deleted"):
                continue
            rows.append(dict(url=f"https://www.bilibili.com/video/{video_id}", title=title,
                             native_id=video_id, kind="post", published_at=stamp))
        for parent in rows[:1]:
            for item in dtk_items("/video/comments", {"aweme_id": parent["native_id"], "count": 3}):
                comment_id = str(item.get("comment_id", ""))
                stamp = timestamp(item.get("created_at"), cutoff)
                if stamp and re.fullmatch(r"[0-9]+", comment_id):
                    rows.append(dict(url=parent["url"] + "#reply" + comment_id,
                                     title="Bilibili public comment", kind="comment",
                                     native_id=comment_id, parent_native_id=parent["native_id"],
                                     published_at=stamp, like_count=item.get("digg_count")))
        return rows
    if mode == "bluesky_search":
        data = request("https://api.bsky.app/xrpc/app.bsky.feed.searchPosts", {
            "q": term, "sort": "latest", "since": cutoff.isoformat(), "limit": min(limit * 3, 100),
            **({"until": source["window"][1].isoformat()} if source.get("window") else {}),
        })
        return bluesky_rows(json.loads(data), source.get("match_terms", [term]), cutoff)[:limit]
    if mode == "ndl_search":
        return ndl_rows(request("https://ndlsearch.ndl.go.jp/api/opensearch",
                                {"title": term, "dpid": "open", "cnt": min(limit, 20)}))[:limit]
    if mode in {"naver_news", "naver_cafe"}:
        cid, key = require_keys(env, "BC53_NAVER_ID", "BC53_NAVER_KEY")
        resource = "news" if mode == "naver_news" else "cafearticle"
        data = request("https://naverapihub.apigw.ntruss.com/search/v1/" + resource,
                       {"query": term, "display": limit, "sort": "date" if resource == "news" else "sim"},
                       {"X-NCP-APIGW-API-KEY-ID": cid, "X-NCP-APIGW-API-KEY": key})
        rows = []
        for item in json.loads(data)["items"]:
            url = public_url(item.get("originallink")) or public_url(item.get("link"))
            if not url:
                continue
            date = timestamp(item.get("pubDate"), cutoff)
            if resource == "news" and date is None:
                continue
            rows.append(dict(url=url, title=unescape(re.sub("<[^>]+>", "", item.get("title", ""))),
                             kind="article" if resource == "news" else "community_candidate",
                             published_at=date, language="ko"))
        return rows
    if mode == "brave_web":
        # 25/11/2026 (github.com/brave/brave-search-skills): news + web search over the exact date window
        # (freshness=YYYY-MM-DDtoYYYY-MM-DD, so past weeks can be searched again), page_age as the date,
        # description + extra_snippets as the excerpt. Results without a date in the window are dropped.
        (key,) = require_keys(env, "BC53_BRAVE_KEY")
        headers = {"X-Subscription-Token": key, "Accept": "application/json"}
        start, end = source.get("window") or (cutoff, datetime.now(timezone.utc))  # historical run: that week only
        last_day = (end - timedelta(seconds=1)).date() if source.get("window") else end.date()
        window = f"{start.date().isoformat()}to{last_day.isoformat()}"
        brave_lang = {"zh": "zh-hans"}.get(lang, lang)  # Brave rejects "zh" (HTTP 422)
        common = {"q": term, "search_lang": brave_lang, "freshness": window, "extra_snippets": "true"}
        news = request("https://api.search.brave.com/res/v1/news/search", {**common, "count": min(limit, 50)}, headers)
        web = request("https://api.search.brave.com/res/v1/web/search", {**common, "count": min(limit, 20)}, headers)
        return brave_rows(json.loads(news).get("results", []), json.loads(web).get("web", {}).get("results", []),
                          cutoff, lang)
    if mode == "youtube_search":
        (key,) = require_keys(env, "BC53_YOUTUBE_KEY")
        headers = {"X-Goog-Api-Key": key}
        root = "https://www.googleapis.com/youtube/v3/"
        data = request(root + "search", {
            "part": "snippet", "type": "video", "q": term, "relevanceLanguage": PLATFORM_LANG.get(lang, lang),
            "publishedAfter": cutoff.strftime("%Y-%m-%dT%H:%M:%SZ"), "maxResults": min(5, limit),
        }, headers)
        rows = []
        for video in json.loads(data)["items"]:
            video_id = video.get("id", {}).get("videoId", "")
            if not re.fullmatch(r"[A-Za-z0-9_-]{11}", video_id):
                continue
            url = f"https://www.youtube.com/watch?v={video_id}"
            date = timestamp(video.get("snippet", {}).get("publishedAt"), cutoff)
            if date:
                snippet = video.get("snippet", {})
                description = " ".join((snippet.get("description") or "").split())[:2000]
                rows.append(dict(url=url, title=snippet.get("title") or "YouTube public video", kind="post",
                                 native_id=video_id, published_at=date, channel=snippet.get("channelTitle"),
                                 api_source="youtube_data_api_v3",
                                 **(dict(evidence_excerpt=description, text_scope="full") if description else {})))
        rules = url_blocklist.load()
        rows = [row for row in rows if not url_blocklist.blocked(row["url"], rules)]
        if not rows:
            return rows
        parent = rows[0]
        try:
            data = request(root + "commentThreads", {
                "part": "snippet", "videoId": parent["native_id"], "order": "time",
                "maxResults": min(10, limit), "textFormat": "plainText",
            }, headers)
        except HTTPError as exc:
            if exc.code != 403:
                raise
            try:
                reasons = json.loads(exc.read(8192))["error"]["errors"]
            except (TypeError, KeyError, ValueError):
                raise exc
            if not any(error.get("reason") == "commentsDisabled" for error in reasons):
                raise
            return rows
        for item in json.loads(data)["items"]:
            comment = item.get("snippet", {}).get("topLevelComment", {})
            cid = comment.get("id", "")
            date = timestamp(comment.get("snippet", {}).get("publishedAt"), cutoff)
            if date and re.fullmatch(r"[A-Za-z0-9_-]+", cid):
                text = " ".join((comment.get("snippet", {}).get("textOriginal")
                                 or comment.get("snippet", {}).get("textDisplay") or "").split())[:2000]
                rows.append(dict(url=parent["url"] + "&lc=" + cid, title="YouTube public comment",
                                 kind="comment", native_id=cid, parent_native_id=parent["native_id"],
                                 published_at=date, api_source="youtube_data_api_v3",
                                 **(dict(evidence_excerpt=text, text_scope="full") if text else {})))
        return rows
    if mode == "threads_search":
        (token,) = require_keys(env, "BC53_THREADS_TOKEN")
        payload = request("https://graph.threads.net/v1.0/keyword_search", {
            "q": term, "search_type": "LATEST", "fields": "id,permalink,timestamp,is_reply",
            "limit": min(limit, 25),
        }, {"Authorization": f"Bearer {token}"})
        data = json.loads(payload).get("data")
        if not isinstance(data, list):
            raise ValueError("unexpected Threads search response")
        rows = []
        for item in data:
            url = public_url(item.get("permalink"))
            stamp = timestamp(item.get("timestamp"), cutoff)
            post_id = str(item.get("id", ""))
            if not url or not stamp or not re.fullmatch(r"[0-9]+", post_id) or item.get("is_reply"):
                continue
            parsed = urlsplit(url)
            if (parsed.scheme != "https" or parsed.netloc not in
                    {"threads.com", "www.threads.com", "threads.net", "www.threads.net"}
                    or not re.fullmatch(r"/@[A-Za-z0-9._]+/post/[A-Za-z0-9_-]+/?", parsed.path)):
                continue
            canonical = urlunsplit(parsed._replace(query="", path=parsed.path.rstrip("/")))
            rows.append(dict(url=canonical, title="Threads public post", kind="post",
                             native_id=post_id, published_at=stamp))
        return rows[:limit]
    if mode == "x_recent":
        if (env.get("BC53_X_AUTH_TOKEN") or "").strip():
            if source.get("raw_query"):  # 20/11/2026: one OR query over many languages, no language filter
                return x_scweet(term, None, cutoff, limit, env, raw=True)
            return x_scweet(term, PLATFORM_LANG.get(lang, lang), cutoff, limit, env)
        if not (env.get("BC53_X_BEARER_TOKEN") or "").strip():
            raise ValueError("missing BC53_X_AUTH_TOKEN (Scweet) or BC53_X_BEARER_TOKEN (X API)")
        (token,) = require_keys(env, "BC53_X_BEARER_TOKEN")
        data = request("https://api.x.com/2/tweets/search/recent",
                       {"query": f'"{term}" lang:{lang} -is:retweet', "max_results": max(10, min(limit, 100)),
                        "tweet.fields": "created_at,lang,referenced_tweets,possibly_sensitive"},
                       {"Authorization": f"Bearer {token}"})
        rows = []
        for item in json.loads(data).get("data", []):
            post_id = str(item.get("id", ""))
            date = timestamp(item.get("created_at"), cutoff)
            if not post_id.isdigit() or not date or item.get("possibly_sensitive"):
                continue
            parent = next((x["id"] for x in item.get("referenced_tweets", []) if x["type"] == "replied_to"), None)
            rows.append(dict(url=f"https://x.com/i/web/status/{post_id}", native_id=post_id,
                             title="X public post", kind="comment" if parent else "post",
                             parent_native_id=parent, published_at=date, language=item.get("lang")))
        return rows[:limit]
    raise ValueError(f"unsupported extra source mode: {mode}")
