# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

- **Project owner (operator):** reads the weekly report and also runs the system: checks that sources and collection are healthy, watches cost and schedules, and runs collection, report builds and email sends by hand when needed.
- **Business team (readers):** a company that sells confinement ("ở cữ") and postpartum care services. They read the week's top stories, trends by country and topic, and the reasons behind each story. Storage and System pages are mainly for the owner.

## Product Purpose

BC53 / MediNewsReport is a weekly market-intelligence report on confinement and postpartum care worldwide. Each week the system collects posts and articles from about 580 routes in 27 languages (search engines, newsletters and websites, social networks and communities, periodic web crawls). It screens them for scope with Jev and Luna, ranks them, drafts Vietnamese titles and summaries, and sends an Excel file plus an email on Monday at 10:00.

The dashboard is the place to read that report and to see how it was produced. Success means a reader can see the latest week's conclusions in one look, and trace every number and conclusion back to its evidence: the story, the source link, the model scores and the run files.

## Positioning

Every story and number has a traceable source: the decisions, manifest and Excel files of each weekly run, the collection log, and the original links. The dashboard never shows a claim without the data behind it.

## Operating Context

- It runs locally (`dashboard_server.py`, loopback only, port 8768), with a Python standard-library HTTP server.
- Data on disk:
  - weekly reports: `reports/weekly/<monday>/` holds `manifest.json`, `decisions.json`, `BC53.xlsx` and `BC53.eml`;
  - rebuilt history weeks are in `reports/history-v3/` and `reports/backcut-v3/`;
  - the item store is `data/items.jsonl`, with weekly snapshots in `data/weekly/`;
  - the collection log is `data/collection.sqlite3` (tables `runs`, `sightings`, `items`, `revisions`);
  - delivery data is `data/delivery.sqlite3` (recipients and send attempts);
  - the route registry is `sources.json`, and route health is in `data/route_health.json`;
  - run logs are in `data/logs/`.
- Windows scheduled tasks:
  - "BC53 weekly cut-off" runs Monday 09:00 (collect and freeze the snapshot);
  - "BC53 weekly report" runs Monday 10:00 (build and send);
  - one-time tasks also exist.
- Content language:
  - stories and UI copy are in Vietnamese; original-language titles are kept;
  - sidebar group and item names, breadcrumbs, and page titles are in Vietnamese.

## Capabilities and Constraints

- Scopes: "Ở cữ" (confinement) and "Chăm sóc sau sinh" (postpartum care), plus 6 exclusions.
- Dimensions: Dịch vụ mới, Nhu cầu khách hàng, Sản phẩm & công nghệ, Thị trường & chuyên môn.
- Source groups: Search engine, Newsletter & website, Mạng xã hội & cộng đồng, Web crawl định kỳ.
- Official ranking R2F (v3). Rankings RD and RA are recorded in parallel for comparison from 23/11/2026.
- Manual runs from the dashboard are allowed: collection and report builds. An email send must go through a confirmation that names the week and the recipients.
- The Accounts page manages Gmail recipients only. Service credentials (Apify, X, Langfuse, Jev, Luna) never appear in the dashboard.
- Authors are de-identified, and YouTube data is refreshed or deleted within 30 days.

## Evidence on Hand

- Two official weekly runs: 2026-11-02 and 2026-11-09.
- Eleven rebuilt weeks for history: March–April 2026, plus 26/10–09/11.
- The delivery database holds no sends yet. The first scheduled send is 20/11/2026.
- No invented figures, testimonials or benchmarks.

## Product Principles

1. Latest week first; overall, weekly and monthly views are opt-in.
2. Every number links to its evidence (story list, source link, run file).
3. Readers see conclusions; the owner sees the machinery one level deeper.
4. Honest states: empty, missing and estimated data are labelled as such, never filled in.
5. Actions with outside effects (sending email) always ask first.

## Accessibility & Inclusion

Aim for WCAG 2.1 AA. Do not rely on colour alone in charts (use labels or patterns). Charts have a text alternative. Light and dark themes keep the same colour meaning.
