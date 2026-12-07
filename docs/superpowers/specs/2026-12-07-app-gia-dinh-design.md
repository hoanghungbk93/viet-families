# Gia Đình Việt — Thiết kế giai đoạn 1

- Ngày: 2026-12-07
- Tên app: **Gia Đình Việt** (anh chốt 07/12/2026; liên hệ và tác giả lấy theo app Khoa Học Vui)
- Người quyết định: anh Hùng. Các mục ghi **[Claude chọn]** là đề xuất của Claude, anh có thể đổi.
- Trạng thái: **anh đã duyệt 07/12/2026**.
- **Quyền dùng code PinStation/HRApp chưa xác nhận.** Vì vậy làm theo hướng an toàn: **viết lại theo đúng mẫu thiết kế** của PinStation/HRApp, không chép nguyên file. Anh xác nhận được chép thì chuyển sang chép để tiết kiệm công.

## 1. Vì sao làm

Trên App Store chưa có app nào gom đủ những việc một gia đình Việt cần trong một chỗ:

- lịch học của con, theo thứ và giờ;
- chi tiêu trong nhà;
- âm lịch, lễ Tết;
- ngày giỗ tính theo ngày âm;
- gia phả.

Các app hiện có chỉ làm từng mảnh:

- ForLife, Lịch Vạn Niên: gia phả và giỗ.
- Cozi, FamilyWall: lịch chung và chi tiêu, nhưng không có âm lịch.
- Lịch Vạn Niên 2026 & Lịch Việt: Live Activity đếm ngược Tết.

Anh làm app cho **cộng đồng tải miễn phí**. Điểm khác biệt về lâu dài là **gia phả công khai** (giai đoạn 2). Giai đoạn 1 làm đơn giản: mọi thứ nằm trong một **Nhà**, riêng tư.

**Thành công giai đoạn 1 khi:**

1. Một gia đình tải app, đăng ký và tạo Nhà.
2. Vợ hoặc chồng vào cùng Nhà bằng mã mời.
3. Cả nhà dùng hằng ngày:
   - nhập thời khoá biểu của con và được nhắc trước giờ học, trên iPhone có Live Activity;
   - ghi chi tiêu và xem tổng theo tháng;
   - xem âm lịch và lễ Tết;
   - nhập gia phả và ngày mất âm lịch, mỗi năm được nhắc giỗ đúng ngày dương.
4. Anh, với tư cách người vận hành, khoá hoặc mở được tài khoản trên trang admin web.

## 2. Mục tiêu, ngoài phạm vi, điều cấm

**Mục tiêu giai đoạn 1** (anh đã duyệt):

- **Tài khoản**
  - Đăng ký bằng email và mật khẩu, xác minh email bằng mã gửi qua email, quên mật khẩu bằng mã qua email.
  - Máy giữ phiên đăng nhập, lần sau không phải đăng nhập lại.
  - Có nút xoá tài khoản trong app.
- **Nhà**
  - Người tạo Nhà là chủ nhà.
  - Mời thành viên bằng mã hoặc link.
  - Mọi dữ liệu bên dưới thuộc về một Nhà.
- **Lịch học của con**
  - Thời khoá biểu theo thứ và giờ, lặp hằng tuần.
  - Có ngày nghỉ và ngày học bù.
  - Nhắc trước giờ học.
  - Trên iOS, trong ngày có Live Activity, ví dụ "Bin · Toán 14:00 · còn 25 phút".
- **Chi tiêu**
  - Ghi khoản chi: số tiền, danh mục, ngày, ai chi, ghi chú.
  - Xem tổng theo tháng và theo danh mục.
- **Âm lịch và lễ Tết**
  - Tính ngay trên máy.
  - Có ngày lễ âm và dương của Việt Nam.
  - Widget iOS đếm ngược Tết.
- **Gia phả và giỗ**
  - Cây gia phả của Nhà, thêm, sửa, xoá thành viên.
  - Ghi ngày mất theo âm lịch.
  - Nhắc giỗ trước 7 ngày, trước 1 ngày và đúng ngày, cho mọi thành viên Nhà.
- **Trang admin web** cho người vận hành:
  - xem danh sách tài khoản, khoá và mở tài khoản;
  - xem nhật ký thao tác của admin.
- **Nền tảng:** iOS và Android bằng Expo. Live Activity và widget chỉ làm cho iOS.

