import { useState } from 'react';
import { LiquidSegmented } from '@liquefy-ui/react';
import { Activity, BarChart3, Clock3 } from 'lucide-react';
import { AppMark, Button, EmptyState, PageHeader, Pager, Panel, useCompact } from '../components/ui';
import { ReportDetailsDialog } from '../components/ReportDetailsDialog';
import { fullDate, minutes, shortTime, usageDuration } from '../lib/format';
import { useFamily as useDemo } from '../live/FamilyProvider';
import type { ReportPeriod, ReportPoint } from '../state/types';
import { eventLabels } from '../live/eventLabels';
import './requests-reports.css';
import { reportApplications, activityIdentity } from '../lib/activity';

const periods = [{ value: 'today', label: 'Hôm nay' }, { value: 'week', label: '7 ngày' }, { value: 'month', label: '30 ngày' }];

function UsageChart({ points, compact }: { points: ReportPoint[]; compact: boolean }) {
  const width = compact ? 320 : 680;
  const height = compact ? 132 : 198;
  const top = 12;
  const plotHeight = height - 38;
  const maximum = Math.max(1, ...points.map(point => point.minutes));
  const step = (width - 12) / Math.max(1, points.length);
  const barWidth = Math.min(compact ? 27 : 48, step * .54);
  const labelInterval = Math.max(1, Math.ceil(points.length / (compact ? 6 : 9)));
  return <svg className="usage-chart" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={`Biểu đồ thời gian sử dụng: ${points.map(point => `${point.label}, ${minutes(point.minutes)}`).join('; ')}`}>
    {[0, .5, 1].map(ratio => <line key={ratio} x1="0" x2={width} y1={top + plotHeight * ratio} y2={top + plotHeight * ratio} stroke="#e8eee9" strokeDasharray={ratio === 1 ? undefined : '3 5'} />)}
    {points.map((point, index) => {
      const barHeight = point.minutes / maximum * plotHeight;
      const x = 6 + index * step + (step - barWidth) / 2;
      return <g key={`${point.label}-${index}`}><title>{point.label}: {minutes(point.minutes)}</title><rect x={x} y={top + plotHeight - Math.max(3, barHeight)} width={barWidth} height={Math.max(3, barHeight)} rx={Math.min(7, barWidth / 2)} fill={point.minutes === maximum ? '#25876a' : '#b9d8c8'} />{index % labelInterval === 0 && <text x={6 + index * step + step / 2} y={height - 7} textAnchor="middle" fill="#7a8b81" fontSize={compact ? 10 : 12} fontFamily="inherit">{point.label}</text>}</g>;
    })}
  </svg>;
}

