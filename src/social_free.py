"""Free community routes tested 17/11/2026: Bilibili (bilibili-api-python), YouTube (yt-dlp), Reddit (Arctic Shift).

These use unofficial clients or a third-party archive, not the platforms' official APIs. Registry access
`unofficial_tool` marks them so reports and the DPO review can filter them. Author names are not stored.
"""
import json
import re
from datetime import datetime, timedelta, timezone
from html import unescape
from urllib.parse import urlencode

import url_blocklist

FREE_MODES = {"bilibili_search", "youtube_ytdlp", "reddit_arctic"}


def _clean(text, limit):
    return " ".join(unescape(re.sub(r"<[^>]+>", " ", text or "")).split())[:limit]


class _Quiet:
    """yt-dlp logger that keeps expected per-video errors out of the collector output."""
    def debug(self, msg):
        pass

    warning = info = error = debug


def _stamp(value):
    try:
        return datetime.fromtimestamp(int(value), timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def bilibili_rows(results, cutoff):
    rows = []
    for item in results:
        bvid, created = str(item.get("bvid") or ""), _stamp(item.get("pubdate"))
        if not re.fullmatch(r"BV[0-9A-Za-z]{10}", bvid) or not created or created < cutoff:
            continue
        title, description = _clean(item.get("title"), 300), _clean(item.get("description"), 3000)
        rows.append(dict(url=f"https://www.bilibili.com/video/{bvid}", title=title or "Bilibili public video",
                         kind="post", native_id=bvid, published_at=created.isoformat(), language="zh", market="CN",
                         view_count=int(item["play"]) if str(item.get("play", "")).isdigit() else None,
                         comment_count=int(item["review"]) if str(item.get("review", "")).isdigit() else None,
                         evidence_excerpt=f"{title}\n{description}".strip(), text_scope="full"))
    return rows


def bilibili_search(source, cutoff, limit):
    from bilibili_api import search, sync
    rows = []
    window = source.get("window")
    span = dict(time_start=str(window[0].date()), time_end=str((window[1] - timedelta(days=1)).date())) if window else {}
    for term in source["queries"]:
        for page in range(1, (3 if window else 1) + 1):
            result = sync(search.search_by_type(term, search_type=search.SearchObjectType.VIDEO,
                                                order_type=search.OrderVideo.PUBDATE, page=page, **span))
            found = bilibili_rows(result.get("result") or [], cutoff)
            rows += found
            if len(result.get("result") or []) < 42:
                break
    return list({row["url"]: row for row in rows}.values())[:limit]


def youtube_ytdlp(source, cutoff, limit):
    import yt_dlp
    ids = []
    with yt_dlp.YoutubeDL(dict(quiet=True, no_warnings=True, skip_download=True, extract_flat=True, logger=_Quiet(),
                               playlistend=source.get("search_depth", 10))) as client:
        for term in source["queries"]:
            # sp=CAI= asks YouTube for upload-date order; the date filter below is what counts.
            window = source.get("window")
            # YouTube search accepts after:/before: operators; outside a window, sp=CAI= asks for newest first.
            # 19/11/2026: YouTube ignores sp=CAI= for many queries (es, pt: 2023 videos first), so the weekly run
            # also sends after:<cutoff>; without it every result fell outside the date filter.
            params = (dict(search_query=f"{term} after:{window[0].date()} before:{window[1].date()}") if window
                      else dict(search_query=f"{term} after:{cutoff.date()}", sp="CAI="))
            info = client.extract_info("https://www.youtube.com/results?" + urlencode(params), download=False)
            ids += [entry["id"] for entry in info.get("entries") or [] if re.fullmatch(r"[A-Za-z0-9_-]{11}", entry.get("id") or "")]
    rows, with_comments = [], source.get("comment_videos", 1)
    options = dict(quiet=True, no_warnings=True, skip_download=True, getcomments=True, logger=_Quiet(),
                   extractor_args={"youtube": {"max_comments": ["20", "20", "0", "0"], "comment_sort": ["new"]}})
    rules = url_blocklist.load()
    known = source.get("known_urls") or set()  # already stored: not opened again (collect.run_source)
    for video_id in list(dict.fromkeys(ids))[:limit]:
        url = f"https://www.youtube.com/watch?v={video_id}"
        if url in known or url_blocklist.blocked(url, rules):
            continue
        options["getcomments"] = with_comments > 0
        with yt_dlp.YoutubeDL(options) as client:
            try:
                info = client.extract_info(url, download=False)
            except yt_dlp.utils.DownloadError:
                continue  # removed, private or region-locked video
        uploaded = info.get("timestamp") or (info.get("upload_date") and datetime.strptime(info["upload_date"], "%Y%m%d")
                                             .replace(tzinfo=timezone.utc).timestamp())
        created = _stamp(uploaded)
        if not created or created < cutoff:
            continue
        text = _clean(f"{info.get('title') or ''}\n{info.get('description') or ''}", 3000)
        rows.append(dict(url=url, title=info.get("title") or "YouTube public video", kind="post", native_id=video_id,
                         published_at=created.isoformat(), language=info.get("language"),
                         comment_count=info.get("comment_count"), view_count=info.get("view_count"),
                         evidence_excerpt=text, text_scope="full"))
        comments = info.get("comments") or []
        if comments:
            with_comments -= 1
        for item in comments:
            stamp = _stamp(item.get("timestamp"))
            cid = str(item.get("id") or "")
            if stamp and stamp >= cutoff and re.fullmatch(r"[A-Za-z0-9_.-]+", cid) and item.get("text"):
                rows.append(dict(url=f"{url}&lc={cid}", title="YouTube public comment", kind="comment", native_id=cid,
                                 parent_native_id=video_id, published_at=stamp.isoformat(),
                                 like_count=item.get("like_count"), evidence_excerpt=_clean(item["text"], 2000),
                                 text_scope="full"))
    return rows


def arctic_rows(payload, cutoff):
    rows = []
    for post in payload.get("data") or []:
        created, post_id = _stamp(post.get("created_utc")), str(post.get("id") or "")
        if not created or created < cutoff or not re.fullmatch(r"[a-z0-9]{4,12}", post_id):
            continue
        text = _clean(f"{post.get('title') or ''}\n{post.get('selftext') or ''}", 3000)
        rows.append(dict(url=f"https://www.reddit.com/comments/{post_id}", title=_clean(post.get("title"), 300),
                         kind="post", native_id=post_id, published_at=created.isoformat(),
                         subreddit=post.get("subreddit"), comment_count=post.get("num_comments"),
                         evidence_excerpt=text, text_scope="full"))
    return rows


def reddit_arctic(source, cutoff, limit, fetch):
    import time
    from urllib.error import HTTPError
    rows, failures = [], 0
    for subreddit, term in source["searches"]:
        window = source.get("window")
        query = urlencode(dict(subreddit=subreddit, title=term, after=cutoff.strftime("%Y-%m-%d"), limit=min(limit, 100),
                               **({"before": window[1].strftime("%Y-%m-%d")} if window else {})))
        for attempt in (1, 2, 3):
            try:
                rows += arctic_rows(json.loads(fetch("https://arctic-shift.photon-reddit.com/api/posts/search?" + query,
                                                     timeout=60)), cutoff)
                break
            except HTTPError as exc:
                # The archive answers 422 "Timeout. Maybe slow down a bit" under load.
                if exc.code != 422 or attempt == 3:
                    failures += 1
                    break
                time.sleep(10 * attempt)
        time.sleep(3)
    if failures == len(source["searches"]):
        raise ValueError("Arctic Shift rejected every search (HTTP 422/other)")
    return list({row["url"]: row for row in rows}.values())[:limit]
