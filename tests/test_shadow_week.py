"""shadow_week (giai đoạn F): phép so hai thư mục kết quả bỏ qua đúng các trường đổi theo giờ chạy."""
import json

from openpyxl import Workbook

import shadow_week


def _write(folder, manifest, cell, body="Top 5"):
    folder.mkdir(parents=True)
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (folder / "decisions.json").write_text('[{"id": "a"}]', encoding="utf-8")
    book = Workbook()
    book.active.append(["Tiêu đề", cell])
    book.save(folder / "BC53.xlsx")
    (folder / "BC53.eml").write_text(f"Subject: BC53\nDate: {manifest['built_at']}\n\n{body}\n", encoding="utf-8")


def test_compare_ignores_run_time_fields(tmp_path):
    _write(tmp_path / "a", dict(week="w", in_file=3, built_at="t1", cost_usd={"jev": 1}, calls={"jev": 2}), "x")
    _write(tmp_path / "b", dict(week="w", in_file=3, built_at="t2", cost_usd={"jev": 9}, calls={"jev": 7}), "x")
    assert shadow_week.compare_dirs(tmp_path / "a", tmp_path / "b") == {
        "BC53.eml": True, "BC53.xlsx": True, "decisions.json": True, "manifest.json": True}


def test_compare_reports_what_differs(tmp_path):
    _write(tmp_path / "a", dict(week="w", in_file=3, built_at="t"), "x", body="Top 5")
    _write(tmp_path / "b", dict(week="w", in_file=4, built_at="t"), "y", body="Top 4")
    (tmp_path / "b" / "merges.json").write_text("[]", encoding="utf-8")
    assert shadow_week.compare_dirs(tmp_path / "a", tmp_path / "b") == {
        "BC53.eml": False, "BC53.xlsx": ["Sheet"], "decisions.json": True, "manifest.json": ["in_file"],
        "merges.json": "chỉ có ở PostgreSQL"}
