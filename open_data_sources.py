"""Free official open-data routes added 18/11/2026 (no key, documented APIs).

  clinicaltrials   ClinicalTrials.gov API v2: newly posted studies (new interventions, care models, products in trial)
                   https://clinicaltrials.gov/data-api/api  · US government data, public domain
  openfda_510k     openFDA device 510(k) clearances (breast pumps and other postpartum devices cleared for sale)
                   https://open.fda.gov/apis/device/510k/  · no key: 240 requests/minute, 1,000/day
  federal_register Federal Register API: US rules, notices and proposed rules
                   https://www.federalregister.gov/developers/documentation/api/v1  · public domain
  medrxiv          medRxiv details API: health-science preprints by posting date, filtered here by the topic lexicon
                   https://api.biorxiv.org/  · metadata free to use; each preprint carries its own licence

Each returns collector rows; collect.py applies the record contract and stores them like any other route.
"""
import json
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlencode

from countries import mentions
from relevance import STRONG

OPEN_MODES = {"clinicaltrials", "openfda_510k", "federal_register", "medrxiv"}


def clinicaltrials_rows(payload):
    rows = []
    for study in payload.get("studies", []):
        protocol = study.get("protocolSection", {})
        ident = protocol.get("identificationModule", {})
        status = protocol.get("statusModule", {})
        nct = ident.get("nctId")
        if not nct or not ident.get("briefTitle"):
            continue
        countries = sorted({loc.get("country") for loc in protocol.get("contactsLocationsModule", {}).get("locations", [])
                            if loc.get("country")})
        sponsor = protocol.get("sponsorCollaboratorsModule", {}).get("leadSponsor", {}).get("name")
        codes = mentions("; ".join(countries))
        rows.append(dict(url=f"https://clinicaltrials.gov/study/{nct}", title=" ".join(ident["briefTitle"].split()),
                         kind="research", research_type="clinical_trial", native_id=nct,
                         published_at=(status.get("studyFirstPostDateStruct") or {}).get("date"),
                         date_basis="registry_first_posted",
                         trial_status=status.get("overallStatus"), sponsor=sponsor, trial_countries=countries,
                         # A single-country trial is about that country (used as country_basis "affiliation").
                         affiliation_country=codes[0] if len(codes) == 1 else None,
                         evidence_excerpt=" ".join((protocol.get("descriptionModule", {}).get("briefSummary") or "").split())[:3000],
                         text_scope="abstract"))
    return rows


def openfda_rows(payload):
    rows = []
    for item in payload.get("results", []):
        number = item.get("k_number")
        if not number:
            continue
        name = " ".join((item.get("device_name") or "").split()).title()
        applicant = item.get("applicant") or ""
        rows.append(dict(url=f"https://www.accessdata.fda.gov/scripts/cdrh/cfdocs/cfpmn/pmn.cfm?ID={number}",
                         title=f"FDA 510(k) {number}: {name} ({applicant})"[:300], kind="announcement",
                         regulatory="fda_510k", native_id=number, published_at=_fda_date(item.get("decision_date")),
                         date_basis="regulatory_decision", applicant=applicant, product_code=item.get("product_code"),
                         publisher_country=item.get("country_code") or None))
    return rows


def _fda_date(value):
    value = str(value or "")
    return f"{value[:4]}-{value[4:6]}-{value[6:8]}" if len(value) == 8 and value.isdigit() else (value or None)


def federal_register_rows(payload):
    rows = []
    for doc in payload.get("results", []):
        if not doc.get("html_url") or not doc.get("title"):
            continue
        rows.append(dict(url=doc["html_url"], title=" ".join(doc["title"].split()), kind="policy_candidate",
                         native_id=doc.get("document_number"), published_at=doc.get("publication_date"),
                         date_basis="official_publication", document_type=doc.get("type"),
                         agencies=[a.get("name") for a in doc.get("agencies") or [] if a.get("name")],
                         evidence_excerpt=" ".join((doc.get("abstract") or "").split())[:3000], text_scope="abstract"))
    return rows


def medrxiv_rows(payload):
    rows = []
    for item in payload.get("collection", []):
        title, abstract = " ".join((item.get("title") or "").split()), " ".join((item.get("abstract") or "").split())
        if not item.get("doi") or not STRONG.search(f"{title}\n{abstract[:400]}"):
            continue  # the API lists every preprint of the day; keep only postpartum ones (same lexicon as relevance)
        rows.append(dict(url=f"https://doi.org/{item['doi']}", title=title, kind="research", research_type="preprint",
                         doi=item["doi"].lower(), published_at=item.get("date"), date_basis="preprint_posted",
                         journal="medRxiv", evidence_excerpt=abstract[:3000], text_scope="abstract",
                         license=item.get("license")))
    return list({row["doi"]: row for row in rows}.values())


def collect_open(source, days, limit, fetch):
    start = (datetime.now(timezone.utc) - timedelta(days=days)).date()
    end = datetime.now(timezone.utc).date()
    if source.get("window"):
        start, end = source["window"][0].date(), (source["window"][1] - timedelta(days=1)).date()
    mode = source["mode"]
    if mode == "clinicaltrials":
        query = urlencode({"query.term": source["query"], "pageSize": min(limit, 100), "sort": "StudyFirstPostDate:desc",
                           "filter.advanced": f"AREA[StudyFirstPostDate]RANGE[{start},{end}]"})
        return clinicaltrials_rows(json.loads(fetch("https://clinicaltrials.gov/api/v2/studies?" + query, timeout=40)))[:limit]
    if mode == "openfda_510k":
        search = quote(f"({source['search']})+AND+decision_date:[{start:%Y%m%d}+TO+{end:%Y%m%d}]", safe='+:()[]"')
        try:
            text = fetch(f"https://api.fda.gov/device/510k.json?search={search}&limit={min(limit, 100)}", timeout=40)
        except Exception as exc:  # openFDA answers "no matches" with HTTP 404
            if getattr(exc, "code", None) == 404:
                return []
            raise
        return openfda_rows(json.loads(text))[:limit]
    if mode == "federal_register":
        query = urlencode({"conditions[term]": source["query"], "conditions[publication_date][gte]": str(start),
                           "conditions[publication_date][lte]": str(end), "per_page": min(limit, 100), "order": "newest"})
        return federal_register_rows(json.loads(fetch("https://www.federalregister.gov/api/v1/documents.json?" + query,
                                                      timeout=40)))[:limit]
    if mode == "medrxiv":
        rows, cursor = [], 0
        while cursor < source.get("max_scan", 3000):
            payload = json.loads(fetch(f"https://api.biorxiv.org/details/medrxiv/{start}/{end}/{cursor}", timeout=60))
            rows += medrxiv_rows(payload)
            batch = len(payload.get("collection", []))  # the API pages 30 records at a time
            total = int(((payload.get("messages") or [{}])[0]).get("total") or 0)
            cursor += batch
            if not batch or cursor >= total:
                break
            time.sleep(1)
        return rows[:limit]
    raise ValueError(f"unsupported open-data mode: {mode}")
