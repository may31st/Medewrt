-- 0001 · Schema theo miền và tiện ích (giai đoạn C, 03/12/2026).
-- collection: thu thập · delivery: gửi thư · app: đăng nhập, đăng ký · kite: chatbot (tin, vector, cache, lịch sử).
-- vector, unaccent, pg_trgm dùng cho Kite ở giai đoạn E; tạo sẵn để mọi môi trường có cùng tiện ích.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS unaccent;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE SCHEMA IF NOT EXISTS collection;
CREATE SCHEMA IF NOT EXISTS delivery;
CREATE SCHEMA IF NOT EXISTS app;
CREATE SCHEMA IF NOT EXISTS kite;
