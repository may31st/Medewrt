"""Operator decisions for a scope review, stored separately from published reports."""

import json
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock

import dashboard_data as data
from baseline import evidence_for

_lock = Lock()


def _folder(week):
    if not isinstance(week, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", week):
        raise ValueError("Kỳ báo cáo không hợp lệ.")
    return data.ROOT / "data" / "scope-review" / week


def _read_optional(path):
    try:
        return data.read_json(path)
    except FileNotFoundError:
        return {}


def view(week):
    folder = _folder(week)
    seed = _read_optional(folder / "candidates.json")
    if not seed:
        return {"items": []}
    decisions = _read_optional(folder / "decisions.json")
    report_folder, _ = data.week_folder(week)
    evidence = data.snapshot_records(data.read_json(report_folder / "manifest.json"))
    items = []
    for story in data.bundle(week)["stories"]:
        sid = story["id"]
        if sid not in seed:
            continue
        record = evidence.get(sid)
        excerpt = evidence_for(record)[0] if record else ""
        url = story["url"]
        items.append(dict(id=sid, rank=story["rank"], title=story["title"], excerpt=excerpt,
                          url=url if url.startswith(("https://", "http://")) else "",
                          **seed[sid], decision=decisions.get(sid)))
    return {"items": items}


def save(week, ids, decision):
    folder = _folder(week)
    if decision not in ("keep", "exclude", "pending") or not isinstance(ids, list) or not 1 <= len(ids) <= 100:
        raise ValueError("Hãy chọn tin và một quyết định hợp lệ.")
    seed = _read_optional(folder / "candidates.json")
    if not all(isinstance(sid, str) and sid in seed for sid in ids):
        raise ValueError("Có tin ngoài danh sách rà soát của kỳ này.")
    with _lock:
        path = folder / "decisions.json"
        decisions = _read_optional(path)
        decisions.update(dict.fromkeys(ids, decision))
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as stream:
            staged = Path(stream.name)
            json.dump(decisions, stream, ensure_ascii=False)
        try:
            staged.replace(path)
        finally:
            staged.unlink(missing_ok=True)
    return {"saved": len(set(ids))}
