// Authorized fixtures only; never mutates real families or resets shared IP limits.
import assert from 'node:assert/strict';
import { randomBytes, randomUUID, createPublicKey, verify } from 'node:crypto';
import { readFile, writeFile, unlink } from 'node:fs/promises';
assert.equal(process.argv[2], '--authorize-fix3-production');
const action = process.argv[3] || 'api';
const origin = 'https://mmt-ogk.vercel.app';
const cloud = 'https://ihwddyjjivdeaztlhpvx.supabase.co';
const keys = JSON.parse((await readFile('.tmp/fix3-cloud-api-keys.json', 'utf8')).replace(/^\uFEFF/, ''));
const service = keys.find(key => key.name === 'service_role')?.api_key;
const anon = keys.find(key => key.name === 'anon')?.api_key;
assert.ok(service && anon);
const privatePath = '.tmp/fix3-browser-fixture.json';
const journalPath = '.tmp/fix3-production-fixtures.json';
let fixture;
try { fixture = JSON.parse(await readFile(privatePath, 'utf8')); } catch (error) { if (error.code !== 'ENOENT') throw error; }
async function admin(path, method = 'GET') {
  const response = await fetch(cloud + path, { method, headers: { apikey: service, Authorization: 'Bearer ' + service }, signal: AbortSignal.timeout(25000) });
  if (method === 'DELETE' && response.status === 404) return null;
  assert.ok(response.ok, 'Scoped admin operation HTTP ' + response.status);
  const text = await response.text();
  return text ? JSON.parse(text) : null;
}
async function call(path, { parent, method = 'GET', value, token, expected = 200, extraHeaders } = {}) {
  const response = await fetch(origin + '/api' + path, { method, headers: { Origin: origin, 'Content-Type': 'application/json', ...(parent?.cookie ? { Cookie: parent.cookie, 'X-CSRF-Token': parent.csrf } : {}), ...(token ? { Authorization: 'Bearer ' + token } : {}), ...extraHeaders }, body: value === undefined ? undefined : JSON.stringify(value), signal: AbortSignal.timeout(25000) });
  const body = await response.json();
  assert.equal(response.status, expected, path + ' HTTP status');
  if (parent && body.csrf_token) {
    parent.csrf = body.csrf_token;
    parent.cookie = response.headers.getSetCookie().map(value => value.split(';')[0]).join('; ');
  }
  return { body, response };
}
async function journal(cleaned = false) {
  await writeFile(privatePath, JSON.stringify(fixture));
  await writeFile(journalPath, JSON.stringify({ run: fixture.run, parents: fixture.parents.map(row => ({ id: row.id, email: row.email })), cleaned }));
}
if (action === 'cleanup') {
  assert.ok(fixture);
  const checks = [];
  for (const parent of fixture.parents) {
    assert.match(parent.email, /^fix3-[ab]-[a-f0-9-]+@example\.test$/);
    if (!parent.id) continue;
    const user = await admin('/auth/v1/admin/users/' + parent.id);
    assert.equal(user.email, parent.email);
    const children = await admin('/rest/v1/children?select=id&parent_id=eq.' + parent.id);
    for (const child of children) {
      const devices = await admin('/rest/v1/devices?select=auth_user_id&child_id=eq.' + child.id);
      for (const device of devices) if (device.auth_user_id) await admin('/auth/v1/admin/users/' + device.auth_user_id, 'DELETE');
    }
    await admin('/rest/v1/children?parent_id=eq.' + parent.id, 'DELETE');
    await admin('/auth/v1/admin/users/' + parent.id, 'DELETE');
    checks.push({ name: 'Remove exact generated parent/family/device Auth identities', passed: true });
  }
  await journal(true);
  await unlink(privatePath);
  await writeFile('docs/testing/fix3-production-cleanup.json', JSON.stringify({ checked_at: new Date().toISOString(), checks, security_retention: 'Hashed login/IP security counters retain normal server retention; shared production counters were never reset or deleted.' }, null, 2));
  console.log('PASS exact production fixture cleanup');
} else if (action === 'rate-limit') {
  const mode = process.argv[4] || 'vercel';
  assert.ok(['vercel', 'direct'].includes(mode));
  const target = mode === 'direct' ? cloud + '/functions/v1/ogk-api/auth/login' : origin + '/api/auth/login';
  const checks = [];
  const statuses = [];
  let blocked = false, attempts = 0;
  try {
  for (; attempts < 35; attempts++) {
    const response = await fetch(target, { method: 'POST', headers: { Origin: origin, 'Content-Type': 'application/json', ...(mode === 'direct' ? { 'X-Vercel-Forwarded-For': `192.0.2.${100 + attempts}` } : {}) }, body: JSON.stringify({ email: 'invalid', password: 'InvalidFixture123!' }), signal: AbortSignal.timeout(15000) });
    const text = await response.text();
    let value;
    try { value = JSON.parse(text); } catch { throw new Error('Non-JSON baseline gateway response HTTP ' + response.status); }
    statuses.push({ status: response.status, code: value.error?.code });
    if (response.status === 429 && value.error?.code === 'rate_limited') { blocked = true; break; }
    assert.equal(response.status, 400);
  }
  assert.ok(blocked, 'Production IP budget did not stop attempts');
  checks.push({ name: 'Actual production IP rate limit rejects excessive attempts', passed: true, additional_attempts: attempts + 1 });
  const spoofChecks = [];
  for (const extraHeaders of [{ 'CF-Connecting-IP': '192.0.2.123', 'X-Vercel-Forwarded-For': '192.0.2.124' }, { 'X-Real-IP': '198.51.100.123' }, { 'X-Forwarded-For': '203.0.113.123', 'X-Real-IP': '203.0.113.124' }]) {
    const response = await fetch(target, { method: 'POST', headers: { Origin: origin, 'Content-Type': 'application/json', ...extraHeaders }, body: JSON.stringify({ email: 'invalid', password: 'InvalidFixture123!' }), signal: AbortSignal.timeout(15000) });
    const text = await response.text();
    let body;
    try { body = JSON.parse(text); } catch { /* Reserved-header spoofing can be rejected by the upstream gateway. */ }
    const limited = response.status === 429 && body?.error?.code === 'rate_limited';
    const gatewayRejected = !body && [400, 403, 429].includes(response.status) && /text\/html/.test(response.headers.get('content-type') || '');
    spoofChecks.push({ status: response.status, application_rate_limited: limited, gateway_rejected: gatewayRejected });
    assert.ok(limited || gatewayRejected, 'Forwarding spoof reached validation without the expected rate limit');
  }
  checks.push({ name: 'CF, Vercel and forwarding claims are rejected by the application budget or upstream gateway', passed: true, cases: spoofChecks });
  } catch (error) { checks.push({ name: 'Production IP limit', passed: false, error_type: error.name, message: String(error.message).slice(0, 180) }); }
  await writeFile('docs/testing/fix3-production-rate-limit-' + mode + '.json', JSON.stringify({ checked_at: new Date().toISOString(), target, checks, statuses, rate_counter_reset: false, note: 'Shared production IP window is left to expire naturally; no database counter alteration.' }, null, 2));
  console.log(JSON.stringify({ mode, passed: checks.every(row => row.passed), attempts: statuses.length }));
  process.exitCode = checks.every(row => row.passed) ? 0 : 1;
} else {
  assert.equal(action, 'api');
  assert.ok(!fixture, 'Prior fixture exists; finish or clean it before creating another');
  fixture = { run: randomUUID(), parents: [], created_at: new Date().toISOString() };
  const results = [], limitations = [];
  async function check(name, fn) { await fn(); results.push({ name, passed: true }); }
  try {
    for (const letter of ['a', 'b']) {
      const parent = { email: `fix3-${letter}-${fixture.run}@example.test`, password: randomBytes(24).toString('base64url') };
      fixture.parents.push(parent);
      await journal();
      const { body } = await call('/auth/register', { parent, method: 'POST', value: { email: parent.email, password: parent.password, name: 'Kiểm thử ba hạng mục' } });
      parent.id = body.user.id;
      await journal();
    }
    const [a, b] = fixture.parents;
    await check('Real Production registration/session uses the deployed Edge path', async () => { assert.ok(a.id && b.id && a.cookie && b.cookie); });
    for (const parent of fixture.parents) {
      parent.child = (await call('/children', { parent, method: 'POST', value: { name: 'Hồ sơ kiểm thử', age: 10 }, expected: 201 })).body.id;
      await journal();
    }
    const family = (await call('/family', { parent: a })).body;
    let policy = family.policies.find(row => row.child_id === a.child);
    await check('New Production policy has at least 200 real catalog entries in six categories', async () => {
      assert.ok(policy.document.web.classification.length >= 200);
      assert.equal(new Set(policy.document.web.classification.map(row => row.category)).size, 6);
    });
    const document = structuredClone(policy.document);
    document.web.rules = [{ id: randomUUID(), hostname: 'existing.example.org', enabled: true }];
    document.web.schoolDomains = ['school.example.org'];
    policy = (await call('/policy', { parent: a, method: 'POST', value: { child_id: a.child, expected_version: policy.version, document } })).body.policy;
    const bulk = structuredClone(policy.document);
    const names = Array.from({ length: 1000 }, (_, i) => `import-${i}.example.org`);
    bulk.web.rules.push(...names.map(hostname => ({ id: randomUUID(), hostname, enabled: true })));
    bulk.web.classification.push({ hostname: 'github.com', category: 'education' });
    const priorVersion = policy.version;
    await check('A single existing policy RPC atomically saves 1,000 imported domains and preserves the previous rule/custom category', async () => {
      policy = (await call('/policy', { parent: a, method: 'POST', value: { child_id: a.child, expected_version: priorVersion, document: bulk } })).body.policy;
      assert.equal(policy.version, priorVersion + 1);
      assert.equal(policy.document.web.rules.length, 1001);
      assert.ok(names.every(name => policy.document.web.rules.some(row => row.hostname === name)));
      assert.ok(policy.document.web.rules.some(row => row.hostname === 'existing.example.org'));
      assert.equal(policy.document.web.classification.find(row => row.hostname === 'github.com').category, 'education');
    });
    await check('Stale version, malformed rows and protected exemptions cannot partially save a batch', async () => {
      await call('/policy', { parent: a, method: 'POST', value: { child_id: a.child, expected_version: priorVersion, document: bulk }, expected: 409 });
      for (const hostname of ['not-a-domain/path', 'tongdai111.vn', 'portal.school.example.org']) {
        const invalid = structuredClone(policy.document);
        invalid.web.rules.push({ id: randomUUID(), hostname, enabled: true });
        await call('/policy', { parent: a, method: 'POST', value: { child_id: a.child, expected_version: policy.version, document: invalid }, expected: 400 });
      }
      const current = (await call('/family', { parent: a })).body.policies.find(row => row.child_id === a.child);
      assert.equal(current.version, policy.version);
      assert.equal(current.document.web.rules.length, 1001);
    });
    await check('Another real Parent cannot import into this family', async () => {
      await call('/policy', { parent: b, method: 'POST', value: { child_id: a.child, expected_version: policy.version, document: policy.document }, expected: 404 });
    });
    await check('Device policy protocol receives the new version and verifies with the unchanged installer public Ed25519 key', async () => {
      const code = (await call('/enrollment', { parent: a, method: 'POST', value: { child_id: a.child, device_name: 'Thiết bị kiểm thử API' } })).body;
      const machine = (await call('/enroll', { method: 'POST', value: { code: code.code, fingerprint: randomUUID(), name: 'Thiết bị kiểm thử API' } })).body;
      fixture.device_id = machine.device_id;
      await journal();
      const envelope = (await call('/device/policy', { token: machine.access_token })).body;
      const pinned = JSON.parse(await readFile('windows-agent/release/public-config.json', 'utf8')).policy_public_key;
      assert.equal(envelope.public_key, pinned);
      const key = createPublicKey({ key: Buffer.concat([Buffer.from('302a300506032b6570032100', 'hex'), Buffer.from(pinned, 'base64')]), format: 'der', type: 'spki' });
      assert.ok(verify(null, Buffer.from(envelope.payload), key, Buffer.from(envelope.signature, 'base64')));
      const payload = JSON.parse(envelope.payload);
      assert.equal(payload.version, policy.version);
      assert.equal(payload.document.web.rules.length, 1001);
    });
    await check('Four wrong passwords are rejected without a lock; fifth failure starts a 900-second lock', async () => {
      for (let i = 0; i < 4; i++) {
        const { body } = await call('/auth/login', { method: 'POST', value: { email: a.email, password: 'WrongFixturePassword123!' }, expected: 401 });
        assert.equal(body.error.code, 'login_failed');
      }
      const { body, response } = await call('/auth/login', { method: 'POST', value: { email: a.email, password: 'WrongFixturePassword123!' }, expected: 429 });
      assert.equal(body.error.code, 'login_locked');
      assert.equal(body.error.retry_after_seconds, 900);
      assert.equal(response.headers.get('retry-after'), '900');
    });
    await check('Correct password and concurrent application attempts remain blocked during the real Production lock', async () => {
      await Promise.all(Array.from({ length: 5 }, async () => {
        const { body } = await call('/auth/login', { method: 'POST', value: { email: a.email, password: a.password }, expected: 429 });
        assert.equal(body.error.code, 'login_locked');
        assert.ok(body.error.retry_after_seconds > 850 && body.error.retry_after_seconds <= 900);
      }));
    });
    await check('An independent account remains able to log in', async () => {
      await call('/auth/login', { parent: b, method: 'POST', value: { email: b.email, password: b.password } });
    });
    const provider = await fetch(cloud + '/auth/v1/token?grant_type=password', { method: 'POST', headers: { apikey: anon, 'Content-Type': 'application/json' }, body: JSON.stringify({ email: a.email, password: a.password }), signal: AbortSignal.timeout(20000) });
    const providerResult = await provider.json();
    limitations.push({ name: 'Direct Supabase Auth password endpoint is outside Free-tier application lockout', observed_status: provider.status, direct_provider_grant_succeeded: provider.ok });
    if (provider.ok) await check('A direct provider JWT cannot mint or replace the application HttpOnly cookie session', async () => { await call('/family', { token: providerResult.access_token, expected: 401 }); });
  } catch (error) { results.push({ name: 'Production API acceptance', passed: false, error_type: error.name, message: String(error.message).slice(0, 160) }); }
  await journal();
  await writeFile('docs/testing/fix3-production-api-results.json', JSON.stringify({ checked_at: new Date().toISOString(), target: origin, results, limitations, windows_agent_execution_tested: false, production_lock_seconds: 900, production_expiry_accelerated: false }, null, 2));
  console.log('Fix3 Production API: ' + results.filter(row => row.passed).length + '/' + results.length + ' checks passed; direct provider limitation reported separately.');
  process.exitCode = results.every(row => row.passed) ? 0 : 1;
}
