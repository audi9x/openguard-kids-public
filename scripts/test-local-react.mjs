import assert from 'node:assert/strict';
import { randomBytes, randomUUID } from 'node:crypto';
import { existsSync } from 'node:fs';
import { readFile, writeFile } from 'node:fs/promises';
import { chromium } from 'playwright';

const baseURL = process.env.UI_BASE_URL || 'http://127.0.0.1:5180';
assert.ok(['127.0.0.1', 'localhost'].includes(new URL(baseURL).hostname), 'Use a loopback frontend');
const status = JSON.parse(await readFile(process.env.OGK_TEST_STATUS_FILE || '.tmp/supabase-status.json', 'utf8'));
assert.ok(['127.0.0.1', 'localhost'].includes(new URL(status.API_URL).hostname), 'Use a local Supabase stack');
const executablePath = process.env.PLAYWRIGHT_EXECUTABLE_PATH || [
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].find(existsSync);
const browser = await chromium.launch({ ...(executablePath ? { executablePath } : {}) });
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
const page = await context.newPage();
page.setDefaultTimeout(20000);
const runtimeErrors = [];
const results = [];
page.on('pageerror', error => runtimeErrors.push(error.message));
let accountId;
const email = `react-local-${randomUUID()}@example.test`;
const password = randomBytes(18).toString('base64url');
const childName = 'Hồ sơ kiểm thử';
const secondChildName = 'Hồ sơ thứ hai';

function safeError(reason) {
  let message = reason instanceof Error ? reason.message : 'Unknown browser failure';
  for (const value of [password, password + 'wrong', status.SERVICE_ROLE_KEY, status.SECRET_KEY, status.ANON_KEY, status.PUBLISHABLE_KEY].filter(Boolean)) {
    message = message.split(value).join('[REDACTED]');
  }
  return message.replace(/ogk_session=[^;\s]+/g, 'ogk_session=[REDACTED]');
}

async function geometry(viewport) {
  // A dock click can resolve before React commits the next route. Wait for
  // browser layout frames rather than inspecting the previous page's height.
  await page.evaluate(async () => {
    await document.fonts.ready;
    await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
  });
  const dimensions = await page.evaluate(() => ({ width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight }));
  assert.ok(dimensions.width <= viewport.width, `Live UI has horizontal overflow at ${new URL(page.url()).pathname}: ${JSON.stringify(dimensions)}`);
  assert.ok(dimensions.height <= viewport.height, `Live UI scrolls at its target viewport at ${new URL(page.url()).pathname}: ${JSON.stringify(dimensions)}`);
}

async function dialogGeometry(dialog, viewport) {
  await dialog.waitFor();
  const box = await dialog.boundingBox();
  assert.ok(box && box.x >= -1 && box.y >= -1 && box.x + box.width <= viewport.width + 1 && box.y + box.height <= viewport.height + 1, 'Live dialog is outside its viewport');
}

async function liveFamily() {
  return page.evaluate(async () => {
    const response = await fetch('/api/family');
    if (!response.ok) throw new Error('The authenticated family API failed');
    return response.json();
  });
}

async function waitOverview() {
  await page.getByRole('heading', { level: 1 }).filter({ hasText: 'Chào' }).waitFor();
}

