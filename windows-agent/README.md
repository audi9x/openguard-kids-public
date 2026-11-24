# OpenGuard Kids Windows Agent

Agent Python 3.11+ cho Windows 10/11 x64. Service đọc chính sách đã ký, đếm thời gian, kiểm soát ứng dụng thuộc tài khoản trẻ đã ghép đôi, chạy DNS proxy và đồng bộ Supabase. Tray hiển thị trong phiên người dùng, cung cấp trạng thái idle/khóa, thông báo lý do, thực hiện LockWorkStation và mở giao diện React Child qua bridge cục bộ.

## Bộ cài Windows chung

Mã build và hướng dẫn tại [packaging/README.md](packaging/README.md). Bộ cài `dist/0.1.0/OpenGuardKids-Setup.exe` dùng chung cho mọi phụ huynh; checksum và trạng thái kiểm thử đi kèm `release-manifest.json`. Không nhúng mã ghép, token phụ huynh, service-role key hoặc private key. Bản hiện tại chưa được ký mã; không coi chữ ký hợp lệ của compiler Inno Setup là chữ ký của sản phẩm.

Cài bằng quyền Administrator, sau đó mở OpenGuard Kids trong tài khoản Windows chuẩn của trẻ. Cửa sổ ghép nhận mã 8 ký tự có hạn 10 phút từ Parent Dashboard. Service không quản lý khi chưa ghép hoặc không có Tray được xác thực. Bộ cài không tự đổi DNS: dùng mục **Cấu hình và khôi phục DNS** để chọn adapter phù hợp sau khi Agent/Tray hoạt động.

Gỡ bằng mục **Gỡ OpenGuard Kids** trong Start Menu hoặc Windows Apps. Trình gỡ dừng Service/Tray, khôi phục snapshot DNS trước khi xóa cấu hình/DPAPI/cache. Nếu khôi phục DNS lỗi, trình gỡ giữ các tệp để có thể sửa và thử lại. Offline uninstall xóa bí mật cục bộ; phụ huynh nên gỡ thiết bị trên Dashboard để thu hồi quyền phía máy chủ.

## Chuẩn bị và kiểm tra

~~~powershell
py -3 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe tests\run.py
~~~

Kiểm thử dùng file tạm trong .tmp, cổng loopback ngẫu nhiên và upstream DNS kiểm soát. Kết quả thực tế ở tests/test-results.json. Các bài này không cài service, đổi DNS của adapter hay khóa desktop.

## Chạy trong máy lab đã được đồng ý

Các lệnh source bên dưới phục vụ phát triển. Cơ chế xác thực Tray production yêu cầu EXE bất biến tại Program Files; Python đang chạy từ worktree ghi được không được coi là Tray production đáng tin. Dùng bộ cài và tài khoản chuẩn cho nghiệm thu thực thi Windows; không dùng việc unit test PASS để thay thế các phép thử đó.

Tạo tài khoản Windows chuẩn cho trẻ. Phụ huynh tạo mã ghép đôi từ Dashboard live. Lấy public anon/publishable key từ Supabase local hoặc project, cùng khóa xác minh chính sách do nhóm quản lý. Giữ API origin, CA và SHA-256 certificate pin độc lập với mã ghép.

Trong terminal quản trị ở thư mục Agent, khởi tạo cache và nhập mã ghép ở prompt.

~~~powershell
.venv\Scripts\python.exe -m ogk_agent init --supabase-url http://127.0.0.1:54321 --anon-key PUBLIC_KEY --child-sid S-1-5-21-... --device-name Lab-PC --insecure-local
.venv\Scripts\python.exe -m ogk_agent run
~~~

HTTP chỉ được phép khi ghi rõ --insecure-local và endpoint là loopback. Với endpoint HTTPS, cung cấp --certificate-sha256 và CA nếu dùng CA lab. Không có cơ chế tự hạ về HTTP khi TLS hoặc pin sai.

Trong phiên của chính tài khoản trẻ, chạy Tray bằng Python trong thư mục cài đặt có quyền đọc, cùng frontend đã build.

~~~powershell
.venv\Scripts\pythonw.exe -m ogk_agent tray --frontend-dir ..\dist
~~~

