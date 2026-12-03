-- 0003 · Miền gửi thư: bảng giống delivery.sqlite3 (delivery.connect).
CREATE TABLE delivery.recipients (email TEXT PRIMARY KEY, enabled INTEGER NOT NULL);
CREATE TABLE delivery.deliveries (message_id TEXT PRIMARY KEY, sent_at TEXT NOT NULL);
CREATE TABLE delivery.send_attempts (
    run_id TEXT NOT NULL, email TEXT NOT NULL, state TEXT NOT NULL, PRIMARY KEY(run_id, email)
);
CREATE TABLE delivery.published_items (item_id TEXT PRIMARY KEY);
CREATE TABLE delivery.published_weeks (item_id TEXT NOT NULL, week TEXT NOT NULL, PRIMARY KEY(item_id, week));