export default function Reports() {
  const { state, mode, connection } = useDemo();
  const compact = useCompact();
  const [period, setPeriod] = useState<ReportPeriod>('today');
  const [detail, setDetail] = useState('apps');
  const [appPage, setAppPage] = useState(1);
  const [activityPage, setActivityPage] = useState(1);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const points = state.reports[period];
  const liveReport = mode === 'live' ? connection?.loaded?.reports?.[period] : null;
  const total = liveReport ? liveReport.total_seconds / 60 : points.reduce((sum, point) => sum + point.minutes, 0);
  const baseUsage = state.apps.reduce((sum, app) => sum + app.usedMinutes, 0);
  const apps = mode === 'live' ? liveReport ? reportApplications(liveReport, state) : []
    : [...state.apps].sort((a, b) => b.usedMinutes - a.usedMinutes).map(app => ({ ...app, icon: activityIdentity(app.id).icon }));
  const appPageSize = compact ? 3 : 4;
  const currentAppPage = Math.min(appPage, Math.max(1, Math.ceil(apps.length / appPageSize)));
  const currentApps = apps.slice((currentAppPage - 1) * appPageSize, currentAppPage * appPageSize);
  const activityPageSize = compact ? 2 : 3;
  const entries = liveReport ? liveReport.events.map((event, index) => ({ id: `${event.device_id}-${event.ts}-${index}`, title: eventLabels[event.type] || event.type, description: event.subject, at: event.ts, appId: undefined as string | undefined })) : state.activity;
  const currentActivityPage = Math.min(activityPage, Math.max(1, Math.ceil(entries.length / activityPageSize)));
  const activity = entries.slice((currentActivityPage - 1) * activityPageSize, currentActivityPage * activityPageSize);

  return <div className="page reports-page"><PageHeader eyebrow="Nhìn lại một chút" title="Nhịp sử dụng của con" description="Hiểu thói quen, cùng con tìm sự cân bằng." action={<Button tone="quiet" onClick={() => setDetailsOpen(true)}>Chi tiết báo cáo</Button>} />
    <div className="page-body reports-body">
      <div className="reports-toolbar"><LiquidSegmented label="Khoảng thời gian báo cáo" value={period} onValueChange={value => { setPeriod(value as ReportPeriod); setAppPage(1); setActivityPage(1); }} options={periods} /><span className="reports-period-note">{mode === 'live' ? 'Dữ liệu từ Agent' : 'Dữ liệu hoạt động mẫu'}</span></div>
      <div className="reports-main-grid"><Panel className="reports-chart-panel"><div className="reports-chart-heading"><div><span className="reports-overline">Tổng thời gian sử dụng</span><strong>{minutes(total)}</strong></div><span className="reports-chart-symbol"><Clock3 size={22} /></span></div>{points.length ? <UsageChart points={points} compact={compact} /> : <EmptyState icon={<BarChart3 />} title="Chưa có hoạt động" description="Thời gian sử dụng sẽ xuất hiện tại đây." />}</Panel>
        {compact && <LiquidSegmented className="reports-detail-tabs" label="Chi tiết báo cáo" size="sm" value={detail} onValueChange={setDetail} options={[{ value: 'apps', label: 'Ứng dụng' }, { value: 'activity', label: 'Hoạt động' }]} />}
        {(!compact || detail === 'apps') && <Panel className="reports-apps-panel"><h2>Thời gian theo ứng dụng</h2>{apps.length ? <><div className="reports-app-list">{currentApps.map(app => {
          const usage = mode === 'live' ? app.usedMinutes : baseUsage ? Math.round(total * app.usedMinutes / baseUsage) : 0;
          const fraction = total ? usage / total * 100 : 0;
          return <div key={app.id} className="reports-app-row"><AppMark id={app.icon} /><div className="reports-app-copy"><div><strong>{app.name}</strong><span>{mode === 'live' ? usageDuration(usage * 60) : minutes(usage)}</span></div><span className="reports-app-track" aria-hidden="true"><i style={{ width: `${Math.min(100, fraction)}%` }} /></span></div></div>;
        })}</div>{apps.length > appPageSize && <Pager page={currentAppPage} total={apps.length} pageSize={appPageSize} onChange={setAppPage} />}</> : <EmptyState icon={<BarChart3 />} title="Chưa có ứng dụng" description="Ứng dụng có hoạt động sẽ hiển thị ở đây." />}</Panel>}
      </div>
      {(!compact || detail === 'activity') && <Panel className="reports-activity-panel"><div className="reports-activity-heading"><h2>Nhật ký gần đây</h2><span>{entries.length} hoạt động</span></div>{activity.length ? <><div className="reports-activity-list">{activity.map(entry => <div className="reports-activity-row" key={entry.id}><span className="reports-activity-icon">{entry.appId ? <AppMark id={entry.appId} /> : <Activity size={17} />}</span><div><strong>{entry.title}</strong><p>{entry.description}</p></div><time dateTime={entry.at}>{shortTime(entry.at)}<span>{fullDate(entry.at)}</span></time></div>)}</div>{entries.length > activityPageSize && <Pager page={currentActivityPage} total={entries.length} pageSize={activityPageSize} onChange={setActivityPage} />}</> : <EmptyState icon={<Activity />} title="Ngày mới đang bắt đầu" description="Hoạt động mới sẽ được ghi nhận ở đây." />}</Panel>}
    </div>
    <ReportDetailsDialog period={period} open={detailsOpen} onClose={() => setDetailsOpen(false)} />
  </div>;
}
