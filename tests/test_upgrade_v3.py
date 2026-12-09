"""System upgrade v3 (docs/System Upgrade 2026-11-19.md): official variant, routing, flags, dimension, merge on social
posts, stray-script check, country cues, Jev retries."""
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError

import countries
import jev as jev_module
import screen
import weekly_report as W
from test_report_phase import FakeLuna
from test_variant_v2 import ScriptedJev


def answers(**values):
    a = {name: 0.0 for name in screen.QUESTIONS_V3 if screen.QUESTIONS_V3[name]["type"] == "noul"}
    a.update(values)
    return a


class Rules(unittest.TestCase):
    def test_ad_flag_needs_a_little_gain(self):
        self.assertEqual(screen.flags_v3(answers(undisclosed_ad=0.9, promotes_for_gain=0.1)), [])
        self.assertEqual(screen.flags_v3(answers(undisclosed_ad=0.9, promotes_for_gain=0.25)), ["undisclosed_ad"])
        self.assertEqual(screen.flags_v3(answers(undisclosed_ad=0.5, promotes_for_gain=0.9)), [])

    def test_policy_news_is_market_not_a_new_service(self):
        self.assertEqual(screen.dimension_v3(answers(dim_services=0.9, dim_market=0.8, policy_action=0.95)), "market")
        self.assertEqual(screen.dimension_v3(answers(dim_services=0.9, policy_action=0.3)), "services")
        self.assertEqual(screen.dimension_v3(answers(dim_demand=0.9, policy_action=0.95)), "demand")

    def test_official_variant_is_v4(self):
        self.assertEqual(W.OFFICIAL_VARIANT, "v4")
        self.assertTrue({"v1", "v3"} <= set(W.VARIANTS))


