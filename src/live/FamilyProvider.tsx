import { createContext, useCallback, useContext, useEffect, useRef, useState, type ReactNode } from 'react';
import { useDemo } from '../state/store';
import { validateWebsiteImportBatch } from '../state/websiteImport';
import { matchesAppSubject } from '../lib/activity';
import type { DemoActions, DemoState, ReportPeriod } from '../state/types';
import { ApiError, FamilyApi } from './api';
import type { Account, AuditRecord, ChildRecord, CommandRecord, DeviceRecord, DisplayNames, Family, PolicyDocument, PolicyRecord, Report, Session } from './types';
import { eventLabels } from './eventLabels';
import { checkPolicy, checkReport, checkRequests } from './viewData';

type Mode = 'demo' | 'live';
type FamilyActions = { [Key in keyof DemoActions]: (...args: Parameters<DemoActions[Key]>) => ReturnType<DemoActions[Key]> | Promise<ReturnType<DemoActions[Key]>> };
type Reports = Record<ReportPeriod, Report>;
interface LoadedFamily {
  family: Family; child: ChildRecord | null; device: DeviceRecord | null; policy: PolicyRecord | null;
  reports: Reports | null; view: DemoState | null;
}
interface FamilyConnection {
  mode: Mode; status: 'idle' | 'loading' | 'signed-out' | 'ready' | 'error';
  account: Account | null; loaded: LoadedFamily | null; busy: boolean; error: string;
  authenticate(kind: 'login' | 'register', input: { email: string; password: string; name?: string }): Promise<void>;
  enterDemo(): Promise<void>; leaveDemo(): void; logout(): Promise<void>; refresh(): Promise<void>;
  select(childId: string, deviceId?: string): Promise<void>;
  createChild(name: string, age: number, id: string): Promise<void>;
  renameDisplayNames(names: DisplayNames, childId: string, deviceId: string): Promise<void>;
  enroll(childId: string, deviceName: string): Promise<{ code: string; expires_at: string }>;
  saveApplication(app: PolicyDocument['apps'][number]): Promise<void>;
  revokeDevice(deviceId: string): Promise<void>;
  dismissError(): void;
  actions: FamilyActions;
}

const modeKey = 'openguard-kids-data-mode';
const demoConsentKey = 'openguard-kids-explicit-demo';
const contextKey = 'openguard-kids-live-context';
const FamilyContext = createContext<FamilyConnection | null>(null);

function savedMode(): Mode {
  try {
    return sessionStorage.getItem(demoConsentKey) === 'true' && localStorage.getItem(modeKey) === 'demo' ? 'demo' : 'live';
  } catch { return 'live'; }
}
function setDemoConsent(enabled: boolean) {
  try {
    if (enabled) sessionStorage.setItem(demoConsentKey, 'true');
    else sessionStorage.removeItem(demoConsentKey);
  } catch { /* Explicit selection remains usable for the current render. */ }
}
function savePreference(key: string, value: string) {
  try { localStorage.setItem(key, value); } catch { /* Selection remains usable in memory. */ }
}
function storedChoice(accountId: string): { childId?: string; deviceId?: string } {
  try {
    const choice = JSON.parse(localStorage.getItem(contextKey) || 'null');
    return choice?.accountId === accountId ? choice : {};
  } catch { return {}; }
}
function displayValue(value: unknown) {
  return typeof value === 'string' ? value : JSON.stringify(value, null, 2) ?? '';
}
function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : 'Chưa hoàn tất thao tác. Vui lòng thử lại.';
}
function isWeekend(timezone: string) {
  const day = new Intl.DateTimeFormat('en-US', { timeZone: timezone, weekday: 'short' }).format(new Date());
  return day === 'Sat' || day === 'Sun';
}

