"""TikTok search and comments through the TikHub commercial API (third-party, not TikTok's own API).

Stores video captions and comment text; author names, avatars and handles of commenters are not stored.
"""
import json
import re
from datetime import datetime, timezone
from urllib.parse import urlencode

import url_blocklist

BASE = "https://api.tikhub.io/api/v1/tiktok/app/v3/"


def _videos(node):
    if isinstance(node, dict):
        if "aweme_id" in node and "create_time" in node:
            yield node
            return
        for value in node.values():
            yield from _videos(value)
    elif isinstance(node, list):
        for value in node:
            yield from _videos(value)


def _call(fetch, key, endpoint, params):
    payload = json.loads(fetch(BASE + endpoint + "?" + urlencode(params), timeout=40,
                               headers={"Authorization": f"Bearer {key}"}))
    if payload.get("code") != 200 or payload.get("data") is None:
        raise ValueError(f"TikHub {endpoint} returned code {payload.get('code')}")
    return payload["data"]


def _stamp(value):
    try:
        return datetime.fromtimestamp(int(value), timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def video_rows(data, terms, cutoff, region):
    rows = {}
    for video in _videos(data):
        video_id = str(video["aweme_id"])
        created = _stamp(video.get("create_time"))
        caption = " ".join((video.get("desc") or "").split())
        if not re.fullmatch(r"[0-9]{15,24}", video_id) or not created or created < cutoff:
            continue
        if not any(term.casefold() in caption.casefold() for term in terms):
            continue
        stats = video.get("statistics") or {}
        rows[video_id] = dict(
            url=f"https://www.tiktok.com/video/{video_id}", title="TikTok public video", kind="post",
            native_id=video_id, published_at=created.isoformat(), video_region=video.get("region"),
            search_market=region, comment_count=stats.get("comment_count"), like_count=stats.get("digg_count"),
            view_count=stats.get("play_count"),
            **({"evidence_excerpt": caption[:3000], "text_scope": "full"} if caption else {}))
    return list(rows.values())


def comment_rows(data, video_id, cutoff):
    rows = []
    for comment in (data.get("comments") or []) if isinstance(data, dict) else []:
        cid = str(comment.get("cid") or "")
        created = _stamp(comment.get("create_time"))
        text = " ".join((comment.get("text") or "").split())
        if not re.fullmatch(r"[0-9]{1,24}", cid) or not created or created < cutoff or not text:
            continue
        rows.append(dict(url=f"https://www.tiktok.com/video/{video_id}?comment_id={cid}",
                         title="TikTok public comment", kind="comment", native_id=cid,
                         parent_native_id=video_id, published_at=created.isoformat(),
                         like_count=comment.get("digg_count"), evidence_excerpt=text[:2000], text_scope="full"))
    return rows


def tikhub_tiktok(source, key, cutoff, limit, fetch):
    rows = []
    # TikTok search has no date range; for a past window read three pages and filter by create_time.
    pages = 3 if source.get("window") else 1
    for term in source["queries"]:
        for page in range(pages):
            data = _call(fetch, key, "fetch_video_search_result",
                         dict(keyword=term, region=source["region"], offset=page * 20, count=20, publish_time=0))
            rows += video_rows(data, source.get("match_terms", source["queries"]), cutoff, source["region"])
    rows = list({row["url"]: row for row in rows}.values())[:limit]
    rules = url_blocklist.load()
    rows = [row for row in rows if not url_blocklist.blocked(row["url"], rules)]
    # Comments only for the most-discussed recent videos, to bound paid calls per run.
    discussed = sorted((row for row in rows if (row.get("comment_count") or 0) > 0),
                       key=lambda row: row["comment_count"], reverse=True)[:source.get("comment_videos", 2)]
    for video in discussed:
        if source.get("comment_provider") == "omkar":
            # Free local OmkarCloud runtime reads the first comment page; TikHub is used only for search.
            from extra_sources import timestamp
            from tiktok_sources import omkar_comments
            found = omkar_comments(f"https://www.tiktok.com/@_/video/{video['native_id']}", cutoff, 20, timestamp)
            rows += [dict(row, url=f"https://www.tiktok.com/video/{video['native_id']}?comment_id={row['native_id']}")
                     for row in found]
            continue
        data = _call(fetch, key, "fetch_video_comments", dict(aweme_id=video["native_id"], cursor=0, count=20))
        rows += comment_rows(data, video["native_id"], cutoff)
    return rows
