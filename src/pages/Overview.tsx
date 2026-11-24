import { LiquidGauge, LiquidProgress } from '@liquefy-ui/react';
import { ArrowRight, Check, Clock3, Coffee, LaptopMinimal, LockKeyhole, Send, ShieldCheck } from 'lucide-react';
import { Link, useNavigate, useOutletContext } from 'react-router-dom';
import { useState } from 'react';
import { useFamily as useDemo } from '../live/FamilyProvider';
import { AppMark, Button, ConfirmDialog, EmptyState, PageHeader, Panel, StatusBadge, useCompact, useFeedback } from '../components/ui';
import { minutes } from '../lib/format';
import { useBreakActive } from '../lib/useBreakActive';
import './overview-remote.css';

export default function Overview() {
  const { state, actions, mode, busy, connection } = useDemo();
  const [error, setError] = useState('');
  const notify = useFeedback();
  const compact = useCompact();
  const navigate = useNavigate();
  const { openFamilyManager } = useOutletContext<{ openFamilyManager: () => void }>();
  const [confirmLock, setConfirmLock] = useState(false);
  const onBreak = useBreakActive(state.device.breakUntil);
  const remaining = Math.max(0, state.device.dailyLimitMinutes - state.device.usedMinutes);
  const hasUsage = mode === 'demo' || !!connection?.loaded?.device?.last_seen;
  const unlinked = mode === 'live' && !connection?.loaded?.device;
  const pending = state.requests.filter(request => request.status === 'pending');
  const request = pending[0];
  const requestText = request?.kind === 'time' ? `Xin thêm ${request.minutes} phút` : request?.kind === 'app' ? `Mở ${state.apps.find(app => app.id === request.appId)?.name || 'ứng dụng'}` : `Truy cập ${request?.website}`;
  return <div className="page overview-page"><PageHeader eyebrow="MỖI NGÀY, CÙNG CON LỚN LÊN" title={compact ? `Chào ${state.parent.name.trim().split(' ').pop()} 👋` : `Chào ${state.parent.name.trim().split(' ').pop()}, một ngày an tâm.`} description={compact ? `Hôm nay của ${state.child.name}, trong tầm mắt của bạn.` : `Một chút cân bằng, thêm nhiều khám phá cùng ${state.child.name}.`} />{error && <p role="alert" className="settings-form-error">{error}</p>}<div className="overview-grid page-body">
    <Panel glass className={`today-card${unlinked ? ' unlinked-device-card' : ''}`}>
      {unlinked ? <>
        <div className="today-device"><span className="device-symbol"><LaptopMinimal /></span><div><h2>Chưa kết nối thiết bị</h2><p>Máy tính của {state.child.name}</p></div><StatusBadge tone="neutral">Chưa liên kết</StatusBadge></div>
        <div className="unlinked-device-body"><p>Kết nối máy tính Windows của con để bắt đầu theo dõi và áp dụng quy tắc.</p><Button icon={<LaptopMinimal size={18} />} onClick={openFamilyManager}>Kết nối thiết bị</Button></div>
        <p className="unlinked-device-note">Tải Windows Agent và tạo mã ghép trong Gia đình và thiết bị.</p>
      </> : <>
        <div className="today-device"><span className="device-symbol"><LaptopMinimal /></span><div><h2>{state.device.name}</h2><p>Máy tính của {state.child.name}</p></div><StatusBadge tone={state.device.locked ? 'warning' : 'success'}>{state.device.locked ? 'Đã khóa' : onBreak ? 'Đang nghỉ' : state.device.online ? 'Trực tuyến' : 'Ngoại tuyến'}</StatusBadge></div><div className="today-time"><div className="today-time-copy"><span>{hasUsage ? 'THỜI GIAN CÒN LẠI' : 'CHỜ AGENT KẾT NỐI'}</span><strong data-testid="remaining-time">{hasUsage ? minutes(remaining) : 'Chưa có dữ liệu'}</strong><p>Để học tập, vui chơi và khám phá.</p></div><LiquidGauge className="overview-gauge" label="Thời gian đã sử dụng hôm nay" value={state.device.usedMinutes} max={state.device.dailyLimitMinutes} size={210} thickness={1} tint="#2a9878"><span className="gauge-center"><Clock3 /><b>{Math.round(state.device.usedMinutes / state.device.dailyLimitMinutes * 100)}<small>%</small></b><span>đã sử dụng</span></span></LiquidGauge></div><div className="today-foot"><span><i />Hôm nay <b>{minutes(state.device.usedMinutes)}</b></span><span>Giới hạn <b>{minutes(state.device.dailyLimitMinutes)}</b></span><Link to="/parent/device">Điều chỉnh<ArrowRight /></Link></div>
      </>}
    </Panel>
    <Panel className="overview-request"><div className="panel-heading"><span className="soft-icon"><Send /></span><StatusBadge tone="warning">{pending.length} chờ duyệt</StatusBadge></div>{request ? <><div className="request-preview-copy"><p>MỘT LỜI NHẮN TỪ {state.child.name.toUpperCase()}</p><h2>{requestText}</h2><span>{request.note || `${state.child.name} đang chờ sự đồng ý của bạn.`}</span></div><div className="request-preview-actions"><Button icon={<Check />} disabled={busy} onClick={async () => { try { await actions.decideRequest(request.id, 'approved'); notify('Đã đồng ý yêu cầu', mode === 'live' ? 'Kết quả đã lưu. Agent sẽ nhận khi đồng bộ.' : 'Thông tin của con đã được cập nhật.'); } catch (cause) { setError(cause instanceof Error ? cause.message : 'Chưa xử lý được yêu cầu.'); } }}>Đồng ý</Button><Button tone="quiet" onClick={() => navigate('/parent/requests')} iconAfter={<ArrowRight size={15} />}>Xem yêu cầu</Button></div></> : <EmptyState icon={<ShieldCheck />} title="Không có yêu cầu đang chờ" description="Con đã có mọi thứ cần cho hôm nay." action={<Button tone="quiet" onClick={() => navigate('/parent/requests')}>Xem lịch sử</Button>} />}</Panel>
    <Panel className="overview-apps">
      <div className="panel-heading">
        <h2 className="section-title">Gần đây, con sử dụng</h2>
        <Link to="/parent/apps" className="text-link">Tất cả ứng dụng<ArrowRight size={14} /></Link>
      </div>
      <div className="overview-app-list">{!state.apps.length && <p className="live-muted">Chưa có quy tắc ứng dụng. Thêm ứng dụng tại Ứng dụng & Khung giờ.</p>}
        {state.apps.slice(0, 3).map(app => (
          <div className="overview-app-row" key={app.id}>
            <AppMark id={app.id} />
            <div className="overview-app-name"><strong>{app.name}</strong><span>{app.category}</span></div>
            <span className="overview-app-time">{minutes(app.usedMinutes)}</span>
            <LiquidProgress
              className="app-usage-progress"
              aria-label={`${app.name}, ${minutes(app.usedMinutes)}`}
              value={app.usedMinutes}
              max={Math.max(app.limitMinutes, app.usedMinutes)}
            />
          </div>
        ))}
      </div>
    </Panel>
    <Panel className="overview-controls"><div className="panel-heading"><h2 className="section-title">Một chút điều chỉnh</h2><span className="quiet-dot" /></div><p className="control-intro">Giữ nhịp sinh hoạt thật nhẹ nhàng.</p><div className="quick-action-list"><Button tone="soft" icon={<Coffee />} disabled={mode === 'live' || busy} title={mode === 'live' ? 'Agent hiện hỗ trợ khóa, mở khóa quy tắc và cộng giờ.' : undefined} onClick={async () => { if (onBreak) await actions.endBreak(); else await actions.startBreak(); notify(onBreak ? 'Đã kết thúc giờ nghỉ' : 'Đã cho nghỉ 15 phút'); }}>{onBreak ? 'Kết thúc giờ nghỉ' : 'Cho nghỉ 15 phút'}</Button><Button tone="quiet" icon={<LockKeyhole />} disabled={busy || (mode === 'live' && !connection?.loaded?.device)} onClick={() => setConfirmLock(true)}>{state.device.locked ? 'Mở khóa máy' : 'Khóa máy'}</Button></div><Link to="/parent/remote" className="text-link">Đến điều khiển thiết bị<ArrowRight size={14} /></Link></Panel>
  </div><ConfirmDialog open={confirmLock} onOpenChange={setConfirmLock} title={state.device.locked ? 'Mở khóa máy tính?' : 'Cho máy tính tạm nghỉ?'} description={mode === 'live' ? 'Agent cần nhận và xác nhận thực thi lệnh. Mở khóa quy tắc vẫn cần đăng nhập Windows bình thường.' : state.device.locked ? 'Con sẽ có thể tiếp tục sử dụng máy tính trong bản demo.' : 'Trạng thái thiết bị sẽ chuyển sang đã khóa. Đây là thao tác mô phỏng.'} confirmLabel={state.device.locked ? 'Mở khóa máy' : 'Khóa máy'} onConfirm={async () => { await actions.setLocked(!state.device.locked); notify(mode === 'live' ? 'Đã gửi lệnh điều khiển' : state.device.locked ? 'Máy tính đã mở khóa' : 'Máy tính đã được khóa', mode === 'live' ? 'Theo dõi xác nhận của Agent tại Điều khiển từ xa.' : undefined); }} /></div>;
}
