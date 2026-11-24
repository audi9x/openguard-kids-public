import assert from 'node:assert/strict';
import { createPublicKey, randomBytes, randomUUID, verify } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';

// Explicit production test: exact hosts, disposable identifiers, no local guard bypass.
const status = JSON.parse(await readFile('.tmp/production-status.json', 'utf8'));
const origin = 'https://mmt-ogk.vercel.app';
const supabaseURL = status.API_URL;
const anonKey = status.ANON_KEY || status.PUBLISHABLE_KEY;
const serviceKey = status.SERVICE_ROLE_KEY || status.SECRET_KEY;
assert.equal(supabaseURL, 'https://ihwddyjjivdeaztlhpvx.supabase.co');
assert.ok(anonKey && serviceKey, 'Privately supplied production test credentials are required');
assert.equal(process.env.OGK_PRODUCTION_TEST, 'authorized', 'Set OGK_PRODUCTION_TEST=authorized for the explicitly approved production audit');
const base = origin + '/api';
const password = randomBytes(24).toString('base64url');
const suffix = randomUUID();
const accountIds = new Set();
const parentIds = new Set();
const pendingEmails = new Set();
const protectedValues = new Set([anonKey, serviceKey, password]);
const results = [];
const cleanup = [];
const evidence = { origin, api_base: base, supabase_url: supabaseURL, request_statuses: [], device_token_lifetime_seconds: null, websocket_insert_received: false };
let parentA;
let parentB;
let child;
let machine;
let otherChild;
let otherMachine;

function safeError(error) {
  let message = error instanceof Error ? error.message : 'Production test failed';
  for (const value of protectedValues) if (value) message = message.split(value).join('[REDACTED]');
  return message.replace(/eyJ[A-Za-z0-9._-]+/g, '[REDACTED]').replace(/sb[p_]_[A-Za-z0-9_.-]+/g, '[REDACTED]').slice(0, 1500);
}
function parse(text, source) { try { return JSON.parse(text); } catch { throw new Error(source + ' returned non-JSON; body suppressed'); } }
function remember(browser) { protectedValues.add(browser.cookie); protectedValues.add(browser.csrf); return browser; }
function sessionCookie(response) {
  const all = typeof response.headers.getSetCookie === 'function' ? response.headers.getSetCookie() : [response.headers.get('set-cookie') || ''];
  const separated = all.flatMap(line => line.split(/,(?=\s*[A-Za-z0-9_-]+=)/)).map(line => line.trim());
  for (const value of separated) protectedValues.add(value);
  const result = separated.find(value => value.startsWith('ogk_session='));
  assert.ok(result, 'The API must set its own ogk_session cookie');
  return result;
}
async function recordJournal(cleaned = false) {
  await writeFile('.tmp/production-api-fixtures.json', JSON.stringify({ project_ref: 'ihwddyjjivdeaztlhpvx', run: suffix, parent_ids: [...parentIds], auth_user_ids: [...accountIds], generated_emails: [...pendingEmails], cleaned }), { mode: 0o600 });
}
async function rememberMachine(value) {
  for (const key of ['access_token', 'refresh_token', 'purge_token']) protectedValues.add(value[key]);
  accountIds.add(parse(Buffer.from(value.access_token.split('.')[1], 'base64url').toString(), 'device claims').sub);
  await recordJournal();
  return value;
}
async function admin(path, { method = 'GET', data } = {}) {
  const r = await fetch(supabaseURL + path, { method, headers: { apikey: serviceKey, authorization: 'Bearer ' + serviceKey, ...(data ? { 'content-type': 'application/json' } : {}) }, body: data ? JSON.stringify(data) : undefined, signal: AbortSignal.timeout(25000) });
  if (!r.ok) throw new Error('Fixture administration returned HTTP ' + r.status);
  return r.status === 204 ? null : parse(await r.text(), 'fixture administration');
}

