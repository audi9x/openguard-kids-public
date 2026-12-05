import assert from 'node:assert/strict';
import { createPublicKey, randomBytes, randomUUID, verify } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';

// Test accounts belong to a disposable local stack. Credentials are never printed.
const statusFile = process.env.OGK_TEST_STATUS_FILE || '.tmp/supabase-status.json';
let status = {};
try { status = JSON.parse(await readFile(statusFile, 'utf8')); } catch { /* Environment values may be supplied instead. */ }
const origin = process.env.OGK_TEST_ORIGIN || 'http://127.0.0.1:5180';
const supabaseURL = process.env.OGK_TEST_SUPABASE_URL || status.API_URL;
const anonKey = process.env.OGK_TEST_ANON_KEY || status.ANON_KEY || status.PUBLISHABLE_KEY;
const serviceKey = process.env.OGK_TEST_SERVICE_KEY || status.SERVICE_ROLE_KEY || status.SECRET_KEY;
assert.ok(supabaseURL && anonKey, 'Provide local CLI status JSON or OGK_TEST_SUPABASE_URL and OGK_TEST_ANON_KEY');
assert.ok(['127.0.0.1', 'localhost', '[::1]'].includes(new URL(supabaseURL).hostname), 'This script only runs against loopback');
const base = supabaseURL + '/functions/v1/ogk-api';
const password = randomBytes(18).toString('base64url');
const suffix = randomUUID();
const accountIds = [];
const results = [];
const cleanup = [];
let parentA;
let parentB;
let child;
let machine;
let otherChild;
let otherMachine;

async function call(path, { method = 'GET', data, browser, token, csrf = true, expected = 200, requestOrigin = origin } = {}) {
  const headers = { apikey: anonKey };
  if (requestOrigin) headers.origin = requestOrigin;
  if (data !== undefined) headers['content-type'] = 'application/json';
  if (browser?.cookie) headers.cookie = browser.cookie;
  if (browser?.csrf && csrf) headers['x-csrf-token'] = browser.csrf;
  if (token) headers.authorization = 'Bearer ' + token;
  const response = await fetch(base + path, { method, headers, body: data === undefined ? undefined : JSON.stringify(data) });
  const value = await response.json();
  assert.equal(response.status, expected, method + ' ' + path + ' returned ' + response.status + ' (' + (value.error?.code || 'unexpected response') + ')');
  return { response, value };
}

async function registered(label) {
  const email = label + '-' + suffix + '@example.test';
  const { response, value } = await call('/auth/register', { method: 'POST', data: { email, password, name: 'Parent ' + label } });
  const cookie = response.headers.get('set-cookie');
  assert.match(cookie, /HttpOnly/i);
  assert.match(cookie, /Secure/i);
  assert.match(cookie, /SameSite=Lax/i);
  assert.match(cookie, /Max-Age=43200/i);
  accountIds.push(value.user.id);
  return { cookie: cookie.split(';')[0], csrf: value.csrf_token, id: value.user.id, email };
}

async function test(name, action) {
  try {
    await action();
    results.push({ name, passed: true });
    console.log('PASS ' + name);
  } catch (error) {
    results.push({ name, passed: false, error: error.message });
    throw error;
  }
}

