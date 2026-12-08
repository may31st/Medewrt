"""Admin decisions on individual flags, versioned by the report shown on the dashboard."""
from collections import defaultdict
from contextlib import closing
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import re
import store
from urllib.parse import urlsplit

import countries
import dashboard_data as data
from baseline import evidence_for


GROUPS = {
    "scope": ("Phạm vi", r"phạm vi|ngoài chủ đề|ngoài phạm"),
    "verification": ("Kiểm chứng nội dung", r"kiểm chứng|đối chiếu|mâu thuẫn|số liệu|số tiền|căn cứ|thiếu bằng chứng|không được hỗ trợ"),
    "summary": ("Tiêu đề và tóm tắt", r"tóm tắt|tiêu đề|trích đoạn"),
    "source": ("Nguồn và quốc gia", r"quốc gia|địa danh|nguồn|đường dẫn"),
    "duplicate": ("Tin trùng hoặc lặp", r"trùng|lặp|đã nêu|kỳ trước"),
    "promotion": ("Quảng bá", r"quảng bá|quảng cáo"),
    "score": ("Điểm xếp hạng", r"xếp hạng|điểm hữu ích"),
}
# 08/12/2026: the exact flags the pipeline writes (weekly_report.py, scope_routing.py, baseline.py), checked in order
# against the start of the reason. The GROUPS patterns above are only the fallback for older or unknown wording: they
# put "Trích dẫn không khớp nguồn" under sources (the word "nguồn") and the SEO, same-event and field checks under "Khác".
KNOWN_FLAGS = (
    (r"Chưa xác định quốc gia|Chưa có ngày đăng|Chỉ có tiêu đề", "source", "collect"),
    (r"Cần rà phạm vi|Phạm vi chưa chắc|Chưa xác định (được )?phạm vi", "scope", "screen"),
    (r"Nghi quảng cáo trá hình|Bài SEO theo khuôn", "promotion", "screen"),
    (r"Nội dung kiêng cữ dân gian", "score", "screen"),
    (r"Trích dẫn không khớp nguồn|Có con số không thấy trong nguồn|Các nguồn nêu giá trị khác nhau|Nguồn mâu thuẫn"
     r"|Chưa xác minh được giá trị mâu thuẫn|(Tóm tắt|Tiêu đề|Thông số|Phản hồi) chưa được xác minh", "verification", "summary"),
    (r"Phần [^:]+? (lẫn chữ nước ngoài|không viết bằng tiếng Việt)|Chưa tóm tắt được|Chưa có tóm tắt", "summary", "summary"),
    (r"Cùng sự kiện với tin xếp trên|Sự kiện đã nêu trong báo cáo kỳ", "duplicate", "rank"),
    (r"Chưa có điểm xếp hạng", "score", "rank"),
)
STAGES = {"collect": "Thu thập và gán quốc gia", "screen": "Sàng lọc", "summary": "Tóm tắt có kiểm chứng",
          "rank": "Xếp hạng", "other": "Khác"}
# Three queues (08/12/2026): only 4 decisions were ever saved while ~150 stories a week carried flags. A penalty
# already applied needs no one; a country no text names on a global platform (personal posts on r/beyondthebump,
# YouTube, Instagram) cannot be answered by a reviewer either, after the country review model also found none.
KINDS = {"action": "Cần xử lý", "auto": "Đã xử lý tự động", "unknown": "Không xác định được"}
GLOBAL_PLATFORMS = ("reddit.com", "youtube.com", "youtu.be", "instagram.com", "threads.com", "threads.net", "bsky.app",
                    "tiktok.com", "facebook.com", "x.com", "twitter.com")
