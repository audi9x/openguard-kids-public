import { chromium } from 'playwright';
import { existsSync } from 'node:fs';
import { mkdir, writeFile } from 'node:fs/promises';

// Run this explicitly only after the functional and responsive checks pass.
// Each capture has a fresh browser context, so saved demo changes and toasts
// cannot leak into the three final deliverables.
const baseURL = process.env.UI_BASE_URL || 'http://127.0.0.1:5180';
const executablePath = process.env.PLAYWRIGHT_EXECUTABLE_PATH || [
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].find(existsSync);
const browser = await chromium.launch({ headless: true, args: ['--disable-lcd-text'], ...(executablePath ? { executablePath } : {}) });
const captures = [
  { name: 'parent-desktop', path: '/parent/overview', width: 1920, height: 1080 },
  { name: 'parent-mobile', path: '/parent/overview', width: 393, height: 852 },
  { name: 'child-desktop', path: '/child', width: 480, height: 600 },
];
const pages = [];
await mkdir('ui-review', { recursive: true });
try {
  // Validate all three pristine views before writing any images.
  for (const capture of captures) {
    const context = await browser.newContext({ viewport: { width: capture.width, height: capture.height }, deviceScaleFactor: 1, reducedMotion: 'reduce' });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    page.on('console', message => {
      const expectedSignedOut = message.location().url?.includes('/api/auth/session') && /401/.test(message.text());
      if (message.type() === 'error' && !expectedSignedOut) errors.push(message.text());
    });
    if (capture.path.startsWith('/parent')) {
      await page.goto(`${baseURL}/login`);
      await page.getByRole('button', { name: 'Xem bản demo', exact: true }).click();
      await page.waitForURL('**/parent/overview');
    }
    const response = await page.goto(`${baseURL}${capture.path}`, { waitUntil: 'domcontentloaded' });
    if (!response?.ok()) throw new Error(`${capture.name}: HTTP ${response?.status() ?? 'no response'}`);
    await page.evaluate(() => document.fonts.ready);
    await page.getByRole('heading', { level: 1 }).waitFor();
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const size = await page.evaluate(() => ({ width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight }));
    if (size.width > capture.width || size.height > capture.height) throw new Error(`${capture.name}: document overflow ${size.width}×${size.height}`);
    const trailingIconAligned = await page.evaluate(() => {
      const icon = document.querySelector('.request-preview-actions [data-position="after"], .child-main-action [data-position="after"]');
      if (!icon) return false;
      const content = icon.closest('.lq-button__content').getBoundingClientRect();
      const bounds = icon.getBoundingClientRect();
      return Math.abs(bounds.top + bounds.height / 2 - (content.top + content.height / 2)) < 2;
    });
    if (!trailingIconAligned) throw new Error(`${capture.name}: trailing button icon not aligned`);
    if (errors.length) throw new Error(`${capture.name}: ${errors.join('; ')}`);
    pages.push({ capture, context, page, errors });
  }
  for (const { capture, page, errors } of pages) {
    const output = `ui-review/${capture.name}.png`;
    await page.screenshot({ path: output, fullPage: false });
    if (errors.length) throw new Error(`${capture.name}: ${errors.join('; ')}`);
    console.log(`Saved ${output} (${capture.width}×${capture.height})`);
  }
  await writeFile('ui-review/capture-manifest.json', JSON.stringify(captures.map(capture => ({ file: `${capture.name}.png`, route: capture.path, sourceBaseURL: baseURL, viewport: { width: capture.width, height: capture.height }, deviceScaleFactor: 1, pristineContext: true, demoEntry: capture.path.startsWith('/parent') ? 'Explicit Xem bản demo click' : 'Separate Child demo route' })), null, 2));
} finally {
  await browser.close();
}
