"""Kite history: save, reopen, delete one, clear all (26/11/2026)."""
import pytest

import chat_history as H
import dashboard_server as S
from test_chatbot import FakeLuna, fake_embed, make_index, route

ANSWER = {"intent": "search", "answer": {"summary": "Có 3 tin.", "points": []}, "state": {"filters": {"countries": ["KR"]}}}
ADMIN = {"role": "admin"}
STAFF_A = {"role": "staff", "email": "staff-a@example.test"}
STAFF_B = {"role": "staff", "email": "staff-b@example.test"}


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
        S.chat_history_change(body, ADMIN)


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
    first = S.chat({"message": question, "variant": variant}, ADMIN)
    assert first["intent"] == "unclear"
    second = S.chat({"message": "yêu cầu tìm kiếm", "variant": variant, "conversation": first["conversation"]}, ADMIN)
    assert second["intent"] == "search_help"
    assert second["conversation"] == first["conversation"]
    assert "không khớp" in second["notice"]
    assert "stats" not in second
    new = S.chat({"message": "yêu cầu tìm kiếm", "variant": variant}, ADMIN)
    assert new["intent"] == "unclear" and not seen[-1].get("recent_turns")


def test_kite_history_and_export_access_are_isolated_by_account(tmp_path, monkeypatch):
    monkeypatch.setattr(H, "PATH", tmp_path / "history.sqlite3")
    exported = "MediReport-tong-hop-20260101-120100-123abc.xlsx"
    admin = H.save_turn(None, "Lịch sử quản trị viên", dict(ANSWER, export={"file": exported}))
    path_a = H.account_path(STAFF_A)
    path_b = H.account_path(STAFF_B)
    assert H.account_path(ADMIN) == H.PATH
    assert H.account_path(dict(STAFF_A, email="STAFF-A@example.test")) == path_a
    assert path_a != path_b and STAFF_A["email"] not in str(path_a)
    assert H.list_conversations(path_a)["conversations"] == []

    staff = H.save_turn(None, "Lịch sử nhân viên A", ANSWER, path=path_a)
    assert [r["id"] for r in H.list_conversations(path_a)["conversations"]] == [staff]
    assert H.list_conversations(path_b)["conversations"] == []
    assert H.owns_export(exported, H.PATH) and not H.owns_export(exported, path_a)
    with pytest.raises(FileNotFoundError):
        H.get_conversation(admin, path_a)
    with pytest.raises(FileNotFoundError):
        S.chat_history_change({"delete": admin}, STAFF_A)
    with pytest.raises(FileNotFoundError):
        S.chat({"message": "Câu hỏi tiếp", "conversation": admin}, STAFF_A)
    with pytest.raises(FileNotFoundError):
        S.chat({"message": "Câu hỏi tiếp", "conversation": staff}, STAFF_B)
    assert S.chat_history_change({"clear": True}, STAFF_A) == {"conversations": []}
    assert [r["id"] for r in H.list_conversations()["conversations"]] == [admin]



def test_http_kite_access_uses_the_signed_in_account(tmp_path, monkeypatch):
    from contextlib import closing
    from http.client import HTTPConnection
    from threading import Thread
    import json

    monkeypatch.setattr(H, "PATH", tmp_path / "history.sqlite3")
    staff_path = H.account_path(STAFF_A)
    filename = "MediReport-tong-hop-20260101-120000-123abc.xlsx"
    monkeypatch.setattr(S.chatbot, "EXPORTS", tmp_path)
    monkeypatch.setattr(S.chatbot, "export_download_name", lambda name, _payload: name)
    payload = b"test workbook"
    (tmp_path / filename).write_bytes(payload)
    admin = H.save_turn(None, "Admin", dict(ANSWER, export={"file": filename}))
    staff = H.save_turn(None, "Nhân viên A", ANSWER, path=staff_path)
    users = {"admin": ADMIN, "alice": STAFF_A, "bob": STAFF_B}
    monkeypatch.setattr(S.auth, "SESSIONS", tmp_path / "sessions.sqlite3")
    monkeypatch.setattr(S.auth, "recipient_settings", lambda: [
        {"email": staff["email"], "enabled": True} for staff in (STAFF_A, STAFF_B)
    ])
    sessions = {name: S.auth.create_session(user) for name, user in users.items()}

    with S.ThreadingHTTPServer(("127.0.0.1", 0), S.Dashboard) as server:
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()

        def request(identity, path, body=None):
            headers = {"Cookie": f"{S.auth.COOKIE}={sessions.get(identity, '')}"}
            if body is not None:
                headers.update({"Origin": f"http://127.0.0.1:{server.server_port}", "Content-Type": "application/json"})
            with closing(HTTPConnection("127.0.0.1", server.server_port, timeout=10)) as client:
                client.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), headers)
                response = client.getresponse()
                return response.status, response.read()

        try:
            assert request("nobody", "/api/chat-history")[0] == 401
            status, body = request("alice", "/api/chat-history")
            assert status == 200
            assert [r["id"] for r in json.loads(body)["conversations"]] == [staff]
            assert request("alice", f"/api/chat-history?id={admin}")[0] == 404
            assert request("bob", f"/api/chat-history?id={staff}")[0] == 404
            assert request("alice", "/api/chat", {"message": "tiếp tục", "conversation": admin})[0] == 404
            assert request("alice", "/api/chat-history", {"delete": admin})[0] == 404
            assert request("alice", f"/chat-download?file={filename}")[0] == 404
            assert request("admin", f"/chat-download?file={filename}") == (200, payload)
            assert request("alice", "/api/chat-history", {"clear": True})[0] == 200
            assert request("admin", f"/api/chat-history?id={admin}")[0] == 200
        finally:
            server.shutdown()
            worker.join()


@pytest.mark.parametrize("sent", [None, "luna", "jev", "khác"])
def test_chat_api_serves_only_the_jev_version(tmp_path, monkeypatch, sent):
    """09/12/2026 (owner): Kite serves only the Jev version; a variant sent by the page is ignored."""
    index = str(tmp_path / "index.sqlite3")
    make_index(index)
    monkeypatch.setattr(H, "PATH", tmp_path / "history.sqlite3")
    original, used = S.chatbot.Chatbot, []

    def build(variant):
        used.append(variant)
        return original(variant, luna=FakeLuna(chat_route=lambda data: route(intent="unclear", clarify="Bạn hỏi gì?")),
                        embed=fake_embed, index_path=index)
    monkeypatch.setattr(S.chatbot, "Chatbot", build)
    body = {"message": "câu hỏi"} | ({"variant": sent} if sent else {})
    S.chat(body, ADMIN)
    assert used == ["jev"]