async function call(path, { method = 'GET', data, browser, token, csrf = true, expected = 200, requestOrigin = origin } = {}) {
  const headers = { apikey: anonKey };
  if (requestOrigin) headers.origin = requestOrigin;
  if (data !== undefined) headers['content-type'] = 'application/json';
  if (browser?.cookie) headers.cookie = browser.cookie;
  if (browser?.csrf && csrf) headers['x-csrf-token'] = browser.csrf;
  if (token) headers.authorization = 'Bearer ' + token;
  const response = await fetch(base + path, { method, headers, body: data === undefined ? undefined : JSON.stringify(data), signal: AbortSignal.timeout(30000) });
  const value = response.status === 204 ? null : parse(await response.text(), 'Production API');
  evidence.request_statuses.push({ path: path.replace(/[0-9a-f]{8}-[0-9a-f-]{27,}/gi, ':fixture-id'), method, status: response.status });
  assert.equal(response.status, expected, method + ' ' + path + ' returned ' + response.status + ' (' + (value.error?.code || 'unexpected response') + ')');
  return { response, value };
}

async function registered(label) {
  const email = 'ogk-prod-' + label + '-' + suffix + '@example.test';
  pendingEmails.add(email);
  await recordJournal();
  const { response, value } = await call('/auth/register', { method: 'POST', data: { email, password, name: 'Parent ' + label, role: 'admin' } });
  accountIds.add(value.user.id);
  parentIds.add(value.user.id);
  await recordJournal();
  assert.equal(value.user.role, 'parent', 'Ordinary registration must never grant admin');
  const cookie = sessionCookie(response);
  protectedValues.add(cookie);
  assert.ok(/HttpOnly/i.test(cookie) && /Secure/i.test(cookie) && /SameSite=Lax/i.test(cookie) && /Max-Age=43200/i.test(cookie), 'Production cookie flags must remain protected for twelve hours');
  assert.ok(!/Domain=/i.test(cookie), 'Session cookie must remain host-only');
  evidence.session_cookie = { name: 'ogk_session', http_only: true, secure: true, same_site: 'Lax', host_only: true, max_age_seconds: 43200 };
  assert.ok(!('access_token' in value) && !('refresh_token' in value), 'Browser facade must not expose provider tokens');
  return remember({ cookie: cookie.split(';')[0], csrf: value.csrf_token, id: value.user.id, email });
}

async function test(name, action) {
  try {
    await action();
    results.push({ name, passed: true });
    console.log('PASS ' + name);
  } catch (error) {
    results.push({ name, passed: false, error: safeError(error) });
    process.exitCode = 1;
    console.error('FAIL ' + name + ': ' + safeError(error));
  }
}

async function commandSubscription(device) {
  const url = new URL('/realtime/v1/websocket', supabaseURL);
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  url.searchParams.set('apikey', anonKey);
  url.searchParams.set('vsn', '1.0.0');
  const topic = 'realtime:ogk-device-' + device.device_id;
  const socket = new WebSocket(url);
  const messages = [];
  const waiters = new Set();
  let failure;
  const rejectWaiters = error => {
    failure = error;
    for (const waiter of waiters) waiter.reject(error);
    waiters.clear();
  };
  socket.addEventListener('message', event => {
    let message;
    try { message = JSON.parse(String(event.data)); } catch {
      rejectWaiters(new Error('Realtime returned an invalid protocol message'));
      return;
    }
    if (message.event === 'phx_error' || message.event === 'phx_close' || message.payload?.status === 'error') {
      rejectWaiters(new Error('Realtime subscription was rejected or closed'));
      return;
    }
    messages.push(message);
    for (const waiter of [...waiters]) {
      if (waiter.matches(message)) waiter.resolve(message);
    }
  });
  socket.addEventListener('error', () => rejectWaiters(new Error('Realtime WebSocket connection failed')));
  socket.addEventListener('close', () => rejectWaiters(new Error('Realtime WebSocket closed')));
  function waitFor(matches, label) {
    const existing = messages.find(matches);
    if (existing) return Promise.resolve(existing);
    if (failure) return Promise.reject(failure);
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => waiter.reject(new Error('Realtime timed out waiting for ' + label)), 10_000);
      const waiter = {
        matches,
        resolve(value) { clearTimeout(timer); waiters.delete(waiter); resolve(value); },
        reject(error) { clearTimeout(timer); waiters.delete(waiter); reject(error); },
      };
      waiters.add(waiter);
    });
  }
  try {
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('Realtime WebSocket open timed out')), 10_000);
      socket.addEventListener('open', () => { clearTimeout(timer); resolve(); }, { once: true });
      socket.addEventListener('error', () => { clearTimeout(timer); reject(new Error('Realtime WebSocket connection failed')); }, { once: true });
    });
    socket.send(JSON.stringify({
      topic, event: 'phx_join', ref: '1', join_ref: '1',
      payload: {
        access_token: device.access_token,
        config: {
          broadcast: { ack: false, self: false }, presence: { enabled: false }, private: false,
          postgres_changes: [{ event: 'INSERT', schema: 'public', table: 'commands', filter: 'device_id=eq.' + device.device_id }],
        },
      },
    }));
    const joined = await waitFor(message => message.event === 'phx_reply' && message.ref === '1', 'channel join');
    assert.equal(joined.payload.status, 'ok');
    await waitFor(message => message.event === 'system' && message.payload?.extension === 'postgres_changes' && message.payload?.status === 'ok', 'Postgres subscription acknowledgment');
    return {
      async inserted(id) {
        const message = await waitFor(value => value.event === 'postgres_changes' && value.payload?.data?.record?.id === id, 'persisted command INSERT');
        assert.equal(message.payload.data.record.device_id, device.device_id);
        assert.equal(message.payload.data.type, 'INSERT');
      },
      close() { socket.close(); },
    };
  } catch (error) {
    socket.close();
    throw error;
  }
}

