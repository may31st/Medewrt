import unittest


from open_data_sources import clinicaltrials_rows, federal_register_rows, medrxiv_rows, openfda_rows
from relevance import gate


class OpenDataTest(unittest.TestCase):
    def test_clinicaltrials_single_country_and_summary(self):
        rows = clinicaltrials_rows({"studies": [{"protocolSection": {
            "identificationModule": {"nctId": "NCT1", "briefTitle": "Postpartum  pelvic floor rehab"},
            "statusModule": {"studyFirstPostDateStruct": {"date": "2026-11-10"}, "overallStatus": "RECRUITING"},
            "descriptionModule": {"briefSummary": "A trial of postpartum care."},
            "contactsLocationsModule": {"locations": [{"country": "Turkey"}, {"country": "Türkiye"}]}}}]})
        row = rows[0]
        self.assertEqual((row["url"], row["published_at"], row["text_scope"]), ("https://clinicaltrials.gov/study/NCT1", "2026-11-10", "abstract"))
        self.assertEqual(row["title"], "Postpartum pelvic floor rehab")
        self.assertEqual(row["affiliation_country"], "TR")

    def test_openfda_date_and_link(self):
        row = openfda_rows({"results": [{"k_number": "K262125", "device_name": "VENUS BREAST PUMP", "applicant": "Acme",
                                         "decision_date": "20261105", "country_code": "TW"}]})[0]
        self.assertEqual((row["published_at"], row["publisher_country"]), ("2026-11-05", "TW"))
        self.assertTrue(row["url"].endswith("ID=K262125"))

    def test_federal_register_and_medrxiv_filter(self):
        self.assertEqual(federal_register_rows({"results": [{"html_url": "https://fr/x", "title": "Rule", "publication_date": "2026-11-01"}]})[0]["kind"], "policy_candidate")
        rows = medrxiv_rows({"collection": [
            {"doi": "10.1101/A", "title": "Postpartum readmission prediction", "abstract": "", "date": "2026-11-01"},
            {"doi": "10.1101/B", "title": "Cardiac imaging in adults", "abstract": "", "date": "2026-11-01"}]})
        self.assertEqual([r["doi"] for r in rows], ["10.1101/a"])

    def test_relevance_gate(self):
        kept, dropped = gate([dict(title="Postpartum care centre"), dict(title="Football")], "medium")
        self.assertEqual((len(kept), dropped), (1, 1))


if __name__ == "__main__":
    unittest.main()


class StreamTest(unittest.TestCase):
    def test_research_cap_keeps_best_and_moves_rest_aside(self):
        from streams import cap_research
        market = [dict(url=f"m{i}", kind="article") for i in range(6)]
        research = [dict(url="r-low", kind="research", relevance_hint="low"),
                    dict(url="r-high", kind="research", relevance_hint="high", evidence_excerpt="abstract"),
                    dict(url="r-med", kind="research", relevance_hint="medium")]
        kept, extra = cap_research(market + research, 0.25)
        self.assertEqual([r["url"] for r in kept if r["kind"] == "research"], ["r-high", "r-med"])  # 2 / 8 = 25%
        self.assertEqual([r["url"] for r in extra], ["r-low"])
        self.assertEqual(cap_research(market + research, 1.0)[1], [])
