import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { mkdir, writeFile } from 'node:fs/promises';
import { chromium } from 'playwright';

// These checks exercise the browser demo only. They never connect a Windows
// Agent, change production configuration or write hidden application state.
const baseURL = process.env.UI_BASE_URL || 'http://127.0.0.1:5180';
const storageKey = 'openguard-kids-demo-v2';
const executablePath = process.env.PLAYWRIGHT_EXECUTABLE_PATH || [
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].find(existsSync);
const browser = await chromium.launch({ headless: true, ...(executablePath ? { executablePath } : {}) });
const report = { checkedAt: new Date().toISOString(), baseURL, scope: 'browser-demo', checks: [], runtimeErrors: [], screenshots: 0 };
const textMinutes = value => value >= 60 ? `${Math.floor(value / 60)} giờ${value % 60 ? ` ${value % 60} phút` : ''}` : `${value} phút`;
const readState = page => page.evaluate(async key => JSON.parse(localStorage.getItem(key)) || (await import('/src/state/store.ts')).demoStore.getSnapshot(), storageKey);

function watch(page) {
  page.setDefaultTimeout(8000);
  page.on('pageerror', error => report.runtimeErrors.push(error.message));
  page.on('console', message => { if (message.type() === 'error') report.runtimeErrors.push(message.text()); });
  return page;
}
async function go(page, path) {
  const response = await page.goto(baseURL + path, { waitUntil: 'domcontentloaded' });
  assert.ok(response?.ok());
  await page.getByRole('heading', { level: 1 }).waitFor();
  await page.evaluate(() => document.fonts.ready);
}
async function check(name, action) {
  try {
    await action();
    report.checks.push({ name, passed: true });
    console.log(`PASS ${name}`);
  } catch (error) {
    report.checks.push({ name, passed: false, error: error.message });
    throw error;
  }
}
async function transparency(page) {
  await page.bringToFront();
  await page.getByRole('button', { name: 'Hôm nay em đã dùng gì và quy tắc', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Hoạt động & quy tắc', exact: true });
  await dialog.waitFor();
  return dialog;
}
async function geometry(dialog) {
  const errors = await dialog.evaluate(element => {
    const surface = element.querySelector('.lq-dialog__surface').getBoundingClientRect();
    const region = element.querySelector('.child-transparency-content');
    const content = region.getBoundingClientRect();
    const footer = element.querySelector('.child-transparency-footer').getBoundingClientRect();
    return [
      surface.left >= 10 && surface.right <= innerWidth - 10,
      surface.top >= 10 && surface.bottom <= innerHeight - 10,
      content.bottom <= footer.top && footer.bottom < surface.bottom,
      region.scrollWidth <= region.clientWidth + 1,
      region.clientHeight > 40,
    ].filter(value => !value).length;
  });
  assert.equal(errors, 0, 'The scrollable detail and its closing control must fit the child window');
}

try {
  for (const viewport of [{ width: 480, height: 600 }, { width: 360, height: 800 }]) {
    const context = await browser.newContext({ viewport, reducedMotion: 'reduce' });
    const child = watch(await context.newPage());
    const parent = watch(await context.newPage());
    await parent.setViewportSize({ width: 1440, height: 900 });
    const size = `${viewport.width}×${viewport.height}`;

    await check(`${size} Child today shows shared Parent app/domain data`, async () => {
      await go(child, '/child');
      const state = await readState(child);
      const dialog = await transparency(child);
      const apps = [...state.apps].sort((a, b) => b.usedMinutes - a.usedMinutes).slice(0, 10);
      assert.deepEqual(await dialog.locator('.child-usage-list li').evaluateAll(rows => rows.map(row => [
        row.querySelector('strong').textContent, row.querySelector(':scope > span:last-child').textContent,
      ])), apps.map(app => [app.name, textMinutes(app.usedMinutes)]));
      const domains = [...state.domainUsage].sort((a, b) => b.minutes - a.minutes).slice(0, 10);
      assert.deepEqual(await dialog.locator('.child-domain-list li > strong').allTextContents(), domains.map(domain => domain.hostname));
      await geometry(dialog);
      await child.keyboard.press('Escape');
      await dialog.waitFor({ state: 'hidden' });
      await go(parent, '/parent/reports');
      const rows = parent.locator('.reports-app-row');
      const count = await rows.count();
      for (let index = 0; index < count; index++) {
        await rows.nth(index).getByText(apps[index].name, { exact: true }).waitFor();
        await rows.nth(index).getByText(textMinutes(apps[index].usedMinutes), { exact: true }).waitFor();
      }
    });

    await check(`${size} Child rules explain actor, quotas, warnings, blocking and safety`, async () => {
      const dialog = await transparency(child);
      await dialog.getByRole('button', { name: 'Quy tắc', exact: true }).click();
      const state = await readState(child);
      assert.equal(await dialog.locator('.child-week-summary li').count(), 7);
      await dialog.getByText(`Phụ huynh ${state.parent.name} đặt quy tắc cho con. Đây là phiên bản ${state.policy.revision}.`, { exact: true }).waitFor();
      const text = await dialog.locator('.child-transparency-content').textContent();
      for (const expected of ['Ngày thường', 'Cuối tuần', '10, 5 và 1 phút', '60 giây', 'Vì sao ứng dụng bị chặn?', 'Vì sao website bị chặn?', 'SafeSearch', 'tongdai111.vn']) assert.ok(text.includes(expected), expected);
      await geometry(dialog);
      await child.keyboard.press('Escape');
      await dialog.waitFor({ state: 'hidden' });
    });

    await check(`${size} Child receives real demo audit changes with before/after pagination`, async () => {
      await go(parent, '/parent/apps');
      for (let index = 0; index < 4; index++) await parent.getByRole('switch', { name: 'Cho phép Google Chrome', exact: true }).click();
      await child.waitForFunction(key => JSON.parse(localStorage.getItem(key))?.audit.length >= 4, storageKey);
      const state = await readState(child);
      const dialog = await transparency(child);
      await dialog.getByRole('button', { name: 'Lịch sử', exact: true }).click();
      assert.deepEqual(await dialog.locator('.child-audit-list > li > strong').allTextContents(), state.audit.slice(0, 3).map(entry => entry.summary));
      const first = dialog.locator('.child-audit-list > li').first();
      await first.getByText('Trước', { exact: true }).waitFor();
      await first.getByText('Sau', { exact: true }).waitFor();
      await dialog.getByRole('button', { name: 'Trang sau', exact: true }).click();
      assert.equal(await dialog.locator('.child-audit-list > li').count(), 1);
      assert.equal(await dialog.getByRole('button', { name: 'Trang sau', exact: true }).isDisabled(), true);
      await geometry(dialog);
      await child.keyboard.press('Escape');
      await dialog.waitFor({ state: 'hidden' });
    });

    await check(`${size} Mistaken-block request reaches Parent and returns a response`, async () => {
      await go(child, '/child/requests');
      await child.getByRole('button', { name: 'Website', exact: true }).click();
      await child.getByLabel('Địa chỉ website', { exact: true }).fill('learning.example');
      await child.getByRole('button', { name: 'Báo chặn nhầm', exact: true }).click();
      await child.getByLabel('Lời nhắn (không bắt buộc)', { exact: true }).fill('Con cần học bài.');
      await child.getByRole('button', { name: 'Gửi yêu cầu', exact: true }).click();
      await child.getByRole('heading', { name: 'Đã gửi đến bố mẹ', exact: true }).waitFor();
      const state = await readState(child);
      const request = state.requests[0];
      assert.equal(request.website, 'learning.example');
      assert.equal(request.note, 'Báo chặn nhầm. Con cần học bài.');
      await go(parent, '/parent/requests');
      const card = parent.locator('.request-card').filter({ hasText: `${state.child.name} muốn truy cập learning.example.` });
      await card.getByRole('button', { name: 'Xem chi tiết', exact: true }).click();
      const detail = parent.getByRole('dialog', { name: 'Lời nhắn từ con', exact: true });
      await detail.getByText(request.note, { exact: true }).waitFor();
      await detail.getByRole('button', { name: 'Đồng ý', exact: true }).click();
      await child.getByRole('heading', { name: 'Bố mẹ đã đồng ý!', exact: true }).waitFor();
      await child.getByRole('button', { name: 'Về trang chính', exact: true }).click();
      await child.getByRole('navigation', { name: 'Điều hướng dành cho con' }).getByRole('link', { name: /^Thông báo/ }).click();
      await child.getByRole('button', { name: 'Đọc thông báo: Yêu cầu của con đã được đồng ý', exact: true }).first().waitFor();
      assert.equal((await readState(child)).requests.find(item => item.id === request.id)?.status, 'approved');
    });
    await context.close();
  }
} catch (error) {
  report.fatal = error.message;
  console.error(error.message);
} finally {
  await browser.close();
  await mkdir('docs/testing', { recursive: true });
  await writeFile('docs/testing/final-ui-results.json', JSON.stringify(report, null, 2));
}

console.log(`Final Child UI: ${report.checks.filter(check => check.passed).length}/${report.checks.length}; runtime errors: ${report.runtimeErrors.length}; screenshots: 0.`);
if (report.fatal || report.runtimeErrors.length || report.checks.some(check => !check.passed)) process.exitCode = 1;
