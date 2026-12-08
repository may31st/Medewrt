"""Mục Theo dõi (Kho) và Lịch theo dõi (04/12/2026).

Danh sách đối tượng cần theo dõi (đối thủ), mỗi đối tượng có nhiều link. Hệ thống tự nhận loại link (website,
Facebook, TikTok…), thử lấy dữ liệu website, lưu bản chụp và so với lần trước để ghi các thay đổi có bằng chứng:
giá đổi, giá/ưu đãi mới, nội dung mới, bài đăng mới. Chỉ ghi dữ kiện, không nhận định (BRD 3.6).

    python -X utf8 -B src/watchlist.py run [--no-social] [--target ID]   # Lịch theo dõi
    python -X utf8 -B src/watchlist.py check LINK_ID                     # thử lại một link
    python -X utf8 -B src/watchlist.py import FILE.xlsx | template OUT.xlsx

Dữ liệu nằm ở data/watch.sqlite3 (không commit: tên đối thủ là dữ liệu nhạy cảm, repo công khai). Mạng xã hội đi
qua Apify (tài khoản BC53_APIFY_TOKEN_3 mặc định), có trần chi phí mỗi lượt và kiểm ngân sách tháng trước khi chạy.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
import urllib.robotparser
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from html import unescape
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from urllib.request import Request, urlopen
from uuid import uuid4

import store
from apify_sources import WATCH_TOKEN_ENV

ROOT = Path(__file__).resolve().parents[1]
DATABASE = ROOT / "data" / "watch.sqlite3"
LOGS = ROOT / "data" / "logs"
VN = timezone(timedelta(hours=7))
AGENT = "Mozilla/5.0 (compatible; MediReport-watch/0.1)"
MAX_TARGETS, MAX_LINKS = 200, 12
POST_DAYS = 7  # bài đăng mới trong 7 ngày gần nhất mới thành sự kiện (lần đầu cũng vậy, để không dội bài cũ)

SCHEMA = """
CREATE TABLE IF NOT EXISTS watch_targets (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, aliases TEXT NOT NULL, country TEXT NOT NULL, scopes TEXT NOT NULL,
    note TEXT NOT NULL, active INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS watch_links (
    id TEXT PRIMARY KEY, target_id TEXT NOT NULL REFERENCES watch_targets(id) ON DELETE CASCADE,
    url TEXT NOT NULL, kind TEXT NOT NULL, role TEXT NOT NULL, level TEXT NOT NULL, reason TEXT NOT NULL,
    failures INTEGER NOT NULL, last_checked TEXT, created_at TEXT NOT NULL, UNIQUE(target_id, url)
);
CREATE TABLE IF NOT EXISTS watch_snapshots (
    link_id TEXT NOT NULL REFERENCES watch_links(id) ON DELETE CASCADE, fetched_at TEXT NOT NULL,
    digest TEXT NOT NULL, content TEXT NOT NULL, PRIMARY KEY(link_id, fetched_at)
);
CREATE TABLE IF NOT EXISTS watch_events (
    id TEXT PRIMARY KEY, target_id TEXT NOT NULL REFERENCES watch_targets(id) ON DELETE CASCADE,
    link_id TEXT, kind TEXT NOT NULL, title TEXT NOT NULL, before TEXT NOT NULL, after TEXT NOT NULL,
    url TEXT NOT NULL, detected_at TEXT NOT NULL, run_id TEXT, seq INTEGER
);
CREATE INDEX IF NOT EXISTS watch_events_time ON watch_events(detected_at);
CREATE TABLE IF NOT EXISTS watch_event_publications (
    event_id TEXT PRIMARY KEY REFERENCES watch_events(id) ON DELETE CASCADE,
    published_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS watch_runs (
    id TEXT PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL, summary TEXT NOT NULL
);
"""

# ---------------------------------------------------------------- nhận diện link
KIND_LABELS = {
    "website": "Website", "facebook": "Facebook (trang)", "facebook_post": "Facebook (bài lẻ)",
    "facebook_group": "Facebook (nhóm)", "instagram": "Instagram", "instagram_post": "Instagram (bài lẻ)",
    "tiktok": "TikTok", "tiktok_video": "TikTok (video lẻ)", "youtube": "YouTube", "zalo": "Zalo OA",
    "marketplace": "Sàn TMĐT", "x": "X", "linkedin": "LinkedIn", "threads": "Threads", "short": "Link rút gọn",
}
MONITORED = {"website", "facebook", "tiktok"}
SOCIAL_KINDS = {"facebook", "facebook_post", "facebook_group", "instagram", "instagram_post", "tiktok", "tiktok_video",
                "x", "short"}
LEVELS = {"pending": "Chưa kiểm", "full": "Lấy được đầy đủ", "partial": "Lấy được một phần",
          "blocked": "Không lấy được", "unsupported": "Chưa hỗ trợ"}
EVENT_LABELS = {"price_changed": "Giá đổi", "price_added": "Giá mới", "price_removed": "Giá bỏ khỏi trang",
                "offer_new": "Câu nêu giá/ưu đãi mới", "content_new": "Nội dung mới", "page_changed": "Trang đổi nhiều",
                "post_new": "Bài đăng mới", "link_error": "Link không lấy được"}
SHORTENERS = {"bit.ly", "tinyurl.com", "linktr.ee", "lnk.bio", "goo.gl", "t.ly", "s.net.vn", "rb.gy", "cutt.ly"}
MARKETS = {"shopee.vn", "lazada.vn", "tiki.vn", "sendo.vn", "shop.tiktok.com"}
TRACKING = re.compile(r"^(?:utm_\w+|fbclid|gclid|igshid|igsh|si|ref|_rdr|mibextid|is_from_webapp|sender_device)$", re.I)
# Từ khóa xét bài đăng có thuộc phạm vi không, theo mã scope của taxonomy.py (nơi duy nhất khai báo scope).
# Mở scope mới: thêm một khóa ở đây; scope chưa có từ khóa vẫn chọn được nhưng chưa lọc được bài (04/12/2026).
MATERNITY_TERMS = (  # gói sinh của bệnh viện gồm lưu viện sau sinh và chăm sóc sơ sinh: dùng chung hai scope
    "thai sản", "mang thai", "mẹ bầu", "bà bầu", "sinh con", "sinh thường", "sinh mổ", "đi sinh", "phòng sinh",
    "gói sinh", "sản khoa", "sản phụ", "phụ sản", "chuyển dạ", "maternity", "delivery package", "obstetric")
SCOPE_TERMS = {
    "confinement": MATERNITY_TERMS + (
        "ở cữ", "trung tâm ở cữ", "dịch vụ ở cữ", "chăm sóc mẹ và bé", "tắm bé", "sơ sinh", "newborn", "confinement",
        "산후조리", "月子"),
    "postpartum_care": MATERNITY_TERMS + (
        "sau sinh", "hậu sản", "cho con bú", "sữa mẹ", "phục hồi sau sinh", "trầm cảm sau sinh", "sàn chậu",
        "postpartum", "breastfeed"),
}
LEGACY_SCOPES = {"Ở cữ & sau sinh": ("confinement", "postpartum_care")}  # bản thử đầu 04/12 gộp hai scope


def scope_names():
    """{mã: tên} của các scope lên báo cáo, lấy từ taxonomy.py."""
    import taxonomy
    return taxonomy.scope_names()


OFFER_TERMS = ("ưu đãi", "giảm", "khuyến mãi", "miễn phí", "tặng", "trả góp", "bảng giá", "chi phí", "giá gói", "%")
# 08/12/2026 (W3): "giảm"/"tặng" alone flagged a WHO statistic ("giúp giảm tới 70% nguy cơ") and "trao tặng con" as
# offers. A promotion is a promotion word, a discount with a number that is not a risk, or a named gift.
PROMO = re.compile(
    r"ưu đãi|khuyến mãi|khuyến mại|giảm giá|chiết khấu|voucher|trả góp|mã giảm|flash sale"
    r"|(?:giảm|tặng)\s*(?:đến|tới|ngay|lên đến|còn)?\s*\d+(?:[.,]\d+)?\s*(?:%|k\b|đ|nghìn|ngàn|triệu)"
    r"(?!\s*(?:nguy cơ|tỷ lệ|tử vong|biến chứng|khả năng|số ca|thời gian|đau))"
    r"|tặng\s*(?:kèm|ngay)?\s*(?:quà|voucher|phiếu|gói|suất|thẻ)|miễn phí\s*(?:\d|gói|dịch vụ|khám|tư vấn|phòng)",
    re.IGNORECASE)
SOCIAL_ICONS = re.compile(
    r"[\u231a\u231b\u23e9-\u23fa\u2600-\u27bf\u2b50\u2b55\U0001f1e6-\U0001f1ff\U0001f300-\U0001faff]+"
    r"[\u200d\ufe0e\ufe0f\U000e0020-\U000e007f]*"
)


def fold(text):
    text = unicodedata.normalize("NFD", str(text or "").replace("đ", "d").replace("Đ", "D"))
    return "".join(c for c in text if unicodedata.category(c) != "Mn").casefold()


def classify(raw):
    """Chuẩn hóa một link và nhận loại. Trả dict(url, kind, label, warning) hoặc ValueError nếu không phải link web."""
    raw = str(raw or "").strip()
    if not raw:
        raise ValueError("Link trống.")
    if re.match(r"^(?:mailto|javascript|data|tel|file|ftp|about|blob):", raw, re.I):
        raise ValueError(f"Không phải link web: {raw[:80]}")
    if not re.match(r"^[a-z][a-z0-9+.-]*://", raw, re.I):
        raw = "https://" + raw
    parts = urlsplit(raw)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname or "." not in parts.hostname:
        raise ValueError(f"Không phải link web: {raw[:80]}")
    host = site_host = parts.hostname.lower()
    for prefix in ("www.", "m.", "mobile.", "web."):
        if host.startswith(prefix) and host.count(".") > 1:
            host = host[len(prefix):]
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    query = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=False) if not TRACKING.match(k)]
    segs = [s for s in path.split("/") if s]
    kind, warning = "website", ""
    if host in ("facebook.com", "fb.com", "fb.me", "fb.watch"):
        first = segs[0].lower() if segs else ""
        if first == "groups":
            kind, warning = "facebook_group", "Đây là nhóm Facebook, không phải trang chính thức; chưa theo dõi nhóm."
        elif first in ("share", "l.php") or host in ("fb.me", "fb.watch"):
            kind, warning = "short", "Link chia sẻ của Facebook; hãy dán link trang (facebook.com/ten-trang)."
        elif any(s.lower() in ("posts", "photos", "videos", "reel", "reels", "permalink.php", "story.php", "watch") for s in segs):
            kind, warning = "facebook_post", "Đây là một bài đăng, không phải trang; nên dùng link trang để theo dõi bài mới."
        elif first == "profile.php":
            kind, query = "facebook", [(k, v) for k, v in query if k == "id"]
        else:
            kind, segs, query = "facebook", segs[:1], []
        host = "facebook.com"
    elif host == "instagram.com":
        kind = "instagram_post" if segs and segs[0] in ("p", "reel", "reels", "tv") else "instagram"
        segs = segs if kind == "instagram_post" else segs[:1]
    elif host in ("tiktok.com", "vt.tiktok.com", "vm.tiktok.com"):
        if host != "tiktok.com":
            kind, warning = "short", "Link rút gọn của TikTok; hãy dán link tài khoản (tiktok.com/@ten)."
        elif len(segs) >= 3 and segs[1] == "video":
            kind, warning = "tiktok_video", "Đây là một video, không phải tài khoản; nên dùng link tài khoản (tiktok.com/@ten)."
        elif segs and segs[0].startswith("@"):
            kind, segs, query = "tiktok", segs[:1], []
        else:
            warning = "Không nhận ra tài khoản TikTok trong link."
            kind = "short"
    elif host in ("youtube.com", "youtu.be"):
        kind = "youtube"
    elif host in ("zalo.me", "oa.zalo.me"):
        kind = "zalo"
    elif host in MARKETS or host.endswith(".shopee.vn"):
        kind = "marketplace"
    elif host in ("x.com", "twitter.com"):
        kind, host = "x", "x.com"
    elif host == "linkedin.com":
        kind = "linkedin"
    elif host in ("threads.net", "threads.com"):
        kind = "threads"
    elif host in SHORTENERS:
        kind, warning = "short", "Link rút gọn hoặc trang gom link; hãy dán link thật của từng trang."
    path = "/" + "/".join(segs) if segs else "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    url = urlunsplit(("https", host, path, urlencode(query), ""))
    if kind not in SOCIAL_KINDS:
        # Website giữ nguyên tên máy (www.) và dấu / cuối: có trang chỉ chạy đúng một dạng (FV trả 404 khi thiếu www.)
        url = urlunsplit((parts.scheme.lower(), site_host + (f":{parts.port}" if parts.port else ""),
                          re.sub(r"/{2,}", "/", parts.path or "/"), urlencode(query), ""))
    if kind not in MONITORED and not warning:
        warning = f"{KIND_LABELS[kind]}: chưa hỗ trợ theo dõi, chỉ lưu để tham khảo."
    return dict(url=url, kind=kind, label=KIND_LABELS[kind], warning=warning)


def domain_of(url):
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


# ---------------------------------------------------------------- lưu trữ
# Thứ tự ghi của sự kiện (thay rowid, PostgreSQL không có; 08/12/2026). Ghi trong giao dịch của lượt theo dõi (flock).
EVENT_COLUMNS = "id, target_id, link_id, kind, title, before, after, url, detected_at, run_id, seq"
NEXT_SEQ = "(SELECT COALESCE(MAX(seq), 0) + 1 FROM watch_events)"


def connect():
    db = store.connect(DATABASE, timeout=15, rows=True, foreign_keys=True, create_dir=True)
    if store.ensure_schema(db, SCHEMA) and "seq" not in store.columns(db, "watch_events"):
        with db:  # file tạo trước 08/12: thêm seq, lấy thứ tự cũ từ rowid
            db.execute("ALTER TABLE watch_events ADD COLUMN seq INTEGER")
            db.execute("UPDATE watch_events SET seq = rowid")
    return db


def now_iso(now=None):
    return (now or datetime.now(VN)).astimezone(VN).isoformat(timespec="seconds")


def _clean(value, length, label, required=False):
    if value is None:
        value = ""
    if not isinstance(value, str) or len(value) > length or any(
            unicodedata.category(c).startswith("C") and c not in "\n" for c in value):
        raise ValueError(f"{label} quá dài hoặc có ký tự không hợp lệ.")
    value = re.sub(r"[ \t]+", " ", value.strip())
    if required and not value:
        raise ValueError(f"Thiếu {label.lower()}.")
    return value


def _aliases(value):
    if isinstance(value, str):
        value = re.split(r"[;,\n]", value)
    if not isinstance(value, list) or len(value) > 10:
        raise ValueError("Tên gọi khác: tối đa 10 tên, cách nhau bằng dấu phẩy.")
    return list(dict.fromkeys(a for a in (_clean(v, 80, "Tên gọi khác") for v in value) if a))


def _scopes(value):
    """Mã scope từ mã hoặc tên tiếng Việt; để trống là mọi scope lên báo cáo."""
    names = scope_names()
    by_name = {name.casefold(): code for code, name in names.items()}
    value = value or []
    if isinstance(value, str):
        value = [v.strip() for v in re.split(r"[;,]", value) if v.strip()]
    if not isinstance(value, list) or any(not isinstance(v, str) for v in value):
        raise ValueError("Phạm vi không hợp lệ.")
    codes = []
    for v in value or list(names):
        found = LEGACY_SCOPES.get(v) or ((v,) if v in names else (by_name.get(v.casefold()),))
        if None in found:
            raise ValueError("Phạm vi phải là một trong: " + ", ".join(names.values()))
        codes += found
    return list(dict.fromkeys(codes))


def _read_target(row):
    names = scope_names()
    scopes = [c for v in json.loads(row["scopes"]) for c in LEGACY_SCOPES.get(v, (v,))]
    return dict(row, aliases=json.loads(row["aliases"]), scopes=scopes, scope_labels=[names.get(c, c) for c in scopes],
                active=bool(row["active"]))


def _link_rows(links):
    """[{url}], [url] hoặc chuỗi nhiều dòng → link đã nhận loại, bỏ trùng. Cột `role` trong bảng giữ lại nhưng luôn
    trống: chủ dự án bỏ ô vai trò link (04/12/2026)."""
    if isinstance(links, str):
        links = [dict(url=line) for line in links.split("\n") if line.strip()]
    if not isinstance(links, list) or len(links) > MAX_LINKS:
        raise ValueError(f"Mỗi đối tượng có tối đa {MAX_LINKS} link.")
    out = {}
    for item in links:
        item = item if isinstance(item, dict) else dict(url=item)
        info = classify(item.get("url"))
        out.setdefault(info["url"], dict(info, role=""))
    return list(out.values())


def save_target(body, now=None):
    """Tạo hoặc sửa một đối tượng cùng danh sách link. Link cũ còn trong danh sách giữ nguyên lịch sử."""
    target_id = body.get("id")
    name = _clean(body.get("name"), 120, "Tên", required=True)
    aliases = _aliases(body.get("aliases") or [])
    country = _clean(body.get("country") or "", 60, "Quốc gia")
    scopes = _scopes(body.get("scopes"))
    note = _clean(body.get("note") or "", 500, "Ghi chú")
    links = _link_rows(body.get("links") or [])
    stamp = now_iso(now)
    with closing(connect()) as db, db:
        db.execute("BEGIN IMMEDIATE")
        same = db.execute("SELECT id FROM watch_targets WHERE lower(name)=lower(?) AND id<>?", (name, target_id or "")).fetchone()
        if same:
            raise ValueError("Đã có đối tượng cùng tên.")
        if target_id:
            if not db.execute("SELECT 1 FROM watch_targets WHERE id=?", (target_id,)).fetchone():
                raise FileNotFoundError(target_id)
            db.execute("UPDATE watch_targets SET name=?, aliases=?, country=?, scopes=?, note=?, updated_at=? WHERE id=?",
                       (name, json.dumps(aliases, ensure_ascii=False), country, json.dumps(scopes, ensure_ascii=False),
                        note, stamp, target_id))
        else:
            if db.execute("SELECT COUNT(*) FROM watch_targets").fetchone()[0] >= MAX_TARGETS:
                raise ValueError(f"Danh sách có tối đa {MAX_TARGETS} đối tượng.")
            target_id = uuid4().hex
            db.execute("INSERT INTO watch_targets VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)",
                       (target_id, name, json.dumps(aliases, ensure_ascii=False), country,
                        json.dumps(scopes, ensure_ascii=False), note, stamp, stamp))
        _replace_links(db, target_id, links, stamp)
    return target(target_id)


def _replace_links(db, target_id, links, stamp, keep_others=False):
    current = {r["url"]: r for r in db.execute("SELECT * FROM watch_links WHERE target_id=?", (target_id,))}
    wanted = {l["url"] for l in links}
    if not keep_others:
        for url, row in current.items():
            if url not in wanted:
                db.execute("DELETE FROM watch_links WHERE id=?", (row["id"],))
    added = 0
    for link in links:
        if link["url"] in current:
            continue
        level, reason = ("pending", "Chưa kiểm") if link["kind"] in MONITORED else ("unsupported", link["warning"])
        if link["kind"] in MONITORED and link["warning"]:
            level, reason = "unsupported", link["warning"]
        db.execute("INSERT INTO watch_links VALUES (?, ?, ?, ?, ?, ?, ?, 0, NULL, ?)",
                   (uuid4().hex, target_id, link["url"], link["kind"], link["role"], level, reason, stamp))
        added += 1
    if db.execute("SELECT COUNT(*) FROM watch_links WHERE target_id=?", (target_id,)).fetchone()[0] > MAX_LINKS:
        raise ValueError(f"Mỗi đối tượng có tối đa {MAX_LINKS} link.")
    return added


def set_active(target_id, active):
    if type(active) is not bool:
        raise ValueError("Trạng thái không hợp lệ.")
    with closing(connect()) as db, db:
        if not db.execute("UPDATE watch_targets SET active=? WHERE id=?", (active, target_id)).rowcount:
            raise FileNotFoundError(target_id)


def delete_target(target_id):
    with closing(connect()) as db, db:
        if not db.execute("DELETE FROM watch_targets WHERE id=?", (target_id,)).rowcount:
            raise FileNotFoundError(target_id)


def _events(db, where="", args=(), limit=200):
    rows = [dict(r, label=EVENT_LABELS.get(r["kind"], r["kind"])) for r in db.execute(
        "SELECT e.*, t.name AS target_name, p.published_at "
        "FROM watch_events e JOIN watch_targets t ON t.id=e.target_id "
        "LEFT JOIN watch_event_publications p ON p.event_id=e.id "
        + where + " ORDER BY e.detected_at DESC, e.seq DESC LIMIT ?", (*args, limit))]
    legacy_posts = {}
    for event in rows:
        if event["published_at"] or not (
            event["kind"] == "post_new" or (event["kind"] == "offer_new" and not event["after"])
        ):
            continue
        link_id = event["link_id"]
        if link_id not in legacy_posts:
            posts = legacy_posts[link_id] = {}
            for snap in db.execute("SELECT content FROM watch_snapshots WHERE link_id=? ORDER BY fetched_at DESC",
                                   (link_id,)):
                for post in json.loads(snap["content"]).get("posts") or []:
                    if (posted := _post_time(post.get("time"))) and (key := _post_key(post.get("url"))):
                        posts.setdefault(key, posted)
        posted = legacy_posts[link_id].get(_post_key(event["url"]))
        detected = _post_time(event["detected_at"])
        if posted and detected and posted <= detected:
            event["published_at"] = now_iso(posted)
    return rows


def overview():
    with closing(connect()) as db:
        targets = [_read_target(r) for r in db.execute("SELECT * FROM watch_targets ORDER BY lower(name)")]
        links = {}
        for r in db.execute("SELECT * FROM watch_links ORDER BY created_at, url"):
            links.setdefault(r["target_id"], []).append(dict(r, label=KIND_LABELS.get(r["kind"], r["kind"]),
                                                             level_label=LEVELS.get(r["level"], r["level"])))
        since = now_iso(datetime.now(VN) - timedelta(days=14))
        recent = {}
        for r in db.execute("SELECT target_id, COUNT(*) n, MAX(detected_at) last FROM watch_events GROUP BY target_id"):
            recent[r["target_id"]] = dict(last=r["last"])
        for r in db.execute("SELECT target_id, COUNT(*) n FROM watch_events WHERE detected_at>=? GROUP BY target_id", (since,)):
            recent.setdefault(r["target_id"], {})["recent"] = r["n"]
        latest = {}
        for e in _events(db, limit=2000):
            latest.setdefault(e["target_id"], e)
        run = db.execute("SELECT * FROM watch_runs ORDER BY started_at DESC LIMIT 1").fetchone()
        events = _events(db, limit=30)
    rows = []
    for t in targets:
        own = links.get(t["id"], [])
        rows.append(dict(t, links=own, events_14d=(recent.get(t["id"]) or {}).get("recent", 0),
                         latest_event=latest.get(t["id"])))
    all_links = [l for t in rows for l in t["links"]]
    return dict(targets=rows, events=events, scopes=scope_names(), kinds=KIND_LABELS,
                levels=LEVELS, last_run=dict(run, summary=json.loads(run["summary"])) if run else None,
                counts=dict(targets=len(rows), active=sum(t["active"] for t in rows), links=len(all_links),
                            working=sum(l["level"] in ("full", "partial") for l in all_links),
                            events_14d=sum(t["events_14d"] for t in rows)))


def target(target_id):
    with closing(connect()) as db:
        row = db.execute("SELECT * FROM watch_targets WHERE id=?", (target_id,)).fetchone()
        if row is None:
            raise FileNotFoundError(target_id)
        t = _read_target(row)
        t["links"] = [dict(r, label=KIND_LABELS.get(r["kind"], r["kind"]), level_label=LEVELS.get(r["level"], r["level"]))
                      for r in db.execute("SELECT * FROM watch_links WHERE target_id=? ORDER BY created_at, url", (target_id,))]
        t["events"] = _events(db, "WHERE e.target_id=?", (target_id,), limit=100)
        recent = []
        for link in t["links"]:
            snap = db.execute("SELECT content, fetched_at FROM watch_snapshots WHERE link_id=? ORDER BY fetched_at DESC LIMIT 1",
                              (link["id"],)).fetchone()
            if not snap:
                continue
            content = json.loads(snap["content"])
            link["snapshot"] = dict(fetched_at=snap["fetched_at"], prices=len(content.get("prices") or {}),
                                    offers=len(content.get("offers") or []), lines=len(content.get("lines") or []),
                                    posts=len(content.get("posts") or []))
            recent += [dict(p, link_kind=link["kind"]) for p in content.get("posts") or [] if p.get("relevant")]
        t["posts"] = sorted(recent, key=lambda p: p.get("time") or "", reverse=True)[:10]
        t["prices"] = _current_prices(db, t["links"])
    t["mentions"] = mentions(t)
    return t


def _current_prices(db, links):
    out = []
    for link in links:
        snap = db.execute("SELECT content FROM watch_snapshots WHERE link_id=? ORDER BY fetched_at DESC LIMIT 1",
                          (link["id"],)).fetchone()
        if snap:
            for key, value in (json.loads(snap["content"]).get("prices") or {}).items():
                out.append(dict(key=key, value=value, url=link["url"]))
    return out[:200]


def mentions(t, limit=20):
    """Tin trong kho có nhắc tên, tên gọi khác hoặc tên miền website của đối tượng."""
    try:
        import dashboard_data as data
        stories = data._all_stories()
    except Exception:
        return []
    names = [fold(n) for n in [t["name"], *t["aliases"]] if len(fold(n)) >= 4]
    domains = [domain_of(l["url"]) for l in t.get("links", []) if l["kind"] == "website"]
    out = []
    for s in sorted(stories, key=lambda s: (s["week"], s.get("score") or 0), reverse=True):
        text = fold(" ".join(str(s.get(k) or "") for k in ("title", "summary")))
        url = (s.get("url") or "").lower()
        if any(n in text for n in names) or any(d and d in url for d in domains):
            out.append(dict(id=s["id"], week=s["week"], title=s["title"], url=s.get("url"), country=s.get("country")))
            if len(out) >= limit:
                break
    return out


def options():
    """Cho bộ lọc lịch cá nhân: {"*": tất cả, id: tên}."""
    try:
        with closing(connect()) as db:
            rows = db.execute("SELECT id, name FROM watch_targets ORDER BY lower(name)").fetchall()
    except store.DatabaseError:
        rows = []
    return {"*": "Tất cả đối tượng theo dõi", **{r["id"]: r["name"] for r in rows}}


def watch_week(stamp):
    """Tuần báo cáo của một sự kiện: lượt thứ Hai 06:00 thuộc tuần trước (gửi cùng báo cáo của tuần đó)."""
    moment = datetime.fromisoformat(stamp).astimezone(VN) - timedelta(days=1)
    return moment.date() - timedelta(days=moment.weekday())


def events_for_week(week, ids):
    """Sự kiện của tuần báo cáo `week` (thứ Ba tuần đó đến hết thứ Hai tuần sau, giờ VN) cho các đối tượng `ids`."""
    monday = date.fromisoformat(str(week))
    start = datetime.combine(monday + timedelta(days=1), datetime.min.time(), VN)
    end = start + timedelta(days=7)
    with closing(connect()) as db:
        where, args = "WHERE e.detected_at>=? AND e.detected_at<?", [start.isoformat(), end.isoformat()]
        if ids and "*" not in ids:
            where += f" AND e.target_id IN ({','.join('?' * len(ids))})"
            args += list(ids)
        return list(reversed(_events(db, where, tuple(args), limit=200)))


# ---------------------------------------------------------------- Excel
COLUMNS = ("Tên", "Tên gọi khác", "Quốc gia", "Phạm vi", "Link", "Ghi chú")


def template(rows=None):
    from openpyxl import Workbook
    from openpyxl.styles import Font

    book = Workbook()
    sheet = book.active
    sheet.title = "Theo dõi"
    sheet.append(COLUMNS)
    for cell in sheet[1]:
        cell.font = Font(bold=True)
    for row in rows or []:
        sheet.append(row)
    for col, width in zip("ABCDEF", (34, 30, 16, 26, 60, 40)):
        sheet.column_dimensions[col].width = width
    guide = book.create_sheet("Hướng dẫn")
    for line in ("Mỗi dòng là một link. Các dòng cùng Tên được gộp thành một đối tượng.",
                 "Tên gọi khác: cách nhau bằng dấu phẩy (dùng để tìm tin trong kho nhắc tới đối tượng).",
                 "Phạm vi: " + ", ".join(scope_names().values()) + ", cách nhau bằng dấu phẩy (để trống là mọi phạm vi).",
                 "Loại link (website, Facebook, TikTok…) do hệ thống tự nhận."):
        guide.append([line])
    guide.column_dimensions["A"].width = 100
    out = BytesIO()
    book.save(out)
    return out.getvalue()


def import_excel(payload, now=None):
    """Thêm hoặc bổ sung đối tượng từ Excel. Đối tượng đã có (cùng tên) chỉ được thêm link mới, không mất link cũ."""
    from url_blocklist import open_excel

    groups, problems = {}, []
    with open_excel(payload) as book:
        sheet = book.worksheets[0]
        head = [str(c.value or "").strip().casefold() for c in next(sheet.iter_rows(max_row=1))]
        index = {name: head.index(name.casefold()) for name in COLUMNS if name.casefold() in head}
        if "Tên" not in index or "Link" not in index:
            raise ValueError("Tệp cần có cột “Tên” và “Link” ở dòng đầu (tải file mẫu để xem).")
        for number, row in enumerate(sheet.iter_rows(min_row=2), start=2):
            cell = lambda name: row[index[name]] if name in index and index[name] < len(row) else None
            value = lambda name: str((cell(name).value if cell(name) is not None else "") or "").strip()
            name = value("Tên")
            link_cell = cell("Link")
            link = ((link_cell.hyperlink.target if link_cell is not None and link_cell.hyperlink else None)
                    or value("Link"))
            if not name and not link:
                continue
            if not name:
                problems.append(f"Dòng {number}: thiếu tên.")
                continue
            g = groups.setdefault(name.casefold(), dict(name=name, aliases=[], country="", scopes=[], note="", links=[]))
            g["aliases"] += [a.strip() for a in re.split(r"[;,]", value("Tên gọi khác")) if a.strip()]
            g["country"] = g["country"] or value("Quốc gia")
            g["scopes"] += [s.strip() for s in re.split(r"[;,]", value("Phạm vi")) if s.strip()]
            g["note"] = g["note"] or value("Ghi chú")
            if link:
                g["links"].append(dict(url=link))
    if not groups:
        raise ValueError("Tệp Excel chưa có dòng nào để nhập.")
    created = updated = links_added = 0
    stamp = now_iso(now)
    for g in groups.values():
        try:
            clean_links = []
            for link in g["links"]:
                try:
                    clean_links += _link_rows([link])
                except ValueError as exc:
                    problems.append(f"{g['name']}: {exc}")
            with closing(connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT id FROM watch_targets WHERE lower(name)=lower(?)", (g["name"],)).fetchone()
                if row is None:
                    if db.execute("SELECT COUNT(*) FROM watch_targets").fetchone()[0] >= MAX_TARGETS:
                        raise ValueError(f"danh sách đã đủ {MAX_TARGETS} đối tượng")
                    target_id = uuid4().hex
                    db.execute("INSERT INTO watch_targets VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)",
                               (target_id, _clean(g["name"], 120, "Tên", True),
                                json.dumps(_aliases(list(dict.fromkeys(g["aliases"]))), ensure_ascii=False),
                                _clean(g["country"], 60, "Quốc gia"), json.dumps(_scopes(g["scopes"]), ensure_ascii=False),
                                _clean(g["note"], 500, "Ghi chú"), stamp, stamp))
                    created += 1
                else:
                    target_id = row["id"]
                    updated += 1
                links_added += _replace_links(db, target_id, clean_links, stamp, keep_others=True)
        except ValueError as exc:
            problems.append(f"{g['name']}: {exc}")
    return dict(created=created, updated=updated, links=links_added, problems=problems[:30])


# ---------------------------------------------------------------- tải và đọc website
BOT = re.compile(r"cf-challenge|challenge-platform|cf-browser-verification|Just a moment\.\.\.|Attention Required|"
                 r"g-recaptcha|h-captcha|verify you are human|xác minh bạn là con người", re.I)
LOGIN = re.compile(r"<input[^>]+type=[\"']?password", re.I)
PHONE = re.compile(r"(?<!\d)(?:\+?84|0)\d{1,3}[ .-]?\d{3,4}[ .-]?\d{3,4}(?!\d)|(?<!\d)1[89]00[ .-]?\d{3,4}(?:[ .-]?\d{2,4})?(?!\d)")
AMOUNT = re.compile(r"(?<![\d.,])\d{1,3}(?:[.,]\d{3})+(?![\d,])(?:\s*(?:đ|đồng|vnđ|vnd|₫)\b|\s*₫)?"
                    r"|(?<![\d.,])\d+(?:[.,]\d+)?\s*(?:triệu|tr|nghìn|ngàn)\s*(?:đồng|đ)?(?!\w)"
                    r"|(?<![\d.,])\d+(?:[.,]\d{3})*\s*(?:đ|đồng|vnđ|vnd|₫)(?!\w)", re.I)
UNIT = re.compile(r"đ\b|đồng|vnđ|vnd|₫|triệu|nghìn|ngàn|\bprice|giá|chi phí|phí", re.I)


class _Page(HTMLParser):
    """Gom chữ theo khối và các bảng (ô, colspan, th) của một trang; bỏ script/style/nav/header/footer."""
    BLOCK = {"p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "br", "td", "th",
             "table", "ul", "ol", "dd", "dt", "figcaption", "blockquote"}
    SKIP = {"script", "style", "noscript", "svg", "nav", "header", "footer", "form", "select", "button", "iframe"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.lines, self.blocks, self.buf, self.skip = [], [], [], 0
        self.tables, self.stack, self.heading = [], [], ""
        self.in_heading, self.title, self.in_title = False, "", False

    def flush(self):
        text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
        if text:
            self.lines.append(text)
            self.blocks.append((text, self.heading if not self.in_heading else ""))
        self.buf = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
            return
        if tag == "title":
            self.in_title = True
        if self.skip:
            return
        if tag in self.BLOCK:
            self.flush()
        if tag in ("h1", "h2", "h3", "h4"):
            self.in_heading, self.heading = True, ""
        if tag == "table":
            caption = self.heading if len(self.heading) <= 90 and not self.heading.rstrip().endswith(":") else ""
            self.stack.append(dict(caption=caption, rows=[]))
        elif tag == "tr" and self.stack:
            self.stack[-1]["rows"].append([])
        elif tag in ("td", "th") and self.stack and self.stack[-1]["rows"]:
            attrs = dict(attrs)
            number = lambda v: max(1, min(int(v) if str(v or "").isdigit() else 1, 20))
            self.stack[-1]["rows"][-1].append(dict(text="", span=number(attrs.get("colspan")),
                                                   rows=number(attrs.get("rowspan")), th=tag == "th"))

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skip = max(0, self.skip - 1)
            return
        if tag == "title":
            self.in_title = False
        if self.skip:
            return
        if tag in self.BLOCK:
            self.flush()
        if tag in ("h1", "h2", "h3", "h4"):
            self.in_heading = False
        if tag == "table" and self.stack:
            self.tables.append(self.stack.pop())

    def handle_data(self, text):
        if self.in_title:
            self.title += text
        if self.skip:
            return
        self.buf.append(text)
        if self.in_heading:
            self.heading = re.sub(r"\s+", " ", self.heading + text).strip()[:120]
        if self.stack and self.stack[-1]["rows"] and self.stack[-1]["rows"][-1]:
            cell = self.stack[-1]["rows"][-1][-1]
            cell["text"] = re.sub(r"\s+", " ", cell["text"] + " " + text).strip()


def _is_amount(text):
    text = text.strip()
    return bool(re.fullmatch(r"\d{1,3}(?:[.,]\d{3}){1,3}(?:\s*(?:đ|đồng|vnđ|vnd|₫))?|\d+(?:[.,]\d+)?\s*(?:triệu|tr)(?:\s*đồng)?",
                             text, re.I)) and not PHONE.fullmatch(text)


def table_prices(tables):
    """{“Bảng · cột · dòng”: “43,080,000”} từ các bảng có ô số tiền. Số giữ nguyên văn như trên trang."""
    out = {}
    for t in tables:
        grid, pending = [], {}  # pending: cột -> [chữ, số dòng còn lại] của ô rowspan
        for row in t["rows"]:
            cells, queue, col = [], list(row), 0
            while queue or col in pending:
                if col in pending:
                    text, left = pending[col]
                    cells.append(text)
                    if left <= 1:
                        del pending[col]
                    else:
                        pending[col][1] = left - 1
                    col += 1
                    continue
                c = queue.pop(0)
                for _ in range(c["span"]):
                    if c.get("rows", 1) > 1:
                        pending[col] = [c["text"], c["rows"] - 1]
                    cells.append(c["text"])
                    col += 1
            if any(cells):
                grid.append(cells)
        first_data = next((i for i, row in enumerate(grid) if any(_is_amount(c) for c in row[1:])), None)
        if first_data is None:
            continue
        headers = grid[:first_data]
        caption = t["caption"]
        unit_hint = any(UNIT.search(" ".join(r)) for r in headers) or UNIT.search(caption or "")
        # Dòng tiêu đề đọc từ trên xuống như cây, dừng ở dòng chi tiết nhất (có hơn một chữ và không còn hai cột
        # liền nhau trùng chữ). Bảng xoay ngang như HFH có hàng chục dòng mô tả trước dòng giá; các dòng đó nằm sau
        # dòng tên gói nên không vào khóa. Dòng gộp cả hàng (vd. “Gói thai sản 12 tuần” của Tâm Anh) vẫn giữ (04/12/2026)
        kept = []
        for h in headers:
            values = h[1:]
            kept.append(h)
            if len({c for c in values if c}) > 1 and all(a != b for a, b in zip(values, values[1:]) if a and b):
                break
        headers = kept
        for row in grid[first_data:]:
            label = row[0]
            for j, cell in enumerate(row[1:], start=1):
                if not _is_amount(cell) or (not unit_hint and not UNIT.search(cell) and len(re.sub(r"\D", "", cell)) < 6):
                    continue
                parts = [caption, *[h[j] for h in headers if j < len(h) and len(h[j]) <= 60], label]
                key = " · ".join(dict.fromkeys(p for p in parts if p))[:220]
                out.setdefault(key, cell)
    return out


def block_prices(blocks):
    """Giá nằm trong các khối chữ (không phải bảng): một khối chỉ có số tiền, nhãn là 1–2 khối ngắn ngay trước nó."""
    out = {}
    for i, (text, heading) in enumerate(blocks):
        tail = re.fullmatch(r"(.{3,70}?)[\s:–-]+(\d{1,3}(?:[.,]\d{3}){2,3}(?:\s*(?:đ|đồng|vnđ|vnd|₫))?)", text, re.I)
        if tail and not _is_amount(tail.group(1)) and not PHONE.search(tail.group(2)):
            # “Phòng Tiêu Chuẩn 45,000,000”: nhãn và số trong cùng một khối (FV, 04/12/2026)
            key = " · ".join(dict.fromkeys(p for p in (heading, tail.group(1).strip()) if p))[:220]
            out.setdefault(key, tail.group(2))
            continue
        if not _is_amount(text) or len(re.sub(r"\D", "", text)) < 6:
            continue
        labels = []
        for prev, _ in reversed(blocks[max(0, i - 2):i]):
            if _is_amount(prev) or len(prev) > 70:
                break
            labels.insert(0, prev)
        if labels:
            key = " · ".join(dict.fromkeys(p for p in (heading, *labels) if p))[:220]
            out.setdefault(key, text)
    return out


def offer_lines(lines):
    """Câu có số tiền (bỏ số điện thoại), ngoài bảng: giá nêu trong chữ, ưu đãi."""
    out = []
    for line in lines:
        if len(line) > 400:
            continue
        cleaned = PHONE.sub(" ", line)
        money = [m.group(0) for m in AMOUNT.finditer(cleaned)]
        if any(re.search(r"đ|₫|vnd|triệu|nghìn|ngàn", m, re.I) for m in money) or PROMO.search(cleaned):
            out.append(line)
    return list(dict.fromkeys(out))[:150]


def _decode(raw, header_charset):
    charset = header_charset
    if not charset:
        m = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", raw[:4000], re.I)
        charset = m.group(1).decode("ascii", "ignore") if m else None
    for enc in [c for c in (charset, "utf-8") if c]:
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def fetch(url, timeout=30):
    """(mã trả về, link cuối, html). Không thử vượt chặn bot, không đăng nhập."""
    import url_blocklist

    url_blocklist.require_allowed(url)
    request = Request(url, headers={"User-Agent": AGENT, "Accept-Language": "vi,en;q=0.8", "Accept": "text/html,*/*"})
    try:
        with urlopen(request, timeout=timeout) as res:
            raw = res.read(6_000_001)
            if len(raw) > 6_000_000:
                raise ValueError("trang lớn hơn 6 MB")
            return res.status, res.geturl(), _decode(raw, res.headers.get_content_charset())
    except HTTPError as exc:
        body = exc.read(200_000) if exc.fp else b""
        return exc.code, url, _decode(body, None)


def robots_allows(url):
    parts = urlsplit(url)
    try:
        status, _, text = fetch(f"{parts.scheme}://{parts.netloc}/robots.txt", timeout=15)
    except (OSError, ValueError):
        return True
    if status != 200 or "<html" in text[:500].lower():
        return True
    parser = urllib.robotparser.RobotFileParser()
    parser.parse(text.split("\n"))
    return parser.can_fetch(AGENT, url)


def read_website(url, fetcher=None, robots=None):
    """Thử lấy một trang. Trả dict(level, reason, content|None)."""
    if not (robots or robots_allows)(url):
        return dict(level="blocked", reason="Website không cho phép máy đọc trang này (robots.txt).", content=None)
    try:
        status, final, html = (fetcher or fetch)(url)
    except (URLError, OSError, ValueError) as exc:
        return dict(level="blocked", reason=f"Không mở được: {str(getattr(exc, 'reason', exc))[:120]}", content=None)
    if status in (401, 403, 429, 503) and BOT.search(html[:30000]):
        return dict(level="blocked", reason=f"Bị chặn bot (mã {status}). Không vượt CAPTCHA.", content=None)
    if status == 404 or status == 410:
        return dict(level="blocked", reason="Trang không còn (mã 404).", content=None)
    if status >= 400:
        return dict(level="blocked", reason=f"Website trả về mã {status}.", content=None)
    if BOT.search(html[:30000]):
        return dict(level="blocked", reason="Trang trả về màn hình kiểm tra chống bot.", content=None)
    page = _Page()
    try:
        page.feed(html)
        page.close()
    except Exception:  # HTMLParser không ném lỗi cú pháp, phòng trường hợp lạ
        pass
    lines = [l for l in dict.fromkeys(page.lines) if len(l) >= 3]
    text_len = sum(len(l) for l in lines)
    if LOGIN.search(html) and text_len < 1500:
        return dict(level="blocked", reason="Trang yêu cầu đăng nhập.", content=None)
    if text_len < 400:
        reason = ("Trang dựng bằng JavaScript, gần như không có chữ khi tải trực tiếp."
                  if "__NEXT_DATA__" in html or "__NUXT__" in html or len(html) > 20000 else "Trang gần như không có chữ.")
        return dict(level="blocked", reason=reason, content=None)
    prices = table_prices(page.tables)
    for key, value in block_prices(page.blocks).items():
        if value not in prices.values():
            prices.setdefault(key, value)
    prices = dedupe_prices(prices)
    offers = offer_lines(lines)
    images = len(re.findall(r"<img\b", html, re.I))
    content = dict(title=re.sub(r"\s+", " ", unescape(page.title)).strip()[:200], final_url=final,
                   prices=prices, offers=offers, lines=[l for l in lines if len(l) >= 30][:800])
    if prices:
        level, reason = "full", f"Đọc được {len(prices)} mức giá và {len(offers)} câu nêu số tiền."
    elif offers:
        level, reason = "full", f"Không có bảng giá; đọc được {len(offers)} câu nêu số tiền hoặc ưu đãi."
    else:
        level = "partial"
        reason = ("Mở được nhưng không thấy giá dạng chữ; giá có thể nằm trong ảnh, chỉ theo dõi được nội dung mới."
                  if images > 10 else "Mở được nhưng không thấy giá; chỉ theo dõi được nội dung mới.")
    return dict(level=level, reason=reason, content=content)


def dedupe_prices(prices):
    """Drop “Mục · khóa” when “khóa” has the same price: a page repeating its table under a section heading (W4)."""
    folded = {k.casefold(): v for k, v in prices.items()}
    out = {}
    for key, value in prices.items():
        parts = key.split(" · ")
        if any(folded.get(" · ".join(parts[i:]).casefold()) == value for i in range(1, len(parts))):
            continue
        out[key] = value
    return out


def website_events(before, after, scopes=None):
    """So hai bản chụp website: [(kind, title, before, after)]. Lần đầu (before None) không sinh sự kiện.
    `scopes`: dòng chữ mới chỉ thành “Nội dung mới” khi thuộc phạm vi của đối tượng (W1, 08/12/2026)."""
    if not before:
        return []
    out = []
    old_p, new_p = dedupe_prices(before.get("prices") or {}), dedupe_prices(after.get("prices") or {})
    for key, value in new_p.items():
        if key in old_p and old_p[key] != value:
            out.append(("price_changed", key, old_p[key], value))
        elif key not in old_p:
            out.append(("price_added", key, "", value))
    removed = [k for k in old_p if k not in new_p]
    if removed and len(removed) < max(3, len(old_p) // 2):
        out += [("price_removed", k, old_p[k], "") for k in removed]
    elif removed:
        out.append(("page_changed", "Bảng giá trên trang đổi cấu trúc", f"{len(old_p)} mức giá", f"{len(new_p)} mức giá"))
    old_o = set(before.get("offers") or [])
    out += [("offer_new", line[:200], "", line) for line in (after.get("offers") or []) if line not in old_o][:5]
    old_l, new_l = set(before.get("lines") or []), after.get("lines") or []
    fresh = [l for l in new_l if l not in old_l and l not in set(after.get("offers") or [])]
    if new_l and len(fresh) > max(8, len(new_l) * 0.4):
        out.append(("page_changed", "Nội dung trang đổi nhiều (có thể đổi giao diện)", f"{len(old_l)} đoạn", f"{len(new_l)} đoạn"))
    else:
        if scopes is not None:
            fresh = [line for line in fresh if relevant(line, scopes)]
        out += [("content_new", line[:200], "", line) for line in fresh[:3]]
    return out


# ---------------------------------------------------------------- mạng xã hội qua Apify
def relevant(text, scopes):
    # So khớp giữ dấu: bỏ dấu làm “tặng” khớp “tăng”, “ở cữ” khớp chữ khác (04/12/2026)
    lowered = str(text or "").casefold()
    return any(term in lowered for scope in scopes for term in SCOPE_TERMS.get(scope, ()))


def clean_post_text(value):
    text = re.sub(r"([0-9#*])\ufe0f?\u20e3", r"\1", value or "")
    return re.sub(r"\s+", " ", SOCIAL_ICONS.sub(" ", text)).strip()


def _post(item, platform):
    if platform == "facebook":
        text, url = item.get("text") or "", item.get("url") or item.get("postUrl") or ""
        stamp = item.get("time") or item.get("timestamp")
        page = (item.get("facebookUrl") or item.get("pageUrl") or item.get("inputUrl") or "")
    else:
        text, url, stamp = item.get("text") or "", item.get("webVideoUrl") or "", item.get("createTimeISO")
        page = "https://www.tiktok.com/@" + ((item.get("authorMeta") or {}).get("name") or "")
    if isinstance(stamp, (int, float)):
        stamp = datetime.fromtimestamp(stamp, timezone.utc).isoformat()
    return dict(text=clean_post_text(text)[:600], url=url.split("?")[0] if platform == "tiktok" else url,
                time=stamp, page=page)


def _page_key(url):
    try:
        return classify(url)["url"].lower()
    except ValueError:
        return url.lower()


def fetch_social(links, env, fetch_json=None, log=print):
    """{link_id: [post]} cho các link Facebook/TikTok. Một lượt Apify cho mỗi nền tảng, có trần chi phí."""
    import apify_sources as A

    def http(url, data=None, headers=None, timeout=30):
        return urlopen(Request(url, data=data, headers=headers or {}), timeout=timeout).read()

    fetch_json = fetch_json or http
    token_env = env.get("BC53_WATCH_APIFY_TOKEN_ENV") or WATCH_TOKEN_ENV
    token = env.get(token_env)
    out, notes = {}, []
    if not token:
        return out, [f"Thiếu {token_env} trong .env: bỏ qua mạng xã hội."]
    plans = (("facebook", "apify~facebook-posts-scraper",
              lambda urls: {"startUrls": [{"url": u} for u in urls], "resultsLimit": 10}, 0.04),
             ("tiktok", "clockworks~free-tiktok-scraper",
              lambda urls: {"profiles": [u.rstrip("/").split("@")[-1] for u in urls], "resultsPerPage": 8,
                            "profileScrapeSections": ["videos"], "commentsPerPost": 0}, 0.03))
    for platform, actor, payload, per_link in plans:
        mine = [l for l in links if l["kind"] == platform]
        if not mine:
            continue
        cap = min(1.0, 0.05 + per_link * len(mine))
        try:
            with A.account_slot(token):
                A.check_budget(token, fetch_json, env)
                items = A.run_actor(actor, payload([l["url"] for l in mine]), token, fetch_json, cap, timeout=600)
        except (ValueError, OSError) as exc:
            notes.append(f"{platform}: {str(exc)[:160]}")
            continue
        by_page = {_page_key(l["url"]): l["id"] for l in mine}
        for item in items:
            post = _post(item, platform)
            key = _page_key(post["page"]) if post["page"] else ""
            link_id = by_page.get(key) or (by_page[next(iter(by_page))] if len(by_page) == 1 else None)
            if link_id is None:  # tên trang khác chữ hoa/thường hoặc link trang con: ghép theo đoạn cuối
                tail = key.rstrip("/").split("/")[-1]
                link_id = next((v for k, v in by_page.items() if k.rstrip("/").split("/")[-1] == tail), None)
            if link_id and post["url"]:
                out.setdefault(link_id, []).append(post)
        log(f"{platform}: {len(items)} bài cho {len(mine)} link (trần {cap:.2f} USD)")
    return out, notes


def web_url(value):
    """Return a usable HTTP(S) link without changing the stored source URL."""
    if not isinstance(value, str) or re.search(r"[\x00-\x20\x7f\\\ud800-\udfff\ufffe\uffff]", value):
        return ""
    try:
        parts = urlsplit(value)
    except ValueError:
        return ""
    return value if parts.scheme in ("http", "https") and parts.hostname else ""


def _post_key(url):
    if not web_url(url):
        return ""
    try:
        return classify(url)["url"]
    except ValueError:
        return ""


def _post_time(value):
    try:
        posted = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None
    return posted if posted.tzinfo is not None else None


def post_fingerprint(text):
    """The first 80 letters and digits of a post, without accents or icons: same post under another link (W2)."""
    return re.sub(r"[^0-9a-z]", "", fold(clean_post_text(text)))[:80]


def post_events(before, posts, scopes, now, announced=()):
    """Keep relevant, recent posts that have not appeared in a snapshot or in recent alerts.
    `announced`: urls, or (url, title) pairs of recent alerts; a post is matched by link or by its first words."""
    pairs = [a if isinstance(a, (tuple, list)) else (a, "") for a in announced]
    seen = {_post_key(url) for url, _ in pairs}
    seen.update(_post_key(p["url"]) for p in (before or {}).get("posts") or [])
    texts = {post_fingerprint(t) for _, t in pairs if t}
    texts.update(post_fingerprint(p.get("text")) for p in (before or {}).get("posts") or [])
    texts.discard("")
    cutoff = now - timedelta(days=POST_DAYS)
    out = []
    for p in posts:
        key, when = _post_key(p["url"]), _post_time(p["time"])
        mark = post_fingerprint(p["text"])
        if not key or key in seen or (len(mark) >= 30 and mark in texts) or when is None or not cutoff <= when <= now:
            continue
        if p.get("relevant"):
            offer = bool(PROMO.search(p["text"]) or offer_lines([PHONE.sub(" ", p["text"])[:400]]))
            out.append(("offer_new" if offer else "post_new", p["text"][:200] or "(bài không có chữ)", "", "", p["url"]))
            seen.add(key)
            texts.add(mark)
    return out


# ---------------------------------------------------------------- Lịch theo dõi
def _env():
    env = dict(os.environ)
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").split("\n"):
            key, sep, value = line.partition("=")
            if sep and key.strip() and not key.lstrip().startswith("#"):
                env.setdefault(key.strip(), value.strip().strip('"'))
    return env


def _last_snapshot(db, link_id):
    row = db.execute("SELECT content FROM watch_snapshots WHERE link_id=? ORDER BY fetched_at DESC LIMIT 1",
                     (link_id,)).fetchone()
    return json.loads(row["content"]) if row else None


def _save(db, link, content, events, stamp, run_id):
    digest = hashlib.sha256(json.dumps(content, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    db.execute("INSERT INTO watch_snapshots VALUES (?, ?, ?, ?) ON CONFLICT(link_id, fetched_at) DO UPDATE SET "
               "digest=excluded.digest, content=excluded.content",
               (link["id"], stamp, digest, json.dumps(content, ensure_ascii=False)))
    # giữ 8 bản chụp gần nhất mỗi link
    db.execute("DELETE FROM watch_snapshots WHERE link_id=? AND fetched_at NOT IN (SELECT fetched_at FROM watch_snapshots "
               "WHERE link_id=? ORDER BY fetched_at DESC LIMIT 8)", (link["id"], link["id"]))
    post_times = {post["url"]: post["time"] for post in content.get("posts") or []}
    for kind, title, before, after, *url in events:  # sự kiện bài đăng mang link bài ở phần tử thứ năm
        url = url[0] if url else link["url"]
        event_id = uuid4().hex
        db.execute(f"INSERT INTO watch_events ({EVENT_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, {NEXT_SEQ})",
                   (event_id, link["target_id"], link["id"], kind, title, before, after, url, stamp, run_id))
        if published := post_times.get(url):
            db.execute("INSERT INTO watch_event_publications VALUES (?, ?)", (event_id, published))


def check_link(link_id, now=None, fetcher=None, robots=None):
    """Thử lại một link website ngay (nút “Kiểm tra lại”); không sinh sự kiện, chỉ cập nhật mức lấy dữ liệu."""
    with closing(connect()) as db:
        link = db.execute("SELECT * FROM watch_links WHERE id=?", (link_id,)).fetchone()
    if link is None:
        raise FileNotFoundError(link_id)
    if link["kind"] != "website":
        info = classify(link["url"])
        level = "pending" if link["kind"] in MONITORED and not info["warning"] else "unsupported"
        reason = ("Mạng xã hội được kiểm ở lượt Lịch theo dõi (tốn chi phí Apify)." if level == "pending"
                  else info["warning"])
        result = dict(level=level, reason=reason)
    else:
        result = read_website(link["url"], fetcher, robots)
    with closing(connect()) as db, db:
        db.execute("UPDATE watch_links SET level=?, reason=?, last_checked=? WHERE id=?",
                   (result["level"], result["reason"], now_iso(now), link_id))
    return dict(level=result["level"], level_label=LEVELS[result["level"]], reason=result["reason"])


def run(target_id=None, social=True, now=None, fetcher=None, robots=None, social_fetch=None, log=print):
    """Một lượt Lịch theo dõi: mọi link đang theo dõi của các đối tượng đang bật."""
    now = (now or datetime.now(VN)).astimezone(VN)
    stamp, run_id = now_iso(now), uuid4().hex
    summary = dict(websites=0, social=0, events=0, errors=0, notes=[])
    with closing(connect()) as db, db:
        db.execute("INSERT INTO watch_runs VALUES (?, ?, NULL, 'running', '{}')", (run_id, stamp))
        query = ("SELECT l.*, t.scopes FROM watch_links l JOIN watch_targets t ON t.id=l.target_id "
                 "WHERE t.active=1 AND l.kind IN ('website','facebook','tiktok') AND l.level<>'unsupported'")
        args = ()
        if target_id:
            query += " AND t.id=?"
            args = (target_id,)
        links = [dict(r) for r in db.execute(query, args)]
    for link in [l for l in links if l["kind"] == "website"]:
        result = read_website(link["url"], fetcher, robots)
        summary["websites"] += 1
        with closing(connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if result["content"] is None:
                failures = link["failures"] + 1
                summary["errors"] += 1
                level = result["level"] if failures >= 2 or link["level"] == "pending" else link["level"]
                db.execute("UPDATE watch_links SET level=?, reason=?, failures=?, last_checked=? WHERE id=?",
                           (level, result["reason"], failures, stamp, link["id"]))
                if failures == 2:
                    _save_event_only(db, link, "link_error", result["reason"], stamp, run_id)
            if result["content"] is None:
                log(f"{link['url']}: {LEVELS[level]}, {result['reason']}")
                continue
            before = _last_snapshot(db, link["id"])
            scopes = [c for v in json.loads(link["scopes"] or "[]") for c in LEGACY_SCOPES.get(v, (v,))]
            events = website_events(before, result["content"], scopes)
            _save(db, link, result["content"], events, stamp, run_id)
            db.execute("UPDATE watch_links SET level=?, reason=?, failures=0, last_checked=? WHERE id=?",
                       (result["level"], result["reason"], stamp, link["id"]))
            summary["events"] += len(events)
        log(f"{link['url']}: {LEVELS[result['level']]}, {len(events)} thay đổi")
    social_links = [l for l in links if l["kind"] in ("facebook", "tiktok")]
    if social and social_links:
        posts, notes = (social_fetch or (lambda ls: fetch_social(ls, _env(), log=log)))(social_links)
        summary["notes"] += notes
        for link in social_links:
            found = posts.get(link["id"])
            summary["social"] += 1
            with closing(connect()) as db, db:
                db.execute("BEGIN IMMEDIATE")
                if not found:
                    reason = (notes[0] if notes else "Lượt chạy không trả về bài nào (tài khoản riêng tư, sai tên hoặc ngừng đăng).")
                    failures = link["failures"] + (0 if notes else 1)
                    level = "blocked" if failures >= 2 or (link["level"] == "pending" and not notes) else link["level"]
                    db.execute("UPDATE watch_links SET level=?, reason=?, failures=?, last_checked=? WHERE id=?",
                               (level, reason, failures, stamp, link["id"]))
                    summary["errors"] += 0 if notes else 1
                    continue
                scopes = [c for v in json.loads(link["scopes"]) for c in LEGACY_SCOPES.get(v, (v,))]
                dated = []
                for p in found:
                    posted = _post_time(p["time"])
                    if posted is not None and posted <= now and web_url(p["url"]):
                        dated.append(dict(p, time=posted.astimezone(VN).isoformat(), relevant=relevant(p["text"], scopes)))
                newest = max((p["time"] for p in dated), default="")
                before = _last_snapshot(db, link["id"])
                since = now_iso(now - timedelta(days=POST_DAYS))
                announced = [(row["url"], row["title"]) for row in db.execute(
                    "SELECT url, title FROM watch_events WHERE target_id=? AND detected_at>=? "
                    "AND (kind='post_new' OR (kind='offer_new' AND after=''))", (link["target_id"], since))]
                events = post_events(before, dated, scopes, now, announced)
                content = dict(posts=sorted(dated, key=lambda p: p["time"], reverse=True)[:20])
                _save(db, link, content, events, stamp, run_id)
                rel = sum(p["relevant"] for p in dated)
                stale = newest and newest[:10] < str((now - timedelta(days=60)).date())
                level, reason = ("partial", f"Bài mới nhất {newest[:10]}: tài khoản ít đăng.") if stale else \
                    ("full", f"Lấy được {len(found)} bài, {rel} bài thuộc phạm vi.")
                if len(dated) < len(found):
                    level = "partial"
                    reason += f" Bỏ {len(found) - len(dated)} bài có ngày đăng hoặc liên kết không hợp lệ."
                    summary["errors"] += 1
                db.execute("UPDATE watch_links SET level=?, reason=?, failures=0, last_checked=? WHERE id=?",
                           (level, reason, stamp, link["id"]))
                summary["events"] += len(events)
    elif social_links:
        summary["notes"].append("Lượt này không chạy mạng xã hội.")
    status = "ok" if not summary["errors"] else "partial"
    with closing(connect()) as db, db:
        db.execute("UPDATE watch_runs SET finished_at=?, status=?, summary=? WHERE id=?",
                   (now_iso(), status, json.dumps(summary, ensure_ascii=False), run_id))
    return dict(summary, run_id=run_id, status=status)


def _save_event_only(db, link, kind, title, stamp, run_id):
    db.execute(f"INSERT INTO watch_events ({EVENT_COLUMNS}) VALUES (?, ?, ?, ?, ?, '', '', ?, ?, ?, {NEXT_SEQ})",
               (uuid4().hex, link["target_id"], link["id"], kind, title, link["url"], stamp, run_id))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--no-social", action="store_true")
    r.add_argument("--target")
    r.add_argument("--build-report", action="store_true", help="Dựng báo cáo để Lịch riêng đọc kết quả đã sàng lọc.")
    r.add_argument("--send-report", action="store_true", help="Dựng và gửi báo cáo sau lượt theo dõi đầy đủ.")
    sub.add_parser("check").add_argument("link_id")
    sub.add_parser("import").add_argument("file", type=Path)
    sub.add_parser("template").add_argument("out", type=Path)
    args = parser.parse_args(argv)
    if args.cmd == "run":
        build_report = args.build_report or args.send_report
        if build_report and (args.target or args.no_social):
            parser.error("Dựng báo cáo yêu cầu một lượt theo dõi đầy đủ.")
        LOGS.mkdir(parents=True, exist_ok=True)
        log_path = LOGS / f"watch-{datetime.now(VN):%Y-%m-%d}.log"
        with log_path.open("a", encoding="utf-8") as handle:
            def log(line):
                print(line)
                handle.write(line + "\n")
            log(f"START {now_iso()}")
            result = run(args.target, social=not args.no_social, log=log)
            log(f"DONE {now_iso()} {json.dumps(result, ensure_ascii=False)}")
            if result["status"] not in ("ok", "partial"):
                return 1
            if build_report:
                import watch_report

                run_id = result["run_id"]
                watch_report.build(run_id)
                log(f"REPORT BUILT {run_id}")
                if args.send_report:
                    sent = watch_report.send(run_id)
                    log(f"REPORT MAIL {run_id} {json.dumps(sent)}")
                    return int(bool(sent.get("failed") or sent.get("unknown")))
        return 0
    if args.cmd == "check":
        print(json.dumps(check_link(args.link_id), ensure_ascii=False))
    elif args.cmd == "import":
        print(json.dumps(import_excel(args.file.read_bytes()), ensure_ascii=False, indent=1))
    elif args.cmd == "template":
        args.out.write_bytes(template())
    return 0


if __name__ == "__main__":
    sys.exit(main())
