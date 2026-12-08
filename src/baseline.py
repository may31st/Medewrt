"""Weekly baseline report from the MediNewsReport collector export."""
import argparse
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

import telemetry
from baseline_report import write_report
from delivery import recipient_settings
from luna import Luna, ModelError, MODEL
from jev import JEV_MODEL, PROFILES, Jev, RoutedProvider

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
VN = timezone(timedelta(hours=7))
SCOPES = {"confinement": "Ở cữ", "postpartum_care": "Dịch vụ, sản phẩm, nghiên cứu chăm sóc sau sinh"}
# One definition of "on topic" for the report, the labelling guide (label_sample.py) and the weekly audit
# (auto_audit.py). v3, 18/11/2026: research and clinical practice about the mother's postpartum health are kept
# (decision of the report owner); pregnancy-only, birth-only and newborn-only items are not.
# v4, 18/11/2026: the owner's review of 13 borderline rows (data/labels/sample-2026-11-18.reviewed.csv) added the
# cases below: confinement culture debated on social media and pelvic-floor rehab (产康) are in; share-trading
# filings, post-weaning cosmetic surgery, pregnancy-only drugs and broad pregnancy-to-toddler portals are out;
# workplace maternity rights are out for now (possible future scope).
CLASSIFY_RUBRIC = """
Phân loại cho báo cáo thị trường BC53. Chọn confinement cho cơ sở, gói, tập quán ở cữ, kể cả thảo luận về
quan điểm, văn hóa kiêng cữ và việc "phá cữ" trên mạng xã hội. Chọn postpartum_care cho dịch vụ, sản phẩm,
chính sách, trải nghiệm hoặc nghiên cứu/thực hành chuyên môn về chăm sóc và sức khỏe của mẹ trong giai đoạn
sau sinh (hồi phục, phục hồi sàn chậu và khung chậu, sức khỏe tâm thần, cho con bú và sữa mẹ, biến chứng sau
sinh, thăm khám tại nhà sau sinh, mô hình chăm sóc). Có thể chọn cả hai khi có bằng chứng.
Không giữ: mục chỉ về thai kỳ (kể cả thuốc hay bệnh lý tâm lý của thai phụ), cuộc sinh, IVF hoặc trẻ sơ sinh
mà không có góc chăm sóc mẹ sau sinh; báo cáo giao dịch cổ phiếu hay công bố tài chính định kỳ của doanh
nghiệp không có nội dung về dịch vụ; quảng cáo phẫu thuật thẩm mỹ; cổng thông tin chung từ mang thai đến
nuôi con mà sau sinh chỉ là một nhánh nhỏ; quyền lợi thai sản và chính sách lao động nơi công sở.
Quảng bá rõ nguồn chỉ có thể là tín hiệu ra mắt và không chứng minh hiệu quả. Loại seeding rõ ràng.
Không suy diễn từ từ khóa sau sinh nằm ngoài trọng tâm, từ tên tạp chí hoặc từ nhãn của nguồn thu thập.
Với nội dung phù hợp chọn đúng một chiều: services (dịch vụ mới), demand (nhu cầu khách hàng),
products (sản phẩm và công nghệ), market (thị trường, chính sách, nghiên cứu/chuyên môn).
Trả scopes rỗng và dimension none nếu ngoài phạm vi. Dùng disposition=reject cho mục rõ ràng ngoài
phạm vi, review khi tiêu đề/bằng chứng chưa đủ để phân biệt, và keep khi bằng chứng thể hiện rõ ít
nhất một phạm vi. Viết lý do tiếng Việt.
""".strip()
DIMENSIONS = {"services": "Dịch vụ mới", "demand": "Nhu cầu khách hàng",
              "products": "Sản phẩm & công nghệ", "market": "Thị trường & chuyên môn"}
