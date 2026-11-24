import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { chromium } from 'playwright';

const baseURL = process.env.UI_BASE_URL || 'http://127.0.0.1:5180';
const storageKey = 'openguard-kids-demo-v2';
const executablePath = process.env.PLAYWRIGHT_EXECUTABLE_PATH || [
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].find(existsSync);
const browser = await chromium.launch({ headless: true, ...(executablePath ? { executablePath } : {}) });
const runtimeErrors = [];
const failures = [];

async function run(name, check) {
  try {
    return await check();
  } catch (error) {
    failures.push(new Error(name, { cause: error }));
    console.error(`FAIL ${name}: ${error.message}`);
  }
}

async function newPage(width, height) {
  const context = await browser.newContext({ viewport: { width, height }, reducedMotion: 'reduce' });
  const page = await context.newPage();
  page.setDefaultTimeout(6000);
  page.on('pageerror', error => runtimeErrors.push(`${page.url()}: ${error.message}`));
  page.on('console', message => {
    if (message.type() === 'error') runtimeErrors.push(`${page.url()}: ${message.text()}`);
  });
  return page;
}

async function go(page, path) {
  const response = await page.goto(`${baseURL}${path}`, { waitUntil: 'domcontentloaded' });
  assert.ok(response?.ok(), `${path}: HTTP ${response?.status()}`);
  await page.getByRole('heading', { level: 1 }).waitFor();
  await page.evaluate(() => document.fonts.ready);
}

function button(scope, name) {
  return scope.getByRole('button', { name, exact: typeof name === 'string' });
}

function dialogOn(page) {
  return page.locator('.lq-dialog[role="dialog"][data-open]');
}

async function waitClosed(page) {
  await page.locator('.lq-dialog[role="dialog"]').waitFor({ state: 'detached' });
}

async function geometry(dialog, { allowBodyScroll = false } = {}) {
  await dialog.waitFor();
  const problems = await dialog.evaluate((popup, canScroll) => {
    const surface = popup.querySelector('.lq-dialog__surface');
    const header = popup.querySelector('.lq-dialog__header');
    const copy = header.querySelector('div');
    const close = header.querySelector('button');
    const body = popup.querySelector('.lq-dialog__body');
    const box = element => element.getBoundingClientRect();
    const outer = box(surface);
    const top = box(header);
    const content = box(copy);
    const closeBox = box(close);
    const bodyBox = box(body);
    const bad = [];
    const note = (condition, text) => { if (!condition) bad.push(text); };
    note(outer.left >= 8 && outer.right <= innerWidth - 8 && outer.top >= 8 && outer.bottom <= innerHeight - 8, 'surface exceeds viewport gutter');
    note(top.left - outer.left >= 14 && top.top - outer.top >= 14 && outer.right - top.right >= 14, 'header lacks surface padding');
    note(closeBox.width >= 30 && closeBox.height >= 30 && closeBox.left - content.right >= 8, 'header close button shrank or overlaps the title');
    note(bodyBox.top - top.bottom >= 8, 'body overlaps header');
    note(surface.scrollWidth <= surface.clientWidth + 1, 'surface scrolls horizontally');
    note(canScroll || surface.scrollHeight <= surface.clientHeight + 1, 'standard form requires internal scrolling');
    for (const el of popup.querySelectorAll('h2, p, button, input, textarea, .pager')) {
      const bounds = box(el);
      if (!bounds.width || !bounds.height) continue;
      const tag = `${el.tagName} ${(el.getAttribute('aria-label') || el.textContent || '').trim().slice(0, 40)}`;
      note(bounds.left >= outer.left && bounds.right <= outer.right, `${tag} lies outside the modal width`);
      note(canScroll || el.closest('.notification-scroll') || bounds.bottom <= outer.bottom, `${tag} lies below the modal`);
      if (el.textContent.trim() && el.clientWidth > 0) note(el.scrollWidth <= el.clientWidth + 2, `${tag} has clipped text`);
    }
    return bad;
  }, allowBodyScroll);
  assert.deepEqual(problems, [], `Dialog geometry (${await dialog.getByRole('heading').first().textContent()})`);
}

async function notificationGeometry(dialog) {
  await geometry(dialog);
  const problems = await dialog.evaluate(popup => {
    const list = popup.querySelector('.notification-scroll');
    const footer = popup.querySelector('.notification-footer');
    const pager = footer.querySelector('.pager');
    const actions = footer.querySelector('.dialog-actions');
    const listBox = list.getBoundingClientRect();
    const footerBox = footer.getBoundingClientRect();
    const actionsBox = actions.getBoundingClientRect();
    const issues = [];
    if (listBox.height <= 0 || listBox.bottom > footerBox.top + 1) issues.push('notifications and footer overlap');
    if (list.scrollWidth > list.clientWidth + 1) issues.push('notification list scrolls horizontally');
    if (pager) {
      const pagerBox = pager.getBoundingClientRect();
      if (pagerBox.left < footerBox.left - 1 || pagerBox.right > footerBox.right + 1 || pagerBox.top < footerBox.top || pagerBox.bottom + 6 > actionsBox.top) {
        issues.push('pagination overflows the footer or touches its actions');
      }
    }
    return issues;
  });
  assert.deepEqual(problems, [], 'Notification body and footer');
}

