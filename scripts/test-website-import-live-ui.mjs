import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { existsSync } from 'node:fs';
import { mkdir, writeFile } from 'node:fs/promises';

// These are deliberately intercepted wire-response tests of the real React
// adapter. They do not claim that a database, ownership or Agent test passed.
const baseURL = process.env.UI_BASE_URL || 'http://127.0.0.1:5180';
const executablePath = process.env.PLAYWRIGHT_EXECUTABLE_PATH || ['C:/Program Files/Google/Chrome/Application/chrome.exe', 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'].find(existsSync);
const browser = await chromium.launch({ headless: true, ...(executablePath ? { executablePath } : {}) });
const report = { checkedAt: new Date().toISOString(), scope: 'React adapter with fully intercepted mock HTTP responses; no backend acceptance', browser: browser.version(), checks: [], runtimeErrors: [] };
const childId = '00000000-0000-4000-8000-000000000002';
const now = new Date().toISOString();

async function setup(responseMode) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
  await context.addInitScript(() => localStorage.setItem('openguard-kids-data-mode', 'live'));
  const page = await context.newPage();
  page.setDefaultTimeout(7000);
  page.on('pageerror', error => report.runtimeErrors.push(error.message));
  const longHosts = responseMode === 'long-hosts';
  let mode = longHosts ? 'success' : responseMode;
  let refreshFailed = false;
  const writes = [];
  const family = {
    parent: { id: '00000000-0000-4000-8000-000000000001', name: 'Phụ huynh mock', email: 'mock@example.net' },
    children: [{ id: childId, name: 'Trẻ mock', age: 10, deleted_at: null, purge_generation: 0 }],
    devices: [], requests: [], commands: [],
    policies: [{ id: '00000000-0000-4000-8000-000000000003', child_id: childId, version: 5, created_at: now, document: {
      timezone: 'Asia/Ho_Chi_Minh', warningsMinutes: [5], graceSeconds: 0, offlineMaxDays: 3, expiryMode: 'fail-open', apps: [],
      time: { weekdayMinutes: 120, weekendMinutes: 180, weeklySlots: Array.from({ length: 7 }, () => Array(48).fill(true)) },
      web: { enabled: true, safeSearch: true, includeSubdomains: true, schoolDomains: ['school.edu.vn'], approvedDomains: ['approved.example.net'], blockedCategories: ['games'], rules: longHosts
        ? Array.from({ length: 4 }, (_, index) => ({ hostname: `existing-${index}.example.net`, enabled: false }))
        : [{ hostname: 'existing.example.net', enabled: false }] },
    } }],
  };
  const json = (route, status, body) => route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(body) });
  await context.route('**/api/**', async route => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    if (path === '/api/auth/session') return json(route, 200, { user: { ...family.parent, role: 'parent' }, csrf_token: 'mock-csrf' });
    if (path === '/api/family') return refreshFailed ? json(route, 503, { error: { code: 'mock_refresh_failure', message: 'Kiểm thử: chưa tải lại được dữ liệu.' } }) : json(route, 200, family);
    if (path === '/api/audit') return json(route, 200, { entries: [] });
    if (path === '/api/reports') return json(route, 200, { child_id: childId, period: url.searchParams.get('period'), total_seconds: 0, blocked_count: 0, chart: [], apps: [], domains: [], events: [] });
    if (path === '/api/policy' && request.method() === 'POST') {
      const body = request.postDataJSON();
      writes.push(body);
      assert.equal(request.headers()['x-csrf-token'], 'mock-csrf');
      if (mode === 'error') return json(route, 500, { error: { code: 'mock_save_failure', message: 'Kiểm thử: máy chủ chưa lưu danh sách.' } });
      if (mode === 'lost') return route.abort('connectionreset');
      if (mode === 'conflict') {
        family.policies[0].version++;
        family.policies[0].document.web.rules.push({ hostname: 'external.example.net', enabled: true });
        mode = 'success';
        return json(route, 409, { error: { code: 'policy_conflict', message: 'Quy tắc đã thay đổi ở nơi khác.' } });
      }
      const saved = { ...family.policies[0], version: body.expected_version + 1, document: structuredClone(body.document) };
      if (mode === 'partial') saved.document.web.rules.shift();
      else if (mode === 'dropped-old') saved.document.web.rules = saved.document.web.rules.filter(row => row.hostname !== 'existing.example.net');
      else family.policies[0] = saved;
      if (mode === 'refresh-failure') refreshFailed = true;
      return json(route, 200, { policy: saved });
    }
    return json(route, 500, { error: { code: 'unexpected_mock_request', message: 'Unexpected mock route' } });
  });
  await page.goto(`${baseURL}/parent/web-filter`);
  await page.getByRole('heading', { name: 'Lọc web', exact: true }).waitFor();
  const dialog = page.getByRole('dialog', { name: 'Import danh sách website', exact: true });
  await page.getByRole('button', { name: 'Import danh sách', exact: true }).click();
  await dialog.getByLabel('Chọn file CSV hoặc TXT', { exact: true }).setInputFiles({ name: 'live.txt', mimeType: 'text/plain', buffer: Buffer.from(longHosts
    ? 'https://SECOND-C93AEE74.example.org/private?q=do-not-store\nthird-long-domain-name-c93aee74.example.org\napproved.example.net\nclass.school.edu.vn\n'
    : 'https://NEW-A.example.net/private?q=do-not-store\nnew-b.example.net\napproved.example.net\nclass.school.edu.vn\n') });
  await dialog.getByRole('button', { name: 'Xem trước', exact: true }).click();
  await dialog.getByRole('region', { name: 'Xem trước danh sách website' }).waitFor();
  assert.deepEqual(await dialog.locator('.website-import-counts dd').allTextContents(), ['2', '0', '0', '2']);
  assert.equal(writes.length, 0, 'Preview may not issue a policy write');
  return { context, page, dialog, writes, family, confirm: () => dialog.getByRole('button', { name: 'Xác nhận thêm vào bộ lọc', exact: true }).click() };
}
async function run(name, mode, check) {
  let fixture;
  try { fixture = await setup(mode); await check(fixture); report.checks.push({ name, passed: true }); console.log(`PASS ${name}`); }
  catch (error) { report.checks.push({ name, passed: false, error: error.message }); console.log(`FAIL ${name}: ${error.message.split('\n')[0]}`); }
  finally { await fixture?.context.close(); }
}

