"""Language of a record, detected from its text with Lingua (lingua-language-detector 2.1.1).

Why Lingua: it is built for short text (titles, posts, comments), runs offline, and its published benchmark beats
fastText lid.176, langdetect and CLD3 on single words and word pairs, which is most of our social data.
https://github.com/pemistahl/lingua-py#4-how-good-is-it

Rules
  * Detection is limited to the languages BC53 collects in, which raises accuracy and speed.
  * Text shorter than 12 letters, or a top confidence under 0.5, is not trusted: `language` falls back to a
    language the collector already gave (platform field, page metadata, query language) with that basis.
  * Malay and Indonesian are close; when Lingua returns one of them, the market of the route decides
    (ID -> id, MY/SG/BN -> ms).
  * Chinese is split by script into zh-hans / zh-hant only when the text shows it; otherwise "zh".
"""
import re

from lingua import IsoCode639_1, Language, LanguageDetectorBuilder

VERSION = "lingua_2.1.1"
MIN_LETTERS = 12
MIN_CONFIDENCE = 0.5
_LANGS = [Language.VIETNAMESE, Language.ENGLISH, Language.CHINESE, Language.JAPANESE, Language.KOREAN, Language.THAI,
          Language.MALAY, Language.INDONESIAN, Language.TAGALOG, Language.FRENCH, Language.GERMAN, Language.SPANISH,
          Language.PORTUGUESE, Language.ITALIAN, Language.DUTCH, Language.SWEDISH, Language.DANISH,
          Language.BOKMAL, Language.FINNISH, Language.ICELANDIC, Language.ESTONIAN, Language.LATVIAN,
          Language.LITHUANIAN, Language.POLISH, Language.CZECH, Language.SLOVENE, Language.CROATIAN, Language.RUSSIAN,
          Language.HEBREW, Language.ARABIC, Language.TURKISH, Language.GREEK, Language.HINDI]
_detector = None
_SIMPLIFIED = re.compile("[们这个为说时会对过还发后产妈宝]")
_TRADITIONAL = re.compile("[們這個為說時會對過還發後產媽寶]")


def _get():
    global _detector
    if _detector is None:
        _detector = LanguageDetectorBuilder.from_languages(*_LANGS).build()
    return _detector


def _code(language):
    code = language.iso_code_639_1.name.lower()
    return "no" if code == "nb" else code


def detect(text, market=None):
    """(code, confidence) or (None, None) when the text is too short or the result is uncertain."""
    text = " ".join((text or "").split())[:1000]
    if len(re.findall(r"\w", text)) < MIN_LETTERS:
        return None, None
    values = _get().compute_language_confidence_values(text)
    if not values or values[0].value < MIN_CONFIDENCE:
        return None, None
    code, confidence = _code(values[0].language), round(values[0].value, 2)
    if code in {"ms", "id"} and market:
        code = "id" if market == "ID" else "ms" if market in {"MY", "SG", "BN"} else code
    if code == "zh":
        simplified, traditional = len(_SIMPLIFIED.findall(text)), len(_TRADITIONAL.findall(text))
        if simplified != traditional:
            code = "zh-hans" if simplified > traditional else "zh-hant"
    return code, confidence


def assess(record, market=None):
    """Language fields for an export record; keeps a collector-provided language when detection is unsure."""
    title = record.get("title") or ""
    placeholder = re.fullmatch(r"(TikTok|YouTube|Bluesky|Mastodon|Bilibili|X|Threads) public \w+", title)
    text = f"{'' if placeholder else title}\n{(record.get('evidence_excerpt') or '')[:800]}"
    code, confidence = detect(text, market)
    if code:
        return dict(language=code, language_basis="detected", language_confidence=confidence, language_method=VERSION)
    if record.get("language"):
        return dict(language=record["language"], language_basis=record.get("language_basis") or "collector",
                    language_confidence=None, language_method=None)
    return dict(language=None, language_basis="unknown", language_confidence=None, language_method=None)
