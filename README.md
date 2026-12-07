# Gia Đình Việt

Backend FastAPI (`apps/api`), cấu hình triển khai (`deploy/`). Thiết kế: `docs/superpowers/specs/2026-12-07-app-gia-dinh-design.md`.

## Chạy test ở máy

Cần Postgres 16 và Redis 7 thật (không dùng SQLite). Trên Mac:

```
brew install uv postgresql@16 redis
# Postgres cổng 5435, Redis cổng 6382 (Redis có thể đặt --requirepass nếu muốn)
createdb -h 127.0.0.1 -p 5435 -U postgres giadinh_test
```

Tạo `apps/api/.env.test` (đã nằm trong .gitignore):

```
TEST_DATABASE_URL=postgresql+asyncpg://postgres@127.0.0.1:5435/giadinh_test
TEST_REDIS_URL=redis://127.0.0.1:6382/0
```

Tên DB phải kết thúc bằng `_test`, nếu không conftest từ chối chạy. Rồi:

```
cd apps/api && uv sync && uv run pytest -q -W error
```

CI (`.github/workflows/api.yml`) chạy đúng lệnh này với service postgres:16 và redis:7.

## Triển khai (một VPS, Docker compose)

1. Cài docker, `age`, `rclone` trên server. Trỏ DNS `api.<miền>` và `admin.<miền>` về server.
2. `cd deploy && cp .env.example .env`, điền mọi giá trị (xem bảng dưới). `POSTGRES_PASSWORD` và `REDIS_PASSWORD` sinh bằng `openssl rand -hex 24` (được nhúng vào URL nên không được có `/`, `@`, `:`...). Mọi lệnh `docker compose` bên dưới chạy trong `deploy/`. Đặt file khoá APNs `.p8` trên server và ghi đường dẫn vào `APNS_KEY_FILE` (được mount chỉ-đọc vào api và worker).
3. Kiểm tra cấu hình (chạy trong `deploy/`): `docker compose config` (phải thoát mã 0). **Chưa chạy được trên máy dev (không có docker): chạy trên server.**
4. `mkdir -p admin-dist && docker compose up -d --build` (trong `deploy/`). Container `api` chạy `alembic upgrade head` rồi mới `uvicorn` (migration lỗi thì api không lên). `worker` chạy `python -m app.worker`.
5. Caddy tự cấp HTTPS (HSTS bật): `API_DOMAIN` chuyển tới api; `ADMIN_DOMAIN` phục vụ `/privacy`, `/terms`, `/support` từ `deploy/public` và bản build admin từ `deploy/admin-dist` (plan sau).
6. Tạo admin đầu tiên: `docker compose exec api python -m app.cli create-admin --email you@example.com` (hỏi mật khẩu; nếu email đã có thì chỉ nâng lên admin).

Mạng: Postgres chỉ publish `127.0.0.1:5432`; Redis không publish cổng nào (có `--requirepass`, `REDIS_URL` mang mật khẩu). Caddy có IP cố định `172.28.0.10` trong mạng compose; `TRUSTED_PROXIES` và `--forwarded-allow-ips` chỉ chứa IP đó, nên chỉ X-Forwarded-For do Caddy gắn mới được tin để lấy IP client. Cổng 80/443 do Caddy mở. Đừng mở thêm cổng nào khác trên firewall.

### Máy chủ đã có nginx (server .8)

Server .8 có nginx của máy giữ 80/443 và Postgres của máy ở 127.0.0.1:5432, nên không chạy Caddy:

1. Code ở `/opt/giadinhviet` (rsync từ repo). Trong `deploy/.env` thêm `TRUSTED_PROXY_IP=172.28.0.1` và `API_HOST_PORT=8320`.
2. `cd /opt/giadinhviet/deploy && docker compose -f docker-compose.yml -f docker-compose.host-nginx.yml up -d --build`.
3. `cp nginx/giadinhviet.conf /etc/nginx/sites-available/giadinhviet && ln -s ../sites-available/giadinhviet /etc/nginx/sites-enabled/ && nginx -t && systemctl reload nginx`, rồi `certbot --nginx -d giadinhviet.itmf.com.vn -d api.giadinhviet.itmf.com.vn`.
4. Chưa có SMTP thì đặt `APP_ENV=staging` trong `deploy/.env` (mã xác minh không được gửi đi); có SMTP rồi thì bỏ dòng đó (mặc định prod) và điền `EMAIL_PROVIDER=smtp`, `SMTP_*`.

### Biến môi trường (`deploy/.env`)

| Biến | Ghi chú |
|---|---|
| `API_DOMAIN`, `ADMIN_DOMAIN` | tên miền cho Caddy |
| `POSTGRES_PASSWORD`, `REDIS_PASSWORD` | compose dựng `DATABASE_URL` và `REDIS_URL` từ đây |
| `JWT_SECRET`, `OTP_SECRET` | >= 32 ký tự, không chứa `change-me`, khác nhau (prod từ chối nếu vi phạm) |
| `EMAIL_PROVIDER`, `SMTP_HOST/PORT/USER/PASSWORD`, `EMAIL_FROM` | prod từ chối `mock` |
| `EXPO_ACCESS_TOKEN` | push Expo |
| `APNS_KEY_FILE`, `APNS_KEY_ID`, `APNS_TEAM_ID`, `APNS_BUNDLE_ID`, `APNS_HOST` | Live Activity qua APNs |
| `AGE_RECIPIENT`, `BACKUP_REMOTE` | không để ở đây; đặt trong `deploy/backup.env` (xem Sao lưu) |