try {
  await test('Parent Auth creates twelve-hour protected sessions and rejects CSRF/origin failures', async () => {
    parentA = await registered('a');
    parentB = await registered('b');
    const session = await call('/auth/session', { browser: parentA });
    assert.equal(session.value.user.id, parentA.id);
    await call('/children', { method: 'POST', data: { name: 'Lab child', age: 10 }, browser: parentA, csrf: false, expected: 403 });
    await call('/children', { method: 'POST', data: { name: 'Lab child', age: 10 }, browser: parentA, requestOrigin: 'https://untrusted.example', expected: 403 });
    const childInput = { id: randomUUID(), name: 'Lab child', age: 10 };
    child = (await call('/children', { method: 'POST', data: childInput, browser: parentA, expected: 201 })).value;
    assert.ok(child.id);
    const retried = (await call('/children', { method: 'POST', data: childInput, browser: parentA, expected: 201 })).value;
    assert.equal(retried.id, child.id);
    await call('/children', { method: 'POST', data: { ...childInput, age: 11 }, browser: parentA, expected: 409 });
    otherChild = (await call('/children', { method: 'POST', data: { id: randomUUID(), name: 'Other lab child', age: 9 }, browser: parentB, expected: 201 })).value;
  });

  await test('Enrollment is scoped, eight characters, ten minutes and safely retryable for the same device', async () => {
    await call('/enrollment', { method: 'POST', data: { child_id: child.id, device_name: 'Lab Windows' }, browser: parentB, expected: 404 });
    const code = (await call('/enrollment', { method: 'POST', data: { child_id: child.id, device_name: 'Lab Windows' }, browser: parentA })).value;
    protectedValues.add(code.code);
    assert.match(code.code, /^[A-Z2-9]{8}$/);
    assert.ok(Date.parse(code.expires_at) - Date.now() > 9 * 60_000);
    const enrollment = { code: code.code, fingerprint: 'lab-machine-' + suffix, name: 'Lab Windows' };
    machine = (await call('/enroll', { method: 'POST', data: enrollment })).value;
    await rememberMachine(machine);
    assert.equal(machine.expires_in, 900);
    const deviceClaims = parse(Buffer.from(machine.access_token.split('.')[1], 'base64url').toString(), 'device claims');
    assert.equal(deviceClaims.exp - deviceClaims.iat, 900);
    assert.equal(deviceClaims.app_metadata.ogk_role, 'child-view');
    evidence.device_token_lifetime_seconds = 900;
    const retry = (await call('/enroll', { method: 'POST', data: enrollment })).value;
    assert.equal(retry.device_id, machine.device_id);
    assert.ok(retry.refresh_token === machine.refresh_token, 'Enrollment retry must preserve the same receipt');
    await call('/enroll', { method: 'POST', data: { ...enrollment, fingerprint: 'different-machine-' + suffix }, expected: 400 });
    const family = (await call('/family', { browser: parentA })).value;
    assert.equal(family.devices.length, 1);
    assert.ok(!('purge_token_hash' in family.devices[0]));
    assert.ok(!('fingerprint_hash' in family.devices[0]));
    const otherCode = (await call('/enrollment', { method: 'POST', data: { child_id: otherChild.id, device_name: 'Other lab Windows' }, browser: parentB })).value;
    protectedValues.add(otherCode.code);
    otherMachine = (await call('/enroll', { method: 'POST', data: { code: otherCode.code, fingerprint: 'other-owner-machine-' + suffix } })).value;
    await rememberMachine(otherMachine);
  });

  await test('Production login reloads the same identity and Cloud CORS rejects other origins', async () => {
    const login = await call('/auth/login', { method: 'POST', data: { email: parentA.email, password } });
    const cookie = sessionCookie(login.response);
    protectedValues.add(cookie);
    parentA = remember({ ...parentA, cookie: cookie.split(';')[0], csrf: login.value.csrf_token });
    assert.equal(login.value.user.id, parentA.id);
    const restored = (await call('/auth/session', { browser: parentA })).value;
    assert.equal(restored.user.id, parentA.id);
    assert.ok(restored.csrf_token === parentA.csrf, 'Reload must preserve the session CSRF token');
    const cloudApi = supabaseURL + '/functions/v1/ogk-api/auth/login';
    const allowed = await fetch(cloudApi, { method: 'OPTIONS', headers: { origin, 'access-control-request-method': 'POST' }, signal: AbortSignal.timeout(25000) });
    assert.equal(allowed.status, 204);
    assert.equal(allowed.headers.get('access-control-allow-origin'), origin);
    assert.equal(allowed.headers.get('access-control-allow-credentials'), 'true');
    const denied = await fetch(cloudApi, { method: 'OPTIONS', headers: { origin: 'https://untrusted.example', 'access-control-request-method': 'POST' }, signal: AbortSignal.timeout(25000) });
    assert.equal(denied.status, 204);
    assert.ok(!denied.headers.has('access-control-allow-origin') && !denied.headers.has('access-control-allow-credentials'));
    await call('/auth/login', { method: 'POST', data: {}, requestOrigin: 'https://untrusted.example', expected: 403 });
  });

  await test('Cloud RLS enforces ownership and rejects anonymous, direct writes, privileged RPC and role escalation', async () => {
    const signed = await fetch(supabaseURL + '/auth/v1/token?grant_type=password', { method: 'POST', headers: { apikey: anonKey, 'content-type': 'application/json' }, body: JSON.stringify({ email: parentA.email, password }), signal: AbortSignal.timeout(25000) });
    const native = parse(await signed.text(), 'native production Auth');
    protectedValues.add(native.access_token); protectedValues.add(native.refresh_token);
    assert.equal(signed.status, 200);
    const headers = { apikey: anonKey, authorization: 'Bearer ' + native.access_token };
    const own = await fetch(supabaseURL + '/rest/v1/children?select=id&parent_id=eq.' + parentA.id, { headers, signal: AbortSignal.timeout(25000) });
    assert.equal(own.status, 200);
    assert.ok((await own.json()).some(row => row.id === child.id));
    const foreign = await fetch(supabaseURL + '/rest/v1/children?select=id&id=eq.' + otherChild.id, { headers, signal: AbortSignal.timeout(25000) });
    assert.equal(foreign.status, 200);
    assert.deepEqual(await foreign.json(), []);
    const anonymous = await fetch(supabaseURL + '/rest/v1/children?select=id', { headers: { apikey: anonKey }, signal: AbortSignal.timeout(25000) });
    assert.equal(anonymous.status, 401);
    const escalation = await fetch(supabaseURL + '/rest/v1/profiles?id=eq.' + parentA.id, { method: 'PATCH', headers: { ...headers, 'content-type': 'application/json' }, body: JSON.stringify({ role: 'admin' }), signal: AbortSignal.timeout(25000) });
    assert.equal(escalation.status, 403);
    const rpc = await fetch(supabaseURL + '/rest/v1/rpc/ogk_delete_child', { method: 'POST', headers: { ...headers, 'content-type': 'application/json' }, body: JSON.stringify({ p_actor: parentB.id, p_child: otherChild.id, p_ip: '127.0.0.1' }), signal: AbortSignal.timeout(25000) });
    assert.equal(rpc.status, 403);
    const sessions = await fetch(supabaseURL + '/rest/v1/browser_sessions?select=token_hash', { headers, signal: AbortSignal.timeout(25000) });
    assert.equal(sessions.status, 403);
    await call('/family', { token: native.access_token, expected: 401 });
    await call('/family', { token: machine.access_token, expected: 401 });
    const childWrite = await fetch(supabaseURL + '/rest/v1/children?id=eq.' + child.id, { method: 'PATCH', headers: { apikey: anonKey, authorization: 'Bearer ' + machine.access_token, 'content-type': 'application/json' }, body: JSON.stringify({ age: 11 }), signal: AbortSignal.timeout(25000) });
    assert.equal(childWrite.status, 403);
    const weakEmail = 'ogk-prod-weak-' + suffix + '@example.test';
    const weak = await fetch(supabaseURL + '/auth/v1/signup', { method: 'POST', headers: { apikey: anonKey, 'content-type': 'application/json' }, body: JSON.stringify({ email: weakEmail, password: 'weak12345' }), signal: AbortSignal.timeout(25000) });
    const rejected = parse(await weak.text(), 'provider weak password validation');
    if (rejected.user?.id) accountIds.add(rejected.user.id);
    assert.equal(weak.status, 422);
    assert.equal(rejected.error_code ?? rejected.code, 'weak_password');
  });

  await test('Device refresh issues a fresh Auth session bound to the same device for fifteen minutes', async () => {
    const refreshed = (await call('/device/refresh', { method: 'POST', data: { refresh_token: machine.refresh_token } })).value;
    machine = await rememberMachine({ ...machine, ...refreshed });
    assert.equal(machine.expires_in, 900);
    const claims = parse(Buffer.from(machine.access_token.split('.')[1], 'base64url').toString(), 'refreshed device claims');
    assert.equal(claims.exp - claims.iat, 900);
    assert.equal(claims.app_metadata.ogk_role, 'child-view');
    const selected = (await call('/device/policy', { token: machine.access_token })).value;
    assert.equal(JSON.parse(selected.payload).child_id, child.id);
  });

  await test('An explicitly provisioned disposable admin uses the same login and cannot read another family', async () => {
    const fixture = await registered('admin');
    await admin('/rest/v1/profiles?id=eq.' + fixture.id, { method: 'PATCH', data: { role: 'admin' } });
    const logged = await call('/auth/login', { method: 'POST', data: { email: fixture.email, password } });
    const cookie = sessionCookie(logged.response);
    protectedValues.add(cookie);
    const session = remember({ ...fixture, cookie: cookie.split(';')[0], csrf: logged.value.csrf_token });
    assert.equal(logged.value.user.role, 'admin');
    const family = (await call('/family', { browser: session })).value;
    assert.equal(family.children.length, 0);
    await call('/reports?child_id=' + child.id, { browser: session, expected: 404 });
    const signed = await fetch(supabaseURL + '/auth/v1/token?grant_type=password', { method: 'POST', headers: { apikey: anonKey, 'content-type': 'application/json' }, body: JSON.stringify({ email: fixture.email, password }), signal: AbortSignal.timeout(25000) });
    const native = parse(await signed.text(), 'admin fixture native authentication');
    protectedValues.add(native.access_token); protectedValues.add(native.refresh_token);
    assert.equal(signed.status, 200);
    const foreign = await fetch(supabaseURL + '/rest/v1/children?select=id&id=eq.' + child.id, { headers: { apikey: anonKey, authorization: 'Bearer ' + native.access_token }, signal: AbortSignal.timeout(25000) });
    assert.equal(foreign.status, 200);
    assert.deepEqual(await foreign.json(), []);
    await call('/auth/logout', { method: 'POST', browser: session });
  });

  await test('Policy signatures bind exact bytes, version conflicts and permanent school exemptions', async () => {
    const family = (await call('/family', { browser: parentA })).value;
    const current = family.policies.find(policy => policy.child_id === child.id);
    const document = structuredClone(current.document);
    document.time.weekdayMinutes = 3;
    document.time.weekendMinutes = 5;
    document.web.schoolDomains = ['school.example.edu'];
    const saved = (await call('/policy', { method: 'POST', data: { child_id: child.id, expected_version: current.version, document }, browser: parentA })).value;
    const raw = Buffer.from(saved.envelope.public_key, 'base64');
    const publicKey = createPublicKey({ key: Buffer.concat([Buffer.from('302a300506032b6570032100', 'hex'), raw]), format: 'der', type: 'spki' });
    assert.ok(verify(null, Buffer.from(saved.envelope.payload), publicKey, Buffer.from(saved.envelope.signature, 'base64')));
    assert.ok(!verify(null, Buffer.from(saved.envelope.payload + ' '), publicKey, Buffer.from(saved.envelope.signature, 'base64')));
    await call('/policy', { method: 'POST', data: { child_id: child.id, expected_version: current.version, document }, browser: parentA, expected: 409 });
    const changed = structuredClone(document);
    changed.web.schoolDomains = [];
    await call('/policy', { method: 'POST', data: { child_id: child.id, expected_version: saved.policy.version, document: changed }, browser: parentA, expected: 400 });
    const devicePolicy = (await call('/device/policy', { token: machine.access_token })).value;
    assert.equal(JSON.parse(devicePolicy.payload).version, saved.policy.version);
    assert.equal(JSON.parse(devicePolicy.payload).actor_name, 'Parent a');
  });

  await test('Activity upload is metadata-only, idempotent and produces equal Parent/Child reports', async () => {
    const policy = JSON.parse((await call('/device/policy', { token: machine.access_token })).value.payload);
    const event = { ts: new Date().toISOString(), device_id: machine.device_id, child_id: child.id, type: 'app_stop', subject: 'Notepad', duration_sec: 30, policy_id: policy.policy_id };
    const batch = { batch_id: randomUUID(), generation: 0, events: [event] };
    const first = (await call('/device/events', { method: 'POST', data: batch, token: machine.access_token })).value;
    assert.equal(first.accepted, 1);
    const retry = (await call('/device/events', { method: 'POST', data: batch, token: machine.access_token })).value;
    assert.equal(retry.duplicate, true);
    await call('/device/events', { method: 'POST', data: { ...batch, events: [{ ...event, duration_sec: 31 }] }, token: machine.access_token, expected: 409 });
    await call('/device/events', { method: 'POST', data: { ...batch, batch_id: randomUUID(), events: [{ ...event, url: 'https://example.com/private' }] }, token: machine.access_token, expected: 400 });
    await call('/device/events', { method: 'POST', data: { ...batch, batch_id: randomUUID(), events: [{ ...event, type: 'domain_query', subject: 'private.example.com' }] }, token: machine.access_token, expected: 400 });
    const parentReport = (await call('/reports?child_id=' + child.id + '&period=today', { browser: parentA })).value;
    const childReport = (await call('/device/reports?period=today', { token: machine.access_token })).value;
    assert.equal(parentReport.total_seconds, 30);
    assert.deepEqual(childReport, parentReport);
    await call('/reports?child_id=' + child.id, { browser: parentB, expected: 404 });
  });

  await test('Persisted commands support receipt, execution, retry and scoped realtime reads', async () => {
    const realtime = await commandSubscription(machine);
    try {
    const key = randomUUID();
    const command = (await call('/commands', { method: 'POST', data: { device_id: machine.device_id, kind: 'grant_time', minutes: 15, idempotency_key: key }, browser: parentA })).value.command;
    await realtime.inserted(command.id);
    evidence.websocket_insert_received = true;
    const retry = (await call('/commands', { method: 'POST', data: { device_id: machine.device_id, kind: 'grant_time', minutes: 15, idempotency_key: key }, browser: parentA })).value.command;
    assert.equal(retry.id, command.id);
    await call('/commands', { method: 'POST', data: { device_id: machine.device_id, kind: 'grant_time', minutes: 30, idempotency_key: key }, browser: parentA, expected: 409 });
    const otherCommand = (await call('/commands', { method: 'POST', data: { device_id: otherMachine.device_id, kind: 'lock', idempotency_key: randomUUID() }, browser: parentB })).value.command;
    const heartbeat = (await call('/device/heartbeat', { method: 'POST', data: { used_seconds: 30, effective_limit_seconds: 180, policy_version: 2, locked: false }, token: machine.access_token })).value;
    assert.ok(heartbeat.commands.some(item => item.id === command.id));
    await call('/device/commands/' + command.id + '/ack', { method: 'POST', data: { status: 'received' }, token: machine.access_token });
    await call('/device/commands/' + command.id + '/ack', { method: 'POST', data: { status: 'executed', result: 'isolated HTTP test acknowledgment; no OS action' }, token: machine.access_token });
    const listed = (await call('/commands?device_id=' + machine.device_id, { browser: parentA })).value.commands;
    assert.equal(listed.find(item => item.id === command.id).status, 'executed');
    const raw = await fetch(supabaseURL + '/rest/v1/commands?select=id,device_id', { headers: { apikey: anonKey, authorization: 'Bearer ' + machine.access_token } });
    assert.equal(raw.status, 200);
    assert.ok((await raw.json()).every(item => item.device_id === machine.device_id));
    const otherScope = await fetch(supabaseURL + '/rest/v1/commands?select=id&device_id=eq.' + otherMachine.device_id, { headers: { apikey: anonKey, authorization: 'Bearer ' + machine.access_token } });
    assert.equal(otherScope.status, 200);
    assert.deepEqual(await otherScope.json(), [], 'RLS must hide commands owned by another family');
    await call('/device/commands/' + otherCommand.id + '/ack', { method: 'POST', data: { status: 'executed' }, token: machine.access_token, expected: 404 });
    await call('/commands?device_id=' + machine.device_id, { browser: parentB, expected: 404 });
    } finally {
      realtime.close();
    }
  });

  await test('Child requests receive one decision and the same readable audit scope', async () => {
    const request = (await call('/device/requests', { method: 'POST', data: { kind: 'time', minutes: 15, note: 'Lab request only' }, token: machine.access_token })).value;
    await call('/requests/decide', { method: 'POST', data: { request_id: request.id, decision: 'approved' }, browser: parentB, expected: 404 });
    await call('/requests/decide', { method: 'POST', data: { request_id: request.id, decision: 'approved' }, browser: parentA });
    await call('/requests/decide', { method: 'POST', data: { request_id: request.id, decision: 'approved' }, browser: parentA });
    const feedback = (await call('/device/requests', { token: machine.access_token })).value.requests;
    assert.equal(feedback.find(item => item.id === request.id).status, 'approved');
    const commands = (await call('/commands?device_id=' + machine.device_id, { browser: parentA })).value.commands;
    assert.equal(commands.filter(item => item.idempotency_key === request.id).length, 1);
    const parentAudit = (await call('/audit?child_id=' + child.id, { browser: parentA })).value;
    const childAudit = (await call('/device/audit', { token: machine.access_token })).value;
    assert.deepEqual(childAudit, parentAudit);
    assert.ok(parentAudit.entries.some(entry => entry.actor === 'Parent a' && entry.ip));
  });

  await test('Deletion prevents stale event resurrection and marks cache purge pending without claiming OS erasure', async () => {
    const deleted = (await call('/children/' + child.id, { method: 'DELETE', browser: parentA })).value;
    assert.equal(deleted.purge_pending, true);
    const heartbeat = (await call('/device/heartbeat', { method: 'POST', data: { used_seconds: 30, policy_version: 2, locked: false }, token: machine.access_token })).value;
    assert.equal(heartbeat.purge_required, true);
    assert.equal(heartbeat.generation, 1);
    await call('/device/events', { method: 'POST', data: { batch_id: randomUUID(), generation: 0, events: [] }, token: machine.access_token, expected: 410 });
    await call('/device/policy', { token: machine.access_token, expected: 410 });
    const family = (await call('/family', { browser: parentA })).value;
    assert.ok(family.children.find(row => row.id === child.id)?.deleted_at);
    assert.equal(family.policies.length, 0);
  });

  await test('Logout invalidates server state and replayed browser cookies', async () => {
    await call('/auth/logout', { method: 'POST', browser: parentA });
    await call('/auth/session', { browser: parentA, expected: 401 });
  });

  await test('Removing a device revokes its access and refresh sessions', async () => {
    await call('/devices/' + otherMachine.device_id, { method: 'DELETE', browser: parentB });
    await call('/device/policy', { token: otherMachine.access_token, expected: 401 });
    await call('/device/refresh', { method: 'POST', data: { refresh_token: otherMachine.refresh_token }, expected: 401 });
    const recovery = { device_id: otherMachine.device_id, purge_token: otherMachine.purge_token };
    await call('/device/purge-status', { method: 'POST', data: { ...recovery, purge_token: 'wrong-token-' + randomBytes(24).toString('hex') }, expected: 404 });
    await call('/device/purge-status', { method: 'POST', data: { ...recovery, device_id: machine.device_id }, expected: 404 });
    const state = (await call('/device/purge-status', { method: 'POST', data: recovery })).value;
    assert.equal(state.revoked, true);
    assert.equal(state.generation, 0);
    // No fake purge acknowledgment: that would create a private recovery
    // receipt intended to outlive the device for seven days. Only generated
    // public family rows and Auth identities are removed in the final cleanup.
  });

  await test('The Edge application login enforces five failures followed by a fifteen-minute lockout', async () => {
    async function passwordAttempt(candidate) {
      const response = await fetch(base + '/auth/login', {
        method: 'POST', headers: { apikey: anonKey, origin, 'content-type': 'application/json' },
        body: JSON.stringify({ email: parentB.email, password: candidate }),
        signal: AbortSignal.timeout(25000),
      });
      const value = parse(await response.text(), 'password verification');
      return { status: response.status, ok: response.ok, code: value.error?.code ?? null, retry_after_seconds: value.error?.retry_after_seconds ?? null };
    }
    for (let attempt = 0; attempt < 4; attempt += 1) {
      const wrong = await passwordAttempt('incorrect-test-password');
      assert.equal(wrong.status, 401, 'The first four incorrect passwords must fail authentication without locking');
      assert.equal(wrong.code, 'login_failed');
    }
    const fifth = await passwordAttempt('incorrect-test-password');
    assert.equal(fifth.status, 429);
    assert.equal(fifth.code, 'login_locked');
    assert.equal(fifth.retry_after_seconds, 900, 'Production must lock for exactly fifteen minutes');
    const locked = await passwordAttempt(password);
    evidence.password_lockout_after_five = { target: 'ogk-api application login', correct_password_rejected: !locked.ok, status: locked.status, error_code: locked.code, production_lock_seconds: fifth.retry_after_seconds };
    evidence.provider_limit = 'Direct GoTrue password grants remain outside the Edge application lockout on Supabase Free. No paid hook/provider change is used.';
    assert.equal(locked.status, 429, 'Correct credentials must be rejected while the Edge lockout is active');
    assert.equal(locked.code, 'login_locked');
    assert.ok(locked.retry_after_seconds > 0 && locked.retry_after_seconds <= 900);
  });
}
catch (error) { process.exitCode = 1; console.error('Production audit failed: ' + safeError(error)); }
finally {
  // Recover IDs only for exact generated addresses if an HTTP response failed
  // after registration. Names/addresses/secrets are never written to the report.
  try {
    if (pendingEmails.size > parentIds.size) {
      for (let page = 1; page <= 20; page++) {
        const listing = await admin('/auth/v1/admin/users?page=' + page + '&per_page=100');
        for (const user of listing.users || []) if (pendingEmails.has(user.email)) { parentIds.add(user.id); accountIds.add(user.id); }
        if ((listing.users || []).length < 100) break;
      }
    }
    for (const parentId of parentIds) {
      const children = await admin('/rest/v1/children?select=id&parent_id=eq.' + parentId);
      for (const childRow of children) {
        const devices = await admin('/rest/v1/devices?select=auth_user_id&child_id=eq.' + childRow.id);
        for (const device of devices) if (device.auth_user_id) accountIds.add(device.auth_user_id);
      }
    }
  } catch { cleanup.push({ operation: 'resolve generated fixture dependencies', passed: false }); }
  for (const parentId of parentIds) {
    try { await admin('/rest/v1/children?parent_id=eq.' + parentId, { method: 'DELETE' }); cleanup.push({ operation: 'remove generated family dependencies', passed: true }); }
    catch { cleanup.push({ operation: 'remove generated family dependencies', passed: false }); }
  }
  for (const id of accountIds) {
    try {
      const r = await fetch(supabaseURL + '/auth/v1/admin/users/' + id, { method: 'DELETE', headers: { apikey: serviceKey, authorization: 'Bearer ' + serviceKey }, signal: AbortSignal.timeout(20000) });
      cleanup.push({ operation: 'remove generated Auth identity', passed: r.ok || r.status === 404, status: r.status });
    } catch { cleanup.push({ operation: 'remove generated Auth identity', passed: false }); }
  }
  await writeFile('docs/testing/production-api-results.json', JSON.stringify({ checked_at: new Date().toISOString(), target: origin, scope: 'Real production HTTPS requests through Vercel same-origin /api rewrite, Cloud Auth/PostgreSQL/RLS and direct Cloud Realtime. Fixtures generated only for this run and exact-ID cleanup. HTTP client ACK does not prove Windows execution or latency.', results, evidence, cleanup }, null, 2));
  await recordJournal(cleanup.every(item => item.passed));
  if (!cleanup.every(item => item.passed)) { process.exitCode = 1; console.error('Production fixture cleanup requires attention; inspect safe metadata.'); }
}
console.log('Production API checks ' + results.filter(result => result.passed).length + '/' + results.length + ' passed.');
