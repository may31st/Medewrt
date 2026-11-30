import json

import pytest

import scope_review_queue as queue
from scope_routing import is_scope_flag


def test_scope_label_with_reason():
    assert is_scope_flag("Phạm vi chưa chắc: chỉ thấy từ khóa")
    assert is_scope_flag("Cần rà phạm vi")
    assert not is_scope_flag("Phạm vi chưa chắc chắn")
    assert not is_scope_flag("Nghi quảng cáo trá hình (trừ điểm)")


def test_batch_review_is_week_specific_and_validates_whole_batch(tmp_path, monkeypatch):
    monkeypatch.setattr(queue.data, "ROOT", tmp_path)
    week = "2026-11-23"
    folder = queue._folder(week)
    folder.mkdir(parents=True)
    (folder / "candidates.json").write_text('{"a": {}, "b": {}}', encoding="utf-8")
    assert queue.save(week, ["a", "b"], "exclude") == {"saved": 2}
    assert queue.save(week, ["b"], "keep") == {"saved": 1}
    with pytest.raises(ValueError):
        queue.save(week, ["a", "unknown"], "keep")
    with pytest.raises(ValueError):
        queue.save("../2026-11-23", ["a"], "keep")
    assert json.loads((folder / "decisions.json").read_text(encoding="utf-8")) == {"a": "exclude", "b": "keep"}
