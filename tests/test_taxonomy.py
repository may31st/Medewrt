import json
import sqlite3
from contextlib import closing
from pathlib import Path

import collect
import taxonomy

ROOT = Path(__file__).resolve().parents[1]


def test_names_match_what_reports_and_dashboard_showed_before():
    # Excel, email, Kite and dashboard filters compare these exact strings; renaming one changes published output.
    assert taxonomy.scope_names() == {"confinement": "Ở cữ", "postpartum_care": "Chăm sóc sau sinh"}
    assert taxonomy.dimension_names() == {"services": "Dịch vụ mới", "demand": "Nhu cầu khách hàng",
                                          "products": "Sản phẩm & công nghệ", "market": "Thị trường & chuyên môn",
                                          "other": "Khác (nghiên cứu, trải nghiệm)"}
    assert taxonomy.scope_codes() == ("confinement", "postpartum_care", "unassigned")


def test_modules_read_names_from_taxonomy():
    import chatbot
    import dashboard_data
    import weekly_report
    assert weekly_report.SCOPES_VI == chatbot.SCOPE_VI == dashboard_data.ARTICLE_SCOPES == taxonomy.scope_names()
    assert weekly_report.DIMENSIONS_VI == taxonomy.dimension_names()
    assert dashboard_data.DIMENSIONS == tuple(taxonomy.dimension_names().values())


def test_every_source_scope_is_declared():
    sources = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
    entries = sources["sources"].values() if isinstance(sources, dict) and "sources" in sources else (
        sources.values() if isinstance(sources, dict) else sources)
    used = {entry["scope"] for entry in entries}
    assert used <= set(taxonomy.scope_codes())
    assert set(taxonomy.SCOPE_DIMENSIONS) == set(taxonomy.scope_names())
    assert {d for dims in taxonomy.SCOPE_DIMENSIONS.values() for d in dims} <= set(taxonomy.dimension_names())


def test_connect_creates_and_fills_the_tables(tmp_path):
    with closing(collect.connect(tmp_path / "c.sqlite3")) as db:
        assert db.execute("SELECT id, name, countries, reported FROM scopes ORDER BY position").fetchall() == [
            ("confinement", "Ở cữ", None, 1), ("postpartum_care", "Chăm sóc sau sinh", None, 1),
            ("unassigned", "Chưa gán phạm vi", None, 0)]
        assert [r[0] for r in db.execute("SELECT id FROM dimensions ORDER BY position")] == [
            "services", "demand", "products", "market", "other"]
        assert db.execute("SELECT count(*) FROM scope_dimensions").fetchone()[0] == 10
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []


def test_sync_writes_nothing_when_unchanged(tmp_path):
    path = tmp_path / "c.sqlite3"
    collect.connect(path).close()
    with closing(sqlite3.connect(path)) as db:
        before = db.total_changes
        assert taxonomy.sync(db) is False
        assert db.total_changes == before


def test_sync_applies_renames_and_dropped_links(tmp_path, monkeypatch):
    path = tmp_path / "c.sqlite3"
    collect.connect(path).close()
    monkeypatch.setattr(taxonomy, "SCOPES", (("confinement", "Ở cữ (mới)", True),) + taxonomy.SCOPES[1:])
    monkeypatch.setattr(taxonomy, "SCOPE_DIMENSIONS", {"confinement": ("services",),
                                                       "postpartum_care": taxonomy.SCOPE_DIMENSIONS["postpartum_care"]})
    monkeypatch.setattr(taxonomy, "SCOPE_COUNTRIES", {"confinement": ["VN", "TW"]})
    with closing(sqlite3.connect(path)) as db:
        assert taxonomy.sync(db) is True
        assert db.execute("SELECT name, countries FROM scopes WHERE id='confinement'").fetchone() == (
            "Ở cữ (mới)", '["VN", "TW"]')
        assert [r[0] for r in db.execute("SELECT dimension_id FROM scope_dimensions WHERE scope_id='confinement'")] == [
            "services"]
        assert db.execute("SELECT count(*) FROM scope_dimensions").fetchone()[0] == 6
        assert taxonomy.sync(db) is False
