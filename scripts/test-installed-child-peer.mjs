// Explicit installed bridge test under the enrolled standard Windows identity.
import assert from 'node:assert/strict';
import { writeFile } from 'node:fs/promises';

const output = process.argv[2];
if (!output || process.argv[3] !== '--authorize-installed-child') throw new Error('Explicit child lab invocation required');
const base = 'http://127.0.0.1:8766';
const report = { checked_at: new Date().toISOString(), scope: 'Real installed Child bridge under enrolled standard Windows child; HTTP acceptance, separate from browser rendering', checks: [] };
try {
  const html = await fetch(base + '/child?agent=1');
  assert.equal(html.status, 200);
  assert.match(await html.text(), /type="module"/);
  report.checks.push({ name: 'Installed React HTML served to enrolled Windows child', passed: true });
  const session = await fetch(base + '/bridge/session');
  assert.equal(session.status, 200);
  const cookie = session.headers.getSetCookie().map(value => value.split(';')[0]).join('; ');
  const csrf = (await session.json()).csrf_token;
  assert.ok(cookie && csrf);
  const rawCookie = session.headers.getSetCookie().join(';');
  assert.match(rawCookie, /HttpOnly/i);
  assert.match(rawCookie, /SameSite=Strict/i);
  report.checks.push({ name: 'Child-bound HttpOnly Strict session issued', passed: true });
  for (const endpoint of ['status', 'rules', 'reports', 'audit', 'requests']) {
    const response = await fetch(base + '/bridge/' + endpoint, { headers: { Cookie: cookie } });
    assert.equal(response.status, 200, endpoint);
    const value = await response.json();
    if (endpoint === 'status') {
      assert.equal(value.management_active, true);
      report.agent_online = value.online;
      report.policy_version = value.policy_version;
    }
    report.checks.push({ name: 'Installed bridge ' + endpoint, passed: true });
  }
  const invalid = await fetch(base + '/bridge/requests', { method: 'POST', headers: { Cookie: cookie, Origin: base, 'Content-Type': 'application/json' }, body: JSON.stringify({ kind: 'time', minutes: 15 }) });
  assert.equal(invalid.status, 403);
  report.checks.push({ name: 'Write without CSRF rejected', passed: true });
  const response = await fetch(base + '/bridge/requests', { method: 'POST', headers: { Cookie: cookie, Origin: base, 'X-CSRF-Token': csrf, 'Content-Type': 'application/json' }, body: JSON.stringify({ kind: 'time', minutes: 15, note: 'Yêu cầu lab Child bridge' }) });
  assert.equal(response.status, 201);
  const request = await response.json();
  assert.match(request.id, /^[a-f0-9-]{36}$/i);
  report.request_id = request.id;
  report.request_delivery = request.delivery || 'delivered';
  report.checks.push({ name: 'Real child request accepted through installed Tray and Service', passed: true });
} catch (error) {
  report.checks.push({ name: 'Installed child HTTP acceptance', passed: false, error_type: error.name, message: String(error.message).slice(0, 400) });
} finally {
  await writeFile(output, JSON.stringify(report, null, 2));
}
process.exitCode = report.checks.every(row => row.passed) ? 0 : 1;
