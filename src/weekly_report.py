"""MediReport (BC53) weekly report from the frozen weekly snapshot (data/weekly/items-<Mon>_<Sun>.jsonl).

  python -X utf8 -B weekly_report.py build [--week 2026-11-09]     # previous week by default
  python -X utf8 -B weekly_report.py send  [--week 2026-11-09]     # builds if needed, then e-mails the report

Steps (BRD AI-RPT-BC02 sections 3.2-3.6; decisions in docs/BRD Review 2026-11-18.md):
  1. Drop blocked websites (blocklist.json, FR-04) and seeding: near-identical social text from >= 3 posts (FR-03).
  2. One story per story_id (story.py): duplicates become one row with every link (3.6). Independent sources
     count distinct outlets after collapsing reposts, i.e. near-identical titles (3.5).
  3. Multi-tier screening (screen.py): rules' relevance level + one Jev battery per story; Luna for the middle band.
  4. Ranking: R0 (BRD 3.5, reference), R1 (rules only), R2 (Jev composite), R3 (R2 + top-5 diversity), all saved so
     the business readers' 0-3 labels can compare them (rank_labels.py). The file is sorted by OFFICIAL.
  5. Luna writes a Vietnamese title and summary for every story in the file, then the code checks the quote and the
     numbers and Luna verifies; a failed check keeps the story with "[Chưa có thông tin]" and a "Cần kiểm tra" flag.
  6. Excel with 2 sheets + e-mail with the top 5 and the count; a week with nothing new still sends an e-mail (FR-07).
"""
import argparse
import hashlib
import json
import os
import re
import sys
from time import perf_counter
import unicodedata
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from io import BytesIO

from openpyxl import Workbook

import ranking_a
import ranking_s
import scope_routing
import screen
import taxonomy
import telemetry
from baseline import (CLASSIFY, CLASSIFY_RUBRIC, DRAFT, SPEC, STRING, VERIFY, VN, canonical, evidence_for,
                      schema, unsupported_numbers)
from baseline_report import append_text, format_sheet, save_atomic
import countries
from countries import label as country_label
from luna import ModelError
from report_email import REPORT_EMAIL_POLICY
from story import jaccard, normalized_title, registrable_domain, trigrams
from url_blocklist import blocked, load as load_blocklist

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
WEEKLY = ROOT / "data" / "weekly"
OUT = ROOT / "reports" / "weekly"
MISSING = "[Chưa có thông tin]"
GROUPS = {"newsletter_website": "Newsletter & website", "web_crawl": "Web crawl định kỳ",
          "search": "Search engine", "social_community": "Mạng xã hội & cộng đồng"}
DIMENSIONS_VI = taxonomy.dimension_names()
SCOPES_VI = taxonomy.scope_names()
OFFICIAL = "R2"  # score of the v1/v2 variants; R0 is the BRD reference
OFFICIAL_SCORE = "SJ"  # v3 from 25/11/2026: formula S + J3b gate (ranking_s.py, docs/Ranking Summary 2026-11-25.md)
JUDGE = "jev"    # screening judge used for the sent report; "luna" (screen_luna.py) is built alongside to compare
VARIANTS = ("v1", "v2", "v3", "v4")
OFFICIAL_VARIANT = "v4"  # 25/11/2026: screen-v4 (docs/Jev Review 2026-11-25.md). v3 from 19/11/2026 (docs/System Upgrade 2026-11-19.md); v1 is kept to roll back and compare
REPOST = 0.9     # titles this similar inside one story are the same text republished, not an independent source
SEEDING_SIMILARITY, SEEDING_POSTS, SEEDING_MIN_CHARS = 0.8, 3, 40

DRAFT_PROMPT = """
Viết tiêu đề và tóm tắt tiếng Việt (2-3 câu, ngắn gọn, khách quan) cho Khối Kinh doanh. Chỉ nêu điều có trong
evidence và other_sources; không thêm thông tin ngoài nguồn; không đưa khuyến nghị hay nhận định chiến lược.
Giữ thuật ngữ gốc khi cần, kèm giải thích ngắn trong ngoặc, ví dụ 月子中心 (trung tâm ở cữ). Giữ nguyên tên, đơn
vị và con số. Nghiên cứu: nói rõ là nghiên cứu, không biến chủ đề nghiên cứu thành kết quả. Thông cáo của thương
hiệu chỉ phản ánh điều được công bố. Nếu nội dung nêu tập tục kiêng cữ dân gian hoặc là quảng cáo, viết theo kiểu
"bài viết cho rằng...", không trình bày như khuyến cáo y khoa. Nếu bằng chứng chỉ là tiêu đề, chỉ nêu chủ đề,
không suy diễn kết quả, hiệu quả, số liệu hay khuyến cáo. Nếu other_sources nêu giá trị khác với evidence cho
cùng một chi tiết, nêu đủ các giá trị kèm tên nguồn. evidence_quote là một trích dẫn nguyên văn ngắn nằm trong
evidence. specifications: thông số sản phẩm, gói, giá nếu bài có; feedback: phản hồi nổi bật của người dùng nếu
bài có; không có thì trả chuỗi rỗng. country: mã ISO 3166-1 alpha-2 của quốc gia mà nội dung nói tới (nơi sự
kiện, dịch vụ, chính sách hoặc nghiên cứu diễn ra; với trải nghiệm cá nhân là nơi người đăng sống), chỉ khi văn bản
có chi tiết chỉ ra nó: tên nước, thành phố, vùng, cơ quan, bệnh viện, tiền tệ, chương trình hay luật của một nước.
Không đoán theo ngôn ngữ. Không có chi tiết như vậy hoặc nhiều nước ngang nhau thì trả chuỗi rỗng.
country_evidence: đoạn trích nguyên văn ngắn từ evidence chứa chi tiết đó, hoặc chuỗi rỗng.
""".strip()
# 01/12/2026 (docs/benchmarks/2026-12-01-summary-v2.md): titles name the subject and what happened, a post's or a story's
# claim stays attributed; 38-43% of shown titles began "Bài viết về / Bài đăng ...". Appended verbatim as measured.
TITLE_RULE = (' Tiêu đề nêu chủ thể cụ thể (tên cơ sở, thương hiệu, cơ quan, địa phương hoặc nhóm người) và điều xảy ra hoặc điều được nêu; không mở đầu bằng "Bài viết", "Bài đăng", "Bình luận", "Video" hay "Nghiên cứu về". Với nghiên cứu, nêu đối tượng và nội dung nghiên cứu; chỉ nêu kết quả khi nguồn có kết quả. Với trải nghiệm, ý kiến hay lời kể của một người đăng, hoặc truyện, phim, tiêu đề ghi rõ đó là lời người đăng hoặc nội dung truyện, không viết như một sự kiện đã được xác nhận.')
DRAFT_PROMPT_V2B = DRAFT_PROMPT + TITLE_RULE
# 01/12/2026 (self-grade of week 23/11: the top story's title began "大東建託"): a name written in a non-Latin script is
# given in Latin letters first (its English name when the source has one, else a romanisation), the original in brackets.
NAMES_RULE = (' Trong tiêu đề và tóm tắt, tên riêng viết bằng chữ không phải Latin (Hán, Kana, Hangul, Thái, Kirin…) phải '
              'viết dạng chữ Latin trước (tên tiếng Anh nếu nguồn có, nếu không thì phiên âm), tên gốc để trong ngoặc ngay '
              'sau, ví dụ Daito Kentaku (大東建託), Pyeongtaek (평택). Không mở đầu tiêu đề bằng chữ không phải Latin.')
TITLE_NAMES = True  # bench can switch it off to compare
DRAFT_PROMPT = DRAFT_PROMPT_V2B + NAMES_RULE
# The report draft also names the country the text points to (18/11/2026): no extra model call.
REPORT_DRAFT = schema(title_vi=STRING, summary_vi=STRING, evidence_quote=STRING, specifications=STRING,
                      feedback=STRING, country=STRING, country_evidence=STRING)
REPORT_REPAIR = schema(title_vi=STRING, summary_vi=STRING, evidence_id=STRING, specifications=STRING,
                       feedback=STRING, country=STRING, country_evidence=STRING)
REPAIR_PROMPT = """
Sửa bản nháp tiếng Việt dựa hoàn toàn vào các đoạn trong source_sentences. Giữ các ý có căn cứ, bỏ ý không đối chiếu
được và xử lý lý do bị chặn trong rejected_because. Giữ đúng trạng thái dự kiến hay đã xảy ra, đối tượng, số, đơn vị,
và mốc thời gian. Đối chiếu source_amounts khi có. Khi nguồn mâu thuẫn, ghi từng giá trị cùng nguồn tương ứng hoặc bỏ
chi tiết đang tranh chấp. Giữ tên riêng khi cần. Không đưa lời khuyên, khuyến nghị hay thông tin ngoài nguồn.
evidence_id phải là mã của đúng đoạn hỗ trợ nội dung, hoặc chuỗi rỗng nếu không có. Không tự chép lại đoạn trích.
specifications, feedback, country và country_evidence dùng cùng quy tắc: để rỗng nếu thiếu căn cứ, country là mã ISO
hai chữ và country_evidence là nguyên văn từ bài gốc. Nếu chỉ một câu hoặc một chi tiết bị bác, giữ phần còn
lại có căn cứ. Khi chưa thể kiểm chứng đủ, viết một câu trung tính, chỉ nêu ý chính mà đoạn đã chọn hỗ trợ.
Đặt tên riêng nguyên dạng của nguồn trong ngoặc hoặc cách khỏi từ tiếng Việt bằng khoảng trắng.
""".strip()
# v2 (01/12/2026): reject only unsupported, contradicted or changed claims, not a shorter summary or a short excerpt.
# On golden `summary` and 30 drafts Luna had rejected (week 16/11), v1 hid 11 of 13 faithful summaries.
VERIFY_PROMPT = """
Kiểm tra từng khẳng định trong tiêu đề, tóm tắt, thông số và phản hồi đối với evidence và other_sources. Trả
supported=false chỉ khi có khẳng định không có trong nguồn, mâu thuẫn với nguồn, đổi số, đơn vị, tên hay đối tượng,
biến chủ đề nghiên cứu thành kết quả, hoặc thêm khuyến nghị chiến lược hay lời khuyên y khoa không có trong nguồn.
Không trả false chỉ vì bản tóm tắt ngắn hơn nguồn, bỏ bớt chi tiết, hay vì bằng chứng chỉ là một đoạn trích: mọi ý của
tóm tắt có trong đoạn trích là đủ. Viết lý do tiếng Việt.
""".strip()


# ---------- loading ----------

def previous_monday(today=None):
    today = today or datetime.now(VN).date()
    return today - timedelta(days=today.weekday() + 7)


class Span(date):
    """A report period that is not a Monday–Sunday week (owner 26/11/2026: "chọn từ ngày nào đến ngày nào").
    Behaves as its first day everywhere a week's Monday is used; `period_end` gives its last day."""

    def __new__(cls, start, end):
        if end < start:
            raise ValueError("Ngày kết thúc phải sau ngày bắt đầu.")
        obj = super().__new__(cls, start.year, start.month, start.day)
        obj.end = end
        return obj

    @property
    def key(self):
        return f"{date(self.year, self.month, self.day)}_{self.end}"


CUSTOM_SNAPSHOTS = ROOT / "data" / "custom"
CUSTOM_OUT = ROOT / "reports" / "custom"


def period_end(start):
    return start.end if isinstance(start, Span) else start + timedelta(days=6)


def period_word(start):
    return "kỳ" if isinstance(start, Span) else "tuần"


def sent_addresses(monday):
    """Addresses that already received this week (delivery.sqlite3 send_attempts)."""
    import report_operations
    try:
        return sorted(e for e, state in report_operations.delivery_states(run_id(monday)).items() if state == "sent")
    except Exception:  # noqa: BLE001 - no delivery database (fresh install, tests): nothing sent from here
        return []


def archive_sent(folder, sent_now, *, resend=False):
    """01/12/2026: keep what readers received. sent/<UTC time>.eml is the message as sent (the Excel is attached inside),
    sent/<UTC time>.json the SHA-256 of the week's files at that moment. Later rebuilds never touch sent/."""
    import shutil
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = Path(folder) / "sent"
    target.mkdir(parents=True, exist_ok=True)
    hashes = {name: hashlib.sha256((Path(folder) / name).read_bytes()).hexdigest()
              for name in ("BC53.eml", "BC53.xlsx", "decisions.json", "manifest.json") if (Path(folder) / name).is_file()}
    if (Path(folder) / "BC53.eml").is_file():
        shutil.copy2(Path(folder) / "BC53.eml", target / f"{stamp}.eml")
    (target / f"{stamp}.json").write_text(json.dumps(dict(sent_at=stamp, recipients=len(sent_now), resend=resend,
                                                          sha256=hashes), ensure_ascii=False, indent=1), encoding="utf-8")


def run_id(start):
    """Delivery key: one send per address per period. Custom periods never mark items as published."""
    return f"range-{start.key}" if isinstance(start, Span) else f"weekly-{start}"


def snapshot_paths(monday, folder=WEEKLY):
    stem = f"items-{monday}_{period_end(monday)}"
    return folder / f"{stem}.jsonl", folder / f"{stem}.manifest.json", folder / f"{stem}.research-extra.jsonl"


