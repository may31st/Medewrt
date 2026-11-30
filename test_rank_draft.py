import unittest
from datetime import date

import rank_draft as draft


class RankingDraftTest(unittest.TestCase):
    window = (date(2026, 11, 16), date(2026, 11, 23))

    def test_timing_uses_evidenced_event_and_never_changes_utility(self):
        evidence = "On 12 November 2026 the centre opened. A new article appeared on Monday."
        verdict = dict(scope="in", grade=3, quote="the centre opened", timing="dated",
                       event_date="2026-11-12", date_quote="12 November 2026")
        old = draft.validate(verdict, evidence, self.window)
        self.assertEqual((old["grade"], old["period"]), (3, "late"))
        missing = draft.validate(dict(verdict, date_quote="invented"), evidence, self.window)
        self.assertEqual((missing["grade"], missing["period"]), (3, "unknown"))
        future = draft.validate(dict(verdict, event_date="2026-11-23"), evidence, self.window)
        self.assertEqual(future["period"], "future")

    def test_bad_evidence_is_unverified_and_scope_is_separate(self):
        verdict = dict(scope="in", grade=0, quote="made up", timing="unknown")
        self.assertIsNone(draft.validate(verdict, "Headline", self.window)["grade"])
        verdict.update(scope="out", quote="Headline")
        self.assertIsNone(draft.validate(verdict, "Headline", self.window)["grade"])

    def test_evidenced_planned_year_qualifies_without_a_publication_event_date(self):
        evidence = "The district plans to increase postpartum subsidies starting in 2027."
        verdict = dict(scope="in", grade=3, quote="increase postpartum subsidies", timing="unknown",
                       planned_date="2027", planned_quote="starting in 2027")
        vote = draft.validate(verdict, evidence, self.window)
        self.assertEqual((vote["grade"], vote["period"]), (3, "planned"))
        self.assertEqual(draft.select(["a"], {"a": vote}, {"a": dict(country="KR")}, limit=5), ["a"])
        wrong_year = draft.validate(dict(verdict, planned_date="2028"), evidence, self.window)
        self.assertEqual(wrong_year["period"], "unknown")

    def test_selection_checks_caps_and_duplicates_during_refill(self):
        keys = ["a", "b", "c", "d", "e", "f", "g"]
        countries = ["KR", "KR", "VN", "KR", "JP", "US", "DE"]
        decisions = {k: dict(country=c, duplicate_of="a" if k == "c" else None)
                     for k, c in zip(keys, countries)}
        votes = {k: dict(scope="in", grade=3, period="current") for k in keys}
        votes["e"]["period"] = "unknown"
        votes["f"]["grade"] = 0
        self.assertEqual(draft.select(keys, votes, decisions, limit=5), ["a", "b", "g"])
        self.assertEqual(draft.select(keys, votes, decisions), ["a", "b", "g", "d"])
