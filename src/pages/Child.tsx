import { useState, type FormEvent } from 'react';
import { Link, NavLink, useLocation } from 'react-router-dom';
import { LiquidBadge, LiquidDialog, LiquidGauge, LiquidSegmented, LiquidTextArea } from '@liquefy-ui/react';
import { AppWindow, ArrowRight, Bell, CheckCheck, ChevronRight, Clock3, Coffee, Globe2, Home, LockKeyhole, MessageCircle, Send, ShieldCheck } from 'lucide-react';
import { Button, EmptyState, Pager, Panel, useFeedback } from '../components/ui';
import { fullDate, minutes, shortTime } from '../lib/format';
import { useBreakActive } from '../lib/useBreakActive';
import { normalizeHostname } from '../state/store';
import { ChildDataProvider, useChildData as useDemo, useChildNavigate } from '../child/ChildData';
import type { RequestInput, RequestKind } from '../state/types';
import ChildTransparencyDialog from './ChildTransparencyDialog';
import BlockedWebsiteCombobox from '../child/BlockedWebsiteCombobox';
import './child-pages.css';
import './child-transparency.css';

const requestKinds = [{ value: 'time', label: 'Thời gian', icon: <Clock3 size={15} /> }, { value: 'app', label: 'Ứng dụng', icon: <AppWindow size={15} /> }, { value: 'website', label: 'Website', icon: <Globe2 size={15} /> }];
const mistakeReportNote = 'Báo chặn nhầm.';

function ChildHome() {
  const { state, agent, status: agentStatus } = useDemo();
  const navigate = useChildNavigate();
  const [transparencyOpen, setTransparencyOpen] = useState(false);
  const remaining = Math.max(0, state.device.dailyLimitMinutes - state.device.usedMinutes);
  const latest = state.notifications[0];
  const onBreak = useBreakActive(state.device.breakUntil);
  const StatusIcon = state.device.locked ? LockKeyhole : onBreak ? Coffee : ShieldCheck;
  const status = state.device.locked ? 'Máy đang khóa' : onBreak ? 'Đang trong giờ nghỉ' : state.device.paused ? 'Giới hạn đang tạm dừng' : 'Mọi thứ đang ổn';
  const statusDescription = agent && !agentStatus?.management_active
    ? 'Agent đang tạm dừng áp dụng quy tắc. Con có thể nhờ bố mẹ kiểm tra.'
    : state.device.locked ? 'Con có thể nhắn bố mẹ nếu cần hỗ trợ.' : onBreak && state.device.breakUntil ? `Nghỉ đến ${shortTime(state.device.breakUntil)} nhé.` : state.device.paused ? 'Bố mẹ đã tạm dừng giới hạn thời gian.' : 'Cùng sử dụng máy tính thật cân bằng nhé.';
  const reading = remaining >= 60 ? `${Math.floor(remaining / 60)}g${remaining % 60 ? ` ${remaining % 60}p` : ''}` : `${remaining}`;

  return <div className="child-home">
    <div className="child-intro"><h1>Xin chào, {state.child.name}!</h1><p>Một chút học hỏi, một chút khám phá.</p></div>
    <Panel glass className="child-time-panel"><LiquidGauge className="child-time-gauge" label="Thời gian sử dụng còn lại" value={remaining} max={state.device.dailyLimitMinutes} size={142} thickness={1.2} tint="#27896b" aria-valuetext={`Còn lại ${minutes(remaining)}`}><span className="child-gauge-reading"><strong>{reading}</strong><span>{remaining >= 60 ? 'thời gian còn lại' : 'phút còn lại'}</span></span></LiquidGauge><div className="child-time-summary"><p>Đã dùng <strong>{minutes(state.device.usedMinutes)}</strong><span> / {minutes(state.device.dailyLimitMinutes)}</span></p><button className="child-transparency-trigger" type="button" onClick={() => setTransparencyOpen(true)} aria-label="Hôm nay em đã dùng gì và quy tắc">Hôm nay & quy tắc<ChevronRight size={13} /></button></div></Panel>
    <div className={`child-device-state ${state.device.locked ? 'child-device-state--locked' : ''}`}><span><StatusIcon size={19} /></span><div><strong>{status}</strong><p>{statusDescription}</p></div></div>
    {latest ? <Link className="child-latest-note" to={agent ? "/child/notifications?agent=1" : "/child/notifications"}><Bell size={17} /><span><small>Thông báo gần nhất</small><strong>{latest.title}</strong></span><ChevronRight size={16} /></Link> : <div className="child-latest-note child-latest-note--empty"><Bell size={17} /><span><small>Chưa có thông báo mới</small><strong>Con cứ yên tâm khám phá nhé.</strong></span></div>}
    <Button className="child-main-action" tone="primary" icon={<MessageCircle size={17} />} iconAfter={<ArrowRight size={16} />} onClick={() => navigate('/child/requests')}>Gửi yêu cầu cho bố mẹ</Button>
    {transparencyOpen && <ChildTransparencyDialog onClose={() => setTransparencyOpen(false)} />}
  </div>;
}