`ENV=prod`, `DATABASE_URL`, `REDIS_URL`, `TRUSTED_PROXIES`, `APNS_KEY_PATH` do compose đặt.

## Sao lưu

`deploy/backup.sh`: `pg_dump -Fc | age -r "$AGE_RECIPIENT"` ra `giadinh-YYYY-MM-DD.dump.age` trong `BACKUP_DIR` (mặc định `/var/backups/giadinh`), giữ 14 bản mới nhất ở máy, `rclone copy` lên `BACKUP_REMOTE` và xoá bản trên kho ngoài quá 14 ngày. Thiếu `AGE_RECIPIENT` hoặc `BACKUP_REMOTE` thì thoát mã khác 0. Khoá giải mã (age identity) giữ ngoài server; server chỉ có khoá công khai. Cấu hình `rclone` (remote) làm trước một lần bằng `rclone config`.

Kho ngoài có lưu phiên bản (vd Backblaze B2, S3 bật versioning): `rclone delete` chỉ ẩn file, bản cũ vẫn còn; phải đặt lifecycle rule trên bucket (vd B2 "Keep only the last version" / xoá bản ẩn sau 1 ngày) thì mới đúng cam kết xoá sau 14 ngày.

Cấu hình: `cp deploy/backup.env.example deploy/backup.env` rồi điền `AGE_RECIPIENT`, `BACKUP_REMOTE` (mỗi dòng `KEY=VALUE`, không nháy). `backup.sh` tự đọc file này bằng bộ đọc an toàn (không `source`, chỉ nhận AGE_RECIPIENT, BACKUP_REMOTE, BACKUP_DIR, KEEP), nên không đụng tới `deploy/.env` của compose.

Cron 02:30 giờ VN. Server đặt múi UTC thì 02:30 VN = 19:30 UTC hôm trước. Crontab cần PATH vì cron không có `/usr/local/bin` (nơi thường đặt age, rclone):

```
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
30 19 * * * /opt/giadinh/deploy/backup.sh >> /var/log/giadinh-backup.log 2>&1
```

(Nếu server đặt múi `Asia/Ho_Chi_Minh` thì dùng `30 2 * * *`.) Việc xoá bản cũ chỉ chạy sau một lần sao lưu thành công: nếu sao lưu hỏng nhiều tuần thì bản cũ không bị xoá; hãy theo dõi `/var/log/giadinh-backup.log`.

### Khôi phục

```
# chạy trong deploy/, trên máy có khoá bí mật age
age -d -i /đường/dẫn/khoá-bí-mật.txt giadinh-YYYY-MM-DD.dump.age > restore.dump
docker compose exec -T db pg_restore --list < restore.dump     # kiểm tra đọc được
docker compose stop api worker
docker compose exec -T db dropdb -U giadinh --if-exists giadinh
docker compose exec -T db createdb -U giadinh giadinh
docker compose exec -T db pg_restore -U giadinh -d giadinh --no-owner < restore.dump
docker compose up -d
rm restore.dump
```

### Việc kiểm tra tay còn treo (máy dev không có `age` và docker)

Làm một lần trên máy có Postgres và age:

```
age-keygen -o /tmp/test-key.txt                      # in ra "Public key: age1..."
export AGE_RECIPIENT=age1...                         # khoá công khai vừa in
export BACKUP_REMOTE=/tmp/giadinh-remote BACKUP_DIR=/tmp/giadinh-bk
mkdir -p $BACKUP_REMOTE
export PG_DUMP_CMD="pg_dump -Fc -h 127.0.0.1 -p 5435 -U postgres giadinh_test"
bash deploy/backup.sh
age -d -i /tmp/test-key.txt $BACKUP_REMOTE/giadinh-$(date +%F).dump.age | pg_restore --list
```

Mong đợi: `pg_restore --list` liệt kê được các bảng. Chưa chạy: `docker compose config`, `shellcheck` (chưa cài), và vòng sao lưu/giải mã này. Phần kiểm tra biến thiếu của `backup.sh` có test tự động (`apps/api/tests/test_deploy_files.py`).

## Ghi chú vận hành

- Nhắc nhở (giờ học, giỗ) và lúc bắt đầu Live Activity gửi **tối đa một lần** (at-most-once): một lỗi push tạm thời có thể làm rơi một lần nhắc. Không có gửi lại.
- APNs bắt buộc HTTP/2 (httpx cài kèm `h2`); proxy hay mạng chặn HTTP/2 sẽ làm Live Activity không gửi được.
- Email (mã xác minh, quên mật khẩu) đi qua hàng đợi outbox trong DB và do **worker** gửi (nhịp 5 giây, chạy song song với vòng nhắc nhở 60 giây); worker chết thì không có email. Theo dõi container `worker`.
- Worker tự dọn: refresh token hết hạn quá 1 ngày hoặc bị thu hồi quá 30 ngày, `reminder_deliveries` quá 60 ngày, `audit_log` quá 12 tháng.
- Trang công khai dùng tên "Gia Đình Việt", liên hệ hch.bkhn@gmail.com (tác giả Hoàng Công Hùng), cùng thông tin với app Khoa Học Vui.
