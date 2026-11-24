import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { existsSync } from 'node:fs';
import { mkdir, writeFile } from 'node:fs/promises';

const baseURL = process.env.UI_BASE_URL || 'http://127.0.0.1:5180';
const report = { checkedAt: new Date().toISOString(), baseURL, devHotReloadDisabled: true, browsers: [], cases: [], errors: [], screenshots: [], autofill: [] };
const browsers = [
  ['chrome', 'C:/Program Files/Google/Chrome/Application/chrome.exe'],
  ['edge', 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'],
];
const fields = 'input:not([type=hidden]):not([type=range]):not([type=checkbox]):not([type=radio]), select, textarea';
await mkdir('.tmp/focus-review', { recursive: true });
await mkdir('ui-review', { recursive: true });

async function appearance(field) {
  return field.evaluate(input => {
    const owner = input.closest('.lq-text-field__control') || input;
    const read = element => {
      const css = getComputedStyle(element);
      return { outlineStyle: css.outlineStyle, outlineWidth: css.outlineWidth, outlineOffset: css.outlineOffset, border: css.borderTopWidth, borderColor: css.borderTopColor, radius: css.borderRadius, shadow: css.boxShadow };
    };
    return { wrapped: owner !== input, focused: input === document.activeElement && input.matches(':focus'), documentFocused: document.hasFocus(), focusVisible: input.matches(':focus-visible'), invalid: input.matches(':user-invalid') || input.getAttribute('aria-invalid') === 'true', disabled: input.disabled, inner: read(input), owner: read(owner) };
  });
}
function singleBoundary(value, message) {
  assert.ok(value.focused, `${message}: field did not receive focus`);
  assert.ok(value.owner.outlineStyle === 'none' || value.owner.outlineWidth === '0px', `${message}: outer outline duplicates boundary`);
  assert.match(value.owner.shadow, value.wrapped ? /0px 0px 0px 2px$/ : /0px 0px 0px 1px$/, `${message}: expected one adjacent focus ring`);
  if (!value.wrapped && value.owner.border !== '0px') assert.ok(value.owner.shadow.startsWith(value.owner.borderColor), `${message}: focus border and ring must merge`);
  if (value.wrapped) {
    assert.equal(value.inner.radius, value.owner.radius, `${message}: editable surface must share the rounded wrapper`);
    assert.equal(value.inner.outlineWidth, '0px', `${message}: native input has a second outline`);
    assert.equal(value.inner.shadow, 'none', `${message}: native input has a second shadow`);
    assert.equal(value.inner.border, '0px', `${message}: native input has a second border`);
  }
}
async function auditFields(page, scope, run, name) {
  const list = scope.locator(fields);
  for (let index = 0; index < await list.count(); index++) {
    const field = list.nth(index);
    if (!await field.isVisible()) continue;
    const label = await field.evaluate(input => input.getAttribute('aria-label') || input.labels?.[0]?.textContent || input.getAttribute('type') || input.tagName);
    const entry = { ...run, form: name, label: label.trim(), states: {} };
    try {
      if (await field.isDisabled()) {
        entry.states.disabled = await appearance(field);
        assert.equal(entry.states.disabled.focused, false);
        entry.passed = true;
        report.cases.push(entry);
        continue;
      }
      await field.evaluate(input => input.blur());
      entry.states.default = await appearance(field);
      await field.hover();
      entry.states.hover = await appearance(field);
      await field.click();
      if (await field.evaluate(input => input.tagName === 'SELECT')) { await page.keyboard.press('Escape'); await page.bringToFront(); }
      await page.waitForTimeout(80);
      entry.states.click = await appearance(field);
      singleBoundary(entry.states.click, `${name}/${label}/click`);
      await page.keyboard.press('Tab');
      await page.keyboard.press('Shift+Tab');
      await page.waitForTimeout(80);
      entry.states.tab = await appearance(field);
      singleBoundary(entry.states.tab, `${name}/${label}/Tab`);
      assert.ok(entry.states.tab.focusVisible, `${name}/${label}: Tab must retain visible keyboard focus`);
      if (await field.evaluate(input => input.tagName !== 'SELECT' && input.type !== 'file' && !input.readOnly)) {
        const original = await field.inputValue();
        const type = await field.getAttribute('type');
        const sample = type === 'time' ? '09:30' : type === 'number' ? '30' : type === 'email' ? 'focus@example.com' : type === 'password' ? 'FocusAudit!2026' : 'Kiểm tra focus';
        await field.fill(sample);
        entry.states.typed = await appearance(field);
        singleBoundary(entry.states.typed, `${name}/${label}/typed`);
        await field.fill(original);
      }
      entry.passed = true;
    } catch (error) {
      entry.passed = false;
      entry.error = error.message;
      report.errors.push({ ...run, form: name, label, message: error.message });
    }
    report.cases.push(entry);
  }
  for (const slider of await scope.locator('.lq-slider__thumb input').all()) {
    const entry = { ...run, form: name, label: 'Slider thumb', states: {} };
    try {
      await slider.press('Tab');
      await page.keyboard.press('Shift+Tab');
      await page.waitForTimeout(80);
      const state = await slider.evaluate(input => {
        const thumb = input.closest('.lq-slider__thumb');
        const css = getComputedStyle(thumb);
        const inner = getComputedStyle(input);
        return { focused: document.activeElement === input, focusVisible: input.matches(':focus-visible'), outlineStyle: css.outlineStyle, outlineWidth: css.outlineWidth, innerOutline: inner.outlineWidth, innerShadow: inner.boxShadow };
      });
      entry.states.tab = state;
      assert.ok(state.focused && state.focusVisible, 'Slider must receive real keyboard focus');
      assert.equal(state.outlineWidth, '2px');
      assert.equal(state.innerOutline, '0px');
      assert.equal(state.innerShadow, 'none');
      entry.passed = true;
    } catch (error) { entry.passed = false; entry.error = error.message; report.errors.push({ ...run, form: name, label: entry.label, message: error.message }); }
    report.cases.push(entry);
  }
}
async function go(page, path) {
  await page.goto(`${baseURL}${path}`, { waitUntil: 'domcontentloaded' });
  await page.getByRole('heading', { level: 1 }).waitFor();
  await page.evaluate(() => document.fonts.ready);
}
const dialog = page => page.getByRole('dialog');
async function close(page) {
  const closeButton = dialog(page).getByRole('button', { name: /^(Đóng|Đóng lịch tuần|Đóng cấu hình bộ lọc|Đóng quản lý gia đình)$/ }).first();
  if (await closeButton.count()) await closeButton.click();
  else await page.keyboard.press('Escape');
  await dialog(page).waitFor({ state: 'detached' });
}
async function shot(page, name) {
  const path = `.tmp/focus-review/${name}.png`;
  await page.screenshot({ path, fullPage: false });
  report.screenshots.push(path);
}

async function nativeAutofill(page, run) {
  const result = { ...run, method: 'Chromium CDP Autofill.trigger (browser autofill engine, no forced pseudo-class)' };
  const client = await page.context().newCDPSession(page);
  try {
    await client.send('Autofill.enable');
    const { root } = await client.send('DOM.getDocument');
    const { nodeId } = await client.send('DOM.querySelector', { nodeId: root.nodeId, selector: 'input[type=email]' });
    const { node } = await client.send('DOM.describeNode', { nodeId });
    await client.send('Autofill.trigger', { fieldId: node.backendNodeId, address: { fields: [{ name: 'EMAIL_ADDRESS', value: 'autofill@example.com' }] } });
    const field = page.getByLabel('Email', { exact: true });
    result.nativePseudoClass = await field.evaluate(input => input.matches(':-webkit-autofill'));
    result.valueFilled = await field.inputValue() === 'autofill@example.com';
    result.verified = result.nativePseudoClass && result.valueFilled;
    if (result.verified) { await field.click(); result.focus = await appearance(field); singleBoundary(result.focus, 'native autofill'); }
  } catch (error) { result.verified = false; result.reason = error.message; }
  finally { await client.detach(); }
  report.autofill.push(result);
}

for (const [browserName, executablePath] of browsers) {
  if (process.env.FOCUS_BROWSERS && !process.env.FOCUS_BROWSERS.split(',').includes(browserName)) continue;
  if (!existsSync(executablePath)) { report.errors.push({ browser: browserName, message: 'Browser executable unavailable' }); continue; }
  const browser = await chromium.launch({ executablePath, headless: true });
  report.browsers.push({ name: browserName, version: browser.version(), executablePath });
  try {
    for (const [layout, viewport] of [['desktop', { width: 1440, height: 900 }], ['mobile', { width: 393, height: 852 }]]) {
      if (process.env.FOCUS_LAYOUTS && !process.env.FOCUS_LAYOUTS.split(',').includes(layout)) continue;
      const context = await browser.newContext({ viewport, reducedMotion: 'reduce', deviceScaleFactor: 1, isMobile: layout === 'mobile', hasTouch: layout === 'mobile' });
      // Keep Vite's development HMR messages from replacing a form mid-audit.
      // Browser focus, autofill, CSS and native inputs still run normally.
      await context.routeWebSocket('**', () => {});
      const page = await context.newPage();
      page.setDefaultTimeout(7000);
      const run = { browser: browserName, layout, viewport };
      page.on('pageerror', error => report.errors.push({ ...run, message: error.message }));
      const audit = (name, scope = page) => auditFields(page, scope, { ...run, viewport: page.viewportSize() }, name);
      try {
        await go(page, '/login');
        await audit('login');
        await nativeAutofill(page, run);
        await page.emulateMedia({ forcedColors: 'active' });
        const contrastField = page.getByLabel('Email', { exact: true });
        await contrastField.click();
        await page.keyboard.press('Tab');
        await page.keyboard.press('Shift+Tab');
        await page.waitForTimeout(80);
        const contrast = await appearance(contrastField);
        assert.ok(contrast.focused && contrast.focusVisible);
        assert.equal(contrast.owner.outlineStyle, 'solid');
        assert.equal(contrast.owner.outlineWidth, '2px');
        assert.equal(contrast.inner.outlineWidth, '0px');
        report.cases.push({ ...run, form: 'forced-colors-accessibility', passed: true, states: { keyboard: contrast } });
        await page.emulateMedia({ forcedColors: 'none' });
        await page.getByLabel('Email', { exact: true }).click();
        await shot(page, `${browserName}-${layout}-login`);
        await page.getByRole('button', { name: 'Tạo tài khoản mới', exact: true }).click();
        await audit('register');
        await page.getByLabel('Email', { exact: true }).fill('invalid-email');
        await page.getByRole('button', { name: 'Tạo tài khoản', exact: true }).click();
        const invalid = page.locator('input:user-invalid').first();
        await invalid.click();
        singleBoundary(await appearance(invalid), 'native validation');
        report.cases.push({ ...run, form: 'register-native-validation', passed: true, states: { invalid: await appearance(invalid) } });

        await page.getByRole('button', { name: 'Xem bản demo', exact: true }).click();
        await page.waitForURL('**/parent/overview');
        await go(page, '/parent/profile');
        await audit('profile');
        if (layout === 'mobile') { await page.getByRole('tab', { name: 'Hồ sơ trẻ', exact: true }).click(); await audit('profile-child-tab'); }

        await go(page, '/parent/web-filter');
        await page.getByRole('button', { name: 'Thêm website', exact: true }).first().click();
        await audit('website-add', dialog(page));
        await page.getByLabel('Tên miền website', { exact: true }).fill('invalid/path');
        await page.getByRole('button', { name: 'Thêm vào bộ lọc', exact: true }).click();
        const invalidWebsite = page.getByLabel('Tên miền website', { exact: true });
        await invalidWebsite.click();
        assert.equal(await invalidWebsite.getAttribute('aria-invalid'), 'true');
        singleBoundary(await appearance(invalidWebsite), 'website validation');
        report.cases.push({ ...run, form: 'website-aria-validation', passed: true, states: { invalid: await appearance(invalidWebsite) } });
        await shot(page, `${browserName}-${layout}-website-invalid`);
        await close(page);
        await page.getByRole('button', { name: 'Cấu hình bộ lọc', exact: true }).click();
        await page.getByRole('button', { name: 'Miễn chặn', exact: true }).click();
        await audit('website-policy', dialog(page));
        await close(page);
        const importButton = page.getByRole('button', { name: 'Import danh sách', exact: true });
        if (await importButton.count()) {
          await importButton.click();
          page.on('filechooser', () => {});
          await audit('website-import-file', dialog(page));
          await shot(page, `${browserName}-${layout}-import-file`);
          await close(page);
        }

        await go(page, '/parent/apps');
        await page.getByRole('button', { name: /^Chỉnh sửa/ }).first().click();
        await audit('application-rule-disabled-time', dialog(page));
        const schedule = page.getByRole('switch', { name: 'Áp dụng khung giờ', exact: true });
        if (await schedule.getAttribute('aria-checked') !== 'true') await schedule.click();
        await audit('application-rule-time', dialog(page));
        if (browserName === 'edge' && layout === 'desktop') await shot(page, 'edge-desktop-application-slider');
        await close(page);

        await go(page, '/parent/device');
        await page.getByRole('button', { name: 'Đổi giới hạn', exact: true }).click();
        await audit('device-limit', dialog(page));
        await close(page);
        await page.getByRole('button', { name: 'Lịch tuần', exact: true }).click();
        await audit('weekly-time-policy', dialog(page));
        await close(page);

        await page.setViewportSize(layout === 'desktop' ? { width: 480, height: 600 } : viewport);
        await go(page, '/child/requests');
        await audit('child-time-request');
        await page.getByRole('button', { name: 'Ứng dụng', exact: true }).click();
        await audit('child-application-request');
        await page.getByRole('button', { name: 'Website', exact: true }).click();
        await audit('child-website-request');
        await page.getByLabel('Địa chỉ website', { exact: true }).click();
        await shot(page, `${browserName}-${layout}-child-website`);

        // UI-only API fixtures expose live forms without creating accounts or mutating a server.
        const account = { id: 'focus-parent', name: 'Focus Audit', email: 'focus@example.com', role: 'parent' };
        const child = { id: 'focus-child', name: 'An', age: 10, deleted_at: null, purge_generation: 0 };
        const device = { id: 'focus-device', child_id: child.id, name: 'Máy tính của An', last_seen: null, online: false, used_seconds: 0, effective_limit_seconds: 7200, policy_version: 1, desired_locked: false, locked: false, purge_generation: 0, purge_acked_generation: 0 };
        const document = {
          timezone: 'Asia/Ho_Chi_Minh', warningsMinutes: [10, 5, 1], graceSeconds: 60, offlineMaxDays: 7, expiryMode: 'fail-open',
          time: { weekdayMinutes: 120, weekendMinutes: 180, weeklySlots: Array.from({ length: 7 }, () => Array.from({ length: 48 }, (_, slot) => slot >= 16 && slot < 40)) },
          web: { enabled: true, rules: [], safeSearch: true, includeSubdomains: true, blockedCategories: ['social', 'games', 'age-restricted', 'unclassified'], schoolDomains: [], approvedDomains: [] },
          apps: [{ id: 'chrome', name: 'Google Chrome', category: 'Trình duyệt', allowed: true, limitMinutes: 90, scheduleEnabled: false, schedule: { start: '08:00', end: '20:00' } }],
        };
        await context.route('**/api/**', async route => {
          const url = new URL(route.request().url());
          let value;
          if (url.pathname.endsWith('/auth/session')) value = { user: account, csrf_token: 'focus-fixture' };
          else if (url.pathname.endsWith('/family')) value = { parent: account, children: [child], devices: [device], policies: [{ id: 'focus-policy', child_id: child.id, version: 1, document, created_at: new Date().toISOString() }], requests: [], commands: [] };
          else if (url.pathname.endsWith('/reports')) value = { child_id: child.id, period: url.searchParams.get('period'), total_seconds: 0, blocked_count: 0, chart: [], apps: [], domains: [], events: [] };
          else if (url.pathname.endsWith('/audit')) value = { entries: [] };
          else value = {};
          await route.fulfill({ status: 200, contentType: 'application/json', body: JSON.stringify(value) });
        });
        await page.evaluate(() => localStorage.setItem('openguard-kids-data-mode', 'live'));
        await page.setViewportSize(viewport);
        await go(page, '/parent/profile');
        await page.getByRole('button', { name: 'Gia đình và thiết bị', exact: true }).click();
        await audit('live-family-device-manager', dialog(page));
        await close(page);
        await go(page, '/parent/apps');
        await page.getByRole('button', { name: 'Thêm ứng dụng', exact: true }).click();
        await audit('live-application-create', dialog(page));
        await close(page);
        console.log(`DONE focus ${browserName}/${layout}`);
      } catch (error) { report.errors.push({ ...run, message: error.message }); console.log(`FAIL focus ${browserName}/${layout}: ${error.message.split('\n')[0]}`); }
      finally { await context.close(); }
    }
  } finally { await browser.close(); }
}
await writeFile('ui-review/focus-validation.json', JSON.stringify(report, null, 2));
console.log(JSON.stringify({ fields: report.cases.length, errors: report.errors.length, nativeAutofillVerified: report.autofill.filter(value => value.verified).length, screenshots: report.screenshots }));
assert.equal(report.errors.length, 0, 'Focus audit has failures; inspect ui-review/focus-validation.json');
assert.equal(report.autofill.filter(value => value.verified).length, report.browsers.length * (process.env.FOCUS_LAYOUTS?.split(',').length || 2), 'Native autofill was not verified in every browser/viewport');
