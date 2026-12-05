import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { parentPolicyPage } from './fixtures/parent-policy.mjs';

const base = process.env.UI_BASE_URL || 'http://127.0.0.1:5180';
assert.equal(new URL(base).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: 'chrome', chromiumSandbox: true });

async function history(page) {
  await page.getByRole('button', { name: 'Hôm nay em đã dùng gì và quy tắc' }).click();
  const dialog = page.getByRole('dialog', { name: 'Hoạt động & quy tắc' });
  await dialog.getByText('Lịch sử', { exact: true }).click();
  return dialog;
}

try {
  const { context, page, policy, errors } = await parentPolicyPage(browser, { base, viewport: { width: 480, height: 600 } });
  const before = structuredClone(policy.document);
  before.apps = [{ id: 'test-app', name: 'Microsoft Word', allowed: false, limitMinutes: 45 }];
  before.web.rules = [{ hostname: 'video.example.org', enabled: true }];
  const after = structuredClone(before);
  after.time.weekdayMinutes = 120;
  after.time.weekendMinutes = 240;
  after.time.weeklySlots[0][12] = false;
  after.web.rules = [{ hostname: 'games.example.org', enabled: true }];
  after.web.approvedDomains.push('library.example.org');
  after.web.blockedCategories.push('social', 'unclassified');
  after.web.safeSearch = false;
  after.apps[0].allowed = true;
  const internal = '00000000-0000-4000-8000-000000000001';
  const make = (n, action, a, b, actor = 'Bố mẹ') => ({ id: 'event-' + n, action, before: a, after: b, actor,
    at: `2026-01-0${n}T10:02:00Z`, actor_id: internal, device_id: internal, revision: n });
  const entries = [
    make(1, 'command_lock', null, { command_id: internal }),
    make(3, 'policy_updated', '{broken', { sha256: 'a'.repeat(64) }, internal),
    make(2, 'policy_updated', JSON.stringify(after), JSON.stringify(before)),
    make(4, 'policy_updated', before, after),
  ];
  const status = { child_id: 'test-child', device_id: 'test-device', used_seconds: 60, remaining_seconds: 7140,
    effective_limit_seconds: 7200, policy_version: 4, locked: false, management_active: true, online: false };
  await context.route('**/bridge/**', route => {
    const op = new URL(route.request().url()).pathname.split('/').at(-1);
    const replies = {
      session: { csrf_token: 'fixture', mode: 'child', agent: { service_state: 'running', paired: true } },
      status, rules: { document: policy.document, version: 4, actor: 'Bố mẹ' },
      audit: { data: { entries }, online: false }, requests: { data: { requests: [] } }, reports: { data: null },
    };
    assert.ok(Object.hasOwn(replies, op));
    return route.fulfill({ json: replies[op] });
  });
  await page.goto(base + '/child?agent=1');
  const dialog = await history(page);
  const items = dialog.locator('.child-audit-list > li');
  const newest = items.nth(0);
  await newest.getByText('Bố mẹ đã đổi giới hạn ngày thường từ 180 phút xuống 120 phút.', { exact: true }).waitFor();
  for (const expected of ['giới hạn cuối tuần từ 210 phút lên 240 phút', 'lịch Thứ Hai từ 06:00–20:00 sang 06:30–20:00',
    'bỏ quy tắc chặn riêng cho video.example.org', 'đặt quy tắc chặn games.example.org', 'cho phép library.example.org',
    'bật chặn website chưa phân loại', 'chặn nhóm website mạng xã hội', 'tắt chế độ tìm kiếm an toàn', 'cho phép ứng dụng Microsoft Word']) {
    assert.ok((await newest.innerText()).includes(expected), expected);
  }
  assert.equal(await newest.locator('time').getAttribute('datetime'), entries[3].at);
  assert.equal(await newest.locator('svg').count(), 1);
  await items.nth(1).getByText('Quy tắc sử dụng máy tính đã được cập nhật.', { exact: true }).waitFor();
  assert.equal(await items.nth(1).locator('small > span').count(), 0, 'An identifier is not the name of an actor');
  assert.ok((await items.nth(2).innerText()).includes('tắt chặn website chưa phân loại'));
  for (const viewport of [{ width: 480, height: 600 }, { width: 393, height: 852 }]) {
    await page.setViewportSize(viewport);
    const box = await dialog.boundingBox();
    assert.ok(box && box.x >= -1 && box.y >= -1 && box.x + box.width <= viewport.width + 1 && box.y + box.height <= viewport.height + 1);
    assert.doesNotMatch(await dialog.innerText(), /[{}]|policy_updated|weekdayMinutes|device_id|sha256|00000000-0000|a{64}/);
  }
  await dialog.getByRole('button', { name: 'Trang sau' }).click();
  await items.first().getByText('Đã gửi lệnh khóa máy.', { exact: true }).waitFor();
  assert.deepEqual(errors, []);
  await context.close();
  console.log('PASS Child history: typed and serialized snapshots, sorting, pagination, privacy and missing data');

  const demo = await parentPolicyPage(browser, { base, viewport: { width: 480, height: 600 } });
  await demo.context.addInitScript(() => {
    localStorage.setItem('openguard-kids-data-mode', 'demo');
    sessionStorage.setItem('openguard-kids-explicit-demo', 'true');
  });
  await demo.page.goto(base + '/parent/apps');
  await demo.page.getByRole('button', { name: 'Lịch tuần', exact: true }).click();
  await demo.page.getByLabel('Ngày thường (phút)', { exact: true }).fill('95');
  await demo.page.getByRole('button', { name: 'Lưu lịch tuần' }).click();
  await demo.page.getByRole('dialog', { name: 'Lịch sử dụng trong tuần' }).waitFor({ state: 'hidden' });
  await demo.page.goto(base + '/child');
  const legacy = await history(demo.page);
  await legacy.getByText('Minh đã đổi giới hạn ngày thường từ 120 phút xuống 95 phút.', { exact: true }).waitFor();
  assert.deepEqual(demo.errors, []);
  await demo.context.close();
  console.log('PASS existing v2 demo audit entries remain readable after reload');
} finally { await browser.close(); }
