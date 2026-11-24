import { activityIdentity, dnsDomainCount, rankDnsDomains, reportApplications } from '../lib/activity';
import { useState } from 'react';
import type { ReportPeriod } from '../state/types';
import { LiquidDialog, LiquidSegmented } from '@liquefy-ui/react';
import { useFamily as useDemo } from '../live/FamilyProvider';
import { fullDate, minutes, shortTime, usageDuration } from '../lib/format';
import { AppMark, Button, EmptyState, Pager } from './ui';
import './requirements-dialogs.css';

export function ReportDetailsDialog({ open, onClose, period = 'today' }: { open: boolean; onClose: () => void; period?: ReportPeriod }) {
  const { state, mode, connection } = useDemo();
  const liveReport = mode === 'live' ? connection?.loaded?.reports?.[period] : null;
  const [tab, setTab] = useState('apps');
  const [page, setPage] = useState(1);
  const apps = mode === 'live' ? liveReport ? reportApplications(liveReport, state).slice(0, 10) : []
    : [...state.apps].filter(app => app.usedMinutes > 0).sort((a, b) => b.usedMinutes - a.usedMinutes).slice(0, 10).map(app => ({ ...app, icon: app.id }));
  const domains = rankDnsDomains(mode === 'live' ? liveReport?.domains ?? [] : state.domainUsage);
  const blocks = domains.filter(domain => domain.blocked > 0);
  const entries = tab === 'apps' ? apps : tab === 'domains' ? domains : tab === 'blocks' ? blocks : state.audit;
  const current = Math.min(page, Math.max(1, Math.ceil(entries.length / 3)));
  const start = (current - 1) * 3;

  function close() { setPage(1); onClose(); }

  return <LiquidDialog className="requirements-dialog" open={open} onOpenChange={next => { if (!next) close(); }} title="Chi tiết hoạt động" description={mode === 'live' ? 'Dữ liệu Agent của cùng hồ sơ trẻ và kỳ báo cáo. Nhật ký ghi người sửa quy tắc và giá trị trước, sau.' : 'Dữ liệu mẫu hôm nay của cùng hồ sơ trẻ. Lịch sử quy tắc ghi các thao tác trong bản demo.'} closeLabel="Đóng chi tiết báo cáo">
    <LiquidSegmented className="requirements-tabs" label="Nội dung chi tiết" value={tab} onValueChange={value => { setTab(value); setPage(1); }} options={[
      { value: 'apps', label: 'Ứng dụng' }, { value: 'domains', label: 'Tên miền' },
      { value: 'blocks', label: 'Lượt chặn' }, { value: 'audit', label: 'Đổi luật' },
    ]} />
    <div className="requirements-detail-body">
      {tab === 'apps' && <><h3>Top 10 ứng dụng</h3><p className="requirements-muted">{mode === 'live' ? 'Thời lượng Agent ghi nhận khi ứng dụng Windows được sử dụng.' : 'Các ứng dụng có sử dụng trong dữ liệu mẫu.'}</p>{apps.slice(start, start + 3).map(app => <div className="requirements-metric" key={app.id}><strong className="requirements-metric-identity"><AppMark id={app.icon} />{app.name}</strong><span>{mode === 'live' ? usageDuration(app.usedMinutes * 60) : minutes(app.usedMinutes)}</span></div>)}</>}
      {tab === 'domains' && <><h3>Top 10 tên miền</h3><p className="requirements-muted">{mode === 'live' ? 'Số lượt DNS đã được phép hoặc bị chặn.' : 'Dữ liệu truy vấn DNS mẫu.'}</p>{domains.slice(start, start + 3).map(domain => <div className="requirements-metric requirements-dns-metric" key={domain.hostname}><strong className="requirements-metric-identity"><AppMark id={domain.hostname} />{activityIdentity(domain.hostname).name}</strong><span>{dnsDomainCount(domain)}</span></div>)}</>}
      {tab === 'blocks' && <><h3>{liveReport ? liveReport.blocked_count : blocks.reduce((total, domain) => total + domain.blocked, 0)} {mode === 'live' ? 'lượt chặn' : 'lượt chặn website mẫu'}</h3><p className="requirements-muted">{mode === 'live' ? 'Tổng lượt chặn gồm ứng dụng và tên miền. Danh sách dưới hiển thị tên miền bị chặn.' : 'Chưa có sự kiện chặn ứng dụng từ Agent. Các số liệu ở đây phục vụ xem trước giao diện.'}</p>{blocks.slice(start, start + 3).map(domain => <div className="requirements-metric" key={domain.hostname}><strong>{domain.hostname}</strong><span>{domain.blocked} lượt</span></div>)}</>}
      {tab === 'audit' && <><h3>Nhật ký thay đổi quy tắc</h3>{state.audit.slice(start, start + 3).map(entry => <article className="requirements-audit" key={entry.id}>
        <strong>{entry.summary}</strong>
        <p>{entry.actor} · Phiên bản {entry.revision}</p>
        <time dateTime={entry.at}>{shortTime(entry.at)} · {fullDate(entry.at)}</time>
        <dl><dt>Trước thay đổi</dt><dd>{entry.before}</dd><dt>Sau thay đổi</dt><dd>{entry.after}</dd></dl>
      </article>)}</>}
      {!entries.length && <EmptyState title="Chưa có dữ liệu" description={tab === 'audit' ? 'Các thay đổi quy tắc tiếp theo sẽ hiển thị ở đây và trong giao diện của con.' : 'Hoạt động mới sẽ xuất hiện khi có dữ liệu.'} />}
    </div>
    <Pager page={current} total={entries.length} pageSize={3} onChange={setPage} />
    <div className="dialog-actions"><Button onClick={close}>Đóng</Button></div>
  </LiquidDialog>;
}
