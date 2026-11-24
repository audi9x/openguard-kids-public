import assert from 'node:assert/strict';
import { readFile, mkdir, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import ts from 'typescript';

// Exercise the real store without rendering UI or replacing the browser tests.
const output = resolve('.tmp/state-tests');
await mkdir(output, { recursive: true });
const catalog = JSON.parse(await readFile('supabase/functions/_shared/website-classification.json', 'utf8'));
await writeFile(`${output}/website-catalog.mjs`, `export const BASE_CLASSIFICATION = ${JSON.stringify(catalog.entries.map(({ hostname, category }) => ({ hostname, category })))};\n`);
for (const name of ['seed', 'websiteImport', 'store']) {
  const source = await readFile(`src/state/${name}.ts`, 'utf8');
  const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext, verbatimModuleSyntax: true } }).outputText.replace("from './seed'", "from './seed.mjs'").replace("from './websiteImport'", "from './websiteImport.mjs'").replace("from '../lib/website-catalog'", "from './website-catalog.mjs'");
  await writeFile(`${output}/${name}.mjs`, compiled);
}

class DemoStorage {
  values = new Map();
  getItem(key) { return this.values.get(key) ?? null; }
  setItem(key, value) { this.values.set(key, String(value)); }
  removeItem(key) { this.values.delete(key); }
  clear() { this.values.clear(); }
}
const localStorage = new DemoStorage();
globalThis.window = Object.assign(new EventTarget(), { localStorage });
let sequence = 0;
const loadStore = () => import(`${pathToFileURL(`${output}/store.mjs`).href}?instance=${sequence++}`);
const { demoStore, DEMO_STORAGE_KEY, normalizeHostname } = await loadStore();
const actions = demoStore.actions;
const current = demoStore.getSnapshot;
const saved = () => JSON.parse(localStorage.getItem(DEMO_STORAGE_KEY));
const storageEvent = key => {
  const event = new Event('storage');
  Object.defineProperty(event, 'key', { value: key });
  window.dispatchEvent(event);
};

actions.resetDemo();
assert.equal(current().parent.name, 'Minh');
assert.equal(current().child.age, 10);
assert.equal(current().apps.length, 6);
assert.equal(current().device.dailyLimitMinutes - current().device.usedMinutes, 45);
assert.deepEqual(Object.keys(current().reports), ['today', 'week', 'month']);
assert.equal(current().apps.reduce((total, app) => total + app.usedMinutes, 0), 75);

const original = current();
actions.updateApplication('minecraft', { allowed: true, limitMinutes: 60, schedule: { start: '16:00', end: '18:00' } });
assert.equal(original.apps.find(app => app.id === 'minecraft').allowed, false);
assert.equal(current().apps.find(app => app.id === 'minecraft').allowed, true);
assert.equal(current().apps.find(app => app.id === 'minecraft').schedule.start, '16:00');
assert.throws(() => actions.updateApplication('minecraft', { schedule: { start: '18:00', end: '17:00' } }));
assert.throws(() => actions.updateApplication('minecraft', { limitMinutes: -1 }));

const requestId = actions.submitRequest({ kind: 'time', minutes: 15, note: 'Con muốn hoàn thành bài tập.' });
assert.equal(current().requests.find(request => request.id === requestId).status, 'pending');
actions.decideRequest(requestId, 'approved');
assert.equal(current().device.dailyLimitMinutes, 135);
assert.equal(current().device.usedMinutes, 75);
assert.equal(current().requests.find(request => request.id === requestId).status, 'approved');
const countAfterApproval = current().notifications.length;
actions.decideRequest(requestId, 'approved');
actions.decideRequest(requestId, 'rejected');
assert.equal(current().device.dailyLimitMinutes, 135, 'repeated or stale approval cannot grant time twice');
assert.equal(current().notifications.length, countAfterApproval, 'repeated decision must not duplicate notifications');

const appRequest = actions.submitRequest({ kind: 'app', appId: 'youtube' });
actions.decideRequest(appRequest, 'approved');
assert.equal(current().apps.find(app => app.id === 'youtube').allowed, true);
const websiteRequest = actions.submitRequest({ kind: 'website', website: 'https://www.crazygames.com/play' });
actions.decideRequest(websiteRequest, 'approved');
assert.equal(current().webFilter.rules.some(rule => rule.hostname === 'crazygames.com'), false);
const rejected = actions.submitRequest({ kind: 'time', minutes: 30 });
actions.decideRequest(rejected, 'rejected');
assert.equal(current().requests.find(request => request.id === rejected).status, 'rejected');
assert.equal(current().device.dailyLimitMinutes, 135);
assert.match(current().notifications[0].message, /chưa được đồng ý/);
assert.throws(() => actions.submitRequest({ kind: 'time', minutes: 999 }));
assert.throws(() => actions.submitRequest({ kind: 'app', appId: 'missing' }));

