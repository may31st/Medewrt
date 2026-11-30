"""Phase 1 quality layer, applied to the whole export at once (it needs all records, not one at a time).

  1. language       detected from text (language.py); collector or query language only as a fallback
  2. comments       a comment carries its parent post's relevance in `parent_relevance_hint` (not applied to
                    `relevance_hint`: the labelled sample showed it adds more noise than it recovers)
  3. story clusters same DOI / canonical URL / near-identical title -> one story with its independent origins
"""
import language
import story

LEVELS = {"low": 0, "medium": 1, "high": 2}


def finalize(records):
    for record in records:
        market = record.get("market_country") or record.get("source_country")
        record.update(language.assess(record, market))
    parents = {r.get("native_id"): r for r in records if r.get("kind") == "post" and r.get("native_id")}
    for record in records:
        if record.get("kind") != "comment":
            continue
        parent = parents.get(record.get("parent_native_id"))
        if not parent:
            continue
        # Recorded, not applied: in the 18/11/2026 labelled sample only 2 of 11 comments raised this way were on topic
        # (most were "❤❤❤" or replies about the video's drama), so raising them lowered "medium" precision.
        # Screening can still use it, e.g. send low comments under a high post to Jev instead of dropping them.
        record["parent_relevance_hint"] = parent.get("relevance_hint")
    clusters = story.cluster(records)
    for record in records:
        record.update(clusters[record["url"]])
    return records