**Ngoài phạm vi giai đoạn 1** (để giai đoạn 2):

- **Họ**: nhóm lớn gồm nhiều Nhà, dùng chung một gia phả và lịch giỗ. Một Nhà tham gia được nhiều Họ (bên nội, bên ngoại).
- Gia phả công khai, tìm kiếm và xin nhận họ.
- Kiểm duyệt nội dung công khai: báo cáo, chặn.
- Đăng nhập bằng Apple hoặc Google.
- Chia đều chi tiêu, ngân sách.
- Dùng được khi không có mạng (offline đầy đủ).

**Điều cấm** (làm ra mà vi phạm những điều này thì coi là hỏng, dù chạy được):

- Dữ liệu nhà này lộ sang nhà khác, dù chỉ một dòng.
- Thu thập dữ liệu để quảng cáo hoặc theo dõi hành vi. Không SDK quảng cáo, không analytics bên thứ ba theo người dùng. Sentry để bắt lỗi thì được, nhưng phải tắt gửi thông tin cá nhân (PII).
- Đăng nhập bị dò mật khẩu, hoặc refresh token bị đánh cắp mà không phát hiện được.
- Hai người cùng sửa một lúc làm lệch hoặc mất dữ liệu.
- Nhắc giỗ sai ngày, nhất là gặp tháng nhuận hoặc tháng thiếu.

## 3. Ràng buộc

- **Team:** anh Hùng và Claude. Ít service, một repo, một server.
- **Backend chuẩn production:**
  - Postgres, không dùng SQLite.
  - Chống dò mật khẩu và chống race condition.
  - Admin bật/tắt tài khoản có hiệu lực ngay.
- **Không nặng như Odoo.**
- **Riêng tư theo luật:**
  - Có trang chính sách quyền riêng tư và điều khoản (Apple yêu cầu; Nghị định 13/2023 về bảo vệ dữ liệu cá nhân).
  - Chỉ lưu dữ liệu cần để cả nhà dùng chung.
  - Xoá tài khoản phải xoá thật.
- **App miễn phí:** không dùng SMS OTP vì tốn tiền theo tin. Email gửi qua SMTP hoặc dịch vụ email giá rẻ.
- **Mobile:** theo bộ skill `react-native-design-skills` của anh:
  - `building-react-native-app-ui` cho giao diện;
  - `building-react-native-app-infra`, luôn có OTA (expo-updates) và push (expo-notifications);
  - chuẩn app mobile của anh: header ghim, danh sách phân trang hoặc tải dần, ảnh có cache.
- **Tiền và race condition:** code đụng tới tiền theo skill `race-safe-points-and-money`. Test race chạy trên Postgres thật, không phải SQLite.

## 4. Các cách đã cân nhắc

| Cách | Được | Mất | Kết quả |
|---|---|---|---|
| **A. Tách lõi từ PinStation** (`T302/PinStation/backend`), vá lỗ hổng | Đã có: refresh token xoay vòng có thu hồi, rate limit Redis, khoá tài khoản, `FOR UPDATE` và Idempotency-Key, admin bật/tắt có hiệu lực ngay, 126 test trên Postgres thật, deploy Caddy và TLS. Mobile đã có token trong SecureStore, gia hạn token single-flight, openapi-fetch | Code tự viết, ít người ngoài review. Có 5 lỗ hổng phải vá (mục 6.2) | **Anh chọn** |
| B. full-stack-fastapi-template (khoảng 46 nghìn sao) | Cộng đồng lớn, có sẵn admin React | Không có refresh token (một JWT sống 8 ngày), không rate limit hay khoá tài khoản, sync. Phải viết lại đúng những gì PinStation đã có | Loại |
| C. Django + allauth headless JWT + django-axes | Có sẵn nhiều nhất, đã dùng rộng | Đổi sang công nghệ khác các project gần đây; race condition vẫn phải tự làm | Loại |
| PocketBase / Supabase / Appwrite | Có sẵn đăng nhập và admin | PocketBase dùng SQLite (anh bác). Supabase, Appwrite cần 4 GB RAM trở lên và hơn 10 container | Loại |

Để bù cho chuyện ít người ngoài review, cách xử lý token được đối chiếu với django-allauth headless JWT:

- xoay vòng refresh token, token cũ hết hiệu lực;
- dùng lại token đã xoay thì thu hồi cả lần đăng nhập đó;
- access token ngắn hạn.

