import { useState, type FormEvent } from 'react';
import { LiquidDialog, LiquidSlider, LiquidTextField } from '@liquefy-ui/react';
import { ArrowRight, CalendarDays, Clock3, Globe2, LayoutGrid, LockKeyhole, Monitor, Pencil, ShieldCheck, UnlockKeyhole } from 'lucide-react';
import { Link } from 'react-router-dom';
import { Button, ConfirmDialog, PageHeader, Panel, StatusBadge, useFeedback } from '../components/ui';
import { useFamily as useDemo } from '../live/FamilyProvider';
import { minutes } from '../lib/format';
import { TimePolicyDialog } from '../components/TimePolicyDialog';
import './settings-pages.css';

export default function Device() {
  const { state, actions, mode, busy, connection, releaseLock } = useDemo();
  const feedback = useFeedback();
  const [limitOpen, setLimitOpen] = useState(false);
  const [timePolicyOpen, setTimePolicyOpen] = useState(false);
  const [limit, setLimit] = useState(String(state.device.dailyLimitMinutes));
  const [error, setError] = useState('');
  const [lockOpen, setLockOpen] = useState(false);
  const [lockAction, setLockAction] = useState<'lock' | 'unlock'>('lock');
  const remaining = Math.max(0, state.device.dailyLimitMinutes - state.device.usedMinutes);
  const policy = connection?.loaded?.policy?.document;
  const policyDay = policy && new Intl.DateTimeFormat('en-US', { timeZone: policy.timezone, weekday: 'short' }).format(new Date());
  const baseLimit = policy ? (policyDay === 'Sat' || policyDay === 'Sun' ? policy.time.weekendMinutes : policy.time.weekdayMinutes) : state.device.dailyLimitMinutes;
  const hasUsage = mode === 'demo' || !!connection?.loaded?.device?.last_seen;
  async function saveLimit(event: FormEvent) {
    event.preventDefault();
    const value = Number(limit);
    if (!Number.isInteger(value) || value < 1 || value > 480) { setError('Chọn giới hạn từ 1 đến 480 phút mỗi ngày.'); return; }
    try {
      await actions.setDailyLimit(value);
      setLimitOpen(false);
      feedback('Đã lưu giới hạn mỗi ngày', mode === 'live' ? 'Đang chờ Agent áp dụng.' : minutes(value));
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Chưa lưu được giới hạn.'); }
  }

  return <div className={`page settings-page device-page${mode === 'live' ? ' device-page--live' : ''}`}>
    <PageHeader title="Thiết bị của con" eyebrow="Luôn đồng hành" description="Kết nối, thời gian và những thiết lập dành cho con." action={<Button tone="quiet" icon={<CalendarDays size={16} />} onClick={() => setTimePolicyOpen(true)}>Lịch tuần</Button>} />
    <Panel glass className="device-focus-panel"><div className="device-focus-heading"><span className="device-focus-icon"><Monitor /></span><div><h2>{state.device.name}</h2><p>Thiết bị Windows của {state.child.name}</p></div><StatusBadge tone={state.device.online ? 'success' : 'neutral'}>{state.device.online ? 'Trực tuyến' : 'Ngoại tuyến'}</StatusBadge></div><div className="device-time-metrics"><div><span>Đã sử dụng</span><strong>{hasUsage ? minutes(state.device.usedMinutes) : 'Chưa có dữ liệu'}</strong></div><div><span>Còn lại</span><strong>{hasUsage ? minutes(remaining) : 'Chưa có dữ liệu'}</strong></div><div><span>Mỗi ngày</span><strong>{minutes(state.device.dailyLimitMinutes)}</strong></div></div><div className="device-usage-track" role="meter" aria-label="Thời gian đã sử dụng" aria-valuemin={0} aria-valuemax={state.device.dailyLimitMinutes} aria-valuenow={Math.min(state.device.usedMinutes, state.device.dailyLimitMinutes)}><span style={{ width: `${Math.min(100, state.device.usedMinutes / state.device.dailyLimitMinutes * 100)}%` }} /></div><div className="device-state-line"><span><ShieldCheck size={15} />{state.device.locked ? 'Thiết bị đang khóa' : 'Thiết bị đang mở khóa'}</span><span>{state.device.paused ? 'Giới hạn đang tạm dừng' : 'Giới hạn đang áp dụng'}</span></div><div className="device-main-actions"><Button tone={releaseLock ? 'primary' : 'soft'} icon={releaseLock ? <UnlockKeyhole size={17} /> : <LockKeyhole size={17} />} disabled={!state.device.online} onClick={() => { setLockAction(releaseLock ? 'unlock' : 'lock'); setLockOpen(true); }}>{releaseLock ? (mode === 'live' ? 'Mở khóa quy tắc' : 'Mở khóa máy') : 'Khóa máy'}</Button><Button tone="quiet" icon={<Pencil size={16} />} onClick={() => { setLimit(String(baseLimit)); setError(''); setLimitOpen(true); }}>Đổi giới hạn</Button></div>{!state.device.online && <p className="device-offline-note">Thiết bị cần trực tuyến để thay đổi trạng thái khóa.</p>}</Panel>
    {mode === 'live' && <div className="live-connection-details"><span>Chính sách đã lưu · phiên bản {state.policy.revision}</span><span>{connection?.loaded?.device ? `Agent đã áp dụng phiên bản ${connection.loaded.device.policy_version}` : 'Chưa có Agent được ghép'}</span><span>{connection?.loaded?.device?.last_seen ? `Heartbeat gần nhất ${new Date(connection.loaded.device.last_seen).toLocaleString('vi-VN')}` : 'Chưa nhận heartbeat từ thiết bị'}</span></div>}
    <div className="device-destination-grid"><Link to="/parent/apps" className="device-destination"><span className="settings-feature-icon"><LayoutGrid /></span><div><h2>Ứng dụng & Khung giờ</h2><p>Quyền sử dụng và thời gian cho từng ứng dụng.</p></div><ArrowRight size={18} /></Link><Link to="/parent/web-filter" className="device-destination"><span className="settings-feature-icon"><Globe2 /></span><div><h2>Lọc website</h2><p>{state.webFilter.enabled ? 'Bộ lọc đang được bật' : 'Bộ lọc đang tạm dừng'} · {state.webFilter.rules.length} quy tắc</p></div><ArrowRight size={18} /></Link></div>
    <Link to="/parent/remote" className="device-remote-link"><Clock3 size={16} />Mở bảng điều khiển từ xa<ArrowRight size={15} /></Link>
    <LiquidDialog className="og-dialog settings-edit-dialog" open={limitOpen} onOpenChange={setLimitOpen} title="Giới hạn thời gian mỗi ngày" description="Một khoảng thời gian vừa đủ để con học tập và khám phá." closeLabel="Đóng"><form className="settings-dialog-form" onSubmit={saveLimit} onInvalid={() => setError('Vui lòng nhập từ 1 đến 480 phút.')}><div className="settings-limit-preview"><span>Thời gian cho phép</span><strong>{limit ? minutes(Number(limit)) : '—'}</strong></div><LiquidSlider label="Giới hạn mỗi ngày" min={1} max={480} step={1} value={Math.min(480, Math.max(1, Number(limit) || 1))} onValueChange={value => setLimit(String(value))} /><LiquidTextField type="number" label="Số phút mỗi ngày" min={1} max={480} step={1} required value={limit} onChange={event => setLimit(event.currentTarget.value)} />{error && <p className="settings-form-error" role="alert">{error}</p>}<div className="dialog-actions"><Button tone="quiet" onClick={() => setLimitOpen(false)}>Hủy</Button><Button type="submit" disabled={busy}>{busy ? 'Đang lưu…' : 'Lưu giới hạn'}</Button></div></form></LiquidDialog>
    {timePolicyOpen && <TimePolicyDialog onOpenChange={setTimePolicyOpen} />}
    <ConfirmDialog open={lockOpen} onOpenChange={setLockOpen} title={lockAction === 'unlock' ? (mode === 'live' ? 'Mở khóa quy tắc?' : 'Mở khóa máy tính?') : 'Khóa máy tính của con?'} description={mode === 'live' ? 'Lệnh được lưu để Agent nhận và thực thi. Mở khóa quy tắc vẫn cần đăng nhập Windows bình thường.' : lockAction === 'unlock' ? 'Con có thể tiếp tục sử dụng thiết bị trong thời gian được cho phép.' : 'Giao diện của con sẽ chuyển sang trạng thái khóa. Đây là thao tác mô phỏng trong bản demo.'} confirmLabel={lockAction === 'unlock' ? (mode === 'live' ? 'Mở khóa quy tắc' : 'Mở khóa máy') : 'Khóa máy'} danger={lockAction === 'lock'} onConfirm={async () => { await actions.setLocked(lockAction === 'lock'); feedback(mode === 'live' ? 'Đã gửi lệnh' : lockAction === 'unlock' ? 'Đã mở khóa thiết bị' : 'Đã khóa thiết bị', mode === 'live' ? 'Theo dõi xác nhận của Agent tại Điều khiển từ xa.' : state.device.name); }} />
  </div>;
}
