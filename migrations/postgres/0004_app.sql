-- 0004 · Miền ứng dụng: phiên đăng nhập (auth.sqlite3) và đăng ký nhận tin (subscriptions.sqlite3).
-- sessions.created/expires là giây Unix dạng số thực như SQLite REAL.
CREATE TABLE app.sessions (
    token_hash TEXT PRIMARY KEY, role TEXT NOT NULL, email TEXT, name TEXT, picture TEXT,
    created DOUBLE PRECISION NOT NULL, expires DOUBLE PRECISION NOT NULL
);
CREATE TABLE app.subscriptions (
    id TEXT PRIMARY KEY, owner_email TEXT NOT NULL, name TEXT NOT NULL, filters TEXT NOT NULL,
    weekday INTEGER NOT NULL, time TEXT NOT NULL, max_items INTEGER NOT NULL, send_empty INTEGER NOT NULL,
    active INTEGER NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX subscriptions_owner ON app.subscriptions(owner_email);
CREATE TABLE app.subscription_runs (
    sub_id TEXT NOT NULL REFERENCES app.subscriptions(id) ON DELETE CASCADE,
    period_key TEXT NOT NULL, matched INTEGER NOT NULL, items TEXT NOT NULL, status TEXT NOT NULL,
    batch_id TEXT, finished_at TEXT, PRIMARY KEY(sub_id, period_key)
);
CREATE TABLE app.subscription_items (
    sub_id TEXT NOT NULL REFERENCES app.subscriptions(id) ON DELETE CASCADE,
    item_id TEXT NOT NULL, PRIMARY KEY(sub_id, item_id)
);
CREATE TABLE app.digest_batches (
    id TEXT PRIMARY KEY, owner_email TEXT NOT NULL, status TEXT NOT NULL, attempt_day TEXT
);
