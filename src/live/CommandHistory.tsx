import { useState } from 'react';
import { LiquidDialog } from '@liquefy-ui/react';
import { Button, EmptyState, Pager } from '../components/ui';
import { useFamilyConnection } from './FamilyProvider';

const commandLabels = { lock: 'Khóa máy', unlock: 'Mở khóa quy tắc', grant_time: 'Cộng thời gian', purge: 'Xóa bộ đệm' };
const statusLabels = { pending: 'Đang gửi · chờ Agent nhận', received: 'Agent đã nhận', executed: 'Đã thực thi', failed: 'Thất bại' };

export default function CommandHistory({ open, onClose }: { open: boolean; onClose: () => void }) {
  const connection = useFamilyConnection();
  const [page, setPage] = useState(1);
  const device = connection.loaded?.device;
  const commands = connection.loaded?.family.commands.filter(command => command.device_id === device?.id) ?? [];
  const current = Math.min(page, Math.max(1, Math.ceil(commands.length / 3)));
  return <LiquidDialog className="requirements-dialog" open={open} onOpenChange={next => { if (!next) { setPage(1); onClose(); } }} title="Trạng thái lệnh" description={device?.name || 'Chọn và ghép một thiết bị để gửi lệnh.'} closeLabel="Đóng trạng thái lệnh">
    <div className="live-command-list">
      {commands.slice((current - 1) * 3, current * 3).map(command => <article className="live-command-item" key={command.id}>
        <strong>{commandLabels[command.kind]}{command.payload.minutes ? ` · ${command.payload.minutes} phút` : ''}</strong>
        <span role="status">{command.status === 'pending' && Date.parse(command.expires_at) <= Date.now() ? 'Đã hết hạn, chưa được Agent xác nhận' : statusLabels[command.status]}</span>
        <time dateTime={command.created_at}>{new Date(command.created_at).toLocaleString('vi-VN')}</time>
        {command.result && <p>{typeof command.result === 'string' ? command.result : JSON.stringify(command.result)}</p>}
      </article>)}
      {!commands.length && <EmptyState title="Chưa có lệnh" description="Kết quả xuất hiện khi máy chủ và Agent cập nhật trạng thái." />}
    </div>
    <Pager page={current} total={commands.length} pageSize={3} onChange={setPage} />
    <div className="dialog-actions"><Button tone="quiet" disabled={connection.busy} onClick={() => { void connection.refresh().catch(() => undefined); }}>Cập nhật trạng thái</Button><Button onClick={onClose}>Đóng</Button></div>
  </LiquidDialog>;
}
