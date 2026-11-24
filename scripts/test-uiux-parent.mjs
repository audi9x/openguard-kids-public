import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { existsSync } from 'node:fs';
import { mkdir, writeFile } from 'node:fs/promises';

const baseURL = process.env.UI_BASE_URL || 'http://127.0.0.1:5180';
const executablePath = process.env.PLAYWRIGHT_EXECUTABLE_PATH || ['C:/Program Files/Google/Chrome/Application/chrome.exe', 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'].find(existsSync);
const browser = await chromium.launch({ headless: true, ...(executablePath ? { executablePath } : {}) });
const report = { checkedAt: new Date().toISOString(), target: baseURL, browser: browser.version(), scope: 'Real browser UI interactions. Live family/session GET responses are intercepted fixtures; no Cloud writes or device pairing performed.', checks: [], runtimeErrors: [], mutations: [] };
const routes = ['overview', 'apps', 'web-filter', 'reports', 'requests', 'remote', 'profile', 'device'];
const sizes = [{ width: 1440, height: 900 }, { width: 1536, height: 864 }, { width: 1920, height: 1080 }, { width: 393, height: 852 }];
const contexts = [];
async function pageFor(viewport) {
  const context = await browser.newContext({ viewport, reducedMotion: 'reduce' });
  contexts.push(context);
  const page = await context.newPage();
  page.setDefaultTimeout(9000);
  page.on('pageerror', error => report.runtimeErrors.push({ name: error.name, message: error.message }));
  page.on('request', request => {
    if (new URL(request.url()).pathname.startsWith('/api/') && request.method() !== 'GET') report.mutations.push({ path: new URL(request.url()).pathname, method: request.method() });
  });
  return { context, page };
}
async function stable(page) {
  await page.evaluate(async () => { await document.fonts.ready; await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))); });
}
async function geometry(page, viewport) {
  await stable(page);
  const dimensions = await page.evaluate(() => ({ width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight }));
  assert.ok(dimensions.width <= viewport.width && dimensions.height <= viewport.height, `Page overflow ${page.url()}: ${JSON.stringify(dimensions)} versus ${JSON.stringify(viewport)}`);
}
async function run(name, check) {
  try { await check(); report.checks.push({ name, passed: true }); console.log(`PASS ${name}`); }
  catch (error) { report.checks.push({ name, passed: false, error: error.message }); console.log(`FAIL ${name}: ${error.message.split('\n')[0]}`); }
}
async function demo(page) {
  await page.goto(`${baseURL}/login`);
  await page.getByRole('button', { name: 'Xem bản demo', exact: true }).click();
  await page.waitForURL('**/parent/overview');
  await page.getByRole('heading', { level: 1 }).waitFor();
}
function fixture(linked) {
  const parentId = '00000000-0000-4000-8000-000000000001';
  const childId = '00000000-0000-4000-8000-000000000002';
  const device = { id: '00000000-0000-4000-8000-000000000003', child_id: childId, name: 'Máy Windows kiểm thử', last_seen: new Date().toISOString(), online: true, used_seconds: 1800, effective_limit_seconds: 7200, policy_version: 1, desired_locked: false, locked: false, purge_generation: 0, purge_acked_generation: 0 };
  return {
    parent: { id: parentId, name: 'Minh', email: 'fixture@example.net' },
    children: [{ id: childId, name: 'An', age: 10, deleted_at: null, purge_generation: 0 }], devices: linked ? [device] : [], requests: [], commands: [],
    policies: [{ id: '00000000-0000-4000-8000-000000000004', child_id: childId, version: 1, created_at: new Date().toISOString(), document: {
      timezone: 'Asia/Ho_Chi_Minh', warningsMinutes: [5], graceSeconds: 0, offlineMaxDays: 3, expiryMode: 'fail-open', apps: [],
      time: { weekdayMinutes: 120, weekendMinutes: 180, weeklySlots: Array.from({ length: 7 }, () => Array(48).fill(true)) },
      web: { enabled: true, safeSearch: true, includeSubdomains: true, schoolDomains: [], approvedDomains: [], blockedCategories: ['games'], rules: [] },
    } }],
  };
}
async function mockLive(context, family) {
  // The browser receives an HttpOnly cookie fixture and a matching mocked
  // /auth/session response. No production credentials are read or created.
  await context.addCookies([{ name: 'ogk_session', value: 'ui-only-session-fixture', url: baseURL, httpOnly: true, secure: baseURL.startsWith('https:'), sameSite: 'Lax' }]);
  await context.route('**/api/**', route => {
    const request = route.request();
    const url = new URL(request.url());
    const json = (status, value) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(value) });
    if (request.method() !== 'GET') return json(405, { error: { code: 'ui_fixture_read_only', message: 'Read-only UI fixture' } });
    if (url.pathname === '/api/auth/session') return json(200, { user: { ...family.parent, role: 'parent' }, csrf_token: 'ui-only-csrf-fixture' });
    if (url.pathname === '/api/family') return json(200, family);
    if (url.pathname === '/api/audit') return json(200, { entries: [] });
    if (url.pathname === '/api/reports') return json(200, { child_id: family.children[0].id, period: url.searchParams.get('period'), total_seconds: 1800, blocked_count: 0, chart: [], apps: [], domains: [], events: [] });
    return json(404, { error: { code: 'unknown_ui_fixture_route', message: 'Unknown UI fixture route' } });
  });
}

