# Triển khai trên Ubuntu (AWS Lightsail)

Cấu hình đang chạy: Ubuntu 24.04 (systemd 255), Python 3.12, mã đặt ở `/home/ubuntu/medireport`, venv ở `/home/ubuntu/medireport-venv`.

## Thành phần

| File | Vai trò |
|---|---|
| `medireport.service` | Dashboard. Chỉ nghe trên `127.0.0.1:8768`, tự khởi động lại khi lỗi. |
| `medireport-cutoff.service` + `.timer` | Thứ Hai 06:00 giờ Việt Nam: thu thập, chốt tuần, dựng báo cáo. |
| `medireport-report.service` + `.timer` | Thứ Hai 09:30: gửi email, chỉ khi tuần đã được chốt. Luôn chạy sau lượt chốt. |
| `medireport-digests.service` + `.timer` | 15 phút một lần: gửi các lịch cá nhân đã đến giờ (mỗi lịch tối đa một lần mỗi kỳ). Link trong email lấy tên miền từ `BC53_DASHBOARD_OAUTH_REDIRECT_URI`. |
| `medireport-midweek.service` + `.timer` | Thứ Năm 06:00: chạy lại các tuyến Apify có `"midweek": true` (Naver, Instagram, Facebook). Không chốt, không dựng. Mỗi tuyến tự bỏ qua nếu tiền còn lại không đủ cho các lượt thứ Hai còn lại trong chu kỳ Apify. Chưa cài trên máy chủ (01/12/2026). |
| `Caddyfile.example` | HTTPS, nén, chặn POST khác nguồn, chuyển tiếp tới dashboard. |

Các timer có `Persistent=true`: lượt bị lỡ vì máy tắt sẽ chạy bù khi máy khởi động lại. Các lượt dùng chung khóa `data/weekly-linux.lock`.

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

## Kiểm tra nhanh

```bash
systemctl status medireport.service --no-pager
journalctl -u medireport-cutoff.service -n 50 --no-pager
tail -n 50 ~/medireport/data/logs/weekly-$(date +%F).log
```
