import assert from 'node:assert/strict';
import { createHash, randomBytes, randomUUID, webcrypto } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';

function parseJson(text, source) {
  try { return JSON.parse(text); }
  catch { throw new Error(`Invalid JSON from ${source}; content was suppressed`); }
}

// Disposable fixtures on loopback only. Never print credentials or response bodies.
const status = parseJson(await readFile('.tmp/supabase-status.json', 'utf8'), 'local CLI status');
const endpoint = status.API_URL;
assert.ok(['127.0.0.1', 'localhost', '[::1]'].includes(new URL(endpoint).hostname), 'Authentication audit is restricted to local Supabase');
const anonKey = status.ANON_KEY || status.PUBLISHABLE_KEY;
const serviceKey = status.SERVICE_ROLE_KEY || status.SECRET_KEY;
assert.ok(anonKey && serviceKey, 'Local test credentials are required');
const localEnv = Object.fromEntries((await readFile('.env.local', 'utf8')).split(/\r?\n/).filter(line => line.includes('=')).map(line => [line.slice(0, line.indexOf('=')), line.slice(line.indexOf('=') + 1)]));
const aes = await webcrypto.subtle.importKey('raw', Buffer.from(localEnv.OGK_SESSION_ENCRYPTION_KEY, 'base64'), 'AES-GCM', false, ['encrypt', 'decrypt']);
const base = endpoint + '/functions/v1/ogk-api';
const origin = 'http://127.0.0.1:5180';
const password = randomBytes(24).toString('base64url');
const suffix = randomUUID();
const users = [];
const families = [];
const results = [];
const cleanup = [];
const observations = [];
let first;
let second;
let admin;
let child;
let otherChild;
let device;

async function request(path, { method = 'GET', body, browser, bearer, originValue = origin, csrf = browser?.csrf, expected = 200, code } = {}) {
  const headers = { apikey: anonKey };
  if (originValue) headers.origin = originValue;
  if (body !== undefined) headers['content-type'] = 'application/json';
  if (browser?.cookie) headers.cookie = browser.cookie;
  if (bearer) headers.authorization = 'Bearer ' + bearer;
  if (csrf) headers['x-csrf-token'] = csrf;
  const response = await fetch(base + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), signal: AbortSignal.timeout(20_000) });
  const value = response.status === 204 ? null : parseJson(await response.text(), 'local Edge response');
  assert.equal(response.status, expected, `${method} ${path}: unexpected HTTP status (${value?.error?.code || 'no error code'})`);
  if (code) assert.equal(value?.error?.code, code);
  return { response, value };
}

async function service(path, { method = 'GET', body, expected = 200 } = {}) {
  const response = await fetch(endpoint + path, {
    method, headers: { apikey: serviceKey, authorization: 'Bearer ' + serviceKey, ...(body !== undefined ? { 'content-type': 'application/json' } : {}) },
    body: body === undefined ? undefined : JSON.stringify(body), signal: AbortSignal.timeout(20_000),
  });
  assert.equal(response.status, expected, 'Local fixture administration failed');
  return response.status === 204 ? null : parseJson(await response.text(), 'local fixture administration');
}

async function check(name, operation) {
  try { await operation(); results.push({ name, passed: true }); console.log('PASS ' + name); }
  catch (error) { results.push({ name, passed: false, error: error.message }); throw error; }
}

function browserFrom(response, value) {
  const cookie = response.headers.get('set-cookie');
  assert.ok(cookie && /HttpOnly/i.test(cookie) && /Secure/i.test(cookie) && /SameSite=Lax/i.test(cookie) && /Max-Age=43200/i.test(cookie));
  assert.ok(!('access_token' in value) && !('refresh_token' in value), 'Facade must not return provider credentials');
  return { id: value.user.id, email: value.user.email, cookie: cookie.split(';')[0], csrf: value.csrf_token };
}

