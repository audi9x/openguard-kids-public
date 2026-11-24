// Verify the real release button on the existing production deployment.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';
import { chromium } from 'playwright';

assert.equal(process.argv[2], '--authorize-agent-lab');
const credentials = JSON.parse(await readFile('.tmp/agent-cloud-credentials.json', 'utf8'));
const release = JSON.parse(await readFile('public/agent-release.json', 'utf8'));
const origin = 'https://mmt-ogk.vercel.app';
assert.equal(credentials.UI_BASE_URL, origin);
const results = [];
const errors = [];
const network = [];
const browser = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe', chromiumSandbox: true });
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce', acceptDownloads: true });
const page = await context.newPage();
page.setDefaultTimeout(20000);
page.on('pageerror', error => errors.push(error.name));
page.on('request', request => { if (['localhost', '127.0.0.1', '[::1]'].includes(new URL(request.url()).hostname)) errors.push('Production requested loopback'); });
page.on('response', response => { const url = new URL(response.url()); if (url.origin === origin && (url.pathname.startsWith('/api/') || url.pathname === '/agent-release.json')) network.push({ path: url.pathname, status: response.status() }); });
async function geometry(dialog, width, height) {
  await page.evaluate(async () => { await document.fonts.ready; await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))); });
  const box = await dialog.boundingBox();
  assert.ok(box && box.x >= -1 && box.y >= -1 && box.x + box.width <= width + 1 && box.y + box.height <= height + 1);
  const size = await page.evaluate(() => ({ width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight }));
  assert.ok(size.width <= width && size.height <= height);
}
try {
  const meta = await context.request.get(origin + '/agent-release.json');
  assert.equal(meta.status(), 200);
  assert.deepEqual(await meta.json(), release);
  results.push({ name: 'Production serves the exact lab-tested release metadata', passed: true });
  await page.goto(origin + '/login');
  await page.getByLabel('Email', { exact: true }).fill(credentials.test_email);
  await page.getByLabel('Mật khẩu', { exact: true }).fill(credentials.test_password);
  const login = page.waitForResponse(response => new URL(response.url()).pathname === '/api/auth/login' && response.request().method() === 'POST');
  await page.getByRole('button', { name: 'Đăng nhập', exact: true }).click();
  assert.equal((await login).status(), 200);
  await page.goto(origin + '/parent/profile');
  await page.getByRole('button', { name: 'Gia đình và thiết bị', exact: true }).click();
  let dialog = page.getByRole('dialog', { name: 'Gia đình và thiết bị', exact: true });
  await dialog.waitFor();
  const link = dialog.getByRole('link', { name: 'Tải OpenGuard Kids cho Windows', exact: true });
  await link.waitFor();
  assert.equal(await link.getAttribute('href'), release.url);
  await dialog.getByText(release.validation_note, { exact: true }).waitFor();
  await geometry(dialog, 1440, 900);
  results.push({ name: 'Authenticated desktop device dialog shows real download, unsigned notice and lab acceptance limits', passed: true });
  const downloaded = page.waitForEvent('download');
  await link.click();
  const download = await downloaded;
  assert.equal(await download.failure(), null);
  assert.equal(download.suggestedFilename(), 'OpenGuardKids-Setup.exe');
  const bytes = await readFile(await download.path());
  assert.equal(bytes.length, release.bytes);
  assert.equal(createHash('sha256').update(bytes).digest('hex'), release.sha256);
  await download.delete();
  results.push({ name: 'Real Parent button downloads exact tested EXE; browser SHA-256 and size match', passed: true });
  await page.reload();
  await page.getByRole('button', { name: 'Gia đình và thiết bị', exact: true }).click();
  dialog = page.getByRole('dialog', { name: 'Gia đình và thiết bị', exact: true });
  await dialog.waitFor();
  const cookies = await context.cookies(origin);
  const session = cookies.find(cookie => cookie.name === 'ogk_session');
  assert.ok(session?.httpOnly && session.secure && session.sameSite === 'Lax');
  results.push({ name: 'Parent session survives reload with HttpOnly Secure Lax cookie', passed: true });
  await page.setViewportSize({ width: 393, height: 852 });
  await geometry(dialog, 393, 852);
  await dialog.getByRole('link', { name: 'Tải OpenGuard Kids cho Windows', exact: true }).scrollIntoViewIfNeeded();
  results.push({ name: 'Existing mobile dialog fits 393x852 and download remains reachable', passed: true });
  assert.equal(errors.length, 0);
  assert.ok(network.every(row => row.status < 400));
  results.push({ name: 'No React runtime errors, loopback calls or failed observed API/metadata responses', passed: true });
} catch (error) {
  results.push({ name: 'Production Agent integration', passed: false, error_type: error.name });
} finally {
  await browser.close();
  await writeFile('docs/testing/agent-production-results.json', JSON.stringify({ checked_at: new Date().toISOString(), target: origin, results, errors, network }, null, 2));
}
console.log('Production Agent integration: ' + results.filter(row => row.passed).length + '/' + results.length + ' checks passed.');
process.exitCode = results.every(row => row.passed) ? 0 : 1;
