"""01/12/2026: Apify twice a week with money kept for Monday runs, dead routes off, YouTube skips stored videos."""
import json
from datetime import datetime, timezone
from pathlib import Path
from subprocess import CompletedProcess

import pytest

import apify_sources
import weekly_linux
from apify_sources import ApifyBudget, check_budget, monday_reserves, mondays_left

ROOT = Path(__file__).resolve().parents[1]


def limits(used, end="2026-12-18T23:59:59.999Z"):
    body = json.dumps({"data": {"current": {"monthlyUsageUsd": used}, "limits": {"maxMonthlyUsageUsd": 5},
                                "monthlyUsageCycle": {"endAt": end}}})
    return lambda url, **kw: body


def test_mondays_left_counts_vietnam_mondays_until_cycle_end():
    thursday = datetime(2026, 12, 2, 23, 0, tzinfo=timezone.utc)  # Thursday 03/12 06:00 in Vietnam
    end = datetime(2026, 12, 18, 23, 59, tzinfo=timezone.utc)  # Saturday 19/12 in Vietnam
    assert mondays_left(thursday, end) == 2  # 07/12 and 14/12
    assert mondays_left(thursday, None) == 1


def test_weekly_run_only_stops_at_the_ceiling():
    assert check_budget("t", limits(4.4), env={}, source={"mode": "apify_naver"})[0] == 4.4
    with pytest.raises(ApifyBudget, match="budget reached"):
        check_budget("t", limits(4.5), env={}, source={"mode": "apify_naver"})


def test_midweek_route_keeps_money_for_remaining_mondays():
    thursday = datetime(2026, 12, 2, 23, 0, tzinfo=timezone.utc)
    source = {"mode": "apify_naver", "max_charge_usd": 0.15, "monday_reserve_usd": 0.5}
    # 2 Mondays x 0.5 x 1.2 = 1.2 kept; 3.0 + 1.2 + 0.15 <= 4.5 runs, 3.2 + 1.2 + 0.15 does not
    assert check_budget("t", limits(3.0), env={}, source=source, now=thursday)
    with pytest.raises(ApifyBudget, match="Monday"):
        check_budget("t", limits(3.2), env={}, source=source, now=thursday)


def test_monday_reserves_follow_registry_and_skip_disabled_routes():
    registry = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
    reserves = monday_reserves(registry)
    second = sum(s["est_usd"] for s in registry.values()
                 if s["mode"].startswith("apify_") and s.get("token_env") == "BC53_APIFY_TOKEN_2" and s["access"] != "restricted")
    assert reserves["BC53_APIFY_TOKEN_2"] == pytest.approx(second)
    assert registry["S01-xhs-apify-conf"]["access"] == "restricted"
    assert registry["S03-naver-place-apify"]["access"] == "restricted"
    midweek = {k for k, s in registry.items() if s.get("midweek")}
    assert midweek == {"S03-naver-apify-conf", "S03-naver-apify-care", "S17-instagram-apify-conf",
                       "S17-instagram-apify-care", "S07-facebook-apify-conf", "S07-facebook-apify-care",
                       "S11-x-apify-conf", "S11-x-apify-care"}  # X on Apify, 08/12/2026
    # one Monday plus the Thursday runs of a 4-Monday cycle stay under the 4.50 USD ceiling on each account
    assert set(reserves) == {"BC53_APIFY_TOKEN", "BC53_APIFY_TOKEN_2", "BC53_APIFY_TOKEN_3"}  # Naver on account 3
    for account in reserves:
        thursday = sum(registry[k]["est_usd"] for k in midweek if registry[k].get("token_env", "BC53_APIFY_TOKEN") == account)
        assert 4 * (reserves[account] + thursday) < 4.5


def test_collector_midweek_selects_marked_routes_and_logs_budget_as_skipped(tmp_path, monkeypatch):
    import collect

    registry = {
        "A": {"mode": "apify_naver", "scope": "confinement", "access": "credentials_required", "midweek": True,
              "token_env": "BC53_APIFY_TOKEN_2", "queries": ["x"], "source_group": "social_community"},
        "B": {"mode": "rss", "scope": "confinement", "access": "public_unreviewed", "url": "https://example.com/feed",
              "source_group": "newsletter_website"},
    }
    path = tmp_path / "sources.json"
    path.write_text(json.dumps(registry), encoding="utf-8")
    seen = []

    def fake_run_source(db, source, days, limit, historical, robots):
        seen.append(source)
        raise ApifyBudget("Apify mid-week run skipped: test")

    monkeypatch.setenv("BC53_APIFY_TOKEN_2", "x")
    monkeypatch.setattr(collect, "run_source", fake_run_source)
    monkeypatch.setattr("sys.argv", ["collect.py", "run", "--midweek", "--registry", str(path),
                                              "--data-dir", str(tmp_path)])
    assert collect.main() == 0
    assert [s["mode"] for s in seen] == ["apify_naver"]
    assert seen[0]["monday_reserve_usd"] == pytest.approx(apify_sources.EST_USD["apify_naver"])
    import sqlite3
    with sqlite3.connect(tmp_path / "collection.sqlite3") as db:
        assert db.execute("SELECT source_id, status FROM runs").fetchall() == [("A", "skipped")]


