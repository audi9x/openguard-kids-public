# Dữ liệu và quyền riêng tư OpenGuard Kids

Đánh giá ngày 15 tháng 11 năm 2026. Frontend có hai đường dữ liệu riêng: demo trong trình duyệt và chế độ đăng nhập dùng Supabase thật. Frontend Production chạy tại https://mmt-ogk.vercel.app, gọi API cùng origin qua Vercel tới Supabase Cloud. Đường đăng nhập ứng dụng đã khóa900 giây sau năm lần sai bằng Edge/RPC Free; GoTrue trực tiếp vẫn nằm ngoài cơ chế này và được nêu riêng bên dưới. Agent Windows0.1.0 giữ nguyên sau đợt sửa lockout/import/focus; các phép thử bản cài trước đây không được coi là nghiệm thu toàn bộ Windows. Child có demo riêng và bridge local vào Service; HTTP bridge dưới tài khoản trẻ chuẩn đã kiểm thử, nhưng browser trong secondary-logon lab chưa đạt. Các nghiệm thu OS dài đã được người dùng tạm hoãn.

## Dữ liệu trong chế độ kết nối thật

Các trường dưới đây có trong schema hoặc giao thức hiện tại. Thời hạn ghi dưới đây mô tả source, không khẳng định tác vụ retention đã được đo qua đủ 90 ngày trên production.

