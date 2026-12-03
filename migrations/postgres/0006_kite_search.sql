-- 0006 · Kite trên PostgreSQL (giai đoạn E, 03/12/2026).
-- Tìm toàn văn: thay bảng ảo FTS5 (tokenize unicode61 remove_diacritics 2) bằng bảng kite.fts có cột tsvector sinh tự
-- động từ body, đã bỏ dấu (unaccent) và hạ chữ thường (cấu hình 'simple', không bỏ từ dừng, không lấy gốc từ).
-- chatbot.py vẫn ghi `insert into fts(id, body)` / `delete from fts` như với FTS5; chỉ câu MATCH đổi sang tsquery.
-- Vector giữ bytea (tính cosine đầy đủ trong numpy như SQLite): kho ~3.300 tin, kết quả trùng tuyệt đối hai backend.

-- unaccent() không IMMUTABLE (phụ thuộc search_path) nên không dùng thẳng trong cột sinh được; bọc lại với từ điển
-- ghi rõ schema thì kết quả cố định.
CREATE FUNCTION kite.f_unaccent(text) RETURNS text
    LANGUAGE sql IMMUTABLE PARALLEL SAFE STRICT
    AS $$ SELECT public.unaccent('public.unaccent'::regdictionary, $1) $$;

CREATE TABLE kite.fts (
    id TEXT PRIMARY KEY,
    body TEXT,
    tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple'::regconfig, kite.f_unaccent(coalesce(body, '')))) STORED
);
CREATE INDEX fts_tsv ON kite.fts USING gin (tsv);

-- Lịch sử Kite: admin dùng history.sqlite3, mỗi nhân viên một file history-staff/<sha256 email>.sqlite3. Trên PostgreSQL
-- tất cả chung một bảng; owner = 'admin' hoặc sha256 email (đúng tên file cũ). Bảng còn trống nên NOT NULL không mặc định.
ALTER TABLE kite.conversations ADD COLUMN owner TEXT NOT NULL;
CREATE INDEX conversations_owner ON kite.conversations(owner, updated_at);
