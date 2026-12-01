"""Read the Lightsail timers without granting the dashboard systemd write access."""
import os
import subprocess
from datetime import datetime, timezone

TIMERS = (
    ("cutoff", "BC53 weekly cut-off", "MediReport thu thập và dựng báo cáo", "Thứ Hai 06:00, giờ Việt Nam"),
    ("report", "BC53 weekly report", "MediReport gửi báo cáo", "Thứ Hai 09:30, giờ Việt Nam"),
    ("midweek", "BC53 midweek Apify", "MediReport thu Apify giữa tuần", "Thứ Năm 06:00, giờ Việt Nam"),
)


def _timestamp(value):
    try:
        return datetime.strptime(value, "%a %Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc).isoformat()
    except ValueError:
        return None


def _properties(unit, names):
    result = subprocess.run(["systemctl", "show", "--property=" + names, unit],
                            capture_output=True, text=True, timeout=2,
                            env={**os.environ, "LC_ALL": "C", "TZ": "UTC"})
    return dict(line.split("=", 1) for line in result.stdout.splitlines() if "=" in line)


def read():
    tasks = []
    for unit, name, label, note in TIMERS:
        try:
            props = _properties(f"medireport-{unit}.timer", "UnitFileState,ActiveState,LastTriggerUSec,NextElapseUSecRealtime")
            if not props.get("UnitFileState"):
                continue
            job = _properties(f"medireport-{unit}.service", "ActiveState,Result,ExecMainExitTimestamp")
        except (OSError, subprocess.TimeoutExpired):
            return dict(tasks=[], error="Không đọc được lịch tự động từ systemd.", scheduler="systemd")
        active = props.get("ActiveState") == "active"
        last_trigger = _timestamp(props.get("LastTriggerUSec", ""))
        result, status = 267011, "Chưa ghi nhận lượt chạy"
        if job.get("ActiveState") in {"active", "activating"}:
            result, status = 267009, "Đang chạy"
        elif _timestamp(job.get("ExecMainExitTimestamp", "")) or job.get("ActiveState") == "failed":
            result, status = (0, "Thành công") if job.get("Result") == "success" else (1, "Lỗi tác vụ systemd")
        tasks.append(dict(name=name, label=label, note=f"{note} · {'Đang bật' if active else 'Đang tắt'}", kind="weekly",
                          state="active" if active else props["UnitFileState"],
                          next=_timestamp(props.get("NextElapseUSecRealtime", "")) if active else None,
                          last=last_trigger, result=result, result_vi=status))
    status = dict(tasks=tasks, scheduler="systemd", read_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    if not tasks:
        status["notice"] = "Lịch tự động hằng tuần chưa được cấu hình trên máy chủ này."
    return status
