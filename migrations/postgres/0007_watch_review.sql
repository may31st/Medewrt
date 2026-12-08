-- 0007 · Theo dõi đối thủ (watch.sqlite3, 04/12) và duyệt cờ của Kiểm tra (story_review.sqlite3, 06/12), 08/12/2026.
-- Cột và kiểu giữ như DDL SQLite của watchlist.SCHEMA và story_review.SCHEMA; thời gian vẫn là chữ ISO (X7).
CREATE SCHEMA IF NOT EXISTS watch;
CREATE SCHEMA IF NOT EXISTS review;
CREATE TABLE watch.watch_targets (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, aliases TEXT NOT NULL, country TEXT NOT NULL, scopes TEXT NOT NULL,
    note TEXT NOT NULL, active INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE watch.watch_links (
    id TEXT PRIMARY KEY, target_id TEXT NOT NULL REFERENCES watch.watch_targets(id) ON DELETE CASCADE,
    url TEXT NOT NULL, kind TEXT NOT NULL, role TEXT NOT NULL, level TEXT NOT NULL, reason TEXT NOT NULL,
    failures INTEGER NOT NULL, last_checked TEXT, created_at TEXT NOT NULL, UNIQUE(target_id, url)
);
CREATE TABLE watch.watch_snapshots (
    link_id TEXT NOT NULL REFERENCES watch.watch_links(id) ON DELETE CASCADE, fetched_at TEXT NOT NULL,
    digest TEXT NOT NULL, content TEXT NOT NULL, PRIMARY KEY(link_id, fetched_at)
);
CREATE TABLE watch.watch_events (
    id TEXT PRIMARY KEY, target_id TEXT NOT NULL REFERENCES watch.watch_targets(id) ON DELETE CASCADE,
    link_id TEXT, kind TEXT NOT NULL, title TEXT NOT NULL, before TEXT NOT NULL, after TEXT NOT NULL,
    url TEXT NOT NULL, detected_at TEXT NOT NULL, run_id TEXT, seq INTEGER
);
CREATE INDEX watch_events_time ON watch.watch_events(detected_at);
CREATE TABLE watch.watch_event_publications (
    event_id TEXT PRIMARY KEY REFERENCES watch.watch_events(id) ON DELETE CASCADE,
    published_at TEXT NOT NULL
);
CREATE TABLE watch.watch_runs (
    id TEXT PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT, status TEXT NOT NULL, summary TEXT NOT NULL
);
CREATE TABLE review.flag_reviews (
    week TEXT NOT NULL, version TEXT NOT NULL, story_id TEXT NOT NULL, flag_id TEXT NOT NULL,
    revision INTEGER NOT NULL, action TEXT NOT NULL, actor TEXT NOT NULL, decided_at TEXT NOT NULL,
    note TEXT NOT NULL, correction TEXT NOT NULL,
    PRIMARY KEY (week, version, story_id, flag_id, revision)
);