function ChildRequestForm() {
  const { state, actions, agent, blockedDomains } = useDemo();
  const navigate = useChildNavigate();
  const feedback = useFeedback();
  const [kind, setKind] = useState<RequestKind>('time');
  const [extraMinutes, setExtraMinutes] = useState('15');
  const [appId, setAppId] = useState(state.apps.find(app => !app.allowed)?.id ?? state.apps[0]?.id ?? '');
  const [website, setWebsite] = useState('');
  const [note, setNote] = useState('');
  const [reportMistake, setReportMistake] = useState(false);
  const [error, setError] = useState('');
  const [sending, setSending] = useState(false);
  const [submittedId, setSubmittedId] = useState<string | null>(null);
  const request = state.requests.find(item => item.id === submittedId);
  const pendingCount = state.requests.filter(item => item.status === 'pending').length;

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (sending) return;
    setError('');
    const requestNote = kind === 'website' && reportMistake ? `${mistakeReportNote}${note.trim() ? ` ${note.trim()}` : ''}` : note.trim();
    const input: RequestInput = { kind, ...(requestNote ? { note: requestNote } : {}) };
    if (kind === 'time') input.minutes = Number(extraMinutes);
    if (kind === 'app') {
      if (!state.apps.some(app => app.id === appId)) { setError('Con chọn một ứng dụng trước nhé.'); return; }
      input.appId = appId;
    }
    if (kind === 'website') {
      try {
        input.website = normalizeHostname(website);
      } catch { setError('Con nhập địa chỉ như wikipedia.org nhé.'); return; }
    }
    try {
      setSending(true);
      const id = await actions.submitRequest(input);
      setSubmittedId(id);
      feedback('Đã ghi nhận yêu cầu', 'Con có thể xem trạng thái gửi tại đây.');
    } catch (reason) { setError(reason instanceof Error ? reason.message : 'Chưa gửi được yêu cầu. Con thử lại nhé.'); }
    finally { setSending(false); }
  }

  if (request) {
    const local = !!request.delivery;
    const title = request.delivery === 'queued' ? 'Đã lưu trên máy' : request.delivery === 'failed' ? 'Chưa gửi được yêu cầu'
      : request.status === 'pending' ? 'Đã gửi đến bố mẹ' : request.status === 'approved' ? 'Bố mẹ đã đồng ý!' : 'Hẹn con lần sau nhé';
    const description = request.delivery === 'queued' ? 'Lời nhắn được lưu trên máy này và sẽ gửi khi có kết nối. Bố mẹ chưa nhận được yêu cầu.'
      : request.delivery === 'failed' ? request.deliveryError || 'Con nhờ bố mẹ kiểm tra kết nối rồi gửi lại nhé.'
      : request.status === 'pending' ? 'Lời nhắn đã đến nơi. Con sẽ nhận được thông báo khi bố mẹ trả lời.'
      : request.status === 'approved' ? 'Thay đổi đã được cập nhật. Con có thể xem thời gian và trạng thái mới ở trang chính.'
      : 'Con có thể trao đổi thêm với bố mẹ hoặc gửi một lời nhắn khác.';
    return <div className="child-request-success"><span className={`child-success-symbol ${request.status === 'rejected' ? 'child-success-symbol--muted' : ''}`}>{request.status === 'pending' ? <Send size={27} /> : <CheckCheck size={27} />}</span><LiquidBadge tint={request.status === 'pending' ? '#a48042' : '#287f5c'}>{request.delivery === 'queued' ? 'Chờ kết nối' : request.delivery === 'failed' ? 'Chưa gửi được' : request.status === 'pending' ? 'Chờ duyệt' : request.status === 'approved' ? 'Đã được đồng ý' : 'Chưa được đồng ý'}</LiquidBadge><h1>{title}</h1><p>{description}</p><span className="child-request-sent">{local ? 'Lưu' : 'Gửi'} lúc {shortTime(request.createdAt)} · {fullDate(request.createdAt)}</span><Button tone="primary" onClick={() => navigate('/child')}>Về trang chính</Button><Button tone="quiet" onClick={() => { setSubmittedId(null); setNote(''); setWebsite(''); setReportMistake(false); }}>Gửi yêu cầu khác</Button></div>;
  }

  return <div className="child-request-view"><div className="child-subpage-intro"><h1>Con cần thêm một chút?</h1><p>Cứ nhắn bố mẹ điều con muốn nhé.</p></div><form className="child-request-form" onSubmit={submit} noValidate><LiquidSegmented label="Loại yêu cầu" className="child-kind-control" size="sm" value={kind} options={requestKinds} onValueChange={value => { setKind(value as RequestKind); setError(''); }} />
    <div className="child-request-kind-fields">{kind === 'time' ? <><span className="child-field-label">Con muốn thêm bao lâu?</span><LiquidSegmented label="Thời gian xin thêm" value={extraMinutes} onValueChange={setExtraMinutes} options={[{ value: '15', label: '15 phút' }, { value: '30', label: '30 phút' }]} /></> : kind === 'app' ? <label className="child-native-field"><span>Con muốn mở ứng dụng nào?</span><select value={appId} onChange={event => setAppId(event.target.value)} aria-label="Ứng dụng muốn mở">{state.apps.map(app => <option key={app.id} value={app.id}>{app.name}</option>)}</select></label> : <div className="child-website-fields"><BlockedWebsiteCombobox value={website} onChange={value => { setWebsite(value); setError(''); }} suggestions={blockedDomains} demo={!agent} invalid={!!error} /><Button className="child-mistake-report" tone="quiet" size="sm" aria-pressed={reportMistake} onClick={() => { setReportMistake(current => !current); setError(''); }}>Báo chặn nhầm</Button></div>}</div>
    <LiquidTextArea className="child-request-note" label="Lời nhắn (không bắt buộc)" placeholder="Con muốn nói gì với bố mẹ?" value={note} maxLength={kind === 'website' && reportMistake ? 160 - mistakeReportNote.length - 1 : 160} rows={2} onChange={event => setNote(event.target.value)} />
    {error ? <p className="child-form-error" role="alert">{error}</p> : <p className="child-request-hint">{kind === 'website' && reportMistake ? 'Bố mẹ sẽ xem lại lý do website bị chặn cho con.' : pendingCount ? `Con có ${pendingCount} yêu cầu đang chờ bố mẹ xem.` : 'Bố mẹ sẽ nhận được yêu cầu của con.'}</p>}
    <div className="child-form-actions"><Button type="button" tone="quiet" onClick={() => navigate('/child')}>Hủy</Button><Button type="submit" tone="primary" disabled={sending} isLoading={sending} icon={<Send size={16} />}>Gửi yêu cầu</Button></div>
  </form></div>;
}