## 5. Kiến trúc

```
GiaDinh/                      (pnpm workspace, giống NetNam/HRApp)
├── apps/
│   ├── api/                  FastAPI — lõi tách từ PinStation/backend
│   │   ├── app/core/         config, db, security, ratelimit, otp, redis, errors, logging(JSON)
│   │   ├── app/api/          auth, me, households, invites, people, schedules, expenses, admin, health, devices
│   │   ├── app/models/       base (naming convention), entities
│   │   ├── app/services/     row_lock, audit, lunar, reminders, liveactivity, email
│   │   ├── app/notify/       push (Expo + APNs Live Activity)
│   │   ├── app/worker.py     worker: gửi push nhắc lịch, push-to-start Live Activity, outbox email
│   │   ├── migrations/       Alembic
│   │   └── tests/            pytest trên Postgres thật
│   ├── admin/                web admin: React + Vite + Ant Design + openapi-fetch (mẫu PinStation/web)
│   └── mobile/               Expo (expo-router), mẫu PinStation/mobile
├── packages/
│   └── lunar/                thuật toán âm lịch TS + bộ test vector dùng chung với bản Python
├── deploy/                   docker-compose.yml, Caddyfile, .env.example, backup
└── docs/
```

**Service (docker-compose):**

- `db`: postgres:16 (thay timescale)
- `redis`: redis:7, có mật khẩu
- `api`: uvicorn, 2 worker
- `worker`
- `caddy`: HTTPS tự động, phục vụ cả `admin/` tĩnh và trang chính sách riêng tư

Bỏ EMQX, simulator, IoT, payments của PinStation.

**Stack backend:** giữ nguyên PinStation:

- Python 3.12, FastAPI, SQLAlchemy 2 async + asyncpg, Alembic, Pydantic v2, redis.asyncio, uv.

**Stack mobile:** theo PinStation/mobile:

- Expo SDK hiện hành (PinStation đang dùng 57), expo-router, TanStack Query, openapi-fetch sinh type từ OpenAPI;
- expo-secure-store, expo-notifications, expo-updates;
- `expo-live-activity` (HRApp đã dùng);
- widget iOS bằng một target native (người làm tự chọn công cụ, ví dụ `@bacons/apple-targets`).

## 6. Backend

### 6.1 Lõi lấy từ PinStation (đã có, giữ nguyên cách làm)

**Mật khẩu:** bcrypt chạy ngoài event loop (`core/security.py`).

**Token:**

- Access token: JWT HS256, 30 phút.
- Refresh token: chuỗi ngẫu nhiên, lưu dạng băm SHA-256, sống 30 ngày.
- Xoay vòng dưới `SELECT … FOR UPDATE`.
- Logout thu hồi token. Đổi hoặc đặt lại mật khẩu thì thu hồi mọi token.

**Kiểm tra tài khoản:** mọi request đọc lại `is_active` và vai trò từ DB. Admin khoá là hiệu lực từ request kế tiếp.

**Rate limit:**

- Middleware Redis: tuyến auth 60 lần/phút/IP, tuyến khác 120 lần/phút/user.
- Chỉ tin `X-Forwarded-For` khi đến từ proxy đã khai.

**Lỗi:** thống nhất một dạng (`core/errors.py`).

**Health:** `/health` kiểm cả DB và Redis.

**Push:** Expo push có receipt, upsert token thiết bị.

**Prod guard:** chặn chạy production khi `JWT_SECRET` yếu.

**Lấy thêm từ HRApp:**

- `services/row_lock.py`: khoá nhiều dòng theo id tăng dần để tránh deadlock.
- `AuditLog` và `record_audit`, sửa lại để không tự commit (đi chung transaction của request).

### 6.2 Vá 5 lỗ hổng của PinStation

1. Đăng nhập đúng thì **xoá bộ đếm số lần sai**.
2. **Dùng lại refresh token đã xoay** thì coi là bị đánh cắp: thu hồi mọi refresh token cùng `family_id`, tức cùng một lần đăng nhập. Bảng `refresh_tokens` thêm cột `family_id`.
3. Email không tồn tại vẫn **chạy bcrypt giả**, để thời gian trả lời không lộ email nào đã đăng ký. Lời báo lỗi giống hệt nhau.
4. **Ghi nhật ký** mọi thay đổi admin làm với tài khoản. **Chặn** khoá hoặc hạ quyền admin cuối cùng, và chặn admin tự khoá mình.
5. Thêm:
   - log JSON;
   - CI chạy test trên Postgres thật (không có đường lui về SQLite; thiếu `TEST_DATABASE_URL` thì test báo lỗi);
   - `pg_dump` hằng đêm, giữ 14 bản, chép ra ngoài server.