class RulesV4(unittest.TestCase):
    """screen-v4 (25/11/2026): 5 Nouls dropped; only the owner's two rules exclude, at 0.85 for every tier."""
    def route(self, tier, **values):
        a = {name: 0.0 for name in screen.QUESTIONS_V4 if screen.QUESTIONS_V4[name]["type"] == "noul"}
        a.update(values)
        return screen.route_v4(dict(relevance_hint=tier), dict(evidence="excerpt", answers=a, error=None))[0]

    def test_battery(self):
        self.assertEqual(len(screen.QUESTIONS_V4), 15)
        self.assertTrue(set(screen.DROPPED_V4).isdisjoint(screen.QUESTIONS_V4))
        self.assertTrue({"workplace_rights", "cosmetic_surgery", "usefulness", "promotes_for_gain", "policy_action"}
                        <= set(screen.QUESTIONS_V4))

    def test_owner_rules_drop_at_one_threshold_for_every_tier(self):
        for tier in ("high", "medium", "low"):
            self.assertEqual(self.route(tier, scope_postpartum=0.95, workplace_rights=0.85), "drop")
            self.assertEqual(self.route(tier, scope_postpartum=0.95, cosmetic_surgery=0.9), "drop")
        # below 0.85 the rule no longer drops a medium story (v3 dropped it from 0.5)
        self.assertEqual(self.route("medium", scope_postpartum=0.95, workplace_rights=0.6), "keep")

    def test_scope_thresholds_per_tier_unchanged(self):
        self.assertEqual(self.route("high", scope_postpartum=0.1), "drop")
        self.assertEqual(self.route("high", scope_postpartum=0.6), "keep")
        self.assertEqual(self.route("medium", scope_postpartum=0.5), "luna")
        self.assertEqual(self.route("medium", scope_postpartum=0.2), "drop")
        self.assertEqual(self.route("low", scope_postpartum=0.8), "drop")
        self.assertEqual(self.route("low", scope_confinement=0.9), "keep")

    def test_scope_guard_checks_subject_and_fiction_before_keep(self):
        record = dict(relevance_hint="high", kind="research",
                      title="Postpartum health and early culling in Chinese Holstein cows")
        judged = dict(evidence="title", answers=dict(scope_confinement=0.02, scope_postpartum=0.71,
                                                     workplace_rights=0, cosmetic_surgery=0), error=None)
        self.assertEqual(screen.route_v4(record, judged), ("keep", "Mức high"))
        with mock.patch.object(screen, "SCOPE_GUARD_ENABLED", True):
            self.assertEqual(screen.route_v4(record, judged), ("drop", "Ngoài phạm vi: nghiên cứu trên động vật"))
            fiction = dict(record, kind="post", title="老公退了我的月子中心 #小说 #故事")
            self.assertEqual(screen.route_v4(fiction, judged), ("drop", "Ngoài phạm vi: nội dung hư cấu"))
            tagged = dict(record, kind="post", title="產後故事！#ChineseDrama")
            self.assertEqual(screen.route_v4(tagged, judged), ("keep", "Mức high"))
            tagged["title"] += " #短劇全集"
            self.assertEqual(screen.route_v4(tagged, judged), ("drop", "Ngoài phạm vi: nội dung hư cấu"))
            genuine = dict(record, kind="post", title="Trải nghiệm thật tại trung tâm ở cữ #ChineseDrama")
            self.assertEqual(screen.route_v4(genuine, judged), ("keep", "Mức high"))
            documentary = dict(record, kind="post", title="Phim tài liệu về dịch vụ ở cữ",
                               evidence_excerpt="Sinopsis: Những người mẹ kể chuyện có thật.", model_input_allowed=True)
            self.assertEqual(screen.route_v4(documentary, judged), ("keep", "Mức high"))
            industry = dict(record, kind="article", title="Trung tâm ở cữ công bố số lượt đặt sau phim #ChineseDrama")
            self.assertEqual(screen.route_v4(industry, judged), ("keep", "Mức high"))
            video = dict(record, kind="post", title="月子中心收費公告", model_input_allowed=True,
                         evidence_excerpt="劇場簡介：劇情簡介：這是改編真人真事的紀錄片，包含三家月子中心的定價。")
            self.assertEqual(screen.route_v4(video, judged), ("keep", "Mức high"))
            video["evidence_excerpt"] = "Cơ sở vừa khai trương.\nVideo tiếp theo: 最新爆火短劇解說"
            self.assertEqual(screen.route_v4(video, judged), ("keep", "Mức high"))
            human = dict(record, title="Comparing postpartum care in human mothers and dairy cows")
            self.assertEqual(screen.route_v4(human, judged), ("keep", "Mức high"))
            pets = dict(record, title="Maternal wellbeing after childbirth in households with dogs")
            self.assertEqual(screen.route_v4(pets, judged), ("keep", "Mức high"))
            assisted_care = dict(record, title="Postpartum anxiety support using dogs in a home-care programme")
            self.assertEqual(screen.route_v4(assisted_care, judged), ("keep", "Mức high"))

    def test_scope_guard_does_not_use_restricted_excerpt(self):
        record = dict(kind="post", relevance_hint="high", title="Trải nghiệm ở cữ",
                      evidence_excerpt="Toàn bộ nội dung được xây dựng hoàn toàn hư cấu",
                      model_input_allowed=False)
        judged = dict(evidence="title", answers=dict(scope_confinement=0.91, scope_postpartum=0.90,
                                                     workplace_rights=0, cosmetic_surgery=0), error=None)
        with mock.patch.object(screen, "SCOPE_GUARD_ENABLED", True):
            self.assertEqual(screen.route_v4(record, judged), ("keep", "Mức high"))

    def test_two_requests_split_the_battery(self):
        self.assertEqual(set(screen.SCREEN_V4), {"scope_confinement", "scope_postpartum", "workplace_rights", "cosmetic_surgery"})
        self.assertEqual(set(screen.SCREEN_V4) | set(screen.DETAIL_V4), set(screen.QUESTIONS_V4) | {"usefulness_v3b"})
        self.assertFalse(set(screen.SCREEN_V4) & set(screen.DETAIL_V4))
        self.assertIs(W.ranking_s.J3B["usefulness_v3b"], screen.USEFULNESS_V3B)

    def test_floor_needs_both_usefulness_questions_low(self):
        def score(v):
            return {"type": "score", "score": round(v), "confidence": 0.9, "probabilities": {"0": 1 - v / 3, "3": v / 3}}

        class Detail:
            model = "detail-jev"
            def __init__(self, u, j):
                self.u, self.j = u, j
            def call(self, stage, state, questions):
                out = {n: {"type": "noul", "noul": 0.9 if n == "dim_services" else 0.05} for n, q in questions.items()
                       if q["type"] == "noul"}
                out.update(usefulness=score(self.u), usefulness_v3b=score(self.j), specificity=score(1.0))
                return out

        def run(u, j):
            lead = dict(url="https://example.org/a", kind="article", title="Trung tâm ở cữ", evidence_excerpt="A centre opened.",
                        model_input_allowed=True)
            story = dict(lead=lead, route="keep", route_reason="Mức high", flags=[],
                         answers={n: 0.9 if n.startswith("scope") else 0.0 for n in screen.SCREEN_V4})
            W.detail_and_floor(Detail(u, j), FakeLuna(), [story], screen.Cache(None), workers=1)
            return story
        low, high = screen.FLOOR_USEFULNESS - 0.3, screen.FLOOR_USEFULNESS + 0.2  # floor 1.2 since 01/12/2026
        self.assertEqual(run(0.3, 0.2)["route"], "drop")
        self.assertEqual(run(low, low)["route"], "drop")
        self.assertEqual(run(0.3, high)["route"], "keep")   # J3b sees a market signal: kept
        self.assertEqual(run(high, 0.3)["route"], "keep")
        self.assertIn(f"{screen.FLOOR_USEFULNESS:g}".replace(".", ","), run(0.3, 0.2)["route_reason"])
        kept = run(2.4, 2.7)
        self.assertEqual((kept["route"], kept["j3b"], kept["answers"]["dim_services"]), ("keep", 2.7, 0.9))

    def test_soft_owner_rule_needs_low_j3b(self):
        """26/11/2026: an owner's rule at 0.70-0.85 drops a kept story only when J3b < 1.5."""
        def score(v):
            return {"type": "score", "score": round(v), "confidence": 0.9, "probabilities": {"0": 1 - v / 3, "3": v / 3}}

        class Detail:
            model = "detail-jev"
            def __init__(self, j):
                self.j = j
            def call(self, stage, state, questions):
                out = {n: {"type": "noul", "noul": 0.9 if n == "dim_services" else 0.05} for n, q in questions.items()
                       if q["type"] == "noul"}
                out.update(usefulness=score(screen.FLOOR_USEFULNESS + 0.2), usefulness_v3b=score(self.j), specificity=score(1.0))
                return out

        def run(rule, j):
            lead = dict(url="https://example.org/r", kind="article", title="Leave", evidence_excerpt="Leave policy.",
                        model_input_allowed=True)
            answers = {n: 0.9 if n.startswith("scope") else 0.0 for n in screen.SCREEN_V4}
            answers["workplace_rights"] = rule
            story = dict(lead=lead, route="keep", route_reason="Mức high", flags=[], answers=answers)
            W.detail_and_floor(Detail(j), FakeLuna(), [story], screen.Cache(None), workers=1)
            return story["route"]
        self.assertEqual(run(0.8, 1.0), "drop")    # e.g. US pregnant-worker protections, J3b 0.6
        self.assertEqual(run(0.8, 2.3), "keep")    # e.g. Taitung candidate's confinement subsidy
        self.assertEqual(run(0.6, 0.6), "keep")    # under the soft threshold

    def test_ad_question_replaced_in_detail(self):
        self.assertIs(screen.DETAIL_V4["undisclosed_ad"], screen.UNDISCLOSED_AD_V4)
        self.assertIn("affiliate", screen.UNDISCLOSED_AD_V4["criteria"]["false"])
        self.assertIsNot(screen.QUESTIONS_V3["undisclosed_ad"], screen.UNDISCLOSED_AD_V4)  # v3 keeps its question

    def test_one_named_channel_is_not_seeding(self):
        text = "Mom Garden Resort Hayama: facility tours for pregnant mothers, midwives on duty 24 hours, book now"
        def rec(i, channel):
            return dict(url=f"https://www.youtube.com/watch?v={i}", kind="post", group=["social_community"],
                        evidence_excerpt=text, channel=channel)
        same_channel = [rec(i, "産後ケアホテル マームガーデンリゾート葉山") for i in range(3)]
        self.assertEqual(W.seeding(same_channel), set())
        unnamed = [rec(i, None) for i in range(3)]
        self.assertEqual(len(W.seeding(unnamed)), 3)
        mixed = [rec(0, "A"), rec(1, "B"), rec(2, "C")]
        self.assertEqual(len(W.seeding(mixed)), 3)

    def test_flags_without_sales_pitch(self):
        a = {name: 0.0 for name in screen.QUESTIONS_V4 if screen.QUESTIONS_V4[name]["type"] == "noul"}
        a.update(folk_practice=0.9, undisclosed_ad=0.9, promotes_for_gain=0.5)
        self.assertEqual(sorted(screen.flags_v3(a)), ["folk_practice", "undisclosed_ad"])