ACTIONS = {"keep", "edit", "exclude", "pending", "apply"}
COUNTRY_CODES = {countries.label(code): code for code in countries.COUNTRY_CODES}
COUNTRY_CHOICES = sorted(COUNTRY_CODES, key=str.casefold)
SCOPE_VALUES = dict(zip(data.SCOPE_KINDS, (["Ở cữ"], ["Chăm sóc sau sinh"], ["Ở cữ", "Chăm sóc sau sinh"])))
ANSWER_FIELDS = {
    "scope": {"kind": "select", "label": "Phạm vi đã xác minh", "choices": (*data.SCOPE_KINDS, "Ngoài phạm vi"),
              "apply": "scopes", "button": "Xác nhận phạm vi"},
    "promotion": {"kind": "select", "label": "Đánh giá quảng bá", "choices": ("Có tính quảng bá", "Không có tính quảng bá")},
}
ANSWER_LABELS = {
    "verification": "Thông tin đã đối chiếu",
    "summary": "Nội dung đề xuất sửa",
    "source": "Nguồn hoặc địa danh đã xác minh",
    "duplicate": "Tin hoặc kỳ cần đối chiếu",
    "score": "Điểm hoặc cách xếp hạng đề xuất",
}
SCHEMA = """
CREATE TABLE IF NOT EXISTS flag_reviews (
    week TEXT NOT NULL,
    version TEXT NOT NULL,
    story_id TEXT NOT NULL,
    flag_id TEXT NOT NULL,
    revision INTEGER NOT NULL,
    action TEXT NOT NULL,
    actor TEXT NOT NULL,
    decided_at TEXT NOT NULL,
    note TEXT NOT NULL,
    correction TEXT NOT NULL,
    PRIMARY KEY (week, version, story_id, flag_id, revision)
);
"""


class Conflict(ValueError):
    """The report or flag decision changed after the operator opened the form."""


def _version(week, folder):
    digest = sha256(folder.relative_to(data.ROOT).as_posix().encode("utf8"))
    manifest = sha256((folder / "manifest.json").read_bytes())
    applied = data.ROOT / "data" / "scope-review" / week / "reviewed.json"
    if applied.is_file():
        raw = applied.read_bytes()
        if json.loads(raw).get("manifest_sha256") == manifest.hexdigest():
            digest.update(raw)
    digest.update(manifest.digest())
    for name in ("decisions.json", "BC53.xlsx"):
        digest.update(sha256((folder / name).read_bytes()).digest())
    return digest.hexdigest()