function ChildNotifications() {
  const { state, actions } = useDemo();
  const feedback = useFeedback();
  const [page, setPage] = useState(1);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selected = state.notifications.find(notice => notice.id === selectedId);
  const pageSize = 3;
  const currentPage = Math.min(page, Math.max(1, Math.ceil(state.notifications.length / pageSize)));
  const notices = state.notifications.slice((currentPage - 1) * pageSize, currentPage * pageSize);
  const unread = state.notifications.filter(notice => !notice.read).length;
  return (
    <div className="child-notifications-view">
      <div className="child-notifications-heading">
        <div className="child-subpage-intro">
          <h1>Thông báo của con</h1>
          <p>{unread ? `${unread} thông báo chưa đọc` : 'Con đã xem hết thông báo rồi.'}</p>
        </div>
        <Button tone="quiet" size="sm" disabled={!unread} aria-label="Đánh dấu tất cả thông báo đã đọc" icon={<CheckCheck size={17} />} onClick={() => { actions.markNotificationsRead(); feedback('Đã đánh dấu đã đọc'); }}>
          Đã đọc
        </Button>
      </div>
      {notices.length ? (
        <section className="child-notice-panel" aria-label="Danh sách thông báo">
          <div className="child-notice-list">
            {notices.map(notice => (
              <button className={`child-notice-item ${notice.read ? '' : 'child-notice-item--unread'}`} type="button" key={notice.id} onClick={() => setSelectedId(notice.id)} aria-label={`Đọc thông báo: ${notice.title}`}>
                <span className="child-notice-symbol"><Bell size={17} /></span>
                <span className="child-notice-copy">
                  <span className="child-notice-title">
                    <strong>{notice.title}</strong>
                    {!notice.read && <LiquidBadge className="child-new-badge" tint="#3c875b">Mới</LiquidBadge>}
                  </span>
                  <span className="child-notice-preview">{notice.message}</span>
                  <time dateTime={notice.createdAt}>{shortTime(notice.createdAt)} · {fullDate(notice.createdAt)}</time>
                </span>
                <ChevronRight size={15} />
              </button>
            ))}
          </div>
          <Pager page={currentPage} total={state.notifications.length} pageSize={pageSize} onChange={setPage} />
        </section>
      ) : (
        <Panel className="child-notice-empty"><EmptyState icon={<Bell />} title="Chưa có thông báo" description="Những lời nhắn và cập nhật mới sẽ ở đây." /></Panel>
      )}
      <LiquidDialog open={!!selected} onOpenChange={open => { if (!open) setSelectedId(null); }} title={selected?.title ?? 'Thông báo'} description={selected ? `${shortTime(selected.createdAt)} · ${fullDate(selected.createdAt)}` : undefined} closeLabel="Đóng thông báo" className="child-notice-dialog">
        <p className="child-notice-message">{selected?.message}</p>
        <div className="child-notice-actions"><Button tone="primary" onClick={() => setSelectedId(null)}>Đóng</Button></div>
      </LiquidDialog>
    </div>
  );
}

