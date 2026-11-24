import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { writeFile } from 'node:fs/promises';
import { setTimeout as delay } from 'node:timers/promises';

const origin = 'http://127.0.0.1:5196';
// Run npm run build first so this suite observes the bundle used by the installer.
const server = spawn(process.execPath, ['node_modules/vite/bin/vite.js', 'preview', '--host', '127.0.0.1', '--port', '5196', '--strictPort'], { stdio: 'ignore' });
const evidence = { scope: 'React in Chrome with intercepted fixture API. No hardware or Cloud assertions.', checks: [] };
const childId = '00000000-0000-4000-8000-000000000001';
const parent = { id: '00000000-0000-4000-8000-000000000002', email: 'lab@example.org', name: 'Lab' };
const device = { id: '00000000-0000-4000-8000-000000000003', child_id: childId, name: 'VM Lab', online: true,
  last_seen: new Date().toISOString(), used_seconds: 0, effective_limit_seconds: 7200, policy_version: 1, locked: true };
const family = { parent, devices: [device], children: [{ id: childId, name: 'Lab', age: 10, deleted_at: null }],
  requests: [], commands: [], policies: [{ child_id: childId, version: 1, document: {
    timezone: 'Asia/Bangkok', time: { weekdayMinutes: 120, weekendMinutes: 120, weeklySlots: Array.from({ length: 7 }, () => Array(48).fill(true)) },
    web: { enabled: true, rules: [] }, apps: [],
  } }] };
let browser;
try {
  let ready = false;
  for (let attempt = 0; attempt < 30; attempt++) {
    if (server.exitCode !== null) throw new Error('Vite exited before readiness.');
    try { ready = (await fetch(origin, { signal: AbortSignal.timeout(1500) })).ok; } catch { /* bounded startup retry */ }
    if (ready) break;
    await delay(300);
  }
  assert.ok(ready);
  browser = await chromium.launch({ channel: 'chrome', headless: true, chromiumSandbox: true });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
  page.setDefaultTimeout(8000);
  let waiting;
  let sequence = 0;
  await page.route('**/api/**', async route => {
    const uri = new URL(route.request().url());
    const json = value => route.fulfill({ json: value });
    if (uri.pathname === '/api/auth/session') return json({ user: { ...parent, role: 'parent' }, csrf_token: 'local-fixture' });
    if (uri.pathname === '/api/commands' && route.request().method() === 'POST') {
      assert.equal(route.request().headers()['x-csrf-token'], 'local-fixture');
      const sent = route.request().postDataJSON();
      assert.equal(sent.device_id, device.id);
      const command = { ...sent, id: String(++sequence), status: 'pending', created_at: new Date().toISOString(), payload: { minutes: sent.minutes } };
      family.commands.unshift(command);
      waiting = { command, polled: 0 };
      return json({ command });
    }
    if (uri.pathname === '/api/family') {
      if (waiting && ++waiting.polled === 2) {
        const { command } = waiting;
        command.status = 'executed';
        if (command.kind === 'lock') device.locked = true;
        if (command.kind === 'grant_time') device.effective_limit_seconds += command.minutes * 60;
        waiting = undefined;
      }
      return json(family);
    }
    if (uri.pathname === '/api/commands') return json({ commands: family.commands });
    if (uri.pathname === '/api/audit') return json({ entries: [] });
    if (uri.pathname === '/api/reports') return json({ period: uri.searchParams.get('period'), apps: [], domains: [], events: [], chart: [] });
    return route.abort();
  });
  await page.goto(origin + '/parent/remote', { waitUntil: 'domcontentloaded', timeout: 25000 });
  const show = async (label, confirmation = label) => {
    await page.getByRole('button', { name: label, exact: true }).click();
    await page.getByRole('dialog').getByRole('button', { name: confirmation, exact: true }).click();
  };
  const closeHistory = async () => { await page.getByRole('dialog').getByRole('button', { name: 'Đóng', exact: true }).first().click(); };
  const panel = page.locator('.remote-action-panel');
  await panel.getByRole('button', { name: 'Khóa máy', exact: true }).waitFor();
  assert.equal(await page.getByTestId('lock-state').textContent(), 'Đã khóa');
  assert.equal(await panel.getByRole('button', { name: 'Mở khóa quy tắc', exact: true }).count(), 0);
  assert.equal(await panel.getByRole('button', { name: /Nghỉ 15 phút|Tạm dừng giới hạn/ }).count(), 0);
  evidence.checks.push('A Windows-only lock offers no OGK release and unsupported actions are absent');
  await show('Khóa máy');
  await panel.locator('button').filter({ hasText: /^Mở khóa quy tắc$/ }).waitFor();
  assert.equal(await page.getByTestId('lock-state').textContent(), 'Đã khóa');
  evidence.checks.push('Executed lock switches the action and publishes physical lock');
  await closeHistory();
  await show('Mở khóa quy tắc');
  await panel.locator('button').filter({ hasText: /^Khóa máy$/ }).waitFor();
  assert.equal(await page.getByTestId('lock-state').textContent(), 'Đã khóa');
  evidence.checks.push('Release changes only the OGK action while Windows is physically locked');
  await closeHistory();
  await show('Thêm 15 phút');
  await page.locator('.device-state-strip').getByText('2 giờ 15 phút', { exact: true }).waitFor();
  assert.equal(family.commands.filter(command => command.kind === 'grant_time').length, 1);
  evidence.checks.push('Effective limit updates after acknowledgement and the browser sends one grant');
  evidence.status = 'PASS';
} catch (error) {
  evidence.status = 'FAIL';
  evidence.error = error.message;
  process.exitCode = 1;
} finally {
  if (browser) await browser.close();
  if (server.exitCode === null) {
    const exited = once(server, 'exit');
    server.kill();
    await exited;
  }
  await writeFile('docs/testing/evidence/full-acceptance-command-ui.json', JSON.stringify(evidence, null, 2) + '\n');
  console.log(JSON.stringify(evidence));
}
