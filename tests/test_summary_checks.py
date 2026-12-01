"""01/12/2026 (khâu 5): number check cases from the hidden summaries of weeks 16-29/11."""
import weekly_report as W


def test_scales_from_more_languages_are_read():
    assert W.unsupported_values("hơn 3,3 triệu ca sinh", "összesen több mint 3,3 millió szülés") == []
    assert W.unsupported_values("trị giá 16 triệu baht", "ประมาณ 7.8-16 ล้านบาทเลย") == []
    assert W.unsupported_values("khoảng 1,5 triệu baht", "ราวๆ 1.5 ล้านบาท") == []


def test_real_errors_are_still_caught():
    # 6억원 is 600 million won; the hidden draft said 6 billion
    assert W.unsupported_values("ngân sách 6 tỷ won", "예산 6억원을 들여") == ["6000000000"]
    assert W.unsupported_values("146 người tham gia", "A prospective study of postpartum people") == ["146"]


def test_reasons_show_readable_numbers():
    assert W.readable_number(6e9) == "6.000.000.000"
    assert W.readable_number(41.1) == "41,1"
    assert W.readable_number(1234.5) == "1.234,5"


def test_jev_overclaim_between_070_and_085_goes_to_luna():
    import screen
    from test_variant_v2 import ScriptedJev

    context = dict(draft=dict(title_vi="t", summary_vi="s", specifications="", feedback=""), evidence="e", others=[])

    def verdict(**values):
        return W.jev_verify(ScriptedJev(values), context, screen.Cache(None))[0]

    assert verdict(unsupported=0.1, contradicts=0.1, overclaim=0.78) == "unsure"
    assert verdict(unsupported=0.1, contradicts=0.1, overclaim=0.9) == "reject"
    assert verdict(unsupported=0.75, contradicts=0.1, overclaim=0.78) == "reject"
    assert verdict(unsupported=0.1, contradicts=0.1, overclaim=0.1) == "accept"


def test_prompts_carry_the_v2_rules():
    assert W.DRAFT_PROMPT_V2B.endswith(W.TITLE_RULE) and "người đăng" in W.TITLE_RULE
    assert "Không trả false chỉ vì bản tóm tắt ngắn hơn nguồn" in W.VERIFY_PROMPT


def test_global_platform_search_market_is_not_a_country():
    import countries
    yt = {"S15-ytdlp-fr-mix": {"mode": "youtube_ytdlp", "market": "FR"}}
    video = dict(url="https://www.youtube.com/watch?v=abcdefghijk", title="My postpartum tips", language="en",
                 evidence_excerpt="Three things that helped me recover.")
    assert countries.attribute(video, yt)["country"] is None
    assert countries.attribute(video, yt)["market_country"] == "FR"  # kept for reference, not as the country
    naver = {"S03-naver-apify-conf": {"mode": "apify_naver", "market": "KR"}}
    assert countries.attribute(dict(url="https://blog.naver.com/a/1", title="산후조리원 후기", language="ko"), naver)["country"] == "KR"


def test_chinese_platform_posts_in_simplified_chinese_are_china():
    import countries
    weibo = dict(url="https://weibo.com/2/detail/comos:abc", title="月子中心怎么选", language="zh-hans")
    out = countries.attribute(weibo, {})
    assert (out["country"], out["country_basis"]) == ("CN", "platform_home")
    assert countries.attribute(dict(weibo, language="zh-hant"), {})["country"] is None