class StrayScript(unittest.TestCase):
    def draft(self, summary):
        return dict(title_vi="Tiêu đề", summary_vi=summary, specifications="", feedback="")

    def test_letter_from_a_script_the_source_never_uses(self):
        problems = W.script_problems(self.draft("Người đăng thấy cơ thể mệt dù em bé դեռ chưa biết lẫy."),
                                     "まだ寝返りもしてないのに体きつい…産後ケア使えるといいな。")
        self.assertTrue(any("không có trong nguồn" in p for p in problems))

    def test_original_names_from_the_source_are_fine(self):
        source = "熊猫布布Plus 吸奶器 1680元 双泵双边"
        self.assertEqual(W.script_problems(self.draft("Bài viết quảng bá 熊猫布布Plus (máy hút sữa), giá 1680 tệ."),
                                           source), [])


class MergeSocial(unittest.TestCase):
    def post(self, i, text):
        record = dict(url=f"https://bsky.app/p/{i}", title="Bluesky public post", kind="post", language="nl",
                      evidence_excerpt=text, model_input_allowed=True, published_at="2026-03-30", group=["social_community"])
        return W._story(f"s{i}", [record])

    def test_social_posts_are_merge_candidates_only_in_v3(self):
        a = self.post(1, "Kraamzorg piept en kraakt: kabinet wil keuze welk gezin meer of minder uren krijgt via NOS")
        b = self.post(2, "Kraamzorg piept en kraakt: kabinet wil keuze welk gezin meer of minder uren krijgt")
        jev = ScriptedJev({"same_event": 0.97})
        merged, _ = W.merge_same_event(jev, [a, b], screen.Cache(None), social=False)
        self.assertEqual(len(merged), 2)
        merged, merges = W.merge_same_event(ScriptedJev({"same_event": 0.97}), [a, b], screen.Cache(None), social=True)
        self.assertEqual(len(merged), 1)
        self.assertEqual(len(merges), 1)


