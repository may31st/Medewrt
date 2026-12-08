"""Read Lightsail schedules. The installed root-owned copy applies admin changes."""
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

TIMERS = (
    ("cutoff", "BC53 weekly cut-off", "MediReport thu thập và dựng báo cáo", "Thứ Hai 06:00, giờ Việt Nam"),
    ("report", "BC53 weekly report", "MediReport gửi báo cáo", "Thứ Hai 09:30, giờ Việt Nam"),
    ("midweek", "BC53 midweek Apify", "MediReport thu Apify giữa tuần", "Thứ Năm 06:00, giờ Việt Nam"),
    ("watch", "BC53 watch", "Lịch theo dõi", "Thứ Hai và thứ Năm 06:00, mục Theo dõi"),
)
HELPER = Path("/usr/local/sbin/medireport-calendar")
SYSTEMD_DIR = Path("/etc/systemd/system")
UNIT_PREFIX = "medireport-"
DAYS = dict(zip(("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"),
                ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")))
ZONE = "Asia/Ho_Chi_Minh"
VN = timezone(timedelta(hours=7))
CALENDAR = re.compile(r"\{ OnCalendar=(?:([A-Za-z,.]+) )?\*-\*-\* ((?:[01][0-9]|2[0-3]):[0-5][0-9]):00 "
                      r"Asia/Ho_Chi_Minh ;[^}]*\}")
DROPIN = "50-medireport-dashboard.conf"


def parse_calendar(value):
    entries = CALENDAR.findall(value)
    if len(entries) != value.count("OnCalendar="):
        return []
    weekdays = list(DAYS.values())
    result = []
    for days, clock in entries:
        selected = set() if days else set(weekdays)
        for group in days.split(",") if days else ():
            first, _, last = group.partition("..")
            if first not in weekdays or (last and last not in weekdays):
                return []
            start, end = weekdays.index(first), weekdays.index(last or first)
            if start > end:
                return []
            selected.update(weekdays[start:end + 1])
        result.append((tuple(day for day in weekdays if day in selected), clock))
    return result


def _slot(entry):
    days, clock = entry
    return ",".join(days) + "@" + clock


def _occurrences(slots):
    return [(day, clock) for days, clock in slots for day in days]


def _monday(slots):
    return min((clock for days, clock in slots if "Mon" in days), default=None)


def proposed(schedules, body):
    name, action, days, clock = (body.get(key) for key in ("name", "action", "days", "time"))
    if not isinstance(name, str) or name not in schedules or action not in ("add", "edit"):
        raise ValueError("Tác vụ hoặc thao tác không hợp lệ.")
    if not isinstance(days, list) or not days or any(not isinstance(d, str) or d not in DAYS for d in days):
        raise ValueError("Chọn ít nhất một ngày trong tuần.")
    if not isinstance(clock, str) or not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", clock):
        raise ValueError("Giờ chạy phải có dạng HH:MM.")
    selected = tuple(short for day, short in DAYS.items() if day in days)
    if name in ("cutoff", "report") and selected != ("Mon",):
        raise ValueError("Lịch chốt và gửi báo cáo tuần phải chạy vào thứ Hai.")
    current = list(schedules[name])
    if action == "add":
        if name == "cutoff":
            raise ValueError("Chỉ có một mốc chốt cho mỗi kỳ báo cáo.")
        if len(current) >= 14:
            raise ValueError("Mỗi tác vụ hỗ trợ tối đa 14 mốc chạy.")
        current.append((selected, clock))
    else:
        index = next((i for i, item in enumerate(current) if _slot(item) == body.get("slot")), None)
        if index is None:
            raise ValueError("Lịch đã thay đổi. Tải lại trang trước khi lưu.")
        current[index] = (selected, clock)
    occurrences = _occurrences(current)
    if len(occurrences) != len(set(occurrences)):
        raise ValueError("Tác vụ này đã có mốc chạy trùng ngày và giờ.")
    if name in ("cutoff", "report"):
        cutoff = current if name == "cutoff" else schedules.get("cutoff")
        report = current if name == "report" else schedules.get("report")
        if not cutoff or not report or max(t for _, t in cutoff) >= min(t for _, t in report):
            raise ValueError("Giờ gửi báo cáo phải sau giờ chốt dữ liệu thứ Hai.")
    if name in ("cutoff", "report", "midweek"):
        other_jobs = ("cutoff", "report") if name == "midweek" else ("midweek",)
        for job in other_jobs:
            if set(occurrences).intersection(_occurrences(schedules.get(job, []))):
                raise ValueError("Mốc chạy trùng với tác vụ dùng chung khóa thu thập và báo cáo.")
    if name == "watch" and _monday(current) is None:
        raise ValueError("Cần ít nhất một mốc thứ Hai để chốt dữ liệu Theo dõi cho Lịch riêng.")
    return current


def _check_current_week(name, before, after, now, last_trigger):
    if now.weekday() != 0 or name not in ("cutoff", "report", "watch"):
        return
    old, new = _monday(before), _monday(after)
    if old is None or new is None or old == new:
        return
    clock = now.strftime("%H:%M")
    ran_today = last_trigger and datetime.fromisoformat(last_trigger).astimezone(VN).date() == now.date()
    if ((old <= clock) != (new <= clock) or (name == "cutoff" and ran_today and new > clock)
            or (name == "watch" and old <= clock)):
        raise ValueError("Đổi mốc lúc này có thể bỏ hoặc chạy lại kỳ tuần hiện tại. Hãy thử sau thứ Hai.")


def _timestamp(value):
    try:
        return datetime.strptime(value, "%a %Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc).isoformat()
    except ValueError:
        return None


def _properties(unit, names):
    result = subprocess.run(["/usr/bin/systemctl", "show", "--property=" + names, unit],
                            capture_output=True, text=True, timeout=2,
                            env={**os.environ, "LC_ALL": "C", "TZ": "UTC"})
    properties = {}
    for line in result.stdout.splitlines():
        key, sep, value = line.partition("=")
        if not sep:
            continue
        if key == "TimersCalendar" and key in properties:
            properties[key] += " " + value
        else:
            properties[key] = value
    return properties


def read():
    tasks = []
    for unit, name, label, note in TIMERS:
        try:
            props = _properties(f"{UNIT_PREFIX}{unit}.timer", "UnitFileState,ActiveState,LastTriggerUSec,NextElapseUSecRealtime,TimersCalendar")
            if not props.get("UnitFileState"):
                continue
            job = _properties(f"{UNIT_PREFIX}{unit}.service", "ActiveState,Result,ExecMainExitTimestamp")
        except (OSError, subprocess.TimeoutExpired):
            return dict(tasks=[], error="Không đọc được lịch tự động từ systemd.", scheduler="systemd")
        active = props.get("ActiveState") == "active"
        last_trigger = _timestamp(props.get("LastTriggerUSec", ""))
        result, status = 267011, "Chưa ghi nhận lượt chạy"
        if job.get("ActiveState") in {"active", "activating"}:
            result, status = 267009, "Đang chạy"
        elif _timestamp(job.get("ExecMainExitTimestamp", "")) or job.get("ActiveState") == "failed":
            result, status = (0, "Thành công") if job.get("Result") == "success" else (1, "Lỗi tác vụ systemd")
        slots = [dict(id=_slot(entry), time=entry[1], days=[day for day, short in DAYS.items() if short in entry[0]])
                 for entry in parse_calendar(props.get("TimersCalendar", ""))]
        tasks.append(dict(name=name, timer=unit, label=label, slots=slots,
                          note=("Đang bật" if active else "Đang tắt") if slots else note, kind="weekly",
                          state="active" if active else props["UnitFileState"],
                          next=_timestamp(props.get("NextElapseUSecRealtime", "")) if active else None,
                          last=last_trigger, result=result, result_vi=status))
    status = dict(tasks=tasks, scheduler="systemd", schedule_editable=HELPER.is_file(),
                  read_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    if not tasks:
        status["notice"] = "Lịch tự động hằng tuần chưa được cấu hình trên máy chủ này."
    return status


def monday_watch_time():
    if sys.platform != "linux" or not HELPER.is_file():
        return None
    try:
        path = SYSTEMD_DIR / f"{UNIT_PREFIX}watch.timer.d" / DROPIN
        if not path.is_file():
            return None
        value = _properties(f"{UNIT_PREFIX}watch.timer", "TimersCalendar").get("TimersCalendar", "")
    except (OSError, subprocess.TimeoutExpired):
        return None
    return _monday(parse_calendar(value))


def change(body):
    if not HELPER.is_file():
        raise ValueError("Máy chủ chưa bật chức năng quản lý lịch.")
    try:
        done = subprocess.run(["/usr/bin/sudo", "-n", str(HELPER)], input=json.dumps(body),
                              capture_output=True, text=True, encoding="utf-8", timeout=50)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("Không xác nhận được kết quả. Tải lại trang trước khi thử lại.") from None
    if done.returncode != 0:
        raise ValueError(done.stdout.strip()[:400] or "Máy chủ từ chối thay đổi lịch.")
    return read()


def _atomic(path, content):
    with NamedTemporaryFile(dir=path.parent, prefix=".calendar-", delete=False) as file:
        staging = Path(file.name)
        try:
            os.fchmod(file.fileno(), 0o644)
            file.write(content)
            file.flush()
            os.replace(staging, path)
        finally:
            staging.unlink(missing_ok=True)


def _reload():
    subprocess.run(["/usr/bin/systemctl", "daemon-reload"], check=True, capture_output=True, timeout=6)


def _save(body):
    names = [entry[0] for entry in TIMERS]
    properties = {name: _properties(f"{UNIT_PREFIX}{name}.timer",
                                   "TimersCalendar,NextElapseUSecRealtime,LastTriggerUSec,ActiveState,DropInPaths,FragmentPath")
                  for name in names}
    schedules = {name: parse_calendar(props.get("TimersCalendar", "")) for name, props in properties.items()}
    name = body.get("name")
    if not isinstance(name, str) or name not in schedules or not schedules[name]:
        raise ValueError("Không tìm thấy tác vụ có lịch hỗ trợ chỉnh sửa.")
    configured = proposed(schedules, body)
    if configured == schedules[name]:
        return
    unit = f"{UNIT_PREFIX}{name}.timer"
    path = SYSTEMD_DIR / (unit + ".d") / DROPIN
    props = properties[name]
    if props.get("FragmentPath") != str(SYSTEMD_DIR / unit) or props.get("DropInPaths", "") not in ("", str(path)):
        raise ValueError("Timer có cấu hình bên ngoài dashboard. Cần kiểm tra cấu hình máy chủ.")
    now = datetime.now(VN)
    _check_current_week(name, schedules[name], configured, now, _timestamp(props.get("LastTriggerUSec", "")))
    jobs = ("cutoff", "report") if name in ("cutoff", "report") else (name,)
    for job in jobs:
        state = _properties(f"{UNIT_PREFIX}{job}.service", "ActiveState").get("ActiveState")
        next_run = _timestamp(properties[job].get("NextElapseUSecRealtime", ""))
        if state not in ("inactive", "failed") or (next_run and datetime.fromisoformat(next_run) <= now + timedelta(minutes=2)):
            raise ValueError("Tác vụ đang chạy hoặc sắp đến giờ chạy. Thử lại sau.")
    for delta in (0, 1, 2):
        instant = now + timedelta(minutes=delta)
        if any(list(DAYS.values())[instant.weekday()] in days and instant.strftime("%H:%M") == clock
               for days, clock in configured):
            raise ValueError("Chọn giờ cách thời điểm hiện tại ít nhất 3 phút.")
    contents = "[Timer]\nOnCalendar=\n" + "".join(
        f"OnCalendar={','.join(days)} *-*-* {clock}:00 {ZONE}\n" for days, clock in configured)
    path.parent.mkdir(exist_ok=True)
    previous = path.read_bytes() if path.exists() else None
    _atomic(path, contents.encode("ascii"))
    try:
        _reload()
        applied = _properties(unit, "TimersCalendar,ActiveState")
        if set(parse_calendar(applied.get("TimersCalendar", ""))) != set(configured) or applied.get("ActiveState") != props.get("ActiveState"):
            raise ValueError("Systemd không xác nhận lịch mới.")
    except (OSError, ValueError, subprocess.SubprocessError):
        if previous is None:
            path.unlink()
        else:
            _atomic(path, previous)
        _reload()
        raise ValueError("Không áp dụng được giờ mới. Đã khôi phục cấu hình trước.") from None


if __name__ == "__main__":
    import fcntl

    if os.geteuid() != 0 or len(sys.argv) != 1:
        sys.exit(1)
    try:
        raw = sys.stdin.buffer.read(4097)
        if len(raw) > 4096 or not isinstance(body := json.loads(raw), dict):
            raise ValueError("Dữ liệu lịch không hợp lệ.")
        with open("/run/medireport-calendar.lock", "a", encoding="ascii") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            _save(body)
    except ValueError as error:
        print(error)
        sys.exit(1)
    except (OSError, subprocess.SubprocessError):
        print("Không xác nhận được thay đổi trên systemd. Tải lại trang trước khi thử lại.")
        sys.exit(1)