def test_restricted_route_says_why_it_is_off(tmp_path, monkeypatch):
    import collect
    import sqlite3

    registry = {"X": {"mode": "apify_xhs", "scope": "confinement", "access": "restricted",
                      "disabled_reason": "cần gói trả phí", "source_group": "social_community"}}
    path = tmp_path / "sources.json"
    path.write_text(json.dumps(registry), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["collect.py", "run", "--registry", str(path), "--data-dir", str(tmp_path)])
    collect.main()
    with sqlite3.connect(tmp_path / "collection.sqlite3") as db:
        assert db.execute("SELECT status, detail FROM runs").fetchone() == ("skipped", "tắt trong sources.json: cần gói trả phí")


def test_youtube_does_not_reopen_stored_videos(monkeypatch):
    import sys
    import types

    import social_free

    opened = []

    class Client:
        def __init__(self, options):
            self.options = options

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=False):
            if "results?" in url:
                return {"entries": [{"id": "aaaaaaaaaaa"}, {"id": "bbbbbbbbbbb"}]}
            opened.append(url)
            return {"title": "t", "description": "d", "timestamp": 1_900_000_000}

    fake = types.SimpleNamespace(YoutubeDL=Client, utils=types.SimpleNamespace(DownloadError=Exception))
    monkeypatch.setitem(sys.modules, "yt_dlp", fake)
    source = {"queries": ["q"], "known_urls": {"https://www.youtube.com/watch?v=aaaaaaaaaaa"}}
    rows = social_free.youtube_ytdlp(source, datetime(2026, 1, 1, tzinfo=timezone.utc), 10)
    assert opened == ["https://www.youtube.com/watch?v=bbbbbbbbbbb"]
    assert [r["native_id"] for r in rows] == ["bbbbbbbbbbb"]


def test_linux_midweek_runs_only_the_midweek_collection(tmp_path, monkeypatch):
    monkeypatch.setattr(weekly_linux, "ROOT", tmp_path)
    commands = []

    def run(args, **kwargs):
        commands.append(args)
        return CompletedProcess(args, 0)

    monkeypatch.setattr(weekly_linux.subprocess, "run", run)
    assert weekly_linux.run("midweek", datetime(2026, 12, 2, 23, 0, tzinfo=timezone.utc)) == 0
    assert len(commands) == 1 and commands[0][-7:] == ["src/collect.py", "run", "--midweek", "--days", "5", "--limit", "100"]
    assert (tmp_path / "data" / "logs" / "midweek-2026-12-03.log").is_file()


def test_midweek_timer_is_thursday_and_shares_the_lock():
    units = ROOT / "deploy" / "lightsail"
    timer = (units / "medireport-midweek.timer").read_text(encoding="utf-8").splitlines()
    assert "OnCalendar=Thu *-*-* 06:00:00 Asia/Ho_Chi_Minh" in timer and "Persistent=true" in timer
    service = (units / "medireport-midweek.service").read_text(encoding="utf-8")
    assert "weekly-linux.lock" in service and "src/weekly_linux.py midweek" in service


def test_facebook_permalinks_keep_the_post_id():
    from apify_sources import facebook_rows, facebook_url

    a = "https://www.facebook.com/permalink.php?story_fbid=pfbid0AAA&id=6155&__cft__[0]=x#top"
    b = "https://www.facebook.com/permalink.php?story_fbid=pfbid0BBB&id=6155"
    assert facebook_url(a) == "https://www.facebook.com/permalink.php?id=6155&story_fbid=pfbid0AAA"
    assert facebook_url("https://www.facebook.com/permalink.php") is None
    assert facebook_url("https://www.facebook.com/page/posts/pfbid0CCC?ref=x") == "https://www.facebook.com/page/posts/pfbid0CCC"
    stamp = lambda value, cutoff: "2026-11-25T00:00:00+00:00"
    rows = facebook_rows([dict(url=a, text="one", time="t"), dict(url=b, text="two", time="t")], None, stamp)
    assert len(rows) == 2
