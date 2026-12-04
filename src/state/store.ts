import { useSyncExternalStore } from 'react';
import { createSeedState } from './seed';
import { validateWebsiteImportBatch } from './websiteImport';
import type { AppRule, DemoActions, DemoNotification, DemoRequest, DemoState, ProfileInput, RequestInput, TimePolicy, WebPolicy } from './types';

export const DEMO_STORAGE_KEY = 'openguard-kids-demo-v2';
const MAX_MINUTES = 24 * 60;
const webCategories = ['education', 'entertainment', 'social', 'games', 'age-restricted', 'unclassified'];
const listeners = new Set<() => void>();
const record = (value: unknown): value is Record<string, unknown> => typeof value === 'object' && value !== null && !Array.isArray(value);
const text = (value: unknown): value is string => typeof value === 'string';
const minutes = (value: unknown): value is number => typeof value === 'number' && Number.isInteger(value) && value >= 0 && value <= MAX_MINUTES;
const date = (value: unknown): value is string => text(value) && Number.isFinite(Date.parse(value));
const clock = (value: unknown): value is string => text(value) && /^([01]\d|2[0-3]):[0-5]\d$/.test(value);
const schedule = (value: unknown): value is AppRule['schedule'] => record(value) && clock(value.start) && clock(value.end) && value.start < value.end;
const list = (value: unknown, check: (item: unknown) => boolean): boolean => Array.isArray(value) && value.every(check);

function isStoredState(value: unknown): value is DemoState {
  if (!record(value) || value.version !== 2 || !record(value.parent) || !record(value.child) || !record(value.device) || !record(value.webFilter) || !record(value.reports)) return false;
  const { parent, child, device, webFilter, reports } = value;
  return text(parent.name) && text(parent.email) && typeof parent.notificationsEnabled === 'boolean'
    && text(child.name) && typeof child.age === 'number' && Number.isInteger(child.age) && child.age >= 3 && child.age <= 18
    && text(device.name) && typeof device.online === 'boolean' && typeof device.locked === 'boolean' && typeof device.paused === 'boolean'
    && (device.breakUntil === null || date(device.breakUntil)) && minutes(device.usedMinutes) && minutes(device.dailyLimitMinutes) && device.dailyLimitMinutes >= 1
    && list(value.apps, app => record(app) && text(app.id) && text(app.name) && text(app.category) && minutes(app.usedMinutes) && typeof app.allowed === 'boolean' && minutes(app.limitMinutes) && typeof app.scheduleEnabled === 'boolean' && schedule(app.schedule))
    && typeof webFilter.enabled === 'boolean' && list(webFilter.rules, rule => record(rule) && text(rule.id) && text(rule.hostname) && typeof rule.enabled === 'boolean')
    && list(value.requests, request => record(request) && text(request.id) && ['time', 'app', 'website'].includes(String(request.kind)) && ['pending', 'approved', 'rejected'].includes(String(request.status)) && date(request.createdAt)
      && (request.decidedAt === undefined || date(request.decidedAt)) && (request.note === undefined || text(request.note))
      && (request.kind !== 'time' || request.minutes === 15 || request.minutes === 30)
      && (request.kind !== 'app' || text(request.appId)) && (request.kind !== 'website' || text(request.website)))
    && list(value.notifications, notification => record(notification) && text(notification.id) && text(notification.title) && text(notification.message) && date(notification.createdAt) && typeof notification.read === 'boolean')
    && list(value.activity, activity => record(activity) && text(activity.id) && text(activity.title) && text(activity.description) && date(activity.at) && (activity.appId === undefined || text(activity.appId)) && (activity.minutes === undefined || minutes(activity.minutes)))
    && ['today', 'week', 'month'].every(period => list(reports[period], point => record(point) && text(point.label) && typeof point.minutes === 'number' && Number.isFinite(point.minutes) && point.minutes >= 0));
}

function readStorage(): { state: DemoState | null; unavailable: boolean } {
  if (typeof window === 'undefined') return { state: null, unavailable: true };
  let stored: string | null;
  try { stored = window.localStorage.getItem(DEMO_STORAGE_KEY); }
  catch { return { state: null, unavailable: true }; }
  if (stored === null) return { state: null, unavailable: false };
  try {
    const parsed: unknown = JSON.parse(stored);
    return { state: isStoredState(parsed) ? restorePolicyFields(parsed) : null, unavailable: false };
  } catch { return { state: null, unavailable: false }; }
}