**[Claude chọn] Thêm:**

- **Khoá tài khoản không bị lợi dụng để khoá người khác:**
  - Khoá theo (email, IP): 10 lần sai trong 15 phút thì khoá 15 phút.
  - Theo email trên mọi IP: không khoá cứng, chỉ làm chậm dần (thêm độ trễ). Như vậy kẻ xấu không khoá được email của nạn nhân.
- **Redis sập:**
  - tuyến auth đóng, trả 503;
  - tuyến khác vẫn mở như PinStation.
- **Khoá HMAC của OTP tách riêng khỏi `JWT_SECRET`.**
- **Mật khẩu:** tối thiểu 8 ký tự. Chặn khoảng 10.000 mật khẩu phổ biến nhất (danh sách tĩnh, không gọi dịch vụ ngoài).

### 6.3 Mô hình dữ liệu

Mọi bảng dữ liệu gia đình có `group_id`. Mọi truy vấn lọc qua một dependency kiểm tra thành viên, không viết tay ở từng endpoint.

Dùng **"nhóm" chung** (`groups.kind = household`) để giai đoạn 2 thêm `kind = clan` (Họ) mà không phải đổi bảng.

**[Claude chọn] Giai đoạn 2, Họ có cây riêng**, không dùng chung dòng `people` với các Nhà:

- Họ là một group có các dòng `people` của riêng nó.
- Một Nhà "đưa người vào Họ" bằng một bảng liên kết, thêm ở giai đoạn 2: `person_links(household_person_id, clan_person_id)`. Bảng này dùng để đồng bộ ngày giỗ và gộp trùng.
- Giai đoạn 1 không phải làm thêm gì. Cấu trúc hiện tại đủ, và sau này không phải chuyển dữ liệu.

| Bảng | Cột chính | Ghi chú |
|---|---|---|
| `users` | email (unique, lower), password_hash, display_name, role (`user`/`admin`), is_active, email_verified_at, created_at | Vai trò toàn hệ thống |
| `refresh_tokens` | user_id, token_hash, family_id, expires_at, revoked_at, replaced_by | Như PinStation, thêm family_id |
| `groups` | kind (`household`), name, created_by | |
| `memberships` | group_id, user_id, role (`owner`/`member`), joined_at | unique(group_id, user_id) |
| `invites` | group_id, code_hash, expires_at (7 ngày), max_uses, used_count, created_by, revoked_at | Mã 8 ký tự dễ đọc. Tăng `used_count` dưới `FOR UPDATE` |
| `people` | group_id, full_name, gender, birth_date (dương, có thể trống), is_deceased, death_lunar_day/month/year, death_is_leap_month, death_solar_date (tuỳ chọn), notes, linked_user_id (tuỳ chọn), version | Người trong gia phả, đồng thời là "con" trong thời khoá biểu. Trẻ em không cần tài khoản |
| `relationships` | group_id, kind (`parent_child`/`spouse`), a_person_id, b_person_id | unique theo cặp. Chặn vòng lặp cha-con |
| `schedules` | group_id, person_id (con), title (môn), location, weekday (1–7), start_time, end_time, valid_from, valid_to, remind_minutes_before, version | Một dòng là một tiết lặp hằng tuần |
| `schedule_exceptions` | schedule_id, date, kind (`cancel`/`move`), new_start/new_end | Ngày nghỉ, học bù |
| `expense_categories` | group_id, name, icon, sort | Có sẵn danh mục mặc định khi tạo Nhà |
| `expenses` | group_id, amount_vnd (bigint > 0), category_id, spent_on (date), paid_by_user_id, note, created_by, idempotency_key, version, deleted_at | unique(group_id, created_by, idempotency_key) |
| `device_tokens` | user_id, platform, expo_token, apns_push_to_start_token | Dùng cho push và Live Activity |
| `audit_log` | actor_id, action, target_type, target_id, data (jsonb), at | Ghi thay đổi của admin, chủ nhà, và thao tác xoá |