GROUPS = ("newsletter_website", "web_crawl", "search", "social_community")
SPEC = "bc53-baseline-v4"  # v4 18/11/2026: owner's review of borderline cases (CLASSIFY_RUBRIC)


def schema(**props):
    return dict(type="object", additionalProperties=False, properties=props, required=list(props))


STRING = {"type": "string"}
CLASSIFY = schema(scopes={"type": "array", "items": {"type": "string", "enum": list(SCOPES)}},
                  dimension={"type": "string", "enum": ["none", *DIMENSIONS]}, reason=STRING,
                  disposition={"type": "string", "enum": ["keep", "reject", "review"]})
DRAFT = schema(title_vi=STRING, summary_vi=STRING, evidence_quote=STRING, specifications=STRING, feedback=STRING)
VERIFY = schema(supported={"type": "boolean"}, reason=STRING)


def published_day(value):
    if not value:
        return None
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return date.fromisoformat(value)
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(VN).date() if parsed.tzinfo is not None else None
    except ValueError:
        return None


def eligible(value, start, end):
    day = published_day(value)
    return day is not None and start <= day < end


NUMBER = re.compile(r"(?<![\w.,])[+−-]?\d+(?:[.,]\d+)*(?:\s*%)?")


def numeric_mentions(text):
    for match in NUMBER.finditer(text):
        value = match.group().replace(" ", "").replace("−", "-")
        sign = value[:1] if value[:1] in "+-" else ""
        value = value[len(sign):]
        percent = "%" if value.endswith("%") else ""
        value = value.removesuffix("%")
        if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", value) and not (percent and value.count(".") + value.count(",") == 1):
            value = re.sub(r"[.,]", "", value)
        else:
            value = value.replace(",", ".")
        yield sign + value + percent


def unsupported_numbers(draft, evidence):
    missing = set(numeric_mentions(draft)) - set(numeric_mentions(evidence))
    # Report the number once when its percentage form is also new.
    return sorted(n for n in missing if not n.endswith("%") or n[:-1] not in missing)


def canonical(raw):
    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("URL nguồn không hợp lệ")
    params = [(key, value) for key, value in parse_qsl(parsed.query, keep_blank_values=True)
              if not key.casefold().startswith("utm_") and key.casefold() not in {"fbclid", "gclid"}]
    fragment = parsed.fragment if re.fullmatch(r"reply\d+", parsed.fragment) else ""
    return urlunsplit(parsed._replace(netloc=parsed.netloc.lower(), query=urlencode(params), fragment=fragment))


def merge(rows):
    clusters = {}
    for raw in rows:
        row = dict(raw, url=canonical(raw["url"]))
        doi = str(row.get("doi") or "").lower().strip()
        key = ("doi", doi) if doi and row["kind"] == "research" else ("url", row["url"])
        clusters.setdefault(key, []).append(row)
    return list(clusters.values())


PERSONAL = (
    (re.compile(r"(?<![\w.])@[\w.\-]{2,}"), "@user"),                       # handles and mentions
    (re.compile(r"[\w.+\-]+@[\w\-]+\.[\w.\-]+"), "[email]"),
    (re.compile(r"https?://\S+"), "[link]"),
    # Phone numbers start with + or 0 (0912 345 678, +84 912.345.678); prices such as 20.000.000 do not.
    (re.compile(r"(?<![\w.,])(?:\+\d{1,3}[ .\-]?|0)\d{2,4}(?:[ .\-]?\d{3,4}){2}(?!\w|[.,]\d)"), "[phone]"),
)


PLACEHOLDER_TITLE = re.compile(r"(Bluesky|Mastodon|YouTube|TikTok|Bilibili|Threads|Reddit)\s+public\s+(post|comment|video)",
                               re.I)  # collectors' stand-in titles for posts that have none


def redact_personal(text):
    """Social text goes to the models without the people in it: handles, e-mail addresses, links, phone numbers."""
    for pattern, replacement in PERSONAL:
        text = pattern.sub(replacement, text)
    return text


