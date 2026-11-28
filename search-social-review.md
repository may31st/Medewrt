# Search and social collection - 2026-11-12

- GOV.UK Search: 5 policy candidates in a 90-day backfill. Filter uses public_timestamp; published_at stays null. Source: https://docs.publishing.service.gov.uk/repos/search-api/using-the-search-api.html
- Mastodon: 30 unique records after backfill, breakdown {'post': 28, 'comment': 2}. Public non-sensitive statuses only, stored as ID, canonical URL, date, language, parent ID if present and content fingerprint. The hashtag API is instance-scoped. Public context requests are bounded to two parents per tag and only direct replies in the window are retained. No post text is retained.
- A second backfill with the same options added zero in both groups. The existing schedule uses the normal 14-day window.
- The confinement hashtag returned zero. Current results do not establish Vietnam coverage or market representativeness.

| Source or tool | Live result / evidence | Remaining action |
|---|---|---|
| GDELT | HTTP 429 | Wait for quota recovery or an authorized route. |
| Bluesky | Public searchPosts HTTP 403 | Confirm authorized endpoint before integration. |
| TikTok-Api | GitHub v7.3.3, 2026-04-01. Unofficial; repo example uses browser session ms_token. | No authorized live session or commercial TikTok data route. No throughput or relevance benchmark. TikTok Research Tools exclude commercial users. |
| Scweet | PyPI 5.8.2, 2026-10-22. Self-hosted path requires an X auth cookie and undocumented endpoints. | No authorized live session or official X bearer token. No throughput or relevance benchmark. Prefer official Recent Search after app access. |
| Brave, NAVER News and NAVER Cafe | No app keys configured | Validate quota, retention and scope before enabling. |
| J-STAGE, Sogou, Baidu, Google | No verified adapter in this iteration | Use documented search API or approved data provider. |
| Reddit, YouTube, Meta, Douyin, Xiaohongshu, Mamari | No live authorized connector for this project | Confirm permissions and available comments endpoints before collecting. |

Release evidence: https://github.com/davidteather/TikTok-Api/releases/tag/v7.3.3 and https://pypi.org/project/Scweet/5.8.2/