def read_jsonl(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").split("\n") if line.strip()] \
        if path.exists() else []


def gated_counts(window_from, until):
    """Records the topic gate dropped at collection time in the window, per source (portfolio.py / relevance.gate).
    Counted per collection run, so an item gated on two days counts twice: an upper bound."""
    import store
    from contextlib import closing
    path = ROOT / "data" / "collection.sqlite3"
    if not store.exists(path):
        return Counter()
    out = Counter()
    with closing(store.connect(path)) as db:  # `with connect()` chỉ commit, không đóng kết nối
        for source, detail in db.execute("SELECT source_id, detail FROM runs WHERE observed_at>=? AND observed_at<?",
                                         (window_from, until)):
            match = re.search(r"gated_low=(\d+)", detail or "")
            if match:
                out[source] += int(match.group(1))
    return out


def history_ids(exclude_week=None):
    """Mã tin đã gửi ở các kỳ trước. `exclude_week` (thứ Hai): bỏ ra các tin đã gửi trong chính tuần đó, để dựng lại
    một tuần đã gửi không loại tin của nó (sự cố 26/11/2026: tuần 16/11 dựng lại còn 4 tin, 1.094 bài "published_before")."""
    import delivery
    import store
    if not store.exists(delivery.DATABASE):
        return set()
    from contextlib import closing
    with closing(store.connect(delivery.DATABASE)) as db:  # `with connect()` chỉ commit, không đóng kết nối
        try:
            ids = {row[0] for row in db.execute("SELECT item_id FROM published_items")}
        except store.OperationalError:
            return set()
        if exclude_week:
            try:
                own = {row[0] for row in db.execute("SELECT item_id FROM published_weeks WHERE week=?", (str(exclude_week),))}
            except store.OperationalError:
                own = set()
            ids -= own
        return ids


def item_id(record):
    identity = str(record.get("doi") or record["url"]).casefold() \
        if record.get("kind") == "research" and record.get("doi") else canonical(record["url"])
    return hashlib.sha256(identity.encode()).hexdigest()


# ---------- rules: seeding, stories, independent sources ----------

def seeding(records):
    """URLs of social posts whose text is near-identical to at least SEEDING_POSTS-1 other posts in the week."""
    from baseline import redact_personal
    social = []
    for record in records:
        if record.get("kind") in {"post", "comment"} and "social_community" in (record.get("group") or []):
            text = normalized_title(redact_personal(record.get("evidence_excerpt") or record.get("title") or ""))
            if len(text) >= SEEDING_MIN_CHARS:
                social.append((record["url"], trigrams(text)))
    out = set()
    channel = {r["url"]: (r.get("channel") or "").strip() for r in records}
    for url, grams in social:
        twins = [other for other, other_grams in social if other != url and jaccard(grams, other_grams) >= SEEDING_SIMILARITY]
        if len(twins) + 1 >= SEEDING_POSTS:
            # 26/11/2026 (golden rules: 3/10 seeding drops wrong): one named channel repeating its own description is a
            # source publishing, not seeding (Mom Garden Resort Hayama, a postpartum hotel). Unnamed or many accounts stay.
            names = {channel.get(u, "") for u in [url, *twins]}
            if len(names) == 1 and next(iter(names)):
                continue
            out.add(url)
    return out


def independent_sources(members):
    """Distinct outlets after collapsing reposts (near-identical titles) and counting each DOI once (BRD 3.5)."""
    variants = []  # [(title trigrams, set of origins)]
    for record in members:
        origin = f"doi:{record['doi'].lower()}" if record.get("doi") else registrable_domain(record["url"])
        grams = trigrams(normalized_title(record.get("title")))
        for variant in variants:
            if jaccard(variant[0], grams) >= REPOST:
                variant[1].add(origin)
                break
        else:
            variants.append((grams, {origin}))
    origins = set()
    count = 0
    for _, group in variants:
        if not group & origins:  # a variant republished only by outlets already counted adds nothing
            count += 1
        origins |= group
    return max(1, count)


def _story(story_id, members):
    lead = max(members, key=lambda r: (evidence_for(r)[1] == "excerpt", r.get("relevance_hint") == "high",
                                       len(r.get("evidence_excerpt") or ""), len(r.get("title") or "")))
    return dict(story_id=story_id, lead=lead, members=members, independent=independent_sources(members))


def stories(records):
    by_story = defaultdict(list)
    for record in records:
        by_story[record.get("story_id") or record["url"]].append(record)
    return [_story(story_id, members) for story_id, members in by_story.items()]


# MERGE_AT 0.85 -> 0.7 (owner decision 26/11/2026, việc 147): golden near misses 0.70-0.84 were 10/10 the same event;
# a read of all 38 pairs in 0.70-0.85 on the 3 dev-0 weeks: ~30 same, 4 different (two articles on one topic, two podcast
# episodes, two generic comment pairs), 4 unsure. Bench pinned: pair recall 0.31 -> 0.81, merged-pair precision 1.0.
MERGE_AT, MERGE_MIN_SIMILARITY, MERGE_MAX_PAIRS, MERGE_GAP_DAYS = 0.7, 0.12, 800, 10
MERGE_QUESTION = screen.SAME_EVENT_V3  # 01/12/2026: v3 (owner definition; bench v4-sjf-same-event-v3 not worse); v2, SAME_EVENT before
# 25/11/2026: collectors' stand-in titles ("X public post", "Facebook public post") are not text; title-only X posts all
# read "x public post", so 4,600 of their pairs scored 1.0 and filled the 800-pair cap on week 16/11 before any real pair.
STAND_IN = re.compile(r"^\s*[\w.]+\s+public\s+(post|comment|video)\b", re.I)
MERGE_MIN_OPENING = 12  # characters of normalized opening; shorter openings say nothing about the event


def merge_same_event(jev, story_list, cache, workers=8, social=False):
    """J2: news stories in the same language whose openings look alike are asked "same event?" (Jev Noul); at or
    above MERGE_AT they become one story. Candidates and the cap are chosen in code; answers are cached.
    Returns (stories, merges) where merges lists {"stories", "p"} for decisions.json."""
    pairs = merge_candidates(story_list, social)

    def one(pair):
        _, a, b = pair
        try:
            return screen.ask(jev, "same_event", {"item_a": a[1], "item_b": b[1]}, MERGE_QUESTION, cache)["same_event"]
        except ModelError:
            return None
    return _merge(story_list, pairs, one, workers)


def merge_candidates(story_list, social=False):
    """Pairs asked "same event?" at stage 3, most similar first, capped: [(similarity, a, b)] with a/b =
    (story, text[:1500], language, trigrams, day, keyword-low). Also used by eval_week.py to sample pairs that were
    not merged. Comments and pairs of two keyword-"low" stories are not candidates (01/12/2026)."""
    from itertools import combinations
    from story import TEXT_KINDS
    candidates = []
    for s in story_list:
        lead = s["lead"]
        text, _ = evidence_for(lead)
        kind = TEXT_KINDS.get(lead.get("kind"))
        # v3 (việc 50): social posts too; on 8 weeks of Mar-Apr 2026 every pair at >= 0.85 was the same event.
        if not text or (kind == "research" if social else kind != "news"):
            continue
        opening = normalized_title(STAND_IN.sub("", text[:400]))
        if len(opening) < MERGE_MIN_OPENING:
            continue
        if lead.get("kind") == "comment":
            # 01/12/2026: comments took 26-105 of the 800 asked pairs a week and gave 3 merges of kept stories in two
            # weeks (16-29/11); a reply is not a report of an event.
            continue
        day = str(lead.get("published_at") or lead.get("first_seen_at") or "")[:10]
        candidates.append((s, text[:1500], lead.get("language"), trigrams(opening), day,
                           lead.get("relevance_hint") == "low"))
    pairs = []
    for a, b in combinations(candidates, 2):
        if a[2] != b[2]:
            continue
        if a[5] and b[5]:
            # 01/12/2026: both keyword-"low": 161 and 76 of the 800 pairs (23/11, 16/11), 68 merges, every one of them
            # in a story screening dropped afterwards. The cap is binding (115,443 candidates on 23/11), so these
            # places go to pairs that can reach the report.
            continue
        if a[4] and b[4] and abs((date.fromisoformat(a[4]) - date.fromisoformat(b[4])).days) > MERGE_GAP_DAYS:
            continue
        similarity = jaccard(a[3], b[3])
        if similarity >= MERGE_MIN_SIMILARITY:
            pairs.append((similarity, a, b))
    return sorted(pairs, key=lambda p: -p[0])[:MERGE_MAX_PAIRS]


def _merge(story_list, pairs, one, workers):
    with ThreadPoolExecutor(max_workers=workers) as pool:
        answers = list(pool.map(one, pairs))
    parent = {s["story_id"]: s["story_id"] for s in story_list}

    def root(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    merges = []
    for (_, a, b), p in zip(pairs, answers):
        if p is not None and p >= MERGE_AT:
            ra, rb = root(a[0]["story_id"]), root(b[0]["story_id"])
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)
            merges.append(dict(stories=[a[0]["story_id"], b[0]["story_id"]], p=round(p, 3)))
    groups = defaultdict(list)
    for s in story_list:
        groups[root(s["story_id"])].append(s)
    out = []
    for story_id, group in groups.items():
        if len(group) == 1:
            out.append(group[0])
        else:
            merged = _story(story_id, [r for s in group for r in s["members"]])
            merged["merged_from"] = sorted(s["story_id"] for s in group)
            out.append(merged)
    return out, merges


# ---------- ranking ----------

LEVEL = {"high": 1.0, "medium": 0.5, "low": 0.0}


def freshness(record, reference):
    """BRD 3.5: newer is better, 0 after 14 days; a record without a publication date uses its first sighting."""
    stamp = record.get("published_at") or record.get("first_seen_at")
    try:
        day = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        day = day.astimezone(VN).date() if day.tzinfo else day.date()
    except ValueError:
        return 0.0
    return max(0.0, min(1.0, 1 - (reference - day).days / 14))


def scores(story, reference):
    lead, a = story["lead"], story.get("answers")
    fresh = freshness(lead, reference)
    sources = min(story["independent"] - 1, 2) / 2
    unreliable = float(bool({"undisclosed_ad", "folk_practice"} & set(story.get("flags_jev") or [])))
    excerpt = float(story["evidence"] == "excerpt")
    tier = LEVEL.get(lead.get("relevance_hint"), 0.0)
    out = dict(R0=40 * fresh + 40 * sources + 20 - 30 * unreliable,
               R1=40 * tier + 25 * excerpt + 20 * sources + 15 * fresh - 20 * unreliable)
    if a:
        usefulness = a["usefulness"]["score"] if a["usefulness"]["confidence"] >= 0.5 else 1.5
        out["R2"] = (40 * usefulness / 3 + 20 * a["specificity"]["norm"] + 15 * a["news_event"] + 10 * sources
                     + 15 * fresh - 20 * unreliable)
    else:
        out["R2"] = out["R1"]
    return {k: round(v, 2) for k, v in out.items()}


def order(stories_, key):
    def tie(s):
        a = s.get("answers")
        return (-s["scores"][key], -(a["specificity"]["norm"] if a else 0),
                str(s["lead"].get("published_at") or ""), s["item_id"])
    return sorted(stories_, key=tie)


def diversified(ranked, top=5, per_dimension=2, research=1):
    """R3: R2 order, but the top 5 hold at most 2 stories per dimension and 1 research paper."""
    picked, rest = [], []
    for story in ranked:
        dims = Counter(s["dimension"] for s in picked)
        papers = sum(s["lead"].get("kind") in {"research", "research_reference"} for s in picked)
        fits = dims[story["dimension"]] < per_dimension and (
            story["lead"].get("kind") not in {"research", "research_reference"} or papers < research)
        (picked if len(picked) < top and fits else rest).append(story)
    return picked + rest


# ---------- models ----------

def classify_with_luna(luna, story):
    text, _ = evidence_for(story["lead"])
    decision = luna.ask("classify", CLASSIFY_RUBRIC, {"evidence": text, "kind": story["lead"]["kind"]}, CLASSIFY)
    return decision


def detail_and_floor(jev, luna, kept, cache, workers=8, *, a_window=None, floor_usefulness=screen.FLOOR_USEFULNESS):
    """screen-v4, second request: the Nouls/Scores used only for kept stories, plus J3b. Then the usefulness floor: a story
    both usefulness questions expect below the configured floor is dropped, unless the caller disables the floor.
    Stories without Jev answers, or whose
    dimension stays unclear, are classified by Luna as before. Changes the stories in place."""
    def one(story):
        state, evidence = screen.state_for(story["lead"])
        if state is None or not story.get("answers"):
            return None
        if a_window and evidence == "excerpt":
            enriched = dict(state, published_at=story["lead"].get("published_at"), **a_window)
            try:
                detail = screen.ask(jev, "screen_detail_a", enriched, screen.DETAIL_V4 | ranking_a.QUESTIONS, cache)
            except ModelError:
                pass  # Keep the original detail path available if the experimental questions fail.
            else:
                story["a_vote"] = ranking_a.vote(detail, evidence)
                return {key: detail[key] for key in screen.DETAIL_V4}
        try:
            return screen.ask(jev, screen.DETAIL_STAGE, state, screen.DETAIL_V4, cache)
        except ModelError as exc:
            story["jev_error"] = str(exc)
            return None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        details = list(pool.map(one, kept))
    need_luna = []
    for story, detail in zip(kept, details):
        if detail is None:
            # 01/12/2026: the screening answers are kept apart; before, they were wiped with the failed detail request,
            # so 830 stories of week 23/11 lost scopes and flags as well as their score (call cap, #404).
            story["screen_answers"] = story.get("answers")
            story["answers"] = None  # handled like a kept story without Jev answers
        else:
            story["answers"] = {**story["answers"], **detail}
            story["j3b"] = round(ranking_s.expected(detail["usefulness_v3b"]), 3)
            rule = max(story["answers"].get(name, 0) for name in screen.OWNER_RULES)
            soft_excluded = screen.OWNER_RULE_SOFT <= rule < screen.OWNER_RULE_AT and story["j3b"] < screen.OWNER_RULE_SOFT_J3B
            if floor_usefulness is not None and max(ranking_s.expected(detail["usefulness"]), story["j3b"]) < floor_usefulness:
                if a_window and not soft_excluded:
                    story["a_floor_candidate"] = True
                story.update(route="drop", route_reason="Ít giá trị cho Khối Kinh doanh (Jev: hữu ích < "
                                                         f"{floor_usefulness:g})".replace(".", ","))
                continue
            if soft_excluded:
                story.update(route="drop", route_reason="Jev: thuộc trường hợp loại trừ")  # same reason as route_v4
                continue
        if story.get("luna") is None and (story["answers"] is None or screen.dimension_v3(story["answers"]) is None):
            need_luna.append(story)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        decisions = list(pool.map(lambda s: _safe(classify_with_luna, luna, s), need_luna))
    for story, decision in zip(need_luna, decisions):
        story["luna"] = decision


def contradiction(jev, story, cache=None):
    """BRD 3.6: two outlets in one story stating different values for the same detail."""
    texts = []
    for record in story["members"]:
        text, level = evidence_for(record)
        if level == "excerpt" and text not in texts:
            texts.append(text)
    if len(texts) < 2 or story["independent"] < 2:
        return None
    question = {"conflict": screen.noul("Do `source_a` and `source_b` state different values for the same detail "
                                        "(a figure, price, date, place or name)?")}
    try:
        state = {"source_a": texts[0][:6000], "source_b": texts[1][:6000]}
        if cache is None:
            answer = jev.call("conflict", state, question)
            return float(answer["conflict"]["noul"])
        return float(screen.ask(jev, "conflict", state, question, cache)["conflict"])  # cached since 25/11/2026 (bench pinning)
    except (ModelError, KeyError, TypeError):
        return None


def conflict_notes(luna, story):
    """Match potentially conflicting facts to attributable evidence before publishing them."""
    sources = []
    for record in story["members"]:
        text, level = evidence_for(record)
        if level == "excerpt" and text[:2500] not in {source["text"] for source in sources}:
            sources.append(dict(url=record["url"], text=text[:2500]))
        if len(sources) == 5:
            break
    if story["independent"] < 2 or len(sources) < 2:
        return []
    prompt = ("Tìm một mâu thuẫn có thật về cùng chỉ tiêu, đối tượng, đơn vị và thời điểm. "
              "Nếu có, điền a_url, b_url bằng đúng hai URL đã cho và a_quote, b_quote bằng đoạn nguyên văn ngắn "
              "chứa từng giá trị. Nếu không thấy mâu thuẫn hoặc thiếu căn cứ, để cả bốn trường rỗng.")
    try:
        result = luna.ask("conflict_sources", prompt, sources, schema(a_url=STRING, b_url=STRING, a_quote=STRING, b_quote=STRING))
    except ModelError:
        return []
    evidence = {source["url"]: " ".join(source["text"].split()) for source in sources}
    a, b = result.get("a_url"), result.get("b_url")
    quotes = [" ".join((result.get(f"{key}_quote") or "").split()) for key in ("a", "b")]
    if (a == b or a not in evidence or b not in evidence or quotes[0] == quotes[1]
            or not all(quote and quote in evidence[url] for quote, url in zip(quotes, (a, b)))):
        return []
    return [f"Nguồn mâu thuẫn: {quotes[0]} ({a}) | {quotes[1]} ({b})"]


def add_editorial_abstracts(stories, records):
    """Reuse permitted abstracts by DOI without changing event membership or ranking inputs."""
    by_doi = {}
    for record in records:
        if (record.get("kind") == "research" and record.get("text_scope") == "abstract"
                and evidence_for(record)[1] == "excerpt" and (doi := countries.doi_of(record))):
            by_doi.setdefault(doi, record)
    for story in stories:
        lead = story["lead"]
        if lead["kind"] != "research" or any(evidence_for(member)[1] == "excerpt" for member in story["members"]):
            continue
        abstract = by_doi.get(countries.doi_of(lead))
        if abstract:
            story["editorial_sources"] = [abstract]


QUOTE_PROBLEM = "Trích dẫn không khớp nguồn"
_LOOSE_DROP = re.compile(r"[\W_]+", re.UNICODE)


def loose_text(text):
    """Text for a diagnostic match only: NFKC, case folded, punctuation and spaces removed."""
    return _LOOSE_DROP.sub("", unicodedata.normalize("NFKC", text or "").casefold())


def quote_reject(step, draft, quote, sources):
    """08/12/2026: why a quote failed the exact check, kept in decisions.json for the review page and for measuring
    whether a looser match would have found it (step draft = the first draft, repair = the evidence_id rewrite)."""
    loose = loose_text(draft.get("evidence_quote") or quote)
    return dict(step=step, quote=(draft.get("evidence_quote") or "")[:400], evidence_id=draft.get("evidence_id"),
                empty=not quote, loose_match=bool(loose) and any(loose in loose_text(t) for t in sources.values()))


def draft_story(writer, story):
    """Draft with one rewrite if the code checks fail. Returns a context dict; raises ModelError."""
    lead = story["lead"]
    evidence, level = evidence_for(lead)
    alternatives = []
    for record in [*story.get("editorial_sources", ()), *story["members"]]:
        if record is not lead:
            text, evidence_level = evidence_for(record)
            if text:
                alternatives.append((evidence_level, record["url"], text[:1500]))
    if level != "excerpt" and all(kind != "excerpt" for kind, _, _ in alternatives[:3]):
        alternatives.sort(key=lambda entry: entry[0] != "excerpt")
    selected = alternatives[:3]
    others = [dict(source=registrable_domain(url), text=text) for _, url, text in selected]
    other_urls = [url for _, url, _ in selected]
    level = "excerpt" if any(kind == "excerpt" for kind, _, _ in selected) else level
    data = dict(evidence=evidence, evidence_level=level, kind=lead["kind"], other_sources=others)
    sources = {lead["url"]: " ".join(evidence.split())}
    sources.update((url, " ".join(other["text"].split())) for url, other in zip(other_urls, data["other_sources"]))
    pool = " ".join(sources.values())

    def normalized(draft):
        return {**draft, **{key: plain_source_word(normalize_editorial_names(draft[key], pool)) for key in EDITORIAL_FIELDS}}

    def checks(draft):
        problems = []
        quote = " ".join(draft["evidence_quote"].split()).strip("\"'“”‘’«»「」『』 ").rstrip("….")
        if not quote or not any(quote in text for text in sources.values()):
            problems.append(QUOTE_PROBLEM)
        written = " ".join(draft[k] for k in EDITORIAL_FIELDS)
        numbers = unsupported_values(written, pool)
        if numbers:
            problems.append(NUMBER_PROBLEM + ": " + ", ".join(readable_number(float(n)) for n in numbers[:5]))
        problems += script_problems(draft, pool)
        return quote, problems

    def rewrite(previous, reasons, fields=None):
        source_sentences = []
        amounts = []
        inputs = [(lead["url"], "Bài gốc", evidence), *(
            (url, other["source"], other["text"]) for url, other in zip(other_urls, data["other_sources"]))]
        for url, name, text in inputs:
            for sentence in re.split(r"\n+|(?<=[.!?])\s+|(?<=[。！？])", text):
                sentence = " ".join(sentence.split())
                if sentence:
                    source_sentences.append(dict(id=f"S{len(source_sentences) + 1}", url=url, source=name, text=sentence))
            for match in KOREAN_VALUE.finditer(text):
                if not match["measure"].startswith("원"):
                    continue
                original = match.group()
                amount = korean_value(match["quantity"])
                item = dict(source=name, original=original, won=int(amount) if amount.is_integer() else amount)
                if item not in amounts:
                    amounts.append(item)
        retry = dict(kind=lead["kind"], evidence_level=level, previous_draft=previous, rejected_because=reasons,
                     source_amounts=amounts[:20], source_sentences=source_sentences)
        updated = writer.ask("draft", REPAIR_PROMPT, retry, REPORT_REPAIR)
        if fields:
            updated = {**updated, **{key: previous[key] for key in EDITORIAL_FIELDS if key not in fields}}
        # 08/12/2026: the writer sometimes lists several ids ("S2; S3; S4"); the two quote misses left in the golden
        # weeks (09/11) were all of that kind. Take the first listed id that exists; the quote is still checked verbatim.
        by_sentence = {s["id"]: s for s in source_sentences}
        chosen = next((by_sentence[i] for i in re.findall(r"S\d+", str(updated.get("evidence_id") or ""))
                       if i in by_sentence), {})
        updated = normalized({**updated, "evidence_quote": chosen.get("text", "")})
        quote, problems = checks(updated)
        rejects = list(context.get("quote_rejects") or [])
        if QUOTE_PROBLEM in problems:
            rejects.append(dict(quote_reject("repair", updated, quote, sources),
                                quote=(chosen.get("text") or "")[:400], id_known=bool(chosen)))
        return dict(draft=updated, quote=chosen.get("text", ""), quote_url=chosen.get("url"),
                    problems=problems, rewrites=context["rewrites"] + 1, quote_rejects=rejects)

    draft = normalized(writer.ask("draft", DRAFT_PROMPT if TITLE_NAMES else DRAFT_PROMPT_V2B, data, REPORT_DRAFT))
    quote, problems = checks(draft)
    context = dict(draft=draft, first_draft=draft, quote=quote, problems=problems, rewrites=0, evidence=evidence, others=others,
                   pool=pool, sources=sources, rewrite=rewrite, evidence_level=level,
                   quote_rejects=[quote_reject("draft", draft, quote, sources)] if QUOTE_PROBLEM in problems else [],
                   quote_url=next((url for url, text in sources.items() if quote and quote in text), None))
    if problems:
        try:
            context.update(rewrite(draft, problems))
        except ModelError:
            pass  # preserve the original check reason if a rewrite is unavailable
    return context


# 01/12/2026 (self-grade 23/11: Luna wrote "Không có khẳng định sai" and still returned supported=false): the verifier
# lists the unsupported claims verbatim; a rejection that names none is not a rejection.
VERIFY_CLAIMS = True
VERIFY_CLAIMS_PROMPT = VERIFY_PROMPT + (" Khi supported=false, chép nguyên văn từng khẳng định không có căn cứ vào "
                                        "unsupported_claims; khi supported=true để mảng rỗng.")
VERIFY_WITH_CLAIMS = schema(supported={"type": "boolean"}, reason=STRING,
                            unsupported_claims={"type": "array", "items": STRING})
EDITORIAL_FIELDS = {"title_vi": "Tiêu đề", "summary_vi": "Tóm tắt", "specifications": "Thông số", "feedback": "Phản hồi"}


def verify_story(verifier, context):
    """[] when the verifier accepts every claim of the draft, else the reason as a problem."""
    draft = context["draft"]
    shown = {k: draft[k] for k in ("title_vi", "summary_vi", "evidence_quote", "specifications", "feedback")}
    data = dict(evidence=context["evidence"], other_sources=context["others"][:3], draft=shown)
    try:
        if VERIFY_CLAIMS:
            checked = verifier.ask("verify", VERIFY_CLAIMS_PROMPT, data, VERIFY_WITH_CLAIMS)
        else:
            checked = verifier.ask("verify", VERIFY_PROMPT, data, VERIFY)
    except ModelError as exc:
        return ["Chưa kiểm chứng được: " + str(exc)]
    if checked["supported"] is True:
        return []
    claims = [" ".join(c.casefold().split()) for c in checked.get("unsupported_claims") or [] if isinstance(c, str) and c.strip()]
    if VERIFY_CLAIMS and not claims:
        return []
    if claims:
        fields = {key: " ".join(draft[key].casefold().split()) for key in EDITORIAL_FIELDS}
        matched = [{key for key, text in fields.items() if re.search(rf"(?<!\w){re.escape(claim)}(?!\w)", text)}
                   for claim in claims]
        if all(matched):
            context["rejected_fields"] = set().union(*matched)
    reason = " ".join(checked["reason"].split())
    return ["Tóm tắt chưa được xác minh: " + (reason[:600] + "…" if len(reason) > 600 else reason)]


VERIFY_ACCEPT, VERIFY_REJECT = 0.3, 0.7
JEV_ACCEPT_LOW_FIRST = False  # benchmark candidate until the retained summaries have been checked
OVERCLAIM_REJECT = 0.85
VERIFY_VI = {"unsupported": "có chi tiết nguồn không có", "contradicts": "mâu thuẫn với nguồn",
             "overclaim": "trình bày quá mức nguồn cho phép"}


def jev_editorial_route(answers, *, accept_low_first):
    worst = max(answers, key=answers.get)
    low = answers[worst] <= VERIFY_ACCEPT
    if accept_low_first and low:
        return "accept"
    if worst == "overclaim" and answers[worst] < OVERCLAIM_REJECT and all(v < VERIFY_REJECT for k, v in answers.items() if k != worst):
        return "unsure"
    if answers[worst] >= VERIFY_REJECT:
        return "reject"
    return "accept" if low else "unsure"


def jev_verify(jev, context, cache):
    """J1: ("accept" | "reject" | "unsure" | "error", answers, problem). Any Noul >= 0.7 rejects, all <= 0.3 accept;
    the band between and any error go to the Luna verifier."""
    draft = context["draft"]
    summary = "\n".join(draft[k] for k in ("title_vi", "summary_vi", "specifications", "feedback") if draft.get(k))
    state = dict(evidence=context["evidence"][:6000], other_sources=[o["text"] for o in context["others"][:3]],
                 summary=summary)
    try:
        a = screen.ask(jev, "verify", state, screen.VERIFY, cache)
    except ModelError:
        return "error", None, None
    verdict = jev_editorial_route(a, accept_low_first=JEV_ACCEPT_LOW_FIRST)
    if verdict == "reject":
        worst = max(a, key=a.get)
        return "reject", a, f"Tóm tắt chưa được xác minh: Jev đánh giá {VERIFY_VI[worst]} ({a[worst]:.2f})"
    return verdict, a, None


def write_story(luna, story, verifier=None, jev=None, cache=None):
    """Vietnamese title and summary for one story; never raises. `verifier` defaults to the writer.
    A code-check repair may be followed by one content repair. Jev's routing thresholds still apply."""
    lead = story["lead"]
    try:
        context = draft_story(luna, story)
    except ModelError as exc:
        return dict(title=lead.get("title") or "", summary=MISSING, problems=["Chưa tóm tắt được: " + str(exc)],
                    verified_by="none")
    def verify(current):
        current.pop("rejected_fields", None)
        problems = list(current["problems"])
        # 01/12/2026 (soft number check): when the only problem left is a number the code cannot find in the sources,
        # the verifier reads the sources instead of hiding at once (a number may be derived or spelled out there).
        numbers_only = bool(problems) and all(p.startswith(NUMBER_PROBLEM) for p in problems)
        if problems and not numbers_only:
            return problems, "none", None
        if jev is not None:
            verdict, answers, problem = jev_verify(jev, current, cache if cache is not None else screen.Cache(None))
            verified_by = "jev" if verdict in ("accept", "reject") else f"luna ({verdict})"
            found = [problem] if problem else ([] if verdict == "accept" else verify_story(verifier or luna, current))
        else:
            found, verified_by, answers = verify_story(verifier or luna, current), "luna", None
        if numbers_only:
            context["numbers_reviewed"] = problems
            if found:
                current.pop("rejected_fields", None)
            found = problems + found if found else []  # keep the number reason only when the verifier also rejects
        return found, verified_by, answers

    problems, verified_by, jev_answers = verify(context)
    if any(p.startswith("Tóm tắt chưa được xác minh:") for p in problems):
        try:
            fields = context.get("rejected_fields")
            context.update(context["rewrite"](context["draft"], problems, fields))
        except ModelError:
            pass  # preserve the failed verification result
        else:
            problems, verified_by, jev_answers = verify(context)
    draft = context["draft"]
    country_trace, text_country = draft_country(context["first_draft"], draft, context["sources"])
    result = dict(title=draft["title_vi"] or lead.get("title") or "", summary=draft["summary_vi"] or MISSING,
                  specifications=draft["specifications"], feedback=draft["feedback"], quote=context["quote"],
                  problems=problems, text_country=text_country, country_trace=country_trace,
                  editorial_evidence=context["evidence_level"],
                  draft_evidence=dict(id=draft.get("evidence_id"), url=context["quote_url"], quote=context["quote"]),
                  verified_by=verified_by, jev_verify=jev_answers, draft_rewrites=context["rewrites"],
                  numbers_reviewed=context.get("numbers_reviewed"), quote_rejects=context.get("quote_rejects") or None,
                  draft_shown=dict(
                      title_vi=draft["title_vi"], summary_vi=draft["summary_vi"]))
    if problems:
        rejected = context.get("rejected_fields")
        invalid = rejected or EDITORIAL_FIELDS.keys()
        for key, output, fallback in (("title_vi", "title", fallback_title(lead, context["evidence"])),
                                      ("summary_vi", "summary", MISSING), ("specifications", "specifications", ""),
                                      ("feedback", "feedback", "")):
            if key in invalid:
                result[output] = fallback
        if rejected:
            reason = problems[0].split(": ", 1)[-1]
            result["problems"] = [f"{label} chưa được xác minh: {reason}" for key, label in EDITORIAL_FIELDS.items() if key in rejected]
    return result


PLACEHOLDER_TITLE = re.compile(r"^(?:\w+ public (?:post|video|comment|reply))$", re.IGNORECASE)
FALLBACK_TITLES = True


def fallback_title(lead, evidence=None):
    """The source's own title when a summary is hidden. 01/12/2026: a title that is only a site name ("한방통신사") or a
    platform placeholder ("TikTok public post") says nothing; the first sentence of the evidence (still source text) is
    used instead, cut at 140 characters."""
    title = " ".join((lead.get("title") or "").split())
    if not FALLBACK_TITLES:
        return title or MISSING
    text = " ".join((evidence or lead.get("evidence_excerpt") or "").split())
    useless = (not title or PLACEHOLDER_TITLE.match(title)
               or (len(title) < 12 and title not in text))
    if not useless or not text:
        return title or MISSING
    first = re.split(r"(?<=[.!?。！？])\s*", text, maxsplit=1)[0]
    return first if len(first) <= 140 else first[:139].rstrip() + "…"


def country_places(quote):
    text = re.sub(r"#[^\s]+", " ", quote)
    places = set(countries.mentions(text))
    places.update(code for code, names in countries.COUNTRY_QUOTE_ALIASES.items()
                  if any(re.search(rf"(?<!\w){re.escape(name)}(?!\w)", text, re.I) for name in names))
    return places


def country_proposal(draft, sources):
    code = (draft.get("country") or "").strip().upper()
    code = "GB" if code == "UK" else code
    quote = " ".join((draft.get("country_evidence") or "").split()).strip("\"'“”‘’«»「」『』 ").rstrip("….")
    url = next((url for url, text in sources.items() if quote and quote in text), None)
    result = dict(code=code, evidence=quote, url=url)
    if not code:
        return dict(result, reason="no_code")
    if code not in countries.COUNTRY_CODES:
        return dict(result, reason="invalid_code")
    if not url:
        return dict(result, reason="quote_not_found" if quote else "no_quote")
    mentions = country_places(quote)
    if not mentions and code in countries.ISO_NAMES_VI:
        name = countries.ISO_NAMES_VI[code]
        if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", re.sub(r"#[^\s]+", " ", quote), re.I):
            mentions.add(code)
    reason = "multiple_places" if len(mentions) > 1 else "place_mismatch" if mentions - {code} else "grounded" if mentions else "weak_place"
    return dict(result, reason=reason)


def accepted_country(proposal):
    if proposal["reason"] not in {"grounded", "weak_place"}:
        return None
    result = {key: proposal[key] for key in ("code", "evidence", "url")}
    if proposal["reason"] == "weak_place":
        result["unconfirmed"] = True
    return result


def grounded_country(draft, sources):
    return accepted_country(country_proposal(draft, sources))


def draft_country(first, final, sources):
    initial = country_proposal(first, sources)
    trace = {"draft": initial}
    if first is final:
        return trace, accepted_country(initial)
    revised = country_proposal(final, sources)
    trace["rewrite"] = revised
    if initial["reason"] == "grounded" and revised["reason"] == "grounded" and initial["code"] != revised["code"]:
        trace["conflict"] = True
        return trace, None
    chosen = initial if initial["reason"] == "grounded" and revised["reason"] != "grounded" else revised
    return trace, accepted_country(chosen)


COUNTRY_REVIEW_LIMIT = 24
# 09/12/2026 (owner): a research paper goes to the fifth dimension "Khác (nghiên cứu, trải nghiệm)" (golden `out`;
# test 6/6 research items are `out`).
RESEARCH_TO_OTHER = True
RESEARCH_KINDS = {"research", "research_reference"}
# 09/12/2026: second dimension when Jev's top two are within screen.ALT_MARGIN (column "Chiều phụ", one value per cell)
ALT_DIMENSION = True
REVIEW_DISPUTED = True  # 09/12/2026: review text_model countries that differ from the page's own country
COUNTRY_REVIEW_PROMPT = """Xác định thị trường mà tin nói tới. Chỉ dùng các đoạn nguồn được cung cấp.
Trả status single nếu có một nước, multiple nếu nội dung chính nói về nhiều thị trường, unknown nếu thiếu căn cứ.
Với single, trả mã ISO alpha-2 và role là event, service, study hoặc market theo vai trò của địa danh.
Nơi cơ quan báo chí đặt trụ sở, ngôn ngữ, tên thương hiệu và hashtag đứng riêng không đủ làm căn cứ.
Với single hoặc multiple, trả source_id và country_evidence nguyên văn từ đúng một nguồn, nêu nơi diễn ra
sự kiện, dịch vụ, địa điểm tuyển người tham gia nghiên cứu hoặc thị trường áp dụng. Có thể nêu tên cơ sở
khi đoạn trích cho thấy đó là nơi diễn ra dịch vụ hoặc nghiên cứu. Với unknown, để trống các trường khác."""
COUNTRY_REVIEW_SCHEMA = schema(status=STRING, country=STRING, role=STRING, source_id=STRING, country_evidence=STRING)


def review_country(reviewer, story):
    excerpts = {}
    for record in [story["lead"], *story["members"]]:
        text, level = evidence_for(record)
        if level == "excerpt" and record["url"] not in excerpts:
            excerpts[record["url"]] = " ".join(text.split())
        if len(excerpts) == 5:
            break
    if not excerpts:
        return {"reason": "no_excerpt", "country": None}
    indexed = {f"S{i}": pair for i, pair in enumerate(excerpts.items(), 1)}
    try:
        answer = reviewer.ask("country_review", COUNTRY_REVIEW_PROMPT,
                              [{"id": key, "text": text} for key, (_, text) in indexed.items()], COUNTRY_REVIEW_SCHEMA)
    except ModelError:
        return {"reason": "model_unavailable", "country": None}
    source_id = answer.get("source_id")
    url, text = indexed.get(source_id, (None, ""))
    proposal = country_proposal(answer, {url: text} if url else {})
    proposal["role"] = answer.get("role") or ""
    proposal["status"] = answer.get("status") or ""
    if proposal["status"] == "multiple" and proposal["url"] and len(country_places(proposal["evidence"])) > 1:
        return {"reason": "multiple", "proposal": proposal, "country": None}
    if proposal["status"] != "single":
        return {"reason": "unknown", "proposal": proposal, "country": None}
    if proposal["role"] not in {"event", "service", "study", "market"}:
        return {"reason": "indirect_role", "proposal": proposal, "country": None}
    reason = proposal["reason"]
    return {"reason": reason, "proposal": proposal,
            "country": accepted_country(proposal) if reason == "grounded" else None}


class AuthorCountry:
    """OpenAlex lookup by DOI, cached in data/openalex_country_cache.json (also misses, so a rerun calls nothing)."""

    def __init__(self, path=ROOT / "data" / "openalex_country_cache.json", fetch=None):
        import threading
        self.path, self.fetch = Path(path), fetch or self._fetch
        self.rows = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        self.lock = threading.Lock()

    @staticmethod
    def _fetch(url):
        from urllib.error import HTTPError, URLError
        from urllib.request import Request, urlopen
        for attempt in range(3):
            try:
                with urlopen(Request(url, headers={"User-Agent": "bc53-weekly-report"}), timeout=20) as response:
                    return json.load(response)
            except HTTPError as exc:
                if exc.code == 404:
                    return None
                if exc.code not in (429, 500, 502, 503, 504) or attempt == 2:
                    raise
            except (TimeoutError, URLError):
                if attempt == 2:
                    raise
            import time
            time.sleep(2 * (attempt + 1))

    def __call__(self, record):
        doi = countries.doi_of(record)
        if not doi:
            return None
        with self.lock:
            if doi in self.rows:
                return self.rows[doi]
        try:
            code = countries.openalex_authors(doi, self.fetch)
        except Exception:
            return None  # not cached: try again next run
        with self.lock:
            self.rows[doi] = code
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.rows, ensure_ascii=False, indent=0), encoding="utf-8")
        return code