# A search snippet cut inside an HTML entity ("Miz Women&ap ...") reached a summary on 23/11/2026.
BROKEN_ENTITY = re.compile(r"&[a-z]{1,7}\s*(?:\.\.\.|…)")


def clean_source_text(text):
    """Source text as a reader sees it: HTML entities decoded, an entity cut by truncation replaced by an ellipsis."""
    return html.unescape(BROKEN_ENTITY.sub("…", text))


def evidence_for(row):
    # Excerpts reach the models only when the source registry allows it (collect.model_input_allowed).
    title = clean_source_text(str(row.get("title") or "")).strip()[:500]
    excerpt = clean_source_text(str(row.get("evidence_excerpt") or "")).strip()[:3500] if row.get("model_input_allowed") is True else ""
    social = row["kind"] in {"comment", "post"} and "social_community" in row.get("group", [])
    if social:
        if not excerpt:
            return "", "none"
        title, excerpt = redact_personal(title), redact_personal(excerpt)
        if PLACEHOLDER_TITLE.fullmatch(title) or excerpt.startswith(title[:80]):
            title = ""  # a post's title is its own first line; do not send the text twice
    if not excerpt:
        return title, "title"
    return (title + "\n" + excerpt).strip(), "excerpt"


def process(cluster, start, end, provider, history):
    group = sorted({g for r in cluster for g in r.get("group", [])})
    current = [r for r in cluster if eligible(r.get("published_at"), start, end)]
    row = max(current or cluster, key=lambda r: (evidence_for(r)[1] == "excerpt", len(r.get("title") or "")))
    item = dict(title=row.get("title") or "", summary="", kind=row["kind"], status="review",
                reason="", url=row["url"], links=sorted({r["url"] for r in cluster} - {row["url"]}),
                source_ids=sorted({s for r in cluster for s in r.get("source_ids", [])}),
                group=group, scopes=[], dimension="", published=row.get("published_at"),
                observed=row.get("observed_at"), language=row.get("language"), country=row.get("country"),
                quote="", evidence_level="", score=None, specifications="", feedback="")
    identity = str(row.get("doi") or row["url"]).casefold() if row["kind"] == "research" and row.get("doi") else row["url"]
    item["item_id"] = hashlib.sha256(identity.encode()).hexdigest()
    if row["kind"] == "baseline":
        return dict(item, status="baseline", reason="Trang dữ liệu nền. Cần hai bản chụp có thể so sánh.")
    if not current:
        if all(published_day(r.get("published_at")) is None for r in cluster):
            return dict(item, reason="Chưa xác minh ngày công bố")
        return dict(item, status="outside_period", reason="Ngày công bố ngoài kỳ")
    if item["item_id"] in history:
        return dict(item, status="previously_published", reason="Đã phát hành theo lịch sử đầu vào")
    evidence, level = evidence_for(row)
    if hasattr(provider, "item_id"):
        provider.item_id = item["item_id"]
    item["evidence_level"] = level
    if not evidence:
        return dict(item, reason="Thiếu đoạn nguồn hoặc ngữ cảnh bài cha")
    try:
        decision = provider.ask("classify", CLASSIFY_RUBRIC, {"evidence": evidence, "kind": row["kind"]}, CLASSIFY)
        scopes = list(dict.fromkeys(decision["scopes"]))
        disposition = decision.get("disposition", "keep" if scopes else "reject")
        item["classification"] = disposition
        if disposition == "review":
            return dict(item, reason=decision["reason"])
        if disposition == "reject" and not scopes and decision["dimension"] == "none":
            return dict(item, status="rejected", reason=decision["reason"])
        if disposition != "keep" or not scopes or not set(scopes) <= SCOPES.keys() or decision["dimension"] not in DIMENSIONS:
            return dict(item, reason="Nhãn hoặc chiều thông tin không hợp lệ")
        item.update(scopes=scopes, dimension=decision["dimension"])
        draft = provider.ask("draft", """
Viết tiêu đề và tóm tắt tiếng Việt cho Khối Kinh doanh. Chỉ nêu điều được bằng chứng hỗ trợ.
Giữ đúng ngữ cảnh: nghiên cứu đánh giá/thử nghiệm một can thiệp chỉ là nghiên cứu về can thiệp,
một bài quan sát chỉ nêu quan hệ khi nguồn xác nhận, thông cáo thương hiệu chỉ phản ánh công bố.
Với tiêu đề nghiên cứu, giữ rõ chủ thể là nghiên cứu và dùng cách diễn đạt trung tính.
Nếu bằng chứng chỉ là tiêu đề, chỉ tóm tắt chủ đề của công bố, không suy diễn kết quả, hiệu quả,
nguyên nhân, số liệu hay khuyến cáo. Giữ nguyên tên, đơn vị và các con số được dẫn. evidence_quote
là một trích dẫn nguyên văn ngắn nằm trong bằng chứng. Chỉ điền thông số và phản hồi khi có
nội dung tương ứng, trường hợp còn lại trả chuỗi rỗng.
""".strip(), {"evidence": evidence, "evidence_level": level, "kind": row["kind"]}, DRAFT)
        quote = " ".join(draft["evidence_quote"].split())
        if not quote or quote not in " ".join(evidence.split()):
            return dict(item, reason="Trích dẫn không khớp nguồn")
        item.update(title=draft["title_vi"], summary=draft["summary_vi"], quote=quote,
                    specifications=draft["specifications"], feedback=draft["feedback"])
        written = " ".join(item[k] for k in ("title", "summary", "specifications", "feedback"))
        if unsupported_numbers(written, evidence):
            return dict(item, verification="blocked_number", reason="Có con số hoặc tỷ lệ thiếu trong bằng chứng")
        checked = provider.ask("verify", """
Kiểm tra từng khẳng định trong tiêu đề, tóm tắt, thông số và phản hồi. Chỉ chấp nhận nếu mọi khẳng
định được chính bằng chứng hỗ trợ. Kiểm kỹ số, đơn vị, tên, hiệu quả, và phân biệt chủ đề nghiên cứu
với kết quả nghiên cứu; kiểm việc dịch chuyển đối tượng, phủ định, quan hệ nhân quả và phạm vi áp dụng.
Một chi tiết xuất hiện trong trích dẫn không xác nhận những chi tiết còn lại. Trả supported=false nếu mâu thuẫn hoặc thiếu bằng chứng. Viết lý do tiếng Việt.
""".strip(), {"evidence": evidence, "draft": draft}, VERIFY)
        item["verification"] = checked.get("verdict", "supported" if checked["supported"] else "not_supported")
        if "fields" in checked:
            item["verification_by_field"] = checked["fields"]
        if checked["supported"] is not True:
            return dict(item, reason=checked["reason"])
        # Do not infer independent corroboration from mirror URLs or discovery routes.
        score = (2 if level == "excerpt" else 1) + int(row["kind"] in {"filing", "research", "policy_candidate"})
        return dict(item, status="approved", score=score, reason="")
    except ModelError as exc:
        return dict(item, reason=str(exc), model_error=True)


