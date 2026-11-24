import assert from 'node:assert/strict';
import { writeFile } from 'node:fs/promises';
import { chromium } from 'playwright';

const browser = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe', chromiumSandbox: true });
const report = { checked_at: new Date().toISOString(), scope: 'React viewer status with explicit HTTP fixtures; not Windows account/installed/shortcut acceptance', checks: [] };
try {
  for (const [name, agent] of [
    ['admin', { paired: false, can_pair: false, reason: 'admin_view', service_state: 'stopped' }],
    ['standard-unpaired', { paired: false, can_pair: true, reason: 'unpaired', service_state: 'stopped' }],
    ['disabled', { paired: true, can_pair: false, reason: 'service_disabled', service_state: 'disabled' }],
  ]) {
    const context = await browser.newContext({ viewport: { width: 480, height: 600 }, reducedMotion: 'reduce' });
    const errors = [], operations = [];
    await context.route('**/bridge/**', async route => {
      const path = new URL(route.request().url()).pathname;
      operations.push(path);
      if (path === '/bridge/session') return route.fulfill({ json: { csrf_token: 'explicit-test-csrf', mode: 'viewer', agent: { version: '0.1.2', ...agent } } });
      if (path === '/bridge/pair') {
        assert.equal(route.request().headers()['x-csrf-token'], 'explicit-test-csrf');
        assert.equal(agent.can_pair, true);
        return route.fulfill({ json: { pairing_window_requested: true } });
      }
      return route.fulfill({ status: 403, json: { error: 'Private child operation forbidden' } });
    });
    const page = await context.newPage();
    page.on('pageerror', error => errors.push(error.name));
    await page.goto('http://127.0.0.1:4192/child?agent=1');
    await page.getByRole('region', { name: 'Trạng thái OpenGuard Kids' }).waitFor();
    await page.getByText('0.1.2', { exact: true }).waitFor();
    assert.equal(await page.getByRole('combobox').count(), 0);
    assert.equal(await page.getByRole('button', { name: 'Nhập mã ghép đôi', exact: true }).count(), agent.can_pair ? 1 : 0);
    if (agent.can_pair) {
      await page.getByRole('button', { name: 'Nhập mã ghép đôi', exact: true }).click();
      await page.getByRole('status').filter({ hasText: 'Đã yêu cầu mở cửa sổ nhập mã' }).waitFor();
    }
    if (agent.service_state === 'disabled') await page.getByText('Đã vô hiệu hóa', { exact: true }).waitFor();
    assert.ok(operations.every(path => ['/bridge/session', '/bridge/pair'].includes(path)));
    for (const viewport of [{ width: 480, height: 600 }, { width: 393, height: 852 }]) {
      await page.setViewportSize(viewport);
      const geometry = await page.evaluate(() => ({ width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight, viewport: [innerWidth, innerHeight] }));
      assert.ok(geometry.width <= viewport.width && geometry.height <= viewport.height, JSON.stringify(geometry));
    }
    assert.equal(errors.length, 0);
    report.checks.push({ name, passed: true, no_private_child_calls: true, no_demo_fallback: true });
    await context.close();
  }
} catch (error) {
  report.checks.push({ name: 'Viewer React acceptance', passed: false, error: error.message });
} finally {
  await browser.close();
  await writeFile('docs/testing/agent-0.1.2-viewer-react-results.json', JSON.stringify(report, null, 2));
}
console.log(JSON.stringify(report));
process.exitCode = report.checks.every(row => row.passed) ? 0 : 1;
