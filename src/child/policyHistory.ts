import type { AuditRecord } from '../live/types';
import type { PolicyAuditEntry, WebCategory } from '../state/types';
import { activityIdentity } from '../lib/activity';

export const categoryNames: Record<WebCategory, string> = {
  education: 'Giáo dục', entertainment: 'Giải trí', social: 'Mạng xã hội',
  games: 'Trò chơi', 'age-restricted': 'Không phù hợp lứa tuổi', unclassified: 'Chưa phân loại',
};
export const weekDays = ['Thứ Hai', 'Thứ Ba', 'Thứ Tư', 'Thứ Năm', 'Thứ Sáu', 'Thứ Bảy', 'Chủ nhật'];

export function allowedPeriods(slots: boolean[]) {
  const clock = (slot: number) => `${String(Math.floor(slot / 2)).padStart(2, '0')}:${slot % 2 ? '30' : '00'}`;
  const periods: string[] = [];
  let start = -1;
  for (let i = 0; i <= slots.length; i++) {
    if (slots[i] && start === -1) start = i;
    if (!slots[i] && start !== -1) { periods.push(`${clock(start)}–${clock(i)}`); start = -1; }
  }
  return periods.join(', ') || 'Chưa có giờ được phép';
}

export type HistoryEntry = AuditRecord | PolicyAuditEntry;
type Group = 'time' | 'web' | 'app' | 'policy';
type Change = { group: Group; text: string };
type Fields = Record<string, unknown>;
const isObject = (v: unknown): v is Fields => !!v && typeof v === 'object' && !Array.isArray(v);
const isDay = (v: unknown): v is boolean[] => Array.isArray(v) && v.length === 48 && v.every(slot => typeof slot === 'boolean');
const isLimit = (v: unknown): v is number => typeof v === 'number' && Number.isInteger(v) && v >= 1 && v <= 1440;
const isFlag = (v: unknown): v is boolean => typeof v === 'boolean';
const internalId = /[a-f\d]{8}-(?:[a-f\d]{4}-){3}[a-f\d]{12}|[a-f\d]{32,}|\bS-1-\d+-/i;
const isDomain = (v: unknown): v is string => typeof v === 'string' && v.length <= 253 && !internalId.test(v)
  && /^(?:[a-z\d](?:[a-z\d-]{0,61}[a-z\d])?\.)+(?:[a-z]{2,63}|xn--[a-z\d-]{2,59})$/i.test(v);