let state: DemoState = readStorage().state ?? createSeedState();
const serverState = createSeedState();

function publish(next: DemoState, persist: boolean) {
  if (persist && typeof window !== 'undefined') {
    try { window.localStorage.setItem(DEMO_STORAGE_KEY, JSON.stringify(next)); }
    catch { /* Keep the demo usable in memory when browser storage is unavailable. */ }
  }
  state = next;
  listeners.forEach(listener => listener());
}

/** Read the latest saved state for every action, including actions from stale tabs. */
function change(update: (latest: DemoState) => DemoState) {
  const stored = readStorage();
  const latest = stored.state ?? (stored.unavailable ? state : createSeedState());
  const next = update(latest);
  publish(recordPolicyChanges(latest, next), true);
}

function handleStorage(event: StorageEvent) {
  if (event.key !== DEMO_STORAGE_KEY && event.key !== null) return;
  const stored = readStorage();
  if (!stored.unavailable) publish(stored.state ?? createSeedState(), false);
}

function subscribe(listener: () => void) {
  if (listeners.size === 0 && typeof window !== 'undefined') {
    window.addEventListener('storage', handleStorage);
    const stored = readStorage();
    if (!stored.unavailable) state = stored.state ?? createSeedState();
  }
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
    if (listeners.size === 0 && typeof window !== 'undefined') window.removeEventListener('storage', handleStorage);
  };
}

function id(prefix: string) { return `${prefix}-${globalThis.crypto?.randomUUID?.() ?? `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 9)}`}`; }
function notify(latest: DemoState, title: string, message: string): DemoState {
  const notification: DemoNotification = { id: id('notification'), title, message, createdAt: new Date().toISOString(), read: false };
  return { ...latest, notifications: [notification, ...latest.notifications].slice(0, 100) };
}
function activity(latest: DemoState, title: string, description: string): DemoState {
  return { ...latest, activity: [{ id: id('activity'), title, description, at: new Date().toISOString() }, ...latest.activity].slice(0, 100) };
}
function checkedMinutes(value: number, minimum: number) {
  if (!minutes(value) || value < minimum) throw new Error(`Thời gian phải là số nguyên từ ${minimum} đến ${MAX_MINUTES} phút.`);
  return value;
}
function cleaned(value: string, label: string, min = 2, max = 60) {
  const result = value.trim().replace(/\s+/g, ' ');
  if (result.length < min || result.length > max) throw new Error(`${label} phải có từ ${min} đến ${max} ký tự.`);
  return result;
}

export function validTimePolicy(value: unknown): value is TimePolicy {
  return record(value) && minutes(value.weekdayMinutes) && value.weekdayMinutes >= 1
    && minutes(value.weekendMinutes) && value.weekendMinutes >= 1
    && Array.isArray(value.weeklySlots) && value.weeklySlots.length === 7
    && value.weeklySlots.every(day => Array.isArray(day) && day.length === 48 && day.every(slot => typeof slot === 'boolean'));
}
function validWebPolicy(value: unknown): value is WebPolicy {
  return record(value) && typeof value.safeSearch === 'boolean' && typeof value.includeSubdomains === 'boolean'
    && list(value.blockedCategories, category => text(category) && webCategories.includes(category))
    && list(value.schoolDomains, hostname => {
      try { return text(hostname) && normalizeHostname(hostname) === hostname; } catch { return false; }
    })
    && (value.classification === undefined || list(value.classification, entry => record(entry) && text(entry.hostname)
      && text(entry.category) && webCategories.includes(entry.category)))
    && (value.approvedDomains === undefined || list(value.approvedDomains, hostname => {
      try { return text(hostname) && normalizeHostname(hostname) === hostname; } catch { return false; }
    }));
}

/** Upgrade saved v2 demos without discarding their existing rules or requests. */
function restorePolicyFields(saved: DemoState): DemoState {
  const seed = createSeedState();
  const web = validWebPolicy(saved.policy?.web)
    ? { ...saved.policy.web, approvedDomains: saved.policy.web.approvedDomains ?? [] } : seed.policy.web;
  return {
    ...saved,
    webFilter: { ...saved.webFilter, rules: saved.webFilter.rules.filter(rule => !isExemptHostname(rule.hostname, web)) },
    policy: {
      revision: Number.isSafeInteger(saved.policy?.revision) && saved.policy.revision >= 1 ? saved.policy.revision : 1,
      time: validTimePolicy(saved.policy?.time) ? saved.policy.time : { ...seed.policy.time, weekdayMinutes: saved.device.dailyLimitMinutes },
      web,
    },
    audit: Array.isArray(saved.audit) ? saved.audit.filter(entry => record(entry) && text(entry.id) && date(entry.at) && text(entry.actor) && text(entry.summary) && text(entry.before) && text(entry.after) && Number.isSafeInteger(entry.revision)) : [],
    domainUsage: Array.isArray(saved.domainUsage) ? saved.domainUsage.filter(entry => record(entry) && text(entry.hostname) && minutes(entry.minutes) && Number.isSafeInteger(entry.blocked) && entry.blocked >= 0) : seed.domainUsage,
  };
}

