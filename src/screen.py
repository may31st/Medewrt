"""One Jev request per record: scope, exclusions, dimension, ranking signals and BRD flags in a single battery.

Why one request (docs.typesafe.ai, primitives + patterns/fan-out): every question in a request is evaluated
in parallel and independently against the same state, and the state is billed once, so asking 18 atomic
questions costs about the same as asking 2 and saves the second call the old plan needed for ranking.
Design rules taken from the TypeSafe docs (see docs/Jev Research 2026-11-18.md):
  * the state holds only the evidence; criteria live in the questions (context rot, literal reading);
  * one condition per Noul; the owner's borderline decisions (rubric v4) are separate exclusion questions;
  * the dimension is four Nouls instead of a Choice with a "none" option (companion Noul pattern);
  * Score levels describe situations, never numbers; a Score is used only when its confidence is settled;
  * dates, counts and arithmetic stay in code.
Answers are cached by (model, state, questions), so thresholds and ranking weights can be swept offline at no cost.
"""
import hashlib
import json
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from baseline import evidence_for
from luna import ModelError

ROOT = Path(__file__).resolve().parents[1]  # repository root (modules live in src/)
CACHE = ROOT / "data" / "jev_cache.jsonl"
BATTERY_VERSION = "screen-v1"  # change when any question below changes; the cache key includes the questions anyway


def noul(instructions, true=None, false=None):
    question = {"type": "noul", "instructions": instructions}
    if true or false:
        question["criteria"] = {"true": true, "false": false}
    return question


def score(instructions, levels):
    return {"type": "score", "instructions": instructions, "criteria": levels}


SCOPE = {
    "scope_confinement": noul(
        "Is `content` about postpartum confinement, the traditional rest period after childbirth?",
        true="Confinement centres or hotels, confinement packages and prices, confinement nannies, confinement "
             "food or practices, or people discussing confinement customs or breaking them (月子, 坐月子, ở cữ, "
             "산후조리, pantang, cuarentena, resguardo).",
        false="Anything else, including general pregnancy, birth or baby topics."),
    "scope_postpartum": noul(
        "Is `content` about the care or health of the mother after she has given birth?",
        true="The mother's recovery, pelvic-floor or abdominal rehabilitation, postpartum mental health, "
             "breastfeeding and breast milk, postpartum complications, postnatal home visits, or services, "
             "products, policies, research or professional practice for mothers after birth.",
        false="Only pregnancy, only labour and birth, IVF, or only the baby, with no part about the mother "
              "after birth."),
}
EXCLUDE = {
    "only_pregnancy": noul("Is `content` only about pregnancy (including medicines or mental health during "
                           "pregnancy), with nothing about the mother after birth?"),
    "only_birth_or_newborn": noul("Is `content` only about labour and delivery, fertility treatment, or the "
                                  "newborn baby, with nothing about the mother's care after birth?"),
    "financial_filing": noul("Is `content` a share-trading notice, a stock-exchange announcement or a periodic "
                             "financial report, with no information about the company's services?"),
    "cosmetic_surgery": noul("Is `content` mainly an advertisement for cosmetic surgery or aesthetic procedures?"),
    "generic_portal": noul("Is `content` a general parenting portal, index or category page covering everything "
                           "from pregnancy to toddlers, where the period after birth is only a small part?"),
    "workplace_rights": noul("Is `content` mainly about maternity leave, workplace rights or employment policy "
                             "for parents?"),
}
DIMENSIONS = {
    "dim_services": noul("Is the main point of `content` a care service, package, care model or facility for "
                         "mothers after birth (new, changed, priced, opened or offered)?"),
    "dim_demand": noul("Is the main point of `content` what mothers or families need, want, do, ask, complain "
                       "about or experience?"),
    "dim_products": noul("Is the main point of `content` a product, device, app or technology for mothers "
                         "after birth?"),
    "dim_market": noul("Is the main point of `content` the market, industry figures, a policy or regulation, "
                       "research findings or professional practice?"),
}
RANK = {
    "usefulness": score(
        "How useful is `content` to the business team of a company that sells confinement and postpartum "
        "care services, for knowing what is changing in the market?",
        ["Of no use for business decisions about postpartum care.",
         "General background or generic advice that the team already knows.",
         "A concrete market signal: a specific customer need, complaint, behaviour or trend.",
         "A concrete market event the team can act on: a new or changed service, product, price, competitor "
         "move or policy."]),
    "specificity": score(
        "How specific is the information in `content`?",
        ["Only names a topic, with no facts.",
         "States a specific event or claim.",
         "Gives names, places, figures, prices or dates.",
         "Reports results or data that can be checked, with figures."]),
    "news_event": noul("Does `content` report something new (a launch, a change, an announcement, new figures or "
                       "a new study), rather than general information or evergreen advice?"),
}
FLAGS = {
    "undisclosed_ad": noul("Is `content` promotion of a product or service presented as an independent opinion, "
                           "review or personal experience, without saying it is sponsored or an advertisement?"),
    "folk_practice": noul("Does `content` recommend traditional or folk confinement taboos or remedies (for example "
                          "not bathing or washing hair, staying indoors, lying by a fire, food taboos) to mothers?"),
    "sales_pitch": noul("Does `content` ask readers to buy, book or contact a seller (prices by private message, "
                        "hotline, discount code, 'inbox me')?"),
}
QUESTIONS = {**SCOPE, **EXCLUDE, **DIMENSIONS, **RANK, **FLAGS}

