"""Admin changes to the Windows scheduled tasks behind the dashboard (26/11/2026).

Only tasks named "BC53 …" are touched, and a new task can only run one of the three pipeline scripts. Values reach
PowerShell through environment variables, never by pasting them into the command text.
"""
import os
import re
import subprocess
from datetime import date, datetime

import dashboard_data as data

ROOT = data.ROOT
PREFIX = "BC53 "
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
SCRIPTS = {"weekly": "scripts/windows/run_weekly.ps1", "report": "scripts/windows/run_report.ps1",
           "daily": "scripts/windows/run_daily.ps1", "watch": "scripts/windows/run_watch.ps1"}

PS = r"""
$ErrorActionPreference = 'Stop'
$at = [datetime]::ParseExact($env:MR_AT, 'yyyy-MM-dd HH:mm', [Globalization.CultureInfo]::InvariantCulture)
if ($env:MR_KIND -eq 'weekly') {
  $trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek ($env:MR_DAYS -split ',') -At $at
} else {
  $trigger = New-ScheduledTaskTrigger -Once -At $at
}
if ($env:MR_ACTION -eq 'edit') {
  Set-ScheduledTask -TaskName $env:MR_NAME -Trigger $trigger | Out-Null
} else {
  $action = New-ScheduledTaskAction -Execute 'powershell' -Argument $env:MR_ARGS
  Register-ScheduledTask -TaskName $env:MR_NAME -Action $action -Trigger $trigger | Out-Null
}
"""


def _when(body):
    kind = body.get("kind")
    clock = body.get("time")
    if kind not in ("weekly", "once"):
        raise ValueError("Loại lịch phải là hằng tuần hoặc một lần.")
    if not isinstance(clock, str) or not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", clock):
        raise ValueError("Giờ chạy phải dạng HH:MM.")
    if kind == "weekly":
        days = body.get("days")
        if not isinstance(days, list) or not days or len(set(days)) != len(days) or not set(days) <= set(DAYS):
            raise ValueError("Chọn ít nhất một ngày trong tuần.")
        return kind, ",".join(d for d in DAYS if d in days), f"{date.today().isoformat()} {clock}"
    day = body.get("date")
    if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
        raise ValueError("Ngày chạy phải dạng YYYY-MM-DD.")
    if datetime.fromisoformat(f"{day}T{clock}") <= datetime.now():
        raise ValueError("Lịch một lần phải ở tương lai.")
    return kind, "", f"{day} {clock}"


def _run(env, runner=None):
    full = {**os.environ, **env}
    if runner:
        return runner(full)
    try:
        done = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", PS], env=full, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("Không gọi được Task Scheduler. Thử lại sau.") from None
    if done.returncode:
        raise ValueError("Task Scheduler từ chối thay đổi: " + (done.stderr.strip().splitlines() or ["không rõ lý do"])[0][:200])


def _refresh():
    with data._lock:
        data._cache.pop("schedules", None)


def change(body, runner=None, existing=None):
    """{"action": "edit", "name", "kind", "days"|"date", "time"} or
    {"action": "add", "label", "script", "kind", "days"|"date", "time", "week"?}."""
    def names():
        # Read Task Scheduler now (after the cheap checks): the page cache may list a task deleted outside the dashboard.
        if existing is not None:
            return existing
        _refresh()
        return {t["name"] for t in data.schedules().get("tasks", [])}
    action = body.get("action")
    kind, days, at = _when(body)
    env = {"MR_KIND": kind, "MR_DAYS": days, "MR_AT": at, "MR_ACTION": action}
    if action == "edit":
        name = body.get("name")
        if not isinstance(name, str) or not name.startswith(PREFIX) or name not in names():
            raise ValueError("Không tìm thấy tác vụ này.")
        env["MR_NAME"] = name
    elif action == "add":
        label, script, week = body.get("label"), body.get("script"), body.get("week")
        if not isinstance(label, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 ._-]{1,39}", label.strip()):
            raise ValueError("Tên lịch 2–40 ký tự: chữ không dấu, số, khoảng trắng, . _ -")
        if script not in SCRIPTS:
            raise ValueError("Chỉ chọn được một trong bốn tác vụ: thu thập tuần, gửi báo cáo, thu thập hằng ngày, Lịch theo dõi.")
        name = PREFIX + label.strip()
        args = f"-NoProfile -ExecutionPolicy Bypass -File {ROOT / SCRIPTS[script]}"
        if week not in (None, ""):
            if script in ("daily", "watch") or not isinstance(week, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", week) \
                    or date.fromisoformat(week).weekday():
                raise ValueError("Tuần phải là một ngày thứ Hai (YYYY-MM-DD).")
            args += f" -WeekStart {week}"
        if name in names():
            raise ValueError("Đã có lịch cùng tên.")
        env.update(MR_NAME=name, MR_ARGS=args)
    else:
        raise ValueError("Thao tác không hợp lệ.")
    _run(env, runner)
    _refresh()
    return data.schedules()