| Trường hoặc nhóm trường | Mục đích | Thời hạn lưu trong source | Ai được phép xem |
| --- | --- | --- | --- |
| Supabase Auth: ID, email, password hash, app metadata và phiên Auth | Xác thực tài khoản và thiết bị | Theo vòng đời tài khoản/phiên Auth; lịch lưu log của nhà cung cấp chưa được audit | Backend/Auth; giao diện chỉ nhận thông tin tài khoản cần thiết, không nhận hash hoặc token thiết bị |
| Profile: ID, tên AES-GCM, vai trò, thời điểm tạo | Nhận diện phụ huynh đã đăng nhập | Đến khi xóa tài khoản Auth tương ứng | Backend giải mã tên cho tài khoản đó; role admin không tự cấp quyền đọc gia đình khác |
| Child: ID, parent_id, tên AES-GCM, tuổi, thời điểm tạo | Tách hồ sơ và chính sách từng trẻ | Đến khi yêu cầu xóa; giữ trạng thái tối thiểu trong lúc chờ Agent xác nhận | Phụ huynh sở hữu và Backend; child-view chỉ dữ liệu thuộc trẻ của thiết bị đã ghép |
| Device: ID, child_id, tên AES-GCM, fingerprint hash, heartbeat, thời lượng, quota, phiên bản và trạng thái khóa/thu hồi | Ghép đúng thiết bị, đồng bộ và hiển thị trạng thái | Đến khi xóa trẻ; sau purge ACK, tên/fingerprint/bí mật phục hồi được xóa khỏi bản ghi thiết bị | Parent sở hữu và device theo RLS; fingerprint hash và thông tin định danh Auth không trả qua family API |
| `devices.runtime_status`, `devices.runtime_status_at`: trạng thái DNS, cờ tương thích thu thập website, phiên bản quy tắc trình duyệt cũ và thời điểm báo | Hiển thị trạng thái gần nhất của thiết bị. Agent hiện báo thu thập website là `false` và phiên bản trình duyệt là `null` | Ghi đè khi thiết bị báo lại, đi theo vòng đời bản ghi thiết bị | Backend, phụ huynh sở hữu và thiết bị đã xác thực trong phạm vi API/RLS |
| Sự kiện `website_usage` lịch sử: bảy trường của bảng sự kiện | Giữ dữ liệu thời lượng đã có từ phiên bản cũ trong thời hạn đã công bố | Tối đa 90 ngày hoặc đến khi xóa dữ liệu trẻ | Phụ huynh sở hữu và child-view của chính trẻ |
| Policy: document, phiên bản, payload, chữ ký và public key | Áp dụng và kiểm tra toàn vẹn quy tắc | Đến khi xóa trẻ; không thuộc job xóa event 90 ngày | Parent sở hữu và child-view của trẻ; payload có tên người đặt luật để giải thích cho con |
| File import CSV/TXT và preview trong bộ nhớ trình duyệt: dòng, hostname, trạng thái hợp lệ/trùng/lỗi/miễn chặn | Cho Parent kiểm tra trước khi xác nhận; loại đường dẫn/query của URL, giữ hostname đã chuẩn hóa | File/preview chỉ trong bộ nhớ khi dialog mở; chỉ hostname đã xác nhận được lưu trong policy theo thời hạn policy | Người thao tác trên phiên trình duyệt; Backend chỉ nhận policy của Parent sở hữu, không nhận file hoặc URL đầy đủ; nội dung file không ghi vào log |
| Request: loại, phút/app/domain, lời nhắn AES-GCM, trạng thái, người và thời điểm quyết định | Ghi nhận tiếng nói và phản hồi cho trẻ | Yêu cầu đã xử lý: 90 ngày; yêu cầu đang chờ: đến khi xử lý hoặc xóa trẻ | Parent sở hữu; device của trẻ xem qua API được xác thực |
| Command: loại, payload, trạng thái, thời điểm gửi/nhận/thực thi, kết quả, idempotency key | Theo dõi lệnh và chống thực hiện trùng | 90 ngày; hạn nhận lệnh thông thường là 5 phút | Parent sở hữu và đúng device nhận lệnh |
| Audit: child_id, actor_id, IP, thời gian, action, giá trị trước/sau và phiên bản | Giải thích ai thay đổi quy tắc và chống sửa lịch sử từ client | 90 ngày hoặc đến khi xóa trẻ | Parent sở hữu và child-view của trẻ, chỉ đọc |
| Browser session: hash cookie, user_id, token/CSRF mã hóa AES-GCM, hạn và lease refresh | Duy trì phiên HttpOnly, refresh an toàn và thu hồi phía server | Hết hiệu lực sau 12 giờ; logout xóa ngay; job hằng ngày dọn bản ghi hết hạn | Chỉ Backend; cookie không đọc được bằng JavaScript; frontend chỉ giữ CSRF trong bộ nhớ |
| Enrollment: hash mã ghép, child_id, tên thiết bị AES-GCM, expiry, lease, receipt AES-GCM | Ghi nhận ghép đôi được Parent cho phép và xử lý retry | Mã có hiệu lực 10 phút; job hằng ngày xóa bản ghi đã hết hạn hơn một ngày | Parent nhận mã mới; chỉ Backend truy cập bảng/receipt |
| Login attempts (`ogk_private.login_attempts`): account_hash HMAC, failures, locked_until, attempt_id, attempt_until, updated_at | Khóa đường đăng nhập ứng dụng sau5 lần sai, kiểm tra trước Auth và chống yêu cầu đồng thời vượt hạn bằng lease/fencing | Khóa900 giây, lease30 giây; thành công reset counter; job retention hằng ngày dọn bản ghi không cập nhật hơn90 ngày. Không có user_id nên không tự xóa theo FK tài khoản | Chỉ Backend qua RPC có quyền service-role; RLS bật, anonymous/authenticated không đọc bảng hoặc gọi RPC. Không lưu email gốc, mật khẩu nhập sai hoặc IP trong bảng này |
| Password attempts cũ (`ogk_private.password_attempts`): user_id, failures, locked_until, updated_at | Trạng thái di sản của Auth hook đã tắt; không phải cơ chế khóa hiện tại | Dữ liệu cũ, nếu có, gắn vòng đời tài khoản Auth; không lưu mật khẩu nhập sai | Schema private, không trả cho frontend; hook không được bật hoặc sử dụng trong đợt sửa này |
| Rate limit: bucket, hash có khóa của IP/nhãn client, cửa sổ và số lần thử | Hạn chế lạm dụng API; ngân sách peer luôn được tính, nhãn Vercel chỉ thêm ngân sách chặt hơn và không thay peer | Job hằng ngày dọn cửa sổ cũ hơn một ngày; không lưu IP gốc hoặc header thô trong bảng | Chỉ Backend; không có debug endpoint/log IP được thêm để kiểm thử |
| Event batch: device_id, batch_id, digest, received_at; purge receipt: device_id, token hash, generation, expiry | Chống gửi trùng và xác nhận xóa khi thiết bị kết nối lại | Batch: 90 ngày; receipt: 7 ngày và job dọn hằng ngày | Chỉ Backend; purge token gốc không trả cho Parent |

