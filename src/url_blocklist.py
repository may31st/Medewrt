"""URL rules shared by the collector, weekly report and dashboard."""
import json
import os
import re
from contextlib import contextmanager
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from urllib.parse import parse_qsl, quote, unquote, urlencode, urlsplit
from zipfile import ZipFile

PATH = Path(__file__).resolve().parents[1] / "blocklist.json"
EXCEL_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_EXCEL_BYTES = 5 * 1024 * 1024
MAX_URL_LENGTH = 2048
URL_HEADERS = {"url", "link", "đường dẫn", "địa chỉ", "website", "url bị chặn"}
HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
PLATFORM_ALIASES = {
    "youtu.be": "youtube.com", "twitter.com": "x.com", "fb.com": "facebook.com",
    "fb.watch": "facebook.com", "xhslink.com": "xiaohongshu.com", "threads.com": "threads.net",
}
_write_lock = Lock()


class BlockedURL(ValueError):
    pass


def _parts(value):
    if not isinstance(value, str):
        raise ValueError("URL hoặc tên miền không hợp lệ.")
    value = value.strip()
    if not value or len(value) > MAX_URL_LENGTH or re.search(r"[\s\x00-\x1f\x7f\\]", value):
        raise ValueError("URL hoặc tên miền không hợp lệ.")
    parsed = urlsplit(value if "://" in value else "https://" + value)
    host = (parsed.hostname or "").rstrip(".").encode("idna").decode("ascii").lower().removeprefix("www.")
    if (parsed.scheme not in {"http", "https"} or parsed.username is not None
            or len(host) > 253 or not HOST.fullmatch(host)):
        raise ValueError("URL hoặc tên miền không hợp lệ.")
    if parsed.port == 0:
        raise ValueError("URL hoặc tên miền không hợp lệ.")
    path = quote(unquote(parsed.path), safe="/:@!$&'()*+,;=-._~").rstrip("/")
    query = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
             if not key.casefold().startswith("utm_") and key not in {"fbclid", "gclid"}]
    return host, path, tuple(sorted(query))


def _video_link(parts):
    host, path, query = parts
    if host in {"youtu.be", "youtube.com", "m.youtube.com"}:
        video = re.fullmatch(r"/(?:shorts/|live/)?([A-Za-z0-9_-]{11})", path)
        if video and (host == "youtu.be" or "/" in path[1:]):
            host, path = "youtube.com", "/watch"
            query = (*query, ("v", video[1]))
        if path == "/watch":
            host = "youtube.com"
            query = [(key, value) for key, value in query if key in {"v", "lc"}]
    elif host in {"tiktok.com", "m.tiktok.com"}:
        video = re.fullmatch(r"/(?:@[^/]+/)?video/([0-9]+)", path)
        if video:
            host, path = "tiktok.com", f"/video/{video[1]}"
            query = [(key, value) for key, value in query if key == "comment_id"]
    return host, path, tuple(sorted(query))


def normalize(value):
    host, path, query = _video_link(_parts(value))
    if not path and not query:
        return host
    entry = f"https://{host}{path or '/'}" + (f"?{urlencode(query)}" if query else "")
    if len(entry) > MAX_URL_LENGTH:
        raise ValueError("Đường dẫn vượt quá 2.048 ký tự sau khi chuẩn hóa.")
    return entry


@dataclass(frozen=True)
class Rules:
    domains: frozenset
    urls: dict


def _read(path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}


def _entries(data):
    return {normalize(value) for key in ("domains", "urls") for value in data.get(key, []) if value.strip()}


@lru_cache(maxsize=8)
def _load(path, version):
    entries = _entries(_read(path))
    urls = {}
    for entry in entries:
        if entry.startswith("https://"):
            host, path, query = _parts(entry)
            urls.setdefault(host, []).append((path, frozenset(query)))
    return Rules(frozenset(entry for entry in entries if "/" not in entry), urls)


def load(path=None):
    path = PATH if path is None else path
    try:
        info = path.stat()
    except FileNotFoundError:
        return Rules(frozenset(), {})
    return _load(path, (info.st_ino, info.st_mtime_ns, info.st_size))


