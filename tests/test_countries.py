import unittest

from collect import europe_pmc_rows, model_input_allowed, plain
from countries import affiliation_country, attribute, mentions


class CountryTests(unittest.TestCase):
    def test_mentions_follow_text_order_and_skip_common_words(self):
        self.assertEqual(mentions("Confinement centres in Johor gain Singapore mothers"), ["MY", "SG"])
        self.assertEqual(mentions("It helps us; contact uk-support"), [])
        self.assertEqual(mentions("A UK and U.S. cohort"), ["GB", "US"])
        self.assertEqual(mentions("산후조리원 비용, 한국"), ["KR"])
        self.assertEqual(mentions("Indiana mothers in New Guinea"), [])
        self.assertEqual(mentions("Refugees from North Korea"), [])

    def test_affiliation_uses_the_address_tail(self):
        self.assertEqual(affiliation_country("Harbin Medical University, Harbin, People's Republic of China."), "CN")
        self.assertEqual(affiliation_country("University of Hong Kong, Hong Kong, China"), "HK")
        self.assertEqual(affiliation_country("National University of Singapore; National University Hospital, Singapore."), "SG")
        self.assertIsNone(affiliation_country("Department of Nursing"))

    def test_attribution_prefers_text_then_registry_then_domain_then_affiliation(self):
        research = dict(title="Postnatal care model in Ada'a District, Ethiopia", url="https://doi.org/10.1/x",
                        affiliation_country="US")
        self.assertEqual(attribute(research, {"D02": {"mode": "europe_pmc"}})["country"], "ET")
        self.assertEqual(attribute(dict(research, title="Postnatal care model"), {"D02": {"mode": "europe_pmc"}}),
                         dict(country="US", country_basis="affiliation", country_confidence="medium",
                              subject_countries=[], source_country=None, market_country=None))
        provider = dict(title="Gói 28 đêm", url="https://casademother.com/packages")
        self.assertEqual(attribute(provider, {"W02": {"mode": "web", "market": "VN"}})["country_basis"], "publisher")
        self.assertEqual(attribute(dict(title="산후조리", url="https://news.example.kr/a"), {})["country"], "KR")
        self.assertEqual(attribute(dict(title="Post", url="https://bsky.app/x"), {"S": {"query_language": "zh"}})["country"], None)

    def test_europe_pmc_keeps_abstract_and_open_access_gate(self):
        row = europe_pmc_rows({"resultList": {"result": [{
            "pmid": "1", "title": "T", "firstPublicationDate": "2026-11-03", "isOpenAccess": "Y",
            "abstractText": "<h4>Objective</h4>Assess&nbsp;<i>care</i>.", "affiliation": "X, Seoul, Korea."}]}})[0]
        self.assertEqual(row["evidence_excerpt"], "Objective Assess care .")
        self.assertEqual(row["text_scope"], "abstract")
        self.assertEqual(row["affiliation_country"], "KR")
        self.assertNotIn("affiliation", row)
        self.assertTrue(model_input_allowed(row, {"D02": {"model_input": "open_access"}}))
        self.assertFalse(model_input_allowed(dict(row, open_access=False), {"D02": {"model_input": "open_access"}}))
        self.assertFalse(model_input_allowed(row, {"D04": {}}))
        self.assertEqual(plain("a<br>b", 10), "a b")



