import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { existsSync } from 'node:fs';
import { mkdir, readFile, writeFile } from 'node:fs/promises';

const baseURL = process.env.UI_BASE_URL || 'http://127.0.0.1:5180';
const executablePath = process.env.PLAYWRIGHT_EXECUTABLE_PATH || ['C:/Program Files/Google/Chrome/Application/chrome.exe', 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'].find(existsSync);
const browser = await chromium.launch({ headless: true, ...(executablePath ? { executablePath } : {}) });
const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce', acceptDownloads: true });
const page = await context.newPage();
page.setDefaultTimeout(7000);
const report = { checkedAt: new Date().toISOString(), browser: browser.version(), checks: [], runtimeErrors: [] };
page.on('pageerror', error => report.runtimeErrors.push(error.message));
const key = 'openguard-kids-demo-v2';
const stored = () => page.evaluate(key => JSON.parse(localStorage.getItem(key) || 'null'), key);
const dialog = () => page.getByRole('dialog', { name: 'Import danh sách website', exact: true });
const upload = (name, text) => dialog().getByLabel('Chọn file CSV hoặc TXT', { exact: true }).setInputFiles({ name, mimeType: name.endsWith('.csv') ? 'text/csv' : 'text/plain', buffer: Buffer.from(text) });
const open = async () => { await page.getByRole('button', { name: 'Import danh sách', exact: true }).click(); await dialog().waitFor(); };
const preview = async () => { await dialog().getByRole('button', { name: 'Xem trước', exact: true }).click(); await dialog().locator('.website-import-content[aria-busy="false"]').waitFor(); await dialog().getByRole('region', { name: 'Xem trước danh sách website' }).waitFor(); };
const close = async () => { await dialog().getByRole('button', { name: 'Hủy', exact: true }).click(); await dialog().waitFor({ state: 'hidden' }); };
const confirm = () => dialog().getByRole('button', { name: 'Xác nhận thêm vào bộ lọc', exact: true });
async function run(name, check) {
  try { await check(); report.checks.push({ name, passed: true }); console.log(`PASS ${name}`); }
  catch (error) { report.checks.push({ name, passed: false, error: error.message }); console.log(`FAIL ${name}: ${error.message.split('\n')[0]}`); }
}
try {
  await page.goto(`${baseURL}/parent/web-filter`);
  await page.getByRole('heading', { name: 'Lọc web', exact: true }).waitFor();
  await run('CSV template download contains the documented single domain column', async () => {
    const pending = page.waitForEvent('download');
    await page.getByRole('button', { name: 'Tải file mẫu', exact: true }).click();
    const download = await pending;
    assert.equal(download.suggestedFilename(), 'openguard-website-mau.csv');
    assert.equal((await readFile(await download.path(), 'utf8')).replace(/^\ufeff/, ''), 'domain\nfacebook.com\ntiktok.com\nyoutube.com\n');
  });
  const mixed = 'domain\nHTTPS://WWW.Import-One.Example.com/private?q=sensitive\nimport-one.example.com\ntiktok.com\nnot valid\nhelp.tongdai111.vn\n';
  await run('CSV preview shows valid, duplicate, invalid and protected rows without saving', async () => {
    await open();
    const before = await stored();
    await upload('mixed.csv', mixed);
    await preview();
    assert.deepEqual(await dialog().locator('.website-import-counts dd').allTextContents(), ['1', '2', '1', '1']);
    assert.equal(await dialog().getByText('Dòng 5', { exact: true }).count(), 1);
    assert.equal(await dialog().getByText('Dữ liệu không hợp lệ', { exact: true }).count(), 1);
    assert.equal(await dialog().getByText(/q=sensitive/).count(), 0);
    assert.deepEqual(await stored(), before);
    await close();
    assert.deepEqual(await stored(), before, 'Cancel must never persist preview data');
  });
  await run('CSV confirmation adds only accepted hostnames in one policy revision', async () => {
    await open();
    const before = await stored();
    await upload('mixed.csv', mixed);
    await preview();
    await confirm().click();
    await dialog().waitFor({ state: 'hidden' });
    const after = await stored();
    assert.equal(after.policy.revision, (before?.policy.revision ?? 1) + 1);
    assert.equal(after.webFilter.rules.filter(row => row.hostname === 'import-one.example.com').length, 1);
    assert.equal(after.webFilter.rules.some(row => row.hostname.includes('/')), false);
    assert.equal(after.webFilter.rules.some(row => row.hostname.endsWith('tongdai111.vn')), false);
  });
  await run('TXT accepts URL hostnames and keeps the manual add workflow', async () => {
    await open(); await upload('domains.txt', '\n Import-Two.Example.COM \nhttps://import-three.example.com:8080/path#x\n'); await preview();
    assert.deepEqual(await dialog().locator('.website-import-counts dd').allTextContents(), ['2', '0', '0', '0']);
    await confirm().click(); await dialog().waitFor({ state: 'hidden' });
    await page.getByRole('button', { name: 'Thêm website', exact: true }).click();
    const add = page.getByRole('dialog', { name: 'Thêm website', exact: true });
    await add.getByLabel('Tên miền website', { exact: true }).fill('manual-import.example.com');
    await add.getByRole('button', { name: 'Thêm vào bộ lọc', exact: true }).click();
    await add.waitFor({ state: 'hidden' });
    assert.equal((await stored()).webFilter.rules.some(row => row.hostname === 'manual-import.example.com'), true);
  });
  await run('Empty, wrong-format, oversized and all-invalid files cannot be confirmed', async () => {
    await open();
    for (const [name, text, expected] of [['empty.txt', '', 'File đang trống.'], ['wrong.json', '{}', 'Chỉ hỗ trợ file'], ['large.txt', 'x'.repeat(262145), 'File vượt quá 256 KB']]) {
      await upload(name, text);
      assert.equal(await dialog().getByRole('alert').filter({ hasText: expected }).count(), 1);
      assert.equal(await confirm().isDisabled(), true);
    }
    await upload('header.csv', 'domain\n');
    await dialog().getByRole('button', { name: 'Xem trước', exact: true }).click();
    await dialog().getByRole('alert').filter({ hasText: 'File chưa có tên miền' }).waitFor();
    await upload('invalid.txt', 'not valid\nftp://invalid.example.com'); await preview();
    assert.deepEqual(await dialog().locator('.website-import-counts dd').allTextContents(), ['0', '0', '2', '0']);
    assert.equal(await confirm().isDisabled(), true);
    await close();
  });
  await run('Concurrent manual change disables stale confirmation and requires a new preview', async () => {
    await open(); await upload('conflict.txt', 'concurrent-import.example.com'); await preview();
    const other = await context.newPage();
    try {
      await other.goto(`${baseURL}/parent/web-filter`);
      await other.getByRole('button', { name: 'Thêm website', exact: true }).click();
      await other.getByLabel('Tên miền website', { exact: true }).fill('concurrent-manual.example.com');
      await other.getByRole('button', { name: 'Thêm vào bộ lọc', exact: true }).click();
      await dialog().getByRole('alert').filter({ hasText: 'Hồ sơ hoặc quy tắc đã thay đổi' }).waitFor();
      assert.equal(await confirm().isDisabled(), true);
      await preview(); assert.equal(await confirm().isEnabled(), true);
      await confirm().click(); await dialog().waitFor({ state: 'hidden' });
      const names = (await stored()).webFilter.rules.map(row => row.hostname);
      assert.equal(names.includes('concurrent-import.example.com') && names.includes('concurrent-manual.example.com'), true);
    } finally { await other.close(); }
  });
  await run('1,000-row import preview paginates and commits the whole accepted batch', async () => {
    await open();
    const before = await stored();
    await upload('bulk.txt', Array.from({ length: 1000 }, (_, index) => `bulk-${index}.example.com`).join('\n'));
    await preview();
    assert.deepEqual(await dialog().locator('.website-import-counts dd').allTextContents(), ['1000', '0', '0', '0']);
    assert.equal(await dialog().locator('.website-import-rows > li').count(), 8);
    await dialog().getByRole('button', { name: 'Trang sau', exact: true }).click();
    assert.equal(await dialog().getByText('Dòng 9', { exact: true }).count(), 1);
    await confirm().click(); await dialog().waitFor({ state: 'hidden' });
    const after = await stored();
    assert.equal(after.webFilter.rules.length, before.webFilter.rules.length + 1000);
    assert.equal(after.policy.revision, before.policy.revision + 1);
  });
  await run('Desktop/mobile list and import dialog have no horizontal overflow', async () => {
    for (const viewport of [{ width: 1440, height: 900 }, { width: 1536, height: 864 }, { width: 1920, height: 1080 }, { width: 393, height: 852 }]) {
      await page.setViewportSize(viewport);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
      const dimensions = await page.evaluate(() => ({ height: document.documentElement.scrollHeight, viewport: innerHeight, items: [...document.querySelectorAll('.page-header,.web-protection-panel,.websites-panel,.settings-footnote,.website-rule,.pager')].map(element => ({ name: element.className, top: Math.round(element.getBoundingClientRect().top), height: Math.round(element.getBoundingClientRect().height), bottom: Math.round(element.getBoundingClientRect().bottom) })) }));
      assert.equal(dimensions.height <= dimensions.viewport + 1, true, `List scroll at ${viewport.width}: ${JSON.stringify(dimensions)}`);
      await open(); await upload('mobile.txt', 'mobile-import.example.com\nnot valid'); await preview();
      await confirm().scrollIntoViewIfNeeded();
      const bounds = await confirm().boundingBox();
      assert.ok(bounds && bounds.x >= 0 && bounds.x + bounds.width <= viewport.width && bounds.y >= 0 && bounds.y + bounds.height <= viewport.height);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
      await close();
    }
  });
} finally {
  await browser.close();
  await mkdir('docs/testing', { recursive: true });
  report.passed = report.checks.filter(row => row.passed).length;
  report.failed = report.checks.filter(row => !row.passed).length;
  await writeFile('docs/testing/website-import-ui-results.json', JSON.stringify(report, null, 2));
}
assert.equal(report.failed, 0);
assert.equal(report.runtimeErrors.length, 0);