Biểu tượng hiện trong notification area và thông báo lúc khởi động. Nhấn biểu tượng để mở http://127.0.0.1:8766/child?agent=1. Bridge phục vụ riêng Child/assets và chuyển các thao tác Child tới named pipe có ACL cho SID đã ghép. Cookie HttpOnly/SameSite=Strict và CSRF bảo vệ thao tác ghi. Device JWT và refresh token nằm trong cache được bảo vệ, không đưa cho React.

Chỉ sau khi Agent và Tray hiển thị khỏe mạnh, quản trị viên chọn chính xác interface cần dùng DNS proxy.

~~~powershell
Get-NetAdapter
.venv\Scripts\python.exe -m ogk_agent dns-enable --interface-index 9
# Khôi phục khi dừng thử hoặc xử lý sự cố
.venv\Scripts\python.exe -m ogk_agent dns-restore
~~~

Proxy nghe UDP/TCP trên 127.0.0.1:53 và ::1:53. Cấu hình gốc IPv4/IPv6, bao gồm nguồn DHCP/static, được ghi trước khi thay đổi. Lỗi khởi động, lỗi proxy, mất Tray hoặc dừng runtime đều gọi khôi phục. Sau sự cố nguồn điện, chạy lệnh khôi phục nếu snapshot còn tồn tại. Cơ chế adapter cần được nghiệm thu trên máy lab trước sử dụng.

## Cài Windows Service

Đặt package Agent, interpreter và dependency dưới thư mục được bảo vệ trong Program Files. Lệnh cài từ worktree có thể sửa bởi trẻ bị từ chối. Cache/config mặc định ở %ProgramData%\OpenGuardKids, ACL chỉ SYSTEM và Administrators được ghi, khóa cache do DPAPI machine scope bảo vệ.

~~~powershell
# Từ bản cài đã được bảo vệ dưới Program Files
.venv\Scripts\python.exe -m ogk_agent service install
.venv\Scripts\python.exe -m ogk_agent tray-task --frontend-dir 'C:\Program Files\OpenGuardKids\dist'
.venv\Scripts\python.exe -m ogk_agent service start
# Gỡ trong terminal quản trị
.venv\Scripts\python.exe -m ogk_agent service stop
.venv\Scripts\python.exe -m ogk_agent dns-restore
.venv\Scripts\python.exe -m ogk_agent tray-task --remove
.venv\Scripts\python.exe -m ogk_agent service remove
~~~

SCM Recovery được cấu hình restart sau 60/120/300 giây. Task Tray dùng interactive token của SID trẻ và quyền thấp nhất. Service LocalSystem chỉ giao tiếp qua named pipe, không gọi API desktop. Windows không hỗ trợ mở khóa đăng nhập bằng lệnh thông thường. Lệnh mở khóa ở đây bỏ hạn chế OpenGuard và yêu cầu người dùng đăng nhập Windows như bình thường.

## Chính sách và dữ liệu

Agent xác minh chữ ký Ed25519 trên đúng payload UTF-8, pin khóa sau enrollment và từ chối hạ phiên bản. Chính sách có quota ngày thường/cuối tuần, lịch 7×48 và thời hạn bảy ngày. Sau hết hạn ngoại tuyến, lựa chọn của dự án là fail-open để duy trì học tập và tiếp cận hỗ trợ, kèm trạng thái minh bạch. Counter dùng đồng hồ monotonic và giữ high-water thời gian qua restart.

Sự kiện chỉ có bảy trường được đề bài cho phép. Tên miền được rút về registrable domain, tên ứng dụng không có đường dẫn. SQLite mã hóa payload bằng AES-GCM. Batch ID và nội dung được giữ nguyên khi retry. Grant time và command receipt được commit cùng transaction để tránh cộng trùng sau restart.

data/domain-classification.json là bộ kiểm thử hạ tầng gồm 20 hostname giáo dục từ danh mục chính thức và 180 tên miền trung tính thuộc example.net. Phần tử tổng hợp có cờ synthetic. Bộ này không tự áp vào policy live và không chứng minh đã phân loại nội dung 200 website thật.

Những phần còn cần nghiệm thu được ghi tại tests/test-results.json, gồm cài SCM, Tray/khóa trong tài khoản trẻ, DNS adapter, Supabase end-to-end, độ trễ Realtime và SafeSearch bằng trình duyệt.
