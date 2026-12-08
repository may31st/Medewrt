"""Build the country catalogue from sourced report fields using local rules."""
import hashlib
import json
import re
import unicodedata
from copy import deepcopy


SERVICES = "Dịch vụ ở cữ & giá"
POLICY = "Chính sách & hỗ trợ của nhà nước"
PRACTICES = "Tập tục & nhu cầu của người mẹ"
PRODUCTS = "Sản phẩm & công nghệ"
SECTIONS = (SERVICES, POLICY, PRACTICES, PRODUCTS)
VERSION = 1

NAME_FIELDS = {
    "tên chương trình": POLICY, "tên chính sách": POLICY, "tên dịch vụ": SERVICES,
    "tên tập tục": PRACTICES, "tên sản phẩm": PRODUCTS, "tên công nghệ": PRODUCTS,
}
CONTEXT_FIELDS = {
    "địa phương": "Địa phương", "khu vực": "Khu vực", "cộng đồng": "Cộng đồng",
    "đơn vị triển khai": "Đơn vị triển khai", "nhà sản xuất": "Nhà sản xuất",
    "phiên bản": "Phiên bản", "mã mẫu": "Mã mẫu",
}
FACT_FIELDS = ("trạng thái", "giá", "mức trợ cấp")
CONFIRMED_POLICY_STATES = {"đã ban hành", "có hiệu lực", "đang áp dụng", "đang thí điểm",
                           "thí điểm", "đã sửa đổi", "đã bãi bỏ", "đã dừng", "hết hiệu lực"}
POLICY_PROPOSAL = re.compile(
    r"^Đề xuất (thí điểm |mở )?(trung tâm (?:ở cữ|chăm sóc sau sinh) công(?: lập)?) tại ([\w .’-]+)$",
    re.IGNORECASE,
)
LOCAL_SUPPORT = re.compile(
    r"^([A-ZÀ-Ỵ][\w .’-]{1,34}?)(?:: | mở rộng )(hỗ trợ chi phí chăm sóc sau sinh) (?:lên )?"
    r"(tối đa [\d.,]+ (?:triệu |nghìn )?(?:won|đồng|yên|nhân dân tệ|USD))"
    r"(?: từ năm \d{4})?$", re.IGNORECASE,
)
# (?<!\w): "ở" phải là một từ, không phải đuôi của "mở" ("kêu gọi mở trung tâm ở cữ công lập tại Gwangju", 03/12/2026).
NAMED_CENTRE = re.compile(
    r"(?<!\w)(?:tại |ở )trung tâm (?:ở cữ|chăm sóc sau sinh) ([\w .’-]+?) (?:ở|tại) ([\w .’-]+)$",
)
# Lời kêu gọi/đề nghị mở cơ sở công lập là đề xuất chính sách, không phải một cơ sở dịch vụ.
PUBLIC_CENTRE_CALL = re.compile(
    r"(?:kêu gọi|đề nghị|đề xuất|yêu cầu)\s+(?:mở|thành lập|lập|xây dựng|xây)\s+(?:thêm\s+)?"
    r"(trung tâm (?:ở cữ|chăm sóc sau sinh) công(?: lập)?)\s+(?:tại|ở)\s+([\w .’-]+)$",
    re.IGNORECASE,
)
# Tên cơ sở phải là tên riêng: không bắt đầu bằng chữ thường và không phải từ chung.
GENERIC_NAMES = {"công lập", "công", "tư nhân", "tư", "cao cấp", "mới", "này", "đó", "khác", "địa phương"}


def _proper(name):
    return bool(name) and not name[0].islower() and " ".join(name.casefold().split()) not in GENERIC_NAMES


def _sentence_case(text):
    return text[:1].upper() + text[1:]
PRODUCT_NAME = re.compile(r"(?:máy hút sữa|đai hậu sản|dầu gội|ứng dụng|nền tảng) ([A-Z][A-Za-z0-9-]{2,30}|[가-힣]{2,20})\b")
NAMED_QUOTE = re.compile(
    r'(?:chương trình|chính sách|dịch vụ|tập tục|sản phẩm|ứng dụng|công nghệ)\s+[“"「]([^”"」]{2,100})[”"」]',
    re.IGNORECASE,
)


