import assert from 'node:assert/strict';
import { createHash, randomBytes, randomUUID } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';
import { chromium } from 'playwright';

// One disposable family verifies the actual production download control.
// Passwords, cookies, CSRF tokens and API keys are never persisted or logged.
const base = 'https://mmt-ogk.vercel.app';
const expected = 'd308832f5a961167273595de6525cebc943056cb394a927ecab94abea672a231';
const results = [];
const email = `release017-${randomUUID()}@example.test`;
const password = randomBytes(20).toString('base64url');
const browser = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe', chromiumSandbox: true });
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, acceptDownloads: true });
const page = await context.newPage();
page.setDefaultTimeout(25000);
let stage = 'metadata';
let failure;
let fixtureCreated = false;
try {
  const response = await context.request.get(base + '/agent-release.json');
  assert.equal(response.status(), 200);
  const release = await response.json();
  assert.equal(release.version, '0.1.7');
  assert.equal(release.sha256, expected);
  assert.equal(release.code_signing, 'unsigned');
  assert.equal(new URL(release.url).pathname, '/storage/v1/object/public/agent-releases/0.1.7/d308832f5a96/OpenGuardKids-Setup.exe');
  results.push({ name: 'Production release metadata', passed: true });
  stage = 'disposable registration';
  await page.goto(base + '/login', { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: 'Tạo tài khoản mới', exact: true }).click();
  await page.getByLabel('Tên phụ huynh', { exact: true }).fill('Kiểm thử phát hành');
  await page.getByLabel('Email', { exact: true }).fill(email);
  await page.getByLabel('Mật khẩu', { exact: true }).fill(password);
  const registration = page.waitForResponse(r => new URL(r.url()).pathname === '/api/auth/register' && r.request().method() === 'POST');
  await page.getByRole('button', { name: 'Tạo tài khoản', exact: true }).click();
  const createdResponse = await registration;
  assert.ok(createdResponse.ok(), 'Registration rejected');
  const created = await createdResponse.json();
  assert.match(created.user.id, /^[0-9a-f-]{36}$/);
  const cleanup = `BEGIN; DELETE FROM public.audit_log WHERE actor_id = '${created.user.id}'::uuid AND EXISTS (SELECT 1 FROM auth.users WHERE id = '${created.user.id}'::uuid AND email = '${email}'); WITH removed AS (DELETE FROM auth.users WHERE id = '${created.user.id}'::uuid AND email = '${email}' RETURNING id) SELECT count(*) AS removed_release_fixture FROM removed; COMMIT;`;
  await writeFile('.tmp/release017-cleanup.sql', cleanup);
  await writeFile('.tmp/release017-fixture.json', JSON.stringify({ id: created.user.id, email, created_at: new Date().toISOString(), secrets_persisted: false }, null, 2));
  fixtureCreated = true;
  stage = 'disposable child';
  await page.getByRole('heading', { name: 'Gia đình của bạn', exact: true }).waitFor();
  await page.getByLabel('Tên của trẻ', { exact: true }).fill('Hồ sơ kiểm thử tải');
  await page.getByRole('button', { name: 'Tạo hồ sơ', exact: true }).click();
  await page.getByRole('heading', { level: 1 }).filter({ hasText: 'Chào' }).waitFor();
  stage = 'production button';
  await page.goto(base + '/parent/profile', { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: 'Gia đình và thiết bị', exact: true }).click();
  const section = page.getByRole('region', { name: 'Cài đặt OpenGuard Kids trên Windows', exact: true });
  await section.getByText('Phiên bản 0.1.7', { exact: false }).waitFor();
  assert.ok((await section.innerText()).includes('Chưa ký mã'));
  const link = section.getByRole('link', { name: 'Tải OpenGuard Kids cho Windows', exact: true });
  assert.equal(await link.getAttribute('href'), release.url);
  await section.screenshot({ path: 'ui-review/agent-0.1.7-production-download.png' });
  results.push({ name: 'Actual authenticated Parent download link, version and unsigned notice', passed: true });
  stage = 'browser download';
  const downloadPromise = page.waitForEvent('download', { timeout: 90000 });
  await link.click();
  const download = await downloadPromise;
  await download.saveAs('.tmp/release017-downloaded.exe');
  assert.equal(await download.failure(), null);
  const bytes = await readFile('.tmp/release017-downloaded.exe');
  assert.equal(bytes.length, 16700779);
  assert.equal(createHash('sha256').update(bytes).digest('hex'), expected);
  results.push({ name: 'Actual browser download bytes and SHA-256 match frozen installer', passed: true, bytes: bytes.length, sha256: expected });
  stage = 'public manifest';
  const manifestResponse = await context.request.get(release.url.split('OpenGuardKids-Setup.exe')[0] + 'release-manifest.json');
  assert.equal(manifestResponse.status(), 200);
  const manifest = await manifestResponse.json();
  assert.equal(manifest.sha256, expected);
  assert.equal(manifest.publication.native_windows_acceptance, 'NOT VERIFIED');
  assert.equal(manifest.publication.child_ui.fresh_react_build, true);
  results.push({ name: 'Public manifest records fresh Child UI and unverified native Windows acceptance', passed: true });
  stage = 'previous release preservation';
  const previous = await context.request.get('https://ihwddyjjivdeaztlhpvx.supabase.co/storage/v1/object/public/agent-releases/0.1.6/d3a07a06b70e/OpenGuardKids-Setup.exe');
  assert.equal(previous.status(), 200);
  const oldBytes = await previous.body();
  assert.equal(createHash('sha256').update(oldBytes).digest('hex'), 'd3a07a06b70e88165c3b3a95010c5a72ec44060fbe7ab59e44e9497534a0c06c');
  results.push({ name: 'Prior public 0.1.6 installer preserved with original SHA-256', passed: true });
} catch (error) {
  // Do not print exception text: browser errors can contain sensitive form data.
  failure = { stage, type: error?.name || 'Error' };
} finally {
  await context.close();
  await browser.close();
  const receipt = { checked_at: new Date().toISOString(), production_url: base, version: '0.1.7', sha256: expected, code_signing: 'unsigned', results, passed: !failure, failure, fixture_cleanup_required: fixtureCreated, deployment_id: 'dpl_51aoadKjbeUMHCPmp59wnVxNmQ4V', no_host_agent_tests: true };
  await writeFile('docs/testing/agent-0.1.7-production-release-results.json', JSON.stringify(receipt, null, 2));
  console.log(JSON.stringify({ passed: !failure, results: results.length, failure, fixture_cleanup_required: fixtureCreated }));
  if (failure) process.exitCode = 1;
}

