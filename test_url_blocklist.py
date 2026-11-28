from io import BytesIO

import pytest
from openpyxl import Workbook

import collect
import dashboard_auth
import url_blocklist as blocklist
import weekly_report


@pytest.fixture(autouse=True)
def isolated_blocklist(tmp_path, monkeypatch):
    monkeypatch.setattr(blocklist, "PATH", tmp_path / "blocklist.json")


def test_legacy_domains_and_specific_links_share_the_report_matcher():
    blocklist.PATH.write_text('{"domains": ["WWW.old.example"]}', encoding="utf-8")
    result = blocklist.change([" HTTPS://www.platform.example/channel/ ",
                               "platform.example/watch?v=123", "platform.example/channel", "invalid"])
    assert (result["added"], result["duplicates"], result["invalid"]) == (2, 1, 1)
    rules = weekly_report.load_blocklist()
    for url in ("https://news.old.example/a", "http://platform.example/channel/post",
                "https://platform.example/watch?ref=feed&v=123"):
        assert weekly_report.blocked(url, rules)
    for url in ("https://notold.example/a", "https://platform.example/channels",
                "https://platform.example/watch?v=456"):
        assert not weekly_report.blocked(url, rules)
    blocklist.change(["platform.example/channel"], remove=True)
    assert not blocklist.blocked("https://platform.example/channel/post", blocklist.load())


def test_excel_uses_named_url_column_and_hyperlink_targets():
    book = Workbook()
    book.active.append(["Tên", "Đường dẫn"])
    book.active.append(["Trang", "news.example"])
    book.active.append(["Mạng xã hội", "Mở trang"])
    book.active["B3"].hyperlink = "https://social.example/member/"
    book.create_sheet().append(["news.example"])
    file = BytesIO()
    book.save(file)
    result = blocklist.change(blocklist.excel_entries(file.getvalue()))
    assert result == {"entries": ["https://social.example/member", "news.example"],
                      "added": 2, "duplicates": 1, "invalid": 0, "removed": 0}
    with pytest.raises(ValueError):
        blocklist.excel_entries(b"This is not an Excel workbook")


def test_configured_web_and_platform_routes_are_blocked_before_collection(monkeypatch):
    blocklist.change(["news.example/listing", "youtube.com"])
    monkeypatch.setattr(collect, "collect", lambda *args: pytest.fail("Blocked route was fetched"))
    for source in (dict(mode="web", url="https://news.example/listing"), dict(mode="youtube_search")):
        with pytest.raises(blocklist.BlockedURL):
            collect.run_source(None, source, 7, 10, None, None)


def test_search_results_are_filtered_before_article_enrichment(monkeypatch):
    blocklist.change(["news.example/blocked"])
    rows = [{"url": f"https://news.example/{path}"} for path in ("blocked/one", "allowed")]
    monkeypatch.setattr(collect, "collect", lambda *args: rows)
    monkeypatch.setattr(collect, "stored_text", lambda db, urls: {} if urls == [rows[1]["url"]] else pytest.fail(urls))
    monkeypatch.setattr(collect, "enrich", lambda rows, *args, **kwargs: (rows, {}))
    assert collect.run_source(None, {"mode": "bing_news", "fetch_text": True}, 7, 10, None, None) == [rows[1], {}]


def test_social_video_rules_match_canonical_links_and_profile_paths():
    blocklist.change(["https://youtu.be/AbCdEfGh123?si=share", "https://www.tiktok.com/@org/video/123456789012345",
                      "https://tiktok.com/@second"])
    rules = blocklist.load()
    assert blocklist.blocked("https://www.youtube.com/watch?v=AbCdEfGh123&lc=comment", rules)
    assert blocklist.blocked("https://www.tiktok.com/video/123456789012345?comment_id=1", rules)
    assert blocklist.blocked("https://www.tiktok.com/@second/video/234567890123456", rules)
    assert not blocklist.blocked("https://www.tiktok.com/@other/video/234567890123456", rules)


def test_manual_collection_import_skips_blocked_rows(tmp_path, monkeypatch):
    import sys

    registry = tmp_path / "sources.json"
    registry.write_text('{"test": {"mode": "manual", "scope": "confinement", "access": "metadata_allowed"}}', encoding="utf-8")
    blocklist.change(["news.example/blocked"])
    urls = ["https://news.example/blocked/article", "https://news.example/allowed"]
    monkeypatch.setattr(collect, "manual_rows", lambda *_: [dict(url=url, title="News", kind="article") for url in urls])
    monkeypatch.setattr(sys, "argv", ["collect.py", "import", "--source", "test", "--input", "unused.csv",
                                      "--registry", str(registry), "--data-dir", str(tmp_path)])
    assert collect.main() == 0
    with collect.connect(tmp_path / "collection.sqlite3") as db:
        assert db.execute("SELECT url FROM items").fetchall() == [(urls[1],)]


def test_requests_and_redirects_stop_at_a_blocked_url(monkeypatch):
    from urllib.request import Request

    blocklist.change(["news.example/blocked"])
    monkeypatch.setattr(collect, "build_opener", lambda *args: pytest.fail("Blocked URL was fetched"))
    target = "https://news.example/blocked/one"
    with pytest.raises(blocklist.BlockedURL):
        collect.get(target)
    with pytest.raises(blocklist.BlockedURL):
        collect.HttpsRedirect().redirect_request(Request("https://redirect.example/"), None, 302, "", {}, target)


def test_staff_cannot_manage_the_global_blocklist():
    for path in ("/api/blocklist", "/api/blocklist/import"):
        assert dashboard_auth.can({"role": "admin"}, path)
        assert not dashboard_auth.can({"role": "staff"}, path)
    assert "block" in dashboard_auth.STAFF_BLOCKED_PAGES
