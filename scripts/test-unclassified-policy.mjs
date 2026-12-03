import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { parentPolicyPage } from './fixtures/parent-policy.mjs';

const base = process.env.UI_BASE_URL || 'http://127.0.0.1:5180';
assert.equal(new URL(base).hostname, '127.0.0.1');
const browser = await chromium.launch({ channel: 'chrome', chromiumSandbox: true });
try {
  for (const viewport of [{ width: 1440, height: 900 }, { width: 393, height: 852 }]) {
    const { page, policy, context, writes, errors } = await parentPolicyPage(browser, { base, viewport });
    const original = structuredClone(policy.document);
    await page.goto(base + '/parent/web-filter');
    const open = () => page.getByRole('button', { name: 'Cấu hình bộ lọc' }).click();
    const dialog = page.getByRole('dialog', { name: 'Cấu hình bộ lọc' });
    const toggle = dialog.getByRole('switch', { name: 'Chặn website chưa phân loại', exact: true });
    for (const enabled of [true, false]) {
      await open();
      assert.equal(await toggle.isChecked(), !enabled);
      await toggle.click();
      await dialog.getByRole('button', { name: 'Lưu bộ lọc' }).click();
      await dialog.waitFor({ state: 'hidden' });
      assert.deepEqual(writes.at(-1).document, { ...original, web: { ...original.web,
        blockedCategories: enabled ? ['games', 'unclassified'] : ['games'] } });
      await page.reload();
    }
    await open();
    assert.equal(await toggle.isChecked(), false);
    assert.deepEqual(errors, []);
    await context.close();
    console.log('PASS saved category switch and unchanged policy fields at', viewport);
  }
} finally { await browser.close(); }
