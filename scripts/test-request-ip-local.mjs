import assert from 'node:assert/strict';
import { readFile, writeFile } from 'node:fs/promises';

function parse(value) { try { return JSON.parse(value); } catch { throw new Error('Non-JSON local response; content suppressed'); } }
const status = parse(await readFile('.tmp/fix3-local-status.json', 'utf8'));
assert.equal(new URL(status.API_URL).hostname, '127.0.0.1', 'This counter-fixture test is restricted to Local');
const serviceKey = status.SERVICE_ROLE_KEY || status.SECRET_KEY;
const adminHeaders = { apikey: serviceKey, authorization: 'Bearer ' + serviceKey };
const results = [];
let original = [];
let cleanupPassed = false;
async function admin(path, method = 'GET', body) {
  const response = await fetch(status.API_URL + '/rest/v1/' + path, { method, headers: { ...adminHeaders, ...(body ? { 'content-type': 'application/json', prefer: 'resolution=merge-duplicates' } : {}) }, body: body ? JSON.stringify(body) : undefined, signal: AbortSignal.timeout(15_000) });
  if (!response.ok) throw new Error('Local counter fixture administration failed');
  const text = await response.text();
  return text ? parse(text) : null;
}
const counterPath = 'api_rate_limits?bucket=in.(parent_auth,parent_auth_client)';
const rowId = row => row.bucket + ':' + row.key_hash;
function changedRows(current, baseline) { return current.filter(row => JSON.stringify(row) !== JSON.stringify(baseline.find(old => rowId(old) === rowId(row)))); }
async function invalidLogin(headers = {}) {
  const response = await fetch(status.API_URL + '/functions/v1/ogk-api/auth/login', {
    method: 'POST', headers: { apikey: status.ANON_KEY || status.PUBLISHABLE_KEY, origin: 'http://127.0.0.1:5180', 'content-type': 'application/json', ...headers }, body: '{}', signal: AbortSignal.timeout(20_000),
  });
  const value = parse(await response.text());
  return { status: response.status, code: value?.error?.code };
}
async function resetRow(row, attempts = 0) {
  await admin(`api_rate_limits?bucket=eq.${row.bucket}&key_hash=eq.${row.key_hash}`, 'PATCH', { attempts, window_start: new Date().toISOString() });
}
async function check(name, action) { await action(); results.push({ name, passed: true }); console.log('PASS ' + name); }

try {
  original = await admin(counterPath);
  await invalidLogin();
  const peerChanges = changedRows(await admin(counterPath), original).filter(row => row.bucket === 'parent_auth');
  assert.equal(peerChanges.length, 1, 'The test peer must map to exactly one local bucket');
  const peer = peerChanges[0];
  await resetRow(peer);

  await check('Three caller CF/XFF spoofs remain charged to the same local Kong peer', async () => {
    for (const forged of ['198.51.100.1', '203.0.113.2', '2001:db8::3']) {
      const response = await invalidLogin({ 'cf-connecting-ip': forged, 'x-forwarded-for': forged, 'x-real-ip': forged });
      assert.equal(response.status, 400);
      assert.equal(response.code, 'invalid_input');
    }
    const rows = await admin(counterPath);
    const actual = rows.find(row => rowId(row) === rowId(peer));
    assert.equal(actual.attempts, 3);
    assert.equal(changedRows(rows, original).filter(row => row.bucket === 'parent_auth').length, 1);
  });

  await check('Supplemental client label adds a limit while the peer remains below its limit', async () => {
    const before = await admin(counterPath);
    const headers = { 'x-vercel-forwarded-for': '198.18.0.254' };
    await invalidLogin(headers);
    const client = changedRows(await admin(counterPath), before).find(row => row.bucket === 'parent_auth_client');
    assert.ok(client, 'A valid supplemental label must create a separate client budget');
    await resetRow(client, 30);
    const response = await invalidLogin(headers);
    assert.equal(response.status, 429);
    assert.equal(response.code, 'rate_limited');
    const rows = await admin(counterPath);
    assert.ok(rows.find(row => rowId(row) === rowId(peer)).attempts < 30, 'Supplemental failure must not be confused with the peer threshold');
  });

  await check('Rotating forged Vercel labels cannot evade the always-charged peer floor', async () => {
    await resetRow(peer);
    let limited = false;
    for (let request = 0; request < 31; request++) {
      const response = await invalidLogin({ 'x-vercel-forwarded-for': `198.18.1.${request + 1}`, 'cf-connecting-ip': `203.0.113.${request + 1}` });
      if (request < 30) {
        assert.equal(response.status, 400);
        assert.equal(response.code, 'invalid_input');
      } else {
        assert.equal(response.status, 429);
        assert.equal(response.code, 'rate_limited');
        limited = true;
      }
    }
    assert.ok(limited);
    assert.equal((await admin(counterPath)).find(row => rowId(row) === rowId(peer)).attempts, 31);
  });
} finally {
  cleanupPassed = true;
  for (const row of changedRows(await admin(counterPath), original)) {
    try {
      await admin(`api_rate_limits?bucket=eq.${row.bucket}&key_hash=eq.${row.key_hash}`, 'DELETE');
      const before = original.find(old => rowId(old) === rowId(row));
      if (before) await admin('api_rate_limits', 'POST', before);
    } catch { cleanupPassed = false; }
  }
  await writeFile('docs/testing/request-ip-local-results.json', JSON.stringify({ checked_at: new Date().toISOString(), target: 'local Kong -> real ogk-api -> PostgreSQL', passed: results.length, failed: 3 - results.length, results, counter_fixture_cleanup_passed: cleanupPassed, scope: 'No accounts or Auth password calls. Only touched local parent_auth/parent_auth_client counter rows were snapshotted/reset/restored in an exclusive local auth test window. Hosted CF header overwrite and Vercel propagation require separate Production tests.' }, null, 2));
  assert.ok(cleanupPassed, 'Local IP fixture counters were not fully restored');
}
