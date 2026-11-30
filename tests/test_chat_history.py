"""Kite history: save, reopen, delete one, clear all (26/11/2026)."""
import pytest

import chat_history as H
import dashboard_server as S
from test_chatbot import FakeLuna, fake_embed, make_index, route

ANSWER = {"intent": "search", "answer": {"summary": "Có 3 tin.", "points": []}, "state": {"filters": {"countries": ["KR"]}}}


def test_turns_join_one_conversation(tmp_path):
    db = tmp_path / "h.sqlite3"
    cid = H.save_turn(None, "Giá ở cữ Hàn Quốc?", ANSWER, variant="luna", path=db)
    assert H.save_turn(cid, "Còn Đài Loan?", ANSWER, item_title="Tin A", variant="luna", path=db) == cid
    rows = H.list_conversations(db)["conversations"]
    assert [(r["id"], r["title"], r["questions"]) for r in rows] == [(cid, "Giá ở cữ Hàn Quốc?", 2)]
    c = H.get_conversation(cid, db)
    assert [m["role"] for m in c["messages"]] == ["user", "bot", "user", "bot"]
    assert c["messages"][2]["item"] == "Tin A" and c["messages"][1]["data"]["answer"]["summary"] == "Có 3 tin."
    assert c["state"] == ANSWER["state"]


def test_unknown_id_starts_new_conversation(tmp_path):
    db = tmp_path / "h.sqlite3"
    cid = H.save_turn("0" * 32, "Câu hỏi", ANSWER, path=db)
    assert cid != "0" * 32 and len(H.list_conversations(db)["conversations"]) == 1


def test_context_reads_only_recent_completed_turns_and_retains_the_last_filters(tmp_path):
    db = tmp_path / "h.sqlite3"
    cid = H.save_turn(None, "Dịch vụ ở Hàn Quốc", ANSWER, path=db)
    for turn in ("Một", "Hai", "Ba"):
        H.save_turn(cid, turn, {"intent": "unclear", "notice": "Bạn muốn hỏi gì?"}, path=db)
    other = H.save_turn(None, "Tin Nhật Bản", {"intent": "search"}, path=db)
    state, turns = H.routing_context(cid, db)
    assert state == ANSWER["state"]
    assert [turn["question"] for turn in turns] == ["Một", "Hai", "Ba"]
    assert H.routing_context(other, db) == (None, [{"question": "Tin Nhật Bản", "intent": "search"}])
    assert H.routing_context("0" * 32, db) == (None, [])


def test_delete_and_clear(tmp_path):
    db = tmp_path / "h.sqlite3"
    a = H.save_turn(None, "A", ANSWER, path=db)
    b = H.save_turn(None, "B", ANSWER, path=db)
    assert [c["id"] for c in H.delete_conversation(a, db)["conversations"]] == [b]
    with pytest.raises(FileNotFoundError):
        H.get_conversation(a, db)
    with pytest.raises(FileNotFoundError):
        H.delete_conversation(a, db)
    assert H.clear(db)["conversations"] == []


@pytest.mark.parametrize("bad", ["../x", "ABC", 5, None, "g" * 32])
def test_ids_are_checked(bad):
    with pytest.raises(ValueError):
        H.check_id(bad)


@pytest.mark.parametrize("body", [{}, {"clear": "yes"}, {"clear": True, "delete": "a" * 32}, {"delete": "x"}])
def test_server_rejects_odd_delete_requests(body):
    with pytest.raises(ValueError):
        S.chat_history_change(body)


@pytest.mark.parametrize("variant", ["jev", "luna"])
def test_followup_uses_saved_question_and_clarification(tmp_path, monkeypatch, variant):
    index = str(tmp_path / "index.sqlite3")
    make_index(index)
    monkeypatch.setattr(H, "PATH", tmp_path / "history.sqlite3")
    question = "số tin không khớp yêu cầu thì sao"
    clarification = "Bạn muốn hỏi về số tin không khớp yêu cầu tìm kiếm, hay đếm tin theo chủ đề?"
    original = S.chatbot.Chatbot
    seen = []

    def classify(data):
        seen.append(data)
        if data["message"] == question or not data.get("recent_turns"):
            return route(intent="unclear", clarify=clarification)
        assert data["recent_turns"][-1]["question"] == question
        assert data["recent_turns"][-1]["notice"] == clarification
        return route(intent="search_help", resolved_question="Kite xử lý tin không khớp yêu cầu tìm kiếm ra sao?")

    monkeypatch.setattr(S.chatbot, "Chatbot", lambda variant: original(
        variant, luna=FakeLuna(chat_route=classify), embed=fake_embed, index_path=index))
    first = S.chat({"message": question, "variant": variant})
    assert first["intent"] == "unclear"
    second = S.chat({"message": "yêu cầu tìm kiếm", "variant": variant, "conversation": first["conversation"]})
    assert second["intent"] == "search_help"
    assert second["conversation"] == first["conversation"]
    assert "không khớp" in second["notice"]
    assert "stats" not in second
    new = S.chat({"message": "yêu cầu tìm kiếm", "variant": variant})
    assert new["intent"] == "unclear" and not seen[-1].get("recent_turns")
