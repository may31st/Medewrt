"""TikTok video discovery and comment metadata for watched videos."""

import json
import re
import subprocess
from pathlib import Path
from urllib.parse import urlencode

VIDEO_URL = re.compile(r"(https://www\.tiktok\.com/@[A-Za-z0-9_.-]+/video/([0-9]{19}))(?:[?#].*)?")
APIFY_ACTOR_ID = "clockworks~free-tiktok-scraper"
OMKAR_SCRIPT = """
import json
import sys

from tiktok.videos import get_comments

result = get_comments({"id": sys.argv[1]})
fields = ("id", "video_id", "created_at", "like_count", "reply_count", "text")
print(json.dumps([{key: comment.get(key) for key in fields}
                  for comment in result["comments"]]))
"""


def omkar_page(video_id):
    project = Path(__file__).resolve().parents[1] / ".omkar"
    python = project / ".venv" / "Scripts" / "python.exe"
    if not python.is_file():
        raise ValueError("OmkarCloud runtime is missing from .omkar")
    try:
        result = subprocess.run(
            [str(python), "-B", "-X", "utf8", "-c", OMKAR_SCRIPT, video_id],
            cwd=project, capture_output=True, encoding="utf-8", timeout=45, check=False,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("OmkarCloud timed out while reading TikTok comments") from None
    if result.returncode:
        # Upstream errors can include request details. Keep the audit limited to the error class.
        last_line = (result.stderr.strip().splitlines() or [""])[-1]
        error = re.match(r"(?:[A-Za-z0-9_.]+\.)?(TikTok[A-Za-z]+):", last_line)
        detail = error.group(1) if error else "worker failure"
        raise ValueError(f"OmkarCloud comment collection failed: {detail}")
    comments = json.loads(result.stdout)
    if not isinstance(comments, list):
        raise ValueError("unexpected OmkarCloud comment response")
    return comments


def engagement(item, *fields):
    return {target: item[source] for source, target in fields
            if type(item.get(source)) is int and item[source] >= 0}


def omkar_comments(video_url, cutoff, limit, timestamp):
    video = VIDEO_URL.fullmatch(video_url)
    if not video:
        raise ValueError("expected a canonical public TikTok video URL")
    url, video_id = video.groups()
    rows = {}
    for comment in omkar_page(video_id):
        comment_id = str(comment.get("id") or "")
        stamp = timestamp(comment.get("created_at"), cutoff)
        if not stamp or str(comment.get("video_id")) != video_id or not re.fullmatch(r"[0-9]{1,20}", comment_id):
            continue
        rows[comment_id] = dict(
            url=f"{url}?comment_id={comment_id}", title="TikTok public comment",
            kind="comment", native_id=comment_id, parent_native_id=video_id, published_at=stamp,
            **engagement(comment, ("like_count", "like_count"), ("reply_count", "reply_count")),
            **({"evidence_excerpt": " ".join(comment["text"].split())[:2000], "text_scope": "full"}
               if isinstance(comment.get("text"), str) and comment["text"].strip() else {}),
        )
    return sorted(rows.values(), key=lambda row: row["published_at"], reverse=True)[:limit]


def apify_search(queries, token, cutoff, limit, fetch, timestamp, per_query=2, cap_usd=0.30, date_filter="PAST_WEEK"):
    """TikTok video search through Apify. 19/11/2026: the actor filters by date itself (TikTok ranks by popularity,
    so most results were older than the window), and captions are kept for screening instead of requiring the exact
    query phrase (26 of 27 relevant videos were dropped by that rule)."""
    queries = list(dict.fromkeys(queries))
    from apify_sources import run_actor
    payload = run_actor(APIFY_ACTOR_ID, {
        "searchQueries": queries, "searchSection": "/video", "videoSearchDateFilter": date_filter,
        "resultsPerPage": min(limit, per_query), "commentsPerPost": 0,
    }, token, fetch, cap_usd, fields="id,webVideoUrl,createTimeISO,text,diggCount,commentCount,playCount")
    rows = {}
    for item in payload:
        match = VIDEO_URL.fullmatch(item.get("webVideoUrl") or "")
        stamp = timestamp(item.get("createTimeISO"), cutoff)
        caption = item.get("text") or ""
        if not match or not stamp:
            continue
        url, video_id = match.groups()
        if str(item.get("id")) != video_id:
            continue
        rows[video_id] = dict(
            url=url, title="TikTok public video", kind="post", native_id=video_id, published_at=stamp,
            evidence_excerpt=caption.strip(),  # 19/11/2026: the caption is the only text the model can screen
            **engagement(item, ("diggCount", "like_count"), ("commentCount", "comment_count"),
                         ("playCount", "view_count")),
        )
    return sorted(rows.values(), key=lambda row: row["published_at"], reverse=True)[:limit]