async function register(label, extra = {}) {
  const { response, value } = await request('/auth/register', { method: 'POST', body: { email: `${label}-${suffix}@example.test`, password, name: `Audit ${label}`, ...extra } });
  users.push(value.user.id);
  families.push(value.user.id);
  assert.equal(value.user.role, 'parent', 'All ordinary registrations must be parent');
  return browserFrom(response, value);
}

function sessionHash(browser) { return createHash('sha256').update(browser.cookie.slice('ogk_session='.length)).digest('hex'); }
async function storedSession(browser) {
  const rows = await service('/rest/v1/browser_sessions?token_hash=eq.' + sessionHash(browser));
  assert.equal(rows.length, 1);
  return rows[0];
}
async function decode(cipher) {
  const [version, iv, encrypted] = cipher.split('.');
  assert.equal(version, 'v1');
  return parseJson(new TextDecoder().decode(await webcrypto.subtle.decrypt({ name: 'AES-GCM', iv: Buffer.from(iv, 'base64') }, aes, Buffer.from(encrypted, 'base64'))), 'encrypted fixture session');
}
async function encode(value) {
  const iv = randomBytes(12);
  const encrypted = await webcrypto.subtle.encrypt({ name: 'AES-GCM', iv }, aes, new TextEncoder().encode(JSON.stringify(value)));
  return `v1.${iv.toString('base64')}.${Buffer.from(encrypted).toString('base64')}`;
}
async function patchSession(browser, body) { return service('/rest/v1/browser_sessions?token_hash=eq.' + sessionHash(browser), { method: 'PATCH', body, expected: 204 }); }
async function directRead(table, token, query) {
  const response = await fetch(endpoint + '/rest/v1/' + table + '?' + query, { headers: { apikey: anonKey, authorization: 'Bearer ' + token }, signal: AbortSignal.timeout(20_000) });
  assert.equal(response.status, 200, 'Scoped RLS read failed');
  return parseJson(await response.text(), 'scoped RLS read');
}

