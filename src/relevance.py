"""Cheap multilingual relevance hint for BC53 (postpartum / confinement), computed at export.

This is a first screen, not a decision: nothing is dropped. `high` means a postpartum-specific term appears
(postpartum, 月子, 산후, ở cữ, Wochenbett ...); `medium` means only an adjacent maternal/newborn term appears
(breastfeeding, newborn, pregnancy ...); `low` means neither. Jev and the reader labels decide later; the hint
lets the health report measure each route's yield and lets a screening step skip obvious noise.

Only the title and the first 3000 characters of the evidence are read, so a long article that mentions
breastfeeding once near the end does not count as on-topic. Placeholder titles of social rows
("TikTok public video") carry no signal; the evidence text does.
"""
import re

VERSION = "lexicon_v5"
LEAD = 400     # title + lead: where a postpartum term makes the item "high"
WINDOW = 3000  # a postpartum term only further down makes it "medium"

# Latin-script stems start at a word boundary; CJK, Thai and Hebrew/Arabic terms match anywhere.
_STRONG = [
    r"\bpost-?partum", r"\bpost-?natal", r"\bpuerper", r"\bconfinement (centre|center|nann(y|ies)|food|meal|period|month|lad(y|ies)|care|practice|diet)",
    r"\bafter (giving )?birth\b", r"\bafter (child)?delivery\b", r"\bfourth trimester\b", r"\blochia\b", r"\bpostnatal depression",
    "月子", "产后", "產後", "産後", "産褥", "산후", "산모", "ở cữ", r"\bsau sinh\b", r"\bhậu sản\b", "หลังคลอด", "อยู่ไฟ",
    r"\bberpantang", r"\bpusat pantang", r"\bselepas bersalin", r"\blepas bersalin", r"\bnifas\b", r"\bpasca ?melahirkan",
    r"\bpasca ?persalinan", r"\bsetelah melahirkan", r"\bbagong panganak", r"\bpagkatapos manganak",
    r"\bsau sanh\b", r"\bsanh xong", r"\bconfinement (agenc(y|ies)|services?)", r"\btira[- ]?leite", r"\bbomba de leite",
    # v3 (owner's review 18/11/2026): pelvic-floor rehab centres (产康), Malay postpartum psychosis, Portuguese
    # "resguardo" confinement and breaking it ("quebrar o resguardo").
    "产康", "產康", r"\bmeroyan", r"\bresguardo (p[óo]s|do parto|de 40)", r"\bquebr\w* (o )?resguardo", r"\bphá cữ",
    r"\bpos-?parto", r"\bpost-?parto", r"\bpós-?parto", r"\bpuerpério", r"\bcuarentena posparto", r"\bsuites de couches",
    r"\bwochenbett", r"\bnach der geburt\b", r"\bpostpartal", r"\bkraam(zorg|tijd|hotel|week)", r"\bna de bevalling",
    r"\befter förlossning", r"\beftervård", r"\blapsivuode", r"\bsynnytyksen jälkeen", r"\bdopo il parto",
    r"\bbabinj", r"\bnakon poroda", r"\bpoporod", r"\bšestinedělí", r"\bpo porodu", r"\bpołóg", r"\bpo porodzie",
    # v4 (19/11/2026): Danish, Norwegian, Lithuanian, Latvian and spaced Italian terms for the new global queries.
    r"\befter fødsel", r"\better fødsel", r"\bbarselsophold", r"\bbarseltid", r"\bbarselomsorg",
    r"\bpo gimdymo", r"\bpogimdymin", r"pēc dzemdībām", r"pēcdzemdību", r"\bpost parto",
    r"послеродов", r"после родов", "לאחר לידה", "אחרי לידה", "יולדות", "النفاس", "بعد الولادة", r"\blohusa", r"\bdoğum sonrası",
    # v5 (01/12/2026, weeks 16-29/11): confinement nannies (月嫂), simplified 产褥 (only Japanese 産褥 was listed),
    # lactation services (催乳/通乳), Korean 조리원 without 산후, Dutch maternity carers. On those two weeks 39 records
    # with these terms were not "high"; Jev put scope >= 0.5 on 22 of the 27 it scored.
    "月嫂", "产褥", "催乳", "通乳", "조리원", r"\bkraam(verzorg|hulp)",
]
_ADJACENT = [
    r"\bbreast-?feed", r"\blactat", r"\bbreast ?pump", r"\bbreast ?milk", r"\bnew-?born", r"\bneonat", r"\bmaternal\b",
    r"\bmaternity\b", r"\bmidwi", r"\bdoula", r"\bpregnan", r"\bchildbirth", r"\binfant feeding",
    "母乳", "吸奶器", "吸乳器", "新生儿", "新生兒", "新生児", "孕", "妊娠", "出産", "授乳", "搾乳", "모유", "유축기", "신생아", "출산", "임신",
    r"\bcho con bú", r"\bsữa mẹ", r"\bsơ sinh", r"\bmang thai", r"\bmáy hút sữa", "ให้นมลูก", "นมแม่", "ตั้งครรภ์",
    r"\bmenyusui", r"\bASI\b", r"\bsusu ibu", r"\bbersalin", r"\bmelahirkan", r"\bmenyusu",
    r"\blactancia", r"\brecién nacido", r"\bembarazo", r"\bamamenta", r"\baleitamento", r"\brecém-nascido", r"\bgravidez",
    r"\ballaitement", r"\btire-lait", r"\bnouveau-né", r"\bgrossesse", r"\baccouchement", r"\bsage-femme",
    r"\bstillen\b", r"\bmilchpumpe", r"\bneugeboren", r"\bschwanger", r"\bhebamme", r"\bborstvoeding", r"\bzwanger", r"\bbevalling",
    r"\bamning", r"\bbröstpump", r"\bförlossning", r"\bbarsel", r"\ballattamento", r"\btiralatte", r"\bneonato", r"\bgravidanza",
    r"\bdojenj", r"\btrudnoć", r"\bporod", r"кормлени[ея] грудью", r"грудн\w* вскармливани", r"молокоотсос", r"новорожд", r"беременн",
    "הנקה", "הריון", "לידה", "תינוק", "رضاعة", "산전", "아기", "육아", "赤ちゃん", "育児", "宝宝", "婴儿", "嬰兒",
    "盆底", "骨盆修复", r"\bpelvic floor", r"\bsàn chậu", r"\bresguardo\b",
    r"\bbaby\b", r"\bbabies\b", r"\bbayi\b", r"\bbebé", r"\bbébé", r"\bmẹ bầu", r"\bem bé", r"\bmẹ bỉm", "ทารก", "الحمل", r"\bemzirme", r"\bgebelik",
]
STRONG = re.compile("|".join(_STRONG), re.I)
ADJACENT = re.compile("|".join(t for t in _ADJACENT if t != r"\bASI\b"), re.I)
ASI = re.compile(r"\bASI\b")  # Indonesian "air susu ibu"; case-sensitive so "asi" in other words does not count