def _hash(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:20]


def _key(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _date(story):
    published = str(story.get("published") or "")[:10]
    return published if re.fullmatch(r"\d{4}-\d{2}-\d{2}", published) else story["week"]


def source_stamps(stories):
    return {
        story["id"]: _hash([story.get(field) for field in
                            ("title", "summary", "specifications", "published", "dimension", "themes", "url")])
        for story in stories
    }


def digest(stamps):
    return _hash([VERSION, stamps])


def _fields(specs):
    fields = {}
    for line in re.split(r"[\n;]", specs):
        label, separator, value = line.partition(":")
        value = value.strip()
        if separator and value:
            fields[_key(label)] = value
    return fields


def _brief(text):
    text = " ".join(str(text or "").split())
    sentence = re.split(r"(?<=[.!?])\s+", text, maxsplit=1)[0]
    return sentence if len(sentence) <= 310 else sentence[:307].rsplit(" ", 1)[0] + "…"


def _candidates(story):
    title = story["title"]
    specs = str(story.get("specifications") or "")
    fields = _fields(specs)
    contexts = [f"{label}: {fields[field]}" for field, label in CONTEXT_FIELDS.items() if field in fields]
    facts = {key: fields[key] for key in FACT_FIELDS if key in fields}
    names = [(section, fields[field], "") for field, section in NAME_FIELDS.items() if field in fields]
    status = facts.get("trạng thái", "")
    section = ""
    themes = set(story.get("themes", ()))
    if story["dimension"] == PRODUCTS:
        section = PRODUCTS
    elif "custom" in themes:
        section = PRACTICES
    elif story["dimension"] == "Dịch vụ mới":
        section = SERVICES
    elif themes.intersection(("policy", "public", "leave")):
        section = POLICY
    elif story["dimension"] == "Nhu cầu khách hàng":
        section = PRACTICES
    if not names:
        if proposal := POLICY_PROPOSAL.fullmatch(title.rstrip(".")):
            names = [(POLICY, _sentence_case(proposal[2]), "")]
            contexts = [f"Địa phương: {proposal[3]}"]
            status = "Đề xuất thí điểm" if proposal[1] and _key(proposal[1]) == "thí điểm" else "Đề xuất"
            facts = {"trạng thái": status}
        elif support := LOCAL_SUPPORT.fullmatch(title.rstrip(".")):
            names = [(POLICY, "Hỗ trợ chi phí chăm sóc sau sinh", "")]
            contexts = [f"Địa phương: {support[1]}"]
            facts = {"mức trợ cấp": support[3]}
        elif call := PUBLIC_CENTRE_CALL.search(title.rstrip(".")):
            names = [(POLICY, _sentence_case(call[1]), "")]
            contexts = [f"Địa phương: {call[2]}"]
            status = "Đề xuất"
            facts = {"trạng thái": status}
        elif (centre := NAMED_CENTRE.search(title.rstrip("."))) and _proper(centre[1]):
            names = [(SERVICES, centre[1], "")]
            contexts = [f"Địa phương: {centre[2]}"]
        elif section and (quoted := NAMED_QUOTE.findall(title)) and len(quoted) == 1:
            names = [(section, quoted[0], "")]
        elif section == PRODUCTS:
            # Report specifications sometimes list multiple products as "Name: description.".
            names = [(PRODUCTS, match[1], _brief(match[2])) for match in re.finditer(
                r"(?:^|(?<=[.!?])\s+)([A-Z][A-Za-z0-9-]{2,30}):\s+(.+?)(?=\s+[A-Z][A-Za-z0-9-]{2,30}:|$)", specs)]
            if not names and (product := PRODUCT_NAME.search(title)):
                names = [(PRODUCTS, product[1], "")]
    summary = story.get("summary")
    text = _brief(summary if summary and summary != "[Chưa có thông tin]" else specs) or title
    for group, name, excerpt in names or [(section, "", "")]:
        context = " · ".join(contexts)
        yield dict(id=_hash([story["id"], group, name, context, facts, excerpt or text]),
                   section=group, name=name, context=context,
                   text=excerpt or text, status=status, facts=facts, sources=[story["id"]], last_seen=_date(story))


def _new_item(candidate):
    identity = [candidate[key] for key in ("sources", "section", "name", "context")]
    return {**candidate, "id": _hash(identity), "changed_at": candidate["last_seen"], "history": []}


def _attach_source(item, candidate, by_id):
    urls = {by_id[i].get("url") for i in item["sources"] if i in by_id and by_id[i].get("url")}
    new_sources = [i for i in candidate["sources"] if i not in item["sources"]
                   and (not by_id[i].get("url") or by_id[i]["url"] not in urls)]
    if new_sources:
        item["sources"] = item["sources"] + new_sources
        item["last_seen"] = max(item["last_seen"] or "", candidate["last_seen"])


def _replace_item(item, candidate):
    prior = {key: item[key] for key in ("text", "sources", "changed_at", "status")}
    item["history"].insert(0, prior)
    supporting_status = item["sources"] if item["status"] and not candidate["status"] else []
    item.update(text=candidate["text"], status=candidate["status"] or item["status"], facts=candidate["facts"],
                sources=list(dict.fromkeys(candidate["sources"] + supporting_status)))
    item["changed_at"] = max(item["changed_at"] or "", candidate["last_seen"])
    item["last_seen"] = max(item["last_seen"] or "", candidate["last_seen"])


def _legacy_items(cached, by_id):
    items = []
    for section in cached.get("sections", ()):
        if section["name"] not in SECTIONS:
            continue
        for point in section["points"]:
            stories = [by_id[i] for i in point["sources"] if i in by_id]
            name = point.get("name") or (stories[0]["title"] if stories else "Chưa rõ tên")
            seen = max((_date(s) for s in stories), default=None)
            items.append(dict(point, section=section["name"], id=_hash([section["name"], point]),
                              name=name, context="", last_seen=seen, changed_at=seen, history=[], facts={}, status=""))
    return items


def _record_candidate(items, pending, candidate, by_id, *, migrating, changes):
    section = candidate["section"]
    name = candidate["name"]
    same_name = [p for p in items if p["section"] == section and _key(p["name"]) == _key(name)]
    source_id = candidate["sources"][0]
    sourced = [p for p in items if p["section"] == section and source_id in p["sources"]]
    if migrating and sourced:
        for item in sourced:
            if item in same_name:
                item.update(context=candidate["context"], facts=candidate["facts"], status=candidate["status"])
        if not name or any(item in same_name for item in sourced):
            return
    if name and section and (
        section not in (POLICY, PRACTICES) or candidate["context"]
    ):
        context = _key(candidate["context"])
        matches = [p for p in same_name if _key(p["context"]) == context and (context or p in sourced)]
        if len(matches) == 1:
            item = matches[0]
            facts = candidate["facts"]
            old_facts = item["facts"]
            if _key(candidate["text"]) == _key(item["text"]) and facts == old_facts:
                _attach_source(item, candidate, by_id)
                return
            confirmed = section != POLICY or _key(candidate["status"]) in CONFIRMED_POLICY_STATES
            changes_existing_fact = any(key in old_facts and _key(value) != _key(old_facts[key])
                                        for key, value in facts.items())
            if (changes_existing_fact and candidate["last_seen"] > (item["changed_at"] or "")
                    and confirmed):
                _replace_item(item, candidate)
                changes.append(item)
                return
        elif not matches and (not same_name or (context and all(p["context"] for p in same_name))):
            item = _new_item(candidate)
            items.append(item)
            changes.append(item)
            return
    pending.append(candidate)


def _review_item(items, pending, review, by_id, changes):
    if not isinstance(review, dict):
        raise ValueError("Yêu cầu xác nhận không hợp lệ.")
    candidate = next((p for p in pending if p["id"] == review.get("id")), None)
    if not candidate:
        raise ValueError("Tin này đã được xử lý. Hãy tải lại hồ sơ.")
    action = review.get("action")
    if action == "dismiss":
        pending.remove(candidate)
        return
    if any(i not in by_id for i in candidate["sources"]):
        raise ValueError("Nguồn của tin này không còn trong báo cáo.")
    status = review.get("status", "")
    if not isinstance(status, str) or len(status) > 120:
        raise ValueError("Trạng thái dài tối đa 120 ký tự.")
    if status := status.strip():
        candidate = dict(candidate, status=status, facts={**candidate["facts"], "trạng thái": status})
    if action == "add":
        name, context, section = review.get("name"), review.get("context", ""), review.get("section")
        if (not isinstance(name, str) or not 0 < len(name.strip()) <= 180
                or not isinstance(context, str) or len(context) > 240 or section not in SECTIONS):
            raise ValueError("Hãy chọn nhóm và điền tên mục hợp lệ.")
        item = _new_item(dict(candidate, name=name.strip(), context=context.strip(), section=section))
        if any(p["id"] == item["id"] for p in items):
            raise ValueError("Mục này đã có từ cùng nguồn. Hãy chọn mục đã có để xử lý tin.")
        items.append(item)
        changes.append(item)
    elif action in ("update", "source"):
        item = next((p for p in items if p["id"] == review.get("target")), None)
        if not item:
            raise ValueError("Hãy chọn một mục đã có trong danh mục.")
        if action == "source" or (_key(item["text"]) == _key(candidate["text"]) and item["facts"] == candidate["facts"]):
            _attach_source(item, candidate, by_id)
        else:
            if candidate["last_seen"] < (item["changed_at"] or ""):
                raise ValueError("Nguồn cũ hơn lần thay đổi gần nhất. Có thể chọn Bổ sung nguồn.")
            if item["section"] == POLICY and _key(candidate["status"]).startswith(("đề xuất", "dự thảo", "dự kiến")):
                raise ValueError("Hãy thêm đề xuất thành mục riêng.")
            _replace_item(item, candidate)
            changes.append(item)
    else:
        raise ValueError("Thao tác xác nhận không hợp lệ.")
    pending[:] = [p for p in pending if p["id"] != candidate["id"]]


def update(cached, by_id, review=None):
    """Scan all reports on migration, then process only new/edited report stories."""
    stamps = source_stamps(by_id.values())
    current_digest = digest(stamps)
    migrating = cached.get("catalog_version") != VERSION
    if not migrating and cached.get("digest") == current_digest and review is None:
        return cached
    items = _legacy_items(cached, by_id) if migrating else deepcopy(
        [p for section in cached["sections"] for p in section["points"]])
    pending = deepcopy(cached.get("pending", []))
    processed = {} if migrating else dict(cached["processed"])
    changed = {i for i, stamp in stamps.items() if processed.get(i) != stamp}
    pending = [p for p in pending if not changed.intersection(p["sources"])]
    changes = []
    for story in sorted((by_id[i] for i in changed), key=lambda s: (_date(s), s["week"], s["id"])):
        for candidate in _candidates(story):
            _record_candidate(items, pending, candidate, by_id, migrating=migrating, changes=changes)
    if review is not None:
        _review_item(items, pending, review, by_id, changes)
    processed.update(stamps)
    highlights = cached.get("highlights") or []
    if changes:
        ordered = sorted({p["id"]: p for p in changes}.values(), key=lambda p: p["changed_at"] or "", reverse=True)
        highlights = [dict(name=p["name"], text=p["text"], sources=p["sources"][:1]) for p in ordered[:2]]
    return dict(catalog_version=VERSION, digest=current_digest, inputs=len(stamps), cost_usd=0,
                processed=processed, highlights=highlights,
                sections=[dict(name=section, points=[p for p in items if p["section"] == section])
                          for section in SECTIONS],
                pending=sorted({p["id"]: p for p in pending}.values(), key=lambda p: p["last_seen"], reverse=True))
