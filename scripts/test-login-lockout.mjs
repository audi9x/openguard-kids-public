import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { createHmac, randomBytes, randomUUID } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';

function parse(value, label) { try { return JSON.parse(value); } catch { throw new Error(`${label}: invalid JSON; content suppressed`); } }
const status = parse(await readFile(process.env.OGK_TEST_STATUS_FILE || '.tmp/fix3-local-status.json', 'utf8'), 'private local CLI status');
const endpoint = status.API_URL;
assert.ok(['127.0.0.1', 'localhost', '[::1]'].includes(new URL(endpoint).hostname), 'This fixture test can only target local Supabase');
const anon = status.ANON_KEY || status.PUBLISHABLE_KEY;
const serviceKey = status.SERVICE_ROLE_KEY || status.SECRET_KEY;
assert.ok(anon && serviceKey, 'Private local credentials are required');
const env = Object.fromEntries((await readFile('.env.local', 'utf8')).split(/\r?\n/).filter(line => line.includes('=')).map(line => [line.slice(0, line.indexOf('=')), line.slice(line.indexOf('=') + 1)]));
const origin = env.OGK_ALLOWED_ORIGIN.split(',')[0].trim();
const base = endpoint + '/functions/v1/ogk-api';
const password = randomBytes(24).toString('base64url');
const suffix = randomUUID();
const accounts = [];
const pendingEmails = new Set();
const accountHashes = new Set();
const results = [];
const cleanup = [];
let first;
let second;
let lockMessage;
let rateBefore;
let touchedRateKeys = [];

function hashEmail(email) {
  const hash = createHmac('sha256', Buffer.from(env.OGK_SESSION_ENCRYPTION_KEY, 'base64')).update('ogk-login:' + email.toLowerCase()).digest('hex');
  accountHashes.add(hash);
  return hash;
}
function sql(statement) {
  const response = spawnSync('docker', ['exec', '-i', 'supabase_db_openguard-ui-v2', 'psql', '-X', '-U', 'postgres', '-d', 'postgres', '-v', 'ON_ERROR_STOP=1', '-tA'], { input: statement, encoding: 'utf8', windowsHide: true });
  if (response.status !== 0) throw new Error('Local SQL fixture operation failed; command output suppressed');
  return response.stdout.trim();
}
async function admin(path, { method = 'GET', body, merge = false } = {}) {
  const response = await fetch(endpoint + path, { method, headers: { apikey: serviceKey, authorization: 'Bearer ' + serviceKey, ...(body ? { 'content-type': 'application/json' } : {}), ...(merge ? { prefer: 'resolution=merge-duplicates' } : {}) }, body: body ? JSON.stringify(body) : undefined, signal: AbortSignal.timeout(20_000) });
  if (!response.ok) throw new Error('Local fixture administration HTTP ' + response.status);
  const text = await response.text();
  return text ? parse(text, 'fixture administration') : null;
}
async function rpc(name, body) { return admin('/rest/v1/rpc/' + name, { method: 'POST', body }); }
async function login(email, candidate = password) {
  const response = await fetch(base + '/auth/login', { method: 'POST', headers: { apikey: anon, origin, 'content-type': 'application/json' }, body: JSON.stringify({ email, password: candidate }), signal: AbortSignal.timeout(25_000) });
  return { status: response.status, retry: response.headers.get('retry-after'), value: parse(await response.text(), 'Edge login') };
}
async function register(label) {
  const email = `${label}-${suffix}@example.test`;
  pendingEmails.add(email);
  const response = await fetch(base + '/auth/register', { method: 'POST', headers: { apikey: anon, origin, 'content-type': 'application/json' }, body: JSON.stringify({ email, password, name: 'Lockout fixture' }), signal: AbortSignal.timeout(25_000) });
  const value = parse(await response.text(), 'Edge registration');
  assert.equal(response.status, 200, 'Disposable registration must succeed');
  accounts.push(value.user.id);
  return { email, id: value.user.id, key: hashEmail(email) };
}
function state(key) {
  assert.match(key, /^[a-f0-9]{64}$/);
  return parse(sql(`select json_build_object('failures',failures,'locked_seconds',greatest(0,ceil(extract(epoch from locked_until-clock_timestamp()))::integer),'leased',attempt_id is not null) from ogk_private.login_attempts where account_hash='${key}';`), 'local lock state');
}
async function check(name, action) {
  try { await action(); results.push({ name, passed: true }); console.log('PASS ' + name); }
  catch (error) { results.push({ name, passed: false, error: error.message }); throw error; }
}

