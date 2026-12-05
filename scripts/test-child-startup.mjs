import assert from 'node:assert/strict';
import { writeFile } from 'node:fs/promises';
import { chromium } from 'playwright';

const base = process.env.UI_BASE_URL || 'http://127.0.0.1:5194';
assert.equal(new URL(base).hostname, '127.0.0.1', 'This test is development-only');
const receipt = { checked_at: new Date().toISOString(), scope: 'Development React with intercepted Bridge fixtures only; no installed Agent, Service, DNS or Cloud operations', checks: [], runtime_errors: [], native_startup: 'NOT VERIFIED' };
const browser = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe', chromiumSandbox: true });
const policy = { timezone: 'Asia/Ho_Chi_Minh', warningsMinutes: [10, 5, 1], graceSeconds: 60, offlineMaxDays: 7, expiryMode: 'fail-open', time: { weekdayMinutes: 120, weekendMinutes: 180, weeklySlots: Array.from({ length: 7 }, () => Array(48).fill(true)) }, web: { enabled: true, rules: [], blockedCategories: [], schoolDomains: [], approvedDomains: [], safeSearch: true, includeSubdomains: true }, apps: [] };
const status = { child_id: 'fixture-child', device_id: 'fixture-device', used_seconds: 235, remaining_seconds: 6965, effective_limit_seconds: 7200, policy_version: 1, locked: false, online: true, last_sync: null, actor: 'Bố mẹ', management_active: true, policy_expired: false, network_error: null, generation: 0 };
const host = { version: 'development', service_state: 'running', paired: true, can_pair: false, reason: 'paired_child' };
function deferred() { let resolve; const promise = new Promise(r => { resolve = r; }); return { promise, resolve }; }
async function check(name, fn) { await fn(); receipt.checks.push({ name, passed: true }); console.log('PASS ' + name); }
async function setup(options = {}) {
  const context = await browser.newContext({ viewport: { width: 480, height: 600 }, reducedMotion: 'reduce' });
  await context.route('**/api/**', route => route.fulfill({ status: 401, json: { error: { code: 'session_required' } } }));
  await context.routeWebSocket('**', () => {});
  const operations = [];
  await context.route('**/bridge/**', async route => {
    const op = new URL(route.request().url()).pathname.split('/').at(-1);
    operations.push(op);
    if (op === 'session') {
      if (options.sessionGate) await options.sessionGate.promise;
      return route.fulfill({ json: { csrf_token: 'ui-fixture', mode: options.viewer ? 'viewer' : 'child', agent: { ...host, ...options.host } } }).catch(() => {});
    }
    if (['status', 'rules'].includes(op)) {
      if (options.primaryGate) await options.primaryGate.promise;
      if (options.ipcError) return route.fulfill({ status: 503, json: { error: { code: 'service_unavailable', message: 'Chưa kết nối được Windows Service.' } } });
      return route.fulfill({ json: op === 'status' ? { ...status, ...options.status } : { document: options.missingPolicy ? null : policy, actor: 'Bố mẹ', version: 1 } }).catch(() => {});
    }
    if (op === 'requests' && route.request().method() === 'POST') return route.fulfill({ json: { id: 'fixture-new-request', child_id: status.child_id, device_id: status.device_id, kind: 'time', minutes: 15, status: 'pending', created_at: new Date().toISOString() } });
    if (options.historyGate) await options.historyGate.promise;
    if (op === 'reports' && options.invalidReport) return route.fulfill({ json: { data: { apps: null } } });
    return route.fulfill({ json: { data: op === 'requests' ? { requests: [] } : op === 'audit' ? { entries: [] } : null, last_sync: null, online: false } }).catch(() => {});
  });
  const page = await context.newPage();
  page.setDefaultTimeout(12000);
  page.on('pageerror', error => receipt.runtime_errors.push(error.message));
  await page.addInitScript(() => {
    window.__headings = [];
    new MutationObserver(() => {
      const text = document.querySelector('h1')?.textContent;
      if (text && window.__headings.at(-1)?.text !== text) window.__headings.push({ text, at: performance.now() });
    }).observe(document, { subtree: true, childList: true, characterData: true });
  });
  await page.goto(base + '/child?agent=1', { waitUntil: 'domcontentloaded', timeout: 45000 });
  return { context, page, operations };
}
async function bounds(page) {
  const geometry = await page.evaluate(() => {
    const reading = document.querySelector('.child-gauge-reading strong')?.getBoundingClientRect();
    const gauge = document.querySelector('.child-time-gauge')?.getBoundingClientRect();
    return { width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight, viewport: [innerWidth, innerHeight], reading: reading?.toJSON(), gauge: gauge?.toJSON() };
  });
  assert.ok(geometry.width <= geometry.viewport[0] && geometry.height <= geometry.viewport[1], JSON.stringify(geometry));
  if (geometry.reading) assert.ok(geometry.reading.left >= geometry.gauge.left && geometry.reading.right <= geometry.gauge.right && geometry.reading.top >= geometry.gauge.top && geometry.reading.bottom <= geometry.gauge.bottom, 'Time text exceeds gauge');
}
try {
  const sessionGate = deferred(), primaryGate = deferred(), historyGate = deferred();
  const slow = await setup({ sessionGate, primaryGate, historyGate });
  await check('First heading is the main greeting while session and all Bridge data are unresolved', async () => {
    await slow.page.getByRole('heading', { name: 'Xin chào, con!', exact: true }).waitFor();
    assert.ok(await slow.page.getByLabel('Đang tải thời gian còn lại', { exact: true }).isVisible());
    assert.equal(await slow.page.getByRole('region', { name: 'Trạng thái OpenGuard Kids' }).count(), 0);
    await bounds(slow.page);
    await slow.page.screenshot({ path: 'ui-review/child-startup-loading.png' });
  });
  await check('A completed session never replaces the home with the technical status screen', async () => {
    sessionGate.resolve();
    await slow.page.waitForFunction(() => document.querySelector('.child-status-trigger:not(:disabled)'));
    assert.ok(await slow.page.getByRole('heading', { name: 'Xin chào, con!', exact: true }).isVisible());
    assert.equal(await slow.page.getByRole('region', { name: 'Trạng thái OpenGuard Kids' }).count(), 0);
  });
  await check('Time and policy render before slow history/report requests complete, without decimals', async () => {
    primaryGate.resolve();
    await slow.page.getByLabel('1 giờ 56 phút', { exact: true }).waitFor();
    assert.ok((await slow.page.locator('.child-connection').innerText()).includes('Cloud chưa xác minh'));
    await bounds(slow.page);
    await slow.page.screenshot({ path: 'ui-review/child-startup-ready.png' });
    const headings = await slow.page.evaluate(() => window.__headings);
    assert.deepEqual([...new Set(headings.map(item => item.text))], ['Xin chào, con!']);
    receipt.first_greeting_ms_dev = Math.round(headings[0].at);
    assert.ok(slow.operations.includes('reports'));
  });
  await check('Slow history never blocks the next five-second status poll or invents empty notifications', async () => {
    await slow.page.waitForFunction(() => document.querySelector('.child-latest-note')?.textContent.includes('Đang tải thông báo'));
    const deadline = Date.now() + 8000;
    while (slow.operations.filter(op => op === 'status').length < 2 && Date.now() < deadline) await new Promise(resolve => setTimeout(resolve, 100));
    assert.ok(slow.operations.filter(op => op === 'status').length >= 2);
    historyGate.resolve();
  });
  await check('Technical status is user initiated and separates Service IPC and Cloud', async () => {
    await slow.page.getByRole('button', { name: 'Trạng thái ứng dụng', exact: true }).click();
    await slow.page.getByRole('region', { name: 'Trạng thái OpenGuard Kids' }).waitFor();
    const rows = await slow.page.locator('dl').innerText();
    assert.ok(rows.includes('Windows Service\nĐang chạy'));
    assert.ok(rows.includes('Kết nối IPC với Service\nĐã nhận dữ liệu'));
    assert.ok(rows.includes('Cloud chưa xác minh'));
    await slow.page.getByRole('button', { name: 'Về trang chính', exact: true }).click();
    await slow.page.getByRole('heading', { name: 'Xin chào, con!', exact: true }).waitFor();
  });
  await slow.context.close();
  for (const [seconds, label] of [[0, '0 phút'], [2700, '45 phút'], [3600, '1 giờ'], [6965, '1 giờ 56 phút'], [90061, '25 giờ 1 phút'], [null, 'Chưa có dữ liệu']]) {
    const scenario = await setup({ status: { remaining_seconds: seconds, online: true, last_sync: '2026-11-16T01:00:00Z' } });
    await check(`Integer clock ${String(seconds)} seconds and no overflow at 480x600 / 393x852`, async () => {
      await scenario.page.locator(`.child-gauge-reading strong[aria-label="${label}"]`).waitFor();
      assert.equal((await scenario.page.locator('.child-gauge-reading strong').innerText()).includes('.'), false);
      for (const viewport of [{ width: 480, height: 600 }, { width: 393, height: 852 }]) { await scenario.page.setViewportSize(viewport); await bounds(scenario.page); }
    });
    await scenario.context.close();
  }
  const ipc = await setup({ ipcError: true });
  await check('SCM running with IPC failure stays on the home and never claims Cloud sync', async () => {
    await ipc.page.getByText('Chưa đọc được dữ liệu của con', { exact: true }).waitFor();
    assert.ok(await ipc.page.getByRole('heading', { name: 'Xin chào, con!', exact: true }).isVisible());
    assert.ok((await ipc.page.locator('.child-device-state').innerText()).includes('kết nối IPC'));
    assert.equal(await ipc.page.getByText('Đã đồng bộ', { exact: true }).count(), 0);
    await bounds(ipc.page);
    await ipc.page.screenshot({ path: 'ui-review/child-startup-ipc-unavailable.png' });
    await ipc.page.getByRole('button', { name: 'Trạng thái ứng dụng', exact: true }).click();
    const rows = await ipc.page.locator('dl').innerText();
    assert.ok(rows.includes('Windows Service\nĐang chạy') && rows.includes('Kết nối IPC với Service\nChưa kết nối'));
  });
  await ipc.context.close();
  const unpaired = await setup({ viewer: true, host: { paired: false, can_pair: true, reason: 'unpaired', service_state: 'stopped' } });
  await check('Unpaired viewer opens the main home without private calls or fabricated child time', async () => {
    await unpaired.page.getByText('Chưa ghép thiết bị', { exact: true }).waitFor();
    assert.ok(await unpaired.page.getByRole('heading', { name: 'Xin chào, con!', exact: true }).isVisible());
    assert.equal(await unpaired.page.locator('.child-gauge-reading').count(), 0);
    assert.ok(unpaired.operations.every(op => op === 'session'));
    await bounds(unpaired.page);
  });
  await unpaired.context.close();
  const missing = await setup({ missingPolicy: true });
  await check('Missing policy is distinct from an unavailable IPC connection', async () => {
    await missing.page.getByText('Chưa có chính sách của con', { exact: true }).waitFor();
    await missing.page.getByRole('button', { name: 'Trạng thái ứng dụng', exact: true }).click();
    const rows = await missing.page.locator('dl').innerText();
    assert.ok(rows.includes('Kết nối IPC với Service\nĐã nhận dữ liệu'));
    assert.ok((await missing.page.getByRole('alert').innerText()).startsWith('Chính sách:'));
  });
  await missing.context.close();
  const oldHistory = deferred();
  const mutation = await setup({ historyGate: oldHistory });
  await check('Late GET history cannot erase a request just submitted through the UI', async () => {
    await mutation.page.locator('.child-gauge-reading').waitFor();
    await mutation.page.getByRole('link', { name: 'Yêu cầu', exact: true }).click();
    await mutation.page.getByRole('button', { name: 'Gửi yêu cầu', exact: true }).click();
    await mutation.page.getByRole('heading', { name: 'Đã gửi đến bố mẹ', exact: true }).waitFor();
    oldHistory.resolve();
    await mutation.page.waitForResponse(r => new URL(r.url()).pathname.endsWith('/requests') && r.request().method() === 'GET');
    await mutation.page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    assert.ok(await mutation.page.getByRole('heading', { name: 'Đã gửi đến bố mẹ', exact: true }).isVisible());
  });
  await mutation.context.close();
  await check('The child can read an unclassified refusal and report the website for review', async () => {
    const reason = 'Website chưa được phân loại và bố mẹ đã bật chặn các website này.';
    const { context, page } = await setup({ status: { notice_history: [{
      id: 'notice-test', title: 'Website bị chặn', message: 'example.net · ' + reason + ' Người đặt quy tắc: Bố mẹ.',
      blocked_domain: 'example.net', created_at: new Date().toISOString(),
    }] } });
    await page.getByRole('link', { name: /Thông báo gần nhất.*Website bị chặn/ }).click();
    await page.getByRole('button', { name: 'Đọc thông báo: Website bị chặn' }).click();
    await page.getByRole('dialog').getByText(reason, { exact: false }).waitFor();
    await page.goto(base + '/child/requests?agent=1');
    await page.getByText('Website', { exact: true }).click();
    await page.getByRole('combobox').fill('example.net');
    await page.getByRole('button', { name: 'Báo chặn nhầm' }).click();
    const sent = page.waitForRequest(request => request.url().endsWith('/bridge/requests') && request.method() === 'POST');
    await page.getByRole('button', { name: 'Gửi yêu cầu', exact: true }).click();
    const body = (await sent).postDataJSON();
    assert.equal(body.kind, 'website');
    assert.equal(body.website, 'example.net');
    assert.match(body.note, /Báo chặn nhầm/);
    await context.close();
  });
  await check('Malformed cached report leaves the clock usable and explains why activity is unavailable', async () => {
    const { context, page } = await setup({ invalidReport: true });
    await page.getByRole('button', { name: 'Hôm nay em đã dùng gì và quy tắc' }).click();
    await page.getByRole('alert').filter({ hasText: 'Chưa cập nhật được báo cáo.' }).waitFor();
    await context.close();
  });
  assert.deepEqual(receipt.runtime_errors, []);
} catch (error) {
  receipt.checks.push({ name: 'Browser verification', passed: false, error: error.message });
  process.exitCode = 1;
} finally {
  await browser.close();
  receipt.passed = receipt.checks.every(check => check.passed);
  await writeFile('docs/testing/child-startup-ui-results.json', JSON.stringify(receipt, null, 2));
  console.log(JSON.stringify({ passed: receipt.passed, checks: receipt.checks.length, native_startup: receipt.native_startup }));
}