class MergeStandIn(unittest.TestCase):
    """25/11/2026: title-only posts all read "X public post"; they must not fill the merge pairs."""
    def story(self, i, title, excerpt=""):
        record = dict(url=f"https://x.com/p/{i}", title=title, kind="post", language="en", evidence_excerpt=excerpt,
                      model_input_allowed=True, published_at="2026-11-17", group=["social"])
        return W._story(f"s{i}", [record])

    def test_stand_in_titles_are_not_merge_candidates(self):
        jev = ScriptedJev({"same_event": 0.97})
        stories = [self.story(i, "X public post") for i in range(4)]
        merged, merges = W.merge_same_event(jev, stories, screen.Cache(None), social=True)
        self.assertEqual((len(merged), merges, jev.calls), (4, [], []))

    def test_real_text_after_a_stand_in_title_still_merges(self):
        text = "Yeongju raises postpartum care support to 1.5 million won from 2027 for every mother"
        jev = ScriptedJev({"same_event": 0.97})
        merged, merges = W.merge_same_event(jev, [self.story(1, "X public post", text), self.story(2, "X public post", text)],
                                            screen.Cache(None), social=True)
        self.assertEqual(len(merged), 1)


class BuildV3(unittest.TestCase):
    def test_luna_reviews_ambiguous_posts_with_excerpt_before_writing(self):
        from test_report_phase import WeeklyReport

        helper = WeeklyReport("test_empty_week_still_has_an_email")
        lead = helper.record(1, kind="post", title="Midwife for maternal visits",
                             evidence_excerpt="The hospital provides home visits after childbirth.")
        title = helper.record(2, kind="post", title="A maternity clinic", evidence_excerpt="")
        stories = [dict(item_id=str(i), route="keep", flags=[], lead=r, members=[r])
                   for i, r in enumerate((lead, title))]
        jev = ScriptedJev({"scope_confinement": 0.05, "scope_postpartum": 0.4})
        luna = FakeLuna()
        W.scope_routing.screen_kept(jev, luna, stories, screen.Cache(None), 1)
        self.assertEqual(stories[0]["scope_review"]["status"], "luna_keep")
        self.assertNotIn(W.scope_routing.FLAG, stories[0]["flags"])
        self.assertEqual(stories[1]["scope_review"]["status"], "pending")
        self.assertEqual([c["stage"] for c in luna.calls], ["classify"])

    def test_selective_scope_checks_an_available_second_source_before_dropping_cluster(self):
        from test_report_phase import WeeklyReport

        helper = WeeklyReport("test_empty_week_still_has_an_email")
        lead = helper.record(1, kind="research", title="Postpartum health in dairy cows")
        alternate = helper.record(2, evidence_excerpt="The clinic added postpartum home visits for mothers.")
        story = dict(item_id="example", route="keep", flags=[], lead=lead, members=[lead, alternate])
        jev, luna = ScriptedJev(), FakeLuna()
        self.assertEqual(W.scope_routing.screen_kept(jev, luna, [story], screen.Cache(None), 1), 0)
        self.assertEqual(story["route"], "keep")
        self.assertEqual(story["scope_review"]["luna_route"], "keep")
        self.assertEqual(W.scope_routing.review_email(luna, [story], 1), ["example"])
        self.assertEqual([c["stage"] for c in luna.calls], ["classify"])

    def test_v4_applies_selective_scope_and_exports_unresolved_email_reviews(self):
        from test_report_phase import WeeklyReport

        helper = WeeklyReport("test_empty_week_still_has_an_email")
        jev, scope_jev = ScriptedJev(), ScriptedJev({
            "scope_confinement": 0.05,
            "scope_postpartum": lambda s: 0.10 if "veterinary" in s["content"] else 0.40,
        })
        scope_asks = []
        luna = FakeLuna()
        original = luna.ask

        def ask(stage, prompt, data, schema):
            if stage == "classify" and "Xác định nội dung chính" in prompt:
                scope_asks.append(data["evidence"])
                return dict(disposition="reject", scopes=[], dimension="none", reason="Cần đối chiếu phạm vi")
            return original(stage, prompt, data, schema)

        luna.ask = ask
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            monday = helper.snapshot(folder, [
                helper.record(1, kind="post", title="Animal supplement after birth",
                              evidence_excerpt="A veterinary supplement is for farm animals."),
                helper.record(2, kind="post", title="Midwife for maternal visits",
                              evidence_excerpt="The hospital provides home visits after childbirth."),
                helper.record(3, kind="research", title="Postpartum health in dairy cows"),
                helper.record(4),
            ])
            out, manifest = W.build(monday, jev=jev, scope_jev=scope_jev, luna=luna, out_dir=folder / "out",
                                    snapshot_dir=folder, blocklist=set(), history=set(), cache=screen.Cache(None),
                                    gated={}, author_country=lambda record: None, variant="v4")
            decisions = {r["url"]: r for r in json.loads((out / "decisions.json").read_text(encoding="utf-8"))}
            email_body = helper.body(out)
        rejected = decisions["https://news1.example/a"]
        flagged = decisions["https://news2.example/a"]
        self.assertEqual((rejected["route"], flagged["route"]), ("drop", "keep"))
        self.assertEqual(decisions["https://news3.example/a"]["scope_review"]["status"], "rule_drop")
        self.assertIsNone(decisions["https://news4.example/a"]["scope_review"])
        self.assertEqual(flagged["scope_review"]["status"], "email_review_needed")
        self.assertEqual(manifest["scope_routing"]["email_review"], [flagged["item_id"]])
        self.assertIn(flagged["item_id"], manifest["rankings"]["SJF"])
        self.assertIn(W.scope_routing.FLAG, email_body)
        self.assertEqual(len(scope_jev.calls), 2)
        self.assertEqual(len(scope_asks), 2)

    def build(self, variant, jev, **options):
        from test_report_phase import WeeklyReport  # helpers only; imported here so its tests do not run twice
        helper = WeeklyReport("test_empty_week_still_has_an_email")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        monday = helper.snapshot(folder, [helper.record(1), helper.record(2)])
        luna = FakeLuna()
        out, manifest = W.build(monday, jev=jev, luna=luna, out_dir=folder / "out", snapshot_dir=folder, blocklist=set(),
                                history=set(), cache=screen.Cache(None), gated={}, author_country=lambda record: None,
                                variant=variant, **options)
        decisions = json.loads((out / "decisions.json").read_text(encoding="utf-8"))
        return manifest, decisions, luna

    def test_v3_manifest(self):
        manifest, _, _ = self.build("v3", ScriptedJev())
        self.assertEqual((manifest["variant"], manifest["official_ranking"], manifest["battery"]), ("v3", "SJF", "screen-v3"))
        self.assertEqual(manifest["verified_by"], {"jev": 2})
        self.assertNotIn("R5", manifest["rankings"])
        self.assertTrue({"R2", "SJ", "J3B", "R2F", "SJF", "J3BF"} <= set(manifest["rankings"]))

    def test_official_build_uses_only_sjf_and_dedicated_detail(self):
        detail = ScriptedJev()
        calls = []
        call = detail.call
        detail.call = lambda stage, state, questions: (calls.append(stage), call(stage, state, questions))[1]
        manifest, _, _ = self.build("v4", ScriptedJev(), sjf_only=True, detail_jev=detail)
        self.assertEqual(set(manifest["rankings"]), {"SJF"})  # SJF final 09/12/2026: no J3BF shadow
        self.assertEqual(set(manifest["sg_moved"]), {"SJF"})
        self.assertEqual(manifest["official_ranking"], "SJF")
        self.assertEqual(calls.count(screen.DETAIL_STAGE), 2)
        self.assertTrue(set(calls) <= {screen.DETAIL_STAGE, "same_event_vi", "verify"})
        self.assertEqual(manifest["score_coverage"], {"scored": 2, "total": 2})

    def test_official_build_flags_missing_scores_when_detail_budget_is_exhausted(self):
        from luna import ModelError

        class ExhaustedDetail(ScriptedJev):
            def call(self, stage, state, questions):
                raise ModelError("Đã chạm giới hạn số lần gọi model")

        manifest, decisions, _ = self.build("v4", ScriptedJev(), sjf_only=True, detail_jev=ExhaustedDetail())
        self.assertEqual(manifest["score_coverage"], {"scored": 0, "total": 2})
        self.assertTrue(all(any(flag.startswith("Chưa có điểm xếp hạng:") for flag in d["flags"]) for d in decisions))
        top, note = W._email_selection([{"score": None}, {"score": 1.5}], {"score_coverage": {"scored": 1, "total": 2}})
        self.assertEqual(top, [{"score": 1.5}])
        self.assertIn("tạm thời", note)

    def test_conflict_notes_require_quotes_from_their_attributed_urls(self):
        from unittest.mock import Mock, patch

        a, b = "https://a.example/report", "https://b.example/report"
        story = {"independent": 2, "members": [{"url": a}, {"url": b}]}
        model = Mock()
        model.ask.return_value = dict(a_url=a, b_url=b, a_quote="Gói 10 ngày", b_quote="Gói 12 ngày")
        with patch.object(W, "evidence_for", side_effect=[("Gói 10 ngày", "excerpt"), ("Gói 12 ngày", "excerpt")]):
            self.assertEqual(W.conflict_notes(model, story), [f"Nguồn mâu thuẫn: Gói 10 ngày ({a}) | Gói 12 ngày ({b})"])
        model.ask.return_value["a_quote"] = "Gói 12 ngày"
        with patch.object(W, "evidence_for", side_effect=[("Gói 10 ngày", "excerpt"), ("Gói 12 ngày", "excerpt")]):
            self.assertEqual(W.conflict_notes(model, story), [])

    def test_v4_manifest_and_questions_asked(self):
        jev = ScriptedJev()
        asked = []
        call = jev.call
        jev.call = lambda stage, state, questions: (asked.append((stage, set(questions))), call(stage, state, questions))[1]
        manifest, decisions, _ = self.build("v4", jev)
        self.assertEqual((manifest["variant"], manifest["official_ranking"], manifest["battery"]), ("v4", "SJF", "screen-v4"))
        screening = [q for stage, q in asked if stage == "screen"]
        self.assertTrue(screening and all(q == set(screen.SCREEN_V4) for q in screening))
        detail = [q for stage, q in asked if stage == screen.DETAIL_STAGE]  # only kept stories, J3b included
        self.assertEqual(len(detail), sum(d["route"] == "keep" for d in decisions))
        self.assertTrue(all(q == set(screen.DETAIL_V4) for q in detail))
        self.assertNotIn(W.ranking_s.J3B_STAGE, {stage for stage, _ in asked})
        self.assertEqual(manifest["thresholds"]["owner_rules"], 0.85)
        self.assertEqual(set(manifest["sg_moved"]), {"SJF", "J3BF"})  # not sjf_only: the bench path keeps J3BF
        self.assertTrue(all(d.get("j3b") is not None for d in decisions if d["route"] == "keep"))

    def test_a_reads_its_labels_in_the_same_detail_call_and_sjf_stays_official(self):
        class ATrialJev(ScriptedJev):
            def call(self, stage, state, questions):
                answers = super().call(stage, state, questions)
                if "a_usefulness" in questions:
                    self.asserted_combined = set(screen.DETAIL_V4) <= set(questions)
                    answers["a_usefulness"] = dict(type="score", score=3, confidence=.96, probabilities={"3": .96})
                    answers["a_timing"] = dict(type="score", score=3, confidence=.96, probabilities={"3": .96})
                    answers["a_evidence"] = dict(type="noul", noul=.96)
                    if self.values.get("old_floor"):
                        for key in ("usefulness", "usefulness_v3b"):
                            answers[key] = dict(type="score", score=0, confidence=1, probabilities={"0": 1})
                return answers

        original, _, _ = self.build("v4", ScriptedJev())
        jev = ATrialJev()
        manifest, decisions, _ = self.build("v4", jev, parallel_a=True)
        self.assertTrue(jev.asserted_combined)
        self.assertEqual(manifest["official_ranking"], "SJF")
        self.assertEqual(manifest["rankings"]["SJF"], original["rankings"]["SJF"])
        self.assertEqual(manifest["ranking_a"]["email"], manifest["rankings"]["A"])
        self.assertTrue(manifest["rankings"]["A"])
        self.assertTrue(all(row["ranking_a"]["period"] == "planned" for row in decisions if row["route"] == "keep"))
        rescued, rows, _ = self.build("v4", ATrialJev({"old_floor": True}), parallel_a=True)
        self.assertEqual(rescued["rankings"]["SJF"], [])
        self.assertEqual(set(rescued["ranking_a"]["email"]), {row["item_id"] for row in rows})
        self.assertTrue(all(row["route"] == "drop" for row in rows))

        fallback = ScriptedJev(fail={"screen_detail_a"})
        recovered, _, _ = self.build("v4", fallback, parallel_a=True)
        self.assertEqual(recovered["rankings"]["SJF"], original["rankings"]["SJF"])
        self.assertEqual(recovered["ranking_a"]["email"], [])

    def test_high_keyword_with_low_scope_goes_to_luna_in_v3_only(self):
        low = {"scope_postpartum": 0.4, "scope_confinement": 0.1}
        _, decisions, luna = self.build("v3", ScriptedJev(low))
        self.assertEqual({d["route_reason"] for d in decisions}, {"Mức high nhưng Jev chấm phạm vi thấp"})
        self.assertIn("classify", [c["stage"] for c in luna.calls])
        _, decisions, luna = self.build("v1", ScriptedJev(low))
        self.assertEqual({d["route_reason"] for d in decisions}, {"Mức high"})
        self.assertNotIn("classify", [c["stage"] for c in luna.calls])


