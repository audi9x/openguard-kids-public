import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { existsSync } from 'node:fs';
import { mkdir, writeFile } from 'node:fs/promises';

// Functional/DOM checks only. This script never takes screenshots or writes
// hidden application state; all demo mutations below happen through the UI.
const baseURL = process.env.UI_BASE_URL || 'http://127.0.0.1:5180';
const storageKey = 'openguard-kids-demo-v2';
const executablePath = process.env.PLAYWRIGHT_EXECUTABLE_PATH || [
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].find(existsSync);
const browser = await chromium.launch({ headless: true, args: ['--disable-lcd-text'], ...(executablePath ? { executablePath } : {}) });
const report = { checkedAt: new Date().toISOString(), browser: browser.version(), functional: [], responsive: [], runtimeErrors: [], screenshots: [] };
const parentRoutes = ['overview', 'apps', 'web-filter', 'reports', 'requests', 'remote', 'profile', 'device'];
const desktopNavigation = [
  ['Tổng quan', 'overview'], ['Ứng dụng & Khung giờ', 'apps'], ['Lọc web', 'web-filter'],
  ['Báo cáo', 'reports'], ['Yêu cầu', 'requests'], ['Điều khiển từ xa', 'remote'], ['Hồ sơ', 'profile'],
];
const mobileNavigation = [['Tổng quan', 'overview'], ['Thiết bị', 'device'], ['Yêu cầu', 'requests'], ['Báo cáo', 'reports'], ['Cài đặt', 'profile']];
const contexts = [];

function watch(page) {
  page.setDefaultTimeout(6000);
  page.on('pageerror', error => report.runtimeErrors.push({ url: page.url(), message: error.message }));
  page.on('console', message => {
    const expectedSignedOut = message.location().url?.includes('/api/auth/session') && /401/.test(message.text());
    if (message.type() === 'error' && !expectedSignedOut) report.runtimeErrors.push({ url: page.url(), message: message.text() });
  });
  return page;
}
async function context(viewport) {
  const created = await browser.newContext({ viewport, deviceScaleFactor: 1, reducedMotion: 'reduce' });
  contexts.push(created);
  return created;
}
async function go(page, path) {
  const response = await page.goto(`${baseURL}${path}`, { waitUntil: 'domcontentloaded' });
  assert.ok(response?.ok(), `${path}: HTTP ${response?.status()}`);
  if (path.startsWith('/parent')) {
    await page.waitForFunction(() => location.pathname === '/login' || !!document.querySelector('.parent-app'));
    if (new URL(page.url()).pathname === '/login') {
      await page.getByRole('button', { name: 'Xem bản demo', exact: true }).click();
      await page.waitForURL('**/parent/overview');
      if (path !== '/parent/overview') await page.goto(`${baseURL}${path}`, { waitUntil: 'domcontentloaded' });
    }
  }
  await (path.startsWith('/parent') ? page.locator('.parent-app').getByRole('heading', { level: 1 }) : page.getByRole('heading', { level: 1 })).waitFor();
  await page.evaluate(() => document.fonts.ready);
}
async function visible(locator) { await locator.waitFor({ state: 'visible' }); }
const openDialog = page => page.locator('[role="dialog"][data-open]');
const closedDialog = page => page.locator('.lq-dialog').waitFor({ state: 'detached' });
async function active(locator, attribute, value) {
  await locator.and(locator.page().locator(`[${attribute}="${value}"]`)).waitFor();
}
async function stored(page) { return page.evaluate(key => JSON.parse(localStorage.getItem(key) || 'null'), storageKey); }
async function waitState(page, predicate, message = 'State did not update') {
  for (let attempt = 0; attempt < 40; attempt++) {
    const value = await stored(page);
    if (value && predicate(value)) return value;
    await page.waitForTimeout(50);
  }
  assert.fail(message);
}
async function run(name, check) {
  try { await check(); report.functional.push({ name, passed: true }); console.log(`PASS ${name}`); }
  catch (error) { report.functional.push({ name, passed: false, error: error.message }); console.log(`FAIL ${name}: ${error.message.split('\n')[0]}`); }
}
async function confirm(page, trigger, confirmLabel = trigger) {
  await page.getByRole('button', { name: trigger, exact: true }).click();
  const dialog = openDialog(page);
  await visible(dialog);
  await dialog.getByRole('button', { name: confirmLabel, exact: true }).click();
  await closedDialog(page);
}
async function resetFromUI(page) {
  await go(page, '/parent/profile');
  await confirm(page, 'Đặt lại dữ liệu demo', 'Đặt lại dữ liệu');
  return waitState(page, value => value.parent.name === 'Minh' && value.child.name === 'An' && value.device.dailyLimitMinutes === 120 && value.requests.length === 3);
}

