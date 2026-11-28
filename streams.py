"""Two streams in the weekly snapshot: market (news, social, pages, newsletters, filings, policy) and research.

BC53 is a market-trend report. Research is kept on topic (rubric v4) but it is 34% of the store and 42% of the
"high" records (18/11/2026), mostly Crossref and Europe PMC, so without a cap it would fill most of the report.
The snapshot keeps research at no more than RESEARCH_CAP of its records. Research is ranked so the cap keeps the
best: relevance level, a readable abstract, several independent origins, then the newest. Research above the cap
is written to items-<week>.research-extra.jsonl next to the snapshot; nothing is thrown away.
The cap is a report-owner choice; change it with collect.py export --research-cap.
"""
RESEARCH_CAP = 0.25
RESEARCH_KINDS = {"research", "research_reference"}
LEVELS = {"high": 2, "medium": 1, "low": 0}


def stream(record):
    return "research" if record.get("kind") in RESEARCH_KINDS else "market"


def research_rank(record):
    return (LEVELS.get(record.get("relevance_hint"), 0), bool(record.get("evidence_excerpt")),
            record.get("story_origins") or 1, str(record.get("published_at") or ""))


def cap_research(records, cap):
    """(snapshot records, research above the cap). The cap is a share of the final snapshot."""
    market = [r for r in records if stream(r) == "market"]
    research = sorted((r for r in records if stream(r) == "research"), key=research_rank, reverse=True)
    if cap >= 1 or not research:
        return records, []
    # research / (market + research) <= cap  ->  research <= cap * market / (1 - cap)
    allowed = int(cap * len(market) / (1 - cap)) if cap > 0 else 0
    keep = {id(r) for r in research[:allowed]}
    return [r for r in records if stream(r) == "market" or id(r) in keep], research[allowed:]