class TidyRanking(unittest.TestCase):
    """R2F (20/11/2026): same-event duplicates and stories without a summary leave the top; <= 2 per country in top 5."""
    def story(self, i, country="KR", summary="Tóm tắt riêng", title=None):
        return dict(item_id=i, country=country, summary=summary, title=title or f"Tin {i}")

    def test_duplicate_and_missing_summary_move_down(self):
        by_id = {i: self.story(i, country=c) for i, c in zip("abcdef", ("IT", "JP", "IT", "US", "BR", "VN"))}
        by_id["d"]["summary"] = W.MISSING
        clusters = {i: i for i in by_id} | {"c": "a"}
        self.assertEqual(W.tidy_top(list("abcdef"), by_id, clusters), list("abefcd"))

    def test_country_cap_in_top_five(self):
        by_id = {i: self.story(i, country=c) for i, c in zip("abcdefg", ("KR", "KR", "KR", "KR", "JP", "US", "VN"))}
        clusters = {i: i for i in by_id}
        self.assertEqual(W.tidy_top(list("abcdefg"), by_id, clusters), list("abefgcd"))

    def test_jev_same_event_pairs_on_vietnamese_text(self):
        stories = [self.story("a", "IT", title="Ý mở dịch vụ hỗ trợ sau sinh tại nhà"),
                   self.story("b", "IT", title="Ý: dịch vụ hỗ trợ sau sinh tại nhà ra mắt"),
                   self.story("c", "KR", title="Hàn Quốc tăng trợ cấp ở cữ")]
        for x, text in zip(stories, ("Bộ Y tế công bố gói chăm sóc", "Chương trình thí điểm tại Milano", "Seoul nâng mức hỗ trợ")):
            x["summary"] = text
        same = lambda state: 0.95 if "Ý" in state["item_a"] and "Ý" in state["item_b"] else 0.05
        jev = ScriptedJev({"same_event": same})
        clusters = W.same_event_clusters(jev, stories, screen.Cache(None))
        self.assertEqual(clusters["a"], clusters["b"])
        self.assertNotEqual(clusters["a"], clusters["c"])
        self.assertEqual(len(jev.calls), 1)  # only the same-country pair was a candidate

    def test_jev_reads_start_of_source_but_pairs_on_title_and_summary(self):
        a = self.story("a", "KR", title="Suncheon mở trung tâm công thứ hai")
        b = self.story("b", "JP", title="Suncheon mở trung tâm công thứ hai")
        for x, source in ((a, "Hai trung tâm công ở Suncheon. " + "x" * 900), (b, "Cơ sở số 9 tại bệnh viện Miz")):
            x["lead"] = dict(evidence_excerpt=source, model_input_allowed=True, kind="article", group=[])
        seen = []
        jev = ScriptedJev({"same_event": lambda state: seen.append(state) or 0.9})
        clusters = W.same_event_clusters(jev, [a, b], screen.Cache(None))
        self.assertEqual(clusters["a"], clusters["b"])  # paired by title overlap, not by the long source
        texts = (seen[0]["item_a"], seen[0]["item_b"])
        self.assertTrue(any("Nguồn: Cơ sở số 9" in t for t in texts))
        long = next(t for t in texts if "Hai trung tâm" in t)
        self.assertEqual(len(long.split("Nguồn: ")[1]), W.TIDY_SOURCE_CHARS)

    def test_r2_keeps_its_weights(self):
        story = dict(answers=dict(usefulness=dict(score=3, confidence=0.9, p={"3": 0.8}), specificity=dict(norm=0.1),
                                  news_event=1.0), independent=1, evidence="excerpt", flags_jev=[], lead=dict(published_at=None))
        out = W.scores(story, W.date(2026, 11, 16))
        self.assertEqual(set(out), {"R0", "R1", "R2"})  # RD / RA removed 25/11/2026
        self.assertAlmostEqual(out["R2"], 40 + 2 + 15 + 0 + 0, places=1)


