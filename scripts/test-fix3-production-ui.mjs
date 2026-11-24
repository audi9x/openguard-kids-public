import assert from 'node:assert/strict';
import { readFile, writeFile } from 'node:fs/promises';
import { randomUUID } from 'node:crypto';
import { chromium } from 'playwright';
assert.equal(process.argv[2], '--authorize-fix3-production');
const origin = 'https://mmt-ogk.vercel.app';
const fixture = JSON.parse(await readFile('.tmp/fix3-browser-fixture.json', 'utf8'));
const [a, b] = fixture.parents;
assert.ok(a.id && b.id && b.child);
const browser = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe', chromiumSandbox: true });
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce', acceptDownloads: true });
const page = await context.newPage();
page.setDefaultTimeout(20000);
const results = [], errors = [];
let writes = 0, sentBody = '';
page.on('pageerror', error => errors.push(error.name));
page.on('request', request => {
  const url = new URL(request.url());
  if (url.hostname === '127.0.0.1' || url.hostname === 'localhost') errors.push('Production loopback request');
  if (url.origin === origin && url.pathname === '/api/policy' && request.method() === 'POST') { writes++; sentBody = request.postData(); }
});
const family = async () => page.evaluate(async () => { const response = await fetch('/api/family'); if (!response.ok) throw new Error('Family response failed'); return response.json(); });
const geometry = async (width, height) => {
  await page.evaluate(async () => { await document.fonts.ready; await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))); });
  const size = await page.evaluate(() => ({ width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight }));
  assert.ok(size.width <= width && size.height <= height, `Overflow ${new URL(page.url()).pathname}: ${JSON.stringify(size)} versus ${width}x${height}`);
  const dialog = page.locator('[role="dialog"][aria-modal="true"]');
  if (await dialog.count()) {
    const box = await dialog.boundingBox();
    assert.ok(box && box.x >= -1 && box.y >= -1 && box.x + box.width <= width + 1 && box.y + box.height <= height + 1);
  }
};
try {
  await page.goto(origin + '/login');
  await page.getByLabel('Email', { exact: true }).fill(a.email);
  await page.getByLabel('Mật khẩu', { exact: true }).fill(a.password);
  let locked = page.waitForResponse(response => new URL(response.url()).pathname === '/api/auth/login' && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Đăng nhập', exact: true }).click();
  const firstResponse = await locked;
  if (firstResponse.status() === 200) {
    const initial = JSON.parse(await readFile('docs/testing/fix3-production-api-results.json', 'utf8'));
    const elapsed = (Date.now() - Date.parse(initial.checked_at)) / 1000;
    assert.ok(elapsed >= 900, 'Unexpected successful login before the original production test lock expired');
    results.push({ name: 'Original real Production lock expires naturally after at least fifteen minutes; correct password succeeds', passed: true, elapsed_since_initial_test_seconds: Math.round(elapsed) });
    await page.waitForURL('**/parent/overview');
    // Re-lock only this disposable account to verify the new UI countdown.
    for (let index = 0; index < 5; index++) {
      const response = await context.request.post(origin + '/api/auth/login', { headers: { Origin: origin }, data: { email: a.email, password: 'WrongFixturePassword123!' } });
      assert.equal(response.status(), index === 4 ? 429 : 401);
      if (index === 4) assert.equal((await response.json()).error.retry_after_seconds, 900);
    }
    await context.clearCookies();
    await page.goto(origin + '/login');
    await page.getByLabel('Email', { exact: true }).fill(a.email);
    await page.getByLabel('Mật khẩu', { exact: true }).fill(a.password);
    locked = page.waitForResponse(response => new URL(response.url()).pathname === '/api/auth/login' && response.request().method() === 'POST');
    await page.getByRole('button', { name: 'Đăng nhập', exact: true }).click();
    assert.equal((await locked).status(), 429);
  } else assert.equal(firstResponse.status(), 429);
  await page.getByRole('status').filter({ hasText: 'Vui lòng thử lại sau' }).waitFor();
  assert.ok(await page.getByRole('button', { name: 'Đăng nhập', exact: true }).isDisabled());
  results.push({ name: 'Actual Production lock displays generic error/countdown and rejects correct password', passed: true });
  await page.getByLabel('Email', { exact: true }).fill(b.email);
  await page.getByLabel('Mật khẩu', { exact: true }).fill(b.password);
  const login = page.waitForResponse(response => new URL(response.url()).pathname === '/api/auth/login' && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Đăng nhập', exact: true }).click();
  assert.equal((await login).status(), 200);
  await page.goto(origin + '/parent/web-filter');
  await page.getByRole('button', { name: 'Import danh sách', exact: true }).waitFor();
  const session = (await context.cookies(origin)).find(row => row.name === 'ogk_session');
  assert.ok(session?.httpOnly && session.secure && session.sameSite === 'Lax');
  results.push({ name: 'Independent Parent logs in through UI with existing secure cookie/session flow', passed: true });
  const before = (await family()).policies.find(row => row.child_id === b.child);
  const importRun = randomUUID().slice(0, 8);
  const first = `csv-${importRun}.example.org`, second = `second-${importRun}.example.org`;
  await page.getByRole('button', { name: 'Import danh sách', exact: true }).click();
  let dialog = page.getByRole('dialog', { name: 'Import danh sách website', exact: true });
  await dialog.locator('input[type=file]').setInputFiles({ name: 'domains.csv', mimeType: 'text/csv', buffer: Buffer.from(`domain\n HTTPS://${first.toUpperCase()}/private-fragment?tracking=fixture \n${first}\n${second}\nbad domain\ntongdai111.vn\n`) });
  await dialog.getByRole('button', { name: 'Xem trước', exact: true }).click();
  await dialog.getByLabel('Xem trước danh sách website').waitFor();
  const counts = await dialog.locator('.website-import-counts > div').evaluateAll(nodes => Object.fromEntries(nodes.map(node => [node.querySelector('dt').textContent, Number(node.querySelector('dd').textContent)])));
  assert.deepEqual(counts, { 'Hợp lệ': 2, 'Trùng': 1, 'Không hợp lệ': 1, 'Miễn chặn': 1 });
  assert.equal(writes, 0);
  assert.equal((await family()).policies.find(row => row.child_id === b.child).version, before.version);
  await geometry(1440, 900);
  results.push({ name: 'Actual CSV preview classifies valid/duplicate/invalid/protected rows without writing', passed: true });
  let save = page.waitForResponse(response => new URL(response.url()).pathname === '/api/policy' && response.request().method() === 'POST');
  await dialog.getByRole('button', { name: 'Xác nhận thêm vào bộ lọc', exact: true }).click();
  assert.equal((await save).status(), 200);
  await dialog.waitFor({ state: 'hidden' });
  assert.equal(writes, 1);
  assert.ok(!sentBody.includes('private-fragment') && !sentBody.includes('tracking=fixture'));
  let current = (await family()).policies.find(row => row.child_id === b.child);
  assert.equal(current.version, before.version + 1);
  assert.equal(current.document.web.rules.length, before.document.web.rules.length + 2);
  results.push({ name: 'CSV confirm writes one atomic real policy version; URL paths are never sent', passed: true });
  await page.setViewportSize({ width: 393, height: 852 });
  await geometry(393, 852);
  await page.getByRole('button', { name: 'Import danh sách', exact: true }).click();
  dialog = page.getByRole('dialog', { name: 'Import danh sách website', exact: true });
  const third = `txt-${importRun}.example.org`;
  await dialog.locator('input[type=file]').setInputFiles({ name: 'domains.txt', mimeType: 'text/plain', buffer: Buffer.from(`${first}\n${third}\n`) });
  await dialog.getByRole('button', { name: 'Xem trước', exact: true }).click();
  await dialog.getByLabel('Xem trước danh sách website').waitFor();
  await geometry(393, 852);
  save = page.waitForResponse(response => new URL(response.url()).pathname === '/api/policy' && response.request().method() === 'POST');
  await dialog.getByRole('button', { name: 'Xác nhận thêm vào bộ lọc', exact: true }).click();
  assert.equal((await save).status(), 200);
  await dialog.waitFor({ state: 'hidden' });
  current = (await family()).policies.find(row => row.child_id === b.child);
  assert.equal(current.version, before.version + 2);
  assert.equal(current.document.web.rules.length, before.document.web.rules.length + 3);
  results.push({ name: 'TXT import works on mobile, excludes existing duplicate and increments the real policy version once', passed: true });
  const downloaded = page.waitForEvent('download');
  await page.getByRole('button', { name: 'Tải file mẫu', exact: true }).click();
  const download = await downloaded;
  assert.equal(await download.failure(), null);
  assert.ok((await readFile(await download.path(), 'utf8')).includes('domain\nfacebook.com\ntiktok.com\nyoutube.com'));
  await download.delete();
  results.push({ name: 'Production CSV template downloads the documented one-column format', passed: true });
  await page.reload();
  await page.getByRole('button', { name: 'Import danh sách', exact: true }).waitFor();
  await geometry(393, 852);
  assert.equal(errors.length, 0);
  results.push({ name: 'Production SPA/session reload, responsive layout and runtime smoke pass', passed: true });
} catch (error) {
  await page.screenshot({ path: '.tmp/fix3-prod-ui-error.png' });
  results.push({ name: 'Production UI acceptance', passed: false, error_type: error.name, message: String(error.message).slice(0, 400) });
}
finally {
  await browser.close();
  await writeFile('docs/testing/fix3-production-ui-results.json', JSON.stringify({ checked_at: new Date().toISOString(), target: origin, results, errors, real_policy_writes: writes }, null, 2));
}
console.log('Fix3 Production UI: ' + results.filter(row => row.passed).length + '/' + results.length);
process.exitCode = results.every(row => row.passed) ? 0 : 1;
