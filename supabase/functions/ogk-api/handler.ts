import { createClient, type SupabaseClient, type User } from 'npm:@supabase/supabase-js@2';
import { getDomain } from 'npm:tldts@7';
import websiteClassification from '../_shared/website-classification.json' with { type: 'json' };
import { requestSources } from './request-source.ts';

type JsonObject = Record<string, unknown>;
type Row = Record<string, any>;
const cookieName = 'ogk_session';
const sessionSeconds = 12 * 60 * 60;
const eventFields = ['ts', 'device_id', 'child_id', 'type', 'subject', 'duration_sec', 'policy_id'];
const eventTypes = ['app_start', 'app_stop', 'domain_query', 'blocked_app', 'blocked_domain', 'quota_warning', 'locked', 'unlock_request', 'override_granted'];
const categories = ['education', 'entertainment', 'social', 'games', 'age-restricted', 'unclassified'];
const encoder = new TextEncoder();
const decoder = new TextDecoder();

class ApiError extends Error {
  constructor(public status: number, public code: string, message: string, public retryAfterSeconds?: number) { super(message); }
}

function requiredEnv(name: string) {
  const value = Deno.env.get(name);
  if (!value) throw new ApiError(503, 'configuration_required', `Chưa cấu hình ${name}.`);
  return value;
}

function adminClient() {
  return createClient(requiredEnv('SUPABASE_URL'), requiredEnv('SUPABASE_SERVICE_ROLE_KEY'), { auth: { persistSession: false, autoRefreshToken: false } });
}

function authClient() {
  return createClient(requiredEnv('SUPABASE_URL'), requiredEnv('SUPABASE_ANON_KEY'), { auth: { persistSession: false, autoRefreshToken: false } });
}

function bytes64(value: string) { return Uint8Array.from(atob(value), char => char.charCodeAt(0)); }
function base64(value: Uint8Array) { return btoa(String.fromCharCode(...value)); }
function randomSecret() { return base64(crypto.getRandomValues(new Uint8Array(32))).replaceAll('+', '-').replaceAll('/', '_').replace(/=+$/, ''); }
function tokenClaims(token: string): Row {
  try { return JSON.parse(atob(token.split('.')[1].replaceAll('-', '+').replaceAll('_', '/'))); }
  catch { throw new ApiError(401, 'invalid_token', 'Token không hợp lệ.'); }
}
async function digest(value: string) {
  return [...new Uint8Array(await crypto.subtle.digest('SHA-256', encoder.encode(value)))].map(byte => byte.toString(16).padStart(2, '0')).join('');
}
async function encryptionKey() {
  const bytes = bytes64(requiredEnv('OGK_SESSION_ENCRYPTION_KEY'));
  if (bytes.length !== 32) throw new ApiError(503, 'configuration_required', 'Khóa AES-GCM cần đủ 32 byte.');
  return crypto.subtle.importKey('raw', bytes, 'AES-GCM', false, ['encrypt', 'decrypt']);
}
export async function encrypt(value: unknown) {
  const nonce = crypto.getRandomValues(new Uint8Array(12));
  const ciphertext = await crypto.subtle.encrypt({ name: 'AES-GCM', iv: nonce }, await encryptionKey(), encoder.encode(JSON.stringify(value)));
  return `v1.${base64(nonce)}.${base64(new Uint8Array(ciphertext))}`;
}
export async function decrypt<T = any>(value: string): Promise<T> {
  const [version, nonce, ciphertext] = value.split('.');
  if (version !== 'v1' || !nonce || !ciphertext) throw new ApiError(500, 'invalid_ciphertext', 'Dữ liệu mã hóa không hợp lệ.');
  const plaintext = await crypto.subtle.decrypt({ name: 'AES-GCM', iv: bytes64(nonce) }, await encryptionKey(), bytes64(ciphertext));
  return JSON.parse(decoder.decode(plaintext));
}

