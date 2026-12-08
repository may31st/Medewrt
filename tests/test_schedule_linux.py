from datetime import datetime, timezone
from subprocess import CompletedProcess

import pytest

import schedule_linux
import weekly_linux


def test_calendar_changes_preserve_order_and_other_slots():
    baseline = {
        "cutoff": [(('Mon',), '06:00')],
        "report": [(('Mon',), '09:30')],
        "watch": [(('Mon', 'Thu'), '06:00')],
    }
    body = dict(action="add", name="watch", days=["Saturday"], time="08:30")
    assert schedule_linux.proposed(baseline, body) == [(('Mon', 'Thu'), '06:00'), (('Sat',), '08:30')]
    body.update(action="edit", slot="Mon,Thu@06:00", days=["Monday", "Thursday"], time="07:15")
    assert schedule_linux.proposed(baseline, body) == [(('Mon', 'Thu'), '07:15')]
    with pytest.raises(ValueError):
        schedule_linux.proposed(baseline, dict(action="edit", name="report", slot="Mon@09:30", days=["Monday"], time="05:30"))
    with pytest.raises(ValueError):
        schedule_linux.proposed(baseline, dict(action="add", name="cutoff", days=["Monday"], time="08:30"))
    with pytest.raises(ValueError):
        schedule_linux.proposed(baseline, dict(action="add", name="watch", days=["Monday"], time="06:00"))


def test_calendar_parser_requires_the_supported_timezone():
    shown = "{ OnCalendar=Mon,Thu *-*-* 06:00:00 Asia/Ho_Chi_Minh ; next_elapse=... }"
    assert schedule_linux.parse_calendar(shown) == [(('Mon', 'Thu'), '06:00')]
    assert schedule_linux.parse_calendar(shown.replace("Asia/Ho_Chi_Minh", "UTC")) == []
    assert schedule_linux.parse_calendar(shown.replace("Mon,Thu", "Mon..Wed")) == [(('Mon', 'Tue', 'Wed'), '06:00')]
    assert len(schedule_linux.parse_calendar(shown.replace("Mon,Thu ", ""))[0][0]) == 7


def test_systemctl_repeats_the_property_for_each_calendar(monkeypatch):
    output = ("TimersCalendar={ OnCalendar=Sat *-*-* 08:30:00 Asia/Ho_Chi_Minh ; next_elapse=... }\n"
              "TimersCalendar={ OnCalendar=Mon,Thu *-*-* 06:00:00 Asia/Ho_Chi_Minh ; next_elapse=... }\n"
              "ActiveState=active\n")
    monkeypatch.setattr(schedule_linux.subprocess, "run", lambda args, **kw: CompletedProcess(args, 0, output))
    props = schedule_linux._properties("medireport-watch.timer", "TimersCalendar,ActiveState")
    assert schedule_linux.parse_calendar(props["TimersCalendar"]) == [(('Sat',), '08:30'), (('Mon', 'Thu'), '06:00')]


def test_midweek_cannot_start_at_the_same_time_as_a_weekly_job():
    slots = {"cutoff": [(('Mon',), '06:00')], "report": [(('Mon',), '09:30')],
             "midweek": [(('Thu',), '06:00')], "watch": [(('Mon', 'Thu'), '06:00')]}
    with pytest.raises(ValueError, match="trùng với"):
        schedule_linux.proposed(slots, dict(action="add", name="midweek", days=["Monday"], time="09:30"))
    with pytest.raises(ValueError, match="trùng với"):
        schedule_linux.proposed(slots | {"midweek": [(('Mon',), '06:10')]},
                                dict(action="edit", name="cutoff", slot="Mon@06:00", days=["Monday"], time="06:10"))
    assert schedule_linux.proposed(slots, dict(action="add", name="watch", days=["Monday"], time="09:30"))[-1] == (('Mon',), '09:30')


def test_moving_a_monday_cutoff_across_the_current_time_is_rejected():
    slots = [(('Mon',), '06:00')]
    now = datetime(2026, 12, 7, 7, tzinfo=schedule_linux.VN)
    with pytest.raises(ValueError, match="kỳ tuần hiện tại"):
        schedule_linux._check_current_week("cutoff", slots, [(('Mon',), '08:00')], now, None)
    with pytest.raises(ValueError, match="kỳ tuần hiện tại"):
        schedule_linux._check_current_week("cutoff", [(('Mon',), '08:00')], slots, now, None)
    schedule_linux._check_current_week("cutoff", slots, [(('Mon',), '06:30')], now, None)
    with pytest.raises(ValueError, match="kỳ tuần hiện tại"):
        schedule_linux._check_current_week("watch", slots, [(('Mon',), '08:00')], now, None)
    with pytest.raises(ValueError, match="kỳ tuần hiện tại"):
        schedule_linux._check_current_week("watch", slots, [(('Mon',), '06:30')], now, None)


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
    # 08/12/2026: a busy lock skips the slot (exit 75 counts as success) instead of failing the unit every Monday.
    assert "flock -E 75 -w 600" in digests and "SuccessExitStatus=75" in digests.splitlines()
