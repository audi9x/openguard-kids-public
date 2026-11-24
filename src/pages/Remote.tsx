import { useState } from 'react';
import { LaptopMinimal, LockKeyhole, ShieldCheck, UnlockKeyhole } from 'lucide-react';
import { useFamily as useDemo } from '../live/FamilyProvider';
import { Button, ConfirmDialog, PageHeader, Panel, StatusBadge, useCompact, useFeedback } from '../components/ui';
import { minutes } from '../lib/format';
import CommandHistory from '../live/CommandHistory';
import './overview-remote.css';

type RemoteCommand = 'lock' | 'unlock' | 'grant';
const commandLabels: Record<RemoteCommand,string> = { lock: 'Khóa máy', unlock: 'Mở khóa máy', grant: 'Thêm 15 phút' };

export default function Remote() {
  const { state, actions, mode, busy, connection, releaseLock } = useDemo();
  const [historyOpen, setHistoryOpen] = useState(false);
  const compact = useCompact();
  const feedback = useFeedback();
  const [command, setCommand] = useState<RemoteCommand | null>(null);
  const label = command === 'unlock' && mode === 'live' ? 'Mở khóa quy tắc' : command ? commandLabels[command] : 'Xác nhận';
  const execute = async () => {
    if (!command) return;
    if (command === 'lock') await actions.setLocked(true);
    if (command === 'unlock') await actions.setLocked(false);
    if (command === 'grant') await actions.grantTime(15);
    feedback(mode === 'live' ? 'Đã lưu lệnh điều khiển' : `Đã ${commandLabels[command].toLowerCase()}`, mode === 'live' ? 'Đang chờ Agent nhận và xác nhận thực thi.' : 'Trạng thái demo được cập nhật trên giao diện của con.');
    if (mode === 'live') setHistoryOpen(true);
  };
  return <div className="page remote-page"><PageHeader title="Giữ kết nối, thật nhẹ nhàng." description="Những điều chỉnh nhỏ để con có một ngày cân bằng." back={compact ? '/parent/device' : undefined} action={<div className="live-header-actions">{mode === 'live' && <Button tone="quiet" onClick={() => setHistoryOpen(true)}>Trạng thái lệnh</Button>}<Button tone="quiet" disabled={busy || (mode === 'live' && !connection?.loaded?.device)} onClick={() => setCommand('grant')}>Thêm 15 phút</Button></div>} /><div className="remote-grid"><Panel glass className="remote-device-card"><div className="remote-device-art"><LaptopMinimal strokeWidth={1.1} /></div><StatusBadge>{state.device.online ? 'Thiết bị đang trực tuyến' : 'Thiết bị ngoại tuyến'}</StatusBadge><h2>{state.device.name}</h2><p>Máy tính của {state.child.name}</p><div className="device-state-strip"><div><span>Máy tính</span><strong data-testid="lock-state">{state.device.locked ? 'Đã khóa' : 'Đang mở khóa'}</strong></div><div><span>Giới hạn</span><strong>{state.device.paused ? 'Tạm dừng' : 'Đang áp dụng'}</strong></div><div><span>Còn lại</span><strong>{mode === 'demo' || connection?.loaded?.device?.last_seen ? minutes(Math.max(0,state.device.dailyLimitMinutes-state.device.usedMinutes)) : 'Chưa có dữ liệu'}</strong></div></div></Panel><Panel className="remote-action-panel"><h2 className="section-title">Điều khiển thiết bị</h2><p className="remote-help">Mọi điều chỉnh đều có thể thay đổi lại.</p><div className="remote-command-row"><span className="remote-command-icon"><LockKeyhole /></span><div><h3>{releaseLock ? 'Mở khóa để con tiếp tục' : 'Tạm khóa máy tính'}</h3><p>{releaseLock ? 'Cho phép đăng nhập Windows và sử dụng trong giới hạn còn lại.' : 'Khi đến lúc con cần rời màn hình.'}</p></div><Button tone={releaseLock ? 'primary' : 'soft'} icon={releaseLock ? <UnlockKeyhole /> : <LockKeyhole />} disabled={busy || (mode === 'live' && !connection?.loaded?.device)} onClick={() => setCommand(releaseLock ? 'unlock' : 'lock')}>{releaseLock ? (mode === 'live' ? 'Mở khóa quy tắc' : 'Mở khóa') : 'Khóa máy'}</Button></div><div className="remote-demo-note"><ShieldCheck /><span>{mode === 'demo' ? 'Chỉ mô phỏng trạng thái. Không gửi lệnh đến Windows.' : 'Trạng thái thiết bị dựa trên dữ liệu Agent gửi. Theo dõi lệnh để xem xác nhận.'}</span></div></Panel></div><ConfirmDialog open={command !== null} onOpenChange={open => { if (!open) setCommand(null); }} title={`${label}?`} description={mode === 'demo' ? 'Thay đổi sẽ cập nhật ngay trên các tab demo cùng trình duyệt. Thiết bị Windows thật không bị tác động.' : 'Lệnh được lưu trên máy chủ và có thời hạn. Agent cần kết nối để nhận và xác nhận. Mở khóa quy tắc vẫn cần đăng nhập Windows bình thường.'} confirmLabel={label} onConfirm={execute} />{mode === 'live' && <CommandHistory open={historyOpen} onClose={() => setHistoryOpen(false)} />}</div>;
}
