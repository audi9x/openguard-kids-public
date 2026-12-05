# OpenGuard Kids · Luồng trao đổi dữ liệu

## Từ Parent Web đến Windows

1. Parent Web gửi yêu cầu HTTPS cùng origin tới `/api/*`. Trên Cloud, Vercel chuyển tiếp đường dẫn tới `ogk-api`. Trong môi trường LAN, Gateway chuyển tiếp tới Edge Function trên máy chủ. [Định tuyến trên Vercel](../vercel.json) · [Gateway Local](../scripts/local-lan-gateway.mjs)
2. Backend xác thực phiên phụ huynh, kiểm tra quyền trên hồ sơ trẻ và lưu thay đổi trong PostgreSQL. Chính sách có phiên bản và chữ ký Ed25519. [Edge Function](../supabase/functions/ogk-api/handler.ts) · [Schema, RLS và RPC](../supabase/migrations/)
3. Agent nhận tín hiệu qua WebSocket và đồng bộ qua HTTPS. Sau khi kiểm tra chữ ký, phiên bản và thời hạn, Agent dùng chính sách trên máy. Heartbeat và phản hồi lệnh giúp Parent Web hiển thị kết quả mà thiết bị đã xác nhận. [Realtime](../windows-agent/ogk_agent/realtime.py) · [Kiểm tra chính sách](../windows-agent/ogk_agent/policy.py) · [Vòng đời Service](../windows-agent/ogk_agent/runtime.py)

## Trên máy Windows

Child UI kết nối tới bridge HTTP trên loopback. Named pipe nối các tiến trình cục bộ với Service. Service kiểm tra danh tính bên gọi và phiên Windows. Tray hiển thị trạng thái cho trẻ; Session Worker quan sát đúng phiên tài khoản chuẩn đã ghép. Khi đổi phiên đăng nhập, Service xác minh lại sự hiện diện của Tray trước khi tiếp tục quản lý phiên trẻ. [Child Bridge](../windows-agent/ogk_agent/bridge.py) · [IPC](../windows-agent/ogk_agent/ipc.py) · [Session Worker](../windows-agent/ogk_agent/session_worker.py)

DNS Proxy phục vụ UDP/TCP trên cổng 53. Để kết luận tính năng lọc đang hoạt động, Agent kiểm tra cả listener và đường DNS hệ thống. Sự kiện DNS cho biết lượt truy vấn hoặc quyết định chặn. Thời lượng sử dụng được ghi riêng theo ứng dụng Windows. [DNS Proxy](../windows-agent/ogk_agent/dns.py) · [Service và trạng thái bảo vệ](../windows-agent/ogk_agent/runtime.py)
