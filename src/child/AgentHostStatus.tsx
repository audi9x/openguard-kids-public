import { useState } from 'react';
import { Info, Monitor, ShieldCheck } from 'lucide-react';
import { Button, Panel } from '../components/ui';
import { cloudConnection } from './presentation';
import './agent-status.css';

export interface AgentHostInfo {
  version: string;
  service_state: 'running' | 'stopped' | 'disabled' | 'missing' | 'unknown';
  paired: boolean;
  can_pair: boolean;
  reason: string;
  message?: string;
}

const serviceLabels: Record<AgentHostInfo['service_state'], string> = {
  running: 'Đang chạy', stopped: 'Đang dừng', disabled: 'Đã vô hiệu hóa',
  missing: 'Chưa được cài', unknown: 'Chưa đọc được trạng thái',
};

export default function AgentHostStatus({ info, error, viewOnly, ipc = 'Chưa xác minh', cloud, issue, onBack, onRefresh, onPair }: {
  info: AgentHostInfo; error?: string; viewOnly: boolean; ipc?: string;
  cloud?: { online: boolean; last_sync: string | null; network_error?: string | null };
  issue?: 'bridge' | 'ipc' | 'policy';
  onBack?(): void; onRefresh(): void; onPair(): Promise<void>;
}) {
  const [pending, setPending] = useState(false);
  const [notice, setNotice] = useState('');
  async function pair() {
    if (pending) return;
    setPending(true); setNotice('');
    try { await onPair(); setNotice('Đã yêu cầu mở cửa sổ nhập mã. Xác nhận UAC của Windows nếu được hỏi.'); }
    catch (cause) { setNotice(cause instanceof Error ? cause.message : 'Chưa mở được cửa sổ nhập mã.'); }
    finally { setPending(false); }
  }
  return <main className="child-experience"><section className="child-companion child-agent-status" aria-label="Trạng thái OpenGuard Kids">
    <header className="child-companion-header">
      <div className="child-brand"><span><ShieldCheck size={22} /></span><strong>OpenGuard Kids<small>Người bạn đồng hành</small></strong></div>
      <span className="child-connection"><Monitor size={12} />Trên máy này</span>
    </header>
    <div className="child-intro"><h1>{info.paired ? 'Trạng thái ứng dụng' : 'Kết nối với gia đình'}</h1>
      <p>{info.message || (info.paired ? 'Bạn có thể xem trạng thái OpenGuard Kids tại đây.' : 'Phụ huynh tạo mã trong mục Gia đình và thiết bị để ghép máy tính.')}</p>
    </div>
    <Panel glass className="child-agent-status-panel"><dl>
      <div><dt>Phiên bản</dt><dd>{info.version}</dd></div>
      <div><dt>Windows Service</dt><dd>{serviceLabels[info.service_state] || serviceLabels.unknown}</dd></div>
      <div><dt>Ghép thiết bị</dt><dd>{info.paired ? 'Đã có liên kết' : 'Chưa ghép đôi'}</dd></div>
      <div><dt>Kết nối IPC với Service</dt><dd>{ipc}</dd></div>
      <div><dt>Kết nối Cloud</dt><dd>{cloudConnection(cloud)}</dd></div>
    </dl></Panel>
    <div className="child-agent-status-notice"><Info size={17} /><p>Hạn mức, khóa máy và quy tắc ứng dụng áp dụng trong tài khoản trẻ đã ghép. Lọc DNS do Service quản lý trên toàn Windows khi được bật.{viewOnly && ' Chế độ xem này chỉ hiển thị trạng thái.'}</p></div>
    {info.service_state === 'disabled' && <p className="child-agent-status-detail">Service đang bị vô hiệu hóa. Ứng dụng giữ nguyên trạng thái này; phụ huynh cần kiểm tra lý do trước khi bật lại bằng quyền Administrator.</p>}
    {error && <p className="child-agent-status-detail" role="alert">{issue === 'policy' ? 'Chính sách' : issue === 'ipc' ? 'Kết nối IPC' : 'Kết nối giao diện'}: {error}</p>}
    {notice && <p className="child-agent-status-detail" role="status">{notice}</p>}
    <div className="child-agent-status-actions">
      {onBack && <Button tone="quiet" onClick={onBack}>Về trang chính</Button>}
      {info.can_pair && <Button tone="primary" disabled={pending} onClick={() => { void pair(); }}>{pending ? 'Đang mở…' : 'Nhập mã ghép đôi'}</Button>}
      <Button tone="quiet" onClick={onRefresh}>Cập nhật trạng thái</Button>
    </div>
  </section></main>;
}
