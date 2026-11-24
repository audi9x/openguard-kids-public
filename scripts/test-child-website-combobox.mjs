import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { mkdir, writeFile } from 'node:fs/promises';

const baseURL = process.env.UI_BASE_URL || 'http://127.0.0.1:5180';
const report = { checkedAt: new Date().toISOString(), baseURL, evidence: 'Browser demo and intercepted Child Bridge fixtures. This does not verify an installed Windows Agent or create Cloud data.', cases: [], errors: [] };
const browser = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe', headless: true });
const childId = 'child-current', deviceId = 'device-current';
const policy = { timezone: 'Asia/Ho_Chi_Minh', warningsMinutes: [10, 5, 1], graceSeconds: 60, offlineMaxDays: 7, expiryMode: 'fail-open', time: { weekdayMinutes: 120, weekendMinutes: 180, weeklySlots: Array.from({ length: 7 }, () => Array(48).fill(true)) }, web: { enabled: true, rules: [], blockedCategories: [], schoolDomains: [], approvedDomains: [], safeSearch: true, includeSubdomains: true }, apps: [{ id: 'chrome', name: 'Google Chrome', category: 'Trình duyệt', allowed: false, limitMinutes: 90, scheduleEnabled: false, schedule: { start: '08:00', end: '20:00' } }] };
const event = (subject, index, overrides = {}) => ({ ts: new Date(Date.UTC(2026, 10, 15, 10, index)).toISOString(), device_id: deviceId, child_id: childId, type: 'blocked_domain', subject, duration_sec: 0, policy_id: 'policy-fixture', ...overrides });
const scopedEvents = [
  ...['one.example', 'two.example', 'three.example', 'four.example', 'five.example', 'six.example', 'https://seven.example/private?secret=fixture'].map((domain, index) => event(domain, index)),
  event('seven.example', 8), event('ordinary.example', 9, { type: 'domain_query' }),
  event('other-device.example', 10, { device_id: 'device-other' }), event('other-child.example', 11, { child_id: 'child-other' }), event('invalid-time.example', 12, { ts: 'invalid' }),
];
async function record(name, task) {
  try { await task(); report.cases.push({ name, passed: true }); console.log(`PASS ${name}`); }
  catch (error) { report.cases.push({ name, passed: false, error: error.message }); report.errors.push({ name, message: error.message }); console.log(`FAIL ${name}: ${error.message.split('\n')[0]}`); }
}
async function bridge(context, events, options = {}) {
  const submitted = [];
  await context.route('**/bridge/**', async route => {
    const path = new URL(route.request().url()).pathname.split('/').at(-1);
    let data;
    if (path === 'session') data = { csrf_token: 'opaque-ui-fixture' };
    if (path === 'status') data = { child_id: childId, device_id: options.deviceId || deviceId, used_seconds: 4500, remaining_seconds: 2700, effective_limit_seconds: 7200, policy_version: 1, locked: false, online: true, last_sync: new Date().toISOString(), actor: 'Phụ huynh', management_active: true, policy_expired: false, network_error: null, generation: 0, device_name: 'Máy fixture' };
    if (path === 'rules') data = { document: policy, actor: 'Phụ huynh', version: 1 };
    if (path === 'reports') data = { data: { child_id: options.reportChild || childId, period: 'today', total_seconds: 4500, blocked_count: 8, chart: [], apps: [], domains: [{ hostname: 'aggregate-no-device.example', blocked: 4, queries: 8 }, { hostname: 'normal-history.example', blocked: 0, queries: 20 }], events }, online: true, last_sync: new Date().toISOString() };
    if (path === 'audit') data = { data: { entries: [] }, online: true, last_sync: new Date().toISOString() };
    if (path === 'requests') {
      if (route.request().method() === 'POST') {
        const input = route.request().postDataJSON(); submitted.push(input);
        data = { ...input, id: `request-${submitted.length}`, child_id: childId, device_id: deviceId, status: 'pending', created_at: new Date().toISOString() };
      } else data = { data: { requests: [] }, online: true, last_sync: new Date().toISOString() };
    }
    await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(data) });
  });
  return submitted;
}
async function openWebsite(page, agent = true) {
  await page.goto(`${baseURL}/child/requests${agent ? '?agent=1' : ''}`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('heading', { name: 'Con cần thêm một chút?', exact: true }).waitFor();
  await page.getByRole('button', { name: 'Website', exact: true }).click();
  return page.getByRole('combobox', { name: 'Địa chỉ website', exact: true });
}
async function geometry(page) {
  const value = await page.evaluate(() => {
    const body = document.documentElement;
    const send = [...document.querySelectorAll('button')].find(element => element.textContent.includes('Gửi yêu cầu'))?.getBoundingClientRect();
    const popup = document.querySelector('.child-website-popup')?.getBoundingClientRect();
    return { width: innerWidth, height: innerHeight, documentWidth: body.scrollWidth, documentHeight: body.scrollHeight, send: send && { bottom: send.bottom, right: send.right }, popup: popup && { bottom: popup.bottom, right: popup.right } };
  });
  assert.ok(value.documentWidth <= value.width && value.documentHeight <= value.height, JSON.stringify(value));
  assert.ok(value.send.bottom <= value.height && value.send.right <= value.width, JSON.stringify(value));
  if (value.popup) assert.ok(value.popup.bottom <= value.height && value.popup.right <= value.width, JSON.stringify(value));
  return value;
}
try {
  for (const viewport of [{ width: 480, height: 600 }, { width: 393, height: 852 }]) {
    const context = await browser.newContext({ viewport, reducedMotion: 'reduce' });
    await context.routeWebSocket('**', () => {});
    const submitted = await bridge(context, scopedEvents);
    const page = await context.newPage();
    page.setDefaultTimeout(7000);
    page.on('pageerror', error => report.errors.push({ name: `${viewport.width} runtime`, message: error.message }));
    let input;
    await record(`${viewport.width}: scoped Bridge recent events max five, deduped hostname only`, async () => {
      input = await openWebsite(page);
      await input.click();
      assert.deepEqual(await page.getByRole('option').allTextContents(), ['seven.example', 'six.example', 'five.example', 'four.example', 'three.example']);
      assert.equal(await input.getAttribute('aria-expanded'), 'true');
      assert.equal(await input.getAttribute('aria-autocomplete'), 'list');
      assert.ok(!(await page.getByRole('listbox').innerText()).includes('/'));
      await geometry(page);
      await page.screenshot({ path: `.tmp/uiux-child-website-${viewport.width}.png` });
    });
    await record(`${viewport.width}: keyboard select, editable search, Escape and Tab`, async () => {
      await input.press('ArrowDown');
      assert.ok(await input.getAttribute('aria-activedescendant'));
      await input.press('Enter');
      assert.equal(await input.inputValue(), 'seven.example');
      assert.equal(await input.getAttribute('aria-expanded'), 'false');
      await input.fill('six');
      assert.deepEqual(await page.getByRole('option').allTextContents(), ['six.example']);
      await page.getByRole('option', { name: 'six.example', exact: true }).click();
      assert.equal(await input.inputValue(), 'six.example');
      await input.fill('manual.example');
      await input.press('Escape');
      assert.equal(await input.getAttribute('aria-expanded'), 'false');
      await input.press('Tab');
      await page.keyboard.press('Shift+Tab');
      assert.ok(await input.evaluate(element => element.matches(':focus-visible')));
      await input.press('Escape');
    });
    await record(`${viewport.width}: all three request tabs fit and textarea keyboard input works`, async () => {
      for (const name of ['Thời gian', 'Ứng dụng', 'Website']) {
        await page.getByRole('button', { name, exact: true }).click();
        const note = page.getByRole('textbox', { name: 'Lời nhắn (không bắt buộc)', exact: true });
        await note.click(); await note.fill('Con muốn hoàn thành bài tập.'); await note.press('Tab'); await page.keyboard.press('Shift+Tab');
        assert.ok(await note.evaluate(element => element.matches(':focus-visible')));
        await geometry(page);
      }
    });
    await record(`${viewport.width}: manual submission uses existing request contract and strips URL`, async () => {
      await input.fill('https://manual.example/private?secret=never-persist');
      await page.getByRole('button', { name: 'Báo chặn nhầm', exact: true }).click();
      await page.getByRole('button', { name: 'Gửi yêu cầu', exact: true }).click();
      await page.getByRole('heading', { name: 'Đã gửi đến bố mẹ', exact: true }).waitFor();
      assert.equal(submitted.at(-1).website, 'manual.example');
      assert.equal(submitted.at(-1).kind, 'website');
      assert.ok(submitted.at(-1).note.startsWith('Báo chặn nhầm.'));
      assert.ok(!JSON.stringify(submitted).includes('never-persist'));
      const storage = await page.evaluate(() => JSON.stringify({ local: { ...localStorage }, session: { ...sessionStorage } }));
      assert.ok(!storage.includes('never-persist') && !storage.includes('other-child.example'));
    });
    await context.close();

    const switching = await browser.newContext({ viewport, reducedMotion: 'reduce' });
    await switching.routeWebSocket('**', () => {});
    const identity = {};
    await bridge(switching, scopedEvents, identity);
    const switchingPage = await switching.newPage();
    await record(`${viewport.width}: Bridge identity change clears prior website selection`, async () => {
      const field = await openWebsite(switchingPage); await field.click();
      await switchingPage.getByRole('option', { name: 'seven.example', exact: true }).click();
      assert.equal(await field.inputValue(), 'seven.example');
      identity.deviceId = 'device-other';
      // A new child/device remounts the request form on its default Time tab.
      // Return to Website and verify no selection leaked across that identity.
      await field.waitFor({ state: 'hidden', timeout: 8000 });
      await switchingPage.getByRole('button', { name: 'Website', exact: true }).click();
      await field.waitFor();
      assert.equal(await field.inputValue(), '');
      await field.click();
      assert.deepEqual(await switchingPage.getByRole('option').allTextContents(), ['other-device.example']);
    });
    await switching.close();

    for (const [name, events, options] of [['empty', [], {}], ['other child report', scopedEvents, { reportChild: 'child-other' }]]) {
      const empty = await browser.newContext({ viewport, reducedMotion: 'reduce' });
      await empty.routeWebSocket('**', () => {}); await bridge(empty, events, options);
      const emptyPage = await empty.newPage();
      await record(`${viewport.width}: ${name} keeps honest manual entry without aggregate/history leakage`, async () => {
        const field = await openWebsite(emptyPage); await field.click();
        assert.equal(await emptyPage.getByRole('option').count(), 0);
        assert.equal(await field.getAttribute('aria-expanded'), 'false');
        await emptyPage.getByText('Chưa có dữ liệu bị chặn. Con có thể tự nhập.', { exact: true }).waitFor();
        await field.fill('manual.example'); assert.equal(await field.inputValue(), 'manual.example');
        await geometry(emptyPage);
      });
      await empty.close();
    }

    const demo = await browser.newContext({ viewport, reducedMotion: 'reduce' });
    await demo.routeWebSocket('**', () => {});
    const demoPage = await demo.newPage();
    await record(`${viewport.width}: demo uses demo blocked metadata only`, async () => {
      const field = await openWebsite(demoPage, false); await field.click();
      assert.deepEqual(await demoPage.getByRole('option').allTextContents(), ['example.com']);
      await demoPage.getByText('Bị chặn trong bản demo', { exact: true }).waitFor();
      assert.ok(!(await demoPage.getByRole('listbox').innerText()).includes('wikipedia.org'));
      assert.ok(!(await demoPage.getByRole('listbox').innerText()).includes('seven.example'));
      await geometry(demoPage);
    });
    await demo.close();
  }
} finally { await browser.close(); }
await mkdir('docs/testing', { recursive: true });
await writeFile('docs/testing/child-website-combobox-results.json', JSON.stringify(report, null, 2));
console.log(JSON.stringify({ cases: report.cases.length, errors: report.errors.length }));
assert.equal(report.errors.length, 0);
