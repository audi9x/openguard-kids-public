// Explicit installed-bridge acceptance test. Run as the enrolled standard child.
import { chromium, firefox } from 'playwright';
import { writeFile } from 'node:fs/promises';
import assert from 'node:assert/strict';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const output = process.argv[2];
if (!output || process.argv[3] !== '--authorize-installed-child') throw new Error('Explicit child lab invocation required');
const report = { checked_at: new Date().toISOString(), scope: 'Installed Child UI, real standard child process and installed bridge', temporary_directory: os.tmpdir(), checks: [], errors: [] };
let browser;
try {
  report.browser_attempts = [];
  const useFirefox = process.argv.includes('--firefox');
  if (useFirefox) process.env.PLAYWRIGHT_BROWSERS_PATH = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../windows-agent/.tmp/playwright-browsers');
  const executables = useFirefox ? ['official-playwright-firefox'] : ['C:/Program Files/Google/Chrome/Application/chrome.exe', 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'];
  for (const executablePath of executables) {
    try {
      browser = useFirefox ? await firefox.launch({ headless: false, executablePath: path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../windows-agent/.tmp/playwright-browsers/firefox-1572/firefox/firefox.exe') }) : await chromium.launch({ executablePath, chromiumSandbox: true, headless: true });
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
  if (process.argv.includes('--agent011-forms')) {
    await page.getByRole('button', { name: 'Gửi yêu cầu cho bố mẹ', exact: true }).click();
    for (const name of ['Thời gian', 'Ứng dụng', 'Website']) {
      await page.getByRole('button', { name, exact: true }).click();
      const note = page.getByRole('textbox', { name: 'Lời nhắn (không bắt buộc)', exact: true });
      await note.fill('Con đang kiểm thử giao diện đã cài.');
      await note.focus();
      const focus = await note.evaluate(input => {
        const wrapper = input.closest('.lq-text-field__control') || input;
        return { active: document.activeElement === input,
          innerRadius: getComputedStyle(input).borderRadius, outerRadius: getComputedStyle(wrapper).borderRadius,
          shadow: getComputedStyle(input).boxShadow, outline: getComputedStyle(input).outlineWidth };
      });
      assert.ok(focus.active);
      assert.equal(focus.innerRadius, focus.outerRadius);
      assert.equal(focus.shadow, 'none');
      assert.equal(focus.outline, '0px');
      assert.ok(await note.inputValue());
      report.checks.push({ name: `Installed ${name} tab and single rounded textarea focus`, passed: true });
    }
    const website = page.getByRole('combobox', { name: 'Địa chỉ website', exact: true });
    await website.fill(''); await website.click();
    const options = await page.getByRole('option').allTextContents();
    assert.ok(options.length <= 5);
    assert.ok(options.every(value => /^blocked[1-6]\.agent011\.example\.org$/.test(value)));
    report.checks.push({ name: 'Installed combobox shows at most five real current-device blocked events', passed: true, observed_count: options.length, full_suggestions_verified: options.length === 5 });
    if (options.length) {
      await website.fill(options[0].slice(0, 8));
      await page.getByRole('option', { name: options[0], exact: true }).click();
      assert.equal(await website.inputValue(), options[0]);
      report.checks.push({ name: 'Installed blocked website search and selection', passed: true });
    }
    await website.fill('manual.agent011.example.org');
    await website.press('Escape');
    assert.equal(await website.inputValue(), 'manual.agent011.example.org');
    const note = page.getByRole('textbox', { name: 'Lời nhắn (không bắt buộc)', exact: true });
    await note.fill('Gửi từ Child UI bản cài 0.1.1.');
    const send = page.waitForResponse(response => new URL(response.url()).pathname === '/bridge/requests' && response.request().method() === 'POST');
    await page.getByRole('button', { name: 'Gửi yêu cầu', exact: true }).click();
    const sent = await send;
    assert.equal(sent.status(), 201);
    const result = await sent.json();
    assert.ok(result.id);
    report.request_id = result.id;
    report.checks.push({ name: 'Manual website and message sent through actual installed Child bridge', passed: true });
    assert.equal(report.errors.length, 0);
    report.tray_double_click = 'NOT VERIFIED by this browser test';
  }
} catch (error) {
  report.checks.push({ name: 'Installed browser acceptance', passed: false, error_type: error.name, message: String(error.message).slice(0, 5000) });
} finally {
  if (browser) await browser.close();
  await writeFile(output, JSON.stringify(report, null, 2));
}
process.exitCode = report.checks.every(row => row.passed) ? 0 : 1;