# ---------- screen-v2 (docs/Jev Usage Review 2026-11-18.md): same battery + 4 re-rank Nouls (J3) + 1 ad Noul (J4) ----------
# The re-rank formula was fixed before any result was seen (18/11/2026): rr = act_now + .5 customer_voice
# + .5 mother_focus - .5 evergreen. It reorders the R2 top 20 (ranking R5).
RERANK = {
    "act_now": noul("Does `content` report a specific event that a company selling confinement or postpartum care "
                    "services could act on now: a competitor's new or changed service, package, price or product, a new "
                    "public programme or regulation for postpartum care, or new market figures?"),
    "customer_voice": noul("Does `content` give a first-hand account or figures about what mothers or families need, "
                           "choose, pay for or complain about in care after birth?"),
    "mother_focus": noul("Is the main subject of `content` the mother's care or recovery after birth, rather than "
                         "pregnancy, delivery, the baby, or deaths and mortality statistics?"),
    "evergreen": noul("Is `content` general advice or background that would read the same in any month?"),
}
# J4: "undisclosed_ad" alone also fired on genuine experiences (about 8 of 17 right, week 09-15/11). The flag now
# needs the author to gain from the sale as well.
AD = {
    "promotes_for_gain": noul("Does the author of `content` appear to gain from selling what it praises: the seller or "
                              "brand itself, an affiliate or shop link, a discount code, a sponsorship or a paid "
                              "partnership?"),
}
QUESTIONS_V2 = {**QUESTIONS, **RERANK, **AD}
BATTERY_V2 = "screen-v2"

# ---------- screen-v3 (official from 19/11/2026, docs/System Upgrade 2026-11-19.md) ----------
# v1 battery + the ad-gain Noul (J4) + a policy Noul for the dimension (việc 56). No re-rank Nouls: R5 lost 6/8 weeks.
POLICY = {
    "policy_action": noul("Is the main point of `content` an action or position of a government, parliament, party or "
                          "public authority: a law, bill, motion, regulation, public budget or funding decision, or a "
                          "minister's statement on public care?"),
}
QUESTIONS_V3 = {**QUESTIONS, **AD, **POLICY}
BATTERY_V3 = "screen-v3"
# J3b (25/11/2026, docs/Ranking Summary 2026-11-25.md section 20): the usefulness question rewritten twice.
USEFULNESS_V3B = score(
        "How useful is `content` to the business team of a company that sells confinement and postpartum care services, "
        "for knowing what is changing in that market?",
        ["Of no use to that business: off-topic, clinical cases or medical treatment, pregnancy-only or newborn-only health "
         "(a maternity or birth package that includes care after birth is not pregnancy-only), "
         "or postpartum care mentioned only in passing or inside a list of unrelated topics.",
         "Background the team cannot act on: research findings; health-system, insurance, maternal-health or reproductive-rights "
         "news that does not change postpartum care services, their prices or their customers; classes, community events, "
         "exercise programmes or general health advice; discounts or advertisements for products already on the market; minor "
         "local administrative changes such as parking, permits or staff travel; company donations or public relations.",
         "A concrete market signal: what mothers or families need, ask, choose, pay, complain about or experience with postpartum "
         "care, confinement centres, postpartum hotels, home-care helpers, nannies, packages or postpartum products; or a "
         "specific trend in the demand, supply or prices of these services.",
         "A concrete market event the team can act on: a postpartum care service, centre, package or product that was newly "
         "launched, opened, expanded, closed or re-priced, including a brand bringing its product or programme to a new market; "
         "a competitor or investor move such as a partnership, acquisition or funding; or a policy, subsidy, regulation, "
         "inspection or public-centre plan about postpartum care services that has been decided, or formally proposed or "
         "put under review by a government body or elected official."])