try {
  const shared = await context({ width: 1536, height: 864 });
  const parent = watch(await shared.newPage());
  const child = watch(await shared.newPage());
  await child.setViewportSize({ width: 480, height: 600 });

  await run('Desktop: all seven sidebar destinations and active state', async () => {
    await go(parent, '/parent/overview');
    const nav = parent.getByRole('navigation', { name: 'Điều hướng chính', exact: true });
    assert.equal(await nav.getByRole('link').count(), 7);
    for (const [label, route] of desktopNavigation) {
      const link = nav.getByRole('link', { name: new RegExp(`^${label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}`) });
      await link.click();
      await parent.waitForURL(`**/parent/${route}`);
      await active(link, 'aria-current', 'page');
      await visible(parent.getByRole('heading', { level: 1 }));
    }
  });

  await run('Reset: defaults restored through confirmation', async () => {
    const state = await resetFromUI(parent);
    assert.equal(state.device.usedMinutes, 75);
    assert.equal(state.apps.length, 6);
    assert.equal(state.webFilter.rules.length, 3);
  });

  await run('Applications: toggle, limit, schedule, save and cancel', async () => {
    await go(parent, '/parent/apps');
    const access = parent.getByRole('switch', { name: 'Cho phép Google Chrome', exact: true });
    await access.click();
    await waitState(parent, state => !state.apps.find(app => app.id === 'chrome').allowed);
    assert.equal(await access.getAttribute('aria-checked'), 'false');
    await access.click();
    await waitState(parent, state => state.apps.find(app => app.id === 'chrome').allowed);
    await parent.getByRole('button', { name: 'Chỉnh sửa Google Chrome', exact: true }).click();
    let dialog = openDialog(parent);
    await dialog.getByLabel('Số phút mỗi ngày', { exact: true }).fill('60');
    await dialog.getByRole('switch', { name: 'Áp dụng khung giờ', exact: true }).click();
    await dialog.getByLabel('Bắt đầu', { exact: true }).fill('08:30');
    await dialog.getByLabel('Kết thúc', { exact: true }).fill('19:00');
    await dialog.getByRole('button', { name: 'Lưu thay đổi', exact: true }).click();
    await dialog.waitFor({ state: 'hidden' });
    const saved = await waitState(parent, state => state.apps.find(app => app.id === 'chrome').limitMinutes === 60);
    assert.equal(saved.apps.find(app => app.id === 'chrome').scheduleEnabled, true);
    assert.deepEqual(saved.apps.find(app => app.id === 'chrome').schedule, { start: '08:30', end: '19:00' });
    await parent.getByRole('button', { name: 'Chỉnh sửa Google Chrome', exact: true }).click();
    dialog = openDialog(parent);
    await dialog.getByLabel('Số phút mỗi ngày', { exact: true }).fill('90');
    await dialog.getByRole('button', { name: 'Hủy', exact: true }).click();
    assert.equal((await stored(parent)).apps.find(app => app.id === 'chrome').limitMinutes, 60);
  });

  await run('Web filter: invalid/valid add, toggles, delete confirmation and cancel', async () => {
    await go(parent, '/parent/web-filter');
    await parent.getByRole('button', { name: 'Thêm website', exact: true }).click();
    const dialog = openDialog(parent);
    await dialog.getByLabel('Tên miền website', { exact: true }).fill('không phải website');
    await dialog.getByRole('button', { name: 'Thêm vào bộ lọc', exact: true }).click();
    await visible(dialog.getByRole('alert'));
    assert.equal((await stored(parent)).webFilter.rules.length, 3);
    await dialog.getByLabel('Tên miền website', { exact: true }).fill('https://demo-openguard.example');
    await dialog.getByRole('button', { name: 'Thêm vào bộ lọc', exact: true }).click();
    await dialog.waitFor({ state: 'hidden' });
    await waitState(parent, state => state.webFilter.rules.some(rule => rule.hostname === 'demo-openguard.example'));
    await visible(parent.getByRole('heading', { name: 'demo-openguard.example', exact: true }));
    await parent.getByRole('switch', { name: 'Chặn demo-openguard.example', exact: true }).click();
    await waitState(parent, state => state.webFilter.rules.find(rule => rule.hostname === 'demo-openguard.example').enabled === false);
    await parent.getByRole('switch', { name: 'Bật bộ lọc web', exact: true }).click();
    await waitState(parent, state => state.webFilter.enabled === false);
    await parent.getByRole('switch', { name: 'Bật bộ lọc web', exact: true }).click();
    await waitState(parent, state => state.webFilter.enabled === true);
    await parent.getByRole('button', { name: 'Xóa demo-openguard.example', exact: true }).click();
    await openDialog(parent).getByRole('button', { name: 'Hủy', exact: true }).click();
    assert.ok((await stored(parent)).webFilter.rules.some(rule => rule.hostname === 'demo-openguard.example'));
    await confirm(parent, 'Xóa demo-openguard.example', 'Xóa website');
    await waitState(parent, state => !state.webFilter.rules.some(rule => rule.hostname === 'demo-openguard.example'));
  });

  await run('Reports: period selection changes chart data', async () => {
    await go(parent, '/parent/reports');
    const chart = parent.getByRole('img', { name: /^Biểu đồ thời gian sử dụng:/ });
    const today = await chart.getAttribute('aria-label');
    await parent.getByRole('button', { name: '7 ngày', exact: true }).click();
    const week = await chart.getAttribute('aria-label');
    await parent.getByRole('button', { name: '30 ngày', exact: true }).click();
    const month = await chart.getAttribute('aria-label');
    assert.notEqual(today, week);
    assert.notEqual(week, month);
    await visible(parent.getByRole('heading', { name: 'Nhật ký gần đây', exact: true }));
  });

  await run('Requests: approve time/website, reject app, history and empty state', async () => {
    await go(parent, '/parent/requests');
    const before = await stored(parent);
    await parent.getByRole('button', { name: 'Đồng ý An muốn dùng thêm 15 phút.', exact: true }).click();
    await waitState(parent, state => state.requests.find(request => request.id === 'request-time-15').status === 'approved');
    assert.equal((await stored(parent)).device.dailyLimitMinutes, before.device.dailyLimitMinutes + 15);
    await parent.getByRole('button', { name: 'Từ chối An muốn mở YouTube.', exact: true }).click();
    await waitState(parent, state => state.requests.find(request => request.id === 'request-youtube').status === 'rejected');
    await parent.getByRole('button', { name: 'Đồng ý An muốn truy cập crazygames.com.', exact: true }).click();
    const after = await waitState(parent, state => state.requests.every(request => request.status !== 'pending'));
    assert.equal(after.webFilter.rules.some(rule => rule.hostname === 'crazygames.com'), false);
    assert.ok(after.notifications.length > before.notifications.length);
    await visible(parent.getByRole('heading', { name: 'Mọi yêu cầu đã được xem', exact: true }));
    await parent.getByRole('button', { name: 'Đã xử lý', exact: true }).click();
    assert.equal(await parent.getByRole('button', { name: /^Đồng ý An/ }).count(), 0);
    await parent.getByRole('button', { name: 'Xem chi tiết', exact: true }).first().click();
    await visible(parent.getByRole('dialog', { name: 'Lời nhắn từ con', exact: true }));
    await openDialog(parent).getByRole('button', { name: 'Đóng', exact: true }).click();
  });

  await run('Remote controls: confirm/cancel lock, unlock, pause, resume and break', async () => {
    await go(parent, '/parent/remote');
    await parent.getByRole('button', { name: 'Khóa máy', exact: true }).click();
    await openDialog(parent).getByRole('button', { name: 'Hủy', exact: true }).click();
    await closedDialog(parent);
    assert.equal((await stored(parent)).device.locked, false);
    await confirm(parent, 'Khóa máy');
    await waitState(parent, state => state.device.locked);
    await visible(parent.getByText('Đã khóa', { exact: true }));
    await confirm(parent, 'Mở khóa', 'Mở khóa máy');
    await waitState(parent, state => !state.device.locked);
    await confirm(parent, 'Tạm dừng giới hạn');
    await waitState(parent, state => state.device.paused);
    await confirm(parent, 'Tiếp tục áp dụng');
    await waitState(parent, state => !state.device.paused);
    await confirm(parent, 'Nghỉ 15 phút', 'Cho nghỉ 15 phút');
    const onBreak = await waitState(parent, state => !!state.device.breakUntil);
    assert.ok(Date.parse(onBreak.device.breakUntil) > Date.now());
    await confirm(parent, 'Kết thúc nghỉ', 'Kết thúc giờ nghỉ');
    await waitState(parent, state => state.device.breakUntil === null);
  });

  await run('Profile: cancel, save, preference and reload persistence', async () => {
    await go(parent, '/parent/profile');
    await parent.getByLabel('Tên phụ huynh', { exact: true }).fill('Tên chưa lưu');
    await parent.getByRole('button', { name: 'Hủy thay đổi', exact: true }).click();
    assert.equal(await parent.getByLabel('Tên phụ huynh', { exact: true }).inputValue(), 'Minh');
    await parent.getByLabel('Tên phụ huynh', { exact: true }).fill('Minh Nguyễn');
    await parent.getByLabel('Email', { exact: true }).fill('minh.demo@example.com');
    await parent.getByLabel('Tên của con', { exact: true }).fill('An Nhiên');
    await parent.getByLabel('Độ tuổi', { exact: true }).fill('11');
    await parent.getByLabel('Thiết bị liên kết', { exact: true }).fill('An-Laptop');
    await parent.getByRole('switch', { name: 'Nhận thông báo từ con', exact: true }).click();
    await parent.getByRole('button', { name: 'Lưu hồ sơ', exact: true }).click();
    const after = await waitState(parent, state => state.child.name === 'An Nhiên');
    assert.equal(after.parent.name, 'Minh Nguyễn');
    assert.equal(after.parent.notificationsEnabled, false);
    await parent.reload({ waitUntil: 'networkidle' });
    assert.equal(await parent.getByLabel('Tên của con', { exact: true }).inputValue(), 'An Nhiên');
    assert.equal(await parent.getByLabel('Thiết bị liên kết', { exact: true }).inputValue(), 'An-Laptop');
  });

  await run('Device: daily limit save and cancel', async () => {
    await go(parent, '/parent/device');
    await parent.getByRole('button', { name: 'Đổi giới hạn', exact: true }).click();
    let dialog = openDialog(parent);
    await dialog.getByLabel('Số phút mỗi ngày', { exact: true }).fill('150');
    await dialog.getByRole('button', { name: 'Lưu giới hạn', exact: true }).click();
    await waitState(parent, state => state.device.dailyLimitMinutes === 150);
    await parent.getByRole('button', { name: 'Đổi giới hạn', exact: true }).click();
    dialog = openDialog(parent);
    await dialog.getByLabel('Số phút mỗi ngày', { exact: true }).fill('180');
    await dialog.getByRole('button', { name: 'Hủy', exact: true }).click();
    assert.equal((await stored(parent)).device.dailyLimitMinutes, 150);
  });

  await run('Child: three navigation destinations', async () => {
    await go(child, '/child');
    const nav = child.getByRole('navigation', { name: 'Điều hướng dành cho con', exact: true });
    for (const [label, path] of [['Yêu cầu', '/child/requests'], ['Thông báo', '/child/notifications'], ['Trang chính', '/child']]) {
      const link = nav.getByRole('link', { name: new RegExp(`^${label}`) });
      await link.click();
      await child.waitForURL(`${baseURL}${path}`);
      await active(link, 'aria-current', 'page');
      await visible(child.getByRole('heading', { level: 1 }));
    }
  });

  await run('Parent ↔ child: request15, approve in another tab, remaining+15 and notification', async () => {
    await go(parent, '/parent/requests');
    await go(child, '/child/requests');
    const before = await stored(child);
    const note = 'Con xin thêm thời gian để hoàn thành bài tập demo.';
    await child.getByRole('button', { name: '30 phút', exact: true }).click();
    await child.getByRole('button', { name: '15 phút', exact: true }).click();
    await child.getByLabel('Lời nhắn (không bắt buộc)', { exact: true }).fill(note);
    await child.getByRole('button', { name: 'Gửi yêu cầu', exact: true }).click();
    await visible(child.getByRole('heading', { name: 'Đã gửi đến bố mẹ', exact: true }));
    const sent = await waitState(child, state => state.requests.some(request => request.note === note && request.status === 'pending'));
    const sentId = sent.requests.find(request => request.note === note).id;
    await parent.getByRole('button', { name: `Đồng ý ${sent.child.name} muốn dùng thêm 15 phút.`, exact: true }).click();
    await waitState(parent, state => state.requests.find(request => request.id === sentId).status === 'approved');
    await visible(child.getByRole('heading', { name: 'Bố mẹ đã đồng ý!', exact: true }));
    const after = await waitState(child, state => state.device.dailyLimitMinutes === before.device.dailyLimitMinutes + 15);
    assert.equal(after.device.usedMinutes, before.device.usedMinutes);
    await child.getByRole('button', { name: 'Về trang chính', exact: true }).click();
    const meter = child.getByRole('meter', { name: 'Thời gian sử dụng còn lại', exact: true });
    const remaining = after.device.dailyLimitMinutes - after.device.usedMinutes;
    assert.equal(Number(await meter.getAttribute('aria-valuenow')), remaining);
    await child.getByRole('navigation', { name: 'Điều hướng dành cho con' }).getByRole('link', { name: /^Thông báo/ }).click();
    await visible(child.getByRole('button', { name: 'Đọc thông báo: Yêu cầu của con đã được đồng ý', exact: true }).first());
    await child.getByRole('button', { name: 'Đánh dấu tất cả thông báo đã đọc', exact: true }).click();
    await waitState(child, state => state.notifications.every(notice => notice.read));
  });

  await run('Child: app/website forms and parent decisions', async () => {
    await go(child, '/child/requests');
    await child.getByRole('button', { name: 'Ứng dụng', exact: true }).click();
    await child.getByRole('combobox', { name: 'Ứng dụng muốn mở', exact: true }).selectOption('youtube');
    const before = await stored(child);
    await child.getByRole('button', { name: 'Gửi yêu cầu', exact: true }).click();
    await visible(child.getByRole('heading', { name: 'Đã gửi đến bố mẹ', exact: true }));
    const appSent = await waitState(child, state => state.requests.length === before.requests.length + 1);
    const appId = appSent.requests[0].id;
    await go(parent, '/parent/requests');
    await parent.getByRole('button', { name: `Đồng ý ${appSent.child.name} muốn mở YouTube.`, exact: true }).click();
    await waitState(parent, state => state.requests.find(request => request.id === appId).status === 'approved' && state.apps.find(app => app.id === 'youtube').allowed);
    await visible(child.getByRole('heading', { name: 'Bố mẹ đã đồng ý!', exact: true }));
    await child.getByRole('button', { name: 'Gửi yêu cầu khác', exact: true }).click();
    await child.getByRole('button', { name: 'Website', exact: true }).click();
    await child.getByLabel('Địa chỉ website', { exact: true }).fill('không hợp lệ');
    await child.getByRole('button', { name: 'Gửi yêu cầu', exact: true }).click();
    await visible(child.getByRole('alert'));
    await child.getByLabel('Địa chỉ website', { exact: true }).fill('wikipedia.org');
    await child.getByRole('button', { name: 'Gửi yêu cầu', exact: true }).click();
    const webSent = await waitState(child, state => state.requests[0].website === 'wikipedia.org');
    await go(parent, '/parent/requests');
    await parent.getByRole('button', { name: `Từ chối ${webSent.child.name} muốn truy cập wikipedia.org.`, exact: true }).click();
    await waitState(parent, state => state.requests.find(request => request.id === webSent.requests[0].id).status === 'rejected');
    await visible(child.getByRole('heading', { name: 'Hẹn con lần sau nhé', exact: true }));
  });

  const mobile = watch(await shared.newPage());
  await mobile.setViewportSize({ width: 393, height: 852 });
  await run('Mobile: all five dock destinations, active state and settings tabs', async () => {
    await go(mobile, '/parent/overview');
    const nav = mobile.getByRole('navigation', { name: 'Điều hướng trên điện thoại', exact: true });
    assert.equal(await nav.getByRole('button').count(), 5);
    for (const [label, route] of mobileNavigation) {
      const button = nav.getByRole('button', { name: label, exact: true });
      await button.click();
      await mobile.waitForURL(`**/parent/${route}`);
      await active(button, 'data-active', 'true');
      await visible(mobile.getByRole('heading', { level: 1 }));
    }
    await mobile.getByRole('tab', { name: 'Hồ sơ trẻ', exact: true }).click();
    await visible(mobile.getByLabel('Độ tuổi', { exact: true }));
    await mobile.getByRole('tab', { name: 'Cài đặt', exact: true }).click();
    await visible(mobile.getByRole('button', { name: 'Đặt lại dữ liệu demo', exact: true }));
  });

  await run('Mobile: device subviews, back link, app pagination and reports detail', async () => {
    await go(mobile, '/parent/device');
    await mobile.getByRole('link', { name: /^Ứng dụng & Khung giờ/ }).click();
    await mobile.waitForURL('**/parent/apps');
    await visible(mobile.getByRole('heading', { name: 'Google Chrome', exact: true }));
    await mobile.getByRole('button', { name: 'Trang sau', exact: true }).click();
    await visible(mobile.getByRole('heading', { name: 'Paint', exact: true }));
    await mobile.getByRole('link', { name: 'Quay lại', exact: true }).click();
    await mobile.waitForURL('**/parent/device');
    await mobile.getByRole('link', { name: /^Lọc website/ }).click();
    await mobile.waitForURL('**/parent/web-filter');
    await mobile.getByRole('link', { name: 'Quay lại', exact: true }).click();
    await mobile.waitForURL('**/parent/device');
    await go(mobile, '/parent/reports');
    await mobile.getByRole('button', { name: 'Hoạt động', exact: true }).click();
    await visible(mobile.getByRole('heading', { name: 'Nhật ký gần đây', exact: true }));
    await mobile.getByRole('button', { name: 'Ứng dụng', exact: true }).click();
    await visible(mobile.getByRole('heading', { name: 'Thời gian theo ứng dụng', exact: true }));
  });

  await run('Final reset: saved changes return to defaults across tabs and reload', async () => {
    await resetFromUI(parent);
    await parent.reload({ waitUntil: 'networkidle' });
    assert.equal(await parent.getByLabel('Tên phụ huynh', { exact: true }).inputValue(), 'Minh');
    const state = await waitState(child, value => value.child.name === 'An' && value.device.dailyLimitMinutes === 120);
    assert.equal(state.requests.filter(request => request.status === 'pending').length, 3);
    assert.equal(state.device.locked, false);
    assert.equal(state.webFilter.rules.length, 3);
  });

  // Pristine contexts isolate the layout contract from dialogs/toasts and
  // accumulated functional-test data. Every route is measured, not captured.
  const matrix = [
    ...[[1440, 900], [1920, 1080], [1536, 864], [1024, 768]].map(([width, height]) => ({ width, height, routes: parentRoutes.map(route => `/parent/${route}`), kind: 'desktop', allowScroll: width === 1024 })),
    ...[[768, 1024], [430, 932], [393, 852], [360, 800]].map(([width, height]) => ({ width, height, routes: parentRoutes.map(route => `/parent/${route}`), kind: 'mobile', allowScroll: width === 360 })),
    { width: 480, height: 600, routes: ['/child', '/child/requests', '/child/notifications'], kind: 'child' },
  ];
  for (const target of matrix) {
    const testContext = await context({ width: target.width, height: target.height });
    const page = watch(await testContext.newPage());
    for (const route of target.routes) {
      try {
        await go(page, route);
        const layout = await page.evaluate(({ kind, allowScroll }) => {
          const isVisible = el => {
            if (!el) return false;
            const r = el.getBoundingClientRect();
            const css = getComputedStyle(el);
            return r.width > 0 && r.height > 0 && css.visibility !== 'hidden' && css.display !== 'none';
          };
          const all = selector => [...document.querySelectorAll(selector)].filter(isVisible);
          const describe = el => {
            const r = el.getBoundingClientRect();
            return { element: el.tagName.toLowerCase(), class: typeof el.className === 'string' ? el.className : '', text: (el.getAttribute('aria-label') || el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 90), x: Math.round(r.x), y: Math.round(r.y), width: Math.round(r.width), height: Math.round(r.height) };
          };
          const outside = all('h1,h2,h3,p,button,input,select,textarea,.panel,.pager,.desktop-sidebar,.child-companion').filter(el => {
            const r = el.getBoundingClientRect();
            return r.left < -1 || r.right > innerWidth + 1 || (!allowScroll && (r.top < -1 || r.bottom > innerHeight + 1));
          }).map(describe);
          const textOverflow = all('h1,h2,h3,p,strong,button,label,input,select,textarea').filter(el => el.clientWidth > 0 && el.clientHeight > 0 && el.textContent?.trim() && !el.closest('svg') && (el.scrollWidth > el.clientWidth + 2 || el.scrollHeight > el.clientHeight + 2)).map(describe);
          const dock = document.querySelector('.mobile-dock');
          const dockRect = dock?.getBoundingClientRect();
          const core = all('.route-view h1,.route-view h2,.route-view h3,.route-view p,.route-view a,.route-view button,.route-view input,.route-view select,.route-view textarea,.route-view .panel,.route-view .pager');
          const maxScroll = Math.max(0, document.documentElement.scrollHeight - innerHeight);
          const panels = all('.route-view .panel,.child-companion .panel');
          const panelsOverlap = (first, second) => {
            const a = first.getBoundingClientRect(), b = second.getBoundingClientRect();
            return Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1 && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1;
          };
          const overlappingPanels = panels.flatMap((first, index) => panels.slice(index + 1)
            .filter(second => !first.contains(second) && !second.contains(first) && panelsOverlap(first, second))
            .map(second => [describe(first), describe(second)]));
          const loosePagers = all('.pager').filter(pager => {
            const panel = pager.closest('.panel,.requests-results,.child-notice-panel');
            if (!panel) return true;
            const a = pager.getBoundingClientRect(), b = panel.getBoundingClientRect();
            const inset = parseFloat(getComputedStyle(panel).borderTopWidth) > 0 ? 1 : -1;
            return a.left < b.left + inset || a.right > b.right - inset || a.top < b.top + inset || a.bottom > b.bottom - inset;
          }).map(describe);
          const checks = {
            fontLoaded: document.fonts.check('14px "Inter Variable"'),
            reducedMotionHonored: document.querySelector('.og-theme')?.getAttribute('data-liquid-motion') === 'off',
            noWebGLCanvases: document.querySelectorAll('canvas').length === 0,
            onePageHeading: all('h1').length === 1,
            ...(kind === 'desktop' ? { sidebarVisible: isVisible(document.querySelector('.desktop-sidebar')), sevenDesktopDestinations: all('.desktop-nav a').length === 7, dockHidden: !isVisible(dock) } : kind === 'mobile' ? {
              sidebarHidden: !isVisible(document.querySelector('.desktop-sidebar')),
              fiveDockItems: all('.mobile-dock button').length === 5,
              dockFixed: !!dock && getComputedStyle(dock).position === 'fixed',
              dockInsideViewport: !!dockRect && dockRect.left >= -1 && dockRect.right <= innerWidth + 1 && dockRect.bottom <= innerHeight + 1,
              controlsAboveDock: !!dockRect && core.every(el => el.getBoundingClientRect().bottom <= dockRect.top + maxScroll + 1),
            } : { noSidebar: !isVisible(document.querySelector('.desktop-sidebar')), threeChildDestinations: all('.child-tabs a').length === 3 }),
          };
          return { document: { width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight }, outside, textOverflow, overlappingPanels, loosePagers, checks };
        }, { kind: target.kind, allowScroll: !!target.allowScroll });
        const passed = layout.document.width <= target.width && (target.allowScroll || layout.document.height <= target.height)
          && [layout.outside, layout.textOverflow, layout.overlappingPanels, layout.loosePagers].every(items => items.length === 0)
          && Object.values(layout.checks).every(Boolean);
        report.responsive.push({ route, viewport: { width: target.width, height: target.height }, passed, ...layout });
        if (!passed) console.log(`FAIL layout ${route} ${target.width}×${target.height}: ${JSON.stringify(layout)}`);
      } catch (error) {
        report.responsive.push({ route, viewport: { width: target.width, height: target.height }, passed: false, error: error.message });
        console.log(`FAIL layout ${route} ${target.width}×${target.height}: ${error.message.split('\n')[0]}`);
      }
    }
    await testContext.close();
  }
  console.log(`DOM layouts: ${report.responsive.filter(item => item.passed).length}/${report.responsive.length} passed.`);
} catch (error) {
  report.fatal = error.message;
  console.log(`FATAL ${error.message}`);
} finally {
  await browser.close();
  await mkdir('ui-review', { recursive: true });
  await writeFile('ui-review/functional-validation.json', JSON.stringify(report, null, 2));
}

const failed = report.fatal || report.functional.some(item => !item.passed) || report.responsive.some(item => !item.passed) || report.runtimeErrors.length;
console.log(`Functional: ${report.functional.filter(item => item.passed).length}/${report.functional.length}; runtime errors: ${report.runtimeErrors.length}; screenshots: 0.`);
if (failed) process.exitCode = 1;