**Chống race condition và sửa chồng:**

- **Tiền:**
  - Không lưu số dư hay tổng. Tổng tháng luôn tính bằng `SUM` lúc đọc.
  - Tạo khoản chi bắt buộc có header `Idempotency-Key`, để mạng chập chờn gửi lại không bị nhân đôi.
- **Hai người cùng sửa một bản ghi** (`people`, `schedules`, `expenses`):
  - Khoá lạc quan bằng cột `version`. Client gửi `If-Match: <version>`, lệch thì trả 409 và app báo "người khác vừa sửa, tải lại".
- **Chủ nhà:**
  - Thao tác đổi chủ hoặc rời Nhà khoá các dòng `memberships` của Nhà (`row_lock`).
  - Không cho Nhà mất chủ nhà cuối cùng.

### 6.4 Quyền

| Ai | Được làm |
|---|---|
| Thành viên Nhà | Xem và sửa mọi dữ liệu của Nhà: lịch, chi tiêu, gia phả |
| Chủ nhà | Như thành viên, thêm: tạo hoặc thu hồi mã mời, xoá thành viên, chuyển quyền chủ, đổi tên hoặc xoá Nhà |
| Admin (người vận hành) | Trang admin: xem tài khoản (email, ngày tạo, số Nhà, trạng thái), khoá hoặc mở, xem audit log. **Không xem** chi tiêu, lịch, gia phả của Nhà nào |

**[Claude chọn]** Mỗi tài khoản thuộc **nhiều nhất một Nhà** ở giai đoạn 1. Lý do: giao diện đơn giản. Dữ liệu vẫn để sẵn cho nhiều Nhà (memberships), nên sau này mở ra được.

**[Claude chọn] Vào Nhà lần đầu:**

- Sau khi đăng ký, app hỏi rõ: **"Tạo Nhà mới"** hay **"Tôi có mã mời"**. Mục đích là tránh vợ và chồng mỗi người tự tạo một Nhà.
- Đã ở trong một Nhà mà muốn vào Nhà khác thì phải rời Nhà cũ trước.
  - Nếu là người cuối cùng của Nhà cũ, app báo rõ dữ liệu Nhà cũ sẽ bị xoá và bắt xác nhận.
- Giai đoạn 1 **không gộp hai Nhà**.

### 6.5 Xoá tài khoản

Có hai trường hợp:

- **Còn thành viên khác trong Nhà:**
  - Người xoá là chủ nhà duy nhất thì phải chuyển quyền chủ trước. App dẫn người dùng làm việc này.
  - Dữ liệu Nhà vẫn giữ.
  - Các khoản chi do người này tạo giữ lại, tên hiện là "Thành viên đã rời".
- **Là người cuối cùng của Nhà:** xoá toàn bộ dữ liệu Nhà.

Ở cả hai trường hợp: thu hồi mọi token, xoá token thiết bị, xoá dòng `users`. Bản sao lưu cũ tự hết hạn sau 14 ngày; chính sách riêng tư ghi rõ điều này.

## 7. Âm lịch, lễ Tết, giỗ

- **Thuật toán:** âm lịch Việt Nam theo múi giờ UTC+7, thuật toán Hồ Ngọc Đức hoặc tương đương.
  - Bản TypeScript nằm trong `packages/lunar`.
  - Bản Python nằm trong `apps/api/app/services/lunar.py` (server cần để nhắc giỗ).
  - Cả hai chạy chung một **bộ test vector**: các năm 1900–2100, các năm có tháng nhuận, Tết của 30 năm, đối chiếu với lịch nhà nước.
- **Quy tắc ngày giỗ** (đổi giỗ âm sang ngày dương của năm cần tính):
  - Mất trong **tháng nhuận**: cúng vào tháng thường cùng số.
  - Mất **ngày 30** mà năm đó tháng ấy chỉ có 29 ngày: cúng ngày 29.
  - Chỉ biết ngày dương: người dùng nhập ngày dương, app đổi sang âm và hỏi lại để xác nhận.
- **Ngày lễ:**
  - Bảng tĩnh lễ dương (1/1, 30/4, 1/5, 2/9…).
  - Bảng tĩnh lễ âm (Tết, Rằm tháng Giêng, Giỗ Tổ 10/3, Đoan Ngọ, Vu Lan, Trung Thu, ông Công ông Táo 23/12…).
  - Mùng Một và ngày Rằm hằng tháng.