`parent` và `admin` được lưu trong profile; `child-view` được gắn vào app metadata của định danh thiết bị khi ghép đôi. Đăng ký thông thường luôn tạo `parent`. Không có chức năng tự cấp admin hoặc dashboard admin. Các vai trò vẫn bị giới hạn bởi quyền sở hữu ở Backend và RLS. Supabase Auth dùng bcrypt theo ngoại lệ đã được người dùng chấp nhận.

Production yêu cầu mật khẩu tối thiểu mười ký tự ở provider và facade, JWT mới có hạn900 giây, cookie phụ huynh có hạn12 giờ. Login của ứng dụng đi qua Edge: cùng một phản hồi chung cho địa chỉ có/không có tài khoản, lần sai thứ5 đặt khóa900 giây trước khi cho phép gọi Auth tiếp; đúng mật khẩu trong khi khóa cũng bị từ chối. Bộ đếm dùng HMAC từ email đã chuẩn hóa với khóa hiện có, không thêm hoặc thay Production secret. Helper Production cố định `SELECT 900`, không có chế độ10 giây. SQL test chỉ thay helper trong transaction rồi `ROLLBACK`. [Kiểm thử Production](docs/testing/fix3-production-api-results.json), [quyền/RLS/duration](docs/testing/fix3-production-cloud-config.json), [test Local](docs/testing/login-lockout-results.json).

Giới hạn của Supabase Free: endpoint password grant GoTrue trực tiếp vẫn cấp JWT với mật khẩu đúng sau khi đường đăng nhập ứng dụng đã bị khóa; phép thử Production quan sát HTTP200. Token đó không tạo hoặc thay thế cookie HttpOnly của ứng dụng, nhưng cơ chế Edge không được coi là khóa toàn bộ provider. Không dùng hook trả phí, không đổi provider; F5.1 giữ Partial. Đường ứng dụng đã được quan sát hết khóa tự nhiên, đăng nhập lại sau960 giây. [API](docs/testing/fix3-production-api-results.json), [UI thật](docs/testing/fix3-production-ui-results.json).

Phép đo IP Production ban đầu FAIL:35 request đều400, không429 khi chọn phần tử cuối X-Forwarded-For qua nhiều proxy. Bản sửa dùng peer do ingress nền tảng cung cấp làm ngân sách bắt buộc và thêm ngân sách cho nhãn Vercel; header Vercel không được coi là bằng chứng xác thực ở URL Cloud trực tiếp. Peer có thể là proxy/NAT và ngân sách được dùng chung; không khẳng định đây luôn là IP riêng của từng người dùng cuối. [Vercel](docs/testing/fix3-production-rate-limit-vercel.json) và [Cloud trực tiếp](docs/testing/fix3-production-rate-limit-direct.json) đều trả429 ởrequest31; xoay nhãn Vercel trực tiếp không bỏ qua peer floor. Các biến thể giả mạo còn bị gateway403 hoặc handler429, được ghi tách biệt. [FAIL trước sửa](docs/testing/fix3-production-rate-limit-before.json) và [Local3/3](docs/testing/request-ip-local-results.json) vẫn được giữ. Không xuất header/IP thô hoặc reset counter Production để làm phép thử đạt; dữ liệu counter giữ thời hạn server bình thường.

Danh mục272 hostname/sáu nhóm là dữ liệu công khai được chọn thủ công, dùng để tạo/gộp policy; đây không phải danh sách website trẻ đã truy cập. DNS/HEAD chỉ xác minh tồn tại và phản hồi hạn chế, không chứng nhận mọi nội dung theo độ tuổi. Import giữ allowlist trường học, Tổng đài111 và ngoại lệ; Backend chỉ lưu khi Parent xác nhận, trong một policy version nguyên tử. [Danh mục và phạm vi kiểm chứng](docs/testing/website-catalog-results.json).

Xóa dữ liệu trẻ xóa event, request, policy và audit phía server, thu hồi/đánh dấu thiết bị và chờ xác nhận xóa bộ đệm. Trạng thái chờ không được coi là đã xóa trên Windows. Tài khoản phụ huynh không bị xóa bởi thao tác xóa một trẻ. Tính đúng của cache và quyền Windows cần nghiệm thu Agent riêng.