YOUTUBE_VIDEO = re.compile(r"^https://(?:www\.|m\.)?youtube\.com/(?:watch\?v=|shorts/)([A-Za-z0-9_-]{11})(?:$|[?&])")


class YouTubeChannels:
    """Country a YouTube channel declares (channels.snippet.country), by video id, through the YouTube Data API on the
    free quota: 2 requests per 50 videos. Cached in data/youtube_channel_country.json, misses too ("").
    01/12/2026: on weeks 16-29/11 the channel's country matched the country named in the text for 101 of 133 videos
    (76%, like the single-country languages) and gave one to 169 of 268 videos that had none."""

    def __init__(self, path=ROOT / "data" / "youtube_channel_country.json", fetch=None, key=None):
        import threading
        self.path, self.fetch = Path(path), fetch or self._fetch
        self.key = key if key is not None else os.environ.get("BC53_YOUTUBE_KEY") or _dotenv("BC53_YOUTUBE_KEY")
        self.rows = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}
        self.lock = threading.Lock()

    def _fetch(self, endpoint, ids):
        from urllib.parse import urlencode
        from urllib.request import Request, urlopen
        query = urlencode({"part": "snippet", "id": ",".join(ids), "maxResults": 50})
        request = Request(f"https://www.googleapis.com/youtube/v3/{endpoint}?{query}", headers={"X-Goog-Api-Key": self.key})
        with urlopen(request, timeout=30) as response:
            return json.load(response).get("items", [])

    def prime(self, records):
        """One lookup for every video not cached yet; network failures leave them uncached (tried next run)."""
        ids = sorted({m.group(1) for r in records if (m := YOUTUBE_VIDEO.match(r.get("url") or ""))} - set(self.rows))
        if not ids or not self.key:
            return
        try:
            channel_of = {}
            for start in range(0, len(ids), 50):
                for item in self.fetch("videos", ids[start:start + 50]):
                    channel_of[item["id"]] = item["snippet"]["channelId"]
            channels = sorted(set(channel_of.values()))
            country = {}
            for start in range(0, len(channels), 50):
                for item in self.fetch("channels", channels[start:start + 50]):
                    country[item["id"]] = (item.get("snippet") or {}).get("country") or ""
        except Exception:  # noqa: BLE001 - the report never waits on this lookup
            return
        with self.lock:
            for video in ids:
                self.rows[video] = country.get(channel_of.get(video), "")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.rows, ensure_ascii=False, indent=0), encoding="utf-8")

    def __call__(self, record):
        if record.get("kind") == "comment":
            return None  # a commenter is not the channel owner
        match = YOUTUBE_VIDEO.match(record.get("url") or "")
        code = self.rows.get(match.group(1)) if match else None
        code = "GB" if code == "UK" else code
        return code if code in countries.COUNTRIES else None


def _dotenv(name):
    path = ROOT / ".env"
    if path.exists():
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            if line.startswith(name + "="):
                return line.split("=", 1)[1].strip()
    return ""


def country_hints(story, channel_country=None):
    hints = {(record["country"], record["country_basis"]) for record in [story["lead"], *story["members"]]
             if record.get("country") and record.get("country_basis") in countries.HINT_NOTE}
    for basis, code in (("channel", channel_country(story["lead"]) if channel_country is not None else None),
                        ("language", countries.language_country(story["lead"].get("language")))):
        if code:
            hints.add((code, basis))
    return [dict(code=code, basis=basis) for code, basis in sorted(hints)]


def story_country(story, author_country, channel_country=None):
    """Prefer the location of the story over the route and the source's own location."""
    records = [story["lead"], *story["members"]]
    titles = {r["country"] for r in records if r.get("country") and r.get("country_basis") == "text_title"
              and r.get("country_confidence") != "medium"}
    if len(titles) > 1:
        return None, "unknown"
    if titles:
        return next(iter(titles)), "text_title"
    proposed = story.get("text_country")
    if proposed and not proposed.get("unconfirmed"):
        return proposed["code"], "text_model"
    if proposed:
        return proposed["code"], "text_hint"
    uncertain_titles = {r["country"] for r in records if r.get("country") and r.get("country_basis") == "text_title"}
    bodies = {r["country"] for r in records if r.get("country") and r.get("country_basis") == "text_body"}
    if len(uncertain_titles | bodies) > 1:
        return None, "unknown"
    if uncertain_titles:
        return next(iter(uncertain_titles)), "title_hint"
    if bodies:
        return next(iter(bodies)), "text_body"
    for record in records:
        basis = record.get("country_basis") or "rules"
        if record.get("country"):
            return record["country"], basis
    lead = story["lead"]
    if lead.get("kind") == "research" and author_country:
        code = author_country(lead)
        if code in countries.COUNTRY_CODES:
            return code, "author"
    if channel_country is not None and (code := channel_country(lead)):
        return code, "channel"
    code = countries.language_country(lead.get("language"))
    return (code, "language") if code else (None, "unknown")


DIRECT_COUNTRY_BASES = {"text_title", "text_model", "review_model"}


def previous_country_labels(folder, snapshot):
    manifest = folder / "manifest.json"
    decisions = folder / "decisions.json"
    if not manifest.is_file() or not decisions.is_file():
        return {}
    if json.loads(manifest.read_text(encoding="utf8")).get("snapshot_sha256") != hashlib.sha256(snapshot.read_bytes()).hexdigest():
        return {}
    return {row["item_id"]: row for row in json.loads(decisions.read_text(encoding="utf8")) if row.get("country")}


def home_country(record):
    """The one country that the page's own signals point to (country-code domain, or a language spoken in one
    country), or None."""
    codes = {countries.domain_country(record.get("url")), countries.language_country(record.get("language"))} - {None}
    return next(iter(codes)) if len(codes) == 1 else None


def review_country_batch(stories, reviewer, previous, workers):
    candidates = []
    for story in stories:
        old = previous.get(story["item_id"], {})
        lost = bool(old.get("country") and not story["country"] and old.get("member_ids") == story.get("member_ids"))
        trace = story.setdefault("country_trace", {})
        if lost:
            trace["previous"] = {"code": old["country"], "basis": old["country_basis"]}
        # 09/12/2026: a place the summary writer read can be a place the story only mentions (a Korean report on a
        # Shanghai centre); when it differs from the page's own country, the reviewer looks again.
        home = home_country(story["lead"])
        disputed = REVIEW_DISPUTED and story["country_basis"] == "text_model" and home is not None and home != story["country"]
        if disputed:
            trace["home"] = home
        if (story["country_basis"] not in DIRECT_COUNTRY_BASES or disputed) and any(
                evidence_for(r)[1] == "excerpt" for r in story["members"]):
            candidates.append((lost, bool(trace.get("conflict")) or disputed, not story["country"], story))
    selected = [item[-1] for item in sorted(candidates, key=lambda item: item[:3], reverse=True)[:COUNTRY_REVIEW_LIMIT]]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for story, decision in zip(selected, pool.map(lambda s: review_country(reviewer, s), selected)):
            story["country_trace"]["review"] = decision
            if decision["country"]:
                resolved = decision["country"]
                story.update(country=resolved["code"], country_basis="review_model", text_country=resolved)
            elif decision["reason"] == "multiple":
                story.update(country=None, country_basis="multiple")
    return len(candidates), len(selected)


