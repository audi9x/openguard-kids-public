# OpenGuard Kids

OpenGuard Kids giúp phụ huynh đặt hạn mức, lịch tuần và quy tắc ứng dụng, website trên Windows. Trẻ xem thời gian còn lại, lý do bị giới hạn và phản hồi cho yêu cầu của mình.

| Thư mục | Thành phần |
| --- | --- |
| `src/` | Parent Web responsive và Child UI, viết bằng React, TypeScript và Vite. |
| `supabase/` | PostgreSQL, RLS, migrations, Supabase Auth, Realtime và Edge Function `ogk-api`. |
| `windows-agent/` | Python 3.11+, Windows Service, Session Worker, Tray, DNS Proxy và SQLite cục bộ. |
| `scripts/` | Kiểm thử giao diện, trạng thái và công cụ phát triển. |

Parent Web đi qua Vercel và dùng API cùng origin. Agent gọi Supabase qua HTTPS, nhận tín hiệu đồng bộ qua Realtime. Child UI giao tiếp với Service qua bridge loopback và Windows named pipe.

## Frontend local

Dùng Node.js 22.13+ hoặc Node.js 24 trở lên. Từ thư mục gốc:

~~~sh
npm ci
npm run dev
~~~

Mở [Parent Web local](http://127.0.0.1:5180/login) và chọn **Xem bản demo**. Mở [Child demo](http://127.0.0.1:5180/child) trong tab cùng trình duyệt để thử đồng bộ dữ liệu mẫu.

## Supabase local

Khởi động Docker rồi chạy các lệnh này từ thư mục gốc:

~~~sh
npm run local:setup
npm run local:start
npm run local:migrate
npm run local:status
~~~

`local:setup` tạo `.env.local` với khóa AES-GCM và Ed25519 riêng nếu file chưa tồn tại. Xem [mẫu biến môi trường](.env.example). Supabase CLI tự cấp các biến tích hợp cho Edge Function. Chạy `npm run local:functions` ở terminal riêng và giữ `npm run dev` hoạt động. Đăng nhập bằng tài khoản phát triển cục bộ.

## Windows Agent

Trên Windows 10/11 x64, từ thư mục `windows-agent/`:

~~~powershell
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe -m ogk_agent --version
.venv\Scripts\python.exe -m ogk_agent diagnostics
.venv\Scripts\python.exe -m unittest discover -s tests
~~~

Xem [hướng dẫn chạy từ source](windows-agent/README.md) và [quy trình build](windows-agent/packaging/README.md). Chỉ cài Service, ghép thiết bị và thử đổi DNS hoặc khóa phiên trên máy lab được phép. Service dùng LocalSystem. Phiên trẻ cần tài khoản Windows chuẩn có SID khớp với enrollment. Giữ khóa riêng, service-role key, mã ghép và token ngoài Git. Xem [chính sách dữ liệu](PRIVACY.md).

## Kiểm thử

~~~sh
npm run lint
npm run test:state
npm run build
npm run test:ui
~~~

`test:ui` cần Vite đang chạy và Chrome, Edge hoặc Playwright Chromium. Khi Supabase local hoạt động, dùng `npm run local:test:db` và `npm run local:test:api` cho Backend. Xem [đề bài gốc](docs/requirements/MoTa_Doan_QLyViecSuDungPCCuaTre.docx). Hồ sơ nghiệm thu và dữ liệu lab lưu riêng.