## Dữ liệu trong Windows Agent

Agent chỉ áp dụng cho SID Windows đã được ghép và công khai bằng Tray. Không thu nội dung cửa sổ, phím gõ, ảnh màn hình, tin nhắn hoặc URL đầy đủ. Đường dẫn executable được đọc tạm để tính SHA-256/kiểm tra an toàn, không phải trường event gửi lên server. Việc chạy test không cho phép thu dữ liệu của tài khoản hoặc máy khác.

| Trường hoặc nhóm trường cục bộ | Mục đích | Thời hạn lưu trong source | Ai xem được |
| --- | --- | --- | --- |
| Config: Supabase origin, anon key công khai, certificate pin, public policy key, child SID, DNS upstream/port, IPC name, địa chỉ Child bridge | Kết nối đúng Backend, xác minh policy và ràng buộc tài khoản Windows | Đến khi gỡ Agent hoặc hoàn tất purge | Config dưới ProgramData chỉ SYSTEM/Administrators đọc/ghi; installer chỉ chứa cấu hình công khai, không chứa SID/mã ghép hoặc token riêng của phụ huynh |
| DPAPI blob của cache key; nonce/tag AES-GCM theo bản ghi | Giải mã cache bởi thành phần được phép và phát hiện sửa ciphertext | Đến khi gỡ cài hoặc purge hoàn tất | SYSTEM/Administrators theo ACL; khóa máy được DPAPI bảo vệ, không chuyển tới React |
| Settings mã hóa: device_id, child_id, access/refresh/purge token và expiry, policy envelope/version, generation, device name, last_sync | Định danh riêng, refresh, đồng bộ và phục hồi offline | Đến khi thu hồi/gỡ/purge; lúc purge chỉ giữ device ID và purge token cần cho ACK | Service; Admin có quyền máy. Child chỉ nhận DTO phù hợp qua IPC, không nhận native tokens |
| Counter mã hóa: day, used_seconds, extra_seconds, wall_high_water, warned và grace_remaining; app_seconds theo ID/hash | Quota, chống hoàn giờ khi lùi clock và giữ grant qua restart | Counter/app budget đặt lại khi sang ngày tin cậy; xóa khi purge hoặc gỡ | Service; Child đọc tổng thời gian còn lại, không đọc key/cache thô |
| Local event: id, at, generation, batch_id, encrypted payload gồm đúng7 trường event | Đệm activity khi offline, batch chống trùng | Xóa sau ACK hoặc tối đa90 ngày theo retention; purge/gỡ xóa cache | Service; Parent/child-view chỉ xem dữ liệu đã đồng bộ hoặc DTO được phép |
| Batch: id, generation; command receipt: id, status, encrypted result | Retry batch nguyên nội dung và không cộng grant hai lần | Batch đến khi ACK/retention; command receipt đến purge/gỡ, chưa có job90 ngày riêng cho receipt | Service; Child chỉ thấy trạng thái/thông báo phù hợp |
| Request outbox: id, created_at, state, encrypted payload và error_code | Lưu yêu cầu trước khi gửi, retry cùng UUID và hiển thị queued/failed trung thực | Đến khi server ACK, retention90 ngày hoặc purge/gỡ | Service và Child đã xác thực qua bridge; note vẫn mã hóa trên đĩa |
| Child reports/audit/requests cache mã hóa | Cho trẻ đọc số liệu và phản hồi gần nhất khi mạng lỗi | Bị thay khi đồng bộ, xóa purge/gỡ; source chưa có TTL90 ngày riêng cho bản snapshot cache | Service và đúng SID trẻ qua bridge; không phải API công khai cho mọi tài khoản Windows |
| Notice history trong RAM: id, title, message, created_at và tên miền đăng ký cho lượt chặn website | Giải thích quota, ứng dụng, website và phản hồi Parent. DNS bị từ chối xuất hiện trong Child UI để trẻ xem lý do, người đặt quy tắc và gửi yêu cầu xem xét | Tối đa 50 mục, mất khi Service restart hoặc purge | Tray và Child đã xác thực. Lượt chặn DNS chỉ xuất hiện trong Child UI |
| Sự kiện bị API từ chối: ID, thời điểm, mã lỗi và payload mã hóa | Cô lập bản ghi không hợp lệ để các sự kiện hợp lệ còn lại tiếp tục đồng bộ | Tối đa 90 ngày kể từ thời điểm sự kiện hoặc đến khi purge | Service qua cache mã hóa cục bộ |
| DNS recovery snapshot: adapter GUID/index, IPv4/IPv6 resolvers và nguồn DHCP/static | Phục hồi đúng adapter sau lỗi, dừng hoặc gỡ | Giữ đến khi restore thành công; không xóa snapshot lỗi chỉ để báo thành công | SYSTEM/Administrators; không đưa vào báo cáo sử dụng của trẻ |
| Diagnostic log: thời điểm, mức và loại lỗi | Chẩn đoán mạng/Service và phục hồi | Log dưới thư mục bảo vệ đến khi gỡ; chưa có log rotation90 ngày riêng | SYSTEM/Administrators; code/mật khẩu/token không được ghi vào log |

