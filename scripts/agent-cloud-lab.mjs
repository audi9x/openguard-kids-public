// Explicit operations on the single generated Agent lab family. Never run by UI.
import assert from 'node:assert/strict';
import { readFile, writeFile, unlink } from 'node:fs/promises';
const action = process.argv[2];
assert.ok(['verify-request', 'cleanup'].includes(action));
assert.equal(process.argv[3], '--authorize-cloud-lab');
const credentialPath = '.tmp/agent-cloud-credentials.json';
const c = JSON.parse(await readFile(credentialPath, 'utf8'));
const fixture = JSON.parse(await readFile('.tmp/agent-cloud-fixtures.json', 'utf8'));
assert.equal(c.API_URL, 'https://ihwddyjjivdeaztlhpvx.supabase.co');
assert.equal(c.UI_BASE_URL, 'https://mmt-ogk.vercel.app');
assert.equal(fixture.project_ref, 'ihwddyjjivdeaztlhpvx');
assert.equal(fixture.parent_id, c.parent_id);
assert.equal(fixture.generated_email, c.test_email);
assert.match(c.test_email, /^agent-lab-[a-f0-9-]+@example\.test$/);
assert.equal(fixture.cleaned, false);
const report = { checked_at: new Date().toISOString(), action, checks: [] };
async function admin(path, method = 'GET', allowMissing = false) {
  const response = await fetch(c.API_URL + path, { method, headers: { apikey: c.SERVICE_ROLE_KEY, Authorization: 'Bearer ' + c.SERVICE_ROLE_KEY }, signal: AbortSignal.timeout(25000) });
  if (response.status === 404 && (method === 'DELETE' || allowMissing)) return null;
  assert.ok(response.ok, 'Scoped admin request failed HTTP ' + response.status);
  const text = await response.text();
  return text ? JSON.parse(text) : null;
}
try {
  if (action === 'verify-request') {
    const peer = JSON.parse(await readFile('docs/testing/agent-installed-child-peer-results.json', 'utf8'));
    assert.ok(peer.checks.every(row => row.passed));
    const response = await fetch(c.UI_BASE_URL + '/api/family', { headers: { Cookie: c.cookie }, signal: AbortSignal.timeout(25000) });
    assert.equal(response.status, 200);
    const family = await response.json();
    assert.equal(family.parent.id, c.parent_id);
    const request = family.requests.find(row => row.id === peer.request_id);
    assert.equal(request?.child_id, c.child_id);
    assert.equal(request?.device_id, c.installed_device_id);
    assert.equal(request?.kind, 'time');
    assert.equal(request?.minutes, 15);
    report.checks.push({ name: 'Actual installed Child request appears in exact Parent family on Cloud', passed: true });
    const denied = await fetch('http://127.0.0.1:8766/bridge/session');
    assert.equal(denied.status, 403);
    report.checks.push({ name: 'Different Windows user cannot access installed Child bridge', passed: true });
  } else {
    let journal;
    try { journal = JSON.parse(await readFile('.tmp/agent-cloud-cleanup-journal.json', 'utf8')); } catch (error) { if (error.code !== 'ENOENT') throw error; }
    if (journal) {
      assert.equal(journal.parent_id, c.parent_id);
      assert.equal(journal.generated_email, c.test_email);
    }
    const user = await admin('/auth/v1/admin/users/' + c.parent_id, 'GET', true);
    if (user) {
      assert.equal(user.email, c.test_email);
      assert.equal(user.id, c.parent_id);
    } else assert.ok(journal, 'Missing generated identity without cleanup journal');
    const children = await admin('/rest/v1/children?select=id&parent_id=eq.' + encodeURIComponent(c.parent_id));
    const deviceAuth = new Set(journal?.device_auth_ids || []);
    let deviceCount = 0;
    for (const child of children) {
      const devices = await admin('/rest/v1/devices?select=id,auth_user_id&child_id=eq.' + encodeURIComponent(child.id));
      deviceCount += devices.length;
      for (const device of devices) if (device.auth_user_id) deviceAuth.add(device.auth_user_id);
    }
    // Keep dependency IDs before cascading deletion so a retry cannot orphan Auth.
    const cleanupJournal = { parent_id: c.parent_id, device_auth_ids: [...deviceAuth], generated_email: c.test_email };
    await writeFile('.tmp/agent-cloud-cleanup-journal.json', JSON.stringify(cleanupJournal));
    await admin('/rest/v1/children?parent_id=eq.' + encodeURIComponent(c.parent_id), 'DELETE');
    for (const id of deviceAuth) await admin('/auth/v1/admin/users/' + id, 'DELETE');
    await admin('/auth/v1/admin/users/' + c.parent_id, 'DELETE');
    const remaining = await admin('/rest/v1/children?select=id&parent_id=eq.' + encodeURIComponent(c.parent_id));
    assert.equal(remaining.length, 0);
    report.checks.push({ name: 'Exact generated family and device Auth identities removed', passed: true, children: children.length, devices: deviceCount, device_auth_identities: deviceAuth.size });
    fixture.cleaned = true;
    fixture.cleaned_at = new Date().toISOString();
    await writeFile('.tmp/agent-cloud-fixtures.json', JSON.stringify(fixture));
    await unlink(credentialPath);
    report.checks.push({ name: 'Private fixture credentials removed after successful cleanup', passed: true });
  }
} catch (error) {
  report.checks.push({ name: action, passed: false, error_type: error.name });
} finally {
  await writeFile('docs/testing/agent-cloud-' + action + '-results.json', JSON.stringify(report, null, 2));
}
console.log(JSON.stringify({ action, passed: report.checks.every(row => row.passed), checks: report.checks.length }));
process.exitCode = report.checks.every(row => row.passed) ? 0 : 1;
