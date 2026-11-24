import { ShieldCheck } from 'lucide-react';
import { Button, Panel } from '../components/ui';
import ChildFrame from './ChildFrame';
import type { AgentHostInfo } from './AgentHostStatus';

export default function ChildStartupHome({ host, viewer, loading, error, issue, onStatus, onRefresh, onPair }: {
  host: AgentHostInfo | null; viewer: boolean; loading: boolean; error: string; issue: 'bridge' | 'ipc' | 'policy';
  onStatus(): void; onRefresh(): void; onPair(): void;
}) {
  const unpaired = host?.paired === false;
  const title = unpaired ? 'Chưa ghép thiết bị' : viewer ? 'Chế độ xem trên máy này'
    : error ? issue === 'policy' ? 'Chưa có chính sách của con' : 'Chưa đọc được dữ liệu của con' : 'Đang đọc dữ liệu trên máy';
  const description = unpaired ? 'Bố mẹ cần ghép máy này với gia đình để con xem thời gian và gửi yêu cầu.'
    : viewer ? host?.message || 'Phiên này chỉ xem trạng thái. Dữ liệu của trẻ không được mở trong tài khoản này.'
    : error ? issue === 'policy' ? error : issue === 'ipc' && host?.service_state === 'running'
      ? 'Windows Service đang chạy; kết nối IPC từ giao diện chưa sẵn sàng. Chưa xác minh kết nối Cloud.'
      : 'Chưa liên lạc được với Agent trên máy. Bố mẹ có thể xem chi tiết trạng thái.'
    : 'Con chờ một chút để xem thời gian và quy tắc trên máy này nhé.';
  return <ChildFrame agent pending connection={loading ? 'Đang tải trạng thái' : 'Cloud chưa xác minh'} onStatus={host ? onStatus : undefined}>
    <div className="child-home" aria-busy={loading}>
      <div className="child-intro"><h1>Xin chào, con!</h1><p>Một chút học hỏi, một chút khám phá.</p></div>
      <Panel glass className="child-time-panel child-time-pending">
        <div className={`child-gauge-placeholder${loading ? ' child-skeleton' : ''}`} aria-label={loading ? 'Đang tải thời gian còn lại' : 'Chưa có dữ liệu thời gian'}><strong>—</strong><span>{loading ? 'Đang tải thời gian' : 'Chưa có dữ liệu'}</span></div>
        <p>{loading ? 'Đang đọc thời gian sử dụng…' : 'Thời gian sẽ hiện khi có dữ liệu của con.'}</p>
      </Panel>
      <div className="child-device-state"><span><ShieldCheck size={19} /></span><div><strong>{title}</strong><p role={error ? 'status' : undefined}>{description}</p></div></div>
      <div className="child-startup-actions">
        {host?.can_pair && <Button tone="primary" onClick={onPair}>Xem cách ghép thiết bị</Button>}
        {!loading && !viewer && <Button tone="quiet" onClick={onRefresh}>Thử kết nối lại</Button>}
      </div>
    </div>
  </ChildFrame>;
}