function humanName(value: unknown) {
  return typeof value === 'string' && /^[\p{L}\p{N}][\p{L}\p{M}\p{N} .()'’-]{0,79}$/u.test(value)
    && !internalId.test(value) && !/^\d+(?:\.\d+){3}$/.test(value) ? value : '';
}

function snapshot(value: unknown): Fields {
  // Some older audit exports encode the snapshot as a JSON string.
  if (typeof value === 'string' && value.trimStart().startsWith('{')) {
    try { value = JSON.parse(value); } catch { return {}; }
  }
  return isObject(value) ? value : {};
}

function quota(label: string, before: number, after: number) {
  return `đổi ${label} từ ${before} phút ${after < before ? 'xuống' : 'lên'} ${after} phút`;
}

function timeChanges(before: Fields, after: Fields): Change[] {
  const changes: Change[] = [];
  for (const [key, label] of [['weekdayMinutes', 'giới hạn ngày thường'], ['weekendMinutes', 'giới hạn cuối tuần']]) {
    const a = before[key], b = after[key];
    if (isLimit(a) && isLimit(b) && a !== b) changes.push({ group: 'time', text: quota(label, a, b) });
  }
  const a = before.weeklySlots, b = after.weeklySlots;
  if (Array.isArray(a) && Array.isArray(b)) weekDays.forEach((day, index) => {
    const oldDay = a[index], newDay = b[index];
    if (isDay(oldDay) && isDay(newDay) && oldDay.some((slot, i) => slot !== newDay[i])) {
      changes.push({ group: 'time', text: `đổi lịch ${day} từ ${allowedPeriods(oldDay)} sang ${allowedPeriods(newDay)}` });
    }
  });
  return changes;
}

function strings(value: unknown): Set<string> | undefined {
  return Array.isArray(value) && value.every(item => typeof item === 'string') ? new Set(value) : undefined;
}
function rows(value: unknown, key: string): Map<string, Fields> | undefined {
  if (!Array.isArray(value)) return;
  const result = new Map<string, Fields>();
  for (const row of value) {
    if (!isObject(row) || typeof row[key] !== 'string' || result.has(row[key])) return;
    result.set(row[key], row);
  }
  return result;
}

function webChanges(before: Fields, after: Fields): Change[] {
  const changes: Change[] = [];
  const add = (text: string) => changes.push({ group: 'web', text });
  for (const [key, label] of [['safeSearch', 'chế độ tìm kiếm an toàn'], ['enabled', 'bộ lọc website']]) {
    if (isFlag(before[key]) && isFlag(after[key]) && before[key] !== after[key]) add(`${after[key] ? 'bật' : 'tắt'} ${label}`);
  }
  if (isFlag(before.includeSubdomains) && isFlag(after.includeSubdomains) && before.includeSubdomains !== after.includeSubdomains) {
    add(after.includeSubdomains ? 'mở rộng quy tắc cho cả tên miền con' : 'đổi quy tắc để chỉ áp dụng cho đúng tên miền đã chọn');
  }
  for (const key of ['blockedCategories', 'approvedDomains', 'schoolDomains']) {
    const a = strings(before[key]), b = strings(after[key]);
    if (!a || !b) continue;
    for (const value of new Set([...a, ...b])) {
      const enabled = b.has(value);
      if (a.has(value) === enabled) continue;
      if (key === 'blockedCategories' && Object.hasOwn(categoryNames, value)) {
        if (value === 'unclassified') add(`${enabled ? 'bật' : 'tắt'} chặn website chưa phân loại`);
        else add(`${enabled ? 'chặn' : 'bỏ giới hạn cho'} nhóm website ${categoryNames[value as WebCategory].toLowerCase()}`);
      } else if (key === 'approvedDomains' && isDomain(value)) {
        add(enabled ? `cho phép ${value}` : `gỡ ${value} khỏi danh sách website được cho phép riêng`);
      } else if (key === 'schoolDomains' && isDomain(value)) {
        add(enabled ? `thêm ${value} vào danh sách trường học được miễn chặn` : `gỡ ${value} khỏi danh sách trường học được miễn chặn`);
      }
    }
  }
  const a = rows(before.rules, 'hostname'), b = rows(after.rules, 'hostname');
  if (a && b) for (const host of new Set([...a.keys(), ...b.keys()])) {
    if (!isDomain(host)) continue;
    const oldRule = a.get(host), newRule = b.get(host);
    if ((oldRule && !isFlag(oldRule.enabled)) || (newRule && !isFlag(newRule.enabled))) continue;
    if (newRule?.enabled && !oldRule?.enabled) add(`đặt quy tắc chặn ${host}`);
    if (oldRule?.enabled && !newRule?.enabled) add(`bỏ quy tắc chặn riêng cho ${host}`);
  }
  return changes;
}

function appWindow(row: Fields) {
  if (row.scheduleEnabled === false) return 'không giới hạn khung giờ';
  const clock = (v: unknown): v is string => typeof v === 'string' && /^(?:[01]\d|2[0-3]):[0-5]\d$/.test(v);
  const slot = row.schedule;
  if (row.scheduleEnabled === true && isObject(slot) && clock(slot.start) && clock(slot.end)) return `${slot.start}–${slot.end}`;
}

function appChanges(oldApps: unknown, newApps: unknown): Change[] {
  const before = rows(oldApps, 'id'), after = rows(newApps, 'id');
  if (!before || !after) return [];
  const changes: Change[] = [];
  const add = (text: string) => changes.push({ group: 'app', text });
  for (const id of new Set([...before.keys(), ...after.keys()])) {
    const a = before.get(id), b = after.get(id);
    const row = b ?? a;
    const name = humanName(row?.name) || humanName(row?.processName);
    const app = name ? `ứng dụng ${/\.exe$/i.test(name) ? activityIdentity(name).name : name}` : 'một ứng dụng';
    const previousCount = changes.length;
    if (!b) { add(`gỡ quy tắc của ${app}`); continue; }
    if (isFlag(b.allowed) && (!a || (isFlag(a.allowed) && a.allowed !== b.allowed))) {
      add(`${b.allowed ? 'cho phép' : 'chặn'} ${app}`);
    }
    if (!a) continue;
    if (isLimit(a.limitMinutes) && isLimit(b.limitMinutes) && a.limitMinutes !== b.limitMinutes) {
      add(quota(`giới hạn của ${app}`, a.limitMinutes, b.limitMinutes));
    }
    const oldWindow = appWindow(a), newWindow = appWindow(b);
    if (oldWindow && newWindow && oldWindow !== newWindow) add(`đổi lịch của ${app} từ ${oldWindow} sang ${newWindow}`);
    if (previousCount === changes.length && ['name', 'processName', 'sha256'].some(key => a[key] !== b[key])) {
      add(`cập nhật quy tắc của ${app}`);
    }
  }
  return changes;
}

function legacyWeek(text: string) {
  const parts = text.split(' · ');
  if (parts.length !== 7) return;
  return parts.map((part, i) => {
    const prefix = (i === 6 ? 'CN' : `T${i + 2}`) + ': ';
    if (!part.startsWith(prefix)) return;
    const values = part.slice(prefix.length);
    const slots = Array<boolean>(48).fill(false);
    if (values === 'Không có giờ cho phép') return slots;
    for (const clock of values.split(', ')) {
      if (!/^(?:[01]\d|2[0-3]):(?:00|30)$/.test(clock)) return;
      slots[Number(clock.slice(0, 2)) * 2 + (clock.endsWith('30') ? 1 : 0)] = true;
    }
    return slots;
  });
}

function legacyApps(text: string) {
  const result = [];
  for (const item of text ? text.split(' · ') : []) {
    const match = /^(.+): (Cho phép|Chặn), (\d{1,4}) phút(?:, (\d\d:\d\d)–(\d\d:\d\d))?$/.exec(item);
    if (!match || !humanName(match[1])) return;
    const [, name, permission, limit, start, end] = match;
    result.push({ id: name, name, allowed: permission === 'Cho phép', limitMinutes: Number(limit),
      scheduleEnabled: !!start, schedule: { start, end } });
  }
  return result;
}

function legacyChanges(entry: PolicyAuditEntry): Change[] {
  if (typeof entry.before !== 'string' || typeof entry.after !== 'string') return [];
  const labels: Record<string, string> = { 'Hạn mức ngày thường': 'giới hạn ngày thường', 'Hạn mức cuối tuần': 'giới hạn cuối tuần', 'Giới hạn hôm nay': 'giới hạn hôm nay' };
  const label = Object.hasOwn(labels, entry.summary) ? labels[entry.summary] : undefined;
  if (label) {
    const minutes = (v: string) => Number(/^(\d{1,4}) phút$/.exec(v)?.[1]);
    const a = minutes(entry.before), b = minutes(entry.after);
    if (isLimit(a) && isLimit(b) && a !== b) return [{ group: 'time', text: quota(label, a, b) }];
  }
  if (entry.summary === 'SafeSearch' || entry.summary === 'Bộ lọc website') {
    if (['Bật', 'Tắt'].includes(entry.after) && entry.after !== entry.before) {
      return [{ group: 'web', text: `${entry.after === 'Bật' ? 'bật' : 'tắt'} ${entry.summary === 'SafeSearch' ? 'chế độ tìm kiếm an toàn' : 'bộ lọc website'}` }];
    }
  }
  // Local v2 history used named, human-readable fields rather than complete policy snapshots.
  if (entry.summary === 'Danh sách chặn') {
    const parse = (s: string) => {
      if (s === 'Trống') return [];
      const rules = [];
      for (const item of s.split(', ')) {
        const match = /^(\S+) \((Bật|Tắt)\)$/.exec(item);
        if (!match || !isDomain(match[1])) return;
        rules.push({ hostname: match[1], enabled: match[2] === 'Bật' });
      }
      return rules;
    };
    return webChanges({ rules: parse(entry.before) }, { rules: parse(entry.after) });
  }
  if (entry.summary === 'Nhóm website bị chặn') {
    const parse = (s: string) => s === 'Không có' ? [] : s.split(', ').map(label =>
      Object.entries(categoryNames).find(([, name]) => name === label)?.[0]);
    return webChanges({ blockedCategories: parse(entry.before) }, { blockedCategories: parse(entry.after) });
  }
  if (entry.summary === 'Website đã duyệt' || entry.summary === 'Cổng trường học miễn chặn') {
    const key = entry.summary === 'Website đã duyệt' ? 'approvedDomains' : 'schoolDomains';
    const parse = (s: string) => ['Chưa có', 'Chưa cấu hình'].includes(s) ? [] : s.split(', ');
    return webChanges({ [key]: parse(entry.before) }, { [key]: parse(entry.after) });
  }
  if (entry.summary === 'Quy tắc ứng dụng') {
    const changes = appChanges(legacyApps(entry.before), legacyApps(entry.after));
    return changes.length ? changes : [{ group: 'app', text: 'cập nhật quy tắc sử dụng ứng dụng' }];
  }
  if (entry.summary === 'Lịch tuần') {
    const changes = timeChanges({ weeklySlots: legacyWeek(entry.before) }, { weeklySlots: legacyWeek(entry.after) });
    return changes.length ? changes : [{ group: 'time', text: 'cập nhật lịch sử dụng trong tuần' }];
  }
  return [];
}

export function describeHistory(entry: HistoryEntry) {
  const actor = humanName(entry.actor);
  const action = 'action' in entry ? entry.action : entry.summary;
  let changes: Change[] = [];
  if (action === 'policy_updated' || action === 'Cập nhật quy tắc') {
    const before = snapshot(entry.before), after = snapshot(entry.after);
    changes = [...timeChanges(snapshot(before.time), snapshot(after.time)), ...webChanges(snapshot(before.web), snapshot(after.web)),
      ...appChanges(before.apps, after.apps)];
  } else if ('summary' in entry) changes = legacyChanges(entry);
  const groups = new Set(changes.map(change => change.group));
  const group: Group = groups.size === 1 ? changes[0].group : 'policy';
  const otherEvents: Record<string, string> = {
    command_lock: 'Đã gửi lệnh khóa máy.', command_unlock: 'Đã gửi lệnh mở khóa máy.',
    command_grant_time: 'Đã gửi lệnh cộng thêm thời gian.', request_approved: 'Yêu cầu của con đã được đồng ý.',
    request_rejected: 'Yêu cầu của con chưa được đồng ý.', device_revoked: 'Thiết bị đã được ngắt ghép đôi.',
  };
  const fallback = Object.hasOwn(otherEvents, action) ? otherEvents[action] : 'Quy tắc sử dụng máy tính đã được cập nhật.';
  return { group, actor, lines: changes.length ? changes.map(change => `${actor ? actor + ' đã' : 'Đã'} ${change.text}.`) : [fallback] };
}