def test_youtube_channel_country_is_a_fallback_after_text_and_before_language(tmp_path):
    calls = []

    def fetch(endpoint, ids):
        calls.append((endpoint, list(ids)))
        if endpoint == "videos":
            return [{"id": i, "snippet": {"channelId": "C" + i}} for i in ids]
        return [{"id": "Cabcdefghijk", "snippet": {"country": "AU"}}, {"id": "Czzzzzzzzzz", "snippet": {}}]

    channels = W.YouTubeChannels(path=tmp_path / "c.json", fetch=fetch, key="k")
    video = dict(url="https://www.youtube.com/watch?v=abcdefghijk", kind="post", language="en")
    plain = dict(url="https://www.youtube.com/watch?v=zzzzzzzzzzz", kind="post", language="ko")
    channels.prime([video, plain, dict(url="https://news.example/a")])
    channels.prime([video])  # cached: no second request
    assert [c[0] for c in calls] == ["videos", "channels"]
    story = lambda lead: dict(lead=lead, members=[lead])
    assert W.story_country(story(video), None, channels) == ("AU", "channel")
    assert W.story_country(story(plain), None, channels) == ("KR", "language")  # channel without a country
    comment = dict(video, url=video["url"] + "&lc=x", kind="comment")
    assert W.story_country(story(comment), None, channels) == (None, "unknown")
    assert W.story_country(dict(story(video), text_country=dict(code="US")), None, channels) == ("US", "text_model")
    assert W.YouTubeChannels(path=tmp_path / "d.json", fetch=fetch, key="").prime([video]) is None  # no key: no call


def test_draft_country_wins_over_a_country_named_in_the_body():
    lead = dict(url="https://sohu.com/a/1", country="TW", country_basis="text_body", language="zh-hans")
    story = dict(lead=lead, members=[lead], text_country=dict(code="CN", evidence="沈阳"))
    assert W.story_country(story, None) == ("CN", "text_model")
    titled = dict(lead, country="KR", country_basis="text_title")
    assert W.story_country(dict(story, lead=titled, members=[titled]), None) == ("KR", "text_title")
    assert W.story_country(dict(lead=lead, members=[lead]), None) == ("TW", "text_body")


def test_more_single_country_languages():
    import countries
    assert countries.language_country("lv") == "LV" and countries.language_country("nl") == "NL"
    assert countries.language_country("de") is None


def test_email_gate_holds_stale_and_repeated_stories():
    import ranking_s

    def story(i, published, title="Trung tâm ở cữ công lập mở cửa, giá dịch vụ 2 tuần"):
        return dict(item_id=i, title=title, summary="", lead=dict(published_at=published, kind="article"))
    by_id = {i: story(i, p) for i, p in [("a", "2026-11-02"), ("b", "2026-11-24"), ("c", "2026-11-25"),
                                         ("d", "2026-11-26"), ("e", "2026-11-27"), ("f", "2026-11-28"), ("g", "2026-11-28")]}
    ranking = list("abcdefg")
    start = __import__("datetime").datetime.fromisoformat("2026-11-23T00:00:00+07:00").timestamp() - 7 * 86400
    out = ranking_s.gate(ranking, by_id, stale_before=start, repeated={"c"})
    assert out[:5] == ["b", "d", "e", "f", "g"] and set(out[5:]) == {"a", "c"}
    assert ranking_s.gate(ranking, by_id)[:5] == list("abcde")  # defaults unchanged


def test_previous_featured_and_repeated_events(tmp_path):
    import json
    from datetime import date

    import screen
    from test_variant_v2 import ScriptedJev

    week = tmp_path / "2026-11-16"
    week.mkdir()
    (week / "manifest.json").write_text(json.dumps(dict(official_ranking="SJF", rankings=dict(SJF=["p1", "p2"]))))
    (week / "decisions.json").write_text(json.dumps([
        dict(item_id="p1", country="KR", draft_shown=dict(title_vi="Nonsan giao Bệnh viện Baekje vận hành trung tâm hậu sản công", summary_vi="s")),
        dict(item_id="p2", country="JP", draft_shown=dict(title_vi="Khách sạn chăm sóc sau sinh ở Fukuoka", summary_vi="s"))]))
    previous = W.previous_featured(date(2026, 11, 23), root=tmp_path)
    assert [p["item_id"] for p in previous] == ["p1", "p2"] and previous[0]["week"] == "2026-11-16"
    now = [dict(item_id="n1", country="KR", title="Nonsan ký hợp đồng để Bệnh viện Baekje vận hành trung tâm hậu sản", summary="x"),
           dict(item_id="n2", country="US", title="Nonsan giao Bệnh viện Baekje vận hành trung tâm hậu sản công", summary="x"),
           dict(item_id="n3", country="KR", title="Seoul tăng hỗ trợ chi phí chăm sóc sau sinh", summary="x")]
    jev = ScriptedJev({"same_event": 0.9})
    found = W.repeated_events(jev, now, previous, screen.Cache(None), workers=1)
    assert set(found) == {"n1"} and found["n1"]["item_id"] == "p1"  # n2: another country; n3: titles too far apart
    assert len(jev.calls) == 1
    assert W.repeated_events(ScriptedJev({"same_event": 0.2}), now, previous, screen.Cache(None), workers=1) == {}