actions.addWebsite('https://WWW.Example.com/learning');
const addedWebsite = current().webFilter.rules.find(rule => rule.hostname === 'example.com');
assert.ok(addedWebsite);
assert.equal(normalizeHostname('Example.com.'), 'example.com');
assert.throws(() => actions.addWebsite('www.example.com'));
assert.throws(() => actions.addWebsite('not a website'));
assert.throws(() => actions.addWebsite('javascript://example.com'));
actions.updateWebsite(addedWebsite.id, false);
assert.equal(current().webFilter.rules.find(rule => rule.id === addedWebsite.id).enabled, false);
actions.removeWebsite(addedWebsite.id);
assert.equal(current().webFilter.rules.some(rule => rule.id === addedWebsite.id), false);
actions.setWebFilterEnabled(false);
assert.equal(current().webFilter.enabled, false);

actions.setDailyLimit(180);
assert.equal(current().device.dailyLimitMinutes, 180);
assert.throws(() => actions.setDailyLimit(0));
actions.setLocked(true);
assert.equal(current().device.locked, true);
actions.setLocked(false);
assert.equal(current().device.locked, false);
actions.setPaused(true);
assert.equal(current().device.paused, true);
actions.setPaused(false);
assert.equal(current().device.paused, false);
actions.startBreak();
assert.ok(Date.parse(current().device.breakUntil) - Date.now() > 14 * 60_000);
actions.endBreak();
assert.equal(current().device.breakUntil, null);

const profile = { parentName: 'Minh Phạm', childName: 'An Nhiên', email: 'MINH@example.com', age: 11, deviceName: 'An-Laptop', notificationsEnabled: false };
actions.saveProfile(profile);
assert.equal(current().parent.email, 'minh@example.com');
assert.equal(current().child.name, 'An Nhiên');
assert.equal(current().device.name, 'An-Laptop');
assert.throws(() => actions.saveProfile({ ...profile, age: 2 }));
assert.throws(() => actions.saveProfile({ ...profile, email: 'invalid' }));
actions.markNotificationsRead();
assert.equal(current().notifications.every(notification => notification.read), true);
assert.deepEqual(saved(), current(), 'all mutations persist their resulting state');

const reloaded = (await loadStore()).demoStore;
assert.equal(reloaded.getSnapshot().child.name, 'An Nhiên', 'reload restores stored changes');
let received = 0;
const unsubscribe = reloaded.subscribe(() => { received++; });
localStorage.setItem(DEMO_STORAGE_KEY, JSON.stringify({ ...saved(), device: { ...saved().device, dailyLimitMinutes: 200 } }));
storageEvent(DEMO_STORAGE_KEY);
assert.equal(reloaded.getSnapshot().device.dailyLimitMinutes, 200);
assert.equal(received, 1, 'storage event updates subscribed same-origin views');
actions.setLocked(true);
assert.equal(current().device.dailyLimitMinutes, 200, 'an action from a stale view reads the latest stored data');
assert.equal(current().device.locked, true);
storageEvent(DEMO_STORAGE_KEY);
assert.equal(reloaded.getSnapshot().device.locked, true);

localStorage.setItem(DEMO_STORAGE_KEY, '{broken-json');
assert.equal((await loadStore()).demoStore.getSnapshot().parent.name, 'Minh', 'corrupt storage falls back to defaults');
actions.setPaused(true);
assert.equal(current().device.dailyLimitMinutes, 120);
assert.equal(current().device.paused, true);
localStorage.setItem(DEMO_STORAGE_KEY, JSON.stringify({ version: 99 }));
assert.equal((await loadStore()).demoStore.getSnapshot().version, 2, 'unsupported stored versions fall back to v2');
actions.resetDemo();
assert.equal(saved().requests.length, 3);
assert.equal(saved().device.locked, false);
localStorage.clear();
storageEvent(null);
assert.equal(reloaded.getSnapshot().device.dailyLimitMinutes, 120);
unsubscribe();

// Preserve data created before policy settings and audit fields were introduced.
actions.resetDemo();
actions.saveProfile({ ...profile, childName: 'Dữ liệu đã lưu' });
const legacy = saved();
delete legacy.policy;
delete legacy.audit;
delete legacy.domainUsage;
localStorage.setItem(DEMO_STORAGE_KEY, JSON.stringify(legacy));
const upgraded = (await loadStore()).demoStore;
assert.equal(upgraded.getSnapshot().child.name, 'Dữ liệu đã lưu');
assert.equal(upgraded.getSnapshot().requests.length, legacy.requests.length);
assert.equal(upgraded.getSnapshot().policy.time.weeklySlots.length, 7);
assert.ok(upgraded.getSnapshot().policy.time.weeklySlots.every(day => day.length === 48));

