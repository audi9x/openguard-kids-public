// Real installed local bridge + real browser. No HTTP routes or synthetic data.
import assert from 'node:assert/strict';
import { readFile, writeFile } from 'node:fs/promises';
import { chromium } from 'playwright';

const version = process.argv[2];
assert.match(version || '', /^\d+\.\d+\.\d+$/);
const suffix = process.argv[3] || '';
assert.match(suffix, /^[a-z0-9-]*$/);
const native = JSON.parse(await readFile(`docs/testing/agent-${version}-native-open-results.json`, 'utf8'));
assert.equal(native.installed_version, version + '.0');
assert.equal(native.hosts.length, 1);
assert.ok(native.hosts[0].admin_group_member && !native.hosts[0].elevated && native.hosts[0].primary_session_owner);
assert.equal(native.bridge_origins.length, 1);
const origin = native.bridge_origins[0];
assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
const report = { checked_at: new Date().toISOString(), version, scope: 'Actual installed Windows viewer bridge and bundled React rendered in real sandboxed Chrome; native app window/Tray input acceptance recorded separately', checks: [], errors: [] };
const browser = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe', chromiumSandbox: true });
try {
  const context = await browser.newContext({ viewport: { width: 480, height: 600 }, reducedMotion: 'reduce' });
  const session = await context.request.get(origin + '/bridge/session');
  assert.equal(session.status(), 200);
  const capability = await session.json();
  assert.equal(capability.mode, 'viewer');
  assert.equal(capability.agent.version, version);
  assert.equal(capability.agent.service_state, 'stopped');
  assert.equal(capability.agent.paired, false);
  assert.equal(capability.agent.can_pair, false);
  assert.deepEqual(Object.keys(capability.agent).sort(), ['version', 'service_state', 'paired', 'can_pair', 'reason', 'message'].sort());
  report.checks.push({ name: 'Actual filtered Admin receives sanitized viewer status only, Service stopped/unpaired', passed: true });
  const cookies = await context.cookies(origin);
  const cookie = cookies.find(row => row.name === 'ogk_child');
  assert.ok(cookie?.httpOnly && cookie.sameSite === 'Strict');
  for (const endpoint of ['rules', 'reports', 'audit', 'requests']) {
    const denied = await context.request.get(origin + '/bridge/' + endpoint);
    assert.equal(denied.status(), 403);
  }
  const denied = await context.request.post(origin + '/bridge/requests', { headers: { Origin: origin, 'X-CSRF-Token': capability.csrf_token }, data: { kind: 'time', minutes: 15 } });
  assert.equal(denied.status(), 403);
  report.checks.push({ name: 'Real viewer cannot read child routes or submit request even with valid local cookie/CSRF', passed: true });
  const html = await context.request.get(origin + '/child?agent=1');
  const source = await html.text();
  assert.match(source, /<meta name="google" content="notranslate">/);
  assert.match(source, /<html[^>]*translate="no"/);
  assert.ok(source.indexOf('content="notranslate"') < source.indexOf('<script'));
  report.checks.push({ name: 'Actual installed initial HTML has no-translate hints before scripts', passed: true });
  const page = await context.newPage();
  const requests = [];
  page.on('pageerror', error => report.errors.push(error.name));
  page.on('request', request => requests.push(request.url()));
  await page.goto(origin + '/child?agent=1');
  await page.getByRole('region', { name: 'Trạng thái OpenGuard Kids' }).waitFor();
  await page.getByText(version, { exact: true }).waitFor();
  await page.getByText('Đang dừng', { exact: true }).waitFor();
  await page.getByText('Chưa ghép đôi', { exact: true }).waitFor();
  assert.equal(await page.getByRole('combobox').count(), 0);
  assert.equal(await page.getByRole('button', { name: 'Nhập mã ghép đôi', exact: true }).count(), 0);
  await page.getByRole('button', { name: 'Cập nhật trạng thái', exact: true }).click();
  await page.getByText(version, { exact: true }).waitFor();
  await page.evaluate(async () => { await document.fonts.ready; });
  const size = await page.evaluate(() => ({ width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight }));
  assert.ok(size.width <= 480 && size.height <= 600);
  assert.equal(report.errors.length, 0);
  report.network = requests.map(url => { const value = new URL(url); return { protocol: value.protocol, origin: value.origin, path: value.origin === origin ? value.pathname : '[external/inline endpoint redacted]' }; });
  const external = [...new Set(requests.map(url => new URL(url)).filter(value => ['http:', 'https:'].includes(value.protocol) && value.origin !== origin).map(value => value.origin))];
  report.environment_security_software_origins = external.filter(value => new URL(value).hostname === 'gc.kis.v2.scr.kaspersky-labs.com');
  report.environment_note = 'Kaspersky injection is observed separately; antivirus/browser protection settings were not changed. This does not claim zero third-party browser traffic.';
  assert.ok(external.every(value => new URL(value).hostname === 'gc.kis.v2.scr.kaspersky-labs.com'));
  assert.ok(!requests.some(url => new URL(url).origin === origin && new URL(url).pathname.startsWith('/api/')), 'Installed Child must not probe the Parent web API');
  report.checks.push({ name: 'Installed React renders actual status without Demo/private data, overflow, runtime errors or Parent web API probe', passed: true });
  await page.screenshot({ path: `ui-review/agent-${version}-installed-viewer.png` });
  report.screenshot = `ui-review/agent-${version}-installed-viewer.png`;
  report.native_translate_popup_absence = 'Verify with native HWND observation/user, not this page DOM';
  await context.close();
} catch (error) { report.checks.push({ name: 'Installed viewer real acceptance', passed: false, error: error.message }); }
finally {
  await browser.close();
  await writeFile(`docs/testing/agent-${version}-installed-viewer${suffix ? '-' + suffix : ''}-results.json`, JSON.stringify(report, null, 2));
}
console.log(JSON.stringify(report));
process.exitCode = report.checks.every(row => row.passed) ? 0 : 1;