def _report(week):
    if not isinstance(week, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", week):
        raise ValueError("Hãy chọn một kỳ báo cáo hợp lệ.")
    folder = data.analysis_week_folder(week) or data.week_folder(week)[0]
    version = _version(week, folder)
    report = data.dashboard_bundle(week)
    if report["meta"]["folder"] != folder.relative_to(data.ROOT).as_posix() or _version(week, folder) != version:
        raise Conflict("Báo cáo vừa được cập nhật. Hãy tải lại trang.")
    return folder, version, report


def classify(reason):
    """(group, stage) of a flag reason."""
    for pattern, group, stage in KNOWN_FLAGS:
        if re.match(pattern, reason):
            return group, stage
    group = next((name for name, (_, pattern) in GROUPS.items() if re.search(pattern, reason, re.I)), "other")
    return group, "other"


def _global_platform(url):
    try:
        host = (urlsplit(url or "").hostname or "").lower()
    except ValueError:
        return False
    return any(host == d or host.endswith("." + d) for d in GLOBAL_PLATFORMS)


def flag_kind(reason, story):
    if "(trừ điểm)" in reason or "(hạ hạng)" in reason:
        return "auto"
    if reason == "Chưa xác định quốc gia" and _global_platform(story.get("url")):
        return "unknown"
    return "action"


def _flags(story):
    flags = []
    for reason in dict.fromkeys(story.get("review_flags", story["check"])):
        group, stage = classify(reason)
        kind = flag_kind(reason, story)
        flags.append({"id": sha256(reason.encode("utf8")).hexdigest(), "reason": reason,
                      "group": group, "label": GROUPS[group][0] if group in GROUPS else "Khác",
                      "stage": stage, "stage_label": STAGES[stage], "kind": kind, "kind_label": KINDS[kind]})
    return flags


def _answer_field(flag):
    reason = flag["reason"].split(":", 1)[0].casefold()
    if "quốc gia" in reason:
        return {"kind": "country", "label": "Quốc gia đã xác minh", "apply": "country", "button": "Xác nhận quốc gia"}
    for pattern, label, target, button in (
        (r"ngày đăng", "Ngày đăng đã xác minh", "published", "Xác nhận ngày đăng"),
        (r"tóm tắt", "Tóm tắt đề xuất", "summary", "Cập nhật tóm tắt"),
        (r"tiêu đề", "Tiêu đề đề xuất", "title", "Cập nhật tiêu đề"),
    ):
        if re.search(pattern, reason) and reason != "chỉ có tiêu đề":
            return {"kind": "text", "label": label, "apply": target, "button": button}
    group = flag["group"]
    if group in ANSWER_FIELDS:
        return ANSWER_FIELDS[group]
    for pattern, label in (
        (r"chỉ có tiêu đề", "Nội dung hoặc nguồn bổ sung"),
        (r"đã nêu trong báo cáo|cùng sự kiện với", ANSWER_LABELS["duplicate"]),
        (r"trích dẫn|con số|giá trị|mâu thuẫn", ANSWER_LABELS["verification"]),
    ):
        if re.search(pattern, reason):
            return {"kind": "text", "label": label}
    return {"kind": "text", "label": ANSWER_LABELS.get(group, "Kết quả kiểm tra")}


def _find_story(report, story_id):
    for story in report["stories"]:
        if story["id"] and story["id"] == story_id and story.get("review_flags", story["check"]):
            return story
    raise FileNotFoundError("Tin không có trong hàng chờ duyệt của kỳ này.")


def _database():
    return data.ROOT / "data" / "story_review.sqlite3"


def correction_stamp():
    return store.stamp(_database())


def _has_table(db):
    """SQLite: file có thể chưa có bảng (tạo ở lần lưu đầu). PostgreSQL: bảng do migration 0007 tạo."""
    return isinstance(db, store.PgConnection) or bool(
        db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='flag_reviews'").fetchone())


def applied_stamp():
    path = _database()
    if not store.exists(path):
        return 0, None

    def read():
        with closing(store.connect(path, readonly=True)) as db:
            if not _has_table(db):
                return 0, None
            return tuple(db.execute("SELECT COUNT(*), MAX(decided_at) FROM flag_reviews WHERE action='apply'").fetchone())

    return data._memo(("story-review-applied", path), correction_stamp(), read)


def _history(week, version, story_id=None):
    path = _database()
    records = defaultdict(list)
    if not store.exists(path):
        return records
    sql = "SELECT story_id, flag_id, revision, action, actor, decided_at, note, correction FROM flag_reviews WHERE week=? AND version=?"
    params = (week, version)
    if story_id is not None:
        sql += " AND story_id=?"
        params += (story_id,)
    with closing(store.connect(path, readonly=True, rows=True)) as db:
        if not _has_table(db):
            return records
        for row in db.execute(sql + " ORDER BY revision DESC", params):
            event = {key: row[key] for key in row.keys()}
            records[(event.pop("story_id"), event.pop("flag_id"))].append(event)
    return records


def _applied_fields(flag, value):
    field = _answer_field(flag).get("apply")
    if not field:
        raise ValueError("Cờ này chỉ hỗ trợ lưu kết quả rà soát, không áp dụng trực tiếp vào báo cáo.")
    if not value:
        raise ValueError("Hãy nhập kết quả đã xác minh.")
    if field == "country":
        if value not in COUNTRY_CODES:
            raise ValueError("Hãy chọn quốc gia trong danh sách gợi ý.")
        return {"country": value, "country_cell": value, "country_code": COUNTRY_CODES[value]}
    if field == "scopes":
        if value not in SCOPE_VALUES:
            raise ValueError("Hãy chọn phạm vi của tin.")
        return {"scopes": SCOPE_VALUES[value], "scope_kind": value}
    if field == "published":
        try:
            value = (datetime.strptime(value, "%d/%m/%Y").date() if "/" in value else date.fromisoformat(value)).isoformat()
        except ValueError as exc:
            raise ValueError("Hãy nhập ngày đăng theo dạng ngày/tháng/năm.") from exc
    return {field: value}


def with_corrections(week, folder, report):
    if not _database().is_file():
        return report
    version = _version(week, folder)
    history = _history(week, version)
    latest = max((event["decided_at"] for events in history.values() for event in events
                  if event["action"] == "apply"), default=None)
    if latest is None:
        return report
    stories = []
    changes = {}
    for story in report["stories"]:
        applied = []
        for flag in _flags(story):
            for event in history.get((story["id"], flag["id"]), ()):
                if event["action"] == "apply":
                    applied.append((event["decided_at"], flag, event["correction"]))
                    break
        if applied:
            updates = {}
            resolved = set()
            for _, flag, value in sorted(applied, key=lambda row: row[0]):
                updates.update(_applied_fields(flag, value))
                resolved.add(flag["reason"])
            story = dict(story, **updates, review_flags=story["check"],
                         check=[reason for reason in story["check"] if reason not in resolved])
            if "country" in updates:
                story["evidence"] = dict(story.get("evidence") or {}, country_basis="admin_review")
            if "title" in updates or "summary" in updates:
                story["themes"] = data.themes_of(story)
            changes[story["id"]] = {key: story[key] for key in ("title", "country")}
        stories.append(story)
    compare = {key: [dict(row, **changes.get(row["id"], {})) for row in rows]
               for key, rows in report.get("compare", {}).items()}
    if not changes:
        return report
    return dict(report, meta=dict(report["meta"], review_revision=f"{version}:{latest}"), stories=stories, compare=compare)


def view(args):
    week = args.get("week")
    _, version, report = _report(week)
    status, group, kind = args.get("status", "pending"), args.get("group"), args.get("kind") or "action"
    if (status not in ("pending", "done", "all") or group not in (*GROUPS, "other", "", None)
            or kind not in (*KINDS, "all")):
        raise ValueError("Bộ lọc xét duyệt không hợp lệ.")
    history = _history(week, version)
    rows = []
    labels = {}
    counts = {"pending": 0, "done": 0, "all": 0}
    kinds = dict.fromkeys(KINDS, 0)
    for story in report["stories"]:
        if not (sid := story["id"]) or not (flags := _flags(story)):
            continue
        for flag in flags:
            labels[flag["group"]] = flag["label"]
        for name in {flag["kind"] for flag in flags if not group or flag["group"] == group}:
            kinds[name] += 1
        matched = [flag for flag in flags if (not group or flag["group"] == group) and kind in ("all", flag["kind"])]
        if not matched:
            continue
        latest = [history.get((sid, flag["id"]), [{}])[0] for flag in matched]
        remaining = sum(event.get("action", "pending") == "pending" for event in latest)
        state = "pending" if remaining else "done"
        counts[state] += 1
        counts["all"] += 1
        if status == "all" or status == state:
            rows.append({key: story[key] for key in ("id", "title", "rank", "country")} |
                        {"remaining": remaining, "flag_count": len(matched),
                         "reasons": list(dict.fromkeys(flag["label"] for flag in matched)),
                         "stages": list(dict.fromkeys(flag["stage_label"] for flag in matched))})
    # Highest-ranked first: the email and the top of the Excel file are what readers see.
    rows.sort(key=lambda row: row["rank"] or 10**6)
    return {"week": week, "analysis": report["meta"]["analysis"], "counts": counts, "kind": kind,
            "kinds": [{"value": name, "label": KINDS[name], "stories": kinds[name]} for name in KINDS],
            "groups": sorted(labels.items(), key=lambda item: item[1]), **data.page_rows(rows, args.get("page"), 25)}


def _web_url(url):
    try:
        parsed = urlsplit(url or "")
        return url if parsed.scheme in ("http", "https") and parsed.hostname else ""
    except ValueError:
        return ""


def _source_detail(decision, records):
    sources = {}
    for key in [*decision.get("member_ids", []), *decision.get("editorial_member_ids", [])]:
        record = records.get(key)
        if record and (url := _web_url(record.get("url"))):
            text, _ = evidence_for(record)
            if text:
                sources[url] = " ".join(text.split())

    def linked(quote, url):
        if quote and quote in sources.get(url, ""):
            return {"url": url, "quote": quote}
        return None

    conflict = []
    for reason in decision.get("flags", []):
        if not reason.startswith("Nguồn mâu thuẫn: "):
            continue
        for part in reason.removeprefix("Nguồn mâu thuẫn: ").split(" | ", 1):
            quote, separator, url = part.removesuffix(")").rpartition(" (")
            if separator and (source := linked(quote, url)):
                conflict.append(source)
        break
    draft = decision.get("draft_evidence") or {}
    trace = decision.get("country_trace") or {}
    review = trace.get("review") or {}
    proposal = review.get("proposal") or trace.get("rewrite") or trace.get("draft") or {}
    code = proposal.get("code")
    previous = (trace.get("previous") or {}).get("code")
    return {
        "country_hints": [{"country": countries.label(hint["code"]), "basis": countries.HINT_NOTE[hint["basis"]]}
                          for hint in decision.get("country_hints") or [] if hint["basis"] in countries.HINT_NOTE],
        "country_source": linked(decision.get("country_evidence"), decision.get("country_evidence_url")),
        "country_diagnosis": dict(status=decision.get("country_status"), reason=review.get("reason") or proposal.get("reason"),
                                  suggested=countries.label(code) if code in countries.COUNTRY_CODES else None,
                                  previous=countries.label(previous) if previous in countries.COUNTRY_CODES else None,
                                  source=linked(proposal.get("evidence"), proposal.get("url"))),
        "draft_source": linked(draft.get("quote"), draft.get("url")),
        # 08/12/2026: each quote the exact check refused (first draft, then the sentence-id repair).
        "quote_rejects": [dict(step=r.get("step"), quote=r.get("quote") or "", evidence_id=r.get("evidence_id"),
                               loose_match=bool(r.get("loose_match")), id_known=r.get("id_known"))
                          for r in decision.get("quote_rejects") or [] if isinstance(r, dict)],
        "source_conflict": conflict if len(conflict) == 2 else [],
        "comparison_sources": [{"url": url, "quote": text[:1200]} for url, text in list(sources.items())[:2]],
    }


def detail(week, story_id):
    folder, version, report = _report(week)
    story = _find_story(report, story_id)
    records = data.snapshot_records(data.read_json(folder / "manifest.json"))
    record = records.get(story_id)
    history = _history(week, version, story_id)
    flags = _flags(story)
    for flag in flags:
        flag["history"] = history.get((story_id, flag["id"]), [])
        flag["revision"] = flag["history"][0]["revision"] if flag["history"] else 0
        flag["answer_field"] = _answer_field(flag)
    decision = next((d for d in data.read_json(folder / "decisions.json") if d["item_id"] == story_id), {})
    return {key: story[key] for key in ("id", "title", "rank", "summary")} | {
        "week": week, "version": version, "flags": flags,
        "country_choices": COUNTRY_CHOICES if any(flag["answer_field"]["kind"] == "country" for flag in flags) else [],
        "url": _web_url(story.get("url")),
        "excerpt": evidence_for(record)[0] if record else "",
    } | _source_detail(decision, records)


def save(body, user):
    week, sid, flag_id = (body.get(key) for key in ("week", "story_id", "flag_id"))
    action, revision = body.get("action"), body.get("revision")
    if not isinstance(action, str) or action not in ACTIONS or type(revision) is not int or revision < 0:
        raise ValueError("Quyết định hoặc phiên chỉnh sửa không hợp lệ.")
    note, correction = body.get("note", ""), body.get("correction", "")
    if not isinstance(note, str) or len(note) > 500 or not isinstance(correction, str) or len(correction) > 1500:
        raise ValueError("Ghi chú tối đa 500 ký tự và nội dung đề xuất tối đa 1.500 ký tự.")
    note, correction = note.strip(), correction.strip()
    if action == "edit" and not correction:
        raise ValueError("Hãy nhập nội dung đề xuất sửa.")
    folder, version, report = _report(week)
    if body.get("version") != version:
        raise Conflict("Báo cáo đã đổi phiên bản. Hãy tải lại tin trước khi lưu.")
    flag = next((flag for flag in _flags(_find_story(report, sid)) if flag["id"] == flag_id), None)
    if flag is None:
        raise ValueError("Cờ không còn trong báo cáo của kỳ này.")
    if action == "apply":
        _applied_fields(flag, correction)

    path = _database()
    key = (week, version, sid, flag_id)
    with closing(store.connect(path, timeout=10, create_dir=True)) as db, db:
        store.ensure_schema(db, SCHEMA)
        store.write_lock(db, "story-review")
        chosen = data.analysis_week_folder(week) or data.week_folder(week)[0]
        if chosen != folder or _version(week, folder) != version:
            raise Conflict("Báo cáo đã đổi phiên bản. Hãy tải lại tin trước khi lưu.")
        current = db.execute("SELECT COALESCE(MAX(revision), 0) FROM flag_reviews WHERE week=? AND version=? AND story_id=? AND flag_id=?", key).fetchone()[0]
        if revision != current:
            raise Conflict("Cờ đã được cập nhật ở phiên khác. Hãy tải lại tin trước khi lưu.")
        event = {"revision": current + 1, "action": action, "actor": user.get("name") or "Admin",
                 "decided_at": datetime.now(timezone.utc).isoformat(timespec="microseconds"),
                 "note": note, "correction": correction if action in ("edit", "apply") else ""}
        db.execute("INSERT INTO flag_reviews (week, version, story_id, flag_id, revision, action, actor, decided_at, note, correction) "
                   "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", (*key, *event.values()))
    return event
