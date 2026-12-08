#!/usr/bin/env bash
# MediReport · sao lưu PostgreSQL hằng ngày (giai đoạn G, 08/12/2026): pg_dump dạng custom, giữ 7 bản mới nhất.
# Chạy bằng medireport-pgdump.timer. Mật khẩu lấy từ ~/.pgpass (chmod 600, dựng từ MEDIREPORT_DATABASE_URL của .env
# lúc cài), không nằm trên dòng lệnh. Khôi phục: pg_restore --clean --if-exists -d medireport <file>.
set -euo pipefail
root=/home/ubuntu/medireport
out="$root/data/backup/pg"
mkdir -p "$out"
stamp=$(TZ=Asia/Ho_Chi_Minh date +%Y-%m-%dT%H%M)
tmp="$out/.medireport-$stamp.dump.part"
pg_dump --host=127.0.0.1 --username=medireport --no-password --format=custom --compress=6 --file="$tmp" medireport
pg_restore --list "$tmp" >/dev/null  # bản hỏng thì dừng, không xoay vòng
mv -f -- "$tmp" "$out/medireport-$stamp.dump"
ls -1t "$out"/medireport-*.dump | tail -n +8 | xargs -r rm -f --
ls -l "$out" | tail -n +2 | awk '{print $5, $9}'
