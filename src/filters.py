"""Shared filters for report stories and Kite's local search."""
import unicodedata


def fold(text):
    text = unicodedata.normalize("NFKD", str(text or "")).casefold().replace("đ", "d")
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def is_flagged(story):
    return any(note.startswith(("Nghi quảng cáo trá hình", "Nội dung kiêng cữ dân gian"))
               for note in story.get("check", []) or [])


def matches(story, filters):
    """OR within each field, AND across fields, with existing Report search semantics."""
    list_fields = {"scopes": "scopes", "source_groups": "groups", "themes": "themes", "platforms": "platforms"}
    for key, field in list_fields.items():
        values = story.get(field) or []
        if key == "scopes" and story.get("scope_kind"):
            values = [*values, story["scope_kind"]]
        if filters.get(key) and not set(filters[key]).intersection(values):
            return False
    scalar_fields = {"scope_kinds": "scope_kind", "dimensions": "dimension", "countries": "country_code",
                     "country_names": "country", "languages": "language_code"}
    for key, field in scalar_fields.items():
        if filters.get(key) and story.get(field) not in filters[key]:
            return False
    if filters.get("require_check") and not story.get("check"):
        return False
    if filters.get("exclude_flagged") and is_flagged(story):
        return False
    evidence = story.get("evidence") or {}
    if filters.get("min_level") and (evidence.get("usefulness") or 0) < filters["min_level"]:
        return False
    if filters.get("keywords"):
        searchable = fold(" ".join(str(x or "") for x in (
            story.get("title"), story.get("summary"), evidence.get("original_title"))))
        if not any(fold(word) in searchable for word in filters["keywords"]):
            return False
    if filters.get("text_query"):
        searchable = " ".join(str(story.get(k) or "") for k in ("title", "summary", "url"))
        if filters["text_query"].lower() not in searchable.lower():
            return False
    return True