try {
  // This script owns an exclusive local auth window. Restore only its exact
  // parent_auth counter rows afterwards, preserving unrelated buckets/state.
  rateBefore = await admin('/rest/v1/api_rate_limits?bucket=eq.parent_auth');
  // A malformed request identifies the actual gateway peer's row without
  // guessing forwarding-chain values or creating an account.
  await fetch(base + '/auth/login', { method: 'POST', headers: { apikey: anon, origin, 'content-type': 'application/json' }, body: '{}', signal: AbortSignal.timeout(20_000) });
  const afterProbe = await admin('/rest/v1/api_rate_limits?bucket=eq.parent_auth');
  touchedRateKeys = afterProbe.filter(row => JSON.stringify(row) !== JSON.stringify(rateBefore.find(old => old.key_hash === row.key_hash))).map(row => row.key_hash);
  assert.equal(touchedRateKeys.length, 1, 'One local test peer must consume one IP bucket');
  // Previous local suites may have consumed this shared loopback IP's budget.
  // The exclusive test window permits resetting only this snapshotted row.
  await admin('/rest/v1/api_rate_limits?bucket=eq.parent_auth&key_hash=eq.' + touchedRateKeys[0], { method: 'PATCH', body: { attempts: 0, window_start: new Date().toISOString() } });
  first = await register('lock-a');
  second = await register('lock-b');

  await check('Four wrong passwords remain retryable and successful login resets the server counter', async () => {
    for (let attempt = 0; attempt < 4; attempt++) {
      const wrong = await login(first.email, 'incorrect-lockout-password');
      assert.equal(wrong.status, 401);
      assert.equal(wrong.value.error.code, 'login_failed');
    }
    assert.equal(state(first.key).failures, 4);
    assert.equal((await login(first.email)).status, 200);
    assert.equal(state(first.key).failures, 0);
  });

  await check('Fifth consecutive failure creates an authoritative 900-second lock before any new Auth verification', async () => {
    for (let attempt = 0; attempt < 4; attempt++) assert.equal((await login(first.email, 'incorrect-lockout-password')).status, 401);
    const fifth = await login(first.email, 'incorrect-lockout-password');
    assert.equal(fifth.status, 429);
    assert.equal(fifth.value.error.code, 'login_locked');
    assert.equal(fifth.value.error.retry_after_seconds, 900);
    assert.equal(fifth.retry, '900');
    lockMessage = fifth.value.error.message;
    const locked = await login(first.email);
    assert.equal(locked.status, 429);
    assert.equal(locked.value.error.code, 'login_locked');
    assert.ok(state(first.key).locked_seconds >= 898);
    assert.equal(state(first.key).failures, 5);
  });

  await check('An independent account succeeds while the first account is locked', async () => {
    assert.equal((await login(second.email)).status, 200);
    assert.equal(state(second.key).failures, 0);
  });

  await check('Trusted local expiry fixture reopens login and a real correct password clears the counter', async () => {
    sql(`update ogk_private.login_attempts set locked_until=clock_timestamp()-interval '1 second' where account_hash='${first.key}';`);
    assert.equal((await login(first.email)).status, 200);
    assert.equal(state(first.key).failures, 0);
  });

  await check('Nonexistent and existing addresses have the same generic failure and lock response', async () => {
    const email = `nonexistent-${suffix}@example.test`;
    const key = hashEmail(email);
    for (let attempt = 0; attempt < 4; attempt++) {
      const wrong = await login(email, 'incorrect-lockout-password');
      assert.equal(wrong.status, 401);
      assert.equal(wrong.value.error.code, 'login_failed');
    }
    const fifth = await login(email, 'incorrect-lockout-password');
    assert.equal(fifth.status, 429);
    assert.equal(fifth.value.error.code, 'login_locked');
    assert.equal(fifth.value.error.message, lockMessage);
    const following = await login(email);
    assert.equal(following.status, 429);
    assert.equal(following.value.error.code, 'login_locked');
    assert.equal(state(key).failures, 5);
  });

  await check('Concurrent RPC prechecks permit one verifier; the fenced fifth result blocks all later attempts', async () => {
    const key = hashEmail(`concurrent-${suffix}@example.test`);
    for (let attempt = 0; attempt < 4; attempt++) {
      const gate = await rpc('ogk_login_begin', { p_key: key });
      await rpc('ogk_login_finish', { p_key: key, p_lease: gate.lease, p_outcome: 'failure' });
    }
    const gates = await Promise.all(Array.from({ length: 10 }, () => rpc('ogk_login_begin', { p_key: key })));
    assert.equal(gates.filter(gate => gate.status === 'allowed').length, 1);
    assert.equal(gates.filter(gate => gate.status === 'busy').length, 9);
    const lease = gates.find(gate => gate.status === 'allowed').lease;
    assert.equal((await rpc('ogk_login_finish', { p_key: key, p_lease: lease, p_outcome: 'failure' })).status, 'locked');
    assert.equal((await rpc('ogk_login_finish', { p_key: key, p_lease: lease, p_outcome: 'success' })).accepted, false);
    assert.equal((await rpc('ogk_login_begin', { p_key: key })).status, 'locked');
    assert.equal(state(key).failures, 5);
  });

  await check('Concurrent correct-password Edge requests cannot pass a verifier already in flight', async () => {
    const gate = await rpc('ogk_login_begin', { p_key: second.key });
    const replies = await Promise.all(Array.from({ length: 5 }, () => login(second.email)));
    assert.ok(replies.every(reply => reply.status === 429 && reply.value.error.code === 'login_busy'));
    await rpc('ogk_login_finish', { p_key: second.key, p_lease: gate.lease, p_outcome: 'cancel' });
    assert.equal((await login(second.email)).status, 200);
  });

  await check('Existing per-IP limiter rejects application login attempts independently of account lockout', async () => {
    let limited = false;
    const probeEmail = `ip-probe-${suffix}@example.test`;
    hashEmail(probeEmail);
    for (let request = 0; request < 31; request++) {
      const response = await login(probeEmail, 'incorrect-lockout-password');
      if (response.status === 429 && response.value.error.code === 'rate_limited') { limited = true; break; }
    }
    assert.ok(limited, 'The real Edge IP limiter must reject attempts by the thirty-first request in its window');
    const rows = await admin('/rest/v1/api_rate_limits?bucket=eq.parent_auth');
    assert.ok(rows.some(row => touchedRateKeys.includes(row.key_hash) && row.attempts > 30));
  });
} finally {
  try {
    const listing = await admin('/auth/v1/admin/users?page=1&per_page=1000');
    for (const user of listing.users || []) if (pendingEmails.has(user.email) && !accounts.includes(user.id)) accounts.push(user.id);
  } catch { cleanup.push({ operation: 'resolve exact generated Auth identities', passed: false }); }
  for (const id of accounts) {
    try { await admin('/auth/v1/admin/users/' + id, { method: 'DELETE' }); cleanup.push({ operation: 'remove generated Auth fixture', passed: true }); }
    catch { cleanup.push({ operation: 'remove generated Auth fixture', passed: false }); }
  }
  try {
    if (accountHashes.size) sql(`delete from ogk_private.login_attempts where account_hash in (${[...accountHashes].map(key => `'${key}'`).join(',')});`);
    cleanup.push({ operation: 'remove generated lockout states', passed: true });
  } catch { cleanup.push({ operation: 'remove generated lockout states', passed: false }); }
  try {
    if (rateBefore && !touchedRateKeys.length) {
      const after = await admin('/rest/v1/api_rate_limits?bucket=eq.parent_auth');
      touchedRateKeys = after.filter(row => JSON.stringify(row) !== JSON.stringify(rateBefore.find(old => old.key_hash === row.key_hash))).map(row => row.key_hash);
    }
    for (const key of touchedRateKeys) {
      await admin('/rest/v1/api_rate_limits?bucket=eq.parent_auth&key_hash=eq.' + key, { method: 'DELETE' });
      const before = rateBefore.find(row => row.key_hash === key);
      if (before) await admin('/rest/v1/api_rate_limits', { method: 'POST', body: before, merge: true });
    }
    cleanup.push({ operation: 'restore only touched local IP counter rows', passed: true });
  } catch { cleanup.push({ operation: 'restore only touched local IP counter rows', passed: false }); }
  await writeFile('docs/testing/login-lockout-results.json', JSON.stringify({ checked_at: new Date().toISOString(), target: 'local Supabase Edge/Auth/PostgreSQL', production_duration_seconds: 900, expiry_note: 'HTTP expiry uses trusted disposable SQL fixtures; supabase/tests/login_lockout.sql separately replaces the private duration helper inside a rollback transaction and waits for a real 10-second lock. Production helper is hardcoded900 with no short-mode switch.', counter_isolation: 'An exclusive local test window snapshots, resets and restores only the gateway peer parent_auth rate-limit row. Other buckets and Cloud are unchanged.', provider_limit: 'Direct Supabase GoTrue password grants are outside the application Edge lockout on Free. Every application login uses the Edge gate; no paid hook/provider change is claimed.', results, cleanup }, null, 2));
  assert.ok(cleanup.every(result => result.passed), 'Local lockout fixture cleanup did not complete');
}
console.log(`Login lockout HTTP checks ${results.filter(result => result.passed).length}/${results.length} passed.`);