# screen-v4 (official from 25/11/2026, docs/Jev Review 2026-11-24.md section 8 and 2026-11-25.md): drops 5 Nouls that
# nothing used (sales_pitch) or that only fired by mistake or repeat the scope question (4 exclusions); routing: route_v4.
DROPPED_V4 = ("sales_pitch", "only_pregnancy", "only_birth_or_newborn", "generic_portal", "financial_filing")
QUESTIONS_V4 = {name: q for name, q in QUESTIONS_V3.items() if name not in DROPPED_V4}
# Chosen on labelled data (19/11/2026):
AD_GAIN = 0.2            # 28 ad labels: flags 12/12 real ads with 4 wrong; undisclosed_ad alone had 16 wrong
POLICY_TO_MARKET = 0.8   # 28 "new service" stories: fixes 7/11 policy news labelled as a service, moves 0/17 right ones
HIGH_REVIEW_SCOPE = 0.5  # 312 audited keeps: "high" with Jev scope < 0.5 held 13 off-topic and 1 on-topic -> Luna decides

# J1: summary check by Jev. State: {"evidence", "other_sources", "summary"}.
VERIFY = {
    "unsupported": noul("Does `summary` state any fact, name, place, figure, approval or result that neither "
                        "`evidence` nor `other_sources` contains?"),
    "contradicts": noul("Does `summary` say something that `evidence` or `other_sources` contradicts: an opposite "
                        "direction, a different place, person, value or subject, or a negation?"),
    "overclaim": noul("Does `summary` present a study topic, an opinion, a hope or an advertising claim from "
                      "`evidence` as a proven result or a certainty?"),
}
# J2: story merge. State: {"item_a", "item_b"}.
SAME_EVENT = {
    "same_event": noul("Do `item_a` and `item_b` report the same specific event (the same announcement, launch, "
                       "study, decision, programme or incident), not just the same topic?"),
}
# v2 (01/12/2026, docs/benchmarks/2026-12-01-same-event-v2.md): stage 3 also merges one article, column or post
# republished by several outlets (a syndicated Korean column scored 0.16 under v1: a column has no "event"), and is
# told that a shared format, series or advertiser is not enough (v1 merged drama episodes and podcast episodes).
SAME_EVENT_V2 = {
    "same_event": noul(
        "Do `item_a` and `item_b` report the same specific event (the same announcement, launch, study, decision, "
        "programme or incident), or are they the same article, column or post republished by different outlets "
        "(substantially the same text by the same author)? Answer no when they only share a topic, a format, a "
        "template, a series or an advertiser."),
}

# v3 (01/12/2026, owner's definition in data/golden/v1/GUIDELINE.md): parts of a series, attachments of one document
# and different posts of one brand are different events. Used only after bench.py shows it is not worse.
SAME_EVENT_V3 = {
    "same_event": noul(
        "Do `item_a` and `item_b` report the same specific event (the same announcement, launch, study, decision, "
        "programme or incident), or are they the same article, column or post republished by different outlets "
        "(substantially the same text by the same author)? Answer no when they only share a topic, a format, a "
        "template or an advertiser. Also answer no for different episodes or parts of one series or drama (EP.1 and "
        "EP.4, part 1 and part 4), for different files of one document (a notice and its annex or form, a guideline "
        "and its revised copy), and for different posts or articles about one brand or product."),
}


def rr(a):
    return a["act_now"] + 0.5 * a["customer_voice"] + 0.5 * a["mother_focus"] - 0.5 * a["evergreen"]


def state_for(record):
    """The evidence and the few attributes a question needs; no rubric, no source labels (literal reading)."""
    text, level = evidence_for(record)
    if not text:
        return None, level
    return {"kind": record.get("kind"), "content": text}, level