## 8. Nhắc nhở, Live Activity, widget

**[Claude chọn] Server gửi push** cho các lời nhắc, không đặt lịch thông báo cục bộ trên máy. Lý do:

- iOS chỉ giữ tối đa 64 thông báo cục bộ.
- Thông báo cục bộ không tới các máy khác trong Nhà.
- Người dùng ít mở app thì lịch nhắc cục bộ sẽ cạn.

**[Claude chọn] Mỗi người tự chọn nhận nhắc gì**, để không bị thông báo dồn dập. Thêm bảng `reminder_prefs(user_id, group_id, person_id null, kind, enabled)`:

- **Lịch học:** mỗi thành viên bật hoặc tắt theo từng con. Mặc định bật hết. Live Activity chỉ chạy cho những con đang được theo dõi.
- **Giỗ:** một công tắc chung, mặc định bật. Tắt được riêng từng người đã mất.
- **Push-to-start Live Activity:** không phát tiếng. Thông báo có tiếng chỉ là lời nhắc trước giờ học.

**Worker** chạy mỗi phút, tìm việc cần nhắc và gửi push theo `reminder_prefs`:

- **Nhắc giờ học:** trước `remind_minutes_before`, gửi cho mọi thành viên Nhà. Tôn trọng `schedule_exceptions`.
- **Nhắc giỗ:** 08:00 giờ Việt Nam, trước 7 ngày, trước 1 ngày và đúng ngày.
- **Chống gửi trùng:** bảng `reminder_deliveries`, unique theo (loại, đối tượng, ngày, mốc, user), ghi bằng `ON CONFLICT DO NOTHING`.
  - Worker chạy lại hoặc chạy 2 bản cũng không gửi trùng.
  - Cách này theo PinStation `notify/service.py`.

**Live Activity (iOS 17.2 trở lên):**

- Trước giờ học 60 phút, server gửi **push-to-start** qua APNs. Máy hiện "Bin · Toán · 14:00 · còn …", đếm ngược do hệ thống tự chạy.
- Kết thúc tiết thì gửi push kết thúc.
- Máy iOS cũ hơn chỉ nhận thông báo thường.
- Cách gửi APNs Live Activity tham khảo HRApp; app dùng `expo-live-activity` như HRApp.
- Người dùng tắt được Live Activity trong Cài đặt của app.

**Widget iOS:**

- Đếm ngược tới Tết, giỗ sắp tới, lịch học hôm nay.
- Widget đọc dữ liệu app ghi sẵn vào App Group. Âm lịch tính tại chỗ, widget không gọi mạng.

**Android:** chỉ nhận thông báo thường.

## 9. App mobile

**5 tab:**

```
[Hôm nay]          [Lịch]                [Chi tiêu]           [Gia phả]           [Cài đặt]
 Ngày âm/dương      Thời khoá biểu         Ghi khoản nhanh       Cây theo đời         Nhà & thành viên
 Lễ/giỗ sắp tới     theo con, theo tuần    Tổng tháng            Thêm/sửa người       Mã mời
 Lịch học hôm nay   Ngày nghỉ/học bù       Theo danh mục         Ngày giỗ (âm→dương)  Thông báo, Live Activity
                    Lịch tháng âm-dương    Danh sách tải dần                          Đổi mật khẩu, Xoá tài khoản
```

**Đăng nhập:**

- Chỉ refresh token lưu trong SecureStore (`AFTER_FIRST_UNLOCK`). Access token chỉ nằm trong bộ nhớ.
- Gia hạn token single-flight; gặp 401 thì thử lại đúng một lần.
- Lấy nguyên từ PinStation:
  - `mobile/src/infra/api/{client,tokens}.ts`;
  - `modules/auth/session.ts`;
  - `infra/{query,push,updates}.ts`.

**Mất mạng:**

- **[Claude chọn]** Giữ cache TanStack Query ra bộ nhớ máy để vẫn xem được.
- Ghi dữ liệu thì cần mạng. App báo rõ khi đang mất mạng.
- Riêng ô "Ghi khoản chi" giữ lại khoản đang nhập, có mạng thì gửi bằng đúng `Idempotency-Key` đã tạo.

**Gia phả trên điện thoại:**