class CountryV2Tests(unittest.TestCase):
    def test_title_beats_body_and_body_beats_publisher(self):
        bing = {"D13": {"mode": "bing_news", "market": "VN"}}
        outlet = {"RSS": {"mode": "rss", "market": "VN"}}
        a = attribute(dict(title="Trung tâm ở cữ tại Hàn Quốc", url="https://vnexpress.net/a", evidence_excerpt="Ở Việt Nam..."), outlet)
        self.assertEqual((a["country"], a["country_basis"], a["country_confidence"]), ("KR", "text_title", "high"))
        self.assertEqual(a["subject_countries"], ["KR", "VN"])
        b = attribute(dict(title="Dịch vụ ở cữ tăng giá", url="https://vnexpress.net/b", evidence_excerpt="Tại Singapore, giá..."), outlet)
        self.assertEqual((b["country"], b["country_basis"]), ("SG", "text_body"))
        c = attribute(dict(title="Dịch vụ ở cữ tăng giá", url="https://vnexpress.net/c"), outlet)
        self.assertEqual((c["country"], c["country_basis"], c["source_country"]), ("VN", "publisher", "VN"))

    def test_body_naming_several_countries_is_not_a_basis(self):
        outlet = {"RSS": {"mode": "rss", "market": "GB"}}
        a = attribute(dict(title="Doanh nhân kể về áp lực sau sinh", url="https://example.com/a",
                           evidence_excerpt="Filmed in Italy, aired in the United Kingdom"), outlet)
        self.assertEqual((a["country"], a["country_basis"]), ("GB", "publisher"))
        self.assertEqual(set(a["subject_countries"]), {"IT", "GB"})

    def test_search_market_is_weak_and_not_a_publisher_country(self):
        bing = {"D13": {"mode": "bing_news", "market": "VN"}}
        d = attribute(dict(title="Postpartum care trends", url="https://www.msn.com/x"), bing)
        self.assertEqual((d["country"], d["country_basis"], d["country_confidence"], d["source_country"], d["market_country"]),
                         ("VN", "search_market", "low", None, "VN"))
        e = attribute(dict(title="Postpartum care trends", url="https://www.dn.se/x"), bing)
        self.assertEqual((e["country"], e["country_basis"]), ("SE", "domain"))

    def test_several_search_markets_leave_the_country_unknown(self):
        # 25/11: found by Bing in 8 markets; the stored search_market (last search) must not pick one of them
        many = {f"D13-{m}": {"mode": "bing_news", "market": m} for m in ("CA", "IN", "KE", "US")}
        f = attribute(dict(title="Who can use postpartum care services?", url="https://note.com/x", search_market="KE"), many)
        self.assertEqual((f["country"], f["country_basis"], f["market_country"]), (None, "unknown", None))

    def test_v2_names_and_ambiguous_words(self):
        self.assertEqual(mentions("Chị Nga kể chuyện ở cữ"), [])
        self.assertEqual(mentions("Mẹ bỉm ở Úc thuê doula"), ["AU"])
        self.assertEqual(mentions("послеродовой уход в России"), ["RU"])
        self.assertEqual(mentions("인도네시아 산후조리"), [])
        self.assertEqual(mentions("Babinje u Hrvatskoj"), ["HR"])
        self.assertEqual(mentions("Mutterschaft in der Schweiz"), ["CH"])
        self.assertEqual(mentions("UAE and us"), ["AE"])


class PlatformCountryTests(unittest.TestCase):
    def test_platform_region_beats_search_market(self):
        self.assertEqual(attribute(dict(title="Video", url="https://www.tiktok.com/video/1", video_region="VN"), {})["country_basis"], "platform")
        self.assertEqual(attribute(dict(title="Tin", url="https://www.msn.com/a", search_market="KR"), {})["country"], "KR")
        self.assertEqual(attribute(dict(title="Tin", url="https://www.msn.com/a", search_market="KR"), {})["country_basis"], "search_market")


if __name__ == "__main__":
    unittest.main()


def test_secondary_dimension_only_when_jev_is_torn():
    import screen
    a = dict(dim_services=0.9, dim_demand=0.85, dim_products=0.1, dim_market=0.2)
    assert screen.dimension(a) == "services" and screen.dimension_alt(a) == "demand"
    assert screen.dimension_alt(dict(a, dim_demand=0.7)) is None      # margin 0.2
    assert screen.dimension_alt(dict(a, dim_services=0.45, dim_demand=0.4)) is None  # under the floor


def test_secondary_dimension_only_when_jev_is_torn():
    import screen
    a = dict(dim_services=0.9, dim_demand=0.85, dim_products=0.1, dim_market=0.2)
    assert screen.dimension(a) == "services" and screen.dimension_alt(a) == "demand"
    assert screen.dimension_alt(dict(a, dim_demand=0.7)) is None      # margin 0.2
    assert screen.dimension_alt(dict(a, dim_services=0.45, dim_demand=0.4)) is None  # under the floor