function object(value: unknown): JsonObject {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new ApiError(400, 'invalid_input', 'Dữ liệu phải là một object.');
  return value as JsonObject;
}
function string(value: unknown, name: string, min = 1, max = 160) {
  if (typeof value !== 'string' || value.trim().length < min || value.trim().length > max) throw new ApiError(400, 'invalid_input', `${name} cần từ ${min} đến ${max} ký tự.`);
  return value.trim();
}
function integer(value: unknown, name: string, min: number, max: number) {
  if (!Number.isInteger(value) || Number(value) < min || Number(value) > max) throw new ApiError(400, 'invalid_input', `${name} phải từ ${min} đến ${max}.`);
  return value as number;
}
function uuid(value: unknown, name = 'ID') {
  const result = string(value, name, 36, 36);
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(result)) throw new ApiError(400, 'invalid_input', `${name} không hợp lệ.`);
  return result;
}
function hostname(value: unknown) {
  const result = string(value, 'Tên miền', 3, 253).toLowerCase().replace(/\.$/, '');
  if (result.includes('://') || /[\s/:?#@]/.test(result) || !result.split('.').every(part => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(part)) || !result.includes('.')) throw new ApiError(400, 'invalid_domain', 'Chỉ nhập tên miền, không kèm URL hoặc đường dẫn.');
  return result;
}
function clock(value: unknown) { return typeof value === 'string' && /^([01]\d|2[0-3]):[0-5]\d$/.test(value); }
function booleans(value: unknown, name: string) {
  if (typeof value !== 'boolean') throw new ApiError(400, 'invalid_input', `${name} cần giá trị boolean.`);
  return value;
}
function list(value: unknown, name: string, maximum = 1000): unknown[] {
  if (!Array.isArray(value) || value.length > maximum) throw new ApiError(400, 'invalid_input', `${name} không hợp lệ.`);
  return value;
}

export function validatePolicy(input: unknown) {
  const source = object(input);
  const time = object(source.time);
  const web = object(source.web);
  const slots = list(time.weeklySlots, 'Lịch tuần', 7);
  if (slots.length !== 7 || slots.some(day => !Array.isArray(day) || day.length !== 48 || day.some(slot => typeof slot !== 'boolean'))) throw new ApiError(400, 'invalid_policy', 'Lịch tuần cần đủ 7 × 48 ô boolean.');
  const timezone = typeof source.timezone === 'string' ? source.timezone : 'Asia/Bangkok';
  try { new Intl.DateTimeFormat('vi-VN', { timeZone: timezone }).format(); } catch { throw new ApiError(400, 'invalid_policy', 'Múi giờ không hợp lệ.'); }
  const blocked = list(web.blockedCategories, 'Nhóm website', 6).map(value => string(value, 'Nhóm website'));
  if (blocked.some(value => !categories.includes(value))) throw new ApiError(400, 'invalid_policy', 'Nhóm website không hợp lệ.');
  const rules = list(web.rules ?? [], 'Quy tắc tên miền', 2000).map(value => {
    const rule = object(value);
    return { hostname: hostname(rule.hostname), enabled: booleans(rule.enabled, 'Trạng thái quy tắc') };
  });
  const schools = list(web.schoolDomains, 'Trường học', 100).map(hostname);
  const approved = list(web.approvedDomains ?? [], 'Ngoại lệ', 2000).map(hostname);
  const exempt = (domain: string) => ['tongdai111.vn', ...schools].some(school => domain === school || domain.endsWith(`.${school}`));
  if (rules.some(rule => rule.enabled && exempt(rule.hostname))) throw new ApiError(400, 'protected_domain', 'Tên miền được bảo vệ không thể bị chặn.');
  const applications = list(source.apps ?? [], 'Ứng dụng', 500).map(value => {
    const app = object(value);
    const schedule = object(app.schedule ?? { start: '08:00', end: '20:00' });
    if (!clock(schedule.start) || !clock(schedule.end) || String(schedule.start) >= String(schedule.end)) throw new ApiError(400, 'invalid_policy', 'Khung giờ ứng dụng không hợp lệ.');
    if (app.sha256 !== undefined && (typeof app.sha256 !== 'string' || !/^[a-f0-9]{64}$/i.test(app.sha256))) throw new ApiError(400, 'invalid_policy', 'SHA-256 phải đủ 64 ký tự hex.');
    if (app.processName !== undefined && (typeof app.processName !== 'string' || !/^[^\\/:*?"<>|\x00-\x1f]{1,116}\.exe$/i.test(app.processName))) throw new ApiError(400, 'invalid_policy', 'Tiến trình cần là tên tệp .exe, không kèm đường dẫn.');
    if (app.allowed === false && (!app.processName || !app.sha256)) throw new ApiError(400, 'invalid_policy', 'Quy tắc chặn ứng dụng cần tên tiến trình và SHA-256 của tệp thực thi.');
    return {
      id: string(app.id, 'ID ứng dụng', 1, 80), name: string(app.name, 'Tên ứng dụng', 1, 120),
      ...(app.processName ? { processName: string(app.processName, 'Tiến trình', 1, 120) } : {}),
      ...(app.sha256 ? { sha256: String(app.sha256).toLowerCase() } : {}),
      allowed: booleans(app.allowed, 'Quyền ứng dụng'), limitMinutes: integer(app.limitMinutes, 'Giới hạn ứng dụng', 1, 1440),
      scheduleEnabled: booleans(app.scheduleEnabled, 'Khung giờ'), schedule,
    };
  });
  if (new Set(applications.map(app => app.id)).size !== applications.length) throw new ApiError(400, 'invalid_policy', 'ID ứng dụng bị trùng.');
  const customClassification = list(web.classification ?? [], 'Bảng phân loại', 5000);
  const classificationEntries = [...websiteClassification.entries, ...customClassification].map(value => {
    const entry = object(value);
    const category = string(entry.category, 'Nhóm');
    if (!categories.includes(category)) throw new ApiError(400, 'invalid_policy', 'Nhóm phân loại không hợp lệ.');
    return { hostname: hostname(entry.hostname), category };
  });
  const classification = [...new Map(classificationEntries.map(entry => [entry.hostname, entry])).values()];
  list(classification, 'Bảng phân loại', 5000);
  return {
    timezone, warningsMinutes: [10, 5, 1], graceSeconds: 60, offlineMaxDays: 7, expiryMode: 'fail-open',
    time: { weekdayMinutes: integer(time.weekdayMinutes, 'Ngày thường', 1, 1440), weekendMinutes: integer(time.weekendMinutes, 'Cuối tuần', 1, 1440), weeklySlots: slots },
    web: { enabled: booleans(web.enabled ?? true, 'Bộ lọc'), safeSearch: booleans(web.safeSearch, 'SafeSearch'), includeSubdomains: booleans(web.includeSubdomains, 'Tên miền con'), blockedCategories: [...new Set(blocked)], schoolDomains: [...new Set(schools)], approvedDomains: [...new Set(approved)], rules, classification },
    apps: applications,
  };
}

function defaultPolicy() {
  return validatePolicy({ time: { weekdayMinutes: 120, weekendMinutes: 180, weeklySlots: Array.from({ length: 7 }, () => Array.from({ length: 48 }, (_, slot) => slot >= 16 && slot < 40)) }, web: { enabled: true, safeSearch: true, includeSubdomains: true, blockedCategories: ['social', 'games', 'age-restricted', 'unclassified'], schoolDomains: [], approvedDomains: [], rules: [] }, apps: [] });
}

export function validateEvents(input: unknown) {
  return list(input, 'Sự kiện', 200).map(value => {
    const event = object(value);
    if (Object.keys(event).length !== 7 || Object.keys(event).some(key => !eventFields.includes(key))) throw new ApiError(400, 'invalid_event_fields', 'Sự kiện chỉ có bảy trường được phép.');
    if (!eventTypes.includes(String(event.type))) throw new ApiError(400, 'invalid_event_type', 'Loại sự kiện không hợp lệ.');
    const subject = string(event.subject, 'Subject', 1, 253);
    const domain = event.type === 'domain_query' || event.type === 'blocked_domain';
    if (domain && (hostname(subject) !== subject || getDomain(subject, { allowPrivateDomains: true }) !== subject)) throw new ApiError(400, 'invalid_event_subject', 'Chỉ ghi tên miền đăng ký, không ghi URL hoặc tên miền con.');
    if (!domain && /[\x00-\x1f\\/]|:\/\//.test(subject)) throw new ApiError(400, 'invalid_event_subject', 'Subject chỉ chứa tên ứng dụng hoặc loại thao tác, không kèm đường dẫn.');
    const timestamp = string(event.ts, 'Dấu thời gian', 10, 50);
    if (!Number.isFinite(Date.parse(timestamp))) throw new ApiError(400, 'invalid_event_time', 'Dấu thời gian không hợp lệ.');
    return { ts: timestamp, device_id: uuid(event.device_id), child_id: uuid(event.child_id), type: event.type, subject, duration_sec: integer(event.duration_sec, 'Thời lượng', 0, 86400), policy_id: event.policy_id === null ? null : uuid(event.policy_id) };
  });
}

export async function signedPolicy(child: string, version: number, document: unknown, actorName: string) {
  const issued = new Date();
  const payload = JSON.stringify({ policy_id: crypto.randomUUID(), child_id: child, version, actor_name: actorName, issued_at: issued.toISOString(), expires_at: new Date(issued.getTime() + 7 * 86400_000).toISOString(), document });
  const key = await crypto.subtle.importKey('pkcs8', bytes64(requiredEnv('OGK_POLICY_PRIVATE_KEY')), 'Ed25519', false, ['sign']);
  const signature = await crypto.subtle.sign('Ed25519', key, encoder.encode(payload));
  return { payload, signature: base64(new Uint8Array(signature)), key_id: 'ogk-policy-1', public_key: requiredEnv('OGK_POLICY_PUBLIC_KEY') };
}

function dbResult<T>(result: { data: T; error: any }): T {
  if (!result.error) return result.data;
  const message = String(result.error.message ?? '');
  const mappings: [string, number][] = [['not_found', 404], ['version_conflict', 409], ['idempotency_conflict', 409], ['invalid_enrollment', 400], ['enrollment_in_progress', 503], ['protected_school_exemption', 400], ['child_unavailable', 410], ['purge_required', 410]];
  const match = mappings.find(([name]) => message.includes(name));
  if (match) throw new ApiError(match[1], match[0], match[0]);
  if (message.includes('invalid_') || result.error.code?.startsWith('22') || result.error.code === '23514') throw new ApiError(400, 'invalid_input', 'Dữ liệu không hợp lệ.');
  throw new ApiError(500, 'database_error', 'Chưa thực hiện được thao tác dữ liệu.');
}

function dbRow(result: { data: Row | null; error: any }): Row {
  const row = dbResult(result);
  if (!row) throw new ApiError(500, 'database_error', 'Thiếu dữ liệu sau thao tác.');
  return row;
}

function cookie(secret: string, seconds = sessionSeconds) {
  return `${cookieName}=${secret}; Path=/; HttpOnly; Secure; SameSite=Lax; Max-Age=${seconds}`;
}
function cookieValue(request: Request) {
  return request.headers.get('cookie')?.split(';').map(value => value.trim()).find(value => value.startsWith(`${cookieName}=`))?.slice(cookieName.length + 1);
}
function sourceIp(request: Request) {
  return requestSources(request, requiredEnv('SUPABASE_URL')).peer;
}
function enforceOrigin(request: Request) {
  const origin = request.headers.get('origin');
  const allowed = requiredEnv('OGK_ALLOWED_ORIGIN').split(',').map(value => value.trim());
  if (!origin || !allowed.includes(origin)) throw new ApiError(403, 'invalid_origin', 'Nguồn gửi yêu cầu không được phép.');
}
function timingSafeEqual(first: string, second: string) {
  if (first.length !== second.length || first.length > 200) return false;
  let diff = 0;
  for (let index = 0; index < first.length; index += 1) diff |= first.charCodeAt(index) ^ second.charCodeAt(index);
  return diff === 0;
}
async function body(request: Request) {
  const reader = request.body?.getReader();
  const chunks: Uint8Array[] = [];
  let length = 0;
  if (reader) {
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) break;
      length += chunk.value.byteLength;
      if (length > 512_000) {
        await reader.cancel();
        throw new ApiError(413, 'payload_too_large', 'Dữ liệu quá lớn.');
      }
      chunks.push(chunk.value);
    }
  }
  const bytes = new Uint8Array(length);
  let offset = 0;
  for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
  const text = decoder.decode(bytes);
  try { return object(JSON.parse(text || '{}')); } catch (cause) { if (cause instanceof ApiError) throw cause; throw new ApiError(400, 'invalid_json', 'JSON không hợp lệ.'); }
}
async function throttle(db: SupabaseClient, request: Request, bucket: string, limit = 30) {
  const sources = requestSources(request, requiredEnv('SUPABASE_URL'));
  const material = requiredEnv('OGK_SESSION_ENCRYPTION_KEY');
  const key = await digest(`${material}:${sources.peer}`);
  if (!dbResult(await db.rpc('ogk_rate_limit', { p_bucket: bucket, p_key: key, p_limit: limit, p_seconds: 300 }))) throw new ApiError(429, 'rate_limited', 'Vui lòng thử lại sau ít phút.');
  if (bucket === 'parent_auth' && sources.client) {
    const clientKey = await digest(`${material}:client:${sources.client}`);
    if (!dbResult(await db.rpc('ogk_rate_limit', { p_bucket: 'parent_auth_client', p_key: clientKey, p_limit: limit, p_seconds: 300 }))) throw new ApiError(429, 'rate_limited', 'Vui lòng thử lại sau ít phút.');
  }
}

function loginStateError(state: Row) {
  if (state.status === 'locked') throw new ApiError(429, 'login_locked', 'Chưa thể đăng nhập. Vui lòng chờ rồi thử lại.', Math.max(1, Number(state.retry_after_seconds) || 900));
  throw new ApiError(429, 'login_busy', 'Chưa thể đăng nhập. Vui lòng chờ rồi thử lại.', 1);
}

async function parentPasswordLogin(db: SupabaseClient, email: string, password: string) {
  // HMAC prevents offline email enumeration from a leaked lockout-state table.
  // Existing encryption material supplies the key; no new production secret.
  const key = await crypto.subtle.importKey('raw', bytes64(requiredEnv('OGK_SESSION_ENCRYPTION_KEY')), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  const accountKey = [...new Uint8Array(await crypto.subtle.sign('HMAC', key, encoder.encode(`ogk-login:${email}`)))].map(byte => byte.toString(16).padStart(2, '0')).join('');
  const gate = dbRow(await db.rpc('ogk_login_begin', { p_key: accountKey }));
  if (gate.status !== 'allowed') loginStateError(gate);
  let completed = false;
  let providerToken: string | undefined;
  try {
    const auth = createClient(requiredEnv('SUPABASE_URL'), requiredEnv('SUPABASE_ANON_KEY'), {
      auth: { persistSession: false, autoRefreshToken: false },
      global: { fetch: (input, init) => fetch(input, { ...init, signal: AbortSignal.timeout(15_000) }) },
    });
    const signed = await auth.auth.signInWithPassword({ email, password });
    providerToken = signed.data.session?.access_token;
    if (signed.error && (!signed.error.status || signed.error.status === 429 || signed.error.status >= 500)) {
      throw new ApiError(503, 'authentication_unavailable', 'Chưa thể đăng nhập. Vui lòng thử lại sau.');
    }
    const profile = signed.data.user && signed.data.session
      ? dbResult(await db.from('profiles').select('id').eq('id', signed.data.user.id).maybeSingle()) : null;
    const success = !signed.error && Boolean(signed.data.session && signed.data.user && profile);
    const finished = dbRow(await db.rpc('ogk_login_finish', { p_key: accountKey, p_lease: gate.lease, p_outcome: success ? 'success' : 'failure' }));
    completed = true;
    if (!finished.accepted) loginStateError(finished);
    if (!success || !signed.data.session || !signed.data.user) {
      if (finished.status === 'locked') loginStateError(finished);
      throw new ApiError(401, 'login_failed', 'Đăng nhập chưa thành công. Kiểm tra thông tin hoặc thử lại sau.');
    }
    // Only a current, successfully completed lease may mint the app cookie.
    const session = await userSession(db, signed.data.user, signed.data.session);
    providerToken = undefined;
    return session;
  } finally {
    if (!completed) await db.rpc('ogk_login_finish', { p_key: accountKey, p_lease: gate.lease, p_outcome: 'cancel' });
    if (providerToken) await db.auth.admin.signOut(providerToken, 'local');
  }
}

async function browserIdentity(request: Request, db: SupabaseClient) {
  const secret = cookieValue(request);
  if (!secret) throw new ApiError(401, 'authentication_required', 'Vui lòng đăng nhập.');
  const tokenHash = await digest(secret);
  let session: Row | null = dbResult(await db.from('browser_sessions').select('*').eq('token_hash', tokenHash).maybeSingle());
  if (!session || Date.parse(session.expires_at) <= Date.now()) throw new ApiError(401, 'session_expired', 'Phiên đã hết hạn.');
  let credentials = await decrypt(session.secret_cipher);
  const expiry = () => {
    try { return JSON.parse(atob(credentials.access_token.split('.')[1].replaceAll('-', '+').replaceAll('_', '/'))).exp * 1000; } catch { return 0; }
  };
  if (expiry() < Date.now() + 60_000) {
    const lease = crypto.randomUUID();
    const claimed = dbResult(await db.rpc('ogk_claim_session_refresh', { p_hash: tokenHash, p_lease: lease }));
    if (!claimed) throw new ApiError(503, 'session_refreshing', 'Phiên đang cập nhật. Vui lòng thử lại.');
    try {
      session = dbRow(await db.from('browser_sessions').select('*').eq('token_hash', tokenHash).single());
      credentials = await decrypt(session.secret_cipher);
      if (expiry() < Date.now() + 60_000) {
        const refreshed = await authClient().auth.refreshSession({ refresh_token: credentials.refresh_token });
        if (refreshed.error || !refreshed.data.session) throw new ApiError(401, 'session_expired', 'Vui lòng đăng nhập lại.');
        credentials = { ...credentials, access_token: refreshed.data.session.access_token, refresh_token: refreshed.data.session.refresh_token };
        dbResult(await db.from('browser_sessions').update({ secret_cipher: await encrypt(credentials) }).eq('token_hash', tokenHash).eq('refresh_lease', lease));
      }
    } finally {
      await db.from('browser_sessions').update({ refresh_lease: null, refresh_until: null }).eq('token_hash', tokenHash).eq('refresh_lease', lease);
    }
  }
  const result = await db.auth.getUser(credentials.access_token);
  if (result.error || !result.data.user || result.data.user.id !== session.user_id) throw new ApiError(401, 'session_expired', 'Phiên không hợp lệ.');
  if (!dbResult(await db.rpc('ogk_active_auth_session', { p_user: session.user_id, p_session: tokenClaims(credentials.access_token).session_id, p_parent: true }))) throw new ApiError(401, 'session_expired', 'Phiên đã được thu hồi.');
  const profile: Row | null = dbResult(await db.from('profiles').select('*').eq('id', session.user_id).maybeSingle());
  if (!profile) throw new ApiError(403, 'parent_required', 'Tài khoản không có quyền phụ huynh.');
  if (!['GET', 'HEAD'].includes(request.method)) {
    enforceOrigin(request);
    if (!timingSafeEqual(request.headers.get('x-csrf-token') ?? '', credentials.csrf_token)) throw new ApiError(403, 'invalid_csrf', 'Mã xác nhận phiên không hợp lệ.');
  }
  return { user: result.data.user, profile, credentials, tokenHash };
}

async function deviceIdentity(request: Request, db: SupabaseClient, allowPurging = false) {
  const token = request.headers.get('authorization')?.match(/^Bearer (.+)$/i)?.[1];
  if (!token) throw new ApiError(401, 'device_auth_required', 'Cần token thiết bị.');
  const result = await db.auth.getUser(token);
  if (result.error || !result.data.user) throw new ApiError(401, 'device_auth_required', 'Token thiết bị không hợp lệ.');
  if (!dbResult(await db.rpc('ogk_active_auth_session', { p_user: result.data.user.id, p_session: tokenClaims(token).session_id, p_parent: false }))) throw new ApiError(401, 'device_auth_required', 'Phiên thiết bị đã được thu hồi.');
  const device: Row | null = dbResult(await db.from('devices').select('*').eq('auth_user_id', result.data.user.id).is('revoked_at', null).maybeSingle());
  if (!device) throw new ApiError(401, 'device_revoked', 'Thiết bị đã bị thu hồi.');
  const child: Row = dbRow(await db.from('children').select('*').eq('id', device.child_id).single());
  if (child.deleted_at && !allowPurging) throw new ApiError(410, 'purge_required', 'Dữ liệu đang được xóa. Hãy kiểm tra heartbeat.');
  return { device, child, token };
}

async function ownedChild(db: SupabaseClient, parent: string, id: unknown, allowDeleted = false): Promise<Row> {
  const child = dbResult(await db.from('children').select('*').eq('id', uuid(id, 'ID trẻ')).eq('parent_id', parent).maybeSingle());
  if (!child || (!allowDeleted && child.deleted_at)) throw new ApiError(404, 'not_found', 'Không tìm thấy hồ sơ.');
  return child;
}
async function latestPolicy(db: SupabaseClient, child: string): Promise<Row | null> {
  return dbResult(await db.from('policies').select('*').eq('child_id', child).order('version', { ascending: false }).limit(1).maybeSingle());
}
function envelope(policy: Row) { return { payload: policy.payload, signature: policy.signature, public_key: policy.public_key, key_id: 'ogk-policy-1' }; }
async function savePolicy(db: SupabaseClient, parent: string, child: string, expected: number, document: unknown, ip: string) {
  const valid = validatePolicy(document);
  const profile = dbRow(await db.from('profiles').select('name_cipher').eq('id', parent).single());
  const signed = await signedPolicy(child, expected + 1, valid, await decrypt<string>(profile.name_cipher));
  const policy = dbResult(await db.rpc('ogk_save_policy', { p_actor: parent, p_child: child, p_expected: expected, p_document: valid, p_payload: signed.payload, p_signature: signed.signature, p_public_key: signed.public_key, p_ip: ip }));
  return { policy, envelope: signed };
}
async function userSession(db: SupabaseClient, user: User, auth: { access_token: string; refresh_token: string }) {
  const secret = randomSecret();
  const csrf = randomSecret();
  dbResult(await db.from('browser_sessions').insert({ token_hash: await digest(secret), user_id: user.id, secret_cipher: await encrypt({ access_token: auth.access_token, refresh_token: auth.refresh_token, csrf_token: csrf }) }));
  const profile: Row = dbRow(await db.from('profiles').select('*').eq('id', user.id).single());
  return { value: { user: { id: user.id, email: user.email, name: await decrypt(profile.name_cipher), role: profile.role }, csrf_token: csrf }, cookie: cookie(secret) };
}

function localDisplayNamesEnabled() {
  return Deno.env.get('SUPABASE_URL') === 'http://kong:8000'
    && Deno.env.get('OGK_ALLOWED_ORIGIN') === 'https://127.0.0.1:8443';
}

async function deviceDisplayNames(db: SupabaseClient, device: Row, child: Row) {
  const profile = dbRow(await db.from('profiles').select('name_cipher').eq('id', child.parent_id).single());
  const [parent_name, child_name, device_name] = await Promise.all([
    decrypt<string>(profile.name_cipher), decrypt<string>(child.name_cipher), decrypt<string>(device.name_cipher),
  ]);
  return { parent_name, child_name, device_name };
}

async function requestsWithNotes(rows: Row[]) {
  return Promise.all(rows.map(async ({ note_cipher, ...row }) => ({ ...row, note: note_cipher ? await decrypt(note_cipher) : '' })));
}

async function audit(db: SupabaseClient, child: string) {
  const entries: Row[] = dbResult(await db.from('audit_log').select('*').eq('child_id', child).order('at', { ascending: false }).limit(200)) ?? [];
  const ids = [...new Set(entries.map(entry => entry.actor_id))];
  const profiles: Row[] = ids.length ? dbResult(await db.from('profiles').select('id,name_cipher').in('id', ids)) ?? [] : [];
  const names = new Map(await Promise.all(profiles.map(async profile => [profile.id, await decrypt(profile.name_cipher)] as const)));
  return { entries: entries.map(({ before_value, after_value, ...entry }) => ({ ...entry, actor: names.get(entry.actor_id) ?? 'Phụ huynh', before: before_value, after: after_value })) };
}

async function handle(request: Request): Promise<{ value: unknown; status?: number; cookie?: string }> {
  const url = new URL(request.url);
  const marker = '/ogk-api';
  const offset = url.pathname.indexOf(marker);
  const path = (offset < 0 ? url.pathname : url.pathname.slice(offset + marker.length)).replace(/\/$/, '') || '/';
  const method = request.method;
  const db = adminClient();
  const ip = sourceIp(request);

  if (method === 'POST' && (path === '/auth/register' || path === '/auth/login')) {
    enforceOrigin(request);
    await throttle(db, request, 'parent_auth', 30);
    const input = await body(request);
    const email = string(input.email, 'Email', 3, 120).toLowerCase();
    if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) throw new ApiError(400, 'invalid_email', 'Email không hợp lệ.');
    if (typeof input.password !== 'string' || input.password.length < 10 || input.password.length > 128) throw new ApiError(400, 'invalid_password', 'Mật khẩu cần từ 10 đến 128 ký tự.');
    const password = input.password;
    if (path === '/auth/register') {
      const name = string(input.name, 'Tên phụ huynh', 2, 60);
      const created = await db.auth.admin.createUser({ email, password, email_confirm: true });
      if (created.error || !created.data.user) throw new ApiError(400, 'registration_failed', 'Chưa tạo được tài khoản. Kiểm tra email và mật khẩu.');
      try { dbResult(await db.from('profiles').insert({ id: created.data.user.id, name_cipher: await encrypt(name) })); }
      catch (cause) { await db.auth.admin.deleteUser(created.data.user.id); throw cause; }
    }
    const session = await parentPasswordLogin(db, email, password);
    return { value: session.value, cookie: session.cookie };
  }

  if (path === '/enroll' && method === 'POST') {
    await throttle(db, request, 'enrollment', 20);
    const input = await body(request);
    const code = string(input.code, 'Mã ghép', 8, 8).toUpperCase();
    if (!/^[A-Z2-9]{8}$/.test(code)) throw new ApiError(400, 'invalid_enrollment', 'Mã ghép không hợp lệ.');
    const fingerprint = string(input.fingerprint, 'Fingerprint', 8, 500);
    const name = input.name ? await encrypt(string(input.name, 'Tên thiết bị', 2, 60)) : null;
    const codeHash = await digest(code);
    const lease = crypto.randomUUID();
    const claim = dbResult(await db.rpc('ogk_redeem_enrollment', { p_hash: codeHash, p_fingerprint: await digest(fingerprint), p_name: name, p_lease: lease }));
    if (claim.receipt_cipher) return { value: await decrypt(claim.receipt_cipher) };
    const device: Row = claim.device;
    try {
      const email = `${device.id}@devices.openguard.invalid`;
      const password = randomSecret();
      const existing = dbResult(await db.rpc('ogk_enrollment_auth_user', { p_device: device.id }));
      const identity = existing
        ? await db.auth.admin.updateUserById(existing, { password })
        : await db.auth.admin.createUser({ email, password, email_confirm: true, app_metadata: { ogk_device: true, ogk_role: 'child-view' } });
      if (identity.error || !identity.data.user) throw new ApiError(503, 'device_provisioning_failed', 'Chưa tạo được định danh thiết bị. Hãy thử lại mã ghép còn hạn.');
      dbResult(await db.from('devices').update({ auth_user_id: identity.data.user.id }).eq('id', device.id));
      const signed = await authClient().auth.signInWithPassword({ email, password });
      if (signed.error || !signed.data.session) throw new ApiError(503, 'device_provisioning_failed', 'Chưa cấp được phiên thiết bị.');
      const policy = await latestPolicy(db, device.child_id);
      const purgeToken = randomSecret();
      const value = { device_id: device.id, child_id: device.child_id, access_token: signed.data.session.access_token, refresh_token: signed.data.session.refresh_token, purge_token: purgeToken, expires_in: signed.data.session.expires_in, policy_public_key: requiredEnv('OGK_POLICY_PUBLIC_KEY'), policy: policy ? envelope(policy) : null };
      if (!dbResult(await db.rpc('ogk_complete_enrollment', { p_hash: codeHash, p_lease: lease, p_receipt: await encrypt(value), p_purge_hash: await digest(purgeToken) }))) throw new ApiError(503, 'enrollment_in_progress', 'Phiên ghép đôi đang cập nhật. Hãy thử lại.');
      return { value };
    } catch (cause) {
      await db.rpc('ogk_release_enrollment', { p_hash: codeHash, p_lease: lease });
      throw cause;
    }
  }

  if (path === '/device/refresh' && method === 'POST') {
    await throttle(db, request, 'device_refresh', 150);
    const input = await body(request);
    const refreshed = await authClient().auth.refreshSession({ refresh_token: string(input.refresh_token, 'Refresh token', 5, 3000) });
    if (refreshed.error || !refreshed.data.session || !refreshed.data.user) throw new ApiError(401, 'device_auth_required', 'Phiên thiết bị đã hết hạn.');
    const device = dbResult(await db.from('devices').select('id,child_id').eq('auth_user_id', refreshed.data.user.id).is('revoked_at', null).maybeSingle());
    if (!device) throw new ApiError(401, 'device_revoked', 'Thiết bị đã bị thu hồi.');
    return { value: { ...device, device_id: device.id, access_token: refreshed.data.session.access_token, refresh_token: refreshed.data.session.refresh_token, expires_in: refreshed.data.session.expires_in } };
  }

  if (method === 'POST' && (path === '/device/purge-status' || (path === '/device/purgeack' && !request.headers.has('authorization')))) {
    await throttle(db, request, 'purge_recovery', 150);
    const input = await body(request);
    const deviceId = uuid(input.device_id, 'ID thiết bị');
    const purgeHash = await digest(string(input.purge_token, 'Khóa xác nhận xóa', 32, 100));
    const recovery = dbResult(await db.rpc('ogk_lookup_purge', { p_device: deviceId }));
    if (!recovery || !timingSafeEqual(purgeHash, recovery.token_hash)) throw new ApiError(404, 'not_found', 'Không tìm thấy phiên xác nhận xóa.');
    if (path === '/device/purge-status') return { value: { generation: recovery.generation, purge_required: recovery.purge_required, revoked: recovery.revoked } };
    const value = dbResult(await db.rpc('ogk_purge_ack', { p_device: deviceId, p_generation: integer(input.generation, 'Thế hệ dữ liệu', 0, 2147483647), p_recovery_hash: purgeHash }));
    if (recovery.auth_user_id) await db.auth.admin.deleteUser(recovery.auth_user_id);
    return { value };
  }

  if (path.startsWith('/device/')) {
    const identity = await deviceIdentity(request, db, ['/device/heartbeat', '/device/purgeack'].includes(path));
    const device = identity.device;
    if (path === '/device/runtime-status' && method === 'POST') {
      const input = await body(request);
      const dns = string(input.dns, 'Trạng thái DNS', 1, 30);
      if (!['not_configured', 'configured', 'checking', 'forwarding', 'bypassed', 'unknown', 'active', 'suspended', 'error'].includes(dns)) throw new ApiError(400, 'invalid_dns_status', 'Trạng thái DNS không hợp lệ.');
      const runtime_status = {
        dns, website_tracking: booleans(input.website_tracking, 'Kết nối extension'),
        browser_rules_version: input.browser_rules_version == null ? null : integer(input.browser_rules_version, 'Phiên bản Chrome', 0, 2147483647),
      };
      dbResult(await db.from('devices').update({ runtime_status, runtime_status_at: new Date().toISOString() }).eq('id', device.id).is('revoked_at', null));
      return { value: { accepted: true, website_usage_supported: false } };
    }
    if (path === '/device/policy' && method === 'GET') {
      const policy = await latestPolicy(db, device.child_id);
      if (!policy) throw new ApiError(404, 'not_found', 'Chưa có chính sách.');
      return { value: envelope(policy) };
    }
    if (path === '/device/heartbeat' && method === 'POST') {
      const input = await body(request);
      const value = dbResult(await db.rpc('ogk_heartbeat', { p_device: device.id, p_used: integer(input.used_seconds, 'Thời gian', 0, 86400), p_policy: integer(input.policy_version, 'Phiên bản', 0, 2147483647), p_locked: booleans(input.locked ?? false, 'Trạng thái khóa'), p_limit: input.effective_limit_seconds == null ? null : integer(input.effective_limit_seconds, 'Hạn mức', 0, 172800) }));
      if (localDisplayNamesEnabled() && !value.purge_required) {
        try { value.display_names = await deviceDisplayNames(db, device, identity.child); }
        catch { /* The next heartbeat can retry optional display metadata. */ }
      }
      return { value };
    }
    if (path === '/device/events' && method === 'POST') {
      const input = await body(request);
      const events = validateEvents(input.events);
      return { value: dbResult(await db.rpc('ogk_ingest_events', { p_device: device.id, p_generation: integer(input.generation, 'Thế hệ dữ liệu', 0, 2147483647), p_batch: uuid(input.batch_id, 'Batch ID'), p_digest: await digest(JSON.stringify(events)), p_events: events })) };
    }
    const commandAck = path.match(/^\/device\/commands\/([^/]+)\/ack$/);
    if (commandAck && method === 'POST') {
      const input = await body(request);
      return { value: dbResult(await db.rpc('ogk_ack_command', { p_device: device.id, p_command: uuid(commandAck[1]), p_status: string(input.status, 'Trạng thái'), p_result: input.result == null ? null : string(input.result, 'Kết quả', 0, 500) })) };
    }
    if (path === '/device/requests' && method === 'POST') {
      const input = await body(request);
      const kind = string(input.kind, 'Loại yêu cầu');
      if (!['time', 'app', 'website'].includes(kind)) throw new ApiError(400, 'invalid_request', 'Loại yêu cầu không hợp lệ.');
      const minutes = kind === 'time' ? integer(input.minutes, 'Thời gian thêm', 15, 30) : null;
      if (minutes !== null && minutes !== 15 && minutes !== 30) throw new ApiError(400, 'invalid_request', 'Chọn 15 hoặc 30 phút.');
      const appId = kind === 'app' ? string(input.app_id ?? input.appId, 'ID ứng dụng', 1, 80) : null;
      const website = kind === 'website' ? hostname(input.website) : null;
      const note = input.note ? string(input.note, 'Lời nhắn', 1, 160) : null;
      const requestId = input.id === undefined ? crypto.randomUUID() : uuid(input.id, 'ID yêu cầu');
      // The Agent keeps this UUID in its encrypted offline outbox. A lost HTTP
      // response must not create another request or overwrite a parent's decision.
      async function existingRequest() {
        const existing: Row | null = dbResult(await db.from('requests').select('*')
          .eq('id', requestId).eq('device_id', device.id).eq('child_id', device.child_id).maybeSingle());
        if (!existing) return null;
        const previousNote = existing.note_cipher ? await decrypt<string>(existing.note_cipher) : null;
        if (existing.kind !== kind || existing.minutes !== minutes || existing.app_id !== appId
          || existing.website !== website || previousNote !== note) {
          throw new ApiError(409, 'idempotency_conflict', 'ID yêu cầu đã được sử dụng cho nội dung khác.');
        }
        return existing;
      }
      if (input.id !== undefined) {
        const existing = await existingRequest();
        if (existing) return { value: (await requestsWithNotes([existing]))[0] };
      }
      if (appId) {
        const policy = await latestPolicy(db, device.child_id);
        if (!policy?.document.apps.some((app: Row) => app.id === appId)) throw new ApiError(400, 'invalid_request', 'Ứng dụng chưa có trong chính sách.');
      }
      const inserted = await db.from('requests').insert({ id: requestId, child_id: device.child_id,
        device_id: device.id, kind, minutes, app_id: appId, website,
        note_cipher: note ? await encrypt(note) : null }).select('*').single();
      if (inserted.error?.code === '23505') {
        const existing = await existingRequest();
        if (!existing) throw new ApiError(409, 'idempotency_conflict', 'ID yêu cầu không khả dụng.');
        return { value: (await requestsWithNotes([existing]))[0] };
      }
      const row = dbResult(inserted);
      return { value: (await requestsWithNotes([row]))[0] };
    }
    if (path === '/device/reports' && method === 'GET') return { value: dbResult(await db.rpc('ogk_reports', { p_child: device.child_id, p_period: url.searchParams.get('period') ?? 'today' })) };
    if (path === '/device/requests' && method === 'GET') {
      const rows: Row[] = dbResult(await db.from('requests').select('*').eq('device_id', device.id).order('created_at', { ascending: false }).limit(100)) ?? [];
      return { value: { requests: await requestsWithNotes(rows) } };
    }
    if (path === '/device/audit' && method === 'GET') return { value: await audit(db, device.child_id) };
    if (path === '/device/purgeack' && method === 'POST') {
      const input = await body(request);
      const value = dbResult(await db.rpc('ogk_purge_ack', { p_device: device.id, p_generation: integer(input.generation, 'Thế hệ dữ liệu', 1, 2147483647) }));
      await db.auth.admin.deleteUser(device.auth_user_id);
      return { value };
    }
    throw new ApiError(404, 'not_found', 'Không tìm thấy API thiết bị.');
  }

  const identity = await browserIdentity(request, db);
  const parent = identity.user.id;
  if (path === '/auth/session' && method === 'GET') return { value: { user: { id: parent, email: identity.user.email, name: await decrypt(identity.profile.name_cipher), role: identity.profile.role }, csrf_token: identity.credentials.csrf_token } };
  if (path === '/auth/logout' && method === 'POST') {
    dbResult(await db.from('browser_sessions').delete().eq('token_hash', identity.tokenHash));
    await db.auth.admin.signOut(identity.credentials.access_token, 'local');
    return { value: { ok: true }, cookie: cookie('', 0) };
  }
  if (path === '/family' && method === 'GET') {
    const children: Row[] = dbResult(await db.from('children').select('*').eq('parent_id', parent).order('created_at')) ?? [];
    const ids = children.map(child => child.id);
    const devices: Row[] = ids.length ? dbResult(await db.from('devices').select('*').in('child_id', ids)) ?? [] : [];
    const policies: Row[] = ids.length ? dbResult(await db.from('policies').select('id,child_id,version,document,created_at').in('child_id', ids).order('version', { ascending: false })) ?? [] : [];
    const requests: Row[] = ids.length ? dbResult(await db.from('requests').select('*').in('child_id', ids).order('created_at', { ascending: false }).limit(200)) ?? [] : [];
    const commands: Row[] = devices.length ? dbResult(await db.from('commands').select('*').in('device_id', devices.map(device => device.id)).order('created_at', { ascending: false }).limit(200)) ?? [] : [];
    return { value: {
      parent: { id: parent, email: identity.user.email, name: await decrypt(identity.profile.name_cipher) },
      children: await Promise.all(children.map(async ({ name_cipher, ...child }) => ({ ...child, name: name_cipher ? await decrypt(name_cipher) : '' }))),
      devices: await Promise.all(devices.map(async ({ name_cipher, fingerprint_hash: _fingerprint, auth_user_id: _auth, purge_token_hash: _purgeHash, ...device }) => ({ ...device, name: name_cipher ? await decrypt(name_cipher) : '', online: !!device.last_seen && Date.parse(device.last_seen) > Date.now() - 130_000 && !device.revoked_at, purge_generation: children.find(child => child.id === device.child_id)?.purge_generation ?? 0 }))),
      policies: policies.filter((policy, index) => policies.findIndex(other => other.child_id === policy.child_id) === index),
      requests: await requestsWithNotes(requests), commands,
      ...(localDisplayNamesEnabled() && { display_names_editable: true }),
    } };
  }
  if (path === '/family' && method === 'PATCH' && localDisplayNamesEnabled()) {
    const input = await body(request);
    const childId = uuid(input.child_id, 'ID trẻ');
    const deviceId = uuid(input.device_id, 'ID thiết bị');
    const parentName = string(input.parent_name, 'Tên phụ huynh', 2, 60);
    const childName = string(input.child_name, 'Tên trẻ', 2, 30);
    const deviceName = string(input.device_name, 'Tên thiết bị', 2, 60);
    const [p_parent_name, p_child_name, p_device_name] = await Promise.all([
      encrypt(parentName), encrypt(childName), encrypt(deviceName),
    ]);
    const updated = dbResult(await db.rpc('ogk_rename_family', {
      p_parent: parent, p_child: childId, p_device: deviceId, p_parent_name, p_child_name, p_device_name,
    }));
    if (!updated) throw new ApiError(404, 'not_found', 'Không tìm thấy hồ sơ hoặc thiết bị đã ghép.');
    return { value: { ok: true } };
  }
  if (path === '/children' && method === 'POST') {
    const input = await body(request);
    const childId = input.id ? uuid(input.id, 'ID hồ sơ') : crypto.randomUUID();
    const name = string(input.name, 'Tên trẻ', 2, 60);
    const age = integer(input.age, 'Tuổi', 3, 18);
    const document = defaultPolicy();
    const signed = await signedPolicy(childId, 1, document, await decrypt<string>(identity.profile.name_cipher));
    const creationDigest = await digest(requiredEnv('OGK_SESSION_ENCRYPTION_KEY') + ':' + JSON.stringify([name, age]));
    const child: Row = dbResult(await db.rpc('ogk_create_child', {
      p_actor: parent, p_child: childId, p_name: await encrypt(name), p_age: age, p_digest: creationDigest,
      p_document: document, p_payload: signed.payload, p_signature: signed.signature, p_public_key: signed.public_key, p_ip: ip,
    }));
    return { value: { ...child, name, name_cipher: undefined, creation_digest: undefined }, status: 201 };
  }
  if (path === '/enrollment' && method === 'POST') {
    const input = await body(request);
    const child = await ownedChild(db, parent, input.child_id);
    const alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
    const code = [...crypto.getRandomValues(new Uint8Array(8))].map(byte => alphabet[byte % alphabet.length]).join('');
    const expires = new Date(Date.now() + 10 * 60_000).toISOString();
    dbResult(await db.from('enrollment_codes').insert({ code_hash: await digest(code), child_id: child.id, device_name_cipher: await encrypt(string(input.device_name, 'Tên thiết bị', 2, 60)), expires_at: expires }));
    return { value: { code, expires_at: expires } };
  }
  if (path === '/policy' && method === 'POST') {
    const input = await body(request);
    const child = await ownedChild(db, parent, input.child_id);
    return { value: await savePolicy(db, parent, child.id, integer(input.expected_version, 'Phiên bản', 0, 2147483646), input.document, ip) };
  }
  if (path === '/commands' && (method === 'GET' || method === 'POST')) {
    const input = method === 'POST' ? await body(request) : { device_id: url.searchParams.get('device_id') };
    const device: Row | null = dbResult(await db.from('devices').select('*').eq('id', uuid(input.device_id)).maybeSingle());
    if (!device) throw new ApiError(404, 'not_found', 'Không tìm thấy thiết bị.');
    await ownedChild(db, parent, device.child_id);
    if (method === 'GET') {
      dbResult(await db.from('commands').update({ status: 'failed', result: 'expired' }).eq('device_id', device.id).in('status', ['pending', 'received']).lte('expires_at', new Date().toISOString()));
      return { value: { commands: dbResult(await db.from('commands').select('*').eq('device_id', device.id).order('created_at', { ascending: false }).limit(200)) } };
    }
    return { value: { command: dbResult(await db.rpc('ogk_issue_command', { p_actor: parent, p_device: device.id, p_kind: string(input.kind, 'Lệnh'), p_minutes: input.minutes ?? null, p_key: uuid(input.idempotency_key), p_ip: ip })) } };
  }
  if (path === '/requests/decide' && method === 'POST') {
    const input = await body(request);
    const pending: Row | null = dbResult(await db.from('requests').select('*').eq('id', uuid(input.request_id)).maybeSingle());
    if (!pending) throw new ApiError(404, 'not_found', 'Không tìm thấy yêu cầu.');
    await ownedChild(db, parent, pending.child_id);
    const decision = string(input.decision, 'Kết quả');
    const current = await latestPolicy(db, pending.child_id);
    let document = current?.document ?? defaultPolicy();
    let signed: Row = { payload: null, signature: null, public_key: null };
    if (pending.status === 'pending' && decision === 'approved' && pending.kind !== 'time') {
      document = structuredClone(document);
      if (pending.kind === 'app') {
        if (!document.apps.some((app: Row) => app.id === pending.app_id)) throw new ApiError(409, 'application_removed', 'Ứng dụng không còn trong chính sách.');
        document.apps = document.apps.map((app: Row) => app.id === pending.app_id ? { ...app, allowed: true } : app);
      } else document.web.approvedDomains = [...new Set([...document.web.approvedDomains, pending.website])];
      document = validatePolicy(document);
      signed = await signedPolicy(pending.child_id, (current?.version ?? 0) + 1, document, await decrypt<string>(identity.profile.name_cipher));
    }
    const requestRow = dbResult(await db.rpc('ogk_decide_request', { p_actor: parent, p_request: pending.id, p_decision: decision, p_expected: current?.version ?? 0, p_document: document, p_payload: signed.payload, p_signature: signed.signature, p_public_key: signed.public_key, p_ip: ip }));
    return { value: { request: (await requestsWithNotes([requestRow]))[0] } };
  }
  if ((path === '/reports' || path === '/audit') && method === 'GET') {
    const child = await ownedChild(db, parent, url.searchParams.get('child_id'));
    return { value: path === '/audit' ? await audit(db, child.id) : dbResult(await db.rpc('ogk_reports', { p_child: child.id, p_period: url.searchParams.get('period') ?? 'today' })) };
  }
  const deleting = path.match(/^\/children\/([^/]+)$/);
  if (deleting && method === 'DELETE') return { value: dbResult(await db.rpc('ogk_delete_child', { p_actor: parent, p_child: uuid(deleting[1]), p_ip: ip })) };
  const revoking = path.match(/^\/devices\/([^/]+)$/);
  if (revoking && method === 'DELETE') {
    const deviceId = uuid(revoking[1]);
    dbResult(await db.rpc('ogk_revoke_device', { p_actor: parent, p_device: deviceId, p_ip: ip }));
    return { value: { revoked: true, device_id: deviceId } };
  }
  throw new ApiError(404, 'not_found', 'Không tìm thấy API.');
}

export async function apiHandler(request: Request) {
  const headers = new Headers({ 'content-type': 'application/json; charset=utf-8', 'cache-control': 'no-store', 'x-content-type-options': 'nosniff' });
  const origin = request.headers.get('origin');
  const allowed = (Deno.env.get('OGK_ALLOWED_ORIGIN') ?? '').split(',').map(value => value.trim());
  if (origin && allowed.includes(origin)) {
    headers.set('access-control-allow-origin', origin);
    headers.set('access-control-allow-credentials', 'true');
    headers.set('vary', 'Origin');
  }
  if (request.method === 'OPTIONS') {
    headers.set('access-control-allow-methods', localDisplayNamesEnabled() ? 'GET, POST, PATCH, DELETE, OPTIONS' : 'GET, POST, DELETE, OPTIONS');
    headers.set('access-control-allow-headers', 'Content-Type, X-CSRF-Token, Authorization, apikey');
    return new Response(null, { status: 204, headers });
  }
  try {
    const result = await handle(request);
    if (result.cookie) headers.set('set-cookie', result.cookie);
    return new Response(JSON.stringify(result.value), { status: result.status ?? 200, headers });
  } catch (cause) {
    const error = cause instanceof ApiError ? cause : new ApiError(500, 'internal_error', 'Chưa xử lý được yêu cầu.');
    if (error.retryAfterSeconds) headers.set('retry-after', String(error.retryAfterSeconds));
    return new Response(JSON.stringify({ error: { code: error.code, message: error.message, ...(error.retryAfterSeconds ? { retry_after_seconds: error.retryAfterSeconds } : {}) } }), { status: error.status, headers });
  }
}

