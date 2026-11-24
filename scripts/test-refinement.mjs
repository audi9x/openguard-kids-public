import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { mkdir } from 'node:fs/promises';
import { chromium } from 'playwright';

const args = process.argv.slice(2);
assert.ok(args.length <= 1 && args.every(arg => arg === '--screenshots'),
  'Usage: node scripts/test-refinement.mjs [--screenshots]');

const baseURL = process.env.UI_BASE_URL || 'http://127.0.0.1:5180';
const executablePath = process.env.PLAYWRIGHT_EXECUTABLE_PATH || [
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].find(existsSync);
const browser = await chromium.launch({
  headless: true,
  args: ['--disable-lcd-text'],
  ...(executablePath ? { executablePath } : {}),
});
const runtimeErrors = [];
const sidebar = page => page.getByRole('complementary', { name: 'Thanh điều hướng phụ huynh' });
const collapse = page => page.getByRole('button', { name: 'Thu gọn thanh bên', exact: true });
const expand = page => page.getByRole('button', { name: 'Mở rộng thanh bên', exact: true });

async function newPage(width, height, reducedMotion = 'reduce') {
  const context = await browser.newContext({ viewport: { width, height }, reducedMotion });
  const page = await context.newPage();
  page.setDefaultTimeout(5000);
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

async function progressGeometry(page, requireStacked) {
  const result = await page.evaluate(stacked => {
    const box = element => element.getBoundingClientRect();
    const within = (inner, outer) => inner.left >= outer.left - 1 && inner.right <= outer.right + 1
      && inner.top >= outer.top - 1 && inner.bottom <= outer.bottom + 1;
    const overlaps = (a, b) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > 1
      && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > 1;
    const card = box(document.querySelector('.overview-apps'));
    const controls = box(document.querySelector('.overview-controls'));
    const visibleRows = [...document.querySelectorAll('.overview-app-row')].filter(row => box(row).height > 0);
    const issues = [];
    const placements = [];

    for (const row of visibleRows) {
      const name = row.querySelector('strong');
      const label = box(name);
      const time = box(row.querySelector('.overview-app-time'));
      const icon = box(row.querySelector('.app-mark'));
      const progress = row.querySelector('.app-usage-progress');
      const track = box(progress.querySelector('.lq-progress__track'));
      const rowBox = box(row);
      const below = track.top >= Math.max(label.bottom, time.bottom) - 1;
      placements.push(below ? 'stacked' : 'inline');
      const prefix = name.textContent.trim();

      if (track.width < 20 || track.height < 2 || getComputedStyle(progress).visibility !== 'visible') issues.push(`${prefix}: progress hidden or too narrow`);
      if (!within(track, rowBox) || !within(track, card) || track.right > innerWidth + 1 || track.left < -1) issues.push(`${prefix}: progress outside its row, card, or viewport`);
      if (overlaps(track, controls)) issues.push(`${prefix}: progress overlaps neighboring controls`);
      if (overlaps(track, label) || overlaps(track, time) || overlaps(track, icon) || overlaps(label, time)) issues.push(`${prefix}: progress or text overlaps another cell`);
      if (stacked && !below) issues.push(`${prefix}: mobile progress should be below the app name and time`);
    }

    return { width: innerWidth, scrollWidth: document.documentElement.scrollWidth, rows: visibleRows.length, placements, issues };
  }, requireStacked);

  assert.ok(result.rows >= 2, `Expected at least two visible usage rows at ${result.width}px`);
  assert.ok(result.scrollWidth <= result.width, `Horizontal overflow at ${result.width}px: ${result.scrollWidth}px`);
  assert.deepEqual(result.issues, [], `Usage row geometry at ${result.width}px`);
  return result;
}

async function measureSidebarClick(button) {
  await button.evaluate(element => {
    element.addEventListener('click', () => {
      const rail = document.querySelector('.desktop-sidebar');
      const workspace = document.querySelector('.parent-workspace');
      const measure = () => ({
        rail: rail.getBoundingClientRect().width,
        workspace: workspace.getBoundingClientRect().width,
        overflow: document.documentElement.scrollWidth > innerWidth,
      });
      const started = performance.now();
      const monitor = { before: measure(), frames: [], finished: false };
      window.__sidebarRefinementMonitor = monitor;
      function frame(now) {
        monitor.frames.push(measure());
        if (now - started < 420) requestAnimationFrame(frame);
        else monitor.finished = true;
      }
      requestAnimationFrame(frame);
    }, { once: true, capture: true });
  });
  await button.click();
  await button.page().waitForFunction(() => window.__sidebarRefinementMonitor?.finished);
  return button.page().evaluate(() => {
    const monitor = window.__sidebarRefinementMonitor;
    delete window.__sidebarRefinementMonitor;
    return monitor;
  });
}

function verifyTransition(measurement, direction) {
  const { before, frames } = measurement;
  const after = frames.at(-1);
  assert.ok(!before.overflow && frames.every(frame => !frame.overflow), 'Horizontal overflow during sidebar transition');
  assert.ok((after.rail - before.rail) * direction > 60, 'Sidebar did not change width as expected');
  assert.ok((before.workspace - after.workspace) * direction > 60, 'Main content did not follow the sidebar width');
  const lo = Math.min(before.rail, after.rail);
  const hi = Math.max(before.rail, after.rail);
  assert.ok(frames.some(frame => frame.rail > lo + 3 && frame.rail < hi - 3), 'Sidebar changed without an intermediate width');
}

async function tooltipFor(page, target, label) {
  await page.mouse.move(600, 20);
  await target.hover();
  await page.locator('.lq-tooltip__bubble[data-open]').filter({ hasText: label }).waitFor();
}

async function switchAppearance(control) {
  return control.evaluate(async element => {
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
    const styles = getComputedStyle(element);
    const thumb = element.querySelector('.lq-switch__thumb');
    const thumbStyles = getComputedStyle(thumb);
    const thumbBox = thumb.getBoundingClientRect();
    const trackBox = element.getBoundingClientRect();
    return {
      track: styles.backgroundImage === 'none' ? styles.backgroundColor : styles.backgroundImage,
      border: styles.borderTopColor,
      trackShape: [trackBox.width, trackBox.height, styles.borderRadius],
      thumb: thumbStyles.backgroundColor,
      thumbShape: [thumbBox.width, thumbBox.height, thumbStyles.borderRadius],
      thumbInsets: [thumbBox.left - trackBox.left, thumbBox.top - trackBox.top, trackBox.right - thumbBox.right],
      focusOutline: styles.outlineStyle !== 'none' && parseFloat(styles.outlineWidth) >= 2,
    };
  });
}

function trackColors(background) {
  return [...background.matchAll(/rgba?\(\s*(\d+),\s*(\d+),\s*(\d+)(?:,\s*([\d.]+))?\s*\)/g)]
    .filter(match => match[4] === undefined || Number(match[4]) >= .85)
    .map(match => match.slice(1, 4).map(Number));
}

try {
  const responsive = await newPage(1920, 1080);
  await go(responsive, '/parent/overview');
  for (const width of [1920, 1440, 1024, 768, 430, 393, 360]) {
    await responsive.setViewportSize({ width, height: width === 1920 ? 1080 : width >= 1000 ? 900 : 852 });
    await responsive.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const layout = await progressGeometry(responsive, width <= 430);
    if (width >= 1440) assert.ok(layout.placements.every(placement => placement === 'inline'), 'Wide desktop progress should stay inline');
    if (width === 393) assert.equal(await responsive.evaluate(() => document.documentElement.scrollHeight), 852, 'Mobile overview should fit its target height');
    console.log(`PASS progress ${width}px · ${layout.rows} rows · ${layout.placements.join(', ')}`);
  }
  await responsive.setViewportSize({ width: 1920, height: 1080 });
  const workspace = responsive.locator('.parent-workspace');
  const expandedWidth = (await workspace.boundingBox()).width;
  const duration = await responsive.locator('.parent-app').evaluate(el => getComputedStyle(el).transitionDuration);
  assert.ok(parseFloat(duration) < .05, 'Reduced motion should suppress the sidebar animation');
  await collapse(responsive).click();
  await responsive.locator('.parent-app[data-sidebar="collapsed"]').waitFor();
  assert.ok((await workspace.boundingBox()).width - expandedWidth > 60, 'Full HD workspace should also grow after collapse');
  await responsive.context().close();

  const desktop = await newPage(1440, 900, 'no-preference');
  await go(desktop, '/parent/overview');
  await sidebar(desktop).waitFor();
  await tooltipFor(desktop, collapse(desktop), 'Thu gọn thanh bên');
  verifyTransition(await measureSidebarClick(collapse(desktop)), -1);
  await desktop.locator('.parent-app[data-sidebar="collapsed"]').waitFor();
  await tooltipFor(desktop, expand(desktop), 'Mở rộng thanh bên');
  await progressGeometry(desktop, false);

  await desktop.reload({ waitUntil: 'domcontentloaded' });
  await desktop.locator('.parent-app[data-sidebar="collapsed"]').waitFor();
  const navigation = desktop.getByRole('navigation', { name: 'Điều hướng chính', exact: true });
  const overview = navigation.getByRole('link', { name: 'Tổng quan', exact: true });
  assert.equal(await overview.getAttribute('aria-current'), 'page');
  await tooltipFor(desktop, overview, 'Tổng quan');
  assert.equal(await navigation.getByRole('link').count(), 7);
  for (const route of ['apps', 'web-filter', 'reports', 'requests', 'remote', 'profile', 'overview']) {
    const link = navigation.locator(`a[href="/parent/${route}"]`);
    await link.click();
    await desktop.waitForURL(`**/parent/${route}`);
    await link.and(desktop.locator('[aria-current="page"]')).waitFor();
    await desktop.getByRole('heading', { level: 1 }).waitFor();
  }

  await desktop.setViewportSize({ width: 393, height: 852 });
  await sidebar(desktop).waitFor({ state: 'hidden' });
  await expand(desktop).waitFor({ state: 'hidden' });
  const dock = desktop.getByRole('navigation', { name: 'Điều hướng trên điện thoại' });
  await dock.waitFor();
  assert.equal(await dock.getByRole('button').count(), 5);
  await dock.getByRole('button', { name: 'Báo cáo' }).click();
  await desktop.waitForURL('**/parent/reports');
  await desktop.setViewportSize({ width: 1440, height: 900 });
  await desktop.locator('.parent-app[data-sidebar="collapsed"]').waitFor();
  verifyTransition(await measureSidebarClick(expand(desktop)), 1);
  await desktop.reload({ waitUntil: 'domcontentloaded' });
  await desktop.locator('.parent-app[data-sidebar="expanded"]').waitFor();
  console.log('PASS sidebar · two smooth transitions, usable routes and tooltips, persistence, unchanged mobile dock');
  await desktop.context().close();

  const apps = await newPage(1440, 900);
  await go(apps, '/parent/apps');
  const access = apps.getByRole('switch', { name: 'Cho phép Google Chrome', exact: true });
  assert.equal(await access.getAttribute('aria-checked'), 'true', 'Chrome should start enabled in fresh demo state');
  const on = await switchAppearance(access);
  await access.focus();
  await apps.keyboard.press('Space');
  await access.and(apps.locator('[aria-checked="false"]')).waitFor();
  const off = await switchAppearance(access);
  assert.ok(off.focusOutline, 'Keyboard focus needs a visible outline');
  for (const state of [on, off]) {
    assert.deepEqual(state.trackShape, [48, 28, '9999px']);
    assert.deepEqual(state.thumbShape, [20, 20, '50%']);
  }
  assert.deepEqual(on.thumbInsets, [24, 4, 4], 'ON thumb should be inset 4px on the right');
  assert.deepEqual(off.thumbInsets, [4, 4, 24], 'OFF thumb should be inset 4px on the left');
  assert.equal(on.thumb, 'rgb(255, 255, 255)');
  assert.equal(off.thumb, 'rgb(255, 255, 255)');
  assert.ok(trackColors(on.track).some(([r, g, b]) => g - r >= 30 && g - b >= 10), 'ON track should be opaque emerald');
  assert.ok(trackColors(off.track).some(rgb => Math.min(...rgb) >= 150 && Math.max(...rgb) - Math.min(...rgb) <= 35), 'OFF track should be an opaque neutral green-gray');
  assert.notEqual(on.border, off.border, 'ON and OFF borders should distinguish the states');
  await apps.reload({ waitUntil: 'domcontentloaded' });
  await access.and(apps.locator('[aria-checked="false"]')).waitFor();
  await access.click();
  await access.and(apps.locator('[aria-checked="true"]')).waitFor();
  console.log('PASS LiquidSwitch · emerald/neutral tracks, white moving thumb, visible keyboard focus and persisted state');
  await apps.context().close();

  assert.deepEqual(runtimeErrors, []);
  if (args.includes('--screenshots')) {
    const overviewShot = await newPage(1440, 900);
    const appsShot = await newPage(1440, 900);
    await go(overviewShot, '/parent/overview');
    await collapse(overviewShot).click();
    await overviewShot.locator('.parent-app[data-sidebar="collapsed"]').waitFor();
    await progressGeometry(overviewShot, false);
    await go(appsShot, '/parent/apps');
    await appsShot.getByRole('switch').and(appsShot.locator('[aria-checked="true"]')).first().waitFor();
    await appsShot.getByRole('switch').and(appsShot.locator('[aria-checked="false"]')).first().waitFor();
    assert.deepEqual(runtimeErrors, []);
    await mkdir('ui-review', { recursive: true });
    await overviewShot.screenshot({ path: 'ui-review/sidebar-collapsed.png' });
    await appsShot.screenshot({ path: 'ui-review/apps-switches.png' });
    console.log('Saved sidebar-collapsed.png and apps-switches.png');
  }
} finally {
  await browser.close();
}
