import { useState } from 'react';
import { LiquidBadge, LiquidDialog, LiquidSegmented } from '@liquefy-ui/react';
import { AppWindow, Check, CheckCheck, Clock3, Globe2, Inbox, MessageCircle, X } from 'lucide-react';
import { Button, EmptyState, PageHeader, Pager, Panel, useCompact, useFeedback } from '../components/ui';
import { fullDate, minutes, shortTime } from '../lib/format';
import { useFamily as useDemo } from '../live/FamilyProvider';
import type { DemoRequest, RequestKind, RequestStatus } from '../state/types';
import './requests-reports.css';

const requestIcons = { time: Clock3, app: AppWindow, website: Globe2 };
const kindLabels: Record<RequestKind, string> = { time: 'Thêm thời gian', app: 'Mở ứng dụng', website: 'Truy cập website' };
const statusLabels: Record<RequestStatus, string> = { pending: 'Chờ duyệt', approved: 'Đã đồng ý', rejected: 'Đã từ chối' };

export default function Requests() {
  const { state, actions, mode, busy } = useDemo();
  const [error, setError] = useState('');
  const feedback = useFeedback();
  const compact = useCompact();
  const [filter, setFilter] = useState('pending');
  const [page, setPage] = useState(1);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const selected = state.requests.find(request => request.id === selectedId);
  const pageSize = compact ? 2 : 4;
  const pending = state.requests.filter(request => request.status === 'pending');
  const requests = state.requests.filter(request => filter === 'pending' ? request.status === 'pending' : request.status !== 'pending');
  const currentPage = Math.min(page, Math.max(1, Math.ceil(requests.length / pageSize)));
  const visible = requests.slice((currentPage - 1) * pageSize, currentPage * pageSize);
  const paginated = requests.length > pageSize;

  function description(request: DemoRequest) {
    if (request.kind === 'time') return `${state.child.name} muốn dùng thêm ${minutes(request.minutes ?? 15)}.`;
    if (request.kind === 'app') return `${state.child.name} muốn mở ${state.apps.find(app => app.id === request.appId)?.name ?? 'ứng dụng'}.`;
    return `${state.child.name} muốn truy cập ${request.website ?? 'website'}.`;
  }

  async function decide(request: DemoRequest, decision: 'approved' | 'rejected') {
    setError('');
    try {
    await actions.decideRequest(request.id, decision);
    feedback(decision === 'approved' ? 'Đã đồng ý yêu cầu' : 'Đã từ chối yêu cầu', mode === 'live' ? 'Kết quả đã lưu trên máy chủ. Agent sẽ nhận thay đổi khi đồng bộ.' : decision === 'approved' ? 'Thay đổi đã được cập nhật. Con sẽ nhận được thông báo.' : 'Kết quả đã được gửi đến giao diện của con.');
    if (selectedId === request.id) setSelectedId(null);
    } catch (cause) { setError(cause instanceof Error ? cause.message : 'Chưa xử lý được yêu cầu.'); }
  }

  return <div className="page requests-page">
    <PageHeader eyebrow="Lắng nghe con" title="Yêu cầu của con" description="Những điều con muốn trao đổi, ở cùng một nơi." />
    {error && <p role="alert" className="settings-form-error">{error}</p>}
    <div className="page-body requests-body">
      <div className="requests-toolbar"><LiquidSegmented label="Trạng thái yêu cầu" value={filter} onValueChange={value => { setFilter(value); setPage(1); }} options={[{ value: 'pending', label: `Chờ duyệt${pending.length ? ` · ${pending.length}` : ''}` }, { value: 'history', label: 'Đã xử lý' }]} /><span className="requests-count">{requests.length} yêu cầu</span></div>
      {visible.length ? <section className={`requests-results${paginated ? ' requests-results-paged' : ''}`} aria-label="Danh sách yêu cầu"><div className="requests-grid">{visible.map(request => {
        const Icon = requestIcons[request.kind];
        return <Panel key={request.id} className={`request-card request-card--${request.status}`}>
          <div className="request-card-top"><span className="request-kind-icon"><Icon size={20} /></span><LiquidBadge className={`request-status request-status--${request.status}`} tint={request.status === 'pending' ? '#a47c39' : request.status === 'approved' ? '#158266' : '#7a817c'}>{statusLabels[request.status]}</LiquidBadge></div>
          <div className="request-card-copy"><span className="request-kind-label">{kindLabels[request.kind]}</span><h2>{description(request)}</h2><p className="request-sent-at">Gửi lúc {shortTime(request.createdAt)} · {fullDate(request.createdAt)}</p></div>
          <div className="request-card-bottom"><button type="button" className="request-detail-link" onClick={() => setSelectedId(request.id)}><MessageCircle size={15} />Xem chi tiết</button>{request.status === 'pending' ? <div className="request-decision-buttons"><Button tone="quiet" size="sm" aria-label={`Từ chối ${description(request)}`} icon={<X size={16} />} disabled={busy} onClick={() => decide(request, 'rejected')}>Từ chối</Button><Button tone="primary" size="sm" aria-label={`Đồng ý ${description(request)}`} icon={<Check size={16} />} disabled={busy} onClick={() => decide(request, 'approved')}>Đồng ý</Button></div> : <span className="request-decision-date">{request.decidedAt ? `Đã xử lý ${fullDate(request.decidedAt)}` : 'Đã xử lý'}</span>}</div>
        </Panel>;
      })}</div>{paginated && <Pager page={currentPage} total={requests.length} pageSize={pageSize} onChange={setPage} />}</section> : <Panel className="requests-empty"><EmptyState icon={filter === 'pending' ? <CheckCheck /> : <Inbox />} title={filter === 'pending' ? 'Mọi yêu cầu đã được xem' : 'Chưa có yêu cầu đã xử lý'} description={filter === 'pending' ? 'Khi con gửi yêu cầu mới, bạn sẽ thấy ở đây.' : 'Lịch sử đồng ý và từ chối sẽ được lưu tại đây.'} /></Panel>}
    </div>
    <LiquidDialog open={!!selected} onOpenChange={open => { if (!open) setSelectedId(null); }} title="Lời nhắn từ con" description={selected ? kindLabels[selected.kind] : undefined} closeLabel="Đóng chi tiết yêu cầu" className="request-detail-dialog">{selected && <div className="request-dialog-content"><p className="request-dialog-description">{description(selected)}</p><blockquote>{selected.note?.trim() || 'Con chưa gửi thêm lời nhắn.'}</blockquote><p className="request-sent-at">{shortTime(selected.createdAt)} · {fullDate(selected.createdAt)}</p><div className="request-dialog-actions">{selected.status === 'pending' ? <><Button tone="quiet" disabled={busy} onClick={() => decide(selected, 'rejected')}>Từ chối</Button><Button tone="primary" disabled={busy} onClick={() => decide(selected, 'approved')}>Đồng ý</Button></> : <><LiquidBadge tint={selected.status === 'approved' ? '#158266' : '#7a817c'}>{statusLabels[selected.status]}</LiquidBadge><Button tone="quiet" onClick={() => setSelectedId(null)}>Đóng</Button></>}</div></div>}</LiquidDialog>
  </div>;
}
