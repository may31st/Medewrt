"""Selective scope checks for stories accepted by the v4 screening and usefulness floor."""

import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

import screen
from baseline import CLASSIFY, CLASSIFY_RUBRIC
from luna import ModelError

REVIEW_RUBRIC = CLASSIFY_RUBRIC + """

Xác định nội dung chính trong bằng chứng. Mục chỉ về thú y, phim truyện hư cấu, trò chơi hay
mẫu giao diện website không thuộc phạm vi. Giữ bài có thông tin thực tế về chăm sóc người mẹ
hoặc thị trường ở cữ, kể cả nghiên cứu hỗn hợp, phim tài liệu và gói dịch vụ có phần về mẹ.
Nếu nội dung hiện có chưa phân biệt được phạm vi, dùng review dù có từ khóa hậu sản.
"""
ONLY_HASHTAGS = re.compile(r"(?:\s*#[^\s#]+)+\s*")
SOCIAL_KINDS = {"post", "video"}
FLAG = "Cần rà phạm vi"
UNCERTAIN = "Phạm vi chưa chắc"


def is_scope_flag(note):
    return any(note == label or note.startswith(label + ":") for label in (FLAG, UNCERTAIN))


def first_route(lead, judged, *, owner_rules=True):
    route_of = screen.route_v4 if owner_rules else screen.route
    route, reason = route_of(lead, judged, screen.THRESHOLDS_V4)
    if route == "keep" and reason == "Mức high" and screen.scope_p(judged["answers"]) < screen.HIGH_REVIEW_SCOPE:
        return "luna", "Mức high nhưng Jev chấm phạm vi thấp"
    return route, reason


def review_evidence(lead, members):
    lead_text, _ = screen.evidence_for(lead)
    primary = lead_text if lead_text and not ONLY_HASHTAGS.fullmatch(lead_text) else ""
    for record in members:
        if record != lead:
            text, level = screen.evidence_for(record)
            if level == "excerpt" and text != lead_text and not ONLY_HASHTAGS.fullmatch(text):
                return primary, (record, text)
    return primary, None


def ask_luna(luna, lead, primary, alternate, *, alternate_first=False):
    evidence = [(lead, primary)] if primary else []
    if alternate:
        evidence.append(alternate)
    if alternate_first:
        evidence.reverse()

    decisions = []
    for record, text in evidence:
        try:
            decision = luna.ask("classify", REVIEW_RUBRIC, {"kind": record["kind"], "evidence": text}, CLASSIFY)
        except ModelError:
            decision = {"disposition": "review", "reason": "Luna chưa có câu trả lời"}
        decisions.append(decision)
        if decision.get("disposition") == "keep" and decision.get("scopes"):
            return dict(route="keep", reason=decision["reason"], checked=len(decisions))
    if decisions and all(d.get("disposition") == "reject" and not d.get("scopes") for d in decisions):
        return dict(route="drop", reason=decisions[-1]["reason"], checked=len(decisions))
    return dict(route="pending", reason="Chưa đủ căn cứ xác định phạm vi", checked=len(decisions))


def screen_kept(jev, luna, stories, cache, workers):
    """Add a scope-only veto without replacing the v4 answers used by ranking and labelling."""
    candidates, reviews = [], []
    for story in stories:
        lead = story["lead"]
        guard = screen.scope_guard_reason(lead)
        if not guard and lead["kind"] not in SOCIAL_KINDS:
            continue
        primary, alternate = review_evidence(lead, story["members"])
        review = dict(status="pending", reason="Chưa đủ căn cứ xác định phạm vi", checked=0)
        story["scope_review"] = review
        if guard:
            review["guard"] = guard
            if not alternate:
                story.update(route="drop", route_reason=guard)
                review.update(status="rule_drop", reason=guard)
            else:
                reviews.append((story, primary, alternate))
        elif primary:
            candidates.append((story, primary, alternate))

    questions = {**screen.SCREEN_V4, **screen.SCOPE_EVIDENCE_V4}
    judged = screen.judge_all(jev, [s["lead"] for s, _, _ in candidates], cache=cache,
                              workers=workers, questions=questions)
    for story, primary, alternate in candidates:
        lead = story["lead"]
        result = judged[lead["url"]]
        review = story["scope_review"]
        if result["answers"] is None:
            review.update(status="pending", reason="Jev chưa xác định được phạm vi")
            continue
        score = screen.scope_p(result["answers"])
        route, reason = first_route(lead, result, owner_rules=False)
        review.update(score=score, jev_route=route, reason=reason)
        if route == "keep":
            review["status"] = "jev_keep"
        elif alternate or (result["evidence"] == "excerpt" and
                           (route == "luna" or (route == "drop" and score <= screen.THRESHOLDS_V4["drop"]))):
            reviews.append((story, primary, alternate))

    def classify(entry):
        story, primary, alternate = entry
        return ask_luna(luna, story["lead"], primary, alternate, alternate_first=bool(alternate))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for (story, primary, alternate), decision in zip(reviews, pool.map(classify, reviews)):
            review = story["scope_review"]
            review.update(luna_route=decision["route"], reason=decision["reason"], checked=decision["checked"])
            jev_rejects = review.get("jev_route") == "drop" and review["score"] <= screen.THRESHOLDS_V4["drop"]
            guard_confirmed = review.get("guard") and primary and alternate and decision["checked"] == 2
            if decision["route"] == "drop" and (jev_rejects or guard_confirmed):
                reason = f"{review['guard']} (Luna xác nhận trên hai nguồn)" if guard_confirmed else "Ngoài phạm vi sau khi Jev/Luna đối chiếu"
                story.update(route="drop", route_reason=reason)
                review["status"] = "confirmed_drop"
            elif decision["route"] == "keep" and not review.get("guard"):
                review["status"] = "luna_keep"

    for story in stories:
        if (story.get("scope_review") or {}).get("status") == "pending":
            story["flags"].append(FLAG)
    return len(candidates)


def review_email(luna, stories, workers):
    """Review retained email candidates first. An unresolved veto stays in the operator's queue."""
    pending = [story for story in stories if (story.get("scope_review") or {}).get("status") == "pending"]

    def classify(story):
        if story["scope_review"]["checked"]:
            return None
        primary, alternate = review_evidence(story["lead"], story["members"])
        return ask_luna(luna, story["lead"], primary, alternate, alternate_first=bool(alternate))

    queue = []
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for story, decision in zip(pending, pool.map(classify, pending)):
            review = story["scope_review"]
            review["email_priority"] = True
            if decision is not None:
                review.update(luna_route=decision["route"], reason=decision["reason"], checked=decision["checked"])
            if review.get("luna_route") == "keep" and not review.get("guard"):
                review["status"] = "email_luna_keep"
                story["flags"].remove(FLAG)
            else:
                review["status"] = "email_review_needed"
                story["flags"].remove(FLAG)
                story["flags"].insert(0, FLAG)
                queue.append(story["item_id"])
    return queue


def summary(stories, screened, email_queue, elapsed_ms):
    reviews = [story["scope_review"] for story in stories if "scope_review" in story]
    return dict(jev_screened=screened, luna_reviews=sum(r["checked"] for r in reviews),
                statuses=dict(Counter(r["status"] for r in reviews)), email_review=email_queue, elapsed_ms=elapsed_ms)
