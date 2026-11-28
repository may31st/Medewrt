"""Bounded SDK pilot. Run with --self-test to exercise it without network."""
import argparse
import json
import os
import re
import sys
from time import perf_counter

from extra_sources import localized, TERMS


PLATFORMS = ("tiktok", "douyin", "xiaohongshu")
REGIONS = dict(zip(("vi", "ja", "ko", "en", "es", "de", "zh", "fr"),
                   ("VN", "JP", "KR", "US", "ES", "DE", "TW", "FR")))
SCOPES = ("confinement", "postpartum_care")
COLLECTION_KEYS = ("data", "items", "item_list", "aweme_list", "notes", "comments", "aweme_info", "note_card", "statistics", "interact_info")
SIGNAL_FIELDS = {"id", "aweme_id", "note_id", "cid", "comment_id", "create_time",
                 "publish_time", "like_count", "digg_count", "comment_count", "reply_count"}


def search(client, platform, scope, language):
    if platform != "tiktok" and language != "zh":
        raise ValueError("Douyin and Xiaohongshu require Chinese query terms")
    term = localized(scope, language)
    if platform == "tiktok":
        return client.tiktok_app_v3.fetch_video_search_result(
            keyword=term, region=REGIONS[language], offset=0, count=10, publish_time=7)
    if platform == "douyin":
        return client.douyin_search.fetch_video_search_v2(
            keyword=term, cursor=0, search_id="", sort_type="2", publish_time="7")
    return client.xiaohongshu_app_v2.search_notes(
        keyword=term, page=1, sort_type="time_descending")


def comments(client, platform, post_id):
    pattern = r"[0-9a-fA-F]{24}" if platform == "xiaohongshu" else r"[0-9]{15,24}"
    if not re.fullmatch(pattern, post_id):
        raise ValueError("Invalid platform post ID")
    if platform == "tiktok":
        return client.tiktok_app_v3.fetch_video_comments(aweme_id=post_id, cursor=0, count=20)
    if platform == "douyin":
        return client.douyin_web.fetch_video_comments(aweme_id=post_id, cursor=0, count=20)
    return client.xiaohongshu_app_v2.get_note_comments(note_id=post_id)


def response_shape(payload, depth=0):
    """Show only types, collection sizes and selected field names."""
    if isinstance(payload, list):
        return {"count": len(payload),
                "sample": response_shape(payload[0], depth + 1) if payload and depth < 5 else None}
    if isinstance(payload, dict) and depth < 5:
        shape = {name: response_shape(payload[name], depth + 1)
                 for name in COLLECTION_KEYS if name in payload}
        fields = sorted(SIGNAL_FIELDS.intersection(payload))
        if fields:
            shape["signal_fields_present"] = fields
        return shape
    return type(payload).__name__


def result_summary(payload):
    if not isinstance(payload, dict) or payload.get("code") != 200 or payload.get("data") is None:
        raise ValueError("Missing TikHub success envelope or data")
    return response_shape(payload["data"])


def self_test():
    from importlib.metadata import version
    from urllib.parse import parse_qs
    from httpx import MockTransport, Response
    from tikhub import TikHub

    calls = []

    def handler(request):
        assert request.headers["Authorization"] == "Bearer fixture"
        args = json.loads(request.content) if request.method == "POST" else {
            k: v[0] for k, v in parse_qs(request.url.query.decode(), keep_blank_values=True).items()
        }
        calls.append((request.method, request.url.path, args))
        return Response(200, json={"code": 200, "data": {"items": [
            {"id": "example-private-id", "create_time": 1, "text": "fixture content"}
        ]}})

    search_paths = {
        "tiktok": ("GET", "/api/v1/tiktok/app/v3/fetch_video_search_result"),
        "douyin": ("POST", "/api/v1/douyin/search/fetch_video_search_v2"),
        "xiaohongshu": ("GET", "/api/v1/xiaohongshu/app_v2/search_notes"),
    }
    comment_paths = {
        "tiktok": "/api/v1/tiktok/app/v3/fetch_video_comments",
        "douyin": "/api/v1/douyin/web/fetch_video_comments",
        "xiaohongshu": "/api/v1/xiaohongshu/app_v2/get_note_comments",
    }
    with TikHub(api_key="fixture", parse_response=False, max_retries=0,
                transport=MockTransport(handler)) as client:
        for platform in PLATFORMS:
            for scope in SCOPES:
                for language in TERMS if platform == "tiktok" else ("zh",):
                    shape = result_summary(search(client, platform, scope, language))
                    assert shape == {"items": {"count": 1, "sample": {
                        "signal_fields_present": ["create_time", "id"]}}}
                    method, path, args = calls[-1]
                    assert (method, path) == search_paths[platform]
                    assert args["keyword"] == localized(scope, language)
                    if platform == "tiktok":
                        assert args["region"] == REGIONS[language]
            post_id = "697c0eee000000000a03c308" if platform == "xiaohongshu" else "7326156045968067873"
            result_summary(comments(client, platform, post_id))
            assert calls[-1][:2] == ("GET", comment_paths[platform])
            assert calls[-1][2].get("note_id", calls[-1][2].get("aweme_id")) == post_id
        try:
            comments(client, "douyin", "invalid")
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid ID accepted")
    assert len(calls) == 23
    for invalid in ({"code": 200, "data": None}, {"code": 403, "data": {}}):
        try:
            result_summary(invalid)
        except ValueError:
            pass
        else:
            raise AssertionError("Invalid provider response accepted")
    print(f"TikHub {version('tikhub')}: 20 localized searches and 3 comment calls verified offline.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    parser.add_argument("--platform", choices=PLATFORMS)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--scope", choices=SCOPES)
    group.add_argument("--post-id")
    parser.add_argument("--language", choices=TERMS)
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return 0
    if not args.platform or not (args.scope or args.post_id):
        parser.error("Use --self-test or specify --platform and --scope/--post-id.")
    language = args.language or ("en" if args.platform == "tiktok" else "zh")
    if args.scope and args.platform != "tiktok" and language != "zh":
        parser.error("Douyin and Xiaohongshu search require --language zh.")
    key = os.environ.get("TIKHUB_API_KEY", "").strip()
    if not key:
        parser.error("Set TIKHUB_API_KEY in the current environment.")
    from tikhub import TikHub, TikHubError

    start = perf_counter()
    try:
        with TikHub(api_key=key, parse_response=False, max_retries=0, timeout=20) as client:
            result = (comments(client, args.platform, args.post_id) if args.post_id
                      else search(client, args.platform, args.scope, language))
        summary = result_summary(result)
    except (TikHubError, ValueError) as error:
        print(f"Pilot failed: {type(error).__name__}", file=sys.stderr)
        return 1
    print(json.dumps({"group": "social_community", "platform": args.platform, "scope": args.scope,
                      "operation": "comments" if args.post_id else "search",
                      "query_language": language if args.scope else None,
                      "elapsed_ms": round((perf_counter() - start) * 1000),
                      "shape": summary}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
