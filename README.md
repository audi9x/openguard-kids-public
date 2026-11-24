# OpenGuard Kids · UI v2

Frontend mới hoàn toàn bằng React, TypeScript, Vite, Tailwind CSS, Liquefy UI và Lucide. Dự án độc lập trong `openguard-ui-v2/`; không nhập layout, CSS hoặc ảnh từ giao diện cũ.

## UI/UX mới

Parent mặc định mở Login khi chưa có phiên hợp lệ. Chọn **Xem bản demo** để dùng dữ liệu Demo đang có; không tự vào Demo theo preference cũ. Login/Register có nút mắt giữ con trỏ. Parent Demo có CTA Đăng nhập chung; Tổng quan chưa ghép máy có nút Kết nối thiết bị mở dialog hiện có. Child Website có gợi ý tối đa5 domain bị chặn đúng child/device khi Bridge cung cấp, kèm nhập thủ công. [Báo cáo UI/UX và bằng chứng](docs/testing/uiux-improvement.md).

## Ba bản sửa Production ngày 15/11/2026

Đăng nhập ứng dụng khóa15 phút sau5 lần sai, có countdown và rate-limit theo nguồn/IP; không dùng paid hook. Supabase Auth trực tiếp vẫn nằm ngoài khóa của ứng dụng, nên F5.1 toàn provider chưa hoàn tất. Lọc web hỗ trợ CSV/TXT → preview → confirm,256 KB/1.000 dòng mỗi lần và2.000 quy tắc. Catalog chuẩn có272 hostname thật/sáu nhóm; nguồn duy nhất tại `supabase/functions/_shared/website-classification.json`, giữ parent override và các miễn chặn. Focus viền kép đã sửa ở web Parent/Child và được kiểm thử Chrome/Edge.

Xem [kết quả, giới hạn và bằng chứng Production](docs/testing/fix3-acceptance.md). Kiểm thử nhanh: `node scripts/test-website-import.mjs`; lockout local thực10 giây: `npx supabase test db supabase/tests/login_lockout.sql` (transaction rollback, Production luôn900). Bộ cài Agent0.1.0 giữ nguyên; không mass-update policy người dùng cũ.

## Windows Agent 0.1.0 — bản thử nghiệm ngày 15/11/2026

