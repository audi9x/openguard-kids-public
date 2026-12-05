import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { parentPolicyPage } from './fixtures/parent-policy.mjs';

const base = process.env.UI_BASE_URL || 'http://127.0.0.1:5180';
assert.equal(new URL(base).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: 'chrome', chromiumSandbox: true });
try {
  for (const viewport of [{ width: 1440, height: 900 }, { width: 393, height: 852 }]) {
    const { context, page, writes, errors, policy, rejectSave } = await parentPolicyPage(browser, { base, viewport });
    const original = structuredClone(policy.document);
    await page.goto(base + '/parent/apps');
    const open = () => page.getByRole('button', { name: 'Lịch tuần', exact: true }).click();
    await open();
    const dialog = page.getByRole('dialog', { name: 'Lịch sử dụng trong tuần' });
    const weekday = dialog.getByLabel('Ngày thường (phút)', { exact: true });
    const weekend = dialog.getByLabel('Cuối tuần (phút)', { exact: true });
    const save = dialog.getByRole('button', { name: 'Lưu lịch tuần' });
    assert.equal(await weekday.inputValue(), '180');
    await weekday.fill('');
    await weekday.pressSequentially('120');
    assert.deepEqual(errors, [], 'Editing must not unmount the React root');
    assert.equal(await weekday.inputValue(), '120');
    assert.equal(await weekend.inputValue(), '210');
    assert.equal(writes.length, 0);
    for (const invalid of ['', '0', '481', '1.5']) {
      await weekend.fill(invalid);
      await save.click();
      await dialog.getByRole('alert').waitFor();
      assert.equal(writes.length, 0);
    }
    await weekend.fill('240');
    rejectSave();
    await save.click();
    await dialog.getByText('Không thể lưu chính sách thử nghiệm.').waitFor();
    assert.equal(await weekday.inputValue(), '120');
    await save.click();
    await dialog.waitFor({ state: 'hidden' });
    assert.deepEqual(writes.at(-1).document, { ...original, time: { ...original.time, weekdayMinutes: 120, weekendMinutes: 240 } });
    await page.reload();
    await open();
    assert.equal(await weekday.inputValue(), '120');
    assert.equal(await weekend.inputValue(), '240');
    // A parental edit in another session may arrive in the normal background refresh.
    const countBeforeRefresh = writes.length;
    const refreshed = page.waitForResponse(response => new URL(response.url()).pathname === '/api/audit', { timeout: 16000 });
    policy.document.time.weeklySlots[0][12] = false;
    policy.version++;
    await refreshed;
    await weekday.fill('90');
    await save.click();
    await dialog.getByRole('alert').filter({ hasText: 'đã thay đổi' }).waitFor();
    assert.equal(writes.length, countBeforeRefresh);
    assert.equal(policy.document.time.weeklySlots[0][12], false);
    assert.deepEqual(errors, []);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    await context.close();
    console.log('PASS weekly limits, validation, failed save, unchanged slots and reload at', viewport);
  }
} finally { await browser.close(); }
