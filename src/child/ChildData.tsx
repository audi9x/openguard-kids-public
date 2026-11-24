import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Button, EmptyState } from '../components/ui';
import { useDemo } from '../state/store';
import type { DemoNotification, DemoState, RequestInput } from '../state/types';
import type { AuditRecord, PolicyDocument, Report, RequestRecord } from '../live/types';
import { blockedDomainsForDemo, blockedDomainsForDevice } from './blockedDomains';

interface AgentStatus {
  device_id: string; child_id: string; used_seconds: number; remaining_seconds: number;
  effective_limit_seconds: number; policy_version: number; locked: boolean;
  online: boolean; last_sync: string | null; actor: string; management_active: boolean;
  policy_expired: boolean; network_error: string | null; generation: number;
  device_name?: string;
  notice_history?: { id: string; title: string; message: string; created_at: string }[];
}
interface BridgeRules { document: PolicyDocument; actor: string; version: number }
interface Cached<T> { data: T | null; last_sync: string | null; online: boolean }
interface Snapshot {
  status: AgentStatus; rules: BridgeRules; report: Report | null;
  requests: RequestRecord[]; audit: AuditRecord[];
}
interface ChildData {
  state: DemoState;
  agent: boolean;
  blockedDomains: string[];
  status?: AgentStatus;
  report?: Report | null;
  actions: {
    submitRequest(input: RequestInput): string | Promise<string>;
    markNotificationsRead(): void;
  };
}
const ChildContext = createContext<ChildData | null>(null);

function notifications(snapshot: Snapshot): DemoNotification[] {
  const decisions = snapshot.requests.filter(request => request.status !== 'pending').map(request => ({
    id: request.id, title: request.status === 'approved' ? 'Bố mẹ đã đồng ý yêu cầu' : 'Bố mẹ đã trả lời yêu cầu',
    message: request.status === 'approved'
      ? 'Con xem thời gian và quy tắc hiện tại để biết thay đổi đã được áp dụng nhé.'
      : 'Yêu cầu chưa được đồng ý. Con có thể trao đổi thêm với bố mẹ.',
    createdAt: request.decided_at ?? request.created_at, read: false,
  }));
  return [
    ...(snapshot.status.notice_history ?? []).map(notice => ({
      id: notice.id, title: notice.title, message: notice.message,
      createdAt: notice.created_at, read: false,
    })),
    ...decisions,
    ...snapshot.audit.map(entry => ({
      id: entry.id, title: entry.action === 'policy_changed' ? 'Quy tắc đã được cập nhật' : entry.action,
      message: `${entry.actor} đã cập nhật quy tắc. Con có thể xem nội dung trước và sau trong Lịch sử.`,
      createdAt: entry.at, read: false,
    })),
  ].sort((a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt));
}

function viewState(snapshot: Snapshot, read: Set<string>): DemoState {
  const { document } = snapshot.rules;
  const usage = new Map(snapshot.report?.apps.map(app => [app.name, app.seconds / 60]) ?? []);
  const apps = document.apps.map(app => ({ ...app, usedMinutes: usage.get(app.name) ?? 0 }));
  for (const [name, usedMinutes] of usage) {
    if (!apps.some(app => app.name === name)) apps.push({
      id: `observed-${name}`, name, category: 'Đã sử dụng', usedMinutes,
      allowed: true, limitMinutes: document.time.weekdayMinutes, scheduleEnabled: false,
      schedule: { start: '00:00', end: '23:59' },
    });
  }
  return {
    version: 2,
    parent: { name: snapshot.rules.actor, email: '', notificationsEnabled: true },
    child: { name: 'con', age: 0 }, // The device contract does not expose the child's age.
    device: {
      name: snapshot.status.device_name || 'Thiết bị này', online: snapshot.status.online, locked: snapshot.status.locked,
      paused: !snapshot.status.management_active, breakUntil: null,
      usedMinutes: snapshot.status.used_seconds / 60,
      dailyLimitMinutes: snapshot.status.effective_limit_seconds / 60,
    },
    apps,
    webFilter: {
      enabled: document.web.enabled,
      rules: document.web.rules.map(rule => ({ id: rule.hostname, hostname: rule.hostname, enabled: rule.enabled })),
    },
    policy: { revision: snapshot.rules.version, time: document.time, web: document.web },
    requests: snapshot.requests.map(request => ({
      id: request.id, kind: request.kind, status: request.status,
      createdAt: request.created_at, decidedAt: request.decided_at,
      minutes: request.minutes, appId: request.app_id, website: request.website, note: request.note,
      delivery: request.delivery, deliveryError: request.delivery_error,
    })),
    notifications: notifications(snapshot).map(item => ({ ...item, read: read.has(item.id) })),
    audit: snapshot.audit.map(entry => ({
      id: entry.id, at: entry.at, actor: entry.actor, summary: entry.action,
      before: typeof entry.before === 'string' ? entry.before : JSON.stringify(entry.before),
      after: typeof entry.after === 'string' ? entry.after : JSON.stringify(entry.after), revision: entry.revision,
    })),
    domainUsage: snapshot.report?.domains.map(domain => ({ hostname: domain.hostname, minutes: 0, blocked: domain.blocked })) ?? [],
    activity: [],
    reports: { today: snapshot.report?.chart.map(point => ({ label: point.label, minutes: point.seconds / 60 })) ?? [], week: [], month: [] },
  };
}