def country_cell(code, basis):
    if not code:
        return MISSING
    note = countries.BASIS_NOTE.get(basis)
    return f"{country_label(code)} ({note})" if note else country_label(code)


CALL_FLOOR, CALLS_PER_RECORD = 3000, 10


def call_budget(records):
    """Ceiling of live calls for each model client of one build: a guard against a runaway loop, not a spending plan.
    The busiest client needs at most 9 successful calls per record (Luna); the rest of the margin is for retries.
    A fixed 3,000 ran out on 30/11/2026 and left 830 of 1,381 stories without a ranking score."""
    return CALL_FLOOR + CALLS_PER_RECORD * records


class CachedModel:
    """Same request, same answer: a rerun of a week costs nothing and reproduces the same text."""

    def __init__(self, model, path):
        import threading
        self.model, self.path, self.calls = model, Path(path), model.calls
        self.refused = getattr(model, "refused", [])
        self.lock = threading.Lock()
        self.rows = {}
        if self.path.exists():
            for line in self.path.read_text(encoding="utf-8").split("\n"):
                if line.strip():
                    row = json.loads(line)
                    self.rows[row["key"]] = row["answer"]

    def ask(self, stage, prompt, data, schema):
        key = screen.key_for(stage, [prompt, data], schema)
        if key in self.rows:
            return self.rows[key]
        answer = self.model.ask(stage, prompt, data, schema)
        with self.lock:
            self.rows[key] = answer
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as out:
                out.write(json.dumps(dict(key=key, answer=answer), ensure_ascii=False) + "\n")
        return answer


# ---------- numbers: compare values, not spellings ----------

MULTIPLIERS = {"万": 1e4, "萬": 1e4, "vạn": 1e4, "만": 1e4, "億": 1e8, "억": 1e8, "千": 1e3, "천": 1e3, "mila": 1e3, "mil": 1e3, "nghìn": 1e3,
               "ngàn": 1e3, "k": 1e3, "triệu": 1e6, "million": 1e6, "millions": 1e6, "millones": 1e6, "juta": 1e6,
               "milioni": 1e6, "miljoen": 1e6, "milhões": 1e6, "tỷ": 1e9, "billion": 1e9, "百万": 1e6,
               # 01/12/2026: Hungarian, Thai, Turkish and Indonesian scales seen in hidden summaries (3,3 millió;
               # 16 ล้านบาท) or likely in the same sources.
               "millió": 1e6, "milliárd": 1e9, "ล้าน": 1e6, "แสน": 1e5, "หมื่น": 1e4, "milyon": 1e6, "milyar": 1e9,
               "miliar": 1e9, "ribu": 1e3, "rb": 1e3, "mln": 1e6, "mld": 1e9, "milliard": 1e9, "milliards": 1e9}
UNITS = [re.escape(u) if u != "triệu" else r"triệu(?!\s+chứng\b)" for u in sorted(MULTIPLIERS, key=len, reverse=True)]
# 01/12/2026: the letter check after a unit is Latin only (à-ɏ, Ḁ-ỹ hold every Vietnamese letter); "à-ỹ" also spanned
# Thai, so "16 ล้านบาท" lost its unit and a correct "16 triệu baht" was hidden.
VALUE = re.compile(r"(?<![\d.,])(\d+(?:[.,]\d+)*)(?![\d])(?:\s*(" + "|".join(UNITS)
                   + r")(?![a-zà-ɏḀ-ỹ]))?", re.I)
SPACED_THOUSANDS = re.compile(r"(?<![\d.,])\d{1,3}(?:[ \u00a0\u202f]\d{3})+(?![\d.,])")
DOMAIN = re.compile(r"https?://[^\s<>()]+|(?<![\w@])(?:[a-z0-9][a-z0-9-]*\.)+[a-z]{2,12}\b", re.I)
KOREAN_SCALES = {"억": 1e8, "천만": 1e7, "만": 1e4, "천": 1e3}
KOREAN_NUM = r"\d+(?:[.,]\d+)*"
KOREAN_SCALE = r"천만|억|만|천"
KOREAN_VALUE = re.compile(rf"(?<![\d.,])(?P<quantity>(?:{KOREAN_NUM}\s*여?\s*(?:{KOREAN_SCALE})\s*)+"
                          rf"(?:{KOREAN_NUM}\s*)?)(?P<measure>원대?|㎡|m²)")
