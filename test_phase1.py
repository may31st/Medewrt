"""Phase 1: story clusters, language detection, comment relevance, labelling sample."""
import unittest

import language
import quality
from label_sample import draw
from story import canonical_url, cluster, normalized_title, registrable_domain


def art(url, title, kind="article", day="2026-11-10", **extra):
    return dict(url=url, title=title, kind=kind, published_at=day, source_ids=["S"], **extra)


class StoryTest(unittest.TestCase):
    def test_canonical_url_and_domain(self):
        self.assertEqual(canonical_url("https://www.example.com/a/amp/?utm_source=x&id=2"), "https://example.com/a?id=2")
        self.assertEqual(canonical_url("https://m.example.com/a/"), "https://example.com/a")
        self.assertEqual(registrable_domain("https://www.bbc.co.uk/news/1"), "bbc.co.uk")
        self.assertEqual(registrable_domain("https://suckhoe.vnexpress.net/a"), "vnexpress.net")
        self.assertEqual(normalized_title("Mẹ ở cữ đúng cách - VnExpress"), "mẹ ở cữ đúng cách")

    def test_syndicated_story_counts_independent_origins(self):
        records = [art("https://a.com/x", "Anker eufy S1 Pro: Elektrische Milchpumpe mit Wärmefunktion"),
                   art("https://b.at/y", "Anker eufy S1 Pro: Elektrische Milchpumpe mit Wärmefunktion | OTS"),
                   art("https://www.a.com/x?utm_source=rss", "Anker eufy S1 Pro: Elektrische Milchpumpe mit Wärmefunktion"),
                   art("https://c.com/z", "Completely different headline about breast pumps")]
        out = cluster(records)
        self.assertEqual(out["https://a.com/x"]["story_id"], out["https://b.at/y"]["story_id"])
        self.assertEqual(out["https://a.com/x"]["story_size"], 3)
        self.assertEqual(out["https://a.com/x"]["story_origins"], 2)  # a.com twice counts once
        self.assertEqual(out["https://c.com/z"]["story_size"], 1)

    def test_same_paper_in_several_databases_is_one_origin(self):
        records = [art("https://doi.org/10.1/p", "Workplace lactation support and early return", "research", doi="10.1/P"),
                   art("https://europepmc.org/abs/1", "Workplace lactation support and early return", "research", doi="10.1/p")]
        out = cluster(records)
        self.assertEqual((out["https://doi.org/10.1/p"]["story_size"], out["https://doi.org/10.1/p"]["story_origins"]), (2, 1))

    def test_no_false_merges(self):
        records = [art("https://gov.uk/a", "Maternity Services Monthly Statistics, Final July 2026", "policy_candidate"),
                   art("https://gov.uk/b", "Maternity Services Monthly Statistics, Final June 2026", "policy_candidate"),
                   art("https://x.com/1", "Postpartum care centres expand across Hanoi this year", day="2026-11-10"),
                   art("https://y.com/1", "Postpartum care centres expand across Hanoi this year", day="2026-08-01"),
                   art("https://t.com/1", "TikTok public comment about postpartum recovery days", "comment"),
                   art("https://t.com/2", "TikTok public comment about postpartum recovery days", "comment")]
        out = cluster(records)
        self.assertEqual(len({v["story_id"] for v in out.values()}), 6)


class LanguageTest(unittest.TestCase):
    def test_detection_and_fallbacks(self):
        self.assertEqual(language.detect("Kinh nghiệm ở cữ sau sinh mổ cho mẹ bỉm")[0], "vi")
        self.assertEqual(language.detect("perawatan nifas setelah melahirkan di rumah", "ID")[0], "id")
        self.assertEqual(language.detect("perawatan nifas setelah melahirkan di rumah", "MY")[0], "ms")
        self.assertEqual(language.detect("产后修复中心的价格越来越高了")[0], "zh-hans")
        self.assertEqual(language.detect("ok"), (None, None))
        short = language.assess(dict(title="TikTok public comment", evidence_excerpt="😍😍", language="es", language_basis="query"))
        self.assertEqual((short["language"], short["language_basis"]), ("es", "query"))
        placeholder = language.assess(dict(title="TikTok public video", evidence_excerpt="산후조리원 비용이 너무 비싸요 정말로"))
        self.assertEqual((placeholder["language"], placeholder["language_basis"]), ("ko", "detected"))


class QualityTest(unittest.TestCase):
    def test_comment_records_parent_relevance_without_raising_its_own(self):
        records = [dict(url="https://t.com/v", title="TikTok public video", kind="post", native_id="v1",
                        relevance_hint="high", relevance_basis="lexicon_v1", source_ids=["S"]),
                   dict(url="https://t.com/v#c", title="TikTok public comment", kind="comment", native_id="c1",
                        parent_native_id="v1", relevance_hint="low", relevance_basis="lexicon_v1", source_ids=["S"],
                        evidence_excerpt="same here, day five and still tired"),
                   dict(url="https://t.com/w#c", title="TikTok public comment", kind="comment", native_id="c2",
                        parent_native_id="missing", relevance_hint="low", relevance_basis="lexicon_v1", source_ids=["S"])]
        quality.finalize(records)
        self.assertEqual((records[1]["relevance_hint"], records[1]["parent_relevance_hint"]), ("low", "high"))
        self.assertEqual(records[2]["relevance_hint"], "low")
        self.assertNotIn("parent_relevance_hint", records[2])
        self.assertIn("story_id", records[0])


class LabelSampleTest(unittest.TestCase):
    def test_stratified_draw_covers_every_cell(self):
        records = [dict(url=f"https://x/{i}", group=["search" if i % 2 else "social_community"],
                        relevance_hint=("high", "medium", "low")[i % 3], title="t") for i in range(60)]
        sample, population = draw(records, per_cell=3, seed=1)
        self.assertEqual(len(sample), 18)
        self.assertEqual(sum(population.values()), 60)


if __name__ == "__main__":
    unittest.main()