def test_archive_sent_keeps_the_message_and_hashes(tmp_path):
    import json
    (tmp_path / "BC53.eml").write_bytes(b"mail")
    (tmp_path / "BC53.xlsx").write_bytes(b"xlsx")
    W.archive_sent(tmp_path, ["a@gmail.com", "b@gmail.com"])
    files = sorted(p.name for p in (tmp_path / "sent").iterdir())
    assert len(files) == 2 and files[0].endswith(".eml") and files[1].endswith(".json")
    record = json.loads((tmp_path / "sent" / files[1]).read_text(encoding="utf-8"))
    assert record["recipients"] == 2 and set(record["sha256"]) == {"BC53.eml", "BC53.xlsx"}


def test_building_a_sent_week_needs_rebuild_sent(monkeypatch, capsys):
    import pytest
    monkeypatch.setattr(W, "sent_addresses", lambda monday: ["a@gmail.com"])
    monkeypatch.setattr("sys.argv", ["weekly_report.py", "build", "--week", "2026-11-23"])
    with pytest.raises(SystemExit):
        W.main()
    assert "--rebuild-sent" in capsys.readouterr().err


def test_linux_send_refuses_a_week_whose_report_is_missing(tmp_path, monkeypatch):
    from datetime import datetime, timezone

    import pytest
    import weekly_linux
    monkeypatch.setattr(weekly_linux, "ROOT", tmp_path)
    weekly = tmp_path / "data" / "weekly"
    weekly.mkdir(parents=True)
    (weekly / "items-2026-11-30_2026-12-06.jsonl").touch()
    (weekly / "items-2026-11-30_2026-12-06.manifest.json").touch()
    with pytest.raises(RuntimeError, match="chưa dựng xong"):
        weekly_linux.run("send", datetime(2026, 12, 7, 2, 30, tzinfo=timezone.utc))


def test_weekly_cli_folder_reads_previous_emails(monkeypatch):
    """01/12/2026: the CLI passes out_dir=reports/weekly/<week>; the repeat gate must still read previous emails."""
    from pathlib import Path

    def wants(out_dir, history=None):
        weekly_folder = out_dir is None or Path(out_dir).parent.name.startswith("weekly")
        return history is None and weekly_folder

    assert wants(W.OUT / "2026-11-23") and wants(None) and wants(Path("reports/weekly-rebuild-x/2026-11-23"))
    assert not wants(Path("/tmp/test_x0/2026-11-23")) and not wants(W.OUT / "2026-11-23", history=set())
    source = Path(W.__file__).read_text(encoding="utf-8")
    assert 'Path(out_dir).parent.name.startswith("weekly")' in source and "previous_top is None and out_dir is None" not in source
    # build() fills `history` itself, so the gate must read a flag taken before that (01/12/2026, second fix)
    assert "weekly_run = history is None" in source and "previous_top is None and weekly_run and weekly_folder" in source
    assert source.index("weekly_run = history is None") < source.index("history = history_ids(exclude_week=monday)")


