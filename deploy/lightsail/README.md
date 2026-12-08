# Triển khai trên Ubuntu (AWS Lightsail)

Cấu hình đang chạy: Ubuntu 24.04 (systemd 255), Python 3.12, mã đặt ở `/home/ubuntu/medireport`, venv ở `/home/ubuntu/medireport-venv`.

## Thành phần

| File | Vai trò |
|---|---|
| `medireport.service` | Dashboard. Chỉ nghe trên `127.0.0.1:8768`, tự khởi động lại khi lỗi. |
| `medireport-cutoff.service` + `.timer` | Thứ Hai 06:00 giờ Việt Nam: thu thập, chốt tuần, dựng báo cáo. |
| `medireport-report.service` + `.timer` | Thứ Hai 09:30: gửi email, chỉ khi tuần đã được chốt. Luôn chạy sau lượt chốt. |
| `medireport-digests.service` + `.timer` | 15 phút một lần: gửi các Lịch riêng đã đến giờ (mỗi lịch tối đa một lần mỗi kỳ). Link trong email lấy tên miền từ `BC53_DASHBOARD_OAUTH_REDIRECT_URI`. |
| `medireport-midweek.service` + `.timer` | Thứ Năm 06:00: chạy lại các tuyến Apify có `"midweek": true` (Naver, Instagram, Facebook). Không chốt, không dựng. Mỗi tuyến tự bỏ qua nếu tiền còn lại không đủ cho các lượt thứ Hai còn lại trong chu kỳ Apify. Chưa cài trên máy chủ (01/12/2026). |
| `medireport-watch.service` + `.timer` | Lịch theo dõi, thứ Hai và thứ Năm 06:00. Unit trong repo dùng khóa riêng `data/watch-linux.lock`. Đọc website, Facebook và TikTok, lưu dữ liệu vào `data/watch.sqlite3`. Cờ `--send-report` dựng báo cáo và gửi cho các địa chỉ đang bật trong Kho tài khoản khi có tin qua sàng lọc. |
| `Caddyfile.example` | HTTPS, nén, chặn POST khác nguồn, chuyển tiếp tới dashboard. |

Các timer có `Persistent=true` để chạy bù khi máy khởi động lại. Cut-off, báo cáo tuần, giữa tuần và Lịch riêng dùng khóa `data/weekly-linux.lock`. Lịch theo dõi có thể chạy cùng lúc. Khi hai lịch dùng cùng tài khoản Apify, mỗi lượt kiểm ngân sách và chạy actor lấy cùng khóa tài khoản.

## Cài lần đầu

```bash
python3.12 -m venv ~/medireport-venv
~/medireport-venv/bin/pip install -r ~/medireport/requirements.txt
~/medireport-venv/bin/python -m playwright install --with-deps chromium
cp ~/medireport/.env.example ~/medireport/.env && chmod 600 ~/medireport/.env   # điền khóa
cd ~/medireport && ~/medireport-venv/bin/python -X utf8 -B src/dashboard_auth.py set-admin-password

sudo install -m 644 deploy/lightsail/medireport*.service deploy/lightsail/medireport*.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now medireport.service medireport-cutoff.timer medireport-report.timer medireport-digests.timer
```

Caddy: chép `Caddyfile.example` vào `/etc/caddy/Caddyfile`, thay tên miền rồi chạy `sudo systemctl reload caddy`. Khi dashboard chạy trên tên miền, đặt `BC53_DASHBOARD_OAUTH_REDIRECT_URI=https://<tên miền>/auth/google/callback` trong `.env` để dùng đăng nhập Google.

## Cập nhật mã

1. Sao lưu file sắp thay vào `data/backup/`.
2. Chép mã mới lên máy chủ.
3. Nếu file unit đổi, cài lại unit và chạy `sudo systemctl daemon-reload`.
4. Chạy `sudo systemctl restart medireport.service`. Các timer không cần khởi động lại.
5. Kiểm tra lại:
   - `systemctl list-timers 'medireport-*'`
   - `curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8768/`

Không dựng lại hoặc gửi lại tuần đã phát hành khi chủ dự án chưa xác nhận.

Báo cáo Lịch theo dõi lưu riêng trong `reports/watch/<mã-lượt>/`, gồm dữ liệu chốt, quyết định sàng lọc, `manifest.json`, `QuanTam.eml` và Excel theo mẫu `Lịch theo dõi_Kỳ 30.11–06.12.2026.xlsx`. Luồng dựng dùng Jev/Luna, xếp hạng SJF và mẫu Excel của báo cáo tuần. Lịch theo dõi tắt sàn hữu ích 1,7. Để dựng bản xem trước từ một lượt đã hoàn tất, dùng `python -X utf8 -B src/watch_report.py build <mã-lượt>`. Lệnh `send <mã-lượt>` dùng đúng bản đã dựng, bỏ qua địa chỉ đã gửi thành công hoặc có trạng thái gửi chưa xác định. Dùng lệnh gửi khi chủ dự án duyệt.

## Kiểm tra nhanh

```bash
systemctl status medireport.service --no-pager
journalctl -u medireport-cutoff.service -n 50 --no-pager
tail -n 50 ~/medireport/data/logs/weekly-$(date +%F).log
```

## PostgreSQL (từ 08/12/2026)

- PostgreSQL 16 của Ubuntu, cụm `16/main`, chỉ nghe `localhost`; cấu hình bộ nhớ nhỏ ở
  `/etc/postgresql/16/main/conf.d/medireport.conf` (bản trong repo: `deploy/lightsail/postgres/postgresql.conf`).
- Database `medireport` (chạy thật) và `medireport_shadow` (chạy bóng), vai trò `medireport`, collation `C.UTF-8`
  (thứ tự chữ như SQLite, X18). Tiện ích `vector`, `unaccent`, `pg_trgm` do `postgres` tạo trước migration.
- `.env`: `MEDIREPORT_DB=postgres`, `MEDIREPORT_DATABASE_URL`, `MEDIREPORT_SHADOW_URL` (không in, không commit).
- Schema: `python -X utf8 -B src/migrate.py status|apply`. Miền và schema: `src/store.py` (`FILES`, `SCHEMAS`).
- Mọi unit `medireport*` có drop-in `postgres.conf` (chạy sau `postgresql@16-main`).
- Sao lưu: `medireport-pgdump.timer` 03:30 hằng ngày, `pg_dump -Fc` vào `data/backup/pg/`, giữ 7 bản
  (`deploy/lightsail/postgres/pg_backup.sh`, mật khẩu ở `~/.pgpass`). Khôi phục:
  `pg_restore --clean --if-exists -h 127.0.0.1 -U medireport -d medireport <file>`.
- File SQLite cũ trong `data/` để chỉ đọc (mốc 08/12 15:04). Quay lại SQLite giữ dữ liệu mới:
  `python -X utf8 -B src/sqlite_to_pg.py dump <miền> --data-dir <thư mục trống>` cho từng miền
  (`app delivery collection kite watch review kite-history`), đổi file vào `data/`, xóa dòng `MEDIREPORT_DB` khỏi `.env`,
  khởi động lại `medireport.service`.
- So dashboard hai backend: `PYTHONPATH=src python -X utf8 -B src/pg_parity.py run|diff`.