async function openFamily() {
  await page.goto(baseURL + '/parent/profile', { waitUntil: 'domcontentloaded' });
  await page.getByRole('button', { name: 'Gia đình và thiết bị', exact: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Gia đình và thiết bị', exact: true });
  await dialog.waitFor();
  return dialog;
}

async function check(name, operation) {
  await operation();
  results.push({ name, passed: true });
  console.log('PASS ' + name);
}

try {
  await check('Login and registration forms fit desktop/mobile and reject invalid input before API submission', async () => {
    let authRequests = 0;
    const countAuth = request => { if (/\/api\/auth\/(login|register)$/.test(new URL(request.url()).pathname)) authRequests++; };
    page.on('request', countAuth);
    try {
      for (const viewport of [{ width: 1440, height: 900 }, { width: 393, height: 852 }]) {
        await page.setViewportSize(viewport);
        await page.goto(baseURL + '/login', { waitUntil: 'domcontentloaded' });
        await page.getByRole('heading', { name: 'Chào mừng bố mẹ trở lại', exact: true }).waitFor();
        await geometry(viewport);
        await page.getByLabel('Email', { exact: true }).fill('not-an-email');
        await page.getByLabel('Mật khẩu', { exact: true }).fill('short');
        await page.getByRole('button', { name: 'Đăng nhập', exact: true }).click();
        assert.equal(await page.locator('.account-form').evaluate(form => form.checkValidity()), false);
        await page.getByRole('button', { name: 'Tạo tài khoản mới', exact: true }).click();
        await page.getByRole('heading', { name: 'Tạo không gian gia đình', exact: true }).waitFor();
        await geometry(viewport);
      }
      assert.equal(authRequests, 0, 'Invalid form should not call the authentication API');
    } finally {
      page.off('request', countAuth);
      await page.setViewportSize({ width: 1440, height: 900 });
    }
  });

  await check('React registers through the real local API and receives an HttpOnly session', async () => {
    await page.goto(baseURL + '/login', { waitUntil: 'domcontentloaded' });
    await page.getByRole('button', { name: 'Tạo tài khoản mới', exact: true }).click();
    await page.getByLabel('Tên phụ huynh', { exact: true }).fill('Phụ huynh kiểm thử');
    await page.getByLabel('Email', { exact: true }).fill(email);
    await page.getByLabel('Mật khẩu', { exact: true }).fill(password);
    const registration = page.waitForResponse(response => new URL(response.url()).pathname === '/api/auth/register' && response.request().method() === 'POST');
    await page.getByRole('button', { name: 'Tạo tài khoản', exact: true }).click();
    const registered = await registration;
    const created = await registered.json();
    accountId = created.user?.id;
    assert.ok(registered.ok(), 'The real local registration API rejected the browser request');
    await page.getByRole('heading', { name: 'Gia đình của bạn', exact: true }).waitFor();
    const session = await page.evaluate(async () => {
      const response = await fetch('/api/auth/session');
      return { status: response.status, value: await response.json() };
    });
    assert.equal(session.status, 200);
    assert.equal(session.value.user.email, email);
    assert.equal(accountId, session.value.user.id);
    const cookie = (await context.cookies()).find(item => item.name === 'ogk_session');
    assert.ok(cookie?.httpOnly && cookie.secure);
    assert.equal(cookie.sameSite, 'Lax');
    assert.ok(!(await page.evaluate(() => document.cookie)).includes('ogk_session'));
    const storage = await page.evaluate(() => Object.values(localStorage).join(' '));
    assert.ok(!storage.includes(password));
    assert.ok(!storage.includes('refresh_token') && !storage.includes('access_token'));
  });

  await check('React creates a real child profile and reload preserves the authenticated family', async () => {
    await page.getByLabel('Tên của trẻ', { exact: true }).fill(childName);
    await page.getByRole('button', { name: 'Tạo hồ sơ', exact: true }).click();
    await page.getByRole('heading', { level: 1 }).filter({ hasText: 'Chào' }).waitFor();
    const family = await page.evaluate(async () => (await fetch('/api/family')).json());
    assert.equal(family.children.length, 1);
    assert.equal(family.children[0].name, childName);
    assert.equal(family.devices.length, 0);
    assert.equal(family.policies[0].document.time.weeklySlots.flat().length, 336);
    await page.reload({ waitUntil: 'domcontentloaded' });
    await page.getByRole('heading', { level: 1 }).filter({ hasText: 'Chào' }).waitFor();
    assert.equal(await page.evaluate(() => localStorage.getItem('openguard-kids-data-mode')), 'live');
  });

  await check('React policy edit reaches PostgreSQL with a new version', async () => {
    await page.goto(baseURL + '/parent/apps', { waitUntil: 'domcontentloaded' });
    await page.getByRole('button', { name: 'Lịch tuần', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: 'Lịch sử dụng trong tuần' });
    await dialog.getByLabel('Ngày thường (phút)', { exact: true }).fill('90');
    await dialog.getByRole('button', { name: 'Lưu lịch tuần', exact: true }).click();
    await dialog.waitFor({ state: 'hidden' });
    const family = await page.evaluate(async () => (await fetch('/api/family')).json());
    assert.equal(family.policies[0].document.time.weekdayMinutes, 90);
    assert.equal(family.policies[0].version, 2);
  });

  await check('Live application editor persists process name and SHA-256 through the real policy API', async () => {
    await page.getByRole('button', { name: 'Thêm ứng dụng', exact: true }).click();
    const dialog = page.getByRole('dialog', { name: 'Thiết lập ứng dụng', exact: true });
    await dialog.getByLabel('Tên ứng dụng', { exact: true }).fill('Ứng dụng lab');
    await dialog.getByLabel('Tên tệp thực thi', { exact: true }).fill('notepad.exe');
    await dialog.getByLabel('SHA-256 tệp thực thi', { exact: true }).fill('a'.repeat(64));
    await dialog.getByRole('button', { name: 'Lưu thay đổi', exact: true }).click();
    await dialog.waitFor({ state: 'hidden' });
    const family = await liveFamily();
    const policy = family.policies.find(value => value.child_id === family.children[0].id);
    assert.equal(policy.document.apps[0].processName, 'notepad.exe');
    assert.equal(policy.document.apps[0].sha256, 'a'.repeat(64));
    assert.equal(policy.version, 3);
  });

  await check('Live family dialog creates a second child, switches scope and issues a real enrollment code', async () => {
    let dialog = await openFamily();
    await dialogGeometry(dialog, { width: 1440, height: 900 });
    await dialog.getByLabel('Tên của trẻ', { exact: true }).fill(secondChildName);
    const creating = page.waitForResponse(response => new URL(response.url()).pathname === '/api/children'
      && response.request().method() === 'POST');
    await dialog.getByRole('button', { name: 'Tạo hồ sơ', exact: true }).click();
    const created = await creating;
    assert.equal(created.status(), 201);
    const childId = (await created.json()).id;
    const selected = id => page.waitForFunction(value => JSON.parse(localStorage.getItem('openguard-kids-live-context') || 'null')?.childId === value, id);
    await selected(childId);
    if (!(await dialog.isVisible())) dialog = await openFamily();
    const family = await liveFamily();
    assert.equal(family.children.length, 2);
    const first = family.children.find(value => value.name === childName);
    const second = family.children.find(value => value.name === secondChildName);
    assert.ok(first && second);
    await dialog.getByLabel('Hồ sơ đang xem', { exact: true }).selectOption(first.id);
    await selected(first.id);
    if (!(await dialog.isVisible())) dialog = await openFamily();
    assert.equal((await liveFamily()).policies.find(value => value.child_id === first.id).version, 3);
    await dialog.getByLabel('Tên thiết bị mới', { exact: true }).fill('Máy tính lab');
    const enrollmentResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/enrollment' && response.request().method() === 'POST');
    await dialog.getByRole('button', { name: 'Tạo mã ghép', exact: true }).click();
    const enrolled = await enrollmentResponse;
    const value = await enrolled.json();
    assert.ok(enrolled.ok());
    assert.match(value.code, /^[A-Z2-9]{8}$/);
    assert.ok(Date.parse(value.expires_at) > Date.now() + 9 * 60_000);
    assert.equal(await dialog.locator('.enrollment-result strong').textContent(), value.code);
    await dialog.getByRole('button', { name: 'Đóng', exact: true }).click();
    await dialog.waitFor({ state: 'hidden' });
  });

  await check('A failed real family request shows an error and never falls back to demo data', async () => {
    await page.route('**/api/family', route => route.abort('failed'));
    try {
      await page.reload({ waitUntil: 'domcontentloaded' });
      await page.getByRole('heading', { name: 'Chưa tải được dữ liệu', exact: true }).waitFor();
      assert.equal(await page.evaluate(() => localStorage.getItem('openguard-kids-data-mode')), 'live');
      assert.equal(await page.locator('.parent-app').count(), 0);
    } finally { await page.unroute('**/api/family'); }
    await page.getByRole('button', { name: 'Thử lại', exact: true }).click();
    await page.getByRole('heading', { name: 'Hồ sơ gia đình', exact: true }).waitFor();
    assert.equal((await liveFamily()).parent.id, accountId);
  });

  await check('Live website explanation identifies the parent and the pending Agent application accurately', async () => {
    await page.goto(baseURL + '/parent/web-filter', { waitUntil: 'domcontentloaded' });
    await page.getByRole('button', { name: 'Thêm website', exact: true }).first().click();
    const editor = page.getByRole('dialog', { name: 'Thêm website', exact: true });
    await editor.getByLabel('Tên miền website', { exact: true }).fill('example.com');
    await editor.getByRole('button', { name: 'Thêm vào bộ lọc', exact: true }).click();
    await editor.waitFor({ state: 'hidden' });
    await page.getByRole('button', { name: 'Vì sao chặn example.com', exact: true }).click();
    const reason = page.getByRole('dialog', { name: 'Vì sao website bị giới hạn?', exact: true });
    assert.ok((await reason.textContent()).includes('Phụ huynh kiểm thử'));
    assert.ok((await reason.textContent()).includes('Quy tắc chặn đã được lưu. Thiết bị áp dụng sau khi Agent đồng bộ.'));
    assert.ok(!(await reason.textContent()).includes('bản demo'));
    await reason.getByRole('button', { name: 'Đóng', exact: true }).click();
    await reason.waitFor({ state: 'hidden' });
    await page.goto(baseURL + '/parent/profile', { waitUntil: 'domcontentloaded' });
    await page.getByRole('heading', { name: 'Hồ sơ gia đình', exact: true }).waitFor();
  });

  await check('Logout clears the browser cookie and protects a reloaded Parent route', async () => {
    await page.getByRole('button', { name: 'Đăng xuất', exact: true }).click();
    await page.waitForURL('**/login');
    await page.getByRole('heading', { name: 'Chào mừng bố mẹ trở lại', exact: true }).waitFor();
    assert.ok(!(await context.cookies()).some(value => value.name === 'ogk_session'));
    await page.goto(baseURL + '/parent/overview', { waitUntil: 'domcontentloaded' });
    await page.waitForURL('**/login');
    assert.equal(await page.locator('.parent-app').count(), 0);
  });

  await check('A wrong password is rejected by real Auth and mobile login restores only the real family', async () => {
    await page.setViewportSize({ width: 393, height: 852 });
    await page.getByLabel('Email', { exact: true }).fill(email);
    await page.getByLabel('Mật khẩu', { exact: true }).fill(password + 'wrong');
    let loginResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/auth/login' && response.request().method() === 'POST');
    await page.getByRole('button', { name: 'Đăng nhập', exact: true }).click();
    assert.equal((await loginResponse).status(), 401);
    await page.locator('.account-error').waitFor();
    assert.equal(await page.locator('.parent-app').count(), 0);
    await page.getByLabel('Mật khẩu', { exact: true }).fill(password);
    loginResponse = page.waitForResponse(response => new URL(response.url()).pathname === '/api/auth/login' && response.request().method() === 'POST');
    await page.getByRole('button', { name: 'Đăng nhập', exact: true }).click();
    assert.equal((await loginResponse).status(), 200);
    await waitOverview();
    assert.equal((await liveFamily()).parent.id, accountId);
    await geometry({ width: 393, height: 852 });
  });

  await check('All five live mobile dock destinations fit the target viewport', async () => {
    const dock = page.getByRole('navigation', { name: 'Điều hướng trên điện thoại', exact: true });
    for (const [label, route, heading] of [
      ['Tổng quan', 'overview', /^Chào/],
      ['Thiết bị', 'device', 'Thiết bị của con'],
      ['Yêu cầu', 'requests', 'Yêu cầu của con'],
      ['Báo cáo', 'reports', 'Nhịp sử dụng của con'],
      ['Cài đặt', 'profile', 'Hồ sơ gia đình'],
    ]) {
      await dock.getByRole('button', { name: label, exact: true }).click();
      await page.waitForURL(`**/parent/${route}`);
      await page.getByRole('heading', { level: 1, name: heading, exact: typeof heading === 'string' }).waitFor();
      await geometry({ width: 393, height: 852 });
    }
  });

  await check('Mobile family/enrollment and privacy dialogs stay within the viewport and preserve authenticated scope', async () => {
    const dialog = await openFamily();
    await dialogGeometry(dialog, { width: 393, height: 852 });
    assert.equal(await dialog.getByLabel('Hồ sơ đang xem', { exact: true }).locator('option').count(), 2);
    const selected = await dialog.getByLabel('Hồ sơ đang xem', { exact: true }).inputValue();
    assert.ok((await liveFamily()).children.some(value => value.id === selected));
    await dialog.getByRole('button', { name: 'Đóng', exact: true }).click();
    await dialog.waitFor({ state: 'hidden' });
    await page.getByRole('button', { name: 'Quyền riêng tư', exact: true }).click();
    const privacy = page.getByRole('dialog', { name: 'Quyền riêng tư của gia đình', exact: true });
    await dialogGeometry(privacy, { width: 393, height: 852 });
    await privacy.getByRole('button', { name: 'Đã hiểu', exact: true }).click();
    await privacy.waitFor({ state: 'hidden' });
    await page.getByRole('button', { name: 'Xóa toàn bộ dữ liệu của con tôi', exact: true }).click();
    const deletion = page.getByRole('dialog', { name: 'Xóa toàn bộ dữ liệu của con tôi?', exact: true });
    await dialogGeometry(deletion, { width: 393, height: 852 });
    await deletion.getByRole('button', { name: 'Hủy', exact: true }).click();
    await deletion.waitFor({ state: 'hidden' });
    assert.equal((await liveFamily()).children.filter(value => !value.deleted_at).length, 2);
  });

  assert.deepEqual(runtimeErrors, []);
} catch (error) {
  const message = safeError(error);
  results.push({ name: 'React local integration', passed: false, error: message });
  throw new Error(message);
} finally {
  await browser.close();
  let cleaned = true;
  if (accountId && (status.SERVICE_ROLE_KEY || status.SECRET_KEY)) {
    const key = status.SERVICE_ROLE_KEY || status.SECRET_KEY;
    const headers = { apikey: key, authorization: 'Bearer ' + key };
    const children = await fetch(status.API_URL + '/rest/v1/children?parent_id=eq.' + accountId, {
      method: 'DELETE', headers,
    });
    const response = await fetch(status.API_URL + '/auth/v1/admin/users/' + accountId, {
      method: 'DELETE', headers,
    });
    cleaned = children.ok && response.ok;
    results.push({ name: 'Disposable browser test data cleanup', passed: cleaned });
  }
  await writeFile('docs/testing/supabase-react-results.json', JSON.stringify({
    checked_at: new Date().toISOString(), target: 'local Supabase through React Vite proxy',
    results, runtime_errors: runtimeErrors,
  }, null, 2));
  assert.ok(cleaned, 'Disposable test account cleanup failed');
}