class Countries(unittest.TestCase):
    def test_brazil_and_us_cues_and_iso_names(self):
        self.assertEqual(countries.mentions("Bomba tira-leite por R$ 48,76"), ["BR"])
        self.assertEqual(countries.mentions("Presidente Lula sanciona lei das doulas"), ["BR"])
        self.assertEqual(countries.mentions("Medicaid covers postpartum care"), ["US"])
        self.assertEqual(countries.label("JO"), "Jordan")
        self.assertEqual(countries.label("XX"), "XX")

    def test_portuguese_bluesky_is_not_portugal_by_default(self):
        registry = json.loads(Path(W.ROOT / "sources.json").read_text(encoding="utf-8-sig"))
        route = {"S09-bsky-pt-conf-1": registry["S09-bsky-pt-conf-1"]}
        record = dict(title="Bluesky public post", evidence_excerpt="tô exausta no puerpério")
        self.assertIsNone(countries.attribute(record, route)["country"])


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class JevRetries(unittest.TestCase):
    def test_four_attempts_with_jitter(self):
        body = json.dumps({"model": "jev-1.14.0", "usage": {"input_tokens": 10},
                           "answers": {"q": {"type": "noul", "noul": 0.5}}}).encode()
        busy = HTTPError("u", 503, "busy", {}, None)
        opener = mock.Mock()
        opener.open.side_effect = [busy, busy, busy, Response(body)]
        with mock.patch.object(jev_module, "build_opener", return_value=opener), \
                mock.patch.object(jev_module.time, "sleep") as sleep:
            out = jev_module.Jev("k").call("screen", {"content": "c"}, {"q": screen.noul("q?")})
        self.assertEqual(out["q"]["noul"], 0.5)
        self.assertEqual(sleep.call_count, 3)
        self.assertTrue(all(call.args[0] >= 2.0 for call in sleep.call_args_list))