ENGLISH_ONES = dict(zip("one two three four five six seven eight nine".split(), range(1, 10)))
ENGLISH_TENS = dict(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10)))
ENGLISH_NUMBERS = {**ENGLISH_ONES, **ENGLISH_TENS, **dict(zip(
    "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split(), range(10, 20)))}
NUMBER_PROBLEM = "Có con số không thấy trong nguồn"
# Words that stand for a number in the sources (01/12/2026): Spanish/Portuguese "cuarentena" is the 40-day postpartum
# period, so a summary saying "40 ngày" is not inventing the 40.
NUMBER_WORDS = {"cuarentena": 40.0, "quarentena": 40.0, "fortnight": 14.0, "quincena": 15.0}
NUMBER_WORD = re.compile(r"(?<![\w])(" + "|".join(NUMBER_WORDS) + r")(?!\w)", re.IGNORECASE)
ENGLISH_QUANTITY = re.compile(
    r"\b(" + "|".join(ENGLISH_NUMBERS) + r")(?:[- ](" + "|".join(ENGLISH_ONES) + r"))?"
    r"(?=[\s-]+(?:percent|days?|weeks?|months?|years?|states?|participants?|people|women|rooms?)\b)", re.I)
TURKISH_TENS = {"yirmi": 20, "otuz": 30, "kırk": 40, "elli": 50, "altmış": 60,
                "yetmiş": 70, "seksen": 80, "doksan": 90}
TURKISH_QUANTITY = re.compile(
    r"\b(?:(yüz|bin)\s+)?(" + "|".join(TURKISH_TENS) + r")(?=\s+(?:gün|hafta|ay|yıl)\b)", re.I)


def decimal_value(raw):
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", raw):
        return float(re.sub(r"[.,]", "", raw))
    return float(raw.replace(",", "."))


def korean_value(quantity):
    parts = re.findall(rf"({KOREAN_NUM})\s*여?\s*({KOREAN_SCALE})?", quantity)
    return sum(decimal_value(raw) * KOREAN_SCALES.get(scale, 1) for raw, scale in parts)


def values(text):
    """Absolute values of the numbers in a text: 179만 = 1,79 triệu = 1790000; 43mila = 43.000 = 43000."""
    text = DOMAIN.sub(" ", text or "")
    text = SPACED_THOUSANDS.sub(lambda match: re.sub(r"\s", "", match.group()), text)
    out = {korean_value(m["quantity"]) for m in KOREAN_VALUE.finditer(text)}
    out |= {NUMBER_WORDS[m.group(1).lower()] for m in NUMBER_WORD.finditer(text)}
    text = KOREAN_VALUE.sub(" ", text)
    for match in ENGLISH_QUANTITY.finditer(text):
        first, second = (part.lower() if part else "" for part in match.groups())
        if not second or first in ENGLISH_TENS:
            out.add(float(ENGLISH_NUMBERS[first] + ENGLISH_ONES.get(second, 0)))
    for match in TURKISH_QUANTITY.finditer(text):
        word = match[2].replace("I", "ı").lower()
        if not match[1] and word in TURKISH_TENS:
            out.add(float(TURKISH_TENS[word]))
    for match in VALUE.finditer(text):
        raw, unit = match.group(1), (match.group(2) or "").lower()
        try:
            number = decimal_value(raw)
        except ValueError:
            continue
        out.add(round(number * MULTIPLIERS.get(unit, 1), 6))
    return out


def unsupported_values(written, evidence):
    """Numbers in the summary that no number in the sources equals, after units (BRD 3.6: nothing beyond the
    source). Whole numbers 0-12 are not checked: sources often spell them out ("two areas", "두 곳")."""
    known = values(evidence)
    missing = []
    for value in sorted(values(written)):
        if value.is_integer() and 0 <= value <= 12:
            continue
        if not any(abs(value - k) <= 0.005 * max(abs(k), 1) for k in known):
            missing.append(str(int(value)) if value.is_integer() else f"{value:g}")  # never "6e+09"
    return missing


def readable_number(value):
    """6000000000 -> "6.000.000.000", 41.1 -> "41,1": the reason is shown to readers, never "6e+09" (01/12/2026)."""
    if float(value).is_integer():
        return f"{int(value):,}".replace(",", ".")
    return f"{value:,.6f}".rstrip("0").rstrip(".").replace(",", " ").replace(".", ",").replace(" ", ".")


# Scripts that are not Vietnamese: Greek, Cyrillic, Hebrew, Arabic, Devanagari, Thai, kana, CJK, Hangul.
FOREIGN_SCRIPT = ("Ͱ-ϿЀ-ӿ֐-׿؀-ۿݐ-ݿऀ-ॿ฀-๿"
                  "぀-ヿ㐀-䶿一-鿿가-힯יִ-﷿ﹰ-﻿")
FOREIGN_CHAR = re.compile(f"[{FOREIGN_SCRIPT}]")
# A Vietnamese word running straight into another script ("làmพ่อแม่", "Miזם"); a brand such as "熊猫布布Pro" is fine.
LATIN_WORD = "A-Za-zÀ-ɏḀ-ỿ"
GLUED = re.compile(f"[{LATIN_WORD}]+[{FOREIGN_SCRIPT}]+")
GLUED_SOURCE_NAME = re.compile(rf"(?<![{LATIN_WORD}])(tại|ở|của|với|từ)([{FOREIGN_SCRIPT}]+)\s+\(([A-Za-z][^()\n]{{0,48}})\)", re.IGNORECASE)
VN_MARKED = set("đĐ") | {chr(c) for c in range(0x00c0, 0x1f00)
                         if chr(c).isalpha() and len(unicodedata.normalize("NFD", chr(c))) > 1}


# The prompt calls the source "evidence"; drafts of 23/11/2026 wrote "Theo evidence, …" and "Evidence nêu …".
EVIDENCE_WORD = re.compile(r"\b(theo|trong|của)?(\s*)\bevidence\b(?=\s*(?:,|nêu|cho biết|ghi|mô tả|đề cập|nói|có))",
                           re.IGNORECASE)


def plain_source_word(text):
    """Replace the prompt's word "evidence" with "bài viết" where a draft used it as a Vietnamese noun."""
    def replace(match):
        lead, space = match.group(1), match.group(2)
        if lead:
            return lead + space + "bài viết"
        start = not text[:match.start()].strip() or text[:match.start()].rstrip().endswith((".", "!", "?", ":"))
        return space + ("Bài viết" if start else "bài viết")
    return EVIDENCE_WORD.sub(replace, text)


def normalize_editorial_names(text, source):
    """Separate a glued Vietnamese word from a source name with an existing Latin rendering."""
    def replace(match):
        connector, original, alias = match.groups()
        return f"{connector} {alias} ({original})" if original in source else match.group()

    return GLUED_SOURCE_NAME.sub(replace, text)


def script_problems(draft, source=None):
    """The written fields must be Vietnamese (18/11/2026, việc 38). Original names in brackets are allowed, as the
    prompt asks; text mostly in another script, a word glued to another script or an English-only summary is not.
    With `source` (việc 49): a letter from a script the source never uses (Armenian "դեռ" in a Japanese post)."""
    problems = []
    for key, name in (("title_vi", "tiêu đề"), ("summary_vi", "tóm tắt"), ("specifications", "thông số"),
                      ("feedback", "phản hồi")):
        text = draft.get(key) or ""
        letters = [c for c in text if c.isalpha()]
        foreign = FOREIGN_CHAR.findall(text)
        if letters and len(foreign) > 0.4 * len(letters):
            problems.append(f"Phần {name} không viết bằng tiếng Việt")
        else:
            for mixed in GLUED.findall(text):
                if source is None or not re.search(rf"(?<![{LATIN_WORD}]){re.escape(mixed)}", source):
                    problems.append(f"Phần {name} lẫn chữ nước ngoài giữa từ tiếng Việt: " + mixed)
                    break
    latin = [c for c in draft.get("summary_vi") or "" if c.isalpha() and not FOREIGN_CHAR.match(c)]
    if len(latin) >= 40 and sum(c in VN_MARKED for c in latin) < 0.05 * len(latin):
        problems.append("Phần tóm tắt không viết bằng tiếng Việt")
    if source is not None:
        used = {_script(c) for c in source if c.isalpha()}
        for key, name in (("title_vi", "tiêu đề"), ("summary_vi", "tóm tắt")):
            stray = sorted({c for c in draft.get(key) or "" if c.isalpha() and _script(c) not in used | {"latin"}})
            if stray:
                problems.append(f"Phần {name} có chữ không có trong nguồn: " + "".join(stray[:10]))
    return problems


def _script(char):
    """Coarse script of a letter: "latin" (Vietnamese included) or the first word of its Unicode name."""
    if char.isascii() or "À" <= char <= "ɏ" or "Ḁ" <= char <= "ỿ":
        return "latin"
    name = unicodedata.name(char, "")
    return name.split(" ")[0] if name else "unknown"


# ---------- the pipeline ----------

SCOPE_IN, SCOPE_BOTH = 0.5, 0.7


def scopes_of(a):
    """Jev scopes of a kept story. A scope counts from SCOPE_IN; both count only when both answers reach SCOPE_BOTH,
    otherwise the story keeps the stronger one (owner decision 26/11/2026, option B: at 0.5 about 66 of the 75 stories
    between 0.5 and 0.7 in week 16/11 were really one scope). Neither scope: postpartum care, as before."""
    c, p = a["scope_confinement"], a["scope_postpartum"]
    if c >= SCOPE_BOTH and p >= SCOPE_BOTH:
        return ["confinement", "postpartum_care"]
    if c >= SCOPE_IN or p >= SCOPE_IN:
        return ["confinement"] if c >= p else ["postpartum_care"]
    return ["postpartum_care"]


def build(monday, *, jev, luna, out_dir=None, blocklist=None, history=None, workers=8, snapshot_dir=WEEKLY,
          cache=None, gated=None, author_country=None, channel_country=None, previous_top=None,
          variant=OFFICIAL_VARIANT, shadow_jev=None,
          selective_scope=True, scope_jev=None, parallel_a=False, sjf_only=False, detail_jev=None, export=None,
          floor_usefulness=screen.FLOOR_USEFULNESS, country_reviewer=None):
    """variant "v1": the report as sent until 19/11/2026. "v2" (docs/Jev Usage Review 2026-11-18.md): Jev also merges
    news stories (J2) and checks summaries before Luna (J1); battery screen-v2 adds the re-rank Nouls (J3, ranking R5,
    used for the file) and the ad-gain Noul (J4). "v3" (official from 19/11/2026, docs/System Upgrade 2026-11-19.md):
    J1, J2 on social posts too, battery screen-v3 (ad gain at 0.2, policy news -> market), "high" stories with a low
    scope go to Luna, ranking R2. "v4" (official from 25/11/2026, docs/Jev Review 2026-11-25.md): v3 with battery
    screen-v4 (15 Nouls/Scores; 5 dropped) and route_v4 (the owner's two exclusion rules at 0.85 for every tier)."""
    if variant not in VARIANTS:
        raise ValueError("variant phải là " + ", ".join(VARIANTS))
    v2, v3, v4 = variant == "v2", variant in ("v3", "v4"), variant == "v4"  # v4 = v3 with battery screen-v4
    selective_scope = v4 and selective_scope
    sjf_only = v4 and sjf_only
    parallel_a = v4 and parallel_a and not sjf_only
    if sjf_only:
        shadow_jev = None
    detail_jev = detail_jev if detail_jev is not None else jev
    jev_checks = v2 or v3  # J1 + J2
    cache = cache if cache is not None else screen.Cache()
    snapshot, manifest_path, extra_path = snapshot_paths(monday, snapshot_dir)
    # 01/12/2026: a caller that stubs the OpenAlex lookup (tests) gets no YouTube lookup either, unless it passes one.
    author_country_default = author_country is None
    author_country = AuthorCountry() if author_country is None else author_country
    if not snapshot.exists():
        raise FileNotFoundError(f"Chưa có snapshot tuần {snapshot.name}; chạy run_weekly.ps1 trước")
    stage_ms = Counter()
    stage_calls = defaultdict(list)
    clients = {id(client): client for client in (jev, detail_jev, shadow_jev, scope_jev if selective_scope else None)
               if client is not None}
    luna_clients = [luna] + ([country_reviewer] if country_reviewer is not None and country_reviewer is not luna else [])
    call_lists = {id(client.calls): client.calls for client in (*clients.values(), *luna_clients)}
    call_offsets = {key: len(calls) for key, calls in call_lists.items()}
    active_stage = None
    stage_started = perf_counter()

    def mark(key, name=None, **metadata):
        nonlocal active_stage, stage_started
        now = perf_counter()
        if active_stage:
            stage_ms[active_stage] += (now - stage_started) * 1000
            stage_calls[active_stage].extend(call for key, calls in call_lists.items() for call in calls[call_offsets[key]:])
        call_offsets.update((key, len(calls)) for key, calls in call_lists.items())
        active_stage, stage_started = key, now
        if name:
            telemetry.stage(name, **metadata)

    mark("merge", "Đọc snapshot & gộp tin")
    records = read_jsonl(snapshot)
    extra = read_jsonl(extra_path)
    window = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {}
    reference = datetime.fromisoformat(window.get("snapshot_at") or datetime.now(timezone.utc).isoformat()).astimezone(VN).date()
    if window.get("window_until"):
        until = datetime.fromisoformat(window["window_until"])
        reference = min(reference, until.astimezone(VN).date())  # freshness as of the week's end, also for old weeks
        # A week cut again later must not take undated records first seen after it (they belong to a later week).
        records = [r for r in records if r.get("window_basis") != "first_seen"
                   or datetime.fromisoformat(str(r.get("first_seen_at")).replace("Z", "+00:00")) < until]
    blocklist = load_blocklist() if blocklist is None else blocklist
    weekly_run = history is None  # a custom period passes history=set(); read before it is filled below
    history = history_ids(exclude_week=monday) if history is None else history
    outcome = {}  # url -> outcome for sheet 2

    usable = []
    seeded = seeding(records)
    for record in records:
        if blocked(record["url"], blocklist):
            outcome[record["url"]] = "drop:blocked"
        elif record["url"] in seeded:
            outcome[record["url"]] = "drop:seeding"
        elif record.get("kind") == "baseline":
            outcome[record["url"]] = "pending:baseline"
        else:
            usable.append(record)
    story_list = stories(usable)
    merges = []
    if jev_checks:
        story_list, merges = merge_same_event(jev, story_list, cache, workers=workers, social=v3)
    for story in story_list:
        story["item_id"] = item_id(story["lead"])
        story["member_ids"] = sorted({item_id(r) for r in story["members"]})
    fresh_stories = [s for s in story_list if not set(s["member_ids"]) & history]
    for story in story_list:
        if story not in fresh_stories:
            for record in story["members"]:
                outcome[record["url"]] = "drop:published_before"

    mark("screen", "Sàng lọc", stories=len(fresh_stories), merges=len(merges))
    questions = screen.SCREEN_V4 if v4 else screen.QUESTIONS_V3 if v3 else screen.QUESTIONS_V2 if v2 else screen.QUESTIONS
    route_of = screen.route_v4 if v4 else screen.route
    stray = {s["item_id"] for s in fresh_stories if v4 and screen.stray_comment(s["lead"])}
    judged = screen.judge_all(jev, [s["lead"] for s in fresh_stories if s["item_id"] not in stray], workers=workers,
                              cache=cache, questions=questions)
    judge_name = "Luna" if "luna" in str(getattr(jev, "model", "")) else "Jev"  # screen_luna.LunaJudge in the same seat
    to_luna = []
    dimension_of = screen.dimension_v3 if v3 else screen.dimension
    for story in fresh_stories:
        if story["item_id"] in stray:
            story.update(evidence=screen.evidence_for(story["lead"])[1], answers=None, jev_error=None, route="drop",
                         route_reason=screen.STRAY_COMMENT_REASON, flags=[])
            continue
        j = judged[story["lead"]["url"]]
        story.update(evidence=j["evidence"], answers=j["answers"], jev_error=j["error"])
        route, reason = route_of(story["lead"], j)
        a = j["answers"]
        if v3 and route == "keep" and reason == "Mức high" and screen.scope_p(a) < screen.HIGH_REVIEW_SCOPE:
            route, reason = "luna", "Mức high nhưng Jev chấm phạm vi thấp"  # việc 54: Luna decides, not the keyword
        story.update(route=route, route_reason=reason.replace("Jev", judge_name), flags=[])
        if route == "luna" or (route == "keep" and a and not v4 and dimension_of(a) is None):
            to_luna.append(story)  # v4: the dimension Nouls come with the detail request, after routing
    with ThreadPoolExecutor(max_workers=workers) as pool:
        decisions = list(pool.map(lambda s: _safe(classify_with_luna, luna, s), to_luna))
    for story, decision in zip(to_luna, decisions):
        story["luna"] = decision
        if story["route"] == "luna":
            if decision is None:
                story.update(route="keep")
                story["flags"].append("Chưa xác định được phạm vi")
            elif decision.get("disposition") == "reject" or not decision.get("scopes"):
                story.update(route="drop", route_reason="Luna loại: " + decision.get("reason", ""))
            else:
                story.update(route="keep")
                if decision.get("disposition") == "review":
                    story["flags"].append("Phạm vi chưa chắc: " + decision.get("reason", ""))

    a_window = {key: window[key] for key in ("window_from", "window_until") if window.get(key)}
    a_window = a_window if parallel_a and len(a_window) == 2 else None
    detail_started = perf_counter()
    if v4:
        detail_and_floor(detail_jev, luna, [s for s in fresh_stories if s["route"] == "keep"], cache, workers,
                         a_window=a_window, floor_usefulness=floor_usefulness)
    detail_ms = round((perf_counter() - detail_started) * 1000)
    a_only = []
    a_scope_calls = a_scope_luna_calls = a_scope_ms = 0
    a_scope_cost = 0

    if selective_scope:
        mark("screen", "Cổng phạm vi chọn lọc")
        scope_started = perf_counter()
        screened = scope_routing.screen_kept(scope_jev if scope_jev is not None else jev, luna,
                                             [s for s in fresh_stories if s["route"] == "keep"], cache, workers)
        scope_seconds = perf_counter() - scope_started

    kept = [s for s in fresh_stories if s["route"] == "keep"]
    for story in fresh_stories:
        status = {"keep": "kept", "drop": "drop:screening", "no_evidence": "pending:no_evidence"}[story["route"]]
        for record in story["members"]:
            outcome[record["url"]] = status

    for story in kept:
        a = story["answers"]
        dim = dimension_of(a) if a else None
        if dim is None and story.get("luna") and story["luna"].get("dimension") in DIMENSIONS_VI:
            dim = story["luna"]["dimension"]
        story["dimension"] = dim or "market"
        story["dimension_alt"] = None
        if a and ALT_DIMENSION and dim is not None:
            alt = screen.dimension_alt(a)
            if alt == dim:  # the policy rule moved the first to market; the other of the two is the alternative
                alt = max(("services", "demand", "products", "market"), key=lambda n: -1 if n == dim else a["dim_" + n])
            story["dimension_alt"] = alt
        if RESEARCH_TO_OTHER and story["lead"].get("kind") in RESEARCH_KINDS:
            story["dimension"], story["dimension_alt"] = "other", None
        if a:
            story["scopes"] = scopes_of(a)
            story["flags_jev"] = (screen.flags_v4(a) if v4 else screen.flags_v3(a) if v3 else screen.flags_v2(a) if v2
                                  else screen.flags(a))
        else:
            screened = story.get("screen_answers")
            story["scopes"] = (scopes_of(screened) if screened and "scope_confinement" in screened
                               else (story.get("luna") or {}).get("scopes") or [])
            story["flags_jev"] = []
        if screen.content_farm(story["lead"]):
            # 01/12/2026: templated SEO advertorials ("…3个维度…闭眼入…+FAQ"), 110 in week 23/11 (102 kept): product
            # placement, level 1 at most in the golden guideline; penalised like an undisclosed ad, not dropped.
            story["flags_jev"] = sorted(set(story["flags_jev"]) | {"undisclosed_ad"})
            story["flags"].append("Bài SEO theo khuôn (trừ điểm)")
        if "undisclosed_ad" in story["flags_jev"] and "Bài SEO theo khuôn (trừ điểm)" not in story["flags"]:
            story["flags"].append("Nghi quảng cáo trá hình (trừ điểm)")
        if "folk_practice" in story["flags_jev"]:
            story["flags"].append("Nội dung kiêng cữ dân gian (trừ điểm)")
        if story["evidence"] == "title":
            story["flags"].append("Chỉ có tiêu đề")
        if not story["lead"].get("published_at"):
            story["flags"].append("Chưa có ngày đăng")
        story["scores"] = {} if sjf_only else scores(story, reference)

    if v3 and not v4:  # J3b, the usefulness question rewritten twice, in its own request (screening answers stay as they were)
        mark("rank", "Chấm J3b", kept=len(kept))
        j3b_cache = cache if cache is not None else screen.Cache()

        def ask_j3b(story):
            state, _ = screen.state_for(story["lead"])
            if state is None or not story.get("answers"):
                return None
            try:
                answer = screen.ask(jev, ranking_s.J3B_STAGE, state, ranking_s.J3B, j3b_cache)["usefulness_v3b"]
            except ModelError:
                return None
            return round(ranking_s.expected(answer), 3)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            j3b_values = list(pool.map(ask_j3b, kept))
        for story, value in zip(kept, j3b_values):
            story["j3b"] = value
    if v3:
        for story in kept:
            official_scores = ranking_s.scores(story) or {}
            if sjf_only:
                if "SJ" in official_scores:
                    story["scores"]["SJ"] = official_scores["SJ"]
            else:
                story["scores"].update(official_scores)

    mark("write", "Viết & kiểm chứng tóm tắt", kept=len(kept))
    add_editorial_abstracts(kept, usable)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        conflicts = list(pool.map(lambda s: contradiction(detail_jev, s, cache), kept))
        written = list(pool.map(lambda s: write_story(luna, s, jev=detail_jev if jev_checks else None, cache=cache), kept))
    for story, conflict, text in zip(kept, conflicts, written):
        story["conflict"] = conflict
        if conflict is not None and conflict >= 0.7:
            story["flags"].append("Các nguồn nêu giá trị khác nhau")
        story.update(text)
        story["flags"] += text["problems"]
        if story["evidence"] == "title" and text.get("editorial_evidence") == "excerpt":
            story["evidence"] = "excerpt"
            story["flags"].remove("Chỉ có tiêu đề")
    mark("classify", "Quốc gia", kept=len(kept))
    if channel_country is None and author_country_default:
        channel_country = YouTubeChannels()
    if channel_country is not None and hasattr(channel_country, "prime"):
        channel_country.prime([s["lead"] for s in kept])
    with ThreadPoolExecutor(max_workers=4) as pool:
        countries_found = list(pool.map(lambda s: story_country(s, author_country, channel_country), kept))
    for story, (code, basis) in zip(kept, countries_found):
        story.update(country=code, country_basis=basis)
    country_review_stats = None
    if country_reviewer is not None:
        baseline = Path(out_dir or OUT / str(monday))
        if not (baseline / "manifest.json").is_file() and Path(snapshot_dir).resolve() == ROOT / "data" / "weekly-analysis":
            baseline = ROOT / "reports" / "weekly-analysis" / str(monday)
        eligible, reviewed = review_country_batch(kept, country_reviewer, previous_country_labels(baseline, snapshot), workers)
        country_review_stats = dict(eligible=eligible, reviewed=reviewed)
    for story in kept:
        basis = story["country_basis"]
        status = ("multiple" if basis == "multiple" else "unknown" if not story["country"]
                  else "verified" if basis in DIRECT_COUNTRY_BASES else "estimated")
        story["country_status"] = status
        if status == "unknown" or basis in countries.HINT_NOTE:
            story["country_hints"] = country_hints(story, channel_country)

    mark("rank", "Xếp hạng", kept=len(kept))
    rankings = {}
    if not sjf_only:
        rankings = {key: [s["item_id"] for s in order(kept, key)] for key in ("R0", "R1", "R2")}
        rankings["R3"] = [s["item_id"] for s in diversified(order(kept, "R2"))]
    by_id = {s["item_id"]: s for s in kept}
    official = OFFICIAL
    duplicates, sg_moved, email_held = {}, {}, {}
    if sjf_only:
        sj = [s["item_id"] for s in ranking_s.order(kept, "SJ")]
        heads = [i for i in sj[:TIDY_TOP] if by_id[i]["scores"].get("SJ") is not None]
        clusters = same_event_clusters(detail_jev, [by_id[i] for i in sorted(heads)], cache, workers=workers)
        tidied = tidy_top(sj, by_id, clusters, head=0)
        official = "SJF"
        scored = [i for i in tidied if "SJ" in by_id[i]["scores"]]
        unscored = [i for i in tidied if "SJ" not in by_id[i]["scores"]]
        # 01/12/2026: the email top holds neither stale stories nor events a previous email featured.
        start = window.get("window_from")
        stale_before = ((datetime.fromisoformat(start) - timedelta(days=STALE_DAYS)).timestamp() if start else None)
        # 01/12/2026: the CLI always passes out_dir (reports/weekly/<week>), so "out_dir is None" never loaded the
        # previous emails. Weekly builds into reports/weekly*/ read them; custom periods (history given) and tests do not.
        weekly_folder = out_dir is None or Path(out_dir).parent.name.startswith("weekly")
        previous = (previous_featured(monday) if previous_top is None and weekly_run and weekly_folder
                    else (previous_top or []))
        repeats = repeated_events(detail_jev, [by_id[i] for i in scored[:TIDY_TOP]], previous, cache, workers=workers)
        for i, p in repeats.items():
            by_id[i]["repeat_of"] = p["item_id"]
            by_id[i]["flags"].append(f"Sự kiện đã nêu trong báo cáo kỳ {p['week']}")
        rankings[official] = ranking_s.gate(scored, by_id, stale_before=stale_before, repeated=set(repeats)) + unscored
        # 09/12/2026 (owner): SJF is final; the J3BF shadow (01/12) is no longer built. J3b still drives the SJ cut.
        email_held = dict(
            stale=[i for i in scored[:TIDY_TOP] if stale_before is not None
                   and ranking_s.publication_time(by_id[i]["lead"]) < stale_before],
            repeated=sorted(repeats))
        sg_moved[official] = [i for i in tidied[:ranking_s.EMAIL_TOP] if i not in rankings[official][:ranking_s.EMAIL_TOP]]
    elif v3:
        fresh = {s["item_id"]: freshness(s["lead"], reference) for s in kept}
        for key in ("SJ", "J3B"):
            rankings[key] = [s["item_id"] for s in ranking_s.order(kept, key, fresh)]
        heads = {i for key in ("R2", "SJ", "J3B") for i in rankings[key][:TIDY_TOP]}
        clusters = same_event_clusters(jev, [by_id[i] for i in sorted(heads)], cache, workers=workers)
        rankings["R2F"] = tidy_top(rankings["R2"], by_id, clusters)  # sent until 25/11/2026; kept to compare
        for key in ("SJ", "J3B"):  # SJF official; J3BF run alongside for 4 weeks
            tidied = tidy_top(rankings[key], by_id, clusters)
            rankings[key + "F"] = ranking_s.gate(tidied, by_id)
            sg_moved[key + "F"] = [i for i in tidied[:ranking_s.EMAIL_TOP] if i not in rankings[key + "F"][:ranking_s.EMAIL_TOP]]
        official = "SJF"
    if v3:
        keeper = {}
        for i in rankings[official]:
            if i in clusters:
                keeper.setdefault(clusters[i], i)
        duplicates = {i: keeper[c] for i, c in clusters.items() if keeper[c] != i}
        for i, first in duplicates.items():
            by_id[i]["duplicate_of"] = first
            by_id[i]["flags"].append("Cùng sự kiện với tin xếp trên (hạ hạng)")
    if v2:
        rankings["R5"] = rerank_top(rankings["R2"], by_id)
        official = "R5"
    ranked = [by_id[i] for i in rankings[official]]

    if sjf_only:
        top_scored = {s["item_id"] for s in ranked[:EMAIL_TOP] if "SJ" in s["scores"]}
        candidates = [s for s in ranked if s["item_id"] in top_scored or (s["conflict"] or 0) >= 0.7]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            notes = list(pool.map(lambda s: conflict_notes(luna, s), candidates))
        for story, details in zip(candidates, notes):
            story["flags"].extend(details)
            if not details and (story["conflict"] or 0) >= 0.7:
                story["flags"].append("Chưa xác minh được giá trị mâu thuẫn theo từng nguồn")

    if selective_scope:
        mark("screen", "Luna rà phạm vi nhóm email")
        scope_started = perf_counter()
        scope_queue = scope_routing.review_email(luna, ranked[:EMAIL_TOP], workers)
        scope_seconds += perf_counter() - scope_started

    if parallel_a:
        # A may reconsider the old usefulness floor. Keep its scope routing and flags isolated from SJF.
        a_only = [dict(s, route="keep", flags=list(s["flags"])) for s in fresh_stories
                  if s.get("a_floor_candidate") and (s.get("a_vote") or {}).get("grade") in (2, 3)]
        if selective_scope and a_only:
            started = perf_counter()
            checker = scope_jev if scope_jev is not None else jev
            before, before_luna = len(checker.calls), len(luna.calls)
            scope_routing.screen_kept(checker, luna, a_only, cache, workers)
            a_scope_calls, a_scope_luna_calls = len(checker.calls) - before, len(luna.calls) - before_luna
            a_scope_cost = _usd(checker.calls[before:] + luna.calls[before_luna:])
            a_scope_ms = round((perf_counter() - started) * 1000)
        a_only = [s for s in a_only if s["route"] == "keep"]
        for s in a_only:
            s["country"] = story_country(s, lambda _: None)[0]

    scored = 0
    if v4 and shadow_jev is not None and kept:
        mark(None, "Xếp hạng thử J4F", kept=len(kept))
        shadow, scored = rank_shadow(shadow_jev, kept, cache, window, reference, workers)
        if shadow is not None:
            rankings["J4F"] = shadow

    a_email, a_ms = [], 0
    if parallel_a:
        started = perf_counter()
        rankings["A"], a_email = ranking_a.rank(kept + a_only, {},
                                                freshness={s["item_id"]: freshness(s["lead"], reference)
                                                           for s in kept + a_only},
                                                email_limit=EMAIL_TOP, per_country=TIDY_PER_COUNTRY)
        a_ms = round((perf_counter() - started) * 1000)
        a_original = {s["item_id"]: s for s in fresh_stories}
        for story in a_only:
            a_original[story["item_id"]]["a_country"] = story.get("country")

    mark("export", "Xuất Excel & email", in_file=len(ranked))
    folder = Path(out_dir or OUT / str(monday))
    folder.mkdir(parents=True, exist_ok=True)
    if sjf_only:
        for story in ranked:
            if not story.get("country"):
                story["flags"].append("Chưa xác định quốc gia")
            if not story.get("scopes"):
                story["flags"].append("Chưa xác định phạm vi")
            if story.get("summary") in (None, "", MISSING) and not story.get("problems"):
                story["flags"].append("Chưa có tóm tắt")
            if story["scores"].get(OFFICIAL_SCORE) is None:
                reason = story.get("jev_error") or "chưa có kết quả chấm chi tiết"
                story["flags"].append(f"Chưa có điểm xếp hạng: {reason}")
    rows = [row_for(s) for s in ranked]
    if gated is None:
        gated = gated_counts(window.get("window_from", ""), window.get("snapshot_at", "9999"))
    overview = sheet2(records, extra, outcome, ranked, window, gated)
    jev_calls = [call for client in clients.values() for call in client.calls]
    luna_calls = [call for client in luna_clients for call in client.calls]
    manifest = dict(week=str(monday), built_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    snapshot=snapshot.name, snapshot_sha256=hashlib.sha256(snapshot.read_bytes()).hexdigest(),
                    rubric=SPEC, battery=(screen.BATTERY_V4 if v4 else screen.BATTERY_V3 if v3 else screen.BATTERY_V2 if v2
                                          else screen.BATTERY_VERSION),
                    jev_model=jev.model,
                    official_ranking=official, variant=variant, merges=len(merges), top_duplicates=len(duplicates),
                    verified_by=dict(Counter(s.get("verified_by", "none") for s in kept)),
                    draft_repair=dict(rewritten=sum(bool(s.get("draft_rewrites")) for s in kept),
                                      recovered=sum(bool(s.get("draft_rewrites")) and not s.get("problems")
                                                    and s.get("summary", "").strip() not in ("", MISSING) for s in kept)),
                    jev_errors=sum(1 for c in jev_calls if c.get("status") != "ok"),
                    call_limit_hits=dict(jev=sum(len(getattr(c, "refused", ())) for c in clients.values()),
                                         luna=sum(len(getattr(c, "refused", ())) for c in luna_clients)),
                    thresholds=(dict(screen.THRESHOLDS_V4, owner_rules=screen.OWNER_RULE_AT, floor_usefulness=floor_usefulness)
                                if v4 else screen.THRESHOLDS),
                    sg_moved=sg_moved, email_held=email_held, stories=len(story_list), in_file=len(ranked),
                    routes=dict(Counter(s["route"] for s in fresh_stories)), luna_classify=len(to_luna),
                    rankings=rankings, cost_usd=dict(jev=_usd(jev_calls), luna=_usd(luna_calls)),
                    calls=dict(jev=len(jev_calls), luna=len(luna_calls)), langfuse=telemetry.status(), overview=overview)
    if country_review_stats is not None:
        manifest["country_review"] = {**country_review_stats, "outcomes": dict(Counter(
            s.get("country_trace", {}).get("review", {}).get("reason") for s in kept if "review" in s.get("country_trace", {})))}
    if sjf_only:
        manifest["score_coverage"] = dict(scored=sum(row["score"] is not None for row in rows), total=len(rows))
        overview["score_coverage"] = manifest["score_coverage"]
    if v4 and shadow_jev is not None:
        manifest["shadow_ranking"] = dict(method="J4F", scored=scored, candidates=len(kept),
                                          calls=len(shadow_jev.calls), cost_usd=_usd(shadow_jev.calls))
    if parallel_a:
        manifest["ranking_a"] = dict(email=a_email, candidates=len(kept) + len(a_only),
                                     labelled=sum((s.get("a_vote") or {}).get("grade") is not None for s in kept + a_only),
                                     joint_detail_calls=sum(c.get("stage") == "screen_detail_a" for c in jev.calls),
                                     joint_detail_ms=detail_ms, selection_ms=a_ms,
                                     additional_scope_jev_calls=a_scope_calls, additional_scope_luna_calls=a_scope_luna_calls,
                                     additional_scope_ms=a_scope_ms, additional_scope_cost_usd=a_scope_cost)
    if selective_scope:
        manifest["scope_routing"] = scope_routing.summary(fresh_stories, screened, scope_queue, round(scope_seconds * 1000))
    decisions_out = [dict(item_id=s["item_id"], story_id=s["story_id"], url=s["lead"]["url"], route=s["route"],
                          route_reason=s["route_reason"], evidence=s.get("evidence"), answers=s.get("answers"),
                          screen_answers=s.get("screen_answers"),
                          repeat_of=s.get("repeat_of"),
                          scores=s.get("scores"), j3b=s.get("j3b"), jev_error=s.get("jev_error"),
                          flags=s.get("flags"), title=s.get("title") or s["lead"].get("title"),
                          original_title=s["lead"].get("title"), member_ids=s["member_ids"], duplicate_of=s.get("duplicate_of"),
                          editorial_member_ids=[item_id(record) for record in s.get("editorial_sources", ())],
                          country=s.get("country"), country_basis=s.get("country_basis"),
                          country_evidence=(s.get("text_country") or {}).get("evidence") if s.get("country_basis") in {"text_model", "text_hint", "review_model"} else None,
                          country_evidence_url=(s.get("text_country") or {}).get("url") if s.get("country_basis") in {"text_model", "text_hint", "review_model"} else None,
                          country_hints=s.get("country_hints"), country_status=s.get("country_status"),
                          country_trace=s.get("country_trace"),
                          dimension=s.get("dimension"), dimension_alt=s.get("dimension_alt"), scopes=s.get("scopes"),  # 26/11/2026: golden dimension task
                          merged_from=s.get("merged_from"), verified_by=s.get("verified_by"),
                          jev_verify=s.get("jev_verify"), draft_shown=s.get("draft_shown"),
                          draft_evidence=s.get("draft_evidence"), quote_rejects=s.get("quote_rejects"),
                          problems=s.get("problems"),
                          summary_published=bool(s.get("summary") and s["summary"] != MISSING), scope_review=s.get("scope_review"),
                          **({"ranking_a": s.get("a_vote"), "ranking_a_country": s.get("a_country")} if parallel_a else {}))
                     for s in fresh_stories]
    if merges:
        (folder / "merges.json").write_text(json.dumps(merges, ensure_ascii=False, indent=1), encoding="utf-8")
    (folder / "decisions.json").write_text(json.dumps(decisions_out, ensure_ascii=False, indent=1), encoding="utf-8")
    (export or write_files)(folder, monday, rows, overview, manifest)
    mark(None)
    manifest["stage_ms"] = {key: round(ms) for key, ms in stage_ms.items()}
    manifest["stage_model_costs"] = {
        key: dict(usd=_usd(calls), missing_usage=sum(call.get("estimated_usd") is None for call in calls))
        for key, calls in stage_calls.items()
    }
    (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    return folder, manifest


RERANK_TOP = 20
TIDY_TOP, TIDY_HEAD, TIDY_PER_COUNTRY, TIDY_SIMILAR = 25, 5, 2, 0.15
# Demotion, not merging: on week 09-15/11 the two true duplicates scored 0.78-0.91 and the next pair 0.27.
TIDY_SAME_AT = 0.6
TIDY_EVIDENCE = True
# 09/12/2026: Jev also reads the first 600 characters of the source (dev0: golden pair 0.56 -> 0.89, 511 different
# pairs stay < 0.2); candidate pairs are still found on title + summary only.
TIDY_SOURCE_CHARS = 600


def rank_shadow(jev, stories_, cache, window, reference, workers=8):
    """Score the same retained stories without using J4 in the official shortlist or duplicate clusters."""
    by_id = {s["item_id"]: s for s in stories_}
    start, end = window.get("window_from"), window.get("window_until")

    def score(story):
        return _safe(ranking_s.shadow_score, jev, story, cache, start, end)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        values = list(pool.map(score, stories_))
    for story, value in zip(stories_, values):
        if value is not None:
            story["scores"]["J4"] = value
    scored = sum(value is not None for value in values)
    if not scored:
        return None, 0
    fresh = {s["item_id"]: freshness(s["lead"], reference) for s in stories_}
    ranking = [s["item_id"] for s in ranking_s.order(stories_, "J4", fresh)]
    # Do not add unscored records to the email slate as though a J4 score existed.
    known = [i for i in ranking if "J4" in by_id[i]["scores"]]
    clusters = same_event_clusters(jev, [by_id[i] for i in sorted(known[:TIDY_TOP])], cache, workers=workers)
    tidied = tidy_top(known, by_id, clusters)
    return ranking_s.gate(tidied, by_id) + ranking[scored:], scored


def same_event_clusters(jev, stories_, cache, workers=8):
    """Pairs of top stories that report one event, judged by Jev on the Vietnamese title + summary + the start of the
    source (so posts in different languages compare). Candidates: same country or word overlap of title + summary;
    Jev >= TIDY_SAME_AT. Returns item -> cluster."""
    from itertools import combinations
    def source_of(s):
        return " ".join((evidence_for(s["lead"])[0] or "").split()) if s.get("lead") else ""

    def text_of(s):
        summary = s.get("summary") if s.get("summary") not in (None, "", MISSING) else ""
        if not summary and TIDY_EVIDENCE:  # 01/12/2026: hidden summary -> the source text, so languages still compare
            summary = source_of(s)[:800]
        return " ".join(x for x in (s.get("title") or "", summary) if x)

    def asked_text(s):  # what Jev reads: title + summary + "Nguồn: " + the start of the source
        if not TIDY_SOURCE_CHARS:
            return text_of(s)
        summary = s.get("summary") if s.get("summary") not in (None, "", MISSING) else ""
        source = source_of(s)[:TIDY_SOURCE_CHARS]
        return " ".join(x for x in (s.get("title") or "", summary, ("Nguồn: " + source) if source else "") if x)
    grams = {s["item_id"]: trigrams(normalized_title(text_of(s))) for s in stories_}
    texts = {s["item_id"]: asked_text(s) for s in stories_}
    country = {s["item_id"]: s.get("country") for s in stories_}
    pairs = [(a, b) for a, b in combinations(texts, 2)
             if (country[a] and country[a] == country[b]) or jaccard(grams[a], grams[b]) >= TIDY_SIMILAR]

    def one(pair):
        a, b = pair
        try:
            return screen.ask(jev, "same_event_vi", {"item_a": texts[a], "item_b": texts[b]}, screen.SAME_EVENT,
                              cache)["same_event"]
        except ModelError:
            return None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        answers = list(pool.map(one, pairs))
    parent = {i: i for i in texts}

    def root(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for (a, b), p in zip(pairs, answers):
        if p is not None and p >= TIDY_SAME_AT:
            parent[root(b)] = root(a)
    return {i: root(i) for i in texts}


# ---------- email freshness and repeats (01/12/2026, khâu 7) ----------
STALE_DAYS = 7            # published this long before the window: kept in the file, not in the email top
REPEAT_WEEKS, REPEAT_TOP = 2, 25
REPEAT_SIMILAR, REPEAT_AT = 0.3, 0.7  # Vietnamese-title trigrams to ask; Jev same_event v2 to call it a repeat


def previous_featured(monday, root=OUT, weeks=REPEAT_WEEKS, top=REPEAT_TOP):
    """The official top `top` of the `weeks` previous reports: [{item_id, week, country, title, text}]."""
    out = []
    for k in range(1, weeks + 1):
        week = monday - timedelta(days=7 * k)
        folder = Path(root) / str(week)
        try:
            manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
            decisions = {d["item_id"]: d for d in json.loads((folder / "decisions.json").read_text(encoding="utf-8"))}
        except (OSError, ValueError):
            continue
        for i in (manifest.get("rankings") or {}).get(manifest.get("official_ranking") or "SJF", [])[:top]:
            d = decisions.get(i)
            if not d:
                continue
            shown = d.get("draft_shown") or {}
            title = shown.get("title_vi") or d.get("title") or ""
            out.append(dict(item_id=i, week=str(week), country=d.get("country"), title=title,
                            text=" ".join(x for x in (title, shown.get("summary_vi") or "") if x)))
    return out


def repeated_events(jev, stories, previous, cache, workers=8):
    """{item_id: previous row} for stories reporting an event a previous email already featured. Candidates: the
    same country (or none known) and Vietnamese titles at least REPEAT_SIMILAR alike; Jev (same_event v2) decides."""
    if not previous:
        return {}
    grams = [(p, trigrams(normalized_title(p["title"]))) for p in previous]
    pairs = []
    for s in stories:
        title = s.get("title") or ""
        mine = trigrams(normalized_title(title))
        text = " ".join(x for x in (title, s.get("summary") if s.get("summary") != MISSING else "") if x)
        for p, g in grams:
            if s.get("country") and p["country"] and s["country"] != p["country"]:
                continue
            if p["item_id"] != s["item_id"] and jaccard(mine, g) >= REPEAT_SIMILAR:
                pairs.append((s["item_id"], text, p))

    def one(pair):
        _, text, p = pair
        try:
            return screen.ask(jev, "same_event_previous", {"item_a": text, "item_b": p["text"]}, MERGE_QUESTION,
                              cache)["same_event"]
        except ModelError:
            return None
    with ThreadPoolExecutor(max_workers=workers) as pool:
        answers = list(pool.map(one, pairs))
    found = {}
    for (i, _, p), answer in zip(pairs, answers):
        if answer is not None and answer >= REPEAT_AT and i not in found:
            found[i] = p
    return found


def tidy_top(ranking, by_id, clusters, top=TIDY_TOP, head=TIDY_HEAD, per_country=TIDY_PER_COUNTRY):
    """R2F (20/11/2026): within the top `top`, a second story of one event and a story whose summary could not be
    shown move below the top; the first `head` places hold at most `per_country` stories of one country."""
    kept, demoted, seen = [], [], set()
    for i in ranking[:top]:
        cluster = clusters.get(i, i)
        if cluster in seen or (by_id[i].get("summary") or MISSING) == MISSING:
            demoted.append(i)
            continue
        seen.add(cluster)
        kept.append(i)
    head_ids, rest = [], []
    for i in kept:
        c = by_id[i].get("country")
        if len(head_ids) < head and not (c and sum(by_id[j].get("country") == c for j in head_ids) >= per_country):
            head_ids.append(i)
        else:
            rest.append(i)
    return head_ids + rest + demoted + ranking[top:]


def rerank_top(ranking, by_id, top=RERANK_TOP):
    """R5 (J3): the R2 top `top` reordered by screen.rr; stories without Jev answers keep their place after them."""
    head = sorted(ranking[:top], key=lambda i: -(screen.rr(by_id[i]["answers"]) if by_id[i].get("answers")
                                                 and "act_now" in by_id[i]["answers"] else -9))
    return head + ranking[top:]


def _safe(fn, *args):
    try:
        return fn(*args)
    except ModelError:
        return None


def _usd(calls):
    return round(sum(c.get("estimated_usd") or 0 for c in calls), 6)


LANGUAGES_VI = {"vi": "Tiếng Việt", "en": "Tiếng Anh", "zh": "Tiếng Trung", "zh-hans": "Tiếng Trung (giản thể)",
                "zh-hant": "Tiếng Trung (phồn thể)", "ko": "Tiếng Hàn", "ja": "Tiếng Nhật", "th": "Tiếng Thái",
                "id": "Tiếng Indonesia", "ms": "Tiếng Mã Lai", "tl": "Tiếng Philippines", "fil": "Tiếng Philippines",
                "es": "Tiếng Tây Ban Nha", "pt": "Tiếng Bồ Đào Nha", "fr": "Tiếng Pháp", "de": "Tiếng Đức",
                "it": "Tiếng Ý", "nl": "Tiếng Hà Lan", "ru": "Tiếng Nga", "tr": "Tiếng Thổ Nhĩ Kỳ", "ar": "Tiếng Ả Rập",
                "pl": "Tiếng Ba Lan", "cs": "Tiếng Séc", "sv": "Tiếng Thụy Điển", "da": "Tiếng Đan Mạch",
                "no": "Tiếng Na Uy", "nb": "Tiếng Na Uy", "fi": "Tiếng Phần Lan", "lt": "Tiếng Litva", "lv": "Tiếng Latvia",
                "hi": "Tiếng Hindi", "he": "Tiếng Do Thái", "uk": "Tiếng Ukraina", "el": "Tiếng Hy Lạp", "hu": "Tiếng Hungary",
                "ro": "Tiếng Romania", "hr": "Tiếng Croatia", "sk": "Tiếng Slovakia", "bg": "Tiếng Bulgaria",
                "bn": "Tiếng Bengal", "ur": "Tiếng Urdu", "fa": "Tiếng Ba Tư", "my": "Tiếng Miến Điện", "km": "Tiếng Khmer",
                "zh-tw": "Tiếng Trung (phồn thể)", "zh-hk": "Tiếng Trung (phồn thể)", "zh-cn": "Tiếng Trung (giản thể)"}
UNKNOWN_GROUP = "Chưa rõ luồng"
BOTH_SCOPES = "Cả hai"  # Excel "Phạm vi": one value per story so the column filters cleanly (26/11/2026)


def language_label(code):
    code = (code or "").strip()
    return LANGUAGES_VI.get(code.lower().replace("_", "-"), code) if code else MISSING


def scope_cell(scopes):
    names = [SCOPES_VI[s] for s in scopes or [] if s in SCOPES_VI]
    return BOTH_SCOPES if len(set(names)) == 2 else names[0] if names else MISSING


def row_for(story):
    """One row of sheet 1 and of the e-mail table. Filterable columns hold one value each (26/11/2026): the
    country without its basis note (that goes to "Căn cứ quốc gia"), the scope as Ở cữ / Chăm sóc sau sinh / Cả hai,
    and the collection stream of the lead record only. Stories without Jev answers have no score (empty cell)
    instead of a score on another scale."""
    lead = story["lead"]
    links = sorted({r["url"] for r in story["members"]} - {lead["url"]})
    published = lead.get("published_at")
    code = story.get("country")
    score = story["scores"].get(OFFICIAL_SCORE) if story.get("answers") else None
    groups = [g for g in lead.get("group") or [] if g]
    return dict(title=story.get("title") or lead.get("title") or MISSING, summary=story.get("summary") or MISSING,
                dimension=DIMENSIONS_VI.get(story["dimension"], story["dimension"]),
                dimension_alt=DIMENSIONS_VI.get(story.get("dimension_alt"), "") if story.get("dimension_alt") else "",
                scopes=scope_cell(story.get("scopes")),
                country=country_label(code) if code else MISSING,
                country_basis=countries.BASIS_NOTE.get(story.get("country_basis"), "") if code else "",
                language=language_label(lead.get("language")), url=lead["url"], links="\n".join(links),
                published=str(published)[:10] if published else MISSING,
                observed=str(lead.get("first_seen_at") or lead.get("observed_at") or "")[:10],
                independent=story["independent"], score=score,
                specifications=story.get("specifications") or "", feedback=story.get("feedback") or "",
                check="\n".join(dict.fromkeys(story["flags"])), item_id=story["item_id"],
                groups=GROUPS.get(groups[0], groups[0]) if groups else MISSING)


def sheet2(records, extra, outcome, ranked, window, gated):
    registry = json.loads((ROOT / "sources.json").read_text(encoding="utf-8-sig"))
    per_group = defaultdict(Counter)
    for record in records:
        state = outcome.get(record["url"], "pending:unknown")
        for group in record.get("group") or ["?"]:
            per_group[group]["thu được"] += 1
            if state == "kept":
                per_group[group]["còn lại"] += 1
            elif state.startswith("drop:"):
                per_group[group]["bị loại"] += 1
                per_group[group]["loại · " + state[5:]] += 1
            else:
                per_group[group]["chưa xử lý được"] += 1
    for record in extra:
        for group in record.get("group") or ["?"]:
            per_group[group]["thu được"] += 1
            per_group[group]["bị loại"] += 1
            per_group[group]["loại · vượt giới hạn nghiên cứu"] += 1
    for source, count in gated.items():
        group = registry.get(source, {}).get("source_group") or "?"
        per_group[group]["thu được"] += count
        per_group[group]["bị loại"] += count
        per_group[group]["loại · lạc chủ đề lúc thu"] += count
    dims = Counter(s["dimension"] for s in ranked)
    countries = Counter(s.get("country") or "" for s in ranked)
    return dict(window=[window.get("window_from"), window.get("window_until")], in_file=len(ranked),
                dimensions={DIMENSIONS_VI.get(k, k): v for k, v in dims.items()},
                countries={(country_label(k) if k else MISSING): v for k, v in countries.most_common()},
                groups={GROUPS.get(g, g): dict(c) for g, c in per_group.items()})


# Sheet 1 (BRD 3.2): header, key, width, kind. Kinds: wrap (long text), center (short label), date, int, score, url,
# code (technical id: one line, small grey).
COLUMNS = (("STT", "stt", 6, "int"), ("Tiêu đề", "title", 42, "wrap"), ("Tóm tắt tiếng Việt", "summary", 62, "wrap"),
           ("Phạm vi", "scopes", 16, "center"), ("Chiều thông tin", "dimension", 22, "center"),
           ("Chiều phụ", "dimension_alt", 18, "center"),
           ("Quốc gia", "country", 16, "center"), ("Ngôn ngữ gốc", "language", 19, "center"),
           ("Link gốc", "url", 16, "link"), ("Link cùng nội dung", "links", 20, "related"),
           ("Ngày đăng", "published", 12, "date"), ("Ngày thu thập", "observed", 12, "date"),
           ("Số nguồn độc lập", "independent", 11, "int"), ("Điểm xếp hạng", "score", 11, "score"),
           ("Chi tiết sản phẩm và dịch vụ", "specifications", 30, "wrap"), ("Phản hồi nổi bật", "feedback", 30, "wrap"),
           ("Cần kiểm tra", "check", 36, "wrap"), ("Luồng thu thập", "groups", 22, "center"),
           ("Căn cứ quốc gia", "country_basis", 15, "center"), ("Mã tin", "item_id", 50, "code"))  # 64-char id at 9 pt fits in 50
DROP_REASONS_VI = {"blocked": "Website bị chặn theo quy định", "seeding": "Seeding (nhiều tài khoản đăng gần giống nhau)",
                   "published_before": "Đã có trong báo cáo kỳ trước", "screening": "Sàng lọc: lạc chủ đề, tin rác, ít giá trị",
                   "vượt giới hạn nghiên cứu": "Vượt giới hạn tin nghiên cứu", "lạc chủ đề lúc thu": "Lạc chủ đề (lọc lúc thu)"}
NAVY, BORDER_GREY, BAND, MUTED = "1F3864", "BFBFBF", "EEF2F8", "595959"
# Filter buttons only on these columns (owner request 26/11/2026); the others keep a plain header.
FILTER_COLUMNS = ("dimension", "scopes", "country", "language", "groups")
# A few stories with long specifications or many links would make rows taller than the screen, and the mouse wheel
# then jumps a whole screen (measured in Excel 26/11/2026: 19/985 rows over 150 pt, max 394 pt). Rows estimated
# above this height get a fixed height; the full text stays in the cell (formula bar, or widen the row).
MAX_ROW_PT, LINE_PT = 120, 15


def _excel_value(row, key, kind, number):
    if key == "stt":
        return number
    value = row.get(key)
    if kind == "related":
        return None
    if kind == "date":
        try:
            return date.fromisoformat(str(value)[:10])
        except ValueError:
            return MISSING
    if kind == "score":
        return round(value, 2) if isinstance(value, (int, float)) else None
    if kind == "link" and str(value).startswith(("http://", "https://")):
        return "Mở link"
    return value


def _estimated_lines(row, columns=COLUMNS):
    """Wrapped lines of the tallest cell of a sheet-1 row (Calibri 11: about one character per width unit)."""
    tallest = 1
    for _, key, width, kind in columns:
        if kind in ("wrap", "url", "center"):
            text = str(row.get(key) or "")
            lines = (max(1, -(-len(part) // max(int(width) - 1, 1))) for part in text.splitlines() or [""])
            tallest = max(tallest, sum(lines))
    return tallest


def _thin_border():
    from openpyxl.styles import Border, Side
    side = Side(style="thin", color=BORDER_GREY)
    return Border(left=side, right=side, top=side, bottom=side)


def _style_header(cells):
    from openpyxl.styles import Alignment, Font, PatternFill
    for cell in cells:
        cell.fill = PatternFill("solid", fgColor=NAVY)
        cell.font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = _thin_border()


def _print_setup(sheet, title, landscape=True):
    sheet.page_setup.orientation = "landscape" if landscape else "portrait"
    sheet.page_setup.paperSize = sheet.PAPERSIZE_A4
    sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
    sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheet.print_options.horizontalCentered = True
    sheet.page_margins.left = sheet.page_margins.right = 0.4
    sheet.oddHeader.center.text = title
    sheet.oddHeader.center.size = 10
    sheet.oddFooter.left.text = "Hệ thống báo cáo MediReport · Nội dung do AI tổng hợp, cần kiểm tra trước khi sử dụng"
    sheet.oddFooter.left.size = 8
    sheet.oddFooter.right.text = "Trang &P/&N"
    sheet.oddFooter.right.size = 8


def related_more_label(count):
    """Second line of a related-links cell when the story has more links than the cell can open."""
    return f"Link 3–{count + 1} ở cuối bảng" if count > 2 else "Link 3 ở cuối bảng"


def _write_related_links(sheet, rows, related_column):
    """Every hyperlink points to the article itself. Links inside the workbook (`'Sheet'!C413`) were dropped on
    30/11/2026: Gmail and Google Sheets show them as `#gid=…&range=C413` instead of the label."""
    from textwrap import wrap

    from openpyxl.styles import Alignment, Font

    link_font = Font(name="Calibri", size=11, color="0563C1", underline="single")

    def article_link(cell, url, label):
        if url.startswith(("http://", "https://")):
            cell.value, cell.hyperlink, cell.font = label, url, link_font
        else:
            cell.value, cell.data_type = url, "s"

    for index, row in enumerate(rows, 2):
        links = row.get("links") or []
        if isinstance(links, str):
            links = [url.strip() for url in links.splitlines() if url.strip()]
        if not links:
            continue
        entry = sheet.cell(index, related_column)
        if len(links) == 1:
            article_link(entry, links[0], "Mở link 2")
            continue

        # The cell opens link 2; the full list sits outside the table so filtering or sorting keeps it intact.
        article_link(entry, links[0], "Mở link 2")
        if entry.hyperlink:
            entry.value = f"Mở link 2\n{related_more_label(len(links))}"
        sheet.append([])
        heading = f"{sheet.cell(index, 1).value}. {row['title']}"
        append_text(sheet, [heading])
        group_row = sheet.max_row
        _style_header(sheet[group_row][:2])
        sheet.merge_cells(start_row=group_row, start_column=1, end_row=group_row, end_column=2)
        sheet.cell(group_row, 1).alignment = Alignment(horizontal="left", vertical="center", wrap_text=True)
        sheet.row_dimensions[group_row].height = max(26, 15 * len(wrap(heading, width=37)) + 8)
        labels = [f"Mở link {number}" for number, _ in enumerate(links, start=2)]
        for offset, (url, label) in enumerate(zip(links, labels), 1):
            link_row = group_row + offset
            article_link(sheet.cell(link_row, 2), url, label)
            sheet.row_dimensions[link_row].height = 20


def write_list_sheet(sheet, rows, period, *, columns=COLUMNS, filter_columns=FILTER_COLUMNS):
    """Banded Excel table with real dates and one value per filterable cell.

    The weekly report keeps headers on row 1 for dashboard and ranking readers.
    """
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.filters import AutoFilter, FilterColumn
    from openpyxl.worksheet.table import Table, TableStyleInfo
    border = _thin_border()
    fills = (PatternFill("solid", fgColor=BAND), PatternFill("solid", fgColor="FFFFFF"))
    hidden = [FilterColumn(colId=i, hiddenButton=True) for i, c in enumerate(columns) if c[1] not in filter_columns]
    append_text(sheet, [c[0] for c in columns])
    _style_header(sheet[1])
    sheet.row_dimensions[1].height = 32
    plain, link_font = Font(name="Calibri", size=11), Font(name="Calibri", size=11, color="0563C1", underline="single")
    aligns = {kind: Alignment(horizontal="center" if kind in ("int", "date", "score", "center") else "left",
                              vertical="top", wrap_text=kind in ("wrap", "url", "center", "link", "related"))
              for kind in ("int", "date", "score", "center", "wrap", "url", "code", "link", "related")}
    code_font = Font(name="Calibri", size=9, color=MUTED)
    formats = {"date": "dd/mm/yyyy", "score": "0.00", "int": "0"}
    for number, row in enumerate(rows, 1):
        append_text(sheet, [_excel_value(row, key, kind, number) for _, key, _, kind in columns])
        r = sheet.max_row
        for i, (_, key, _, kind) in enumerate(columns, 1):
            cell = sheet.cell(r, i)
            cell.fill = fills[number % 2]
            cell.border, cell.font, cell.alignment = border, code_font if kind == "code" else plain, aligns[kind]
            if kind in formats and not isinstance(cell.value, str):
                cell.number_format = formats[kind]
            target = row.get(key)
            if (kind == "url" and target) or (kind == "link" and str(target).startswith(("http://", "https://"))):
                cell.hyperlink, cell.font = target, link_font
        if _estimated_lines(row, columns) * LINE_PT > MAX_ROW_PT:
            sheet.row_dimensions[r].height = MAX_ROW_PT
    for i, (_, _, width, _) in enumerate(columns, 1):
        sheet.column_dimensions[get_column_letter(i)].width = width
    last = get_column_letter(len(columns))
    if rows:
        table = Table(displayName="DanhSachTin", ref=f"A1:{last}{len(rows) + 1}")
        table.tableStyleInfo = TableStyleInfo(name="TableStyleLight9", showRowStripes=True, showColumnStripes=False)
        table.autoFilter = AutoFilter(ref=table.ref, filterColumn=hidden)
        sheet.add_table(table)
    else:
        sheet.auto_filter.ref = f"A1:{last}1"
        sheet.auto_filter.filterColumn = hidden
    # Not hiding the empty columns after the table: tried 26/11/2026, Excel then scrolls the pane onto hidden column
    # XFD and shows nothing. Default scrolling (blank columns after S) is the lesser evil.
    sheet.freeze_panes = "C2"
    # openpyxl leaves the active cell at A1, inside the frozen corner; Excel then scrolls the moving pane back to
    # A1 and shows STT, Tiêu đề and the header row twice (owner's screenshots 26/11/2026). Start on C2 instead.
    # Same three selections Excel writes when a person freezes at C2 (checked by letting Excel save the file).
    from openpyxl.worksheet.views import Selection
    sheet.sheet_view.selection = [Selection(pane="topRight", activeCell="C1", sqref="C1"),
                                  Selection(pane="bottomLeft", activeCell="A2", sqref="A2"),
                                  Selection(pane="bottomRight", activeCell="C2", sqref="C2")]
    sheet.sheet_view.tabSelected = True
    sheet.print_title_rows = "1:1"
    _print_setup(sheet, f"MediReport · Danh sách tin · Kỳ {period}")
    sheet.sheet_view.zoomScale = 90
    for index, (_, _, _, kind) in enumerate(columns, 1):
        if kind == "related":
            _write_related_links(sheet, rows, index)


def write_summary_sheet(sheet, monday, rows, overview, manifest, period):
    """Sheet 2 "Tổng hợp kỳ" (BRD 3.2): stories by dimension, scope and country; articles collected, dropped and
    remaining per collection stream with the drop rate; drop reasons. No reading guide (owner request 26/11/2026)."""
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    border, total = _thin_border(), len(rows)
    for i, width in enumerate((40, 16, 14, 14, 16, 14), 1):
        sheet.column_dimensions[get_column_letter(i)].width = width

    def line(values, bold=False, fill=None, formats=()):
        append_text(sheet, list(values))
        r = sheet.max_row
        for i in range(1, len(values) + 1):
            cell = sheet.cell(r, i)
            cell.border = border
            cell.font = Font(name="Calibri", size=11, bold=bold)
            cell.alignment = Alignment(horizontal="left" if i == 1 or isinstance(cell.value, str) else "center",
                                       vertical="top", wrap_text=True)
            if fill:
                cell.fill = PatternFill("solid", fgColor=fill)
            if i - 1 < len(formats) and formats[i - 1]:
                cell.number_format = formats[i - 1]
        return r

    def section(title, header):
        sheet.append([])  # a blank row; append_text would restyle the row above it
        append_text(sheet, [title])
        sheet.cell(sheet.max_row, 1).font = Font(name="Calibri", size=12, bold=True, color=NAVY)
        append_text(sheet, list(header))
        _style_header(sheet[sheet.max_row][:len(header)])

    def note(text, size=10):
        append_text(sheet, [text])
        r = sheet.max_row
        sheet.merge_cells(start_row=r, start_column=1, end_row=r, end_column=6)
        sheet.cell(r, 1).font = Font(name="Calibri", size=size, italic=size < 11, color=MUTED if size < 11 else None)
        sheet.cell(r, 1).alignment = Alignment(wrap_text=True, vertical="top")
        sheet.row_dimensions[r].height = 15 * max(1, -(-len(text) // 105))

    share = (lambda count: count / total) if total else (lambda count: 0)
    # Shares with 2 decimals (0,12%, not 0%) in every table (owner request 26/11/2026)
    counts, pct = (None, "#,##0", "0.00%"), (None, "#,##0", "#,##0", "#,##0", "#,##0", "0.00%")
    precise = counts

    append_text(sheet, [f"TỔNG HỢP KỲ BÁO CÁO {period}"])
    sheet.cell(1, 1).font = Font(name="Calibri", size=14, bold=True, color=NAVY)
    append_text(sheet, [f"Báo cáo {period_word(monday)} MediReport: Xu hướng thị trường ở cữ và chăm sóc sau sinh"])
    sheet.cell(2, 1).font = Font(name="Calibri", size=11, italic=True, color=MUTED)
    for r in (1, 2):
        sheet.merge_cells(start_row=r, start_column=1, end_row=r, end_column=6)
        sheet.cell(r, 1).alignment = Alignment(wrap_text=False, vertical="center")
    sheet.row_dimensions[1].height = 24

    section("1. Thông tin chung", ("Chỉ số", "Giá trị", None, None, None, None))
    sheet.merge_cells(start_row=sheet.max_row, start_column=2, end_row=sheet.max_row, end_column=6)
    built = str(manifest.get("built_at") or "")[:10]
    for label, value, fmt in (
            ("Kỳ báo cáo", f"{monday:%d/%m/%Y} – {period_end(monday):%d/%m/%Y} (giờ Việt Nam)", None),
            ("Ngày lập báo cáo", f"{built[8:10]}/{built[5:7]}/{built[:4]}" if len(built) == 10 else built or MISSING, None),
            ("Số tin trong file", total, "#,##0"),
            ("Số quốc gia có tin", sum(1 for k in overview.get("countries") or {} if k and k != MISSING), "#,##0"),
            ("Cách xếp hạng", f"{manifest['official_ranking']}: điểm mức hữu ích, thang 0–3", None),
            ("Chi phí mô hình AI ước tính (USD)", round(manifest["cost_usd"]["jev"] + manifest["cost_usd"]["luna"], 4), "0.0000")):
        r = line((label, value, None, None, None, None), formats=(None, fmt))
        sheet.merge_cells(start_row=r, start_column=2, end_row=r, end_column=6)
        sheet.cell(r, 2).alignment = Alignment(horizontal="left", vertical="top")

    section("2. Số tin theo chiều thông tin", ("Chiều thông tin", "Số tin", "Tỷ lệ"))
    dims = overview.get("dimensions") or {}
    for name in list(DIMENSIONS_VI.values()) + sorted(k for k in dims if k not in DIMENSIONS_VI.values()):
        line((name, dims.get(name, 0), share(dims.get(name, 0))), formats=counts)
    line(("Tổng", total, 1 if total else 0), bold=True, fill=BAND, formats=counts)

    section("3. Số tin theo phạm vi", ("Phạm vi", "Số tin", "Tỷ lệ"))
    scopes = Counter(r.get("scopes") for r in rows)
    for value, label in (("Ở cữ", "Chỉ ở cữ"), ("Chăm sóc sau sinh", "Chỉ chăm sóc sau sinh"),
                         (BOTH_SCOPES, "Cả hai (ở cữ và chăm sóc sau sinh)"), (MISSING, MISSING)):
        if value != MISSING or scopes.get(value):
            line((label, scopes.get(value, 0), share(scopes.get(value, 0))), formats=counts)
    line(("Tổng", total, 1 if total else 0), bold=True, fill=BAND, formats=counts)

    section("4. Số bài theo luồng thu thập", ("Luồng thu thập", "Thu được", "Bị loại", "Còn lại", "Chưa xử lý được",
                                               "Tỷ lệ bị loại"))
    groups = overview.get("groups") or {}
    groups = {(UNKNOWN_GROUP if name in ("?", "", None) else name): c for name, c in groups.items()}
    names = [GROUPS[g] for g in GROUPS if GROUPS[g] in groups] + sorted(g for g in groups if g not in GROUPS.values())
    keys = ("thu được", "bị loại", "còn lại", "chưa xử lý được")
    sums = Counter()
    for name in names:
        values = [groups[name].get(k, 0) for k in keys]
        sums.update(dict(zip(keys, values)))
        line((name, *values, values[1] / values[0] if values[0] else 0), formats=pct)
    line(("Tổng", *(sums[k] for k in keys), sums["bị loại"] / sums["thu được"] if sums["thu được"] else 0),
         bold=True, fill=BAND, formats=pct)
    note("Số bài đếm trước khi gộp tin trùng (nhiều bài có thể gộp thành một tin), nên \"Còn lại\" có thể lớn hơn số tin "
         "trong file. Một bài thu được từ nhiều luồng được đếm ở mỗi luồng.")

    section("5. Lý do bị loại theo luồng thu thập", ("Luồng thu thập", "Lý do", None, None, None, "Số bài"))
    sheet.merge_cells(start_row=sheet.max_row, start_column=2, end_row=sheet.max_row, end_column=5)
    for name in names:
        for key, count in sorted(groups[name].items(), key=lambda kv: -kv[1]):
            if key.startswith("loại · "):
                reason = key[len("loại · "):]
                r = line((name, DROP_REASONS_VI.get(reason, reason), None, None, None, count), formats=(None,) * 5 + ("#,##0",))
                sheet.merge_cells(start_row=r, start_column=2, end_row=r, end_column=5)

    section("6. Số tin theo quốc gia", ("Quốc gia", "Số tin", "Tỷ lệ"))
    for name, count in sorted((overview.get("countries") or {}).items(), key=lambda kv: (kv[0] == MISSING, -kv[1], kv[0])):
        line((name, count, share(count)), formats=precise)
    line(("Tổng", total, 1 if total else 0), bold=True, fill=BAND, formats=precise)

    _print_setup(sheet, f"MediReport · Tổng hợp kỳ {period}", landscape=False)


def workbook_bytes(monday, rows, overview, manifest):
    book = Workbook()
    period = _period(monday)[1]
    book.properties.title = f"MediReport · Báo cáo {period_word(monday)} {period}"
    book.properties.subject = "Xu hướng thị trường ở cữ và chăm sóc sau sinh"
    book.properties.creator = "Hệ thống báo cáo MediReport"
    sheet = book.active
    if rows:
        sheet.title = "Danh sách tin"
        write_list_sheet(sheet, rows, period)
        write_summary_sheet(book.create_sheet("Tổng hợp kỳ"), monday, rows, overview, manifest, period)
    else:  # owner 01/12/2026: a week with no news attaches "Tổng hợp kỳ" only, as the e-mail says
        sheet.title = "Tổng hợp kỳ"
        write_summary_sheet(sheet, monday, rows, overview, manifest, period)
    with BytesIO() as output:
        book.save(output)
        return output.getvalue()


def write_workbook(folder, monday, rows, overview, manifest, filename="BC53.xlsx"):
    attachment = workbook_bytes(monday, rows, overview, manifest)
    save_atomic(folder / filename, attachment)
    return attachment


def write_files(folder, monday, rows, overview, manifest):
    attachment = write_workbook(folder, monday, rows, overview, manifest)
    save_atomic(folder / "BC53.eml", compose_email(monday, rows, overview, attachment).as_bytes())


# ---------- e-mail (BRD 3.2: the 5 top stories and the number of stories in the file) ----------

EMAIL_TOP = 5
DISCLAIMER = ("Lưu ý: Nội dung do hệ thống AI tổng hợp từ các nguồn công khai, cần được kiểm tra lại trước khi sử dụng. "
              "Những tin có ghi chú \"Cần kiểm tra\" được nêu rõ lý do trong file đính kèm.")
GREETING = "Kính gửi Anh/Chị,"
BRAND = "MediReport"  # name readers see (26/11/2026); internal names stay BC53 (files, tasks, .env keys)
ATTACHMENT = BRAND
SIGNATURE = ("Trân trọng,", "Hệ thống báo cáo MediReport")
AUTO_NOTE = "Thư được gửi tự động từ hệ thống MediReport."


def _period(monday):
    end = period_end(monday)
    return f"{monday:%d/%m} – {end:%d/%m/%Y}", f"{monday:%d/%m}–{end:%d/%m/%Y}"


def _shown(value):
    return value if value and value != MISSING else ""


def _overview_line(rows, overview):
    countries_known = [k for k in (overview.get("countries") or {}) if k and k != MISSING]
    dims = sorted((overview.get("dimensions") or {}).items(), key=lambda kv: -kv[1])
    head = f"{len(rows)} tin từ {len(countries_known)} quốc gia" if countries_known else f"{len(rows)} tin"
    return head, [f"{name} {count}" for name, count in dims]


def _email_scope_line(rows):
    scopes = Counter(row.get("scopes") for row in rows)
    labels = (("Ở cữ", "Chỉ ở cữ"), ("Chăm sóc sau sinh", "Chỉ chăm sóc sau sinh"), (BOTH_SCOPES, BOTH_SCOPES))
    counts = [f"{label} {scopes[value]}" for value, label in labels]
    unknown = len(rows) - sum(scopes[value] for value, _ in labels)
    if unknown:
        counts.append(f"Chưa rõ {unknown}")
    return "Số tin theo phạm vi: " + " · ".join(counts) + "."


def _meta(row):
    published = _shown(row.get("published"))
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(published)):
        published = f"{published[8:10]}/{published[5:7]}/{published[:4]}"
    scope = _shown(row.get("scopes"))
    scope = "Ở cữ và chăm sóc sau sinh" if scope == BOTH_SCOPES else scope
    parts = [("Quốc gia", _shown(row.get("country"))), ("Phạm vi", scope),
             ("Nhóm", _shown(row.get("dimension"))), ("Ngày đăng", published)]
    sources = row.get("independent") or 1
    if isinstance(sources, int) and sources > 1:
        parts.append(("Nguồn", f"{sources} nguồn độc lập"))
    return [(k, v) for k, v in parts if v]


def _check_note(row):
    reasons = [r.strip() for r in str(row.get("check") or "").splitlines() if r.strip()]
    if not reasons:
        return ""
    note = reasons[0] if len(reasons[0]) <= 90 else reasons[0][:89] + "…"
    return note + (f" (+{len(reasons) - 1} lý do khác)" if len(reasons) > 1 else "")


def _email_selection(rows, overview):
    coverage = overview.get("score_coverage")
    if coverage is None:
        return rows[:EMAIL_TOP], ""
    top = [row for row in rows if row.get("score") is not None][:EMAIL_TOP]
    if coverage["scored"] < coverage["total"]:
        return top, (f"Đã chấm điểm {coverage['scored']}/{coverage['total']} tin. "
                     "Danh sách nổi bật là tạm thời." if top else
                     "Chưa có tin được chấm điểm để lập danh sách nổi bật.")
    return top, ""


def email_text(monday, rows, overview):
    """Plain-text part (also what the dashboard shows): same content as the HTML table."""
    long_period, _ = _period(monday)
    closing = ["", *SIGNATURE, "", AUTO_NOTE]
    if not rows:
        return "\n".join([GREETING, "",
                          f"Kỳ {long_period} không có tin mới đạt yêu cầu. Tin đến muộn sẽ được gộp sang kỳ sau.",
                          "File đính kèm chỉ gồm sheet \"Tổng hợp kỳ\".", *closing])
    head, dims = _overview_line(rows, overview)
    selected, score_note = _email_selection(rows, overview)
    top = len(selected)
    lines = [GREETING, "",
             f"Hệ thống MediReport xin gửi Anh/Chị báo cáo xu hướng thị trường ở cữ và chăm sóc sau sinh kỳ {long_period}.",
             f"Kỳ này có {head}. Danh sách đầy đủ có trong file đính kèm."]
    if score_note:
        lines.append(score_note)
    lines.append(_email_scope_line(rows))
    if dims:
        lines.append("Số tin theo nhóm: " + " · ".join(dims) + ".")
    if selected:
        lines += ["", f"{top} tin điểm cao nhất kỳ này", "-" * 60]
    for index, row in enumerate(selected, 1):
        lines.append(f"{index}. {row['title']}")
        meta = " | ".join(f"{k}: {v}" for k, v in _meta(row))
        if meta:
            lines.append(f"   {meta}")
        summary = _shown(row.get("summary")) or "Tóm tắt đang chờ kiểm tra; xem link gốc."
        lines.append(f"   {summary}")
        note = _check_note(row)
        if note:
            lines.append(f"   Cần kiểm tra: {note}")
        lines += [f"   Link: {row['url']}", ""]
    lines += [f"File đính kèm {ATTACHMENT}-{monday}.xlsx gồm sheet \"Danh sách tin\" ({len(rows)} tin, xếp theo điểm từ cao "
              "xuống thấp) và sheet \"Tổng hợp kỳ\".", "", DISCLAIMER, *closing]
    return "\n".join(lines)


def story_rows_html(rows, *, metadata=_meta):
    """Table rows (STT · Nội dung · Thông tin) of the weekly email; reused by personal schedule emails."""
    from html import escape
    trs = []
    for index, row in enumerate(rows, 1):
        url = row["url"] if str(row["url"]).startswith(("http://", "https://")) else ""
        title = escape(row["title"])
        title = (f"<a href=\"{escape(url, quote=True)}\" style=\"color:#1a4fa0;text-decoration:none;\">{title}</a>"
                 if url else title)
        summary = escape(_shown(row.get("summary")) or "Tóm tắt đang chờ kiểm tra; xem link gốc.")
        note = _check_note(row)
        note_html = (f"<div style=\"margin-top:6px;font-size:12px;color:#9a5b00;\">Cần kiểm tra: {escape(note)}</div>"
                     if note else "")
        meta = "".join(f"<div style=\"margin-bottom:4px;\"><span style=\"color:#8a93a3;\">{escape(k)}</span><br>"
                       f"{escape(v)}</div>" for k, v in metadata(row))
        shade = "#ffffff" if index % 2 else "#f7f9fc"
        trs.append(
            f"<tr style=\"background:{shade};\">"
            f"<td class=\"bc-num\" valign=\"top\" style=\"padding:12px 8px;border-bottom:1px solid #e3e8f0;"
            f"font-size:16px;font-weight:bold;color:#1f2a44;text-align:center;width:28px;\">{index}</td>"
            f"<td class=\"bc-content\" valign=\"top\" style=\"padding:12px 8px;border-bottom:1px solid #e3e8f0;\">"
            f"<div style=\"font-size:15px;font-weight:bold;line-height:1.4;margin-bottom:6px;\">{title}</div>"
            f"<div style=\"font-size:13px;line-height:1.55;color:#33405a;\">{summary}</div>{note_html}</td>"
            f"<td class=\"bc-meta\" valign=\"top\" style=\"padding:12px 8px;border-bottom:1px solid #e3e8f0;"
            f"font-size:12px;color:#33405a;width:140px;\">{meta}</td></tr>")
    return trs


def story_table_html(rows, *, metadata=_meta):
    th = ("padding:8px;font-size:12px;font-weight:bold;color:#5b6475;text-align:left;"
          "border-bottom:2px solid #1f2a44;")
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="border-collapse:collapse;border:1px solid #e3e8f0;">'
        f'<tr class="bc-head" style="background:#f0f3f8;"><th style="{th}text-align:center;">STT</th>'
        f'<th style="{th}">Nội dung</th><th class="bc-meta-h" style="{th}">Thông tin</th></tr>'
        f'{"".join(story_rows_html(rows, metadata=metadata))}</table>'
    )


def email_document(preheader, kicker, title, period_line, body, *, disclaimer=DISCLAIMER):
    """Email shell shared by the weekly report and personal schedules: navy header, white card, disclaimer footer."""
    from html import escape
    font = "font-family:Arial,'Segoe UI',Helvetica,sans-serif;"
    return (
        "<!doctype html><html lang=\"vi\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        # Phones: the "Thông tin" column moves under the story instead of squeezing it (Gmail app and iOS Mail
        # honour this; clients that drop <style> keep the 3-column table).
        "<style>@media only screen and (max-width:600px){"
        "tr.bc-head{display:none!important;}"
        "td.bc-num,td.bc-content,td.bc-meta{display:block!important;width:auto!important;border-bottom:none!important;}"
        "td.bc-num{text-align:left!important;padding:14px 10px 0!important;font-size:13px!important;color:#5b6475!important;}"
        "td.bc-content{padding:4px 10px 6px!important;}"
        "td.bc-meta{padding:0 10px 14px!important;border-bottom:1px solid #e3e8f0!important;}"
        "td.bc-meta div{display:inline-block;margin:0 14px 4px 0!important;}}</style></head>"
        f"<body style=\"margin:0;padding:0;background:#eef2f7;{font}\">"
        f"<div style=\"display:none;max-height:0;overflow:hidden;opacity:0;\">{escape(preheader)}</div>"
        "<table role=\"presentation\" width=\"100%\" cellpadding=\"0\" cellspacing=\"0\" style=\"background:#eef2f7;\">"
        "<tr><td align=\"center\" style=\"padding:20px 10px;\">"
        "<table role=\"presentation\" width=\"100%\" cellpadding=\"0\" cellspacing=\"0\" "
        "style=\"max-width:720px;background:#ffffff;border-radius:8px;\">"
        "<tr><td style=\"background:#1f2a44;border-radius:8px 8px 0 0;padding:18px 22px;\">"
        f"<div style=\"font-size:12px;letter-spacing:1px;color:#b9c4d8;\">{escape(kicker)}</div>"
        "<div style=\"font-size:19px;font-weight:bold;color:#ffffff;margin-top:4px;\">"
        f"{escape(title)}</div>"
        f"<div style=\"font-size:13px;color:#dfe6f2;margin-top:4px;\">{escape(period_line)}</div></td></tr>"
        f"<tr><td style=\"padding:20px 22px 22px;\">{body}</td></tr>"
        "<tr><td style=\"padding:14px 22px;border-top:1px solid #e3e8f0;font-size:12px;color:#8a93a3;"
        f"line-height:1.5;\">{escape(disclaimer)}<br>{escape(AUTO_NOTE)}</td></tr>"
        "</table></td></tr></table></body></html>")


def email_html(monday, rows, overview):
    """HTML part: inline styles and table layout only, so Gmail and Outlook render it the same."""
    from html import escape
    long_period, _ = _period(monday)
    p ="margin:0 0 10px;font-size:14px;line-height:1.6;color:#1f2a44;"
    greeting = f"<p style=\"{p}\">{escape(GREETING)}</p>"
    closing = (f"<p style=\"{p}margin-top:18px;\">{escape(SIGNATURE[0])}<br><b>{escape(SIGNATURE[1])}</b></p>")
    if not rows:
        body = (f"{greeting}<p style=\"{p}\">Kỳ {escape(long_period)} không có tin mới đạt yêu cầu. Tin đến muộn sẽ "
                "được gộp sang kỳ sau.</p>"
                f"<p style=\"{p}\">File đính kèm chỉ gồm sheet \"Tổng hợp kỳ\".</p>{closing}")
        preheader = f"Kỳ {long_period}: không có tin mới"
    else:
        head, dims = _overview_line(rows, overview)
        top, score_note = _email_selection(rows, overview)
        score_html = f'<p style="{p}">{escape(score_note)}</p>' if score_note else ""
        dims_html = (f"<p style=\"margin:0 0 6px;font-size:13px;color:#5b6475;\">Số tin theo nhóm: "
                     f"{escape(' · '.join(dims))}.</p>" if dims else "")
        top_html = (
            f"<h2 style=\"font-size:16px;color:#1f2a44;margin:20px 0 8px;\">{len(top)} tin điểm cao nhất kỳ này</h2>"
            f"{story_table_html(top)}"
        ) if top else ""
        body = (
            f"{greeting}<p style=\"{p}\">Hệ thống MediReport xin gửi Anh/Chị báo cáo xu hướng thị trường ở cữ và chăm sóc "
            f"sau sinh kỳ <b>{escape(long_period)}</b>. Kỳ này có <b>{escape(head)}</b>. "
            f"Danh sách đầy đủ có trong file đính kèm.</p>{score_html}"
            f"<p style=\"margin:0 0 6px;font-size:13px;color:#5b6475;\">{escape(_email_scope_line(rows))}</p>"
            f"{dims_html}{top_html}"
            f"<p style=\"{p}margin-top:18px;\">File đính kèm <b>{ATTACHMENT}-{monday}.xlsx</b> gồm sheet \"Danh sách tin\" "
            f"({len(rows)} tin, xếp theo điểm từ cao xuống thấp) và sheet \"Tổng hợp kỳ\".</p>{closing}")
        preheader = f"{len(top)} tin nổi bật kỳ {long_period}: {rows[0]['title']}"
    return email_document(preheader, "MEDIREPORT · BÁO CÁO TUẦN", "Xu hướng thị trường ở cữ và chăm sóc sau sinh",
                          f"Kỳ {long_period}", body)


def compose_email(monday, rows, overview, attachment):
    """multipart/alternative (text + HTML) with the Excel attached. The plain part keeps the old wording
    ("5 tin điểm cao nhất", "không có tin mới") for the dashboard preview and for mail clients without HTML."""
    _, short_period = _period(monday)
    email = EmailMessage(policy=REPORT_EMAIL_POLICY)
    if rows:
        email["Subject"] = f"[MediReport] Báo cáo {period_word(monday)}: Xu hướng thị trường ở cữ và chăm sóc sau sinh | Kỳ {short_period}"
    else:
        email["Subject"] = f"[MediReport] Báo cáo {period_word(monday)}: Không có tin mới | Kỳ {short_period}"
    email.set_content(email_text(monday, rows, overview))
    email.add_alternative(email_html(monday, rows, overview), subtype="html")
    email.add_attachment(attachment, maintype="application",
                         subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet", filename=f"{ATTACHMENT}-{monday}.xlsx")
    return email


def main():
    sys.path.insert(0, str(ROOT))
    import collect  # noqa: F401  (loads .env)
    from eval_screen import env
    from jev import Jev
    from luna import Luna
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["build", "send"])
    parser.add_argument("--week", type=date.fromisoformat, help="Monday of the report week; default: last week")
    parser.add_argument("--from", dest="date_from", type=date.fromisoformat, help="custom period: first day (with --through)")
    parser.add_argument("--through", dest="date_through", type=date.fromisoformat, help="custom period: last day")
    parser.add_argument("--resend", action="store_true", help="send: also send to addresses that already got this period")
    parser.add_argument("--rebuild", action="store_true", help="send: build again even if the folder exists")
    parser.add_argument("--rebuild-sent", action="store_true",
                        help="build: cho phép dựng lại kỳ tuần đã gửi (chỉ khi chủ dự án đã duyệt; ghi đè file đã gửi)")
    parser.add_argument("--backcut", action="store_true",
                        help="build from data/weekly-backcut (older weeks cut again from the store for ranking labels)")
    parser.add_argument("--judge", choices=["jev", "luna"], default=JUDGE,
                        help="screening judge; the one that is not JUDGE writes to a '-<judge>' folder and never sends")
    parser.add_argument("--variant", choices=VARIANTS, default=OFFICIAL_VARIANT,
                        help=f"{OFFICIAL_VARIANT} is the sent report (docs/System Upgrade 2026-11-19.md); v1 = the report "
                             "until 19/11/2026, v2 = the experiment with R5; other variants write to '-<variant>'")
    parser.add_argument("--snapshot-dir", type=Path, help="folder of weekly snapshots (default data/weekly or data/weekly-backcut)")
    parser.add_argument("--out-base", type=Path, help="folder that receives <week>/ (default reports/weekly...)")
    args = parser.parse_args()
    custom = bool(args.date_from or args.date_through)
    if custom:
        if not (args.date_from and args.date_through) or args.week or args.backcut:
            parser.error("Kỳ tự chọn cần cả --from và --through, không đi cùng --week/--backcut")
        try:
            monday = Span(args.date_from, args.date_through)
        except ValueError as exc:
            parser.error(str(exc))
    else:
        monday = args.week or previous_monday()
        if monday.weekday():
            parser.error("--week phải là thứ Hai")
    if args.backcut and args.action == "send":
        parser.error("--backcut chỉ dùng để dựng báo cáo đo xếp hạng, không gửi")
    if (args.judge != JUDGE or args.variant != OFFICIAL_VARIANT or args.out_base or args.snapshot_dir) and args.action == "send":
        parser.error(f"Chỉ gửi bản chính thức (bộ chấm {JUDGE}, variant {OFFICIAL_VARIANT})")
    base = args.out_base or (CUSTOM_OUT if custom else ROOT / "reports" / "weekly-backcut" if args.backcut else OUT)
    if args.judge != JUDGE:
        base = base.with_name(f"{base.name}-{args.judge}")
    if args.variant != OFFICIAL_VARIANT:
        base = base.with_name(f"{base.name}-{args.variant}")
    folder = base / (monday.key if custom else str(monday))
    if args.action == "build" or args.rebuild or not (folder / "manifest.json").exists():
        sent_to = sent_addresses(monday) if base == OUT and not custom else []
        if sent_to and not args.rebuild_sent:
            # 01/12/2026 (AGENTS.md rule, incident 26/11): the files of a sent week are what the readers received.
            parser.error(f"Tuần {monday} đã gửi cho {len(sent_to)} địa chỉ; dựng lại sẽ ghi đè file đã gửi. "
                         "Thêm --rebuild-sent nếu chủ dự án đã duyệt.")
        snapshot_dir = args.snapshot_dir or (CUSTOM_SNAPSHOTS if custom else ROOT / "data" / "weekly-backcut" if args.backcut else WEEKLY)
        limit = call_budget(len(read_jsonl(snapshot_paths(monday, snapshot_dir)[0])))
        luna = CachedModel(Luna(env("OPENAI_API_KEY"), max_calls=limit), ROOT / "data" / "luna_cache.jsonl")
        scope_jev = detail_jev = None
        sjf_only = args.variant == OFFICIAL_VARIANT and not args.backcut
        country_reviewer = (CachedModel(Luna(env("OPENAI_API_KEY"), max_calls=COUNTRY_REVIEW_LIMIT),
                                         ROOT / "data" / "country_review_cache.jsonl") if sjf_only and not custom else None)
        if args.judge == "luna":
            import screen_luna
            judge = screen_luna.make_judge(env("OPENAI_API_KEY"), max_calls=limit)
            cache = screen.Cache(None)  # every call already goes through the Luna cache; guardrail notes are recounted
        else:
            jev_key = env("TYPESAFE_API_KEY")
            judge, cache = Jev(jev_key, max_calls=limit), None
            if args.variant == "v4" and not args.backcut:
                scope_jev = Jev(jev_key, max_calls=limit)
            if sjf_only:
                detail_jev = Jev(jev_key, max_calls=limit)
        telemetry.configure()
        tags = [f"variant:{args.variant}", f"judge:{args.judge}"] + (["backcut"] if args.backcut else [])
        with telemetry.run("medireport-weekly-build", session_id=f"week-{monday}", tags=tags,
                           metadata=dict(week=str(monday), variant=args.variant, judge=args.judge,
                                         snapshot_dir=snapshot_dir.name),
                           input=dict(week=str(monday), variant=args.variant, judge=args.judge)) as trace:
            # A custom period is a look-back over any days, so news already sent in a weekly report stays in it.
            folder, manifest = build(monday, jev=judge, luna=luna, out_dir=folder, cache=cache, variant=args.variant,
                                     snapshot_dir=snapshot_dir, history=set() if custom else None,
                                     scope_jev=scope_jev, selective_scope=scope_jev is not None,
                                     sjf_only=sjf_only, detail_jev=detail_jev, country_reviewer=country_reviewer)
            trace.output = dict(folder=folder.name, in_file=manifest["in_file"], routes=manifest["routes"],
                                cost_usd=manifest["cost_usd"], calls=manifest["calls"],
                                call_limit_hits=manifest["call_limit_hits"],
                                scope_routing=manifest.get("scope_routing"),
                                top5=manifest["rankings"][manifest["official_ranking"]][:5])
        print(json.dumps(dict(folder=str(folder), in_file=manifest["in_file"], routes=manifest["routes"],
                              cost_usd=manifest["cost_usd"], calls=manifest["calls"],
                              call_limit_hits=manifest["call_limit_hits"],
                              scope_routing=manifest.get("scope_routing"),
                              langfuse=telemetry.status()), ensure_ascii=False))
        if any(manifest["call_limit_hits"].values()):
            print(f"CẢNH BÁO: lượt dựng chạm trần {limit} lượt gọi, một số bước bị bỏ: {manifest['call_limit_hits']}",
                  file=sys.stderr)
    if args.action == "send":
        import report_email
        import report_operations
        decisions = json.loads((folder / "decisions.json").read_text(encoding="utf-8"))
        ids = sorted({i for d in decisions if d["route"] == "keep" for i in d["member_ids"]})
        sent_now = []
        try:
            telemetry.configure()
            with telemetry.run("medireport-report-delivery", session_id=f"week-{monday}",
                               metadata=dict(period=str(monday), custom=custom, resend=args.resend)):
                telemetry.stage("Gửi báo cáo")
                send_at, send_clock = datetime.now(timezone.utc), perf_counter()
                states = report_operations.deliver(run_id(monday), report_email.read(folder), ids, resend=args.resend,
                                                   record_published=not custom, sent_now=sent_now)
                if sent_now:
                    archive_sent(folder, sent_now, resend=args.resend)
                if sent_now and not custom:
                    print("MEASURE " + json.dumps(dict(key="send", week=str(monday), started=send_at.isoformat(),
                          finished=datetime.now(timezone.utc).isoformat(), ms=round((perf_counter() - send_clock) * 1000),
                          exit=0, sent=len(sent_now))), flush=True)
                telemetry.stage("Kết quả gửi", sent=len(sent_now), failed=sum(st == "failed" for st in states.values()))
        except ValueError as exc:  # no Gmail app password, no recipient, SMTP refused: logged, the files stay ready
            print("SEND FAILED:", exc, file=sys.stderr)
            raise SystemExit(2)
        skipped = sorted(e for e, st in states.items() if st == "sent" and e not in sent_now)
        print(f"Đã gửi mới: {len(sent_now)} địa chỉ" + (f"; bỏ qua {len(skipped)} địa chỉ đã nhận {period_word(monday)} này trước đó"
                                                       if skipped else ""))
        print(json.dumps(dict(sent=states, sent_now=sorted(sent_now), skipped=skipped), ensure_ascii=False))


if __name__ == "__main__":
    main()
