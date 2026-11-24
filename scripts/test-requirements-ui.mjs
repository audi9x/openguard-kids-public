import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { mkdir, writeFile } from 'node:fs/promises';
import { chromium } from 'playwright';

// Read saved demo data to assert outcomes. Every application mutation below
// is performed through its normal form, button or confirmation dialog.
const baseURL = process.env.UI_BASE_URL || 'http://127.0.0.1:5180';
const storageKey = 'openguard-kids-demo-v2';
const viewports = [
  { width: 1920, height: 1080 },
  { width: 1440, height: 900 },
  { width: 1536, height: 864 },
  { width: 393, height: 852 },
  { width: 360, height: 800 },
];
const executablePath = process.env.PLAYWRIGHT_EXECUTABLE_PATH || [
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].find(existsSync);
const report = {
  startedAt: new Date().toISOString(),
  finishedAt: null,
  baseURL,
  browser: null,
  viewports,
  checks: [],
  runtimeErrors: [],
  screenshots: 0,
};
const browser = await chromium.launch({
  headless: true,
  ...(executablePath ? { executablePath } : {}),
});
report.browser = browser.version();

async function check(viewport, name, action) {
  const entry = { viewport, name, status: 'passed' };
  try {
    await action();
    console.log(`PASS ${viewport.width}×${viewport.height} · ${name}`);
  } catch (error) {
    entry.status = 'failed';
    entry.error = error instanceof Error ? error.message : String(error);
    throw error;
  } finally {
    report.checks.push(entry);
  }
}

async function go(page, route) {
  const response = await page.goto(`${baseURL}/parent/${route}`, { waitUntil: 'domcontentloaded' });
  assert.ok(response?.ok(), `${route} should return a successful response`);
  await page.getByRole('heading', { level: 1 }).waitFor();
  await page.evaluate(() => document.fonts.ready);
}

async function readState(page) {
  return page.evaluate(key => JSON.parse(localStorage.getItem(key) || 'null'), storageKey);
}

async function waitState(page, predicate, message) {
  for (let attempt = 0; attempt < 40; attempt++) {
    const value = await readState(page);
    if (value && predicate(value)) return value;
    await page.waitForTimeout(50);
  }
  assert.fail(message);
}

async function profileSettings(page, viewport) {
  await go(page, 'profile');
  if (viewport.width <= 1000) {
    await page.getByRole('tab', { name: 'Cài đặt', exact: true }).click();
    await page.getByRole('button', { name: 'Quyền riêng tư', exact: true }).waitFor();
  }
}

async function pageGeometry(page, viewport) {
  const dimensions = await page.evaluate(() => ({
    width: document.documentElement.scrollWidth,
    height: document.documentElement.scrollHeight,
  }));
  assert.ok(dimensions.width <= viewport.width, `Page has horizontal overflow: ${JSON.stringify(dimensions)}`);
  if (viewport.width !== 360) {
    assert.ok(dimensions.height <= viewport.height, `Page scrolls at target viewport: ${JSON.stringify(dimensions)}`);
  }
}

async function dialogGeometry(dialog, viewport) {
  await dialog.waitFor({ state: 'visible' });
  const result = await dialog.evaluate(element => {
    const surface = element.querySelector('.lq-dialog__surface');
    const bounds = surface.getBoundingClientRect();
    const issues = [];
    for (const control of element.querySelectorAll('h2,h3,button,p,strong,dt,dd,select,input')) {
      const rect = control.getBoundingClientRect();
      if (!rect.width || !rect.height) continue;
      if (rect.left < bounds.left - 1 || rect.right > bounds.right + 1) {
        issues.push(`Outside dialog horizontally: ${control.textContent.trim().slice(0, 75)}`);
      }
      if (!(control instanceof HTMLInputElement) && control.scrollWidth > control.clientWidth + 2) {
        issues.push(`Clipped horizontally: ${control.textContent.trim().slice(0, 75)}`);
      }
    }
    return { top: bounds.top, bottom: bounds.bottom, left: bounds.left, right: bounds.right, issues };
  });
  assert.ok(result.top >= 10 && result.bottom <= viewport.height - 10, `Dialog exceeds viewport: ${JSON.stringify(result)}`);
  assert.ok(result.left >= 10 && result.right <= viewport.width - 10, `Dialog lacks side gutters: ${JSON.stringify(result)}`);
  assert.deepEqual(result.issues, []);
}