def run(rows, end, folder, provider, *, coverage="unknown", start=None, history=(), recipients=()):
    if start is None and end.weekday() != 0:
        raise ValueError("Mốc kết thúc kỳ phải là thứ Hai")
    if coverage not in {"unknown", "partial", "ok"}:
        raise ValueError("Trạng thái độ phủ không hợp lệ")
    start = start if start is not None else end - timedelta(days=7)
    if start >= end:
        raise ValueError("Ngày bắt đầu phải trước ngày kết thúc")
    history = frozenset(history)
    history_hash = hashlib.sha256(json.dumps(sorted(history)).encode()).hexdigest()
    started = time.monotonic()
    run_id = uuid4().hex
    provider.run_id = run_id
    profile = getattr(provider, "profile", "baseline")
    raw = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    folder.mkdir(parents=True, exist_ok=True)
    if any((folder / name).exists() for name in ("manifest.json", "BC53.xlsx", "BC53.eml")):
        raise ValueError("Thư mục đã có báo cáo, hãy chọn thư mục lượt chạy mới")
    try:
        with (folder / "input.json").open("xb") as snapshot:
            snapshot.write(raw)
    except FileExistsError:
        raise ValueError("Thư mục đã được một lượt chạy sử dụng") from None
    clusters = merge(rows)
    decisions = [process(cluster, start, end, provider, history) for cluster in clusters]
    approved = sorted((x for x in decisions if x["status"] == "approved"),
                      key=lambda x: (-x["score"], x["url"]))
    counts = Counter(row["status"] for row in decisions)
    stats = {key: counts[key] for key in ("approved", "review", "rejected", "baseline", "outside_period", "previously_published")}
    stats.update(input=len(rows), merged=len(rows)-len(clusters), model_errors=sum(bool(x.get("model_error")) for x in decisions))
    by_group = {group: {"input": sum(group in row.get("group", []) for row in rows),
                        **dict(Counter(x["status"] for x in decisions if group in x["group"]))}
                for group in GROUPS}
    calls = getattr(provider, "calls", [])
    stage_cost = Counter()
    for call in calls:
        if call["estimated_usd"] is not None:
            stage_cost[call["stage"]] += call["estimated_usd"]
    cost = round(sum(stage_cost.values()), 12)
    missing_usage = sum(call["estimated_usd"] is None for call in calls)
    source_coverage = coverage
    if stats["model_errors"]:
        coverage = "partial"
    if hasattr(provider, "close"):
        provider.close()
    fallbacks = getattr(provider, "fallbacks", [])
    usd_by_provider = Counter()
    for call in calls:
        if call["estimated_usd"] is not None:
            usd_by_provider[call.get("provider", "openai")] += call["estimated_usd"]
    manifest = dict(run_id=run_id, profile=profile, rubric=SPEC, model=MODEL,
                    route={stage: "typesafe" if stage in PROFILES[profile] else "openai"
                           for stage in ("classify", "draft", "verify")},
                    model_versions=sorted({call["model"] for call in calls}),
                    jev_model=getattr(getattr(provider, "jev", None), "model", None),
                    jev_threshold=getattr(getattr(provider, "jev", None), "threshold", None),
                    fallbacks=fallbacks, usd_by_provider=dict(usd_by_provider),
                    start=str(start), end_exclusive=str(end), timezone="Asia/Ho_Chi_Minh",
                    history_sha256=history_hash, history_items=len(history),
                    snapshot_sha256=hashlib.sha256(raw).hexdigest(), coverage=coverage, source_coverage=source_coverage,
                    stats=stats, by_group=by_group, model_attempts=len(calls),
                    estimated_model_usd=cost if stage_cost else None, missing_usage_attempts=missing_usage,
                    estimated_usd_per_approved=round(cost/len(approved), 12) if approved and stage_cost else None,
                    usd_by_stage=dict(stage_cost), elapsed_seconds=round(time.monotonic()-started, 3),
                    langfuse=getattr(provider, "telemetry_status", "disabled"))
    (folder / "decisions.json").write_text(json.dumps(decisions, ensure_ascii=False, indent=2), encoding="utf-8")
    with (folder / "usage.jsonl").open("w", encoding="utf-8") as output:
        for call in calls:
            output.write(json.dumps(call, ensure_ascii=False) + "\n")
    write_report(folder, manifest, approved, [x for x in decisions if x["status"] == "review"],
                 recipients=recipients)
    (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--week-end", type=date.fromisoformat, help="Thứ Hai ngay sau kỳ, YYYY-MM-DD")
    parser.add_argument("--from-date", type=date.fromisoformat)
    parser.add_argument("--through-date", type=date.fromisoformat, help="Ngày cuối tính cả ngày")
    parser.add_argument("--history", type=Path, help="JSON array ID từ sổ phát hành đã xác nhận")
    parser.add_argument("--input", type=Path, default=ROOT / "data" / "items.jsonl")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--collect", action="store_true", help="Thu các tuyến CLI trước khi lập báo cáo")
    parser.add_argument("--max-calls", type=int, default=300, choices=range(1, 1001), metavar="1..1000")
    parser.add_argument("--profile", choices=PROFILES, default="baseline")
    parser.add_argument("--jev-model", default=JEV_MODEL)
    parser.add_argument("--jev-threshold", type=float, default=.65)
    args = parser.parse_args()
    today = datetime.now(VN).date()
    end = args.week_end or today - timedelta(days=today.weekday())
    start = args.from_date
    if start is not None or args.through_date is not None:
        if not start or not args.through_date or args.week_end or not start <= args.through_date < today:
            parser.error("Chọn hai ngày hợp lệ đã qua bằng --from-date và --through-date")
        end = args.through_date + timedelta(days=1)
    elif end.weekday() or end > today:
        parser.error("Chọn thứ Hai đã tới hoặc đã qua")
    history = json.loads(args.history.read_text(encoding="utf-8-sig")) if args.history else []
    if not isinstance(history, list) or not all(isinstance(x, str) and re.fullmatch(r"[0-9a-f]{64}", x) for x in history):
        parser.error("--history cần JSON array các item_id hợp lệ")
    provider = Luna(os.environ.get("OPENAI_API_KEY", ""), args.max_calls)
    jev = Jev(os.environ.get("TYPESAFE_API_KEY", ""), args.jev_model, args.max_calls, args.jev_threshold) if PROFILES[args.profile] else None
    provider = RoutedProvider(provider, jev, args.profile, args.max_calls)
    coverage = "unknown"
    if args.collect:
        if args.input.resolve() != (ROOT / "data" / "items.jsonl").resolve():
            parser.error("--collect dùng kho dữ liệu chính")
        common = [sys.executable, "-X", "utf8", "-B", str(ROOT / "src/collect.py")]
        lookback = max(14, (today - (start or end)).days + (1 if start else 8))
        if lookback > 90:
            parser.error("Kỳ nằm ngoài cửa sổ thu tối đa 90 ngày, hãy dùng snapshot đã lưu")
        result = subprocess.run(common + ["run", "--days", str(lookback)], cwd=ROOT, check=False)
        if result.returncode:
            coverage = "partial"
        subprocess.run(common + ["export"], cwd=ROOT, check=True)
    raw = args.input.read_text(encoding="utf-8-sig")
    rows = json.loads(raw) if raw.lstrip().startswith("[") else [
        json.loads(line) for line in raw.split("\n") if line.strip()
    ]
    out = args.out or ROOT / "reports" / str(end) / (args.profile + "-" + uuid4().hex[:8])
    recipients = [row["email"] for row in recipient_settings() if row["enabled"]]
    telemetry.configure()
    with telemetry.run("bc53-baseline-report", session_id=f"week-{end}", tags=[f"profile:{args.profile}"],
                       metadata=dict(profile=args.profile, input=args.input.name), input=dict(period_end=str(end))) as trace:
        manifest = run(rows, end, out, provider, coverage=coverage, start=start, history=history, recipients=recipients)
        trace.output = {key: manifest.get(key) for key in ("run_id", "coverage", "stats", "estimated_usd") if key in manifest}
    print(json.dumps({"folder": str(out), **manifest}, ensure_ascii=False))
    return int(bool(manifest["stats"]["model_errors"]))


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        print(str(exc), file=sys.stderr)
        raise SystemExit(2)