def assess(record):
    """v2 (18/11/2026, checked on 133 labelled rows): a postpartum term counts as "high" only in the title or the
    first 400 characters; deeper in the text it gives "medium". Southern Vietnamese "sau sanh", "confinement
    agency" and Portuguese "tira-leite" were missed by v1."""
    title = record.get("title") or ""
    body = record.get("evidence_excerpt") or ""
    lead, rest = title + "\n" + body[:LEAD], body[LEAD:WINDOW]
    strong_lead = sorted({m.group(0).casefold() for m in STRONG.finditer(lead)})
    if strong_lead:
        return dict(relevance_hint="high", relevance_terms=strong_lead[:5], relevance_basis=VERSION)
    strong_rest = sorted({m.group(0).casefold() for m in STRONG.finditer(rest)})
    adjacent = sorted({m.group(0).casefold() for m in ADJACENT.finditer(lead)} | {m.group(0) for m in ASI.finditer(lead)})
    if strong_rest or adjacent:
        return dict(relevance_hint="medium", relevance_terms=(strong_rest + adjacent)[:5], relevance_basis=VERSION)
    return dict(relevance_hint="low", relevance_terms=[], relevance_basis=VERSION)


LEVELS = {"low": 0, "medium": 1, "high": 2}


def gate(rows, minimum):
    """Rows at or above `minimum` ("medium" or "high"), and how many were dropped."""
    floor = LEVELS[minimum]
    kept = [row for row in rows if LEVELS[assess(row)["relevance_hint"]] >= floor]
    return kept, len(rows) - len(kept)
