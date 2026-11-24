import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { writeFile } from 'node:fs/promises';
import { chromium } from 'playwright';

const baseURL = process.env.UI_BASE_URL || 'http://127.0.0.1:5180';
const url = new URL(baseURL);
assert.ok(['127.0.0.1', 'localhost', 'mmt-ogk.vercel.app'].includes(url.hostname));
const executablePath = process.env.PLAYWRIGHT_EXECUTABLE_PATH || ['C:/Program Files/Google/Chrome/Application/chrome.exe', 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'].find(existsSync);
const browser = await chromium.launch({ headless: true, ...(executablePath ? { executablePath } : {}) });
const results = [];
const errors = [];
const account = { id: 'ui-auth-parent', email: 'ui@example.test', name: 'Phụ huynh UI', role: 'parent' };
const session = { user: account, csrf_token: 'mock-ui-csrf' };
const document = {
  timezone: 'Asia/Bangkok', warningsMinutes: [10, 5, 1], graceSeconds: 60, offlineMaxDays: 7, expiryMode: 'fail-open',
  time: { weekdayMinutes: 120, weekendMinutes: 180, weeklySlots: Array.from({ length: 7 }, () => Array(48).fill(true)) },
  web: { enabled: true, safeSearch: true, includeSubdomains: true, blockedCategories: ['social'], schoolDomains: [], approvedDomains: [], rules: [], classification: [] }, apps: [],
};
const family = { parent: account, children: [{ id: 'ui-auth-child', parent_id: account.id, name: 'Trẻ UI', age: 10, purge_generation: 0, deleted_at: null }], devices: [], policies: [{ id: 'ui-auth-policy', child_id: 'ui-auth-child', version: 1, document }], requests: [], commands: [] };
const report = { total_seconds: 0, blocked_count: 0, chart: [], apps: [], domains: [], events: [] };
const unauthenticated = { error: { code: 'authentication_required', message: 'Vui lòng đăng nhập.' } };

async function setup(viewport, { mode, mock = 'invalid' } = {}) {
  const context = await browser.newContext({ viewport, reducedMotion: 'reduce' });
  await context.addInitScript(({ mode }) => {
    if (mode) localStorage.setItem('openguard-kids-data-mode', mode);
  }, { mode });
  let signedIn = mock === 'valid';
  let passwordSubmissions = 0;
  await context.route('**/api/**', async route => {
    const path = new URL(route.request().url()).pathname;
    let value;
    let status = 200;
    if (path === '/api/auth/session') {
      if (mock === 'malformed') value = {};
      else if (mock === 'network') return route.abort('failed');
      else { status = signedIn ? 200 : 401; value = signedIn ? session : unauthenticated; }
    } else if (path === '/api/auth/login' || path === '/api/auth/register') {
      passwordSubmissions++;
      signedIn = true;
      value = session;
    } else if (path === '/api/family') value = family;
    else if (path === '/api/reports') value = report;
    else if (path === '/api/audit') value = { entries: [] };
    else { status = 401; value = unauthenticated; }
    return route.fulfill({ status, contentType: 'application/json', body: JSON.stringify(value) });
  });
  const page = await context.newPage();
  page.setDefaultTimeout(10_000);
  page.on('pageerror', error => errors.push(error.message));
  return { context, page, submissions: () => passwordSubmissions };
}
async function check(name, viewport, action) {
  try { await action(); results.push({ name, viewport, passed: true }); console.log('PASS ' + name); }
  catch (error) { results.push({ name, viewport, passed: false, error_type: error.name, message: String(error.message).slice(0, 900) }); console.log('FAIL ' + name + ': ' + error.name); }
}
async function loginVisible(page) {
  await page.getByRole('heading', { name: 'Chào mừng bố mẹ trở lại', exact: true }).waitFor();
  await page.waitForURL('**/login');
}
async function fits(page, viewport) {
  const size = await page.evaluate(() => ({ width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight }));
  assert.ok(size.width <= viewport.width && size.height <= viewport.height, 'Authentication must fit the target viewport');
}

try {
  for (const viewport of [{ width: 1440, height: 900 }, { width: 393, height: 852 }]) {
    for (const [name, options] of [
      ['Fresh browser without a session opens Login', {}],
      ['Legacy demo preference without explicit tab consent opens Login', { mode: 'demo' }],
      ['Expired saved live session opens Login', { mode: 'live' }],
      ['Malformed session response opens Login without entering Demo', { mock: 'malformed' }],
      ['Unavailable session endpoint shows Login with an error, never Demo', { mock: 'network' }],
    ]) {
      await check(name, viewport, async () => {
        const { context, page } = await setup(viewport, options);
        try { await page.goto(baseURL + '/parent/overview'); await loginVisible(page); await fits(page, viewport); }
        finally { await context.close(); }
      });
    }

    await check('A valid session resumes Dashboard even with a stale demo preference', viewport, async () => {
      const { context, page } = await setup(viewport, { mode: 'demo', mock: 'valid' });
      try {
        await page.goto(baseURL + '/');
        await page.getByRole('heading', { level: 1 }).filter({ hasText: 'Chào' }).waitFor();
        assert.equal(new URL(page.url()).pathname, '/parent/overview');
        await page.goto(baseURL + '/login');
        await page.waitForURL('**/parent/overview');
      } finally { await context.close(); }
    });

    await check('Demo requires a real click, preserves existing data and only persists within the opted-in tab', viewport, async () => {
      const { context, page } = await setup(viewport);
      try {
        await page.goto(baseURL + '/');
        await loginVisible(page);
        const before = await page.evaluate(() => localStorage.getItem('openguard-kids-demo-v2'));
        await page.getByRole('button', { name: 'Xem bản demo', exact: true }).click();
        await page.getByRole('heading', { level: 1 }).filter({ hasText: 'Chào' }).waitFor();
        assert.equal(await page.evaluate(() => sessionStorage.getItem('openguard-kids-explicit-demo')), 'true');
        await page.reload();
        await page.getByRole('heading', { level: 1 }).filter({ hasText: 'Chào' }).waitFor();
        if (before !== null) assert.equal(await page.evaluate(() => localStorage.getItem('openguard-kids-demo-v2')), before);
        const newTab = await context.newPage();
        await newTab.goto(baseURL + '/parent/overview');
        await loginVisible(newTab);
        await newTab.close();
        await page.goto(baseURL + '/login');
        await loginVisible(page);
        assert.equal(await page.evaluate(() => sessionStorage.getItem('openguard-kids-explicit-demo')), null);
        await page.goto(baseURL + '/parent/overview');
        await loginVisible(page);
      } finally { await context.close(); }
    });

    await check('Password eye preserves text and caret for pointer and keyboard in Login/Register', viewport, async () => {
      const { context, page, submissions } = await setup(viewport);
      try {
        await page.goto(baseURL + '/login');
        for (const registering of [false, true]) {
          if (registering) await page.getByRole('button', { name: 'Tạo tài khoản mới', exact: true }).click();
          const input = page.getByLabel('Mật khẩu', { exact: true });
          await input.waitFor();
          assert.equal(await input.getAttribute('type'), 'password');
          await input.fill('UiPassword123!');
          await input.evaluate(element => { element.focus(); element.setSelectionRange(3, 7, 'forward'); });
          await page.getByRole('button', { name: 'Hiện mật khẩu', exact: true }).click();
          assert.equal(await input.getAttribute('type'), 'text');
          assert.equal(await input.inputValue(), 'UiPassword123!');
          assert.deepEqual(await input.evaluate(element => [element.selectionStart, element.selectionEnd, element.selectionDirection]), [3, 7, 'forward']);
          const hide = page.getByRole('button', { name: 'Ẩn mật khẩu', exact: true });
          assert.equal(await hide.getAttribute('aria-pressed'), 'true');
          assert.equal(await hide.getAttribute('aria-controls'), await input.getAttribute('id'));
          await input.focus();
          await page.keyboard.press('Tab');
          assert.ok(await hide.evaluate(element => element === document.activeElement));
          await page.keyboard.press('Enter');
          assert.equal(await input.getAttribute('type'), 'password');
          assert.deepEqual(await input.evaluate(element => [element.selectionStart, element.selectionEnd]), [3, 7]);
          await page.keyboard.press('Space');
          assert.equal(await input.getAttribute('type'), 'text');
          assert.equal(submissions(), 0, 'The eye must never submit the form');
          await fits(page, viewport);
        }
      } finally { await context.close(); }
    });

    await check('Existing Login submits the unchanged password after visibility toggles', viewport, async () => {
      const { context, page, submissions } = await setup(viewport);
      try {
        await page.goto(baseURL + '/login');
        await page.getByLabel('Email', { exact: true }).fill('ui@example.test');
        await page.getByLabel('Mật khẩu', { exact: true }).fill('UiPassword123!');
        await page.getByRole('button', { name: 'Hiện mật khẩu', exact: true }).click();
        const pending = page.waitForRequest(request => new URL(request.url()).pathname === '/api/auth/login');
        await page.getByRole('button', { name: 'Đăng nhập', exact: true }).click();
        const request = await pending;
        assert.deepEqual(request.postDataJSON(), { email: 'ui@example.test', password: 'UiPassword123!' });
        await page.waitForURL('**/parent/overview');
        assert.equal(submissions(), 1);
      } finally { await context.close(); }
    });

    await check('An old signed-out session probe cannot discard a newer successful Login', viewport, async () => {
      const { context, page } = await setup(viewport);
      let release;
      let observed;
      const waiting = new Promise(resolve => { observed = resolve; });
      const held = new Promise(resolve => { release = resolve; });
      await page.route('**/api/auth/session', async route => {
        observed();
        await held;
        await route.fulfill({ status: 401, contentType: 'application/json', body: JSON.stringify(unauthenticated) });
      });
      try {
        await page.goto(baseURL + '/login');
        await waiting;
        await page.getByLabel('Email', { exact: true }).fill('ui@example.test');
        await page.getByLabel('Mật khẩu', { exact: true }).fill('UiPassword123!');
        await page.getByRole('button', { name: 'Đăng nhập', exact: true }).click();
        await page.waitForURL('**/parent/overview');
        const response = page.waitForResponse(response => new URL(response.url()).pathname === '/api/auth/session');
        release();
        await response;
        await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
        assert.equal(new URL(page.url()).pathname, '/parent/overview');
        await page.getByRole('heading', { level: 1 }).filter({ hasText: 'Chào' }).waitFor();
      } finally { release(); await context.close(); }
    });

    await check('A delayed valid session probe cannot override an explicit Demo choice', viewport, async () => {
      const { context, page } = await setup(viewport);
      let release;
      let observed;
      const waiting = new Promise(resolve => { observed = resolve; });
      const held = new Promise(resolve => { release = resolve; });
      await page.route('**/api/auth/session', async route => {
        observed();
        await held;
        await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(session) });
      });
      try {
        await page.goto(baseURL + '/login');
        await waiting;
        await page.getByRole('button', { name: 'Xem bản demo', exact: true }).click();
        await page.waitForURL('**/parent/overview');
        const response = page.waitForResponse(response => new URL(response.url()).pathname === '/api/auth/session');
        release();
        await response;
        await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
        assert.equal(await page.evaluate(() => sessionStorage.getItem('openguard-kids-explicit-demo')), 'true');
        await page.getByText('Bản demo', { exact: true }).first().waitFor();
      } finally { release(); await context.close(); }
    });
  }
} finally {
  await browser.close();
  await writeFile('docs/testing/uiux-auth-results.json', JSON.stringify({ checked_at: new Date().toISOString(), baseURL, scope: 'Real React/browser interactions with fully intercepted Auth/family responses. UI navigation, explicit demo consent and password accessibility only; no Cloud accounts, data writes or Backend authentication acceptance.', results, runtime_errors: errors }, null, 2));
}
console.log(`UI/UX Auth ${results.filter(result => result.passed).length}/${results.length} passed.`);
process.exitCode = results.every(result => result.passed) && errors.length === 0 ? 0 : 1;
