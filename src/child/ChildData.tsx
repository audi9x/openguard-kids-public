import { createContext, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { useDemo } from '../state/store';
import type { DemoNotification, DemoState, RequestInput } from '../state/types';
import type { AuditRecord, PolicyDocument, Report, RequestRecord } from '../live/types';
import type { HistoryEntry } from './policyHistory';
import { blockedDomainsForDemo, blockedDomainsForDevice } from './blockedDomains';
import { matchesAppSubject } from '../lib/activity';
import { checkPolicy, checkReport, checkRequests } from '../live/viewData';
import AgentHostStatus, { type AgentHostInfo } from './AgentHostStatus';
import ChildStartupHome from './ChildStartupHome';
import type { DnsStatus } from './presentation';

interface AgentStatus {
  device_id: string; child_id: string; used_seconds: number; remaining_seconds: number;
  effective_limit_seconds: number; policy_version: number; locked: boolean;
  online: boolean; last_sync: string | null; actor: string; management_active: boolean;
  management_state?: 'active' | 'admin_paused' | 'child_session_inactive' | 'session_worker_unavailable' | 'purge_pending' | 'tray_recovering' | 'tray_unavailable';
  policy_expired: boolean; network_error: string | null; generation: number;
  device_name?: string;
  child_name?: string | null;
  dns?: DnsStatus;
  notice_history?: { id: string; title: string; message: string; created_at: string; blocked_domain?: string }[];
}
interface BridgeRules { document: PolicyDocument; actor: string; version: number }
interface Cached<T> { data: T | null; last_sync: string | null; online: boolean }
interface Snapshot {
  status: AgentStatus; rules: BridgeRules; report: Report | null;
  requests: RequestRecord[]; audit: AuditRecord[];
  noticesState?: 'loading' | 'ready' | 'unavailable';
  reportUnavailable?: boolean;
}
type ChildState = Omit<DemoState, 'audit'> & { audit: HistoryEntry[] };
interface ChildData {
  state: ChildState;
  agent: boolean;
  blockedDomains: string[];
  status?: AgentStatus;
  report?: Report | null;
  bridgeError?: string;
  bridgeIssue?: 'bridge' | 'ipc' | 'policy';
  noticesState?: Snapshot['noticesState'];
  reportUnavailable?: boolean;
  openStatus?(): void;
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
    ...(snapshot.status.notice_history ?? []).filter(notice => notice.title !== 'Website đang được giới hạn').map(notice => ({
      id: notice.id, title: notice.title, message: notice.message,
      createdAt: notice.created_at, read: false,
    })),
    ...decisions,
  ].sort((a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt)).slice(0, 20);
}

function viewState(snapshot: Snapshot, read: Set<string>): ChildState {
  const { document } = snapshot.rules;
  const usage = new Map(snapshot.report?.apps.map(app => [app.name, app.seconds / 60]) ?? []);
  const apps = document.apps.map(app => ({ ...app, usedMinutes: [...usage].reduce(
    (minutes, [name, duration]) => minutes + (matchesAppSubject(name, app) ? duration : 0), 0),
  }));
  for (const [name, usedMinutes] of usage) {
    if (!apps.some(app => matchesAppSubject(name, app))) apps.push({
      id: `observed-${name}`, name, category: 'Đã sử dụng', usedMinutes,
      allowed: true, limitMinutes: document.time.weekdayMinutes, scheduleEnabled: false,
      schedule: { start: '00:00', end: '23:59' },
    });
  }
  return {
    version: 2,
    parent: { name: snapshot.rules.actor, email: '', notificationsEnabled: true },
    child: { name: snapshot.status.child_name?.trim() || 'con', age: 0 },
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
    audit: snapshot.audit,
    domainUsage: snapshot.report?.domains.map(domain => ({ hostname: domain.hostname, minutes: 0, blocked: domain.blocked, queries: domain.queries })) ?? [],
    activity: [],
    reports: { today: snapshot.report?.chart.map(point => ({ label: point.label, minutes: point.seconds / 60 })) ?? [], week: [], month: [] },
  };
}

