// Verify the real production download with one disposable UI-created family.
// Never launches downloaded files, Windows Agent, SCM, UAC or enforcement.
import assert from 'node:assert/strict';
import { createHash, randomBytes, randomUUID } from 'node:crypto';
import { readFile, writeFile, unlink } from 'node:fs/promises';
import { spawnSync } from 'node:child_process';
import { chromium } from 'playwright';

assert.equal(process.argv[2], '--verify-production-0.1.8');
const base = 'https://mmt-ogk.vercel.app';
const cloud = 'https://ihwddyjjivdeaztlhpvx.supabase.co';
const expected = JSON.parse(await readFile('public/agent-release.json', 'utf8'));
assert.equal(expected.version, '0.1.8');
const cli = spawnSync(process.execPath, ['node_modules/supabase/dist/supabase.js', 'projects', 'api-keys',
  '--remote=ihwddyjjivdeaztlhpvx', '--reveal', '--output', 'json'], { encoding: 'utf8', windowsHide: true, timeout: 60000 });
assert.equal(cli.status, 0, 'Credential lookup failed; output suppressed');
const serviceKey = JSON.parse(cli.stdout).find(item => item.name === 'service_role')?.api_key;
assert.ok(serviceKey);
const adminHeaders = { apikey: serviceKey, Authorization: `Bearer ${serviceKey}` };
const email = `release018-${randomUUID()}@example.test`;
const password = randomBytes(24).toString('base64url');
const results = [];
let fixture;
let stage = 'production metadata';
let failure;
let cleanupPassed = false;
const browser = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe', chromiumSandbox: true });
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, acceptDownloads: true });
const page = await context.newPage();
page.setDefaultTimeout(30000);
const runtimeErrors = [];
page.on('pageerror', error => runtimeErrors.push(error.name));
try {
  const response = await context.request.get(base + '/agent-release.json');
  assert.equal(response.status(), 200);
  const release = await response.json();
  assert.deepEqual(release, expected);
  results.push({ name: 'Production metadata is the single current 0.1.8 release', passed: true });

  stage = 'disposable UI registration';
  await page.goto(base + '/login', { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: 'Tạo tài khoản mới', exact: true }).click();
  await page.getByLabel('Tên phụ huynh', { exact: true }).fill('Kiểm thử tải 0.1.8');
  await page.getByLabel('Email', { exact: true }).fill(email);
  await page.getByLabel('Mật khẩu', { exact: true }).fill(password);
  const registration = page.waitForResponse(r => new URL(r.url()).pathname === '/api/auth/register' && r.request().method() === 'POST');
  await page.getByRole('button', { name: 'Tạo tài khoản', exact: true }).click();
  const createdResponse = await registration;
  assert.ok(createdResponse.ok(), 'Registration rejected');
  const created = await createdResponse.json();
  assert.match(created.user.id, /^[0-9a-f-]{36}$/);
  fixture = { id: created.user.id, email, created_at: new Date().toISOString(), secrets_persisted: false };
  await writeFile('.tmp/release018-fixture.json', JSON.stringify(fixture, null, 2));
  stage = 'disposable child profile';
  await page.getByRole('heading', { name: 'Gia đình của bạn', exact: true }).waitFor();
  await page.getByLabel('Tên của trẻ', { exact: true }).fill('Kiểm thử nút tải');
  await page.getByRole('button', { name: 'Tạo hồ sơ', exact: true }).click();
  await page.getByRole('heading', { level: 1 }).filter({ hasText: 'Chào' }).waitFor();

  stage = 'real Parent download control';
  await page.goto(base + '/parent/profile', { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: 'Gia đình và thiết bị', exact: true }).click();
  const section = page.getByRole('region', { name: 'Cài đặt OpenGuard Kids trên Windows', exact: true });
  await section.getByText('Phiên bản 0.1.8', { exact: false }).waitFor();
  const sectionText = await section.innerText();
  assert.ok(sectionText.includes('Chưa ký mã'));
  assert.ok(!sectionText.includes('0.1.7') && !/beta/i.test(sectionText));
  const link = section.getByRole('link', { name: 'Tải OpenGuard Kids cho Windows', exact: true });
  assert.equal(await link.count(), 1);
  assert.equal(await link.getAttribute('href'), release.url);
  await section.getByText('Kiểm tra SHA-256', { exact: true }).click();
  await section.getByText(expected.sha256, { exact: true }).waitFor();
  results.push({ name: 'Authenticated Parent renders one 0.1.8 download button, actual checksum and no old/Beta selection', passed: true });

  stage = 'browser download';
  const downloadPromise = page.waitForEvent('download', { timeout: 120000 });
  await link.click();
  const download = await downloadPromise;
  await download.saveAs('.tmp/release018-downloaded.exe');
  assert.equal(await download.failure(), null);
  const downloaded = await readFile('.tmp/release018-downloaded.exe');
  assert.equal(downloaded.length, expected.bytes);
  assert.equal(createHash('sha256').update(downloaded).digest('hex'), expected.sha256);
  results.push({ name: 'Installer downloaded by clicking Production button matches local build bytes/SHA-256', passed: true, bytes: downloaded.length });

  stage = 'published evidence';
  const manifestResponse = await context.request.get(release.url.split('OpenGuardKids-Setup.exe')[0] + 'release-manifest.json');
  assert.equal(manifestResponse.status(), 200);
  const manifest = await manifestResponse.json();
  assert.equal(manifest.sha256, expected.sha256);
  assert.equal(manifest.publication.native_windows_acceptance, 'NOT VERIFIED');
  assert.equal(manifest.publication.exact_python_bytecode_verified, true);
  assert.equal(manifest.publication.child_ui.fresh_react_build, true);
  assert.deepEqual(runtimeErrors, []);
  results.push({ name: 'Published packaging evidence matches and browser has no runtime errors', passed: true });
} catch (error) {
  failure = { stage, type: error?.name || 'Error' };
} finally {
  await context.close();
  await browser.close();
  if (fixture) {
    try {
      assert.match(fixture.email, /^release018-[0-9a-f-]+@example\.test$/);
      const lookup = await fetch(`${cloud}/auth/v1/admin/users/${fixture.id}`, { headers: adminHeaders });
      assert.equal(lookup.status, 200);
      const user = await lookup.json();
      assert.equal(user.id, fixture.id);
      assert.equal(user.email, fixture.email);
      // Only this run's verified disposable actor. Children cascade on user deletion.
      const audit = await fetch(`${cloud}/rest/v1/audit_log?actor_id=eq.${fixture.id}`, { method: 'DELETE', headers: adminHeaders });
      assert.equal(audit.status, 204);
      const removal = await fetch(`${cloud}/auth/v1/admin/users/${fixture.id}`, { method: 'DELETE', headers: adminHeaders });
      assert.equal(removal.status, 200);
      const absent = await fetch(`${cloud}/auth/v1/admin/users/${fixture.id}`, { headers: adminHeaders });
      assert.equal(absent.status, 404);
      await unlink('.tmp/release018-fixture.json');
      cleanupPassed = true;
      results.push({ name: 'Only this run\'s disposable parent/child and audit data removed', passed: true });
    } catch (error) {
      failure ||= { stage: 'exact fixture cleanup', type: error?.name || 'Error' };
    }
  }
  const receipt = { checked_at: new Date().toISOString(), production_url: base, version: '0.1.8',
    url: expected.url, sha256: expected.sha256, bytes: expected.bytes, passed: !failure,
    results, failure, fixture_cleanup_passed: cleanupPassed, no_host_agent_tests: true,
    native_windows_acceptance: 'NOT VERIFIED' };
  await writeFile('docs/testing/agent-0.1.8-production-release-results.json', JSON.stringify(receipt, null, 2) + '\n');
  console.log(JSON.stringify({ passed: !failure, checks: results.length, failure, fixture_cleanup_passed: cleanupPassed }));
  if (failure) process.exitCode = 1;
}