Bảng này nêu cả giới hạn retention còn tồn tại trong source; không tuyên bố mọi artifact local đã đạt90 ngày chỉ vì event retention đã có. Bộ thử66/66 là kiểm thử cô lập. Lab đã đọc counter/receipt mã hóa thật và gỡ bản cài hiện tại thành công; toàn bộ offline cache/purge qua mất mạng/reboot, browser Child trong phiên logon riêng và ranh giới retention vẫn cần nghiệm thu tiếp. Xem [báo cáo Windows Agent](docs/testing/windows-agent-acceptance.md).

Installer phát hành là một file dùng chung, tải công khai từ vùng riêng `agent-releases`; chỉ chứa binary, frontend và public release config. Không cần service-role để tải. [Nút tải Parent Production](docs/testing/agent-production-results.json) đã tải thật và so SHA-256/kích thước đúng bản đã cài/gỡ trong lab. Bản 0.1.0 có trạng thái `NotSigned`; [truy vấn Defender](docs/testing/agent-defender-results.json) không thực hiện được do `CimException`, SmartScreen chưa nghiệm thu. Public SHA-256 xác nhận byte tải, không thay cho chữ ký nhà phát hành, kết quả quét malware hoặc nghiệm thu toàn bộ tính năng.

[Host cleanup 7/7](docs/testing/agent-host-cleanup-results.json) và [Cloud cleanup 2/2](docs/testing/agent-cloud-cleanup-results.json) xác nhận lượt lab đã xóa đúng tài khoản/profile Windows, file credentials DPAPI, gia đình/device Auth identities và private fixture credentials được tạo riêng. DACL desktop/window station đã phục hồi. Việc này không chứng minh toàn bộ luồng Parent delete → Agent offline → purge cache đã nghiệm thu; chỉ là dọn dữ liệu kiểm thử theo đúng SID/ID đã xác định.

## Dữ liệu đang có trong demo

| Trường hoặc nhóm trường | Mục đích | Thời hạn lưu thực tế | Ai xem được hiện tại |
| --- | --- | --- | --- |
| Tên phụ huynh, email, tên trẻ, tuổi, tên thiết bị do người dùng nhập | Hiển thị hồ sơ demo | Đến khi đặt lại hoặc xóa dữ liệu trình duyệt | Các tab cùng origin và người có quyền truy cập hồ sơ trình duyệt |
| Quota, lịch 7×48, quy tắc app/domain, SafeSearch, nhóm website, trường học miễn chặn | Xem trước và chỉnh sửa chính sách | Đến khi đặt lại hoặc xóa dữ liệu trình duyệt | Parent và màn hình quy tắc Child |
| Yêu cầu, lời nhắn tùy chọn, kết quả và thông báo | Demo trao đổi Parent–Child | Đến khi xóa hoạt động demo, đặt lại hoặc xóa trình duyệt | Parent và Child dùng chung demo |
| Tên ứng dụng, tên miền, số phút và lượt chặn mẫu | Kiểm tra giao diện báo cáo | Đến khi xóa hoạt động demo, đặt lại hoặc xóa trình duyệt | Parent và màn hình hoạt động Child |
| Người chỉnh quy tắc, thời gian, phiên bản, giá trị trước và sau | Nhật ký thay đổi minh bạch | Đến khi đặt lại hoặc xóa trình duyệt | Parent và Child dùng chung demo |