async function openNotifications(page) {
  await button(page, 'Thông báo').click();
  const dialog = page.getByRole('dialog', { name: 'Thông báo của gia đình', exact: true });
  await dialog.waitFor();
  return dialog;
}

async function notificationsAt(width, height) {
  const page = await newPage(width, height);
  try {
    await go(page, '/parent/apps');
    for (const app of ['Google Chrome', 'Microsoft Word', 'Minecraft']) {
      await page.getByRole('switch', { name: `Cho phép ${app}`, exact: true }).click();
    }
    const snapshot = await page.evaluate(key => JSON.parse(localStorage.getItem(key)), storageKey);
    assert.equal(snapshot.notifications.length, 5, 'Page count should come from real notification-producing actions');
    const dialog = await openNotifications(page);
    const items = dialog.getByRole('list', { name: 'Danh sách thông báo' }).getByRole('listitem');
    const pager = dialog.getByRole('navigation', { name: 'Phân trang' });
    const previous = button(pager, 'Trang trước');
    const next = button(pager, 'Trang sau');
    await notificationGeometry(dialog);
    assert.equal(await items.count(), 3);
    assert.ok(await pager.getByText('Trang 1 / 2', { exact: true }).isVisible());
    assert.ok(await previous.isDisabled());
    assert.ok(await next.isEnabled());
    await next.click();
    await pager.getByText('Trang 2 / 2', { exact: true }).waitFor();
    await notificationGeometry(dialog);
    assert.equal(await items.count(), 2);
    assert.ok(await dialog.getByText('Còn 45 phút hôm nay', { exact: true }).isVisible());
    assert.ok(await next.isDisabled());
    assert.ok(await previous.isEnabled());
    await previous.click();
    await pager.getByText('Trang 1 / 2', { exact: true }).waitFor();
    await next.click();
    await page.keyboard.press('Escape');
    await waitClosed(page);

    await openNotifications(page);
    assert.ok(await pager.getByText('Trang 1 / 2', { exact: true }).isVisible(), 'Reopening should return to the first page');
    await page.locator('.lq-dialog__backdrop').click({ position: { x: 4, y: 4 } });
    await waitClosed(page);
    await openNotifications(page);
    await button(dialog, 'Đóng hộp thoại thông báo').click();
    await waitClosed(page);
    await openNotifications(page);
    await button(dialog, 'Đóng').click();
    await waitClosed(page);
    await openNotifications(page);
    await button(dialog, 'Đánh dấu đã đọc').click();
    await waitClosed(page);
    await page.reload({ waitUntil: 'domcontentloaded' });
    await openNotifications(page);
    assert.ok(await button(dialog, 'Đánh dấu đã đọc').isDisabled());
    assert.equal(await dialog.getByText('Chưa đọc', { exact: true }).count(), 0);
    assert.ok(await page.evaluate(key => JSON.parse(localStorage.getItem(key)).notifications.every(notice => notice.read), storageKey));
    console.log(`PASS notification dialog ${width}×${height}: layout, pagination, dismissal, reopen and persistent read state`);
    return snapshot;
  } finally {
    await page.context().close();
  }
}

async function fixture(page, snapshot) {
  await page.evaluate(({ key, state }) => localStorage.setItem(key, JSON.stringify(state)), { key: storageKey, state: snapshot });
  await page.reload({ waitUntil: 'domcontentloaded' });
}

