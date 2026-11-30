# Web crawl theo thi truong - 12/11/2026

| Ma | Thi truong | Pham vi | Nguon | Dieu khoan | Trang thai | Kiem tra |
|---|---|---|---|---|---|---|
| W01 | VN | confinement | [Nguon](https://www.vinmec.com/vie/san-pham-dich-vu/vinnest-dich-vu-o-cu-toan-dien) | - | metadata_allowed | Two successful runs; second run added zero. Heading fingerprint only. |
| W02 | VN | confinement | [Nguon](https://casademother.com/packages) | - | metadata_allowed | Two successful runs; second run added zero. Heading fingerprint only. |
| W03 | VN | postpartum_care | [Nguon](https://carewithlove.com.vn/dich-vu/cham-soc-phuc-hoi-sau-sinh) | - | metadata_allowed | Two successful runs; second run added zero. Heading fingerprint only. |
| W04 | VN | postpartum_care | [Nguon](https://navicare.com.vn/gia-cham-soc-me-sau-sinh-tai-nha/) | - | metadata_allowed | Two successful runs; second run added zero. Heading fingerprint only. |
| WEB-vn-moh | VN | postpartum_care | [Nguon](https://mch.moh.gov.vn/pho-bien-kien-thuc/huong-dan-trien-khai-tuan-le-lam-me-an-toan-nam-2025.html) | - | metadata_allowed | Windows HTTPS verified; baseline metadata only. |
| WEB-uk-care-continuity | GB | postpartum_care | [Nguon](https://www.gov.uk/government/publications/care-continuity-between-midwifery-and-health-visiting-services) | [Link](https://www.gov.uk/help/terms-conditions) | metadata_allowed | Probe OK (1 baseline); title, URL and heading fingerprint only. |
| WEB-uk-healthy-child | GB | postpartum_care | [Nguon](https://www.gov.uk/government/publications/delivery-of-the-healthy-child-programme/part-2-health-visiting-ages-0-to-5) | [Link](https://www.gov.uk/help/terms-conditions) | metadata_allowed | Probe OK (1 baseline); title, URL and heading fingerprint only. |
| W33 | US | postpartum_care | [Nguon](https://www.cdc.gov/breastfeeding-data/mpinc/index.html) | [Link](https://www.cdc.gov/other/agencymaterials.html) | pending | HTTP Error 403: Forbidden |
| WEB-au-breastfeeding | AU | postpartum_care | [Nguon](https://www.health.gov.au/topics/pregnancy-birth-and-baby/breastfeeding-infant-nutrition) | [Link](https://www.health.gov.au/using-our-websites/copyright) | pending | web request failed (000) |
| WEB-au-maternity | AU | postpartum_care | [Nguon](https://www.health.gov.au/topics/pregnancy-birth-and-baby/birth-and-maternity-services) | [Link](https://www.health.gov.au/using-our-websites/copyright) | pending | web request failed (000) |
| WEB-ca-postpartum | CA | postpartum_care | [Nguon](https://www.canada.ca/en/public-health/services/maternity-newborn-care-guidelines.html) | [Link](https://www.canada.ca/en/canadian-heritage/services/crown-copyright-request.html) | pending | The read operation timed out |
| WEB-sg-healthhub | SG | confinement | [Nguon](https://www.healthhub.sg/well-being-and-lifestyle/pregnancy-and-infant-health/pregnancy-first-days-of-our-lives-with-baby) | [Link](https://www.healthhub.sg/terms-and-conditions) | restricted | HealthHub explicitly prohibits scraping. |

Existing active sources: F12 and WEB-cfa-confinement-facilities (Japan), WEB-fda-breast-pumps (US).
Baseline records are for monitoring only, not weekly news.

Taiwan direct CSV checked from official catalogue. The national download timed out; see the source URL in the dataset page https://data.gov.tw/en/datasets/115950.
Kaohsiung official CSV also timed out: https://data.kcg.gov.tw/File/DirectDownload/4baed606-a352-4692-9f44-4d57ec12835e

Playwright (Edge headless): Canada and Taiwan catalogue pages HTTP 200. Australia HTTP/2 protocol error.
- W22: pending. HTTP Error 500: 
- WEB-tw-kaohsiung: pending. HTTP Error 500: 

Taiwan robots.txt returns HTTP 500 through Playwright. Keep automatic collection pending.
Playwright technical probe OK: 1 baseline candidate; reuse review pending.

Canada: baseline enabled after successful Playwright extraction. Added 1, changed 0.