if __name__ == "__main__":
    unittest.main()


class MergeCandidatesFocus(unittest.TestCase):
    """01/12/2026: the 800-pair cap is binding; comments and pairs of two keyword-"low" stories never reached the report."""
    def story(self, i, kind="article", tier="high", text="Yeongju raises postpartum care support to 1.5 million won from 2027"):
        record = dict(url=f"https://news.example/{i}", title=f"t{i}", kind=kind, language="en", evidence_excerpt=text,
                      model_input_allowed=True, published_at="2026-11-17", group=["search"], relevance_hint=tier)
        return W._story(f"s{i}", [record])

    def test_low_pairs_and_comments_are_not_asked(self):
        def asked(stories):
            jev = ScriptedJev({"same_event": 0.97})
            W.merge_same_event(jev, stories, screen.Cache(None), social=True)
            return len(jev.calls)
        self.assertEqual(asked([self.story(1, tier="low"), self.story(2, tier="low")]), 0)
        self.assertEqual(asked([self.story(1, tier="low"), self.story(2, tier="medium")]), 1)
        self.assertEqual(asked([self.story(1, kind="comment"), self.story(2, kind="comment")]), 0)
        self.assertEqual(asked([self.story(1), self.story(2)]), 1)


class ScreenTuning(unittest.TestCase):
    """01/12/2026 (khâu 4): screening answers survive a failed detail request; stray comments skip Jev; SEO farms."""
    def build(self, records, jev, **options):
        from test_report_phase import WeeklyReport
        helper = WeeklyReport("test_empty_week_still_has_an_email")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        monday = helper.snapshot(folder, [helper.record(i, **extra) for i, extra in records])
        out, manifest = W.build(monday, jev=jev, luna=FakeLuna(), out_dir=folder / "out", snapshot_dir=folder,
                                blocklist=set(), history=set(), cache=screen.Cache(None), gated={},
                                author_country=lambda record: None, variant="v4", sjf_only=True, **options)
        return manifest, {r["url"]: r for r in json.loads((out / "decisions.json").read_text(encoding="utf-8"))}

    def test_failed_detail_keeps_screening_scopes(self):
        from luna import ModelError

        class ExhaustedDetail(ScriptedJev):
            def call(self, stage, state, questions):
                raise ModelError("Đã chạm giới hạn số lần gọi model")

        _, decisions = self.build([(1, {})], ScriptedJev({"scope_postpartum": 0.2}), detail_jev=ExhaustedDetail())
        row = decisions["https://news1.example/a"]
        self.assertIsNone(row["answers"])
        self.assertEqual(row["screen_answers"]["scope_confinement"], 0.9)
        self.assertEqual(row["scopes"], ["confinement"])

    def test_stray_low_comment_is_dropped_without_a_request(self):
        jev = ScriptedJev()
        stray = dict(kind="comment", relevance_hint="low", parent_relevance_hint="medium", title="YouTube public comment",
                     evidence_excerpt="What weight did you use: dumbbells or bottles?")
        under_high = dict(stray, parent_relevance_hint="high")
        _, decisions = self.build([(1, stray), (2, under_high), (3, {})], jev)
        self.assertEqual(decisions["https://news1.example/a"]["route_reason"], screen.STRAY_COMMENT_REASON)
        screened = [c for c in jev.calls if c["stage"] == "screen"]
        self.assertEqual(len(screened), 2)

    def test_seo_farm_titles_are_flagged_and_penalised(self):
        farm = dict(title="产褥垫推荐哪个牌子好？60×90cm与30元档3维度实测说清+FAQ")
        _, decisions = self.build([(1, farm), (2, {})], ScriptedJev())
        row, plain = decisions["https://news1.example/a"], decisions["https://news2.example/a"]
        self.assertIn("Bài SEO theo khuôn (trừ điểm)", row["flags"])
        self.assertNotIn("Nghi quảng cáo trá hình (trừ điểm)", row["flags"])
        self.assertLess(row["scores"]["SJ"], plain["scores"]["SJ"])
        self.assertFalse(screen.content_farm(dict(title="FAQ: postpartum care in Korea")))