function AgentChildProvider({ children }: { children: ReactNode }) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [error, setError] = useState('');
  const [read, setRead] = useState<Set<string>>(new Set());
  const csrf = useRef('');
  const refreshing = useRef(false);

  async function call<T>(path: string, body?: unknown): Promise<T> {
    const response = await fetch(`/bridge/${path}`, {
      method: body === undefined ? 'GET' : 'POST', credentials: 'same-origin', cache: 'no-store',
      headers: body === undefined ? {} : { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf.current },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: AbortSignal.timeout(12000),
    });
    const value = await response.json();
    if (!response.ok) throw new Error(typeof value.error?.message === 'string' ? value.error.message
      : typeof value.error === 'string' ? value.error : 'Chưa liên lạc được với Agent trên máy này.');
    return value as T;
  }

  async function refresh() {
    if (refreshing.current) return;
    refreshing.current = true;
    try {
      if (!csrf.current) csrf.current = (await call<{ csrf_token: string }>('session')).csrf_token;
      const [status, rules, report, requests, audit] = await Promise.all([
        call<AgentStatus>('status'), call<BridgeRules>('rules'),
        call<Cached<Report>>('reports'), call<Cached<{ requests: RequestRecord[] }>>('requests'),
        call<Cached<{ entries: AuditRecord[] }>>('audit'),
      ]);
      if (!rules.document || !status.device_id) throw new Error('Agent chưa có chính sách hợp lệ. Con nhờ bố mẹ kiểm tra ghép đôi.');
      setSnapshot({ status, rules, report: report.data, requests: requests.data?.requests ?? [], audit: audit.data?.entries ?? [] });
      setError('');
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : 'Chưa kết nối được Agent trên máy này.');
    } finally { refreshing.current = false; }
  }

  useEffect(() => {
    void refresh();
    const interval = window.setInterval(() => { void refresh(); }, 5000);
    return () => window.clearInterval(interval);
    // The bridge client uses one stable origin and an opaque session for this mount.
  }, []);

  if (!snapshot || error) return <main className="child-experience"><section className="child-companion child-bridge-state">
    <EmptyState title={error ? 'Chưa kết nối được Agent' : 'Đang kết nối Agent'} description={error || 'Đang đọc trạng thái trên máy này.'} />
    <Button onClick={() => { csrf.current = ''; void refresh(); }}>Thử lại</Button>
  </section></main>;

  const value: ChildData = {
    state: viewState(snapshot, read), agent: true, status: snapshot.status, report: snapshot.report,
    blockedDomains: blockedDomainsForDevice(snapshot.report, snapshot.status.child_id, snapshot.status.device_id),
    actions: {
      async submitRequest(input) {
        const result = await call<RequestRecord>('requests', { ...input, app_id: input.appId });
        setSnapshot(current => current ? { ...current, requests: [result, ...current.requests.filter(item => item.id !== result.id)] } : current);
        return result.id;
      },
      markNotificationsRead() { setRead(new Set(notifications(snapshot).map(item => item.id))); },
    },
  };
  return <ChildContext.Provider value={value}>{children}</ChildContext.Provider>;
}

export function ChildDataProvider({ children }: { children: ReactNode }) {
  const { search } = useLocation();
  return new URLSearchParams(search).get('agent') === '1'
    ? <AgentChildProvider>{children}</AgentChildProvider> : children;
}

export function useChildData(): ChildData {
  const demo = useDemo();
  return useContext(ChildContext) ?? { ...demo, agent: false, blockedDomains: blockedDomainsForDemo(demo.state) };
}

export function useChildNavigate() {
  const navigate = useNavigate();
  const { search } = useLocation();
  return (path: string) => navigate(path + (new URLSearchParams(search).get('agent') === '1' ? '?agent=1' : ''));
}
