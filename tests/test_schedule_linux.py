from datetime import datetime, timezone
from subprocess import CompletedProcess

import pytest

import schedule_linux
import weekly_linux


def test_linux_timers_show_disabled_and_next_run(monkeypatch):
    def systemctl(args, **kwargs):
        status = ("UnitFileState=disabled\nActiveState=inactive\nNextElapseUSecRealtime=\n"
                  if args[-1].endswith("cutoff.timer") else
                  "UnitFileState=enabled\nActiveState=active\nNextElapseUSecRealtime=Mon 2026-12-07 02:30:00 UTC\n")
        return CompletedProcess(args, 0, status)

    monkeypatch.setattr(schedule_linux.subprocess, "run", systemctl)
    tasks = schedule_linux.read()["tasks"]
    assert tasks[0]["next"] is None
    assert tasks[0]["state"] == "disabled"
    assert tasks[1]["next"] == "2026-12-07T02:30:00+00:00"
    assert tasks[1]["state"] == "active"


def test_linux_send_waits_for_weekly_snapshot(tmp_path, monkeypatch):
    monkeypatch.setattr(weekly_linux, "ROOT", tmp_path)
    now = datetime(2026, 12, 7, 2, 30, tzinfo=timezone.utc)
    with pytest.raises(RuntimeError, match="2026-11-30"):
        weekly_linux.run("send", now)


def test_linux_send_uses_previous_vietnam_week_without_resending(tmp_path, monkeypatch):
    monkeypatch.setattr(weekly_linux, "ROOT", tmp_path)
    commands = []

    def run(args, **kwargs):
        commands.append(args)
        return CompletedProcess(args, 0)

    monkeypatch.setattr(weekly_linux.subprocess, "run", run)
    weekly = tmp_path / "data" / "weekly"
    weekly.mkdir(parents=True)
    (weekly / "items-2026-11-30_2026-12-06.jsonl").touch()
    (weekly / "items-2026-11-30_2026-12-06.manifest.json").touch()
    report = tmp_path / "reports" / "weekly" / "2026-11-30"  # 01/12/2026: send needs the built report too
    report.mkdir(parents=True)
    for name in ("manifest.json", "decisions.json", "BC53.eml"):
        (report / name).touch()
    now = datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc)
    assert weekly_linux.run("send", now) == 0
    send = next(args for args in commands if "src/weekly_report.py" in args)
    assert send[-4:] == ["src/weekly_report.py", "send", "--week", "2026-11-30"]


def test_linux_cutoff_publishes_weekly_snapshot_and_builds_without_sending(tmp_path, monkeypatch):
    from pathlib import Path

    monkeypatch.setattr(weekly_linux, "ROOT", tmp_path)
    monkeypatch.setattr(weekly_linux, "backup_collection", lambda week: None)
    commands = []

    def run(args, **kwargs):
        commands.append(args)
        if "--output" in args:
            snapshot = Path(args[args.index("--output") + 1])
            for suffix in (".jsonl", ".research-extra.jsonl", ".manifest.json"):
                snapshot.with_suffix(suffix).touch()
        return CompletedProcess(args, 0)

    monkeypatch.setattr(weekly_linux.subprocess, "run", run)
    now = datetime(2026, 12, 6, 23, 0, tzinfo=timezone.utc)
    assert weekly_linux.run("cutoff", now) == 0
    weekly = tmp_path / "data" / "weekly"
    assert (weekly / "items-2026-11-30_2026-12-06.manifest.json").is_file()
    report = [args[-4:] for args in commands if "src/weekly_report.py" in args]
    assert report == [["src/weekly_report.py", "build", "--week", "2026-11-30"]]


def test_lightsail_units_catch_up_and_send_after_cutoff():
    from pathlib import Path

    units = Path(__file__).resolve().parents[1] / "deploy" / "lightsail"
    for name in ("cutoff", "report", "digests"):
        assert "Persistent=true" in (units / f"medireport-{name}.timer").read_text(encoding="utf-8").splitlines()
    report = (units / "medireport-report.service").read_text(encoding="utf-8")
    assert "After=network-online.target medireport-cutoff.service" in report.splitlines()
    digests = (units / "medireport-digests.service").read_text(encoding="utf-8")
    assert "weekly-linux.lock" in digests and "src/subscriptions.py dispatch" in digests