def blocked(url, rules):
    # Report callers can still supply a set of domain names directly.
    domains, urls = (rules.domains, rules.urls) if isinstance(rules, Rules) else (rules, {})
    if not domains and not urls:
        return False
    try:
        parts = _parts(url)
    except ValueError:
        return False
    labels = parts[0].split(".")
    for index in range(len(labels) - 1):
        suffix = ".".join(labels[index:])
        if suffix in domains or PLATFORM_ALIASES.get(suffix) in domains:
            return True
    return any((path == prefix or path.startswith(prefix + "/")) and required.issubset(query)
               for host, path, query in dict.fromkeys((parts, _video_link(parts)))
               for prefix, required in urls.get(host, ()))


def require_allowed(url):
    if blocked(url, load()):
        # Avoid putting request URLs (which can contain credentials) in collection logs.
        raise BlockedURL("URL nằm trong danh sách Block.")


def view():
    return {"entries": sorted(_entries(_read(PATH)))}


def change(values, *, remove=False):
    added = duplicates = invalid = removed = 0
    with _write_lock:
        data = _read(PATH)
        entries = _entries(data)
        for value in values:
            try:
                entry = normalize(value)
            except ValueError:
                invalid += 1
                continue
            if remove:
                if entry in entries:
                    entries.remove(entry)
                    removed += 1
            elif entry in entries:
                duplicates += 1
            else:
                entries.add(entry)
                added += 1
        ordered = sorted(entries)
        if added or removed:
            data.update(domains=[entry for entry in ordered if "/" not in entry],
                        urls=[entry for entry in ordered if entry.startswith("https://")])
            with NamedTemporaryFile(dir=PATH.parent, prefix=".blocklist-", suffix=".tmp", delete=False) as temp:
                temporary = Path(temp.name)
            try:
                temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                os.replace(temporary, PATH)
            finally:
                temporary.unlink(missing_ok=True)
    return dict(entries=ordered, added=added, duplicates=duplicates, invalid=invalid, removed=removed)


@contextmanager
def open_excel(payload):
    """An uploaded .xlsx after the safety checks; any read failure becomes a ValueError the page can show."""
    from openpyxl import load_workbook

    try:
        with ZipFile(BytesIO(payload)) as archive:
            files = archive.infolist()
            if len(files) > 256 or sum(file.file_size for file in files) > 24 * 1024 * 1024:
                raise ValueError("Tệp Excel chứa quá nhiều dữ liệu.")
            # OOXML workbooks do not need DTDs or entity declarations.
            for file in files:
                content = archive.read(file).replace(b"\0", b"")
                if b"<!DOCTYPE" in content or b"<!ENTITY" in content:
                    raise ValueError("Tệp Excel chứa khai báo XML không được hỗ trợ.")
        workbook = load_workbook(BytesIO(payload), data_only=True, keep_links=False)
        try:
            if sum(sheet.max_row for sheet in workbook.worksheets) > 10_000:
                raise ValueError("Tệp Excel được chứa tối đa 10.000 dòng.")
            yield workbook
        finally:
            workbook.close()
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Không đọc được tệp Excel. Hãy chọn một tệp .xlsx hợp lệ.") from exc


def excel_entries(payload):
    values = []
    with open_excel(payload) as workbook:
        for sheet in workbook.worksheets:
            first = next(sheet.iter_rows(max_row=1, max_col=min(sheet.max_column, 100)))
            heading = next((cell for cell in first if str(cell.value).strip().casefold() in URL_HEADERS), None)
            column = heading.column if heading else 1
            for (cell,) in sheet.iter_rows(min_row=2 if heading else 1, min_col=column, max_col=column):
                value = (cell.hyperlink.target if cell.hyperlink else None) or cell.value
                if value is not None and str(value).strip():
                    values.append(value)
    if not values:
        raise ValueError("Tệp Excel chưa có đường dẫn để nhập.")
    return values