async function longAndEmptyNotifications(snapshot) {
  const page = await newPage(360, 500);
  try {
    await go(page, '/parent/overview');
    assert.ok(await page.evaluate(() => document.documentElement.scrollHeight > innerHeight));
    const longText = `Một thông báo dài về hoạt động của con. ${'Thông tin chi tiết dành cho gia đình. '.repeat(30)}https://example.test/${'a'.repeat(220)}`;
    await fixture(page, {
      ...snapshot,
      notifications: snapshot.notifications.map(notice => ({ ...notice, message: longText })),
    });
    const dialog = await openNotifications(page);
    await notificationGeometry(dialog);
    const list = dialog.locator('.notification-scroll');
    assert.ok(await list.evaluate(el => el.scrollHeight > el.clientHeight), 'Long notices should scroll inside the list');
    const pageScroll = await page.evaluate(() => window.scrollY);
    await page.mouse.move(3, 3);
    await page.mouse.wheel(0, 220);
    // Give the browser time to process the wheel event before comparing scroll positions.
    await page.waitForTimeout(75);
    assert.equal(await page.evaluate(() => window.scrollY), pageScroll, 'Opening the dialog must lock background scrolling');
    await list.evaluate(el => { el.scrollTop = el.scrollHeight; });
    assert.ok(await list.evaluate(el => el.scrollTop > 0));
    await button(dialog, 'Trang sau').click();
    await dialog.getByText('Trang 2 / 2', { exact: true }).waitFor();
    assert.equal(await list.evaluate(el => el.scrollTop), 0, 'New notification page should start at the top');
    await button(dialog, 'Đóng').click();
    await waitClosed(page);

    await fixture(page, { ...snapshot, notifications: [] });
    await openNotifications(page);
    assert.ok(await dialog.getByText('Chưa có thông báo mới.', { exact: true }).isVisible());
    assert.equal(await dialog.getByRole('navigation', { name: 'Phân trang' }).count(), 0);
    assert.ok(await button(dialog, 'Đánh dấu đã đọc').isDisabled());
    console.log('PASS notification stress: short viewport, long URLs, independent list scroll, locked background and empty state');
  } finally {
    await page.context().close();
  }
}

const parentDialogs = [
  { route: 'apps', trigger: 'Chỉnh sửa Google Chrome' },
  { route: 'web-filter', trigger: 'Thêm website' },
  { route: 'web-filter', trigger: 'Xóa tiktok.com' },
  { route: 'device', trigger: 'Đổi giới hạn' },
  { route: 'device', trigger: 'Khóa máy' },
  { route: 'remote', trigger: 'Khóa máy' },
  { route: 'profile', trigger: 'Đặt lại dữ liệu demo' },
  { route: 'requests', trigger: 'Xem chi tiết' },
];

async function parentModalMatrix(width, height) {
  const page = await newPage(width, height);
  try {
    for (const { route, trigger } of parentDialogs) {
      await go(page, `/parent/${route}`);
      if (route === 'profile' && width <= 1000) await page.getByRole('tab', { name: 'Cài đặt', exact: true }).click();
      await button(page, trigger).first().click();
      const dialog = dialogOn(page);
      if (route === 'apps') {
        const schedule = dialog.getByRole('switch', { name: 'Áp dụng khung giờ', exact: true });
        await schedule.click();
        await dialog.getByLabel('Bắt đầu', { exact: true }).waitFor();
      }
      await geometry(dialog);
      await page.keyboard.press('Escape');
      await waitClosed(page);
    }
    console.log(`PASS ${parentDialogs.length} parent modal layouts at ${width}×${height}`);
  } finally {
    await page.context().close();
  }
}

async function childDetails(snapshot) {
  const page = await newPage(480, 600);
  try {
    await go(page, '/child/notifications');
    await button(page, 'Đọc thông báo: Còn 45 phút hôm nay').click();
    const dialog = dialogOn(page);
    await geometry(dialog);
    await button(dialog, 'Đóng').click();
    await waitClosed(page);
    const longText = `Chi tiết thông báo ${'dài hơn để cần cuộn. '.repeat(100)}https://example.test/${'b'.repeat(220)}`;
    await fixture(page, {
      ...snapshot,
      notifications: [{ ...snapshot.notifications[0], title: `Thông báo ${'dài'.repeat(30)}`, message: longText }],
    });
    await button(page, /^Đọc thông báo: Thông báo/).click();
    await geometry(dialog, { allowBodyScroll: true });
    const surface = dialog.locator('.lq-dialog__surface');
    assert.ok(await surface.evaluate(el => el.scrollHeight > el.clientHeight));
    await button(dialog, 'Đóng').click();
    await waitClosed(page);
    console.log('PASS Child notification details at 480×600, including scrollable long content');
  } finally {
    await page.context().close();
  }
}

try {
  const desktop = await run('Desktop notifications', () => notificationsAt(1440, 900));
  const mobile = await run('Mobile notifications', () => notificationsAt(393, 852));
  const snapshot = desktop ?? mobile;
  if (snapshot) await run('Notification stress', () => longAndEmptyNotifications(snapshot));
  await run('Desktop modal matrix', () => parentModalMatrix(1440, 900));
  await run('Mobile modal matrix', () => parentModalMatrix(360, 800));
  if (snapshot) await run('Child notification detail', () => childDetails(snapshot));
  assert.deepEqual(runtimeErrors, [], 'Dialog interactions produced runtime errors');
  if (failures.length) throw new AggregateError(failures, 'Dialog regression failed');
} finally {
  await browser.close();
}