- **[Claude chọn]** Hiện theo **đời**, mỗi đời một hàng, chạm vào người thì xem cha mẹ, vợ chồng, con.
- Không làm sơ đồ cây kéo thả ở giai đoạn 1, vì sơ đồ to xem trên điện thoại rất khó.

**Ngôn ngữ:** tiếng Việt. Gom chuỗi hiển thị vào một chỗ để sau thêm tiếng Anh.

## 10. Trang admin web

- Đăng nhập bằng tài khoản `role = admin`, dùng chung endpoint auth.
- Các trang:
  - **Tài khoản:** tìm theo email, lọc theo trạng thái, khoá hoặc mở (bắt buộc ghi lý do, vào audit log).
  - **Nhật ký:** xem audit log.
  - **Tổng quan:** số tài khoản, số Nhà, số tài khoản mới trong 7 ngày. Chỉ đếm, không xem nội dung.
- Tạo admin đầu tiên bằng lệnh CLI (`app/cli.py`), không có đường đăng ký admin.

## 11. Kiểm thử

**Backend:** pytest trên Postgres thật (Alembic migrate). Phải có test cho:

- **Đăng nhập và token:**
  - sai mật khẩu;
  - khoá theo (email, IP);
  - email lạ không lộ qua thời gian trả lời (so thời gian, cho phép sai số);
  - xoay token, dùng lại token cũ thì thu hồi cả lần đăng nhập;
  - logout;
  - admin khoá là request kế tiếp bị chặn.
- **Tách Nhà:**
  - với mọi endpoint, user Nhà A gọi bằng id của Nhà B thì nhận 404;
  - một test quét mọi route đã đăng ký để không sót endpoint mới.
- **Race** (chạy song song thật):
  - hai request tạo chi tiêu cùng `Idempotency-Key` chỉ ra một dòng;
  - hai người cùng sửa thì một người nhận 409;
  - hai người cùng dùng lượt cuối của mã mời thì chỉ một người vào được;
  - hai chủ nhà cùng rời thì Nhà không mất chủ.
- **Nhắc nhở:** chạy worker 2 lần hoặc 2 bản song song mà không gửi trùng.
- **Âm lịch:**
  - bộ test vector chung cho cả bản Python và TS;
  - các ca giỗ tháng nhuận và ngày 30.

**Mobile:**

- jest cho `packages/lunar` và logic đổi giỗ;
- chụp màn hình trên simulator như PinStation.

**CI:** chạy toàn bộ test backend và lunar trên Postgres thật.

## 12. Triển khai

- Docker compose trên một VPS.
- Caddy cấp HTTPS cho:
  - `api.<tên miền>`;
  - `admin.<tên miền>`;
  - trang công khai `/privacy`, `/terms`, `/support`.
- Postgres và Redis chỉ nghe `127.0.0.1`.
- Backup:
  - `pg_dump` mỗi đêm, giữ 14 bản.
  - **[Claude chọn]** Mã hoá bằng `age` trước khi đẩy ra kho ngoài server. Khoá giải mã không để trên server.
  - Kho cụ thể (S3, B2, VPS khác…) do anh chọn, xem mục 14.
- Mobile:
  - build theo skill `expo-eas-build` (build local mặc định);
  - OTA theo kênh `staging` / `production`;
  - `fingerprint.config.js` bỏ qua `eas.json` và các script trong package.json, như bài học ở PinStation.

## 13. Để người làm tự quyết

- Tên bảng, tên endpoint chi tiết, cấu trúc file bên trong từng module.
- Thư viện và cách dựng target widget iOS.
- Giao diện cụ thể từng màn (theo skill UI của anh, màu sắc và font theo quy trình thiết kế ở bước làm app).
- Danh mục chi tiêu mặc định và bộ icon.
- Nhà cung cấp gửi email (SMTP hoặc dịch vụ), miễn là gửi qua outbox có thử lại.

## 14. Anh cần quyết trước khi phát hành (không chặn việc code)

- Tên app, tên miền, bundle id.
- Tài khoản Apple Developer và Google Play dùng tài khoản nào.
- Kho để chứa bản sao lưu (S3, Backblaze B2, VPS khác…).
- Server đặt ở đâu. Server .8 Contabo đang chạy hub Xóm Vui nhưng đặt ở châu Âu, nên từ Việt Nam mỗi lần gọi mất thêm khoảng 250 ms. Thuê VPS ở Singapore hoặc Việt Nam thì nhanh hơn.