function policySnapshot(value: DemoState): Record<string, string> {
  const categoryLabels: Record<string, string> = {
    education: 'Giáo dục', entertainment: 'Giải trí', social: 'Mạng xã hội', games: 'Trò chơi',
    'age-restricted': 'Không phù hợp lứa tuổi', unclassified: 'Chưa phân loại',
  };
  return {
    'Giới hạn hôm nay': `${value.device.dailyLimitMinutes} phút`,
    'Hạn mức ngày thường': `${value.policy.time.weekdayMinutes} phút`,
    'Hạn mức cuối tuần': `${value.policy.time.weekendMinutes} phút`,
    'Lịch tuần': value.policy.time.weeklySlots.map((day, index) => `${index === 6 ? 'CN' : `T${index + 2}`}: ${day.map((allowed, slot) => allowed ? `${String(Math.floor(slot / 2)).padStart(2, '0')}:${slot % 2 ? '30' : '00'}` : '').filter(Boolean).join(', ') || 'Không có giờ cho phép'}`).join(' · '),
    'Quy tắc ứng dụng': value.apps.map(app => `${app.name}: ${app.allowed ? 'Cho phép' : 'Chặn'}, ${app.limitMinutes} phút${app.scheduleEnabled ? `, ${app.schedule.start}–${app.schedule.end}` : ''}`).join(' · '),
    'Bộ lọc website': value.webFilter.enabled ? 'Bật' : 'Tắt',
    'Danh sách chặn': value.webFilter.rules.map(rule => `${rule.hostname} (${rule.enabled ? 'Bật' : 'Tắt'})`).join(', ') || 'Trống',
    'SafeSearch': value.policy.web.safeSearch ? 'Bật' : 'Tắt',
    'Phạm vi tên miền': value.policy.web.includeSubdomains ? 'Gồm tên miền con' : 'Chỉ tên miền chính xác',
    'Nhóm website bị chặn': value.policy.web.blockedCategories.map(category => categoryLabels[category]).join(', ') || 'Không có',
    'Cổng trường học miễn chặn': value.policy.web.schoolDomains.join(', ') || 'Chưa cấu hình',
    'Website đã duyệt': value.policy.web.approvedDomains.join(', ') || 'Chưa có',
    'Trạng thái khóa': value.device.locked ? 'Khóa' : 'Mở khóa',
    'Áp dụng giới hạn': value.device.paused ? 'Tạm dừng' : 'Tiếp tục',
    'Giờ nghỉ': value.device.breakUntil ? `Nghỉ đến ${value.device.breakUntil}` : 'Không có giờ nghỉ',
  };
}

function recordPolicyChanges(previous: DemoState, next: DemoState): DemoState {
  if (previous === next) return next;
  const before = policySnapshot(previous);
  const after = policySnapshot(next);
  const changed = Object.keys(before).filter(key => before[key] !== after[key]);
  if (!changed.length) return next;
  const revision = previous.policy.revision + 1;
  const entries = changed.map(summary => ({
    id: id('audit'), at: new Date().toISOString(), actor: previous.parent.name, summary,
    before: before[summary], after: after[summary], revision,
  }));
  return { ...next, policy: { ...next.policy, revision }, audit: [...entries, ...previous.audit] };
}

export function isExemptHostname(hostname: string, policy: WebPolicy): boolean {
  return ['tongdai111.vn', ...policy.schoolDomains].some(domain => hostname === domain || hostname.endsWith(`.${domain}`));
}