async function commandSubscription(device, policyScope = {}) {
  const url = new URL('/realtime/v1/websocket', supabaseURL);
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  url.searchParams.set('apikey', anonKey);
  url.searchParams.set('vsn', '1.0.0');
  const topic = 'realtime:ogk-device-' + device.device_id;
  const policyTopic = policyScope.childId && 'realtime:ogk-policy-' + policyScope.childId;
  const foreignTopic = policyScope.foreignChildId && 'realtime:ogk-policy-' + policyScope.foreignChildId;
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
    if ((message.event === 'phx_error' || message.event === 'phx_close' || message.payload?.status === 'error')
        && message.topic !== foreignTopic) {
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
    async function joinPolicyTopic(joinTopic, ref, status) {
      socket.send(JSON.stringify({
        topic: joinTopic, event: 'phx_join', ref, join_ref: ref,
        payload: { access_token: device.access_token, config: {
          broadcast: { ack: false, self: false }, presence: { enabled: false }, private: true, postgres_changes: [],
        } },
      }));
      const reply = await waitFor(message => message.event === 'phx_reply' && message.ref === ref, 'policy channel join');
      assert.equal(reply.payload.status, status);
    }
    if (policyTopic) await joinPolicyTopic(policyTopic, '2', 'ok');
    if (foreignTopic) await joinPolicyTopic(foreignTopic, '3', 'error');
    return {
      async inserted(id) {
        const message = await waitFor(value => value.event === 'postgres_changes' && value.payload?.data?.record?.id === id, 'persisted command INSERT');
        assert.equal(message.payload.data.record.device_id, device.device_id);
        assert.equal(message.payload.data.type, 'INSERT');
      },
      async policyChanged(version) {
        const change = await waitFor(message => message.topic === policyTopic && message.event === 'broadcast'
          && message.payload?.event === 'policy_changed' && message.payload?.payload?.version === version, 'signed policy notification');
        // Realtime can append the broadcast row ID to the wakeup payload.
        const { id, ...payload } = change.payload.payload;
        if (id !== undefined) assert.match(id, /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i);
        assert.deepEqual(payload, { version });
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
    assert.match(code.code, /^[A-Z2-9]{8}$/);
    assert.ok(Date.parse(code.expires_at) - Date.now() > 9 * 60_000);
    const enrollment = { code: code.code, fingerprint: 'lab-machine-' + suffix, name: 'Lab Windows' };
    machine = (await call('/enroll', { method: 'POST', data: enrollment })).value;
    accountIds.push(JSON.parse(Buffer.from(machine.access_token.split('.')[1], 'base64url').toString()).sub);
    assert.equal(machine.expires_in, 900);
    const retry = (await call('/enroll', { method: 'POST', data: enrollment })).value;
    assert.equal(retry.device_id, machine.device_id);
    assert.equal(retry.refresh_token, machine.refresh_token);
    await call('/enroll', { method: 'POST', data: { ...enrollment, fingerprint: 'different-machine-' + suffix }, expected: 400 });
    const family = (await call('/family', { browser: parentA })).value;
    assert.equal(family.devices.length, 1);
    assert.ok(!('purge_token_hash' in family.devices[0]));
    assert.ok(!('fingerprint_hash' in family.devices[0]));
    const otherCode = (await call('/enrollment', { method: 'POST', data: { child_id: otherChild.id, device_name: 'Other lab Windows' }, browser: parentB })).value;
    otherMachine = (await call('/enroll', { method: 'POST', data: { code: otherCode.code, fingerprint: 'other-owner-machine-' + suffix } })).value;
    accountIds.push(JSON.parse(Buffer.from(otherMachine.access_token.split('.')[1], 'base64url').toString()).sub);
  });

  await test('Policy signatures bind exact bytes, version conflicts and permanent school exemptions', async () => {
    const family = (await call('/family', { browser: parentA })).value;
    const current = family.policies.find(policy => policy.child_id === child.id);
    const document = structuredClone(current.document);
    assert.ok(document.web.classification.length >= 200, 'New policy must include the curated classification catalog');
    assert.equal(new Set(document.web.classification.map(entry => entry.category)).size, 6);
    const customHost = document.web.classification[0].hostname;
    document.web.classification = [{ hostname: customHost, category: 'unclassified' }];
    document.time.weekdayMinutes = 3;
    document.time.weekendMinutes = 5;
    document.web.schoolDomains = ['school.example.edu'];
    const saved = (await call('/policy', { method: 'POST', data: { child_id: child.id, expected_version: current.version, document }, browser: parentA })).value;
    assert.ok(saved.policy.document.web.classification.length >= 200, 'Saving a parent override must preserve the base catalog');
    assert.equal(saved.policy.document.web.classification.find(entry => entry.hostname === customHost).category, 'unclassified');
    await call('/policy', { method: 'POST', data: { child_id: child.id, expected_version: saved.policy.version, document }, browser: parentB, expected: 404 });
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

  await test('Website approval and revocation publish consecutive signed policies to the enrolled device', async () => {
    const site = 'example.net';
    const devicePolicy = async () => {
      const envelope = (await call('/device/policy', { token: machine.access_token })).value;
      const key = createPublicKey({
        key: Buffer.concat([Buffer.from('302a300506032b6570032100', 'hex'), Buffer.from(machine.policy_public_key, 'base64')]),
        type: 'spki', format: 'der',
      });
      assert.ok(verify(null, Buffer.from(envelope.payload), key, Buffer.from(envelope.signature, 'base64')));
      return JSON.parse(envelope.payload);
    };
    const baseline = await devicePolicy();
    const request = (await call('/device/requests', { method: 'POST', token: machine.access_token,
      data: { id: randomUUID(), kind: 'website', website: site, note: 'Lab website approval regression' } })).value;
    const decision = (await call('/requests/decide', { method: 'POST', browser: parentA,
      data: { request_id: request.id, decision: 'approved' } })).value;
    assert.equal(decision.request.status, 'approved');
    const approved = await devicePolicy();
    assert.equal(approved.version, baseline.version + 1);
    assert.equal(approved.child_id, child.id);
    assert.ok(approved.document.web.approvedDomains.includes(site));
    const family = (await call('/family', { browser: parentA })).value;
    const shown = family.policies.find(policy => policy.child_id === child.id);
    assert.deepEqual(shown.document.web.approvedDomains, approved.document.web.approvedDomains);
    const revoked = structuredClone(approved.document);
    revoked.web.approvedDomains = revoked.web.approvedDomains.filter(domain => domain !== site);
    await call('/policy', { method: 'POST', browser: parentA,
      data: { child_id: child.id, expected_version: approved.version, document: revoked } });
    const after = await devicePolicy();
    assert.equal(after.version, approved.version + 1);
    assert.ok(!after.document.web.approvedDomains.includes(site));
  });

  await test('Policy saves wake the enrolled device on its private Realtime topic', async () => {
    const realtime = await commandSubscription(machine, { childId: child.id, foreignChildId: otherChild.id });
    try {
      const family = (await call('/family', { browser: parentA })).value;
      const current = family.policies.find(policy => policy.child_id === child.id);
      const document = structuredClone(current.document);
      document.web.enabled = !document.web.enabled;
      const saved = (await call('/policy', { method: 'POST', browser: parentA,
        data: { child_id: child.id, expected_version: current.version, document } })).value;
      await realtime.policyChanged(saved.policy.version);
      const envelope = (await call('/device/policy', { token: machine.access_token })).value;
      assert.deepEqual(envelope, saved.envelope);
    } finally {
      realtime.close();
    }
  });

  await test('Deletion prevents stale event resurrection and waits for Agent cache purge', async () => {
    const deleted = (await call('/children/' + child.id, { method: 'DELETE', browser: parentA })).value;
    assert.equal(deleted.purge_pending, true);
    const heartbeat = (await call('/device/heartbeat', { method: 'POST', data: { used_seconds: 30, policy_version: 2, locked: false }, token: machine.access_token })).value;
    assert.equal(heartbeat.purge_required, true);
    assert.equal(heartbeat.generation, 1);
    await call('/device/events', { method: 'POST', data: { batch_id: randomUUID(), generation: 0, events: [] }, token: machine.access_token, expected: 410 });
    await call('/device/purgeack', { method: 'POST', data: { generation: 1 }, token: machine.access_token });
    await call('/device/policy', { token: machine.access_token, expected: 401 });
    const family = (await call('/family', { browser: parentA })).value;
    assert.equal(family.children.length, 0);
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
    await call('/device/purgeack', { method: 'POST', data: { ...recovery, generation: 0 } });
    const retry = (await call('/device/purgeack', { method: 'POST', data: { ...recovery, generation: 0 } })).value;
    assert.equal(retry.purged, true);
  });

  await test('The application Edge login enforces five failures followed by a fifteen-minute lockout', async () => {
    for (let attempt = 0; attempt < 4; attempt += 1) {
      await call('/auth/login', { method: 'POST', data: { email: parentB.email, password: 'incorrect-test-password' }, expected: 401 });
    }
    const fifth = await call('/auth/login', { method: 'POST', data: { email: parentB.email, password: 'incorrect-test-password' }, expected: 429 });
    assert.equal(fifth.value.error.code, 'login_locked');
    assert.equal(fifth.value.error.retry_after_seconds, 900);
    const locked = await call('/auth/login', { method: 'POST', data: { email: parentB.email, password }, expected: 429 });
    assert.equal(locked.value.error.code, 'login_locked');
  });
} finally {
  if (serviceKey) {
    async function removeFixture(path, operation, allowMissing = false) {
      try {
        const response = await fetch(supabaseURL + path, {
          method: 'DELETE', headers: { apikey: serviceKey, authorization: 'Bearer ' + serviceKey },
          signal: AbortSignal.timeout(10_000),
        });
        cleanup.push({ operation, passed: response.ok || (allowMissing && response.status === 404), status: response.status });
      } catch {
        cleanup.push({ operation, passed: false, reason: 'The local cleanup request could not complete.' });
      }
    }
    // These are generated acceptance-test families on loopback. Remove their
    // dependent application rows before deleting their Auth identities.
    for (const parent of [parentA, parentB].filter(Boolean)) {
      await removeFixture('/rest/v1/children?parent_id=eq.' + encodeURIComponent(parent.id), 'remove generated family dependencies');
    }
    for (const id of accountIds) {
      // Purge acknowledgment may already have removed a machine identity.
      await removeFixture('/auth/v1/admin/users/' + id, 'remove generated Auth identity', true);
    }
  } else {
    cleanup.push({ operation: 'test cleanup', passed: false, reason: 'No local service credential was provided for fixture cleanup.' });
  }
  await writeFile('supabase/tests/api-results.json', JSON.stringify({
    checked_at: new Date().toISOString(), target: 'local Supabase',
    scope: 'HTTP/database protocol only. Command acknowledgments come from this isolated test client, not Windows enforcement or latency acceptance.',
    results, cleanup,
  }, null, 2));
  assert.ok(cleanup.every(item => item.passed), 'One or more generated local acceptance fixtures could not be cleaned up. Inspect the safe cleanup status in api-results.json.');
}
console.log('Backend API checks ' + results.filter(result => result.passed).length + '/' + results.length + ' passed.');