function makeView(family: Family, child: ChildRecord, device: DeviceRecord | null, policy: PolicyRecord, reports: Reports, audit: AuditRecord[]): DemoState {
  const document = policy.document;
  const baseLimit = isWeekend(document.timezone) ? document.time.weekendMinutes : document.time.weekdayMinutes;
  const effectiveLimit = device?.effective_limit_seconds == null ? baseLimit : device.effective_limit_seconds / 60;
  const usage = reports.today;
  return {
    version: 2,
    parent: { name: family.parent.name, email: family.parent.email, notificationsEnabled: true },
    child: { name: child.name, age: child.age },
    device: {
      name: device?.name || 'Chưa ghép thiết bị', online: device?.online ?? false,
      locked: device?.locked ?? false, paused: false, breakUntil: null,
      usedMinutes: (device?.used_seconds ?? 0) / 60, dailyLimitMinutes: effectiveLimit,
    },
    apps: document.apps.map(app => ({ ...app,
      usedMinutes: usage.apps.reduce((seconds, entry) => seconds + (matchesAppSubject(entry.name, app) ? entry.seconds : 0), 0) / 60,
    })),
    webFilter: {
      enabled: document.web.enabled,
      rules: document.web.rules.map(rule => ({ ...rule, id: rule.id || rule.hostname })),
    },
    policy: { revision: policy.version, time: document.time, web: document.web },
    audit: audit.map(entry => ({
      id: entry.id, at: entry.at, actor: `${entry.actor} · ${entry.ip}`,
      summary: entry.action === 'policy_updated' ? 'Cập nhật quy tắc' : entry.action,
      before: displayValue(entry.before), after: displayValue(entry.after), revision: entry.revision,
    })),
    domainUsage: usage.domains.map(domain => ({ hostname: domain.hostname, minutes: 0, blocked: domain.blocked, queries: domain.queries })),
    requests: family.requests.filter(request => request.child_id === child.id).map(request => ({
      id: request.id, kind: request.kind, status: request.status, createdAt: request.created_at,
      ...(request.minutes == null ? {} : { minutes: request.minutes }),
      ...(request.app_id ? { appId: request.app_id } : {}),
      ...(request.website ? { website: request.website } : {}),
      ...(request.note ? { note: request.note } : {}),
      ...(request.decided_at ? { decidedAt: request.decided_at } : {}),
    })),
    notifications: [],
    activity: usage.events.map((event, index) => ({
      id: `${event.device_id}-${event.ts}-${index}`, title: eventLabels[event.type] || event.type,
      description: event.subject, at: event.ts, minutes: event.duration_sec / 60,
    })),
    reports: {
      today: reports.today.chart.map(point => ({ label: point.label, minutes: point.seconds / 60 })),
      week: reports.week.chart.map(point => ({ label: point.label, minutes: point.seconds / 60 })),
      month: reports.month.chart.map(point => ({ label: point.label, minutes: point.seconds / 60 })),
    },
  };
}