Demo chưa có phân quyền người dùng. Hai route Parent và Child cùng đọc dữ liệu trình duyệt. Việc xóa hoạt động demo xóa báo cáo, thời lượng, lượt chặn mẫu, yêu cầu và thông báo, đồng thời giữ hồ sơ, cấu hình và nhật ký quy tắc. Thao tác này chưa đáp ứng yêu cầu xóa toàn bộ dữ liệu của trẻ trên server và Agent.

## Hợp đồng sự kiện theo đề bài

Sự kiện Agent gửi gồm bảy trường dưới đây. Kết quả theo từng luồng Windows, Cloud và giao diện được ghi trong [báo cáo nghiệm thu VMware](docs/testing/ogk-full-acceptance-vm.md).

| Trường | Mục đích | Thời hạn lưu yêu cầu | Ai được phép xem |
| --- | --- | --- | --- |
| ts | Tổng hợp hoạt động theo thời gian | Tối đa 90 ngày | Phụ huynh sở hữu và child-view của chính trẻ |
| device_id | Xác định thiết bị gửi sự kiện | Tối đa 90 ngày trong sự kiện | Phụ huynh sở hữu và child-view của chính trẻ |
| child_id | Tách dữ liệu từng trẻ | Tối đa 90 ngày trong sự kiện | Phụ huynh sở hữu và child-view của chính trẻ |
| type | Phân loại sự kiện theo danh sách đóng trong đề | Tối đa 90 ngày | Phụ huynh sở hữu và child-view của chính trẻ |
| subject | Tên ứng dụng hoặc tên miền cấp hai, không kèm URL | Tối đa 90 ngày | Phụ huynh sở hữu và child-view của chính trẻ |
| duration_sec | Cộng thời lượng sử dụng | Tối đa 90 ngày | Phụ huynh sở hữu và child-view của chính trẻ |
| policy_id | Giải thích chính sách liên quan đến sự kiện | Tối đa 90 ngày trong sự kiện | Phụ huynh sở hữu và child-view của chính trẻ |

Các type được phép là app_start, app_stop, domain_query, blocked_app, blocked_domain, quota_warning, locked, unlock_request và override_granted. Khóa chống trùng thuộc giao thức vận chuyển và lưu trữ, không phải nội dung hoạt động cá nhân bổ sung.

Agent LAB chỉ tạo chín loại sự kiện này. Dữ liệu `website_usage` đã lưu từ phiên bản cũ được giữ theo chính sách lưu trữ hiện có. Truy vấn DNS chỉ ghi tên miền đăng ký, thời điểm và kết quả cho phép hoặc từ chối. Thời lượng sử dụng được tính theo ứng dụng Windows.

## Kiểm chứng khi tích hợp hệ thống

Phải kiểm tra RLS và quyền sở hữu ở tầng truy vấn, quyền child-view chỉ đọc dữ liệu của chính trẻ, tác vụ tự xóa sau 90 ngày, cùng yêu cầu xóa đồng thời ở Supabase và SQLite Agent. Cần kiểm thử Agent ngoại tuyến nhận lệnh xóa sau khi kết nối lại mà không gửi lại dữ liệu đã xóa.

Tài liệu gốc yêu cầu nhật ký kiểm toán có người sửa, thời gian, IP, giá trị trước và sau. Demo chỉ lưu người sửa do hồ sơ cung cấp, thời gian và giá trị trước/sau. API thật dùng danh tính đã xác thực và IP do gateway chuyển tiếp; source dọn audit sau 90 ngày. Cách xác định IP qua chuỗi proxy Vercel/Cloud còn cần kiểm chứng trong môi trường triển khai thực.

Website Tổng đài 111 được xác minh từ trang giới thiệu chính thức. Các tên miền trường học do phụ huynh cấu hình được đưa vào danh sách miễn chặn trong demo. Cơ chế giữ đường truy cập khẩn cấp khi khóa Windows còn cần nghiệm thu trên máy lab. [Nguồn Tổng đài 111](https://tongdai111.vn/sites/gioi-thieu)

Mọi triển khai phải tuân theo giới hạn thu thập và phạm vi sử dụng trong đề bài gốc. Việc chọn Supabase và Vercel là quyết định hạ tầng của dự án, không cho phép gửi dữ liệu đến dịch vụ phân tích hoặc bên nhận khác.