try {
  await check('Registration rejects short passwords and untrusted origins; normal registration never grants admin', async () => {
    await request('/auth/register', { method: 'POST', body: { email: `invalid-${suffix}@example.test`, password: 'short', name: 'Audit' }, expected: 400, code: 'invalid_password' });
    await request('/auth/register', { method: 'POST', body: {}, originValue: 'https://untrusted.example', expected: 403, code: 'invalid_origin' });
    first = await register('parent-a', { role: 'admin', app_metadata: { role: 'admin' } });
    second = await register('parent-b');
    admin = await register('admin-fixture');
    await service('/rest/v1/profiles?id=eq.' + admin.id, { method: 'PATCH', body: { role: 'admin' }, expected: 204 });
  });

  await check('Explicit login issues a protected cookie; session reload returns the same authenticated identity', async () => {
    const login = await request('/auth/login', { method: 'POST', body: { email: first.email, password } });
    first = browserFrom(login.response, login.value);
    const reloaded = (await request('/auth/session', { browser: first })).value;
    assert.equal(reloaded.user.id, first.id);
    assert.equal(reloaded.user.role, 'parent');
    assert.ok(reloaded.csrf_token === first.csrf, 'CSRF must persist across a reload within the same session');
    const profile = await service('/rest/v1/profiles?id=eq.' + first.id + '&select=name_cipher,role');
    assert.ok(profile[0].name_cipher.startsWith('v1.') && !profile[0].name_cipher.includes('Audit parent-a'), 'Sensitive name must be ciphertext');
    assert.equal(profile[0].role, 'parent');
  });

  await check('Anonymous, bearer-only parent access, invalid cookies, missing/wrong CSRF and missing Origin are rejected', async () => {
    await request('/family', { expected: 401, code: 'authentication_required' });
    await request('/auth/session', { browser: { cookie: 'ogk_session=invalid-audit-cookie' }, expected: 401, code: 'session_expired' });
    const credentials = await decode((await storedSession(first)).secret_cipher);
    await request('/family', { bearer: credentials.access_token, expected: 401, code: 'authentication_required' });
    for (const csrf of ['', 'wrong-csrf']) await request('/children', { method: 'POST', body: {}, browser: first, csrf, expected: 403, code: 'invalid_csrf' });
    await request('/children', { method: 'POST', body: {}, browser: first, originValue: null, expected: 403, code: 'invalid_origin' });
    await request('/children', { method: 'POST', body: {}, browser: first, originValue: 'https://untrusted.example', expected: 403, code: 'invalid_origin' });
  });

  await check('Local gateway only returns credential permission for the trusted origin; handler rejects unknown-origin writes', async () => {
    const allowed = await request('/auth/login', { method: 'OPTIONS', expected: 204 });
    const allowOrigin = allowed.response.headers.get('access-control-allow-origin');
    assert.ok([origin, '*'].includes(allowOrigin));
    assert.equal(allowed.response.headers.get('access-control-allow-credentials'), 'true');
    const denied = await request('/auth/login', { method: 'OPTIONS', originValue: 'https://untrusted.example', expected: 204 });
    assert.ok(!denied.response.headers.has('access-control-allow-credentials'));
    await request('/auth/login', { method: 'POST', body: {}, originValue: 'https://untrusted.example', expected: 403, code: 'invalid_origin' });
    if (allowOrigin === '*') observations.push({ name: 'local_gateway_cors', detail: 'Local Kong overwrites Access-Control-Allow-Origin with *. This cannot support credentialed cross-origin browser requests; the frontend uses a same-origin proxy. Exact production CORS and browser integration are not verified by this test.' });
  });

  await check('Parent ownership protects family reads and child, policy, enrollment, command and deletion writes', async () => {
    child = (await request('/children', { method: 'POST', browser: first, body: { name: 'Audit child A', age: 10 }, expected: 201 })).value;
    otherChild = (await request('/children', { method: 'POST', browser: second, body: { name: 'Audit child B', age: 9 }, expected: 201 })).value;
    const secondFamily = (await request('/family', { browser: second })).value;
    assert.ok(secondFamily.children.every(row => row.id !== child.id));
    await request('/enrollment', { method: 'POST', browser: second, body: { child_id: child.id, device_name: 'Other family' }, expected: 404 });
    const ownFamily = (await request('/family', { browser: first })).value;
    const policy = ownFamily.policies.find(row => row.child_id === child.id);
    await request('/policy', { method: 'POST', browser: second, body: { child_id: child.id, expected_version: policy.version, document: policy.document }, expected: 404 });
    await request('/children/' + child.id, { method: 'DELETE', browser: second, expected: 404 });
    const code = (await request('/enrollment', { method: 'POST', browser: first, body: { child_id: child.id, device_name: 'Audit Windows' } })).value;
    device = (await request('/enroll', { method: 'POST', body: { code: code.code, fingerprint: 'audit-machine-' + suffix } })).value;
    users.push(parseJson(Buffer.from(device.access_token.split('.')[1], 'base64url').toString(), 'fixture device claims').sub);
    await request('/commands', { method: 'POST', browser: second, body: { device_id: device.device_id, kind: 'lock', idempotency_key: randomUUID() }, expected: 404 });
    await request('/devices/' + device.device_id, { method: 'DELETE', browser: second, expected: 404 });
  });

  await check('Parent JWT RLS hides other families and denies direct writes, role escalation and privileged RPC', async () => {
    const credentials = await decode((await storedSession(first)).secret_cipher);
    const own = await directRead('children', credentials.access_token, 'select=id&parent_id=eq.' + first.id);
    assert.ok(own.some(row => row.id === child.id));
    assert.deepEqual(await directRead('children', credentials.access_token, 'select=id&id=eq.' + otherChild.id), []);
    assert.deepEqual(await directRead('profiles', credentials.access_token, 'select=id&id=eq.' + second.id), []);
    const headers = { apikey: anonKey, authorization: 'Bearer ' + credentials.access_token, 'content-type': 'application/json' };
    const escalation = await fetch(endpoint + '/rest/v1/profiles?id=eq.' + first.id, { method: 'PATCH', headers, body: JSON.stringify({ role: 'admin' }) });
    assert.equal(escalation.status, 403);
    const rpc = await fetch(endpoint + '/rest/v1/rpc/ogk_delete_child', { method: 'POST', headers, body: JSON.stringify({ p_actor: second.id, p_child: otherChild.id, p_ip: '127.0.0.1' }) });
    assert.equal(rpc.status, 403);
    const secrets = await fetch(endpoint + '/rest/v1/browser_sessions?select=token_hash', { headers });
    assert.equal(secrets.status, 403);
    const anonymous = await fetch(endpoint + '/rest/v1/children?select=id', { headers: { apikey: anonKey } });
    assert.equal(anonymous.status, 401);
  });

  await check('Admin is an explicitly provisioned role using the same login and remains ownership scoped', async () => {
    const login = await request('/auth/login', { method: 'POST', body: { email: admin.email, password } });
    assert.equal(login.value.user.role, 'admin');
    admin = browserFrom(login.response, login.value);
    const family = (await request('/family', { browser: admin })).value;
    assert.equal(family.children.length, 0);
    await request('/reports?child_id=' + child.id, { browser: admin, expected: 404 });
    const credentials = await decode((await storedSession(admin)).secret_cipher);
    assert.deepEqual(await directRead('children', credentials.access_token, 'select=id&id=eq.' + child.id), []);
    await request('/auth/register', { method: 'POST', body: { email: first.email, password, name: 'Duplicate', role: 'admin' }, expected: 400, code: 'registration_failed' });
  });

  await check('Child-view tokens are enrolled, fifteen-minute, read-only and scoped to their child', async () => {
    const claims = parseJson(Buffer.from(device.access_token.split('.')[1], 'base64url').toString(), 'fixture device claims');
    assert.equal(claims.app_metadata.ogk_role, 'child-view');
    assert.equal(claims.exp - claims.iat, 900);
    assert.equal(device.expires_in, 900);
    assert.ok((await request('/device/reports', { bearer: device.access_token })).value);
    assert.deepEqual(await directRead('children', device.access_token, 'select=id&id=eq.' + otherChild.id), []);
    assert.deepEqual(await directRead('profiles', device.access_token, 'select=id'), []);
    const response = await fetch(endpoint + '/rest/v1/children?id=eq.' + child.id, { method: 'PATCH', headers: { apikey: anonKey, authorization: 'Bearer ' + device.access_token, 'content-type': 'application/json' }, body: JSON.stringify({ age: 11 }) });
    assert.equal(response.status, 403);
    await request('/family', { bearer: device.access_token, expected: 401, code: 'authentication_required' });
    const parentCredentials = await decode((await storedSession(first)).secret_cipher);
    await request('/device/policy', { bearer: parentCredentials.access_token, expected: 401, code: 'device_revoked' });
  });

  await check('Encrypted browser session refreshes provider tokens while preserving identity, CSRF and absolute expiry', async () => {
    const before = await storedSession(first);
    const credentials = await decode(before.secret_cipher);
    const token = credentials.access_token.split('.');
    const claims = parseJson(Buffer.from(token[1], 'base64url').toString(), 'fixture browser claims');
    // Advance only this disposable fixture into the refresh branch; no fifteen-minute sleep.
    token[1] = Buffer.from(JSON.stringify({ ...claims, exp: Math.floor(Date.now() / 1000) - 1 })).toString('base64url');
    await patchSession(first, { secret_cipher: await encode({ ...credentials, access_token: token.join('.') }) });
    const refreshed = (await request('/auth/session', { browser: first })).value;
    assert.equal(refreshed.user.id, first.id);
    assert.ok(refreshed.csrf_token === first.csrf);
    const after = await storedSession(first);
    const updated = await decode(after.secret_cipher);
    assert.ok(updated.access_token !== token.join('.'), 'Provider token must be refreshed');
    assert.equal(after.expires_at, before.expires_at, 'Provider refresh must not extend the twelve-hour browser session');
    assert.equal(after.refresh_lease, null);
    assert.equal(after.refresh_until, null);
  });

  await check('AES-GCM rejects tampered session ciphertext and twelve-hour expiry rejects the cookie', async () => {
    const session = await storedSession(admin);
    const pieces = session.secret_cipher.split('.');
    const bytes = Buffer.from(pieces[2], 'base64');
    bytes[bytes.length - 1] ^= 1;
    pieces[2] = bytes.toString('base64');
    await patchSession(admin, { secret_cipher: pieces.join('.') });
    try { await request('/auth/session', { browser: admin, expected: 500, code: 'internal_error' }); }
    finally { await patchSession(admin, { secret_cipher: session.secret_cipher }); }
    await patchSession(admin, { expires_at: new Date(Date.now() - 1000).toISOString() });
    await request('/auth/session', { browser: admin, expected: 401, code: 'session_expired' });
  });

  await check('Logout requires CSRF, clears the cookie, removes server session and rejects replayed provider tokens', async () => {
    const credentials = await decode((await storedSession(first)).secret_cipher);
    await request('/auth/logout', { method: 'POST', browser: first, csrf: '', expected: 403, code: 'invalid_csrf' });
    const loggedOut = await request('/auth/logout', { method: 'POST', browser: first });
    assert.ok(/Max-Age=0/i.test(loggedOut.response.headers.get('set-cookie') || ''));
    await request('/auth/session', { browser: first, expected: 401, code: 'session_expired' });
    assert.deepEqual(await service('/rest/v1/browser_sessions?token_hash=eq.' + sessionHash(first)), []);
    assert.deepEqual(await directRead('children', credentials.access_token, 'select=id&id=eq.' + child.id), [], 'Revoked provider JWT must lose RLS access before its expiry');
  });

  await check('Five incorrect passwords activate the free-tier Edge lockout even when the following password is correct', async () => {
    for (let index = 0; index < 4; index++) await request('/auth/login', { method: 'POST', body: { email: second.email, password: 'incorrect-audit-password' }, expected: 401, code: 'login_failed' });
    const fifth = await request('/auth/login', { method: 'POST', body: { email: second.email, password: 'incorrect-audit-password' }, expected: 429, code: 'login_locked' });
    assert.equal(fifth.value.error.retry_after_seconds, 900);
    await request('/auth/login', { method: 'POST', body: { email: second.email, password }, expected: 429, code: 'login_locked' });
  });
} finally {
  for (const id of families) {
    try { await service('/rest/v1/children?parent_id=eq.' + id, { method: 'DELETE', expected: 204 }); cleanup.push({ operation: 'remove generated family dependencies', passed: true }); }
    catch { cleanup.push({ operation: 'remove generated family dependencies', passed: false }); }
  }
  for (const id of users) {
    try { await service('/auth/v1/admin/users/' + id, { method: 'DELETE' }); cleanup.push({ operation: 'remove generated Auth identity', passed: true }); }
    catch { cleanup.push({ operation: 'remove generated Auth identity', passed: false }); }
  }
  await writeFile('docs/testing/auth-audit-results.json', JSON.stringify({ checked_at: new Date().toISOString(), target: 'local Supabase only', scope: 'Real HTTP Auth, PostgreSQL/RLS and facade cookie sessions. Expiry and refresh are accelerated on disposable encrypted session fixtures. No production configuration or data changed.', results, observations, cleanup }, null, 2));
  assert.ok(cleanup.every(result => result.passed), 'Local fixture cleanup failed; inspect safe result metadata');
}
console.log(`Authentication audit ${results.filter(result => result.passed).length}/${results.length} passed.`);