export function FamilyProvider({ children }: { children: ReactNode }) {
  const [api] = useState(() => new FamilyApi());
  const [mode, setMode] = useState<Mode>(savedMode);
  const [status, setStatus] = useState<FamilyConnection['status']>('idle');
  const [account, setAccount] = useState<Account | null>(null);
  const [loaded, setLoaded] = useState<LoadedFamily | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const current = useRef<LoadedFamily | null>(null);
  const signedIn = useRef<Account | null>(null);
  const mutationPending = useRef(false);
  const generation = useRef(0);
  const sessionIntent = useRef(0);

  const refresh = useCallback(async (choice?: { childId?: string; deviceId?: string }) => {
    const user = signedIn.current;
    if (!user) return;
    const requestId = ++generation.current;
    const family = await api.request<Family>('/family');
    if (!family?.parent || !Array.isArray(family.children) || !Array.isArray(family.devices) || !Array.isArray(family.policies)) {
      throw new ApiError(502, 'invalid_family', 'Dữ liệu gia đình từ máy chủ chưa hợp lệ.');
    }
    checkRequests(family.requests);
    const preference = choice ?? (current.current ? { childId: current.current.child?.id, deviceId: current.current.device?.id } : storedChoice(user.id));
    const activeChildren = family.children.filter(child => !child.deleted_at);
    const child = activeChildren.find(item => item.id === preference.childId) ?? activeChildren[0] ?? null;
    const devices = family.devices.filter(device => device.child_id === child?.id);
    const device = devices.find(item => item.id === preference.deviceId) ?? devices[0] ?? null;
    const policy = family.policies.filter(item => item.child_id === child?.id).sort((a, b) => b.version - a.version)[0] ?? null;
    let reports: Reports | null = null;
    let audit: AuditRecord[] = [];
    if (child && policy) {
      checkPolicy(policy.document);
      const [today, week, month, history] = await Promise.all([
        api.request<Report>(`/reports?child_id=${encodeURIComponent(child.id)}&period=today`),
        api.request<Report>(`/reports?child_id=${encodeURIComponent(child.id)}&period=week`),
        api.request<Report>(`/reports?child_id=${encodeURIComponent(child.id)}&period=month`),
        api.request<{ entries: AuditRecord[] }>(`/audit?child_id=${encodeURIComponent(child.id)}`),
      ]);
      [today, week, month].forEach(checkReport);
      if (!Array.isArray(history?.entries)) throw new Error('Nhật ký chưa hợp lệ. Vui lòng tải lại.');
      reports = { today, week, month };
      audit = history.entries;
    }
    if (requestId !== generation.current || signedIn.current?.id !== user.id) return;
    const next = { family, child, device, policy, reports, view: child && policy && reports ? makeView(family, child, device, policy, reports, audit) : null };
    current.current = next;
    setLoaded(next);
    savePreference(contextKey, JSON.stringify({ accountId: user.id, childId: child?.id, deviceId: device?.id }));
    setStatus('ready');
  }, [api]);

  function expire() {
    sessionIntent.current++;
    generation.current++;
    signedIn.current = null;
    current.current = null;
    api.setCsrf('');
    setAccount(null);
    setLoaded(null);
    setStatus('signed-out');
    setDemoConsent(false);
    setError('Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.');
  }

  useEffect(() => {
    api.onExpired = expire;
    // Installed Child authenticates through its SID-bound local Bridge. It
    // does not have a Parent web session or an /api endpoint on that origin.
    const localChild = ['127.0.0.1', 'localhost', '[::1]'].includes(window.location.hostname)
      && window.location.pathname.startsWith('/child')
      && new URLSearchParams(window.location.search).get('agent') === '1';
    if (mode !== 'live' || localChild) return;
    let active = true;
    const intent = sessionIntent.current;
    setStatus('loading');
    api.request<Session>('/auth/session').then(async session => {
      if (!active || intent !== sessionIntent.current) return;
      if (!session.user?.id || !session.csrf_token) throw new ApiError(401, 'session_expired', 'Vui lòng đăng nhập lại.');
      signedIn.current = session.user;
      api.setCsrf(session.csrf_token);
      setAccount(session.user);
      setDemoConsent(false);
      await refresh();
    }).catch(reason => {
      if (!active || intent !== sessionIntent.current) return;
      if (reason instanceof ApiError && reason.status === 401) {
        signedIn.current = null;
        current.current = null;
        api.setCsrf('');
        setAccount(null);
        setLoaded(null);
        setStatus('signed-out');
      }
      else { setError(errorMessage(reason)); setStatus(signedIn.current ? 'error' : 'signed-out'); }
    });
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible' && signedIn.current && !mutationPending.current) {
        refresh().catch(reason => setError(errorMessage(reason)));
      }
    }, 10000);
    return () => { active = false; generation.current++; window.clearInterval(timer); };
  }, [api, mode, refresh]);

  async function mutate<Result>(operation: () => Promise<Result>): Promise<Result> {
    if (mutationPending.current) throw new Error('Một thao tác đang được xử lý. Vui lòng chờ.');
    mutationPending.current = true;
    setBusy(true);
    setError('');
    try { return await operation(); }
    catch (reason) {
      if (reason instanceof ApiError && reason.status === 409) {
        await refresh().catch(() => undefined);
        setError('Quy tắc đã thay đổi ở nơi khác. Dữ liệu đã được tải lại, vui lòng kiểm tra và lưu lại.');
      } else setError(errorMessage(reason));
      throw reason;
    } finally {
      mutationPending.current = false;
      setBusy(false);
    }
  }

  async function authenticate(kind: 'login' | 'register', input: { email: string; password: string; name?: string }) {
    await mutate(async () => {
      sessionIntent.current++;
      const session = await api.request<Session>(`/auth/${kind}`, 'POST', input);
      if (!session.user?.id || !session.csrf_token) throw new Error('Máy chủ chưa trả về phiên đăng nhập hợp lệ.');
      signedIn.current = session.user;
      api.setCsrf(session.csrf_token);
      setAccount(session.user);
      setDemoConsent(false);
      savePreference(modeKey, 'live');
      setMode('live');
      await refresh();
    });
  }

  async function logout() {
    await mutate(async () => {
      sessionIntent.current++;
      await api.request('/auth/logout', 'POST', {});
      expire();
      setError('');
    });
  }
  async function enterDemo() {
    sessionIntent.current++;
    if (signedIn.current) await logout();
    generation.current++;
    current.current = null;
    setLoaded(null);
    setAccount(null);
    setError('');
    setStatus('idle');
    savePreference(modeKey, 'demo');
    setDemoConsent(true);
    setMode('demo');
  }
  const leaveDemo = useCallback(() => {
    if (mode !== 'demo') return;
    sessionIntent.current++;
    setDemoConsent(false);
    savePreference(modeKey, 'live');
    setStatus('idle');
    setError('');
    setMode('live');
  }, [mode]);
  function selected() {
    const value = current.current;
    if (!value?.child || !value.policy) throw new Error('Chọn một hồ sơ trẻ trước khi thay đổi quy tắc.');
    return { ...value, child: value.child, policy: value.policy };
  }
  async function refreshAfterMutation(choice?: { childId?: string; deviceId?: string }) {
    try { await refresh(choice); }
    catch (reason) {
      setError(`Máy chủ đã nhận thay đổi nhưng chưa tải lại được trạng thái. ${errorMessage(reason)}`);
    }
  }
  async function savePolicy(update: (document: PolicyDocument) => PolicyDocument) {
    await mutate(async () => {
      const value = selected();
      const document = update(structuredClone(value.policy.document));
      await api.request('/policy', 'POST', { child_id: value.child.id, document, expected_version: value.policy.version });
      await refreshAfterMutation();
    });
  }
  async function command(kind: 'lock' | 'unlock' | 'grant_time', minutes?: 15 | 30) {
    await mutate(async () => {
      const device = selected().device;
      if (!device) throw new Error('Ghép một thiết bị trước khi gửi lệnh.');
      const key = `ogk-command-${signedIn.current?.id}-${device.id}-${kind}-${minutes ?? ''}`;
      let idempotencyKey = '';
      try { idempotencyKey = sessionStorage.getItem(key) || ''; } catch { /* Use a fresh in-memory key. */ }
      if (!idempotencyKey) idempotencyKey = crypto.randomUUID();
      try { sessionStorage.setItem(key, idempotencyKey); } catch { /* Cookies still authenticate the request. */ }
      const { command: accepted } = await api.request<{ command: CommandRecord }>('/commands', 'POST', { device_id: device.id, kind, ...(minutes ? { minutes } : {}), idempotency_key: idempotencyKey });
      try { sessionStorage.removeItem(key); } catch { /* The server already accepted this command. */ }
      const intent = sessionIntent.current;
      await refreshAfterMutation();
      if (accepted?.id && current.current?.device?.id === device.id) {
        void refreshWhenCommandSettles(accepted.id, device.id, intent);
      }
    });
  }
  async function refreshWhenCommandSettles(commandId: string, deviceId: string, intent: number) {
    for (let attempt = 0; attempt < 6; attempt++) {
      const isCurrent = () => sessionIntent.current === intent && signedIn.current && current.current?.device?.id === deviceId;
      if (!isCurrent()) return;
      const existing = current.current?.family.commands?.find(record => record.id === commandId);
      if (existing?.status === 'executed' || existing?.status === 'failed') return;
      await new Promise(resolve => window.setTimeout(resolve, 1000));
      if (!isCurrent()) return;
      try {
        const family = await api.request<Family>('/family');
        const receipt = family.commands?.find(record => record.id === commandId && record.device_id === deviceId);
        if ((receipt?.status === 'executed' || receipt?.status === 'failed') && isCurrent()) {
          await refresh();
          return;
        }
      } catch { return; /* The normal refresh interval still tracks the command. */ }
    }
  }
  async function unsupported() { throw new Error('Thao tác này chưa được Agent hỗ trợ trong chế độ kết nối thật.'); }
  const actions: FamilyActions = {
    updateApplication: (id, patch) => savePolicy(document => ({ ...document, apps: document.apps.map(app => app.id === id ? { ...app, ...patch } : app) })),
    setDailyLimit: minutes => savePolicy(document => {
      const weekend = isWeekend(document.timezone);
      return { ...document, time: { ...document.time, [weekend ? 'weekendMinutes' : 'weekdayMinutes']: minutes } };
    }),
    setTimePolicy: time => savePolicy(document => ({ ...document, time })),
    setWebPolicy: (web, revoked = []) => savePolicy(document => ({
      ...document,
      web: {
        ...document.web, ...web,
        schoolDomains: [...new Set([...document.web.schoolDomains, ...web.schoolDomains])],
        approvedDomains: document.web.approvedDomains.filter(domain => !revoked.includes(domain)),
      },
    })),
    grantTime: minutes => command('grant_time', minutes),
    clearChildActivity: () => mutate(async () => {
      const value = selected();
      await api.request(`/children/${encodeURIComponent(value.child.id)}`, 'DELETE');
      await refreshAfterMutation();
    }),
    setWebFilterEnabled: enabled => savePolicy(document => ({ ...document, web: { ...document.web, enabled } })),
    addWebsite: hostname => savePolicy(document => ({ ...document, web: { ...document.web, rules: [{ id: crypto.randomUUID(), hostname, enabled: true }, ...document.web.rules] } })),
    importWebsites: (hostnames, target) => mutate(async () => {
      const value = selected();
      if (target.childId !== value.child.id || target.revision !== value.policy.version) {
        throw new Error('Hồ sơ hoặc quy tắc đã thay đổi. Hãy xem trước lại danh sách trước khi xác nhận.');
      }
      const document = structuredClone(value.policy.document);
      validateWebsiteImportBatch(hostnames, document.web.rules, document.web);
      document.web.rules = [...hostnames.map(hostname => ({ id: crypto.randomUUID(), hostname, enabled: true })), ...document.web.rules];
      // The existing policy RPC commits the full batch and version atomically.
      const saved = await api.request<{ policy: PolicyRecord }>('/policy', 'POST', { child_id: value.child.id, document, expected_version: target.revision });
      if (saved.policy?.child_id !== value.child.id || saved.policy.version !== target.revision + 1
        || !Array.isArray(saved.policy.document?.web?.rules)
        || saved.policy.document.web.rules.length !== document.web.rules.length
        || !document.web.rules.every(expected => saved.policy.document.web.rules.some(rule => rule.hostname === expected.hostname && rule.enabled === expected.enabled))) {
        throw new Error('Chưa xác nhận được máy chủ đã lưu đủ danh sách. Hãy tải lại bộ lọc và xem trước lại trước khi thử lại.');
      }
      let refreshed = true;
      try { await refresh(); }
      catch (reason) {
        refreshed = false;
        setError(`Máy chủ đã lưu danh sách nhưng chưa tải lại được trạng thái. ${errorMessage(reason)}`);
      }
      return { added: hostnames.length, revision: saved.policy.version, refreshed };
    }),
    updateWebsite: (id, enabled) => savePolicy(document => ({ ...document, web: { ...document.web, rules: document.web.rules.map(rule => (rule.id || rule.hostname) === id ? { ...rule, enabled } : rule) } })),
    removeWebsite: id => savePolicy(document => ({ ...document, web: { ...document.web, rules: document.web.rules.filter(rule => (rule.id || rule.hostname) !== id) } })),
    submitRequest: async () => { throw new Error('Yêu cầu cần được gửi từ giao diện đồng hành trên máy của con.'); },
    decideRequest: (id, decision) => mutate(async () => { await api.request('/requests/decide', 'POST', { request_id: id, decision }); await refreshAfterMutation(); }),
    setLocked: locked => command(locked ? 'lock' : 'unlock'),
    setPaused: unsupported, startBreak: unsupported, endBreak: unsupported,
    saveProfile: unsupported, markNotificationsRead: unsupported, resetDemo: unsupported,
  };

  const value: FamilyConnection = {
    mode, status, account, loaded, busy, error, authenticate, enterDemo, leaveDemo, logout, actions,
    dismissError: () => setError(''),
    refresh: async () => { setError(''); await refresh(); },
    select: async (childId, deviceId) => { await mutate(() => refresh({ childId, deviceId })); },
    createChild: async (name, age, id) => {
      await mutate(async () => {
        const child = await api.request<ChildRecord>('/children', 'POST', { id, name, age });
        await refreshAfterMutation({ childId: child.id });
      });
    },
    renameDisplayNames: (names, childId, deviceId) => mutate(async () => {
      const loaded = current.current;
      if (!loaded?.family.display_names_editable || loaded.child?.id !== childId || loaded.device?.id !== deviceId) {
        throw new Error('Hồ sơ đang xem đã thay đổi. Hãy mở lại để sửa tên.');
      }
      await api.request('/family', 'PATCH', { ...names, child_id: childId, device_id: deviceId });
      await refreshAfterMutation();
    }),
    enroll: (childId, deviceName) => mutate(() => api.request('/enrollment', 'POST', { child_id: childId, device_name: deviceName })),
    saveApplication: app => savePolicy(document => ({
      ...document,
      apps: document.apps.some(value => value.id === app.id)
        ? document.apps.map(value => value.id === app.id ? app : value) : [...document.apps, app],
    })),
    revokeDevice: deviceId => mutate(async () => {
      await api.request(`/devices/${encodeURIComponent(deviceId)}`, 'DELETE');
      await refreshAfterMutation();
    }),
  };
  return <FamilyContext.Provider value={value}>{children}</FamilyContext.Provider>;
}

export function useFamilyConnection() {
  const value = useContext(FamilyContext);
  if (!value) throw new Error('FamilyProvider is required for account controls.');
  return value;
}

export function useFamily() {
  const demo = useDemo();
  const connection = useContext(FamilyContext);
  if (connection?.mode === 'live') {
    if (!connection.loaded?.view) throw new Error('Family screens require a loaded child policy.');
    const latestLockReceipt = connection.loaded.family.commands?.find(record =>
      record.device_id === connection.loaded?.device?.id && record.status === 'executed'
      && (record.kind === 'lock' || record.kind === 'unlock'),
    );
    return { state: connection.loaded.view, actions: connection.actions, mode: 'live' as const, busy: connection.busy, connection,
      releaseLock: latestLockReceipt?.kind === 'lock' };
  }
  return { ...demo, mode: 'demo' as const, busy: false, connection, releaseLock: demo.state.device.locked };
}
