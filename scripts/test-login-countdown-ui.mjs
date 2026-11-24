// UI-only error rendering test. Auth is intercepted; backend lockout has separate tests.
import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { writeFile } from 'node:fs/promises';
const base = process.env.UI_BASE_URL || 'http://127.0.0.1:4180';
assert.ok(['127.0.0.1', 'localhost'].includes(new URL(base).hostname));
const browser = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe', chromiumSandbox: true });
const results = [];
try {
  for (const viewport of [{ width: 1440, height: 900 }, { width: 393, height: 852 }]) {
    const context = await browser.newContext({ viewport, reducedMotion: 'reduce' });
    const page = await context.newPage();
    let attempts = 0;
    await page.route('**/api/**', async route => {
      const path = new URL(route.request().url()).pathname;
      if (path === '/api/auth/login') {
        attempts++;
        return route.fulfill({ status: 429, headers: { 'Retry-After': '10' }, contentType: 'application/json', body: JSON.stringify({ error: { code: 'login_locked', message: 'Chưa thể đăng nhập. Vui lòng chờ rồi thử lại.', retry_after_seconds: 10 } }) });
      }
      return route.fulfill({ status: 401, contentType: 'application/json', body: JSON.stringify({ error: { code: 'authentication_required', message: 'Vui lòng đăng nhập.' } }) });
    });
    try {
      await page.goto(base + '/login');
      await page.getByLabel('Email', { exact: true }).fill('countdown@example.test');
      await page.getByLabel('Mật khẩu', { exact: true }).fill('UiFixtureOnly123!');
      const submit = page.getByRole('button', { name: 'Đăng nhập', exact: true });
      await submit.click();
      await page.getByRole('status').filter({ hasText: 'Vui lòng thử lại sau' }).waitFor();
      assert.ok(await submit.isDisabled());
      assert.equal(attempts, 1);
      const dimensions = await page.evaluate(() => ({ width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight }));
      assert.ok(dimensions.width <= viewport.width && dimensions.height <= viewport.height);
      results.push({ name: 'Generic lock error and countdown fit viewport; locked submission disabled', viewport, passed: true });
      await page.getByLabel('Email', { exact: true }).fill('another@example.test');
      assert.equal(await submit.isDisabled(), false);
      await page.getByLabel('Email', { exact: true }).fill('COUNTDOWN@example.test');
      assert.equal(await submit.isDisabled(), true);
      results.push({ name: 'Client countdown remains bound to normalized account and does not block another account', viewport, passed: true });
      await page.waitForFunction(() => !document.querySelector('.account-form button[type="submit"]').disabled, { timeout: 14000 });
      assert.equal(attempts, 1);
      results.push({ name: 'Real ten-second UI countdown expires without automatically sending another password attempt', viewport, passed: true });
    } catch (error) { results.push({ name: 'Countdown UI', viewport, passed: false, error_type: error.name }); }
    await context.close();
  }
} finally {
  await browser.close();
  await writeFile('docs/testing/login-countdown-ui-results.json', JSON.stringify({ checked_at: new Date().toISOString(), scope: 'UI rendering with intercepted 429 responses; not backend/production lockout or expiry acceptance', results }, null, 2));
}
console.log('Countdown UI: ' + results.filter(row => row.passed).length + '/' + results.length);
process.exitCode = results.every(row => row.passed) ? 0 : 1;
