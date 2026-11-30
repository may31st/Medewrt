"""X (Twitter) search through Scweet (github.com/Altimis/Scweet), run in its own environment.

    .scweet/.venv/Scripts/python -X utf8 -B x_scweet.py '{"term": "산후조리원", "lang": "ko", "since": "2026-11-12", "limit": 50}'

Called by extra_sources.py for the x_recent routes when BC53_X_AUTH_TOKEN is set (owner decision 19/11/2026: the
auth_token cookie of an X account; X's internal GraphQL API, no developer key). Prints one JSON list of records in
the collector's shape. Retweets and sensitive posts are left out; Scweet stops before the account's rate limit.
The Scweet state file (it holds the account cookies) lives in .scweet/, outside data/.
"""
import json
import os
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
STATE = ROOT / ".scweet" / "scweet_state.db"


def to_iso(value):
    try:
        return datetime.strptime(value, "%a %b %d %H:%M:%S %z %Y").isoformat()
    except (TypeError, ValueError):
        return None


def number(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def record(item):
    raw = item.get("raw") or {}
    legacy = raw.get("legacy") if isinstance(raw.get("legacy"), dict) else raw
    if item.get("is_retweet") or legacy.get("possibly_sensitive"):
        return None
    post_id = str(item.get("tweet_id") or "")
    published = to_iso(item.get("timestamp"))
    if not post_id.isdigit() or not published:
        return None
    parent = item.get("in_reply_to_tweet_id")
    return dict(url=f"https://x.com/i/web/status/{post_id}", native_id=post_id, title="X public post",
                kind="comment" if parent else "post", parent_native_id=str(parent) if parent else None,
                published_at=published, language=item.get("lang"), evidence_excerpt=(item.get("text") or "").strip(),
                like_count=number(item.get("likes")), comment_count=number(item.get("comments")),
                view_count=number(item.get("views")), share_count=number(item.get("retweets")))


def main():
    args = json.loads(sys.argv[1])
    # One or more X accounts (BC53_X_AUTH_TOKEN, BC53_X_AUTH_TOKEN_2, ...): Scweet rotates them and rests a
    # rate-limited one, so a second account keeps the 54 X routes going (20/11/2026).
    tokens = [value.strip() for name, value in sorted(os.environ.items())
              if name.startswith("BC53_X_AUTH_TOKEN") and value.strip()]
    if not tokens:
        raise SystemExit("missing BC53_X_AUTH_TOKEN")
    from Scweet import Scweet
    from Scweet.exceptions import AccountPoolExhausted
    STATE.parent.mkdir(exist_ok=True)
    client = Scweet(cookies=[{"auth_token": token} for token in dict.fromkeys(tokens)], db_path=str(STATE))
    try:
        query = args["term"] if args.get("raw") else f'"{args["term"]}"'  # raw: a prepared OR query
        items = client.search(query, since=args["since"], until=args.get("until"), lang=args.get("lang"),
                              limit=int(args.get("limit", 50)))
    except AccountPoolExhausted:
        print("ACCOUNTS_EXHAUSTED", file=sys.stderr)
        raise SystemExit(3)
    rows = [r for r in (record(item) for item in items) if r]
    print(json.dumps(rows, ensure_ascii=False))


if __name__ == "__main__":
    main()