Truy cập [Parent Production](https://mmt-ogk.vercel.app/login), mở **Hồ sơ → Gia đình và thiết bị**, chọn hồ sơ trẻ để tải bộ cài chung và tạo mã ghép 8 ký tự, hạn 10 phút. [Tải EXE thực tế](https://ihwddyjjivdeaztlhpvx.supabase.co/storage/v1/object/public/agent-releases/0.1.0/dc4ba5eca38d/OpenGuardKids-Setup.exe?download=OpenGuardKids-Setup.exe), [SHA-256](https://ihwddyjjivdeaztlhpvx.supabase.co/storage/v1/object/public/agent-releases/0.1.0/dc4ba5eca38d/SHA256SUMS.txt). File local: `windows-agent/dist/0.1.0/OpenGuardKids-Setup.exe`, 16.538.415 byte; artifact không được commit vào Git.

Cài bằng Administrator trên Windows 10/11 x64, rồi mở OpenGuard Kids trong tài khoản Windows chuẩn của trẻ. Không ghép tài khoản thuộc Administrators. Service chỉ quản lý khi Tray hiện diện và được xác thực. DNS adapter cần được chọn bằng tiện ích cấu hình riêng, không tự đổi DNS khi cài đặt. Gỡ bằng Windows Apps hoặc Start Menu; trình gỡ khôi phục DNS trước khi xóa dữ liệu cục bộ.

Đã kiểm thử cài/gỡ thực tế, Service/Tray, enrollment Cloud, chặn ứng dụng theo hash kể cả đổi tên, DNS port53/apply/rollback endpoint và thực thi cộng15 phút với ACK thật sau4,483 giây. Nút tải Production đạt6/6 kiểm tra trình duyệt, gồm tải đúng byte/checksum và dialog mobile. Bộ kiểm thử cô lập đạt66/66. Xem [báo cáo nghiệm thu và giới hạn](docs/testing/windows-agent-acceptance.md), [source/build Agent](windows-agent/README.md), [requirement matrix](docs/requirements/requirement-matrix.md).

Bản này **chưa ký mã** và chưa nghiệm thu toàn bộ F1–F5. Chưa xác minh khóa/mở khóa Windows, reboot, độ chính xác1 giờ, toàn bộ offline/purge và giao diện Child trong phiên đăng nhập riêng; Chrome/Edge không khởi chạy trong môi trường secondary-logon lab đã dùng. Strict DNS rollback có khác biệt số mục IPv6 trùng, dù endpoint đã khôi phục. Defender scan không khả dụng, SmartScreen chưa được xác minh. Pin chứng chỉ Cloud cần cập nhật bằng bản phát hành mới khi chứng chỉ xoay; chưa có tự cập nhật. Các phần demo bên dưới tiếp tục tách biệt với dữ liệu Agent thật.

## Chạy ứng dụng

Yêu cầu Node.js 22.13+ hoặc Node.js 24+.

```sh
cd openguard-ui-v2
npm ci
npm run dev
```

Mở [Login](http://127.0.0.1:5180/login), chọn **Xem bản demo**, rồi mở [Child demo](http://127.0.0.1:5180/child) trong tab khác của **cùng trình duyệt và cùng origin**. Parent Mobile dùng chính route Parent ở viewport393×852 trong DevTools. Agent dùng route `/child?agent=1` riêng và không lấy dữ liệu Demo làm dữ liệu thiết bị.

Vite mặc định chạy tại cổng 5180. Nếu cổng đã được sử dụng, xem địa chỉ được in trong terminal. Hai tab phải dùng cùng protocol, hostname và port để chia sẻ dữ liệu demo.

## Các màn hình

| Route | Nội dung và thao tác |
| --- | --- |
| `/parent/overview` | Thời gian, thiết bị, yêu cầu mới, ứng dụng gần đây, nghỉ/khóa mô phỏng |
| `/parent/apps` | Bật/tắt quyền, giới hạn từng ứng dụng, khung giờ và quy tắc |
| `/parent/web-filter` | Thêm, bật/tắt và xóa quy tắc website, có kiểm tra dữ liệu nhập và xác nhận |
| `/parent/reports` | Dữ liệu Hôm nay, 7 ngày và 30 ngày, biểu đồ và nhật ký |
| `/parent/requests` | Chờ duyệt, lịch sử, chi tiết, đồng ý và từ chối |
| `/parent/remote` | Khóa/mở khóa, nghỉ 15 phút, tạm dừng/tiếp tục giới hạn |
| `/parent/profile` | Hồ sơ phụ huynh/trẻ, độ tuổi, thiết bị, cài đặt, reset demo |
| `/parent/device` | Màn hình Thiết bị trên mobile, đổi giới hạn và mở các màn hình con |
| `/child` | Thời gian còn lại, trạng thái thiết bị, thông báo gần nhất |
| `/child/requests` | Gửi yêu cầu thêm 15 hoặc 30 phút, mở ứng dụng hoặc truy cập website |
| `/child/notifications` | Kết quả yêu cầu, thay đổi giới hạn, đọc chi tiết và đánh dấu đã đọc |

Desktop có đủ 7 mục sidebar. Dock cố định trên mobile có 5 mục gồm Tổng quan, Thiết bị, Yêu cầu, Báo cáo và Cài đặt. Các màn hình con có đường quay lại.

## Demo Parent ↔ Child

1. Mở hai route Parent và Child như trên.
2. Trong Child, chọn **Yêu cầu → Thời gian → 15 phút**, rồi chọn **Gửi yêu cầu**.
3. Trong Parent, mở **Yêu cầu**, chọn **Đồng ý** cho yêu cầu vừa gửi.
4. Yêu cầu chuyển sang lịch sử. Giới hạn hôm nay tăng 15 phút và Child cập nhật thời gian còn lại cùng thông báo kết quả.

Từ chối yêu cầu chỉ thay đổi trạng thái và thông báo, không cộng giờ. Đồng ý mở ứng dụng sẽ bật quyền tương ứng; đồng ý website sẽ bỏ quy tắc chặn tên miền đó. Một yêu cầu chỉ được xử lý một lần.

## Dữ liệu demo

- Một nguồn dữ liệu chung tại `src/state/`, gồm hồ sơ, thiết bị, ứng dụng, giới hạn, khung giờ, website, yêu cầu, thông báo, báo cáo và remote state.
- Lưu bằng `localStorage`, khóa `openguard-kids-demo-v2`, có phiên bản dữ liệu.
- Đồng bộ các tab cùng origin bằng sự kiện `storage`. **Không đồng bộ giữa trình duyệt hoặc thiết bị khác nhau.**
- Reload vẫn giữ thay đổi. Reset tại **Hồ sơ/Cài đặt → Đặt lại dữ liệu demo**.
- Bộ dữ liệu mẫu và các thao tác điều khiển chỉ phục vụ demo frontend. Không có đồng hồ giám sát hoặc điều khiển Windows thật.

## Kiểm tra và build

```sh
npm run lint
npm run test:state
npm run build
# Giữ Vite đang chạy rồi dùng terminal khác:
npm run test:ui
```

`test:ui` kiểm tra navigation, form, tương tác state, persistence, luồng hai tab và responsive bằng Playwright; không chụp ảnh trung gian.

Sau khi hoàn thành UI, tạo đúng 3 ảnh cuối.

```sh
npm run ui:capture
```

Ảnh nằm trong `ui-review/`.

- `parent-desktop.png` (1920 × 1080).
- `parent-mobile.png` (393 × 852).
- `child-desktop.png` (480 × 600).

Các script ưu tiên Chrome/Edge có sẵn trên Windows; có thể đặt `PLAYWRIGHT_EXECUTABLE_PATH`, hoặc cài Chromium bằng `npx playwright install chromium`. Đặt `UI_BASE_URL` khi dùng cổng khác.

Chạy `npm run preview` để xem bản build. Cổng mặc định là 4180.

## Cấu trúc

- `src/layouts/`: shell Parent, sidebar và dock responsive.
- `src/pages/`: các màn hình Parent và Child.
- `src/components/`: component dùng chung và adapter nhỏ cho Liquefy.
- `src/state/types.ts`: contract dữ liệu/action.
- `src/state/seed.ts`: dữ liệu mẫu chung.
- `src/state/store.ts`: data access, cập nhật, validation và persistence.
- `src/styles/app.css`: token, Tailwind và thiết kế nền tảng.
- `scripts/`: kiểm tra state, UI và ba ảnh kết quả.

LiquefyProvider được dùng ở root; ứng dụng tích hợp các component Liquefy thực tế như GlassCard, LiquidSurface, GlassDock, LiquidButton, LiquidGauge, LiquidBadge, LiquidSwitch, LiquidSlider, LiquidDialog và toast. WebGL và ornament nặng được tắt; hỗ trợ reduced motion.

Ứng dụng có chế độ demo riêng và kết nối Supabase local qua API. Xem [thiết lập và kết quả kiểm thử local](docs/testing/supabase-local.md) để chạy PostgreSQL, Auth, Realtime, Studio và Edge Functions. Truy cập `/login` để dùng dữ liệu thật. Windows Agent có source riêng trong `windows-agent/`, các cơ chế Windows cần nghiệm thu trên máy lab trước khi kết luận hoàn thành hệ thống.

Đợt [audit Authentication và UI cuối](docs/testing/authentication-ui-final-audit.md) ghi riêng kết quả demo, Backend Local thật và các điều kiện Production còn thiếu. Build Local đạt không đồng nghĩa đăng nhập Production đã sẵn sàng. Không tự deploy hoặc phát triển Windows Agent từ quy trình audit này.

Production đã được triển khai sau audit tại [mmt-ogk.vercel.app](https://mmt-ogk.vercel.app); dùng [đăng nhập](https://mmt-ogk.vercel.app/login) để truy cập dữ liệu thật. [Báo cáo deployment và kiểm thử thực tế](docs/testing/production-deployment.md) ghi rõ ngoại lệ lockout chưa được Cloud hỗ trợ. Windows Agent chưa được nghiệm thu bởi các kiểm thử web/API này.
