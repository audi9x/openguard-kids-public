import { LiquidDialog } from '@liquefy-ui/react';
import { Button } from './ui';
import './requirements-dialogs.css';

export function PrivacyDialog({ open, onClose, live = false }: { open: boolean; onClose: () => void; live?: boolean }) {
  return <LiquidDialog className="requirements-dialog privacy-dialog" open={open} onOpenChange={next => { if (!next) onClose(); }} title="Quyền riêng tư của gia đình" description="Con và bố mẹ đều được biết quy tắc và cách sử dụng dữ liệu." closeLabel="Đóng thông tin quyền riêng tư">
    <div className="requirements-detail-body">
      <h3>{live ? 'Dữ liệu của gia đình' : 'Dữ liệu của bản demo'}</h3>
      <p>{live ? 'Hồ sơ, chính sách, yêu cầu và báo cáo của gia đình được lưu trên Supabase. Tài khoản phụ huynh chỉ truy cập dữ liệu thuộc gia đình của mình. Bạn có thể gửi yêu cầu xóa toàn bộ dữ liệu của trẻ trong Hồ sơ.' : 'Hồ sơ do bạn nhập, quy tắc, yêu cầu và các số liệu mẫu được lưu trong trình duyệt này. Các tab cùng trình duyệt có thể chia sẻ dữ liệu demo. Bạn có thể xóa dữ liệu hoạt động hoặc đặt lại toàn bộ demo ở Cài đặt.'}</p>
      <h3>Thông tin sử dụng được phép ghi nhận</h3>
      <p>{live ? 'Agent gửi siêu dữ liệu gồm tên ứng dụng hoặc tên miền, thời lượng, loại hoạt động và dấu thời gian. Truy vấn DNS chỉ chứng minh số lần truy vấn, không cho biết thời lượng đọc website.' : 'Thiết kế hệ thống chỉ sử dụng tên ứng dụng, tên miền, thời lượng và dấu thời gian cho báo cáo. Bản demo hiện chưa thu thập hoạt động trên máy Windows.'}</p>
      <h3>Minh bạch với con</h3>
      <p>Con có thể xem hoạt động hôm nay và lịch sử thay đổi quy tắc. Con được gửi yêu cầu, báo website bị chặn nhầm và nhận phản hồi từ bố mẹ.</p>
      <h3>Thời hạn lưu trữ</h3>
      <p>{live ? 'Dữ liệu hoạt động có thời hạn lưu tối đa 90 ngày. Khi yêu cầu xóa, máy chủ gửi lệnh xóa bộ đệm đến Agent. Trạng thái hoàn tất được cập nhật sau xác nhận của từng thiết bị, kể cả thiết bị cần kết nối lại.' : 'Dữ liệu demo tồn tại đến khi bạn xóa trong trình duyệt. Yêu cầu của hệ thống thực tế là tự xóa dữ liệu hoạt động sau 90 ngày và đồng bộ yêu cầu xóa đến Agent. Cơ chế này sẽ được kiểm thử khi Backend và Agent được tích hợp.'}</p>
      <h3>Truy cập hỗ trợ an toàn</h3>
      <p>Website Tổng đài 111 và các cổng trường học đã cấu hình thuộc danh sách miễn chặn. Các chức năng khẩn cấp của hệ điều hành phải luôn truy cập được.</p>
    </div>
    <div className="dialog-actions"><Button onClick={onClose}>Đã hiểu</Button></div>
  </LiquidDialog>;
}