export function normalizeHostname(input: string): string {
  const value = input.trim();
  if (!value || /\s/.test(value)) throw new Error('Vui lòng nhập địa chỉ website hợp lệ, ví dụ example.com.');
  try {
    const url = new URL(/^[a-z][a-z\d+.-]*:\/\//i.test(value) ? value : `https://${value}`);
    const hostname = url.hostname.toLowerCase().replace(/^www\./, '').replace(/\.$/, '');
    const labels = hostname.split('.');
    if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password || url.port || hostname.length > 253 || labels.length < 2
      || labels.some(label => !/^[a-z\d](?:[a-z\d-]{0,61}[a-z\d])?$/.test(label)) || !/[a-z]/.test(labels.at(-1) ?? '')) throw new Error();
    return hostname;
  } catch { throw new Error('Vui lòng nhập địa chỉ website hợp lệ, ví dụ example.com.'); }
}

function requestDescription(request: DemoRequest, latest: DemoState) {
  if (request.kind === 'time') return `thêm ${request.minutes} phút`;
  if (request.kind === 'app') return `mở ${latest.apps.find(app => app.id === request.appId)?.name ?? 'ứng dụng'}`;
  return `truy cập ${request.website}`;
}

const actions: DemoActions = {
  updateApplication(appId, patch) {
    if (patch.limitMinutes !== undefined) checkedMinutes(patch.limitMinutes, 5);
    if (patch.schedule !== undefined && !schedule(patch.schedule)) throw new Error('Khung giờ phải hợp lệ và giờ kết thúc phải sau giờ bắt đầu.');
    change(latest => {
      const app = latest.apps.find(item => item.id === appId);
      if (!app) throw new Error('Không tìm thấy ứng dụng.');
      const next = { ...app, ...(patch.allowed !== undefined ? { allowed: patch.allowed } : {}), ...(patch.limitMinutes !== undefined ? { limitMinutes: patch.limitMinutes } : {}), ...(patch.scheduleEnabled !== undefined ? { scheduleEnabled: patch.scheduleEnabled } : {}), ...(patch.schedule ? { schedule: { ...patch.schedule } } : {}) };
      return notify({ ...latest, apps: latest.apps.map(item => item.id === appId ? next : item) }, 'Quy tắc ứng dụng đã cập nhật', `Ba mẹ đã cập nhật quyền sử dụng ${app.name} cho con.`);
    });
  },
  setDailyLimit(value) {
    checkedMinutes(value, 1);
    change(latest => latest.device.dailyLimitMinutes === value ? latest : notify({ ...latest, device: { ...latest.device, dailyLimitMinutes: value } }, 'Giới hạn thời gian đã thay đổi', `Hôm nay con được sử dụng máy tính tổng cộng ${value} phút.`));
  },
  setTimePolicy(value) {
    if (!validTimePolicy(value)) throw new Error('Hạn mức phải từ 1 đến 1440 phút và lịch tuần phải đủ 7 × 48 ô.');
    const today = new Date().getDay();
    change(latest => {
      const weekend = today === 0 || today === 6;
      const previousBase = weekend ? latest.policy.time.weekendMinutes : latest.policy.time.weekdayMinutes;
      const nextBase = weekend ? value.weekendMinutes : value.weekdayMinutes;
      const dailyLimitMinutes = previousBase === nextBase ? latest.device.dailyLimitMinutes
        : checkedMinutes(nextBase + Math.max(0, latest.device.dailyLimitMinutes - previousBase), 1);
      return {
        ...latest, device: { ...latest.device, dailyLimitMinutes },
        policy: { ...latest.policy, time: { ...value, weeklySlots: value.weeklySlots.map(day => [...day]) } },
      };
    });
  },
  setWebPolicy(value, revokedApprovals = []) {
    if (!validWebPolicy(value)) throw new Error('Cấu hình bộ lọc không hợp lệ.');
    if (!Array.isArray(revokedApprovals) || revokedApprovals.some(hostname => typeof hostname !== 'string')) throw new Error('Danh sách thu hồi không hợp lệ.');
    change(latest => {
      const web = {
        ...value, blockedCategories: [...new Set(value.blockedCategories)],
        schoolDomains: [...new Set([...latest.policy.web.schoolDomains, ...value.schoolDomains])],
        approvedDomains: [...new Set([...latest.policy.web.approvedDomains, ...value.approvedDomains])]
          .filter(hostname => !revokedApprovals.includes(hostname)),
      };
      return {
        ...latest, policy: { ...latest.policy, web },
        webFilter: { ...latest.webFilter, rules: latest.webFilter.rules.filter(rule => !isExemptHostname(rule.hostname, web)) },
      };
    });
  },
  grantTime(value) {
    if (value !== 15 && value !== 30) throw new Error('Chọn thêm 15 hoặc 30 phút.');
    change(latest => notify({ ...latest, device: { ...latest.device, dailyLimitMinutes: checkedMinutes(latest.device.dailyLimitMinutes + value, 1) } }, 'Con có thêm thời gian', `${latest.parent.name} đã cho con thêm ${value} phút hôm nay.`));
  },
  clearChildActivity() {
    change(latest => ({
      ...latest, activity: [], requests: [], notifications: [], domainUsage: [],
      reports: { today: [], week: [], month: [] },
      apps: latest.apps.map(app => ({ ...app, usedMinutes: 0 })),
      device: { ...latest.device, usedMinutes: 0 },
    }));
  },
  setWebFilterEnabled(enabled) {
    change(latest => ({ ...latest, webFilter: { ...latest.webFilter, enabled } }));
  },
  addWebsite(input) {
    const hostname = normalizeHostname(input);
    change(latest => {
      if (isExemptHostname(hostname, latest.policy.web)) throw new Error('Tên miền hỗ trợ an toàn và cổng trường học luôn được miễn chặn.');
      if (latest.webFilter.rules.some(rule => rule.hostname === hostname)) throw new Error('Website này đã có trong danh sách chặn.');
      return {
        ...latest, policy: { ...latest.policy, web: { ...latest.policy.web, approvedDomains: latest.policy.web.approvedDomains.filter(domain => domain !== hostname) } },
        webFilter: { ...latest.webFilter, rules: [{ id: id('website'), hostname, enabled: true }, ...latest.webFilter.rules] },
      };
    });
  },
  importWebsites(hostnames, target) {
    let revision = target.revision;
    change(latest => {
      if (latest.policy.revision !== target.revision) throw new Error('Quy tắc đã thay đổi. Hãy xem trước lại danh sách trước khi xác nhận.');
      validateWebsiteImportBatch(hostnames, latest.webFilter.rules, latest.policy.web);
      revision = latest.policy.revision + 1;
      return { ...latest, webFilter: { ...latest.webFilter, rules: [
        ...hostnames.map(hostname => ({ id: id('website'), hostname, enabled: true })),
        ...latest.webFilter.rules,
      ] } };
    });
    return { added: hostnames.length, revision, refreshed: true };
  },
  updateWebsite(ruleId, enabled) {
    change(latest => ({ ...latest, webFilter: { ...latest.webFilter, rules: latest.webFilter.rules.map(rule => rule.id === ruleId ? { ...rule, enabled } : rule) } }));
  },
  removeWebsite(ruleId) {
    change(latest => ({ ...latest, webFilter: { ...latest.webFilter, rules: latest.webFilter.rules.filter(rule => rule.id !== ruleId) } }));
  },
  submitRequest(input: RequestInput) {
    const requestId = id('request');
    const note = input.note?.trim();
    if (note && note.length > 160) throw new Error('Lời nhắn không được dài quá 160 ký tự.');
    if (!['time', 'app', 'website'].includes(input.kind)) throw new Error('Loại yêu cầu không hợp lệ.');
    if (input.kind === 'time' && input.minutes !== 15 && input.minutes !== 30) throw new Error('Con có thể xin thêm 15 hoặc 30 phút.');
    const website = input.kind === 'website' ? normalizeHostname(input.website ?? '') : undefined;
    change(latest => {
      if (input.kind === 'app' && !latest.apps.some(app => app.id === input.appId)) throw new Error('Vui lòng chọn một ứng dụng trong danh sách.');
      const request: DemoRequest = { id: requestId, kind: input.kind, status: 'pending', createdAt: new Date().toISOString(), ...(note ? { note } : {}), ...(input.kind === 'time' ? { minutes: input.minutes } : {}), ...(input.kind === 'app' ? { appId: input.appId } : {}), ...(website ? { website } : {}) };
      return activity({ ...latest, requests: [request, ...latest.requests] }, `${latest.child.name} đã gửi yêu cầu`, `Xin ${requestDescription(request, latest)}. Đang chờ phụ huynh duyệt.`);
    });
    return requestId;
  },
  decideRequest(requestId, decision) {
    if (decision !== 'approved' && decision !== 'rejected') throw new Error('Kết quả duyệt không hợp lệ.');
    change(latest => {
      const request = latest.requests.find(item => item.id === requestId);
      if (!request) throw new Error('Không tìm thấy yêu cầu.');
      if (request.status !== 'pending') return latest;
      let next: DemoState = { ...latest, requests: latest.requests.map(item => item.id === requestId ? { ...item, status: decision, decidedAt: new Date().toISOString() } : item) };
      if (decision === 'approved') {
        if (request.kind === 'time') next = { ...next, device: { ...next.device, dailyLimitMinutes: checkedMinutes(next.device.dailyLimitMinutes + (request.minutes ?? 0), 15) } };
        if (request.kind === 'app') next = { ...next, apps: next.apps.map(app => app.id === request.appId ? { ...app, allowed: true } : app) };
        if (request.kind === 'website' && request.website) next = {
          ...next,
          policy: { ...next.policy, web: { ...next.policy.web, approvedDomains: [...new Set([...next.policy.web.approvedDomains, request.website])] } },
          webFilter: { ...next.webFilter, rules: next.webFilter.rules.filter(rule => rule.hostname !== request.website) },
        };
      }
      const description = requestDescription(request, latest);
      next = notify(next, decision === 'approved' ? 'Yêu cầu của con đã được đồng ý' : 'Kết quả yêu cầu của con', decision === 'approved' ? `Ba mẹ đã đồng ý cho con ${description}.` : `Yêu cầu ${description} chưa được đồng ý. Con có thể trao đổi thêm với ba mẹ nhé.`);
      return activity(next, decision === 'approved' ? 'Đã duyệt yêu cầu' : 'Đã từ chối yêu cầu', `Yêu cầu ${description} của ${latest.child.name}.`);
    });
  },
  setLocked(locked) {
    change(latest => latest.device.locked === locked ? latest : notify(activity({ ...latest, device: { ...latest.device, locked } }, locked ? 'Đã khóa thiết bị' : 'Đã mở khóa thiết bị', `${latest.device.name} đang ${locked ? 'khóa' : 'mở khóa'} trong bản demo.`), locked ? 'Máy tính đang được khóa' : 'Máy tính đã được mở khóa', locked ? 'Ba mẹ đã tạm khóa máy tính. Con hãy nghỉ ngơi một chút nhé.' : 'Ba mẹ đã mở khóa. Con có thể tiếp tục sử dụng máy tính.'));
  },
  setPaused(paused) {
    change(latest => latest.device.paused === paused ? latest : notify({ ...latest, device: { ...latest.device, paused } }, paused ? 'Giới hạn đang tạm dừng' : 'Giới hạn đã được tiếp tục', paused ? 'Ba mẹ đang tạm dừng giới hạn sử dụng máy tính của con.' : 'Giới hạn thời gian sử dụng máy tính đã được áp dụng trở lại.'));
  },
  startBreak() {
    change(latest => notify({ ...latest, device: { ...latest.device, breakUntil: new Date(Date.now() + 15 * 60_000).toISOString() } }, 'Nghỉ ngơi 15 phút nhé', 'Đã bắt đầu thời gian nghỉ. Con có thể vận động nhẹ hoặc uống một cốc nước.'));
  },
  endBreak() {
    change(latest => latest.device.breakUntil === null ? latest : notify({ ...latest, device: { ...latest.device, breakUntil: null } }, 'Đã kết thúc giờ nghỉ', 'Con có thể quay lại sử dụng máy tính.'));
  },
  saveProfile(input: ProfileInput) {
    const parentName = cleaned(input.parentName, 'Tên phụ huynh');
    const childName = cleaned(input.childName, 'Tên của trẻ');
    const deviceName = cleaned(input.deviceName, 'Tên thiết bị', 2, 40);
    const email = input.email.trim().toLowerCase();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email) || email.length > 120) throw new Error('Vui lòng nhập email hợp lệ.');
    if (!Number.isInteger(input.age) || input.age < 3 || input.age > 18) throw new Error('Độ tuổi phải từ 3 đến 18.');
    change(latest => ({ ...latest, parent: { name: parentName, email, notificationsEnabled: input.notificationsEnabled }, child: { name: childName, age: input.age }, device: { ...latest.device, name: deviceName } }));
  },
  markNotificationsRead() {
    change(latest => ({ ...latest, notifications: latest.notifications.map(notification => ({ ...notification, read: true })) }));
  },
  resetDemo() { publish(createSeedState(), true); },
};

// Small public store surface also makes functional state tests independent of UI.
export const demoStore = { getSnapshot: () => state, subscribe, actions };

export function useDemo(): { state: DemoState; actions: DemoActions } {
  return { state: useSyncExternalStore(subscribe, demoStore.getSnapshot, () => serverState), actions };
}
