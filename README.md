# OpenGuard Kids

Đồ án môn **Mạng máy tính** tại **Trường Đại học Khoa học Tự nhiên, ĐHQG TP.HCM**. OpenGuard Kids giúp phụ huynh cùng trẻ quản lý việc sử dụng máy tính Windows. Phụ huynh đặt lịch và xem báo cáo trên web. Trẻ xem thời gian còn lại, biết lý do bị giới hạn và có thể gửi yêu cầu ngay từ máy của mình.

[Mã nguồn trên GitHub](https://github.com/audi9x/openguard-kids-public) · **[Mở OpenGuard Kids](https://mmt-ogk.vercel.app)** · [Đặc tả chức năng](docs/requirements/MoTa_Doan_QLyViecSuDungPCCuaTre.docx) · [Hướng dẫn triển khai](docs/DEPLOYMENT.md)

Chọn **Xem bản demo** ở trang đăng nhập để khám phá giao diện bằng dữ liệu mẫu trong trình duyệt. Các ảnh bên dưới được chụp trong chế độ này.

![Trang tổng quan của phụ huynh với thời gian còn lại, hoạt động ứng dụng và yêu cầu của trẻ](docs/images/parent-overview.png)

## Chức năng theo đặc tả

| Nhóm | Người dùng có thể làm gì? |
| --- | --- |
| F1 · Quản lý thời gian | Đặt hạn mức và khung giờ theo ngày trong tuần. Trẻ theo dõi đồng hồ, nhận cảnh báo và xin thêm thời gian. |
| F2 · Kiểm soát ứng dụng và website | Đặt quy tắc cho ứng dụng Windows, cho phép hoặc chặn tên miền, cấu hình danh mục website và SafeSearch. |
| F3 · Ghi nhận và báo cáo minh bạch | Xem thời lượng theo ứng dụng và nhật ký sự kiện. Lượt truy vấn hoặc chặn DNS được ghi theo sự kiện. Trẻ có thể xem quy tắc áp dụng trên máy. |
| F4 · Agent và điều khiển từ xa | Ghép thiết bị bằng mã dùng một lần, gửi chính sách, khóa hoặc mở khóa theo quy tắc, cộng thời gian và theo dõi xác nhận của Agent. |
| F5 · Bảo mật và quyền riêng tư | Phân quyền theo gia đình và thiết bị, xác minh chính sách đã ký, bảo vệ thông tin ghép nối trên Windows và hỗ trợ yêu cầu xóa dữ liệu. |

## Kiến trúc và kiến thức mạng

```text
Parent Web (React, TypeScript)
    └── HTTPS /api/* → Vercel → Edge Function ogk-api → Supabase Auth / PostgreSQL
Windows Agent (Python)
    ├── HTTPS → ogk-api       · ghép nối, lấy chính sách, gửi sự kiện và xác nhận lệnh
    ├── WSS   ↔ Realtime      · nhận tín hiệu khi có thay đổi
    ├── DNS Proxy            · xử lý truy vấn của Windows và chuyển tiếp tới DNS upstream
    └── Windows named pipe ↔ Tray / bridge HTTP loopback ↔ Child UI (React)
```

- **Client–Server và HTTPS.** Trình duyệt gọi API cùng origin để dùng cookie phiên HttpOnly và kiểm tra CSRF. Agent có danh tính thiết bị riêng, xác minh chứng chỉ TLS và đối chiếu fingerprint đã cấu hình khi kết nối máy chủ.
- **WebSocket và đồng bộ.** Realtime báo cho Agent biết có thay đổi. Agent lấy chính sách qua API, kiểm tra chữ ký Ed25519, áp dụng rồi gửi phiên bản đã nhận hoặc kết quả thực thi. Nhờ đó phụ huynh phân biệt được lúc lưu quy tắc và lúc thiết bị áp dụng.
- **DNS, UDP và TCP.** Proxy xử lý DNS cổng 53. Với tên miền bị chặn, proxy có thể trả `REFUSED`; với miền cho phép, nó chuyển tiếp truy vấn. Hiệu lực phụ thuộc đường phân giải thực tế. DNS cache và DNS-over-HTTPS của trình duyệt có thể khiến một lượt truy cập không đi qua proxy.
- **Phạm vi thực thi trên Windows.** DNS tác động tới các ứng dụng dùng đường DNS của máy. Service xác định đúng tài khoản trẻ qua SID và phiên WTS cho hạn mức, quy tắc ứng dụng và khóa phiên. Tray hiển thị trạng thái trong phiên trẻ. SQLite lưu chính sách và sự kiện cục bộ khi đường truyền gián đoạn.

<img src="docs/images/child-overview.png" alt="Child UI hiển thị thời gian còn lại, thông báo và nút gửi yêu cầu" width="320">

## Tổ chức mã nguồn

| Đường dẫn | Nội dung |
| --- | --- |
| [src/](src/) | Parent Web, Child UI, các thành phần giao diện, chế độ demo và luồng dữ liệu thật. |
| [supabase/](supabase/) | Edge Function bằng TypeScript/Deno, migrations PostgreSQL, RPC, RLS và kiểm thử Backend. |
| [windows-agent/](windows-agent/) | Windows Service, Session Worker, Tray, IPC, DNS Proxy và mã đóng gói bằng PyInstaller/Inno Setup. |
| [scripts/](scripts/) | Công cụ phát triển, kiểm thử và khởi động môi trường Local LAN. |
| [docs/](docs/) | Đặc tả, [luồng trao đổi dữ liệu](docs/ARCHITECTURE.md), hướng dẫn triển khai và ảnh giao diện dùng dữ liệu mẫu. |

## Chạy thử

Cần Git và Node.js 22.13+ hoặc 24. Chạy tại thư mục gốc của bản clone.

```sh
npm ci
npm run dev -- --port 5180 --strictPort
```

Mở [trang đăng nhập local](http://127.0.0.1:5180/login), chọn **Xem bản demo**. Để ghép máy Windows và thử chức năng thực, làm theo [hướng dẫn Cloud và Local LAN](docs/DEPLOYMENT.md). Quy trình tạo bộ cài nằm trong [tài liệu đóng gói Windows](windows-agent/packaging/README.md).

## Bảo mật, minh bạch và quyền riêng tư

Agent hiển thị qua biểu tượng khay hệ thống và Child UI. Thao tác quản trị yêu cầu Windows xác thực quyền. RLS giới hạn dữ liệu theo chủ sở hữu. Khóa ký riêng và khóa mã hóa AES-GCM thuộc Backend. Trên Windows, DPAPI và ACL bảo vệ dữ liệu ghép nối. Tệp cấu hình phân phối chỉ chứa thông tin công khai như khóa xác minh Ed25519, fingerprint TLS và Supabase anon key. [Chi tiết về dữ liệu và quyền riêng tư](PRIVACY.md)