try {
  for (const viewport of sizes) await run(`Demo login CTA and label work from all eight Parent routes at ${viewport.width}×${viewport.height}`, async () => {
    const { context, page } = await pageFor(viewport);
    await context.route('**/api/auth/session', route => route.fulfill({ status: 401, contentType: 'application/json', body: JSON.stringify({ error: { code: 'signed_out', message: 'Signed out UI fixture' } }) }));
    await demo(page);
    for (const route of routes) {
      await page.goto(`${baseURL}/parent/${route}`);
      await page.getByRole('heading', { level: 1 }).waitFor();
      const label = page.locator('.parent-demo-label');
      const login = page.getByRole('link', { name: 'Đăng nhập', exact: true });
      assert.equal(await label.isVisible(), true, `${route}: demo label must be visible`);
      assert.equal(await login.count(), 1, `${route}: one consistent login CTA`);
      const box = await login.boundingBox();
      assert.ok(box && box.height >= 39 && box.x >= 0 && box.x + box.width <= viewport.width && box.y + box.height <= viewport.height);
      await geometry(page, viewport);
      const before = await page.evaluate(() => localStorage.getItem('openguard-kids-demo-v2'));
      await login.click();
      await page.waitForURL('**/login');
      await page.getByLabel('Email', { exact: true }).waitFor();
      assert.equal(await page.evaluate(() => localStorage.getItem('openguard-kids-demo-v2')), before, 'Leaving demo may not delete its data');
      await page.getByRole('button', { name: 'Xem bản demo', exact: true }).click();
      await page.waitForURL('**/parent/overview');
    }
    if (viewport.width > 1000) {
      await page.getByRole('button', { name: 'Thu gọn thanh bên', exact: true }).click();
      assert.equal(await page.locator('.parent-demo-label').isVisible(), true);
      assert.equal(await page.getByRole('link', { name: 'Đăng nhập', exact: true }).isVisible(), true);
    }
    await context.close();
  });
  for (const viewport of sizes) await run(`Unlinked mock-live dashboard opens the existing family dialog directly at ${viewport.width}×${viewport.height}`, async () => {
    const { context, page } = await pageFor(viewport);
    await mockLive(context, fixture(false));
    await page.goto(`${baseURL}/parent/overview`);
    await page.getByRole('heading', { name: 'Chưa kết nối thiết bị', exact: true }).waitFor();
    assert.equal(await page.locator('.overview-gauge').count(), 0, 'An unlinked device must not present fabricated usage');
    assert.equal(await page.locator('.parent-demo-label').count(), 0);
    const cta = page.getByRole('button', { name: 'Kết nối thiết bị', exact: true });
    await cta.waitFor();
    await geometry(page, viewport);
    await page.screenshot({ path: `.tmp/uiux-parent-unlinked-${viewport.width}.png` });
    await cta.click();
    const dialog = page.getByRole('dialog', { name: 'Gia đình và thiết bị', exact: true });
    await dialog.waitFor();
    assert.equal(await page.getByRole('dialog', { name: 'Gia đình và thiết bị', exact: true }).count(), 1);
    await dialog.getByRole('heading', { name: '1. Tải ứng dụng Windows', exact: true }).waitFor();
    await dialog.getByRole('heading', { name: 'Ghép thiết bị Windows', exact: true }).waitFor();
    await dialog.getByLabel('Tên thiết bị mới', { exact: true }).fill('Máy của con');
    await dialog.getByLabel('Tên thiết bị mới', { exact: true }).press('Tab');
    assert.equal(await dialog.getByRole('button', { name: 'Tạo mã ghép', exact: true }).isVisible(), true);
    await dialog.getByRole('button', { name: 'Đóng quản lý gia đình', exact: true }).click();
    await dialog.waitFor({ state: 'hidden' });
    assert.equal(await cta.isVisible(), true);
    await context.close();
  });
  for (const viewport of sizes) await run(`Linked mock-live dashboard preserves its device status at ${viewport.width}×${viewport.height}`, async () => {
    const { context, page } = await pageFor(viewport);
    await mockLive(context, fixture(true));
    await page.goto(`${baseURL}/parent/overview`);
    await page.getByRole('heading', { name: 'Máy Windows kiểm thử', exact: true }).waitFor();
    assert.equal(await page.getByRole('button', { name: 'Kết nối thiết bị', exact: true }).count(), 0);
    assert.equal(await page.locator('.overview-gauge').count(), 1);
    assert.equal(await page.getByTestId('remaining-time').textContent(), '1 giờ 30 phút');
    await geometry(page, viewport);
    await context.close();
  });
} finally {
  for (const context of contexts) await context.close().catch(() => undefined);
  await browser.close();
  await mkdir('docs/testing', { recursive: true });
  report.passed = report.checks.filter(row => row.passed).length;
  report.failed = report.checks.filter(row => !row.passed).length;
  await writeFile('docs/testing/uiux-parent-results.json', JSON.stringify(report, null, 2));
}
assert.equal(report.failed, 0);
assert.equal(report.runtimeErrors.length, 0);
assert.equal(report.mutations.length, 0, 'UI-only tests may not make a state-changing API request');