actions.resetDemo();
const slots = current().policy.time.weeklySlots.map(day => [...day]);
slots[0][0] = true;
actions.setTimePolicy({ weekdayMinutes: 3, weekendMinutes: 5, weeklySlots: slots });
assert.equal(current().policy.time.weeklySlots[0][0], true);
assert.ok([3, 5].includes(current().device.dailyLimitMinutes));
slots[0][0] = false;
assert.equal(current().policy.time.weeklySlots[0][0], true, 'caller mutations must not alter saved schedule');
const revision = current().policy.revision;
const audits = current().audit.length;
actions.setTimePolicy(current().policy.time);
assert.equal(current().policy.revision, revision, 'saving an unchanged policy must not create a revision');
assert.equal(current().audit.length, audits);
assert.throws(() => actions.setTimePolicy({ ...current().policy.time, weeklySlots: [[true]] }));

actions.addWebsite('school.example.edu');
actions.setWebPolicy({ ...current().policy.web, schoolDomains: ['school.example.edu'] });
assert.ok(!current().webFilter.rules.some(rule => rule.hostname === 'school.example.edu'));
assert.throws(() => actions.addWebsite('login.school.example.edu'));
assert.throws(() => actions.addWebsite('tongdai111.vn'));
assert.throws(() => actions.addWebsite('help.tongdai111.vn'));
actions.setWebPolicy({ ...current().policy.web, schoolDomains: [] });
assert.ok(current().policy.web.schoolDomains.includes('school.example.edu'), 'saved school exemptions are permanent');
assert.throws(() => actions.setWebPolicy({ ...current().policy.web, blockedCategories: ['unknown'] }));
const prior = current().policy.revision;
actions.updateWebsite('web-tiktok', false);
assert.equal(current().policy.revision, prior + 1);
assert.ok(current().audit.some(entry => entry.summary === 'Danh sách chặn' && entry.before !== entry.after));
assert.ok(current().audit.every(entry => entry.actor && entry.before && entry.after));
const quota = current().device.dailyLimitMinutes;
actions.grantTime(15);
assert.equal(current().device.dailyLimitMinutes, quota + 15);
const grantedQuota = current().device.dailyLimitMinutes;
actions.setTimePolicy(current().policy.time);
assert.equal(current().device.dailyLimitMinutes, grantedQuota, 'saving unchanged base policy preserves granted time');
const changedSlots = current().policy.time.weeklySlots.map(day => [...day]);
changedSlots[2][4] = !changedSlots[2][4];
actions.setTimePolicy({ ...current().policy.time, weeklySlots: changedSlots });
assert.equal(current().device.dailyLimitMinutes, grantedQuota, 'schedule-only changes preserve granted time');
assert.throws(() => actions.grantTime(999));
actions.addWebsite('example.com');
const subdomainRequest = actions.submitRequest({ kind: 'website', website: 'study.example.com' });
actions.decideRequest(subdomainRequest, 'approved');
assert.ok(current().webFilter.rules.some(rule => rule.hostname === 'example.com'), 'subdomain approval preserves the parent-domain rule');
assert.ok(current().policy.web.approvedDomains.includes('study.example.com'), 'approval creates an exact-domain exception');
const staleWebDraft = structuredClone(current().policy.web);
const anotherRequest = actions.submitRequest({ kind: 'website', website: 'lesson.example.com' });
actions.decideRequest(anotherRequest, 'approved');
actions.setWebPolicy({ ...staleWebDraft, safeSearch: false });
assert.ok(current().policy.web.approvedDomains.includes('lesson.example.com'), 'a stale unrelated draft preserves a new approval');
actions.setWebPolicy(current().policy.web, ['lesson.example.com']);
assert.ok(!current().policy.web.approvedDomains.includes('lesson.example.com'), 'an explicit revoke removes only the intended approval');
const afterApproval = current().audit.length;
actions.decideRequest(subdomainRequest, 'approved');
assert.equal(current().audit.length, afterApproval, 'approval retry must not add duplicate audit');
actions.addWebsite('study.example.com');
assert.ok(!current().policy.web.approvedDomains.includes('study.example.com'), 'explicit reblock revokes the exact exception');
const breakRevision = current().policy.revision;
actions.startBreak();
assert.equal(current().policy.revision, breakRevision + 1);
assert.equal(current().audit[0].summary, 'Giờ nghỉ');
actions.endBreak();
assert.equal(current().audit[0].after, 'Không có giờ nghỉ');
const rulesBeforeDelete = structuredClone(current().webFilter);
actions.clearChildActivity();
assert.equal(current().activity.length, 0);
assert.equal(current().requests.length, 0);
assert.equal(current().notifications.length, 0);
assert.equal(current().domainUsage.length, 0);
assert.ok(Object.values(current().reports).every(points => points.length === 0));
assert.ok(current().apps.every(app => app.usedMinutes === 0));
assert.deepEqual(current().webFilter, rulesBeforeDelete, 'clearing activity preserves policy configuration');
actions.resetDemo();
console.log('PASS state: rules, requests, idempotent decisions, controls, profiles, persistence, cross-tab sync, stale updates, corrupt storage, legacy upgrade, 7×48 policy, permanent exemptions, audit, activity deletion and reset.');