def key_for(model, state, questions):
    blob = json.dumps([model, state, questions], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(blob.encode()).hexdigest()


class Cache:
    """Answers by key, appended to `path`; Cache(None) keeps them in memory only."""

    def __init__(self, path=CACHE):
        self.path = Path(path) if path is not None else None
        self.rows = {}
        self.lock = threading.Lock()
        if self.path and self.path.exists():
            for line in self.path.read_text(encoding="utf-8").split("\n"):
                if line.strip():
                    row = json.loads(line)
                    self.rows[row["key"]] = row["answers"]

    def get(self, key):
        return self.rows.get(key)

    def put(self, key, answers):
        with self.lock:
            self.rows[key] = answers
            if self.path is None:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as out:
                out.write(json.dumps(dict(key=key, answers=answers), ensure_ascii=False) + "\n")


def parse(answers, questions=QUESTIONS):
    """{question: float} for Nouls; {question: {"score", "confidence", "p"}} for Scores. Rejects malformed answers."""
    out = {}
    for name, question in questions.items():
        answer = answers.get(name)
        if not isinstance(answer, dict) or answer.get("type") != question["type"]:
            raise ModelError(f"Jev trả sai loại cho {name}")
        if question["type"] == "noul":
            value = answer.get("noul")
            if type(value) not in (int, float) or not 0 <= value <= 1:
                raise ModelError(f"Noul không hợp lệ: {name}")
            out[name] = float(value)
        else:
            top = len(question["criteria"]) - 1
            value, confidence = answer.get("score"), answer.get("confidence")
            if type(value) not in (int, float) or not 0 <= value <= top or type(confidence) not in (int, float):
                raise ModelError(f"Score không hợp lệ: {name}")
            try:
                probabilities = {int(k): float(v) for k, v in (answer.get("probabilities") or {}).items()}
            except (AttributeError, TypeError, ValueError):
                raise ModelError(f"Phân phối Score không hợp lệ: {name}") from None
            if any(not 0 <= k <= top or not 0 <= v <= 1 for k, v in probabilities.items()):
                raise ModelError(f"Phân phối Score không hợp lệ: {name}")
            out[name] = dict(score=float(value), norm=float(value) / top, confidence=float(confidence),
                             p=probabilities)
    return out


def ask(jev, stage, state, questions, cache):
    """Parsed answers for one state, through the answer cache. Raises ModelError."""
    key = key_for(jev.model, state, questions)
    raw = cache.get(key)
    if raw is None:
        raw = jev.call(stage, state, questions)
        parsed = parse(raw, questions)
        cache.put(key, raw)
        return parsed
    return parse(raw, questions)


def judge_all(jev, records, *, cache=None, workers=8, questions=QUESTIONS):
    """{url: {"evidence": level, "answers": parsed | None, "error": str | None}}. One request per record."""
    cache = cache if cache is not None else Cache()

    def one(record):
        state, level = state_for(record)
        if state is None:
            return record["url"], dict(evidence=level, answers=None, error=None)
        try:
            return record["url"], dict(evidence=level, answers=ask(jev, "screen", state, questions, cache), error=None)
        except ModelError as exc:
            return record["url"], dict(evidence=level, answers=None, error=str(exc))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        return dict(pool.map(one, records))


# Starting thresholds from the docs (Noul 0.7 yes / 0.3 no), stricter where an action is riskier
# (patterns/probability-routing): dropping a "high" record or keeping a "low" one needs a clear answer.
THRESHOLDS = dict(keep=0.7, drop=0.3, exclude=0.7, high_drop_scope=0.15, high_exclude=0.85,
                  low_keep=0.85, low_exclude=0.5, medium_exclude=0.5)


def scope_p(a):
    return max(a["scope_confinement"], a["scope_postpartum"])


def exclusion_p(a):
    return max((a[name] for name in EXCLUDE if name in a), default=0.0)  # screen-v4 keeps only the owner's two rules


def route(record, judged, t=THRESHOLDS):
    """("keep" | "drop" | "luna" | "no_evidence", reason). Tier = rules' relevance_hint; comments under a high post
    are treated as medium (parent_relevance_hint)."""
    a = judged["answers"]
    tier = record.get("relevance_hint")
    if tier == "low" and record.get("parent_relevance_hint") == "high":
        tier = "medium"
    if a is None:
        if judged["evidence"] == "none":
            if record.get("model_input_allowed") is False:
                return "no_evidence", "Chưa được phép gửi nội dung cho mô hình"
            return "no_evidence", "Bài mạng xã hội chỉ có tiêu đề, không có nội dung để chấm"
        return ("keep" if tier == "high" else "luna"), "Jev lỗi: " + (judged["error"] or "")
    scope, exclude = scope_p(a), exclusion_p(a)
    if tier == "high":
        if exclude >= t["high_exclude"]:
            return "drop", "Jev: thuộc trường hợp loại trừ"
        if scope <= t["high_drop_scope"]:
            return "drop", "Jev: chắc chắn ngoài phạm vi"
        return "keep", "Mức high"
    if tier == "low":
        if scope >= t["low_keep"] and exclude < t["low_exclude"]:
            return "keep", "Jev giữ mục low"
        return "drop", "Mức low"
    if scope >= t["keep"] and exclude < t["medium_exclude"]:
        return "keep", "Jev giữ"
    if scope <= t["drop"] or exclude >= t["exclude"]:
        return "drop", "Jev loại"
    return "luna", "Jev chưa chắc"


# ---------- screen-v4 routing: the owner's two rules drop at one threshold for every tier ----------
OWNER_RULES = ("workplace_rights", "cosmetic_surgery")
OWNER_RULE_AT = 0.85
# 26/11/2026 (golden flags/rules): between these, an owner's rule drops a kept story only when J3b also finds it of
# little use. On the 3 dev-0 weeks this drops the 3 rule cases that reached the file (US pregnant-worker protections,
# a return-to-work study, an aesthetic clinic ad) and keeps the Taitung candidate's confinement subsidy (J3b 2.3).
OWNER_RULE_SOFT, OWNER_RULE_SOFT_J3B = 0.7, 1.5
THRESHOLDS_V4 = dict(THRESHOLDS, exclude=2.0, high_exclude=2.0, low_exclude=2.0, medium_exclude=2.0)  # 2.0: never
BATTERY_V4 = "screen-v4"


# screen-v4 in two requests (25/11/2026, docs/Jev Review 2026-11-25.md): the first, for every story, holds only what
# routing reads (2 scope Nouls, the owner's 2 rules); the second, for kept stories only, holds what is used for a kept
# story (dimension, policy, flags, ranking, J3b). On week 16/11 this sends about 27% fewer characters to Jev.
ROUTING_V4 = ("scope_confinement", "scope_postpartum", *OWNER_RULES)
SCREEN_V4 = {name: QUESTIONS_V4[name] for name in ROUTING_V4}
SCOPE_EVIDENCE_V4 = {
    "scope_confinement": noul(
        "Does the supplied `content` give concrete information about real human postpartum confinement? "
        "Judge only the supplied evidence, in any language. A keyword or hashtag alone is insufficient.",
        true="Actual confinement customs or lived experiences, centres, nannies, packages, prices, products, policies, "
             "or reported needs. A routine service announcement, documentary or news report qualifies if it gives "
             "concrete information about real confinement practices or services.",
        false="Fictional characters or scripted scenes, games, website design templates, or mentions that only decorate "
              "an unrelated topic. General pregnancy, birth or baby care alone."),
    "scope_postpartum": noul(
        "Does the supplied `content` give concrete information about care, health or recovery for human mothers "
        "after childbirth, or a real product, service, policy or study directly addressing those needs? "
        "Judge only the supplied evidence, in any language. Generic childbirth, motherhood or postpartum words are insufficient.",
        true="Maternal recovery, complications, mental health, breastfeeding or breast milk, home visits, and actual "
             "goods, services, policies or research addressing those needs. Mixed mother-and-baby items or maternity "
             "packages qualify when the evidence includes a substantive maternal postpartum component.",
        false="Veterinary care or animal-only studies, infant-only bathing or newborn procedures, pregnancy or delivery "
              "alone, fictional depictions, games, or design templates with incidental keywords. An animal mentioned in "
              "human maternal care, such as an assistance animal, does not disqualify that care."),
}
# 26/11/2026 (golden flags: 0.69 precision): the ad question did not tell disclosed sponsorship, affiliate links or the
# seller's own channel from a disguised review, and missed content-farm buying guides. Replaced, not added.
UNDISCLOSED_AD_V4 = noul(
    "Is `content` a disguised advertisement: it pushes specific products, brands or a paid service while presenting "
    "itself as an independent review, comparison, buying guide or personal experience, without disclosing the commercial link?",
    true="A review, 'tested' comparison or buying guide that recommends named brands or products with prices or purchase "
         "links and no disclosure; a personal-experience post that praises a product or service and sends readers to buy, "
         "book or message without saying it is sponsored; content-farm guides that rank brands.",
    false="Content that discloses sponsorship, an advertisement, a gifted product, or affiliate or commission links; content "
          "published by the seller, clinic, brand or service itself on its own site, blog, account or channel; news reports; "
          "public programmes; personal posts that do not push a product; general advice that names no product.")
DETAIL_V4 = {**{name: q for name, q in QUESTIONS_V4.items() if name not in ROUTING_V4}, "usefulness_v3b": USEFULNESS_V3B,
             "undisclosed_ad": UNDISCLOSED_AD_V4}
DETAIL_STAGE = "detail"
# Kept story dropped when both usefulness questions expect less than this. 0.5 (option B, 24/11) -> 1.2 (owner, 01/12/2026):
# on the 973 kept stories of 16-22/11, 0.5 dropped nothing more; 1.2 keeps 697 with 170 of the 173 the human audit found
# useful (1.5: 517 and 166). Measured on a dev week; re-check on the test weeks.
FLOOR_USEFULNESS = 1.7  # owner 01/12/2026 (was 1.2): 16/11 audit keeps 155/173 useful, file 697 -> 390 rows
SCOPE_GUARD_ENABLED = False  # Candidate measured through configs/v4-scope-guard.json before rollout.
_ANIMAL_SUBJECT = re.compile(
    r"\b(?:in|of|among)\s+(?:(?:chinese|holstein|dairy|beef|laboratory|lactating|postpartum)\s+){0,3}"
    r"(?:cows?|cattle|heifers?|sows?|piglets?|ewes?|goats?|mares?|rats?|mice|dogs?|cats?|rabbits?)\b", re.I)
_HUMAN_SUBJECT = re.compile(r"\b(?:humans?|women|mothers?|patients?|people|infants?|participants?)\b", re.I)
_FICTION_MARKER = re.compile(
    r"\b(?:toàn bộ nội dung (?:được xây dựng )?(?:hoàn toàn )?hư cấu|tình tiết (?:đều )?hư cấu|"
    r"nghe trọn bộ truyện drama gia đình|rạp drama ngôn tình|ma chết đẻ kỳ truyện|ein familiendrama voller wendungen|"
    r"plots? in the above dramas are for cinematic effects only)\b|\bjudul drama\s*[:：]|"
    r"(?:人物與情節純屬虛構|人物与情节纯属虚构|[劇剧][場场][^\n]{0,40}[劇剧]情[簡简]介\s*[:：]|"
    r"中文短[劇剧]精[選选]|"
    r"最新爆火短[劇剧](?:\s|🎀)*解[說说]|《[^》]{0,30}爽文》)", re.I)
_FICTION_TAG = re.compile(r"#(小说|小說|短劇全集|短剧全集|短劇|短剧|chinesedrama|숏드라마|爽文)(?!\w)", re.I)
_STORY_TAG = re.compile(r"#(?:故事|已完结|已完結|드라마)(?!\w)", re.I)
_REAL_ACCOUNT = re.compile(
    r"\b(?:trải nghiệm thật|câu chuyện có thật|phim tài liệu|documentary|true story|real experience)\b|"
    r"(?:真實經歷|真实经历|真人真事|紀錄片|纪录片)", re.I)
_RELATED_SECTION = re.compile(r"(?mi)^\s*(?:video tiếp theo|video liên quan|up next|related videos)\s*[:：]")


def scope_guard_reason(record):
    """Rules with explicit evidence only. Ambiguous content uses the existing scope path."""
    kind = record.get("kind")
    title = str(record.get("title") or "")[:500]
    if kind in {"research", "research_reference"}:
        if _ANIMAL_SUBJECT.search(title) and not _HUMAN_SUBJECT.search(title):
            return "Ngoài phạm vi: nghiên cứu trên động vật"
    elif kind in {"post", "video"}:
        content, _ = evidence_for(record)
        main_text = title + "\n" + _RELATED_SECTION.split(content, maxsplit=1)[0]
        tags = {tag.casefold() for tag in _FICTION_TAG.findall(main_text)}
        fiction = _FICTION_MARKER.search(main_text) or len(tags) >= 2 or (tags and _STORY_TAG.search(main_text))
        if fiction and not _REAL_ACCOUNT.search(main_text):
            return "Ngoài phạm vi: nội dung hư cấu"
    return None


# 01/12/2026 (weeks 16-29/11): keyword-"low" comments whose post is not "high" were 564 Jev requests in two weeks for
# 6 kept and none useful (2 of them in the human audit of 16-22/11, both not useful). They are dropped without a request.
STRAY_COMMENT_REASON = "Bình luận mức low dưới bài không thuộc chủ đề (không hỏi Jev)"


def stray_comment(record):
    return (record.get("kind") == "comment" and record.get("relevance_hint") == "low"
            and record.get("parent_relevance_hint") != "high")


# Templated SEO advertorials: "结论前置 … 3个维度/3个硬指标 … 闭眼入/不踩坑 … +FAQ" (Weibo/Sina, 110 in week 23/11).
_CONTENT_FARM = re.compile(r"[+＋]\s*FAQ\s*$")


def content_farm(record):
    return bool(_CONTENT_FARM.search(record.get("title") or ""))


def route_v4(record, judged, t=THRESHOLDS_V4):
    """route(), but exclusion is only the owner's two rules at OWNER_RULE_AT; scope thresholds per tier unchanged."""
    a = judged["answers"]
    if a is not None and max(a[name] for name in OWNER_RULES) >= OWNER_RULE_AT:
        return "drop", "Jev: thuộc trường hợp loại trừ"
    outcome, reason = route(record, judged, t)
    if SCOPE_GUARD_ENABLED and outcome in {"keep", "luna"}:
        excluded = scope_guard_reason(record)
        if excluded:
            return "drop", excluded
    return outcome, reason


def dimension(a, floor=0.5):
    """The dimension with the highest Noul, or None when none reaches the floor (ask Luna)."""
    best = max(DIMENSIONS, key=lambda name: a[name])
    return best.removeprefix("dim_") if a[best] >= floor else None


# 09/12/2026: Jev often scores two dimensions alike; when the top two are within ALT_MARGIN (and both reach the floor)
# the second is shown as a secondary dimension. Golden: label in Jev's top two ~92%, in the top one ~78%.
ALT_MARGIN = 0.1


def dimension_alt(a, floor=0.5, margin=None):
    """The second dimension when it is within `margin` of the first, else None."""
    margin = ALT_MARGIN if margin is None else margin
    first, second = sorted(DIMENSIONS, key=lambda name: a[name], reverse=True)[:2]
    if a[second] >= floor and a[first] - a[second] < margin:
        return second.removeprefix("dim_")
    return None


def flags(a, at=0.7):
    return [name for name in FLAGS if a.get(name, 0) >= at]


def flags_v3(a, at=0.7):
    """undisclosed_ad needs some sign that the author gains from the sale (promotes_for_gain >= AD_GAIN)."""
    return [name for name in flags(a, at) if name != "undisclosed_ad" or a.get("promotes_for_gain", 0) >= AD_GAIN]


AD_AT_V4 = 0.5  # 26/11/2026: UNDISCLOSED_AD_V4 scores non-ads under 0.4 (golden dev-0: 0.81 precision, 0.77 recall at 0.5)


def flags_v4(a, at=0.7):
    """flags_v3 with the replaced ad question read at AD_AT_V4 (still gated by promotes_for_gain >= AD_GAIN)."""
    out = [name for name in flags_v3(a, at) if name != "undisclosed_ad"]
    if a.get("undisclosed_ad", 0) >= AD_AT_V4 and a.get("promotes_for_gain", 0) >= AD_GAIN:
        out.append("undisclosed_ad")
    return out


def dimension_v3(a, floor=0.5):
    """dimension(), but policy news (a law, motion, budget, minister) is market, not a new service."""
    dim = dimension(a, floor)
    if dim == "services" and a.get("policy_action", 0) >= POLICY_TO_MARKET:
        return "market"
    return dim


def flags_v2(a, at=0.7):
    """J4: undisclosed_ad only when the author also gains from the sale."""
    return [name for name in flags(a, at) if name != "undisclosed_ad" or a.get("promotes_for_gain", 0) >= at]