function ChildContent() {
  const { state, agent, status } = useDemo();
  const { pathname } = useLocation();
  const active = pathname === '/child/requests' ? 'requests' : pathname === '/child/notifications' ? 'notifications' : 'home';
  const unread = state.notifications.filter(notice => !notice.read).length;
  const tabs = [{ id: 'home', label: 'Trang chính', to: '/child', Icon: Home }, { id: 'requests', label: 'Yêu cầu', to: '/child/requests', Icon: MessageCircle }, { id: 'notifications', label: 'Thông báo', to: '/child/notifications', Icon: Bell }];
  return <main className="child-experience">
    <div className={`child-companion${active === 'notifications' ? ' child-companion--notifications' : ''}`}>
      <header className="child-companion-header">
        <Link className="child-brand" to={agent ? "/child?agent=1" : "/child"}>
          <span><ShieldCheck size={22} /></span>
          <strong>OpenGuard Kids<small>Người bạn đồng hành</small></strong>
        </Link>
        <span className={`child-connection ${state.device.online ? '' : 'child-connection--offline'}`}>
          <i />{agent ? (state.device.online ? 'Đã đồng bộ' : 'Ngoại tuyến') : 'Bản demo'}
        </span>
      </header>
      <nav className="child-tabs" aria-label="Điều hướng dành cho con">
        {tabs.map(({ id, label, to, Icon }) => <NavLink key={id} to={agent ? to + "?agent=1" : to} end>
          <Icon size={15} /><span>{label}</span>
          {id === 'notifications' && unread > 0 && <span className="child-tab-count" aria-label={`${unread} chưa đọc`}>{unread}</span>}
        </NavLink>)}
      </nav>
      <div className="child-route-content" key={active}>
        {active === 'home' ? <ChildHome /> : active === 'requests' ? <ChildRequestForm key={agent ? `${status?.child_id}:${status?.device_id}` : 'demo'} /> : <ChildNotifications />}
      </div>
    </div>
  </main>;
}

export default function Child() {
  return <ChildDataProvider><ChildContent /></ChildDataProvider>;
}