function AgentChildProvider({ children }: { children: ReactNode }) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [error, setError] = useState('');
  const [issue, setIssue] = useState<'bridge' | 'ipc' | 'policy'>('bridge');
  const [read, setRead] = useState<Set<string>>(new Set());
  const [host, setHost] = useState<AgentHostInfo | null>(null);
  const [viewer, setViewer] = useState(false);
  const [loading, setLoading] = useState(true);
  const [technical, setTechnical] = useState(false);
  const csrf = useRef('');
  const refreshing = useRef(false);
  const historyRefreshing = useRef(false);
  const requestRevision = useRef(0);
  const controller = useRef<AbortController | null>(null);
  const pendingControllers = useRef(new Set<AbortController>());

  async function call<T>(path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
    const response = await fetch(`/bridge/${path}`, {
      method: body === undefined ? 'GET' : 'POST', credentials: 'same-origin', cache: 'no-store',
      headers: body === undefined ? {} : { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf.current },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: signal ? AbortSignal.any([signal, AbortSignal.timeout(12000)]) : AbortSignal.timeout(12000),
    });
    const value = await response.json();
    if (!response.ok) throw new Error(typeof value.error?.message === 'string' ? value.error.message
      : typeof value.error === 'string' ? value.error : 'Chưa liên lạc được với Agent trên máy này.');
    return value as T;
  }

  async function refresh() {
    if (refreshing.current && !controller.current?.signal.aborted) return;
    refreshing.current = true;
    controller.current = new AbortController();
    const requestController = controller.current;
    pendingControllers.current.add(requestController);
    const signal = requestController.signal;
    let phase: 'bridge' | 'ipc' | 'policy' = 'bridge';
    try {
      const session = await call<{ csrf_token: string; mode?: 'viewer' | 'child'; agent?: AgentHostInfo }>('session', undefined, signal);
      if (signal.aborted) return;
      csrf.current = session.csrf_token;
      setHost(session.agent ?? null);
      setViewer(session.mode === 'viewer');
      if (session.mode === 'viewer') { setSnapshot(null); setError(''); return; }
      phase = 'ipc';
      // The time/policy view does not wait for reports, request history or audit.
      const [status, rules] = await Promise.all([
        call<AgentStatus>('status', undefined, signal), call<BridgeRules>('rules', undefined, signal),
      ]);
      if (signal.aborted) return;
      phase = 'policy';
      if (!rules.document || !status.device_id) throw new Error('Agent chưa có chính sách hợp lệ. Con nhờ bố mẹ kiểm tra ghép đôi.');
      checkPolicy(rules.document);
      setSnapshot(current => ({ status, rules,
        report: current?.status.device_id === status.device_id ? current.report : null,
        reportUnavailable: current?.status.device_id === status.device_id && current.reportUnavailable,
        requests: current?.status.device_id === status.device_id ? current.requests : [],
        audit: current?.status.device_id === status.device_id ? current.audit : [],
        noticesState: current?.status.device_id === status.device_id ? current.noticesState : 'loading',
      }));
      setLoading(false);
      setError('');
      // Slow history never holds the five-second status/policy polling lock.
      if (controller.current?.signal === signal) refreshing.current = false;
      if (historyRefreshing.current) return;
      historyRefreshing.current = true;
      const revisionAtRead = requestRevision.current;
      const optional = await Promise.allSettled([
        call<Cached<Report>>('reports', undefined, signal).then(result => {
          if (result.data != null) checkReport(result.data);
          if (!signal.aborted) setSnapshot(current => current?.status.device_id === status.device_id ? { ...current, report: result.data } : current);
        }),
        call<Cached<{ requests: RequestRecord[] }>>('requests', undefined, signal).then(result => {
          if (result.data != null) checkRequests(result.data.requests);
          if (!signal.aborted && requestRevision.current === revisionAtRead) setSnapshot(current => current?.status.device_id === status.device_id ? { ...current, requests: result.data?.requests ?? [] } : current);
        }),
        call<Cached<{ entries: AuditRecord[] }>>('audit', undefined, signal).then(result => {
          if (result.data != null && !Array.isArray(result.data.entries)) throw new Error('Nhật ký chưa hợp lệ.');
          if (!signal.aborted) setSnapshot(current => current?.status.device_id === status.device_id ? { ...current, audit: result.data?.entries ?? [] } : current);
        }),
      ]);
      historyRefreshing.current = false;
      if (!signal.aborted) setSnapshot(current => current?.status.device_id === status.device_id
        ? { ...current, reportUnavailable: optional[0].status === 'rejected',
          noticesState: optional[1].status === 'fulfilled' && optional[2].status === 'fulfilled' ? 'ready' : 'unavailable' } : current);
    } catch (cause) {
      if (!signal.aborted) {
        setIssue(phase);
        setError(cause instanceof Error ? cause.message : 'Chưa kết nối được Agent trên máy này.');
      }
    } finally {
      if (!signal.aborted) setLoading(false);
      if (controller.current?.signal === signal) refreshing.current = false;
      pendingControllers.current.delete(requestController);
    }
  }

  useEffect(() => {
    void refresh();
    const interval = window.setInterval(() => { void refresh(); }, 5000);
    const requests = pendingControllers.current;
    return () => { window.clearInterval(interval); for (const pending of requests) pending.abort(); };
    // The bridge client uses one stable origin and an opaque session for this mount.
  }, []);

  if (technical && host) return <AgentHostStatus info={host} error={error} viewOnly={viewer}
    ipc={viewer ? 'Không truy cập trong chế độ xem' : error ? issue === 'policy' ? 'Đã nhận dữ liệu' : issue === 'bridge' ? 'Chưa xác minh' : 'Chưa kết nối' : snapshot ? 'Đã nhận dữ liệu' : 'Đang kết nối'}
    issue={issue}
    cloud={error ? undefined : snapshot?.status} onBack={() => setTechnical(false)}
    onRefresh={() => { void refresh(); }} onPair={async () => { await call('pair', {}); }} />;

  if (!snapshot || viewer) return <ChildStartupHome host={host} viewer={viewer} loading={loading} error={error} issue={issue}
    onStatus={() => setTechnical(true)} onRefresh={() => { setLoading(true); void refresh(); }} onPair={() => setTechnical(true)} />;

  const value: ChildData = {
    state: viewState(snapshot, read), agent: true, status: snapshot.status, report: snapshot.report, reportUnavailable: snapshot.reportUnavailable,
    bridgeError: error, bridgeIssue: issue, noticesState: snapshot.noticesState, openStatus: () => setTechnical(true),
    blockedDomains: blockedDomainsForDevice(snapshot.report, snapshot.status.child_id, snapshot.status.device_id,
      snapshot.status.notice_history?.flatMap(notice => notice.blocked_domain ? [notice.blocked_domain] : []).reverse()),
    actions: {
      async submitRequest(input) {
        const result = await call<RequestRecord>('requests', { ...input, app_id: input.appId });
        checkRequests([result]);
        requestRevision.current++;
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
