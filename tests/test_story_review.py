import hashlib
import json
from contextlib import closing
from http.client import HTTPConnection
from threading import Thread

import pytest

import dashboard_data as data
import dashboard_server as server
import story_review as review


WEEK = "2026-11-23"
ADMIN = {"role": "admin", "name": "Admin QA"}
FLAGS = ["Cần đối chiếu số liệu", "Chưa rõ quốc gia"]


@pytest.fixture
def reports(tmp_path, monkeypatch):
    published = tmp_path / "reports" / "weekly" / WEEK
    analysis = tmp_path / "reports" / "weekly-analysis" / WEEK
    for folder in (published, analysis):
        folder.mkdir(parents=True)
        (folder / "manifest.json").write_text("{}", encoding="utf8")
        (folder / "decisions.json").write_text("[]", encoding="utf8")
        (folder / "BC53.xlsx").write_bytes(b"test")

    def story(identifier, rank, flags):
        return {"id": identifier, "rank": rank, "title": f"Tin {identifier}", "summary": "Tóm tắt",
                "country": "Việt Nam", "url": "https://example.com/story", "check": flags}

    stories = [story("one", 1, FLAGS + FLAGS[:1]), story("two", 7, ["Thiếu tóm tắt"]), story("plain", 8, [])]
    meta = {"folder": analysis.relative_to(tmp_path).as_posix(), "analysis": True, "kind": "official"}
    monkeypatch.setattr(data, "ROOT", tmp_path)
    monkeypatch.setattr(data, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(data, "bundle", lambda week, *, analysis: {"stories": stories, "meta": meta})
    monkeypatch.setattr(data, "snapshot_records", lambda manifest: {"one": {"kind": "article", "title": "Gốc",
        "model_input_allowed": True, "evidence_excerpt": "Trích đoạn nguồn."}})
    return published, analysis


def change(detail, flag=0, **updates):
    row = detail["flags"][flag]
    return {"week": WEEK, "story_id": detail["id"], "version": detail["version"], "flag_id": row["id"],
            "revision": row["revision"], "action": "keep", **updates}


def test_review_shows_attributed_quotes_and_country_hints(reports, monkeypatch):
    lead = "https://example.com/story"
    alternate = "https://other.example.net/story"
    records = {name: {"kind": "article", "title": "Gốc", "url": url, "model_input_allowed": True,
                      "evidence_excerpt": text}
               for name, url, text in (("one", lead, "Gói 10 ngày."), ("second", alternate, "Gói 12 ngày."),
                                       ("unsafe", "javascript:alert(1)", "Nội dung khác"))}
    monkeypatch.setattr(data, "snapshot_records", lambda _manifest: records)
    (reports[1] / "decisions.json").write_text(json.dumps([{
        "item_id": "one", "member_ids": ["one", "second", "unsafe"],
        "country_hints": [{"code": "FR", "basis": "domain"}],
        "draft_evidence": {"url": alternate, "quote": "Gói 12 ngày"},
        "flags": [f"Nguồn mâu thuẫn: Gói 10 ngày ({lead}) | Gói 12 ngày ({alternate})"],
    }]), encoding="utf8")
    detail = review.detail(WEEK, "one")
    assert detail["country_hints"] == [{"country": "Pháp", "basis": "theo tên miền"}]
    assert detail["draft_source"] == {"url": alternate, "quote": "Gói 12 ngày"}
    assert detail["source_conflict"] == [{"url": lead, "quote": "Gói 10 ngày"},
                                        {"url": alternate, "quote": "Gói 12 ngày"}]


def test_review_shows_the_quotes_the_check_refused(reports):
    (reports[1] / "decisions.json").write_text(json.dumps([{
        "item_id": "one", "member_ids": ["one"],
        "quote_rejects": [{"step": "draft", "quote": "Câu viết lại", "evidence_id": None, "empty": False, "loose_match": True},
                          {"step": "repair", "quote": "", "evidence_id": "S99", "empty": True, "loose_match": False,
                           "id_known": False}, "rác"],
    }]), encoding="utf8")
    rejects = review.detail(WEEK, "one")["quote_rejects"]
    assert [(r["step"], r["quote"], r["loose_match"], r["id_known"]) for r in rejects] == [
        ("draft", "Câu viết lại", True, None), ("repair", "", False, False)]


def test_review_tracks_individual_flags_and_preserves_report_files(reports):
    paths = [p for folder in reports for p in folder.iterdir()]
    originals = {p: hashlib.sha256(p.read_bytes()).digest() for p in paths}
    queue = review.view({"week": WEEK})
    assert queue["counts"] == {"pending": 2, "done": 0, "all": 2}
    assert [(row["id"],row["remaining"]) for row in queue["rows"]] == [("one", 2), ("two", 1)]
    assert [row["id"] for row in review.view({"week": WEEK, "group": "verification"})["rows"]] == ["one"]

    detail = review.detail(WEEK, "one")
    assert detail["excerpt"] == "Gốc\nTrích đoạn nguồn."
    assert [f["reason"] for f in detail["flags"]] == FLAGS
    review.save(change(detail), ADMIN)
    assert review.view({"week": WEEK})["rows"][0]["remaining"] == 1
    with pytest.raises(review.Conflict):
        review.save(change(detail), ADMIN)
    with pytest.raises(ValueError):
        review.save(change(detail, flag=1, action="edit"), ADMIN)
    review.save(change(detail, flag=1, action="edit", correction="Đề xuất nội dung mới"), ADMIN)
    assert [r["id"] for r in review.view({"week": WEEK, "status": "done"})["rows"]] == ["one"]
    stored = review.detail(WEEK, "one")
    assert stored["flags"][1]["history"][0]["correction"] == "Đề xuất nội dung mới"
    assert stored["flags"][1]["history"][0]["actor"] == "Admin QA"
    review.save(change(stored, action="pending", note="Đối chiếu thêm"), ADMIN)
    reloaded = review.detail(WEEK, "one")
    assert [h["action"] for h in reloaded["flags"][0]["history"]] == ["pending", "keep"]
    assert {p: hashlib.sha256(p.read_bytes()).digest() for p in paths} == originals


def test_exclusion_can_be_proposed_without_a_note(reports):
    info = review.detail(WEEK, "one")
    result = review.save(change(info, flag=1, action="exclude"), ADMIN)
    assert result["action"] == "exclude" and result["note"] == ""
    assert review.detail(WEEK, "one")["flags"][1]["history"] == [result]
    done = review.view({"week": WEEK, "group": "source", "status": "done"})
    assert [row["id"] for row in done["rows"]] == ["one"]


def test_changed_report_reopens_review_and_rejects_old_form(reports):
    detail = review.detail(WEEK, "one")
    review.save(change(detail), ADMIN)
    (reports[1] / "manifest.json").write_text('{"built_at":"new"}', encoding="utf8")
    assert review.detail(WEEK, "one")["flags"][0]["revision"] == 0
    with pytest.raises(review.Conflict):
        review.save(change(detail, flag=1), ADMIN)
    with pytest.raises(FileNotFoundError):
        review.detail(WEEK, "plain")


@pytest.mark.parametrize(("reason", "kind", "label"), [
    ("Chưa xác định quốc gia", "country", "Quốc gia đã xác minh"),
    ("Phạm vi chưa chắc: chưa rõ hoạt động", "select", "Phạm vi đã xác minh"),
    ("Nghi quảng cáo trá hình (trừ điểm)", "select", "Đánh giá quảng bá"),
    ("Cần đối chiếu số liệu", "text", "Thông tin đã đối chiếu"),
    ("Tóm tắt chưa được xác minh: nguồn không có chi tiết đó", "text", "Tóm tắt đề xuất"),
    ("Chưa có ngày đăng", "text", "Ngày đăng đã xác minh"),
    ("Chỉ có tiêu đề", "text", "Nội dung hoặc nguồn bổ sung"),
    ("Cùng sự kiện với tin xếp trên (hạ hạng)", "text", "Tin hoặc kỳ cần đối chiếu"),
    ("Lý do mới", "text", "Kết quả kiểm tra"),
])
def test_review_suggests_an_answer_field_for_each_flag(reason, kind, label):
    field = review._answer_field(review._flags({"check": [reason]})[0])
    assert (field["kind"], field["label"]) == (kind, label)


def test_country_answer_is_available_and_persists(reports):
    detail = review.detail(WEEK, "one")
    assert "Monaco" in detail["country_choices"]
    assert detail["flags"][1]["answer_field"]["kind"] == "country"
    review.save(change(detail, flag=1, action="edit", correction="Monaco"), ADMIN)
    history = review.detail(WEEK, "one")["flags"][1]["history"]
    assert history[0]["correction"] == "Monaco"


def test_apply_country_saves_history_and_updates_only_reviewed_report(reports):
    _, folder = reports
    detail = review.detail(WEEK, "one")
    payload = change(detail, flag=1, action="apply", correction="Monaco")
    review.save(payload, ADMIN)
    source = data.bundle(WEEK, analysis=True)
    visible = review.with_corrections(WEEK, folder, source)
    assert visible["stories"][0]["country"] == "Monaco"
    assert visible["stories"][0]["country_code"] == "MC"
    assert visible["stories"][0]["check"] == [FLAGS[0], FLAGS[0]]
    assert source["stories"][0]["country"] == "Việt Nam"
    assert review.detail(WEEK, "one")["flags"][1]["history"][0]["action"] == "apply"
    with pytest.raises(review.Conflict):
        review.save(payload, ADMIN)
    (folder / "manifest.json").write_text('{"built_at":"next"}', encoding="utf8")
    assert review.with_corrections(WEEK, folder, source) is source


def test_apply_rejects_invalid_country_and_unstructured_flag(reports):
    detail = review.detail(WEEK, "one")
    with pytest.raises(ValueError, match="quốc gia"):
        review.save(change(detail, flag=1, action="apply", correction="Địa danh nhập sai"), ADMIN)
    with pytest.raises(ValueError, match="trực tiếp"):
        review.save(change(detail, action="apply", correction="Số liệu đã sửa"), ADMIN)
    assert all(flag["revision"] == 0 for flag in review.detail(WEEK, "one")["flags"])


def test_confirmed_country_reaches_kite_schedules_and_downloads(reports, monkeypatch, tmp_path):
    from collections import Counter
    from datetime import date
    from email import policy
    from email.parser import BytesParser
    from io import BytesIO

    from openpyxl import load_workbook

    import chatbot
    import report_email
    import subscriptions
    import weekly_report

    _, folder = reports
    stories = data.bundle(WEEK, analysis=True)["stories"]
    rows = [subscriptions.report_row(story) for story in stories]
    counts = {"countries": Counter(row["country"] for row in rows)}
    manifest = {"official_ranking": "SJF", "cost_usd": {"jev": 0, "luna": 0}, "overview": counts}
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf8")
    weekly_report.write_files(folder, date.fromisoformat(WEEK), rows, counts, manifest)
    originals = {name: (folder / name).read_bytes() for name in ("BC53.xlsx", "BC53.eml")}
    monkeypatch.setattr(data, "weeks", lambda: [{"monday": WEEK}])
    monkeypatch.setattr(chatbot, "CHAT_DIR", tmp_path)
    index = tmp_path / "qa-index.sqlite3"
    chatbot.build_index(path=index, embed=lambda texts: [[1.0] for _ in texts], log=lambda *_: None)

    review.save(change(review.detail(WEEK, "one"), flag=1, action="apply", correction="Monaco"), ADMIN)
    matched = subscriptions.matching_rows(subscriptions.report_rows(WEEK), {"countries": ["MC"]})
    assert [story["id"] for story in matched] == ["one"]
    updated = chatbot.build_index(path=index, embed=lambda texts: pytest.fail("country-only edit re-embedded text"),
                                  log=lambda *_: None)
    assert updated["changed"] and updated["embedded"] == 0
    with closing(chatbot._connect(index)) as db:
        indexed = chatbot.load_story(db, "one")
    assert indexed["country_code"] == "MC"
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from time import sleep

    render_workbook = weekly_report.workbook_bytes
    render_calls = []

    def tracked_render(*args):
        render_calls.append(1)
        sleep(0.15)
        return render_workbook(*args)

    monkeypatch.setattr(weekly_report, "workbook_bytes", tracked_render)
    gate = Barrier(2)

    def download(name):
        gate.wait(timeout=5)
        return data.reviewed_download(WEEK, name, analysis=True)

    original_email = report_email.preview(folder)
    old_count = next(line for line in original_email["body"].splitlines() if line.startswith("Kỳ này có "))
    body = original_email["body"].replace("Hệ thống MediReport xin gửi", "Theo đề nghị của Khối Kinh doanh, MediReport xin gửi")
    body = body.replace(old_count, old_count + " Ghi chú của người biên tập.") + "\nDòng ghi chú cuối thư."
    report_email.save(folder, "Tiêu đề đã sửa", body, original_email["revision"])
    with ThreadPoolExecutor(max_workers=2) as pool:
        spreadsheet, email_bytes = pool.map(download, ("BC53.xlsx", "BC53.eml"))
    assert len(render_calls) == 1
    with BytesIO(spreadsheet) as stream, closing(load_workbook(stream, read_only=True)) as book:
        values = list(book["Danh sách tin"].values)
        header = values[0]
        assert next(row for row in values[1:] if row[header.index("Mã tin")] == "one")[header.index("Quốc gia")] == "Monaco"
        assert any(row[0] == "Monaco" and row[1] == 1 for row in book["Tổng hợp kỳ"].values)
    email = BytesParser(policy=policy.default).parsebytes(email_bytes)
    assert str(email["Subject"]) == "Tiêu đề đã sửa"
    for kind in ("plain", "html"):
        content = email.get_body((kind,)).get_content()
        assert "Monaco" in content
        assert "Theo đề nghị của Khối Kinh doanh" in content
        assert "3 tin từ 2 quốc gia" in content
        assert "Ghi chú của người biên tập." in content
        assert "Dòng ghi chú cuối thư." in content
    assert next(email.iter_attachments()).get_payload(decode=True) == spreadsheet
    changed_text = "Tóm tắt đã đối chiếu với nguồn."
    review.save(change(review.detail(WEEK, "two"), action="apply", correction=changed_text), ADMIN)
    embedded = []

    def embed_changed(texts):
        embedded.extend(texts)
        return [[1.0] for _ in texts]

    assert chatbot.build_index(path=index, embed=embed_changed, log=lambda *_: None)["embedded"] == 1
    assert len(embedded) == 1 and changed_text in embedded[0]
    assert {name: (folder / name).read_bytes() for name in originals} == originals
    (folder / "manifest.json").write_text(json.dumps(dict(manifest, built_at="2026-11-30")), encoding="utf8")
    assert data.reviewed_download(WEEK, "BC53.xlsx", analysis=True) is None
    assert not subscriptions.matching_rows(subscriptions.report_rows(WEEK), {"countries": ["MC"]})


def test_kite_preserves_the_same_story_in_two_weeks(monkeypatch, tmp_path):
    import chatbot

    dates = ("2026-11-16", WEEK)
    for date in dates:
        folder = tmp_path / date
        folder.mkdir()
        (folder / "manifest.json").write_text("{}", encoding="utf8")
        (folder / "decisions.json").write_text("[]", encoding="utf8")
    monkeypatch.setattr(data, "ROOT", tmp_path)
    monkeypatch.setattr(data, "weeks", lambda: [{"monday": week} for week in dates])
    monkeypatch.setattr(data, "analysis_week_folder", lambda week: None)
    monkeypatch.setattr(data, "snapshot_records", lambda manifest: {})
    monkeypatch.setattr(data, "dashboard_bundle", lambda week: {
        "meta": {"folder": week},
        "stories": [{"id": "shared", "rank": 1, "title": "Tin chung", "summary": week}],
    })
    monkeypatch.setattr(chatbot, "CHAT_DIR", tmp_path)
    monkeypatch.setattr(chatbot, "LOG", tmp_path / "qa-chat.jsonl")
    index = tmp_path / "qa-index.sqlite3"
    chatbot.build_index(path=index, embed=lambda texts: [[1.0] for _ in texts], log=lambda *_: None)
    with closing(chatbot._connect(index)) as db:
        assert {story["week"] for story in chatbot.corpus(db)} == set(dates)
        older = chatbot.load_story(db, "shared", dates[0])
        assert older["summary"] == dates[0]
        assert chatbot._ref(1, older)["id"] == "shared"
        assert chatbot.load_story(db, "shared")["summary"] == WEEK
        assert chatbot.load_story(db, "shared", "2026-11-09") is None

    class Router:
        def ask(self, stage, prompt, payload, schema, max_output_tokens):
            assert stage == "chat_route"
            return dict(intent="explain_rank", refusal="none", query="", keywords=[], countries=[], scopes=[],
                        dimensions=[], themes=[], period="all", n_weeks=0, date_from="", date_to="", item_rank=0, clarify="")

    history = [{"intent": "item_question", "item_id": "shared", "item_week": dates[0]}]
    resumed = chatbot.Chatbot("luna", luna=Router(), index_path=index).ask(
        "Vì sao tin đó xếp hạng như vậy?", history=history)
    assert resumed["intent"] == "explain_rank"
    assert (resumed["refs"][0]["id"], resumed["refs"][0]["week"]) == ("shared", dates[0])


@pytest.mark.parametrize(("reason", "value", "field", "expected"), [
    ("Cần rà phạm vi", "Cả hai", "scopes", ["Ở cữ", "Chăm sóc sau sinh"]),
    ("Thiếu tóm tắt", "Tóm tắt vừa xác minh", "summary", "Tóm tắt vừa xác minh"),
    ("Tiêu đề chưa chính xác", "Tiêu đề vừa xác minh", "title", "Tiêu đề vừa xác minh"),
    ("Chưa có ngày đăng", "23/11/2026", "published", "2026-11-23"),
])
def test_apply_supported_fields(reports, reason, value, field, expected):
    _, folder = reports
    source = data.bundle(WEEK, analysis=True)
    source["stories"][0]["check"] = [reason]
    detail = review.detail(WEEK, "one")
    review.save(change(detail, action="apply", correction=value), ADMIN)
    assert review.with_corrections(WEEK, folder, source)["stories"][0][field] == expected


def test_group_uses_the_state_of_flags_in_that_group(reports):
    info = review.detail(WEEK, "one")
    review.save(change(info), ADMIN)
    assert review.view({"week": WEEK})["rows"][0]["remaining"] == 1
    query = {"week": WEEK, "group": "verification"}
    pending = review.view(query)
    assert pending["counts"] == {"pending": 0, "done": 1, "all": 1}
    assert pending["rows"] == []
    done = review.view({**query, "status": "done"})["rows"]
    assert [(row["id"], row["remaining"], row["flag_count"]) for row in done] == [("one", 0, 1)]


def test_scope_review_only_changes_version_for_its_matching_report(reports):
    published, analysis = reports
    (published / "manifest.json").write_text('{"variant":"released"}', encoding="utf8")
    info = review.detail(WEEK, "one")
    review.save(change(info), ADMIN)
    target = data.ROOT / "data" / "scope-review" / WEEK / "reviewed.json"
    target.parent.mkdir(parents=True)

    def write_for(folder):
        digest = hashlib.sha256((folder / "manifest.json").read_bytes()).hexdigest()
        target.write_text(json.dumps({"manifest_sha256": digest, "items": {"one": {"check": FLAGS}}}), encoding="utf8")

    write_for(published)
    same = review.detail(WEEK, "one")
    assert same["version"] == info["version"] and same["flags"][0]["revision"] == 1

    write_for(analysis)
    updated = review.detail(WEEK, "one")
    assert updated["version"] != info["version"] and updated["flags"][0]["revision"] == 0


def test_review_permissions_and_conflict_over_http(reports, monkeypatch):
    def signed_in(self):
        role = self.headers.get("X-Test-Role")
        return ADMIN if role == "admin" else {"role": "staff"} if role == "staff" else None

    monkeypatch.setattr(server.Dashboard, "user", signed_in)
    assert "review" in server.auth.STAFF_BLOCKED_PAGES
    with server.ThreadingHTTPServer(("127.0.0.1", 0), server.Dashboard) as httpd:
        worker = Thread(target=httpd.serve_forever, daemon=True)
        worker.start()

        def request(path, role=None, body=None, origin=True):
            headers = {"X-Test-Role": role} if role else {}
            if body is not None:
                headers["Content-Type"] = "application/json"
                if origin:
                    headers["Origin"] = f"http://127.0.0.1:{httpd.server_port}"
            with closing(HTTPConnection("127.0.0.1", httpd.server_port, timeout=8)) as client:
                client.request("GET" if body is None else "POST", path, None if body is None else json.dumps(body), headers)
                result = client.getresponse()
                return result.status, result.read()

        try:
            queue = f"/api/story-review?week={WEEK}"
            detail = f"/api/story-review/detail?week={WEEK}&id=one"
            assert request(queue)[0] == 401
            assert request(queue, "staff")[0] == request(detail, "staff")[0] == 403
            state = json.loads(request(detail, "admin")[1])
            body = change(state)
            assert request("/api/story-review", "staff", body)[0] == 403
            assert request("/api/story-review", "admin", body, origin=False)[0] == 403
            assert request("/api/story-review", "admin", body)[0] == 200
            assert request("/api/story-review", "admin", body)[0] == 409
        finally:
            httpd.shutdown()
            worker.join()


def _pipeline_flag_texts():
    """Every flag sentence the pipeline writes, read from its source (f-string parts up to the first field)."""
    from pathlib import Path
    import re
    import weekly_report
    src = Path(weekly_report.__file__).read_text(encoding="utf8")
    found = set(re.findall(r'(?:flags"\]|problems)\.append\(f?"([^"{]+)', src))
    found |= {m.strip() for m in re.findall(r'return \[f?"([^"{]+)', src) if "xác minh" in m or "mâu thuẫn" in m}
    found |= {f"{label} chưa được xác minh: x" for label in weekly_report.EDITORIAL_FIELDS.values()}
    found |= {"Phần tóm tắt lẫn chữ nước ngoài giữa từ tiếng Việt: x", "Phần tiêu đề không viết bằng tiếng Việt",
              weekly_report.NUMBER_PROBLEM + ": 14", "Chưa tóm tắt được: lỗi", "Sự kiện đã nêu trong báo cáo kỳ 2026-11-16"}
    import scope_routing
    found.add(scope_routing.FLAG)
    # "Phần {name} …" is covered by the samples above; its bare f-string head says nothing.
    return sorted(t.strip() for t in found if t.strip() not in ("", "Phần") and not t.startswith("Số tin"))


def test_every_pipeline_flag_has_its_group_and_stage():
    # 08/12/2026: the regex groups put citation and number checks under "Nguồn và quốc gia" and SEO/same-event under "Khác".
    texts = _pipeline_flag_texts()
    assert len(texts) >= 20
    unknown = [t for t in texts if review.classify(t)[1] == "other"]
    assert not unknown, unknown
    assert review.classify("Trích dẫn không khớp nguồn") == ("verification", "summary")
    assert review.classify("Bài SEO theo khuôn (trừ điểm)") == ("promotion", "screen")
    assert review.classify("Cùng sự kiện với tin xếp trên (hạ hạng)") == ("duplicate", "rank")
    assert review.classify("Chưa xác định quốc gia") == ("source", "collect")


def test_queue_splits_automatic_unanswerable_and_action_flags(reports, monkeypatch):
    def story(identifier, rank, flags, url="https://example.com/a"):
        return {"id": identifier, "rank": rank, "title": identifier, "summary": "", "country": None, "url": url, "check": flags}
    stories = [story("ad", 3, ["Nghi quảng cáo trá hình (trừ điểm)"]),
               story("reddit", 40, ["Chưa xác định quốc gia"], "https://www.reddit.com/comments/abc"),
               story("site", 90, ["Chưa xác định quốc gia"]),
               story("quote", 12, ["Trích dẫn không khớp nguồn", "Bài SEO theo khuôn (trừ điểm)"])]
    meta = {"folder": reports[1].relative_to(data.ROOT).as_posix(), "analysis": True, "kind": "official"}
    monkeypatch.setattr(data, "bundle", lambda week, *, analysis: {"stories": stories, "meta": meta})
    queue = review.view({"week": WEEK})
    assert queue["kind"] == "action"
    assert [row["id"] for row in queue["rows"]] == ["quote", "site"]  # highest rank first
    assert queue["rows"][0]["flag_count"] == 1 and queue["rows"][0]["stages"] == ["Tóm tắt có kiểm chứng"]
    assert {k["value"]: k["stories"] for k in queue["kinds"]} == {"action": 2, "auto": 2, "unknown": 1}
    assert [row["id"] for row in review.view({"week": WEEK, "kind": "auto"})["rows"]] == ["ad", "quote"]
    assert [row["id"] for row in review.view({"week": WEEK, "kind": "unknown"})["rows"]] == ["reddit"]
    assert len(review.view({"week": WEEK, "kind": "all"})["rows"]) == 4
    with pytest.raises(ValueError):
        review.view({"week": WEEK, "kind": "nope"})
