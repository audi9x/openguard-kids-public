# Triển khai OpenGuard Kids

## Cloud · Vercel và Supabase

Bản đang vận hành dùng Vercel cho Parent Web và Supabase cho Auth, PostgreSQL, Realtime, Storage và Edge Function. Các bước sau dành cho **một project do người triển khai sở hữu**.

1. Cài dependencies bằng `npm ci`. Trên Supabase, tạo project, liên kết CLI với project của mình rồi dùng `npx supabase db push` để áp dụng các migration trong [supabase/migrations](../supabase/migrations/). Kiểm tra danh sách migration trước khi xác nhận.
2. Tạo bộ khóa riêng cho môi trường mới. [Script tạo khóa](../scripts/setup-local.mjs) minh họa đúng định dạng: khóa phiên AES-GCM 32 byte, khóa ký Ed25519 PKCS#8 và khóa xác minh công khai. Đặt `OGK_SESSION_ENCRYPTION_KEY`, `OGK_POLICY_PRIVATE_KEY`, `OGK_POLICY_PUBLIC_KEY` và `OGK_ALLOWED_ORIGIN` bằng Supabase secrets. Origin phải khớp chính xác URL HTTPS của Parent Web. [.env.example](../.env.example) chỉ là mẫu tên biến. Khóa dùng trên máy phát triển và khóa Cloud cần được tạo độc lập.
3. Triển khai `npx supabase functions deploy ogk-api` với [cấu hình Function](../supabase/config.toml) của dự án. Edge Function xử lý cookie phiên, Origin, CSRF và thông tin xác thực thiết bị. Đặt Site URL, redirect URLs và độ dài mật khẩu tối thiểu 10 ký tự trong Supabase Auth cho đúng môi trường.
4. Trong Vercel, chọn Vite, build `npm run build`, output `dist`. Trỏ rewrite `/api/:path*` trong [vercel.json](../vercel.json) tới `https://<project-ref>.supabase.co/functions/v1/ogk-api/:path*` của project mới. Giữ SPA fallback cho các route React. Biến bí mật của Backend chỉ được cấu hình ở Supabase.
5. Với bộ cài cho project riêng, chuẩn bị endpoint HTTPS, Supabase anon/publishable key, fingerprint chứng chỉ và khóa xác minh chính sách tương ứng trong cấu hình đóng gói công khai. Sau khi build, lưu bộ cài ở đường dẫn phiên bản riêng, đối chiếu SHA-256 và cập nhật [metadata tải xuống](../public/agent-release.json) của bản triển khai đó. [Quy trình build](../windows-agent/packaging/README.md)

## Local LAN · Parent Web trên máy thật, Agent trong VMware

Máy chủ cần Windows, PowerShell 7, Git, OpenSSL, Node.js và Docker Desktop dùng Linux containers. Máy khách cần Windows 10/11 x64, một tài khoản trẻ Standard User và một tài khoản quản trị cho bước cài đặt. Dùng bản clone Git vì script chuẩn bị project Supabase bằng danh sách tệp đã theo dõi trong Git.

1. Chạy `npm ci` tại gốc repository. Kiểm tra IPv4 của adapter VMware VMnet8 trên máy thật và IPv4 của máy khách. Hai địa chỉ bên dưới là **ví dụ**; thay bằng địa chỉ của môi trường đang dùng.
2. Trong PowerShell Administrator trên **máy chủ**, cấu hình firewall cho mạng thí nghiệm. Sau đó chạy hệ thống Local bằng PowerShell 7 từ thư mục gốc.

   ```powershell
   pwsh -File scripts/local-lan-firewall.ps1 -VmHostIp 192.168.56.1 -VmGuestIp 192.168.56.10
   pwsh -File scripts/local-lan.ps1 -Action Start -VmHostIp 192.168.56.1 -VmGuestIp 192.168.56.10
   pwsh -File scripts/local-lan.ps1 -Action Status
   ```

3. Mở [Parent Web Local](https://127.0.0.1:8443/login) trên máy chủ. Đăng ký phụ huynh và tạo hồ sơ trẻ riêng. Gateway cho phép đúng máy khách VMnet8 kết nối qua HTTPS/WSS; PostgreSQL, Studio và các cổng quản trị của Supabase được giới hạn ở loopback. Script tạo CA riêng và cài chứng chỉ CA công khai vào kho tin cậy của người dùng trên máy chủ.
4. Để nút tải cung cấp bộ cài cho **chính môi trường Local này**, chuẩn bị Python x64, PyInstaller và Inno Setup theo [hướng dẫn đóng gói](../windows-agent/packaging/README.md). Chạy từ gốc repository:

   ```powershell
   node scripts/local-lan-release.mjs prepare
   .\windows-agent\.venv\Scripts\python.exe windows-agent/packaging/build.py --candidate --public-config .tmp/lan/installer-input/public-config.json --compiler "<duong-dan-ISCC.exe>"
   node scripts/local-lan-release.mjs publish "<thu-muc-candidate-vua-build>"
   ```

   Gateway đọc manifest khi phục vụ `/agent-release.json`. Bản Local chứa CA công khai, fingerprint TLS và khóa xác minh Ed25519 tương ứng với Gateway. Private key và dữ liệu runtime nằm ngoài repository.
5. Trong **Hồ sơ → Gia đình và thiết bị**, tải bộ cài, chuyển sang VM và cài bằng GUI. Tạo mã ghép trên Parent Web rồi nhập mã trong cửa sổ ghép thiết bị của Agent, chọn đúng tài khoản Windows chuẩn của trẻ. Sau khi ghép, kiểm tra biểu tượng khay hệ thống, trạng thái trực tuyến và phiên bản chính sách đã áp dụng.
6. Dừng môi trường bằng `pwsh -File scripts/local-lan.ps1 -Action Stop`. Docker volume và thư mục `.tmp/lan` chứa dữ liệu bền vững cùng vật liệu khóa của **riêng môi trường này**. Giữ chúng ngoài Git và sao lưu ở nơi được kiểm soát quyền truy cập.