try {
  await run('Mock live success sends one complete policy with expected version and preserved exemptions', 'success', async ({ page, dialog, writes, family, confirm }) => {
    await confirm(); await dialog.waitFor({ state: 'hidden' });
    assert.equal(writes.length, 1);
    assert.equal(writes[0].child_id, childId);
    assert.equal(writes[0].expected_version, 5);
    assert.deepEqual(writes[0].document.web.rules.map(row => row.hostname), ['new-a.example.net', 'new-b.example.net', 'existing.example.net']);
    assert.deepEqual(writes[0].document.web.schoolDomains, ['school.edu.vn']);
    assert.deepEqual(writes[0].document.web.approvedDomains, ['approved.example.net']);
    assert.equal(family.policies[0].version, 6);
    await page.getByRole('heading', { name: 'new-a.example.net', exact: true }).waitFor();
    assert.equal(await page.evaluate(() => localStorage.getItem('openguard-kids-demo-v2')), null, 'Live save may not fabricate demo state');
  });
  await run('Mock live HTTP save failure keeps preview open with no success or local fallback', 'error', async ({ page, dialog, writes, family, confirm }) => {
    await confirm(); await dialog.getByRole('alert').filter({ hasText: 'máy chủ chưa lưu' }).waitFor();
    assert.equal(writes.length, 1);
    assert.equal(family.policies[0].version, 5);
    assert.equal(await page.locator('.lq-toast').filter({ hasText: 'Đã lưu' }).count(), 0);
    assert.equal(await page.evaluate(() => localStorage.getItem('openguard-kids-demo-v2')), null);
  });
  await run('Mock live version conflict refreshes policy and requires explicit new preview', 'conflict', async ({ page, dialog, writes, family, confirm }) => {
    await confirm(); await dialog.getByRole('alert').filter({ hasText: 'Hồ sơ hoặc quy tắc đã thay đổi' }).waitFor();
    assert.equal(writes.length, 1, 'Conflict may not trigger automatic retry');
    assert.equal(await dialog.getByRole('button', { name: 'Xác nhận thêm vào bộ lọc', exact: true }).isDisabled(), true);
    await dialog.getByRole('button', { name: 'Xem trước', exact: true }).click();
    await dialog.locator('.website-import-content[aria-busy="false"]').waitFor();
    await confirm(); await dialog.waitFor({ state: 'hidden' });
    assert.equal(writes.length, 2);
    assert.equal(writes[1].expected_version, 6);
    assert.equal(family.policies[0].version, 7);
    await page.getByRole('heading', { name: 'external.example.net', exact: true }).waitFor();
  });
  for (const mode of ['partial', 'dropped-old']) await run(`Mock live ${mode} response cannot produce complete-save feedback`, mode, async ({ page, dialog, writes, confirm }) => {
    await confirm(); await dialog.getByRole('alert').filter({ hasText: 'Chưa xác nhận được máy chủ đã lưu đủ' }).waitFor();
    assert.equal(writes.length, 1);
    assert.equal(await dialog.isVisible(), true);
    assert.equal(await page.locator('.lq-toast').filter({ hasText: 'Đã lưu' }).count(), 0);
  });
  await run('Mock live committed batch with refresh failure shows reload warning and confirmed version', 'refresh-failure', async ({ page, dialog, writes, family, confirm }) => {
    await confirm(); await dialog.waitFor({ state: 'hidden' });
    assert.equal(writes.length, 1);
    assert.equal(family.policies[0].version, 6);
    await page.getByText('Cần tải lại trang để xem trạng thái mới.', { exact: false }).waitFor();
    await page.getByText(/Máy chủ đã lưu danh sách nhưng chưa tải lại được trạng thái/).waitFor();
  });
  await run('Mock live lost response leaves confirmation unresolved without automatic retry or fabricated success', 'lost', async ({ page, dialog, writes, confirm }) => {
    await confirm(); await dialog.getByRole('alert').filter({ hasText: 'Chưa kết nối được máy chủ' }).waitFor();
    assert.equal(writes.length, 1);
    assert.equal(await dialog.isVisible(), true);
    assert.equal(await page.locator('.lq-toast').filter({ hasText: 'Đã lưu' }).count(), 0);
  });
  await run('Mock live six-rule list with wrapped hostnames, sync note and save toast fits all target viewports', 'long-hosts', async ({ page, dialog, family, confirm }) => {
    await confirm(); await dialog.waitFor({ state: 'hidden' });
    assert.equal(family.policies[0].document.web.rules.length, 6);
    for (const viewport of [{ width: 393, height: 852 }, { width: 1440, height: 900 }, { width: 1536, height: 864 }, { width: 1920, height: 1080 }]) {
      await page.setViewportSize(viewport);
      await page.evaluate(async () => { await document.fonts.ready; await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))); });
      const geometry = await page.evaluate(() => ({ width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight, rows: document.querySelectorAll('.website-rule').length, headings: [...document.querySelectorAll('.website-rule h3')].map(element => ({ text: element.textContent, height: element.getBoundingClientRect().height })), footnoteBottom: document.querySelector('.settings-footnote').getBoundingClientRect().bottom, dockTop: document.querySelector('.mobile-dock').getBoundingClientRect().top }));
      assert.ok(geometry.width <= viewport.width && geometry.height <= viewport.height, `Overflow ${viewport.width}x${viewport.height}: ${JSON.stringify(geometry)}`);
      if (viewport.width === 393) {
        assert.equal(geometry.rows, 2);
        assert.ok(geometry.headings.every(heading => heading.height > 25), 'Both full hostnames should wrap across multiple lines');
        assert.ok(geometry.footnoteBottom <= geometry.dockTop, 'The full live note must remain above the fixed dock');
        assert.equal(await page.getByRole('button', { name: 'Vì sao chặn third-long-domain-name-c93aee74.example.org', exact: true }).count(), 1);
      }
    }
  });
} finally {
  await browser.close();
  await mkdir('docs/testing', { recursive: true });
  report.passed = report.checks.filter(row => row.passed).length;
  report.failed = report.checks.filter(row => !row.passed).length;
  await writeFile('docs/testing/website-import-live-ui-results.json', JSON.stringify(report, null, 2));
}
assert.equal(report.failed, 0);
assert.equal(report.runtimeErrors.length, 0);
