import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { parentPolicyPage } from './fixtures/parent-policy.mjs';

const base = process.env.UI_BASE_URL || 'http://127.0.0.1:5180';
const browser = await chromium.launch({ channel: 'chrome', chromiumSandbox: true });
try {
  for (const viewport of [{ width: 1440, height: 900 }, { width: 393, height: 852 }]) {
    const { context, page, writes, errors, rejectSave, policy } = await parentPolicyPage(browser, { base, viewport });
    const unexpected = [];
    page.on('console', message => {
      if (message.type() !== 'error') return;
      if (message.location().url.includes('/api/policy') && message.text().includes('422')) return;
      if (!message.location().url.startsWith(base) && message.text().includes('net::ERR_FAILED')) return;
      unexpected.push(message.text());
    });
    await page.addInitScript(() => {
      window.addEventListener('unhandledrejection', () => console.error('Unhandled promise rejection'));
    });
    await page.goto(base + '/parent/apps', { waitUntil: 'domcontentloaded' });
    const button = name => page.getByRole('button', { name, exact: true });
    const field = name => page.getByLabel(name, { exact: true });
    const dialog = page.locator('.settings-edit-dialog[role="dialog"]');
    const save = () => button('Lưu thay đổi').click();
    async function replace(label, value) {
      const input = field(label);
      await input.click();
      await input.press('Control+a');
      await input.press('Backspace');
      assert.equal(await input.inputValue(), '');
      await input.fill(value);
    }
    await button('Thêm ứng dụng').click();
    await field('Tên ứng dụng').pressSequentially('ABC');
    await replace('Tên ứng dụng', 'Lớp học');
    await replace('Tên tệp thực thi', 'class.exe');
    await replace('SHA-256 tệp thực thi', 'z'.repeat(64));
    await save();
    await dialog.getByRole('alert').waitFor();
    await replace('SHA-256 tệp thực thi', 'a'.repeat(64));
    for (const value of ['', '14', '481', '15.5']) {
      await replace('Số phút mỗi ngày', value);
      await save();
      assert.equal(writes.length, 0);
    }
    await replace('Số phút mỗi ngày', '15');
    await field('Áp dụng khung giờ').click();
    await replace('Bắt đầu', '18:00');
    await replace('Kết thúc', '17:59');
    await save();
    await dialog.getByText('Giờ kết thúc cần sau giờ bắt đầu trong cùng ngày.').waitFor();
    await replace('Bắt đầu', '08:00');
    rejectSave();
    await save();
    await dialog.getByText('Không thể lưu chính sách thử nghiệm.').waitFor();
    await save();
    await dialog.waitFor({ state: 'hidden' });
    assert.equal(policy.document.apps[0].limitMinutes, 15);
    await page.reload();
    const edit = () => button('Chỉnh sửa Lớp học').click();
    await edit();
    await replace('Số phút mỗi ngày', '480');
    await button('Hủy').click();
    await edit();
    assert.equal(await field('Số phút mỗi ngày').inputValue(), '15');
    await replace('Số phút mỗi ngày', '480');
    await replace('Kết thúc', '');
    await field('Áp dụng khung giờ').click();
    await save();
    await dialog.waitFor({ state: 'hidden' });
    assert.equal(policy.document.apps[0].limitMinutes, 480);
    assert.deepEqual(policy.document.apps[0].schedule, { start: '08:00', end: '17:59' });

    await page.goto(base + '/parent/web-filter');
    await button('Cấu hình bộ lọc').click();
    await page.getByText('Miễn chặn', { exact: true }).click();
    await replace('Tên miền trường học', 'invalid host');
    await button('Thêm tên miền').click();
    await page.getByRole('alert').waitFor();
    await replace('Tên miền trường học', 'library.example.org');
    await button('Thêm tên miền').click();
    await button('Lưu bộ lọc').click();
    await page.getByRole('dialog', { name: 'Cấu hình bộ lọc' }).waitFor({ state: 'hidden' });
    assert.ok(policy.document.web.schoolDomains.includes('library.example.org'));

    await page.goto(base + '/parent/device');
    await button('Đổi giới hạn').click();
    await replace('Số phút mỗi ngày', '1');
    await button('Lưu giới hạn').click();
    await dialog.waitFor({ state: 'hidden' });
    await page.goto(base + '/parent/profile');
    await button('Gia đình và thiết bị').click();
    await replace('Tên của trẻ', 'An');
    await replace('Tuổi của trẻ', '19');
    await button('Tạo hồ sơ').click();
    assert.equal(await field('Tuổi của trẻ').evaluate(el => el.validity.rangeOverflow), true);
    await replace('Tuổi của trẻ', '3');
    await page.route('**/api/children', route => {
      const child = route.request().postDataJSON();
      assert.equal(child.age, 3);
      return route.fulfill({ json: { ...child, id: 'test-child' } });
    });
    await button('Tạo hồ sơ').click();
    await page.waitForFunction(() => document.querySelector('input[maxlength="30"]')?.value === '');
    await replace('Tên thiết bị mới', 'Máy thử');
    await page.route('**/api/enrollment', route => route.fulfill({ json: {
      code: 'TESTCODE', expires_at: new Date(Date.now() + 600000).toISOString(),
    } }));
    await button('Tạo mã ghép').click();
    await page.getByText('TESTCODE', { exact: true }).waitFor();
    await page.getByRole('dialog', { name: 'Gia đình và thiết bị' }).getByRole('button', { name: 'Đóng', exact: true }).last().click();
    policy.document.time.weeklySlots = [];
    await page.reload();
    await page.getByText('Dữ liệu chính sách chưa hợp lệ. Hãy tải lại trước khi chỉnh sửa.').waitFor();
    assert.deepEqual(errors, []);
    assert.deepEqual(unexpected, []);
    await context.close();
    console.log('PASS create/edit, errors, numeric drafts, reload, family and malformed policy', viewport);
  }
} finally { await browser.close(); }
