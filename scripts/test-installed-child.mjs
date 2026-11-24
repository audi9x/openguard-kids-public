// Explicit installed-bridge acceptance test. Run as the enrolled standard child.
import { chromium } from 'playwright';
import { writeFile } from 'node:fs/promises';
import assert from 'node:assert/strict';
import os from 'node:os';

const output = process.argv[2];
if (!output || process.argv[3] !== '--authorize-installed-child') throw new Error('Explicit child lab invocation required');
const report = { checked_at: new Date().toISOString(), scope: 'Installed Child UI, real standard child process and installed bridge', temporary_directory: os.tmpdir(), checks: [], errors: [] };
let browser;
try {
  report.browser_attempts = [];
  for (const executablePath of ['C:/Program Files/Google/Chrome/Application/chrome.exe', 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe']) {
    try {
      browser = await chromium.launch({ executablePath, chromiumSandbox: true, headless: true });
      report.browser_attempts.push({ executablePath, launched: true });
      break;
    } catch (error) {
      report.browser_attempts.push({ executablePath, launched: false, message: String(error.message).slice(0, 5000) });
    }
  }
  assert.ok(browser, 'No browser could start in this secondary-logon lab session');
  const context = await browser.newContext({ viewport: { width: 480, height: 600 }, reducedMotion: 'reduce' });
  const page = await context.newPage();
  page.on('pageerror', error => report.errors.push(error.name));
  const response = await page.goto('http://127.0.0.1:8766/child?agent=1');
  assert.equal(response.status(), 200);
  await page.getByRole('heading', { name: /Xin chào/ }).waitFor({ timeout: 20000 });
  report.checks.push({ name: 'Installed HTML and React render through child-bound bridge', passed: true });
  const status = await page.evaluate(async () => {
    const session = await fetch('/bridge/session');
    if (!session.ok) return { session_status: session.status };
    const reply = await fetch('/bridge/status');
    const value = await reply.json();
    return { session_status: session.status, status_status: reply.status, management_active: value.management_active, online: value.online, policy_version: value.policy_version };
  });
  assert.equal(status.session_status, 200);
  assert.equal(status.status_status, 200);
  assert.equal(status.management_active, true);
  report.checks.push({ name: 'Real Agent status available to enrolled Windows child', passed: true, observed: status });
  const size = await page.evaluate(() => ({ width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight }));
  assert.ok(size.width <= 480 && size.height <= 600);
  report.checks.push({ name: 'No whole-page overflow at 480x600', passed: true });
  assert.equal(report.errors.length, 0);
  report.checks.push({ name: 'No React runtime exceptions', passed: true });
} catch (error) {
  report.checks.push({ name: 'Installed browser acceptance', passed: false, error_type: error.name, message: String(error.message).slice(0, 5000) });
} finally {
  if (browser) await browser.close();
  await writeFile(output, JSON.stringify(report, null, 2));
}
process.exitCode = report.checks.every(row => row.passed) ? 0 : 1;