async function reportTab(dialog, name, heading, viewport) {
  await dialog.getByRole('button', { name, exact: true }).click();
  await dialog.getByRole('heading', { name: heading, exact: true }).waitFor();
  await dialogGeometry(dialog, viewport);
}

try {
  for (const viewport of viewports) {
    const context = await browser.newContext({ viewport, reducedMotion: 'reduce' });
    const page = await context.newPage();
    page.setDefaultTimeout(7000);
    page.on('pageerror', error => report.runtimeErrors.push({ url: page.url(), message: error.message }));
    page.on('console', message => {
      if (message.type() === 'error') report.runtimeErrors.push({ url: page.url(), message: message.text() });
    });
    try {
      await profileSettings(page, viewport);
      await page.getByRole('button', { name: 'Đặt lại dữ liệu demo', exact: true }).click();
      const reset = page.getByRole('dialog', { name: 'Đặt lại dữ liệu demo?', exact: true });
      await reset.getByRole('button', { name: 'Đặt lại dữ liệu', exact: true }).click();
      await reset.waitFor({ state: 'hidden' });
      await waitState(page, state => state.device.dailyLimitMinutes === 120 && state.audit.length === 0, 'UI reset should restore the seed state');

      await check(viewport, 'Privacy dialog, close controls and Profile layout', async () => {
        await pageGeometry(page, viewport);
        await page.getByRole('button', { name: 'Quyền riêng tư', exact: true }).click();
        const privacy = page.getByRole('dialog', { name: 'Quyền riêng tư của gia đình', exact: true });
        await privacy.getByRole('heading', { name: 'Dữ liệu của bản demo', exact: true }).waitFor();
        assert.equal(await privacy.getByRole('heading', { level: 3 }).count(), 5);
        await dialogGeometry(privacy, viewport);
        await page.keyboard.press('Escape');
        await privacy.waitFor({ state: 'hidden' });
        await page.getByRole('button', { name: 'Quyền riêng tư', exact: true }).click();
        await privacy.getByRole('button', { name: 'Đã hiểu', exact: true }).click();
        await privacy.waitFor({ state: 'hidden' });
      });

      await check(viewport, 'Report app/domain/block tabs and app pagination', async () => {
        await go(page, 'reports');
        await pageGeometry(page, viewport);
        await page.getByRole('button', { name: 'Chi tiết báo cáo', exact: true }).click();
        const details = page.getByRole('dialog', { name: 'Chi tiết hoạt động', exact: true });
        await reportTab(details, 'Ứng dụng', 'Top 10 ứng dụng', viewport);
        assert.equal(await details.locator('.requirements-metric').count(), 3);
        const pager = details.getByRole('navigation', { name: 'Phân trang', exact: true });
        assert.equal(await pager.getByRole('button', { name: 'Trang trước', exact: true }).isDisabled(), true);
        await pager.getByRole('button', { name: 'Trang sau', exact: true }).click();
        await pager.getByText('Trang 2 / 2', { exact: true }).waitFor();
        assert.equal(await details.locator('.requirements-metric').count(), 1);
        assert.equal(await pager.getByRole('button', { name: 'Trang sau', exact: true }).isDisabled(), true);
        await dialogGeometry(details, viewport);
        await reportTab(details, 'Tên miền', 'Top 10 tên miền', viewport);
        assert.equal(await details.locator('.requirements-metric').count(), 3);
        await details.getByText('wikipedia.org', { exact: true }).waitFor();
        assert.equal(await details.getByRole('navigation', { name: 'Phân trang', exact: true }).count(), 0);
        await reportTab(details, 'Lượt chặn', '2 lượt chặn website mẫu', viewport);
        await details.getByText('example.com', { exact: true }).waitFor();
        await reportTab(details, 'Đổi luật', 'Nhật ký thay đổi quy tắc', viewport);
        await details.getByRole('heading', { name: 'Chưa có dữ liệu', exact: true }).waitFor();
        await details.getByRole('button', { name: 'Đóng', exact: true }).click();
        await details.waitFor({ state: 'hidden' });
      });

      let granted;
      await check(viewport, 'Remote grant cancel and explicit confirmation', async () => {
        await go(page, 'remote');
        await pageGeometry(page, viewport);
        const original = await readState(page);
        const trigger = page.getByRole('button', { name: 'Thêm 15 phút', exact: true });
        const confirm = page.getByRole('dialog', { name: 'Thêm 15 phút?', exact: true });
        await trigger.click();
        await dialogGeometry(confirm, viewport);
        await confirm.getByRole('button', { name: 'Hủy', exact: true }).click();
        await confirm.waitFor({ state: 'hidden' });
        assert.deepEqual(await readState(page), original, 'Cancelled grant must preserve state');
        for (let count = 1; count <= 4; count++) {
          await trigger.click();
          await confirm.getByRole('button', { name: 'Thêm 15 phút', exact: true }).click();
          await confirm.waitFor({ state: 'hidden' });
          granted = await waitState(page, state => state.device.dailyLimitMinutes === original.device.dailyLimitMinutes + count * 15, 'Confirmed grant should add exactly 15 minutes');
          assert.equal(granted.audit.length, count);
          assert.equal(granted.policy.revision, original.policy.revision + count);
        }
        assert.equal(granted.device.usedMinutes, original.device.usedMinutes);
      });

      await check(viewport, 'Unchanged weekly schedule preserves extra time and audit revision', async () => {
        await go(page, 'apps');
        await pageGeometry(page, viewport);
        await page.getByRole('button', { name: 'Lịch tuần', exact: true }).click();
        const timePolicy = page.getByRole('dialog', { name: 'Lịch sử dụng trong tuần', exact: true });
        await dialogGeometry(timePolicy, viewport);
        assert.equal(await timePolicy.locator('.time-policy-slot').count(), 48);
        await timePolicy.getByRole('button', { name: 'Lưu lịch tuần', exact: true }).click();
        await timePolicy.waitFor({ state: 'hidden' });
        const unchanged = await readState(page);
        assert.equal(unchanged.device.dailyLimitMinutes, granted.device.dailyLimitMinutes);
        assert.equal(unchanged.policy.revision, granted.policy.revision);
        assert.deepEqual(unchanged.audit, granted.audit);
        assert.deepEqual(unchanged.policy.time, granted.policy.time);
      });

      await check(viewport, 'Readable policy history and final partial audit page', async () => {
        await go(page, 'reports');
        await page.getByRole('button', { name: 'Chi tiết báo cáo', exact: true }).click();
        const details = page.getByRole('dialog', { name: 'Chi tiết hoạt động', exact: true });
        await reportTab(details, 'Đổi luật', 'Nhật ký thay đổi quy tắc', viewport);
        assert.equal(await details.locator('.requirements-audit').count(), 3);
        const first = details.locator('.requirements-audit').first();
        await first.getByText('Giới hạn hôm nay', { exact: true }).waitFor();
        await first.getByText('Trước thay đổi', { exact: true }).waitFor();
        await first.getByText('Sau thay đổi', { exact: true }).waitFor();
        assert.match(await first.textContent(), new RegExp(granted.parent.name));
        const pager = details.getByRole('navigation', { name: 'Phân trang', exact: true });
        await pager.getByRole('button', { name: 'Trang sau', exact: true }).click();
        await pager.getByText('Trang 2 / 2', { exact: true }).waitFor();
        assert.equal(await details.locator('.requirements-audit').count(), 1);
        assert.equal(await pager.getByRole('button', { name: 'Trang sau', exact: true }).isDisabled(), true);
        await dialogGeometry(details, viewport);
        await pager.getByRole('button', { name: 'Trang trước', exact: true }).click();
        await pager.getByText('Trang 1 / 2', { exact: true }).waitFor();
        await page.keyboard.press('Escape');
        await details.waitFor({ state: 'hidden' });
      });

      await check(viewport, 'Delete activity cancel, confirm, persistence and empty reports', async () => {
        await profileSettings(page, viewport);
        await pageGeometry(page, viewport);
        const previous = await readState(page);
        const trigger = page.getByRole('button', { name: 'Xóa dữ liệu hoạt động demo', exact: true });
        const deletion = page.getByRole('dialog', { name: 'Xóa dữ liệu hoạt động demo?', exact: true });
        await trigger.click();
        await dialogGeometry(deletion, viewport);
        await deletion.getByRole('button', { name: 'Hủy', exact: true }).click();
        await deletion.waitFor({ state: 'hidden' });
        assert.deepEqual(await readState(page), previous, 'Cancelled deletion must preserve state');
        await trigger.click();
        await deletion.getByRole('button', { name: 'Xóa hoạt động demo', exact: true }).click();
        await deletion.waitFor({ state: 'hidden' });
        const cleared = await waitState(page, state => state.activity.length === 0 && state.domainUsage.length === 0, 'Deletion should clear activity');
        assert.deepEqual(cleared.parent, previous.parent);
        assert.deepEqual(cleared.child, previous.child);
        assert.deepEqual(cleared.policy, previous.policy);
        assert.deepEqual(cleared.audit, previous.audit);
        assert.deepEqual(cleared.webFilter, previous.webFilter);
        assert.equal(cleared.device.dailyLimitMinutes, previous.device.dailyLimitMinutes);
        assert.equal(cleared.device.usedMinutes, 0);
        assert.ok(cleared.apps.every(app => app.usedMinutes === 0));
        assert.deepEqual(cleared.requests, []);
        assert.deepEqual(cleared.notifications, []);
        assert.deepEqual(cleared.reports, { today: [], week: [], month: [] });
        await page.reload({ waitUntil: 'domcontentloaded' });
        await page.getByRole('heading', { level: 1 }).waitFor();
        assert.deepEqual(await readState(page), cleared, 'Deletion must persist after reload');
        await go(page, 'reports');
        await page.getByRole('button', { name: 'Chi tiết báo cáo', exact: true }).click();
        const details = page.getByRole('dialog', { name: 'Chi tiết hoạt động', exact: true });
        for (const [tab, heading] of [['Ứng dụng', 'Top 10 ứng dụng'], ['Tên miền', 'Top 10 tên miền'], ['Lượt chặn', '0 lượt chặn website mẫu']]) {
          await reportTab(details, tab, heading, viewport);
          await details.getByRole('heading', { name: 'Chưa có dữ liệu', exact: true }).waitFor();
          assert.equal(await details.getByRole('navigation', { name: 'Phân trang', exact: true }).count(), 0);
        }
        await details.getByRole('button', { name: 'Đóng', exact: true }).click();
        await details.waitFor({ state: 'hidden' });
      });
    } finally {
      await context.close();
    }
  }
  assert.deepEqual(report.runtimeErrors, [], 'Browser should have no runtime or console errors');
} catch (error) {
  process.exitCode = 1;
  console.error(error instanceof Error ? error.message : error);
} finally {
  report.finishedAt = new Date().toISOString();
  await mkdir('docs/testing', { recursive: true });
  await writeFile('docs/testing/ui-requirements-results.json', JSON.stringify(report, null, 2) + '\n', 'utf8');
  await browser.close();
  const passed = report.checks.filter(check => check.status === 'passed').length;
  console.log(`Requirements UI: ${passed}/${report.checks.length} checks passed; runtime errors: ${report.runtimeErrors.length}; screenshots: 0.`);
}