def test_gazetteer_places_name_the_country():
    """01/12/2026: cities and provinces name the country; outlet names and Inner Mongolia do not."""
    import countries as C
    assert C.mentions("Threads post from Atyrau") == ["KZ"] and C.label("KZ") == "Kazakhstan"
    assert C.mentions("沈阳产后家庭如何选择合适的月子中心") == ["CN"]
    assert C.mentions("New Mom School in St. Louis") == ["US"]
    assert C.mentions("台中 月子中心") == ["TW"] and C.mentions("Ulaanbaatar clinic") == ["MN"]
    assert C.mentions("内蒙古 月子中心") == [] and C.mentions("대구탕 레시피") == []
    assert C.mentions("A pouch saving mothers in Nigeria - The New York Times") == ["NG"]


def test_soft_number_check_lets_the_verifier_decide():
    """01/12/2026: a number the code cannot find no longer hides the summary at once; the verifier reads the source."""
    import screen
    from test_variant_v2 import ScriptedJev

    class Writer:
        def __init__(self):
            self.stages = []

        def ask(self, stage, prompt, data, schema):
            self.stages.append(stage)
            fields = dict(title_vi="Ở cữ 41 ngày", summary_vi="Bà mẹ nghỉ 41 ngày sau sinh.", specifications="",
                          feedback="", country="", country_evidence="")
            if "source_sentences" in data:
                return dict(fields, evidence_id=data["source_sentences"][0]["id"])
            return dict(fields, evidence_quote="She rested after giving birth.")

    lead = dict(url="https://a.example/x", kind="article", evidence_excerpt="She rested after giving birth.",
                model_input_allowed=True)
    shown = W.write_story(Writer(), dict(lead=lead, members=[lead]), jev=ScriptedJev(), cache=screen.Cache(None))
    assert shown["summary"] == "Bà mẹ nghỉ 41 ngày sau sinh." and shown["problems"] == []
    assert shown["numbers_reviewed"][0].startswith(W.NUMBER_PROBLEM)
    hidden = W.write_story(Writer(), dict(lead=lead, members=[lead]), jev=ScriptedJev({"unsupported": 0.9}),
                           cache=screen.Cache(None))
    assert hidden["summary"] == W.MISSING and hidden["problems"][0].startswith(W.NUMBER_PROBLEM)
    assert W.unsupported_values("thời kỳ 40 ngày", "la cuarentena después del parto") == []
    assert W.unsupported_values("41 ngày", "la cuarentena") == ["41"]


def test_fallback_title_replaces_site_names_and_placeholders():
    lead = dict(title="한방통신사", evidence_excerpt="강동길 의원은 공공산후조리원 설립을 제안했다. 다음 문장.")
    assert W.fallback_title(lead) == "강동길 의원은 공공산후조리원 설립을 제안했다."
    assert W.fallback_title(dict(title="TikTok public post", evidence_excerpt="Ca sinh mổ. Rồi.")) == "Ca sinh mổ."
    good = dict(title="Pyeongtaek sets public postpartum centre fee", evidence_excerpt="x")
    assert W.fallback_title(good) == good["title"]


def test_verifier_rejection_without_claims_is_not_a_rejection():
    class Verifier:
        def __init__(self, answer):
            self.answer = answer

        def ask(self, stage, prompt, data, schema):
            assert "unsupported_claims" in schema["properties"]
            return self.answer
    context = dict(draft=dict(title_vi="t", summary_vi="s", evidence_quote="q", specifications="", feedback=""),
                   evidence="e", others=[])
    assert W.verify_story(Verifier(dict(supported=False, reason="Không có khẳng định sai.", unsupported_claims=[])), context) == []
    bad = W.verify_story(Verifier(dict(supported=False, reason="Sai số tiền.", unsupported_claims=["600 triệu"])), context)
    assert bad and bad[0].startswith("Tóm tắt chưa được xác minh")


def test_names_rule_is_in_the_draft_prompt():
    assert "Daito Kentaku (大東建託)" in W.DRAFT_PROMPT and W.DRAFT_PROMPT.startswith(W.DRAFT_PROMPT_V2B)
