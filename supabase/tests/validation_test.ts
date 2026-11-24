import assert from 'node:assert/strict';
import { decrypt, encrypt, signedPolicy, validateEvents, validatePolicy } from '../functions/ogk-api/handler.ts';

function policy() {
  return {
    time: { weekdayMinutes: 3, weekendMinutes: 5, weeklySlots: Array.from({ length: 7 }, () => Array(48).fill(true)) },
    web: { enabled: true, safeSearch: true, includeSubdomains: true, blockedCategories: ['social'], schoolDomains: ['school.example.edu'], approvedDomains: [], rules: [] },
    apps: [],
  };
}

Deno.test('policy retains all 336 slots and fixes warning/grace/expiry defaults', () => {
  const valid = validatePolicy(policy());
  assert.equal(valid.time.weeklySlots.flat().length, 336);
  assert.deepEqual(valid.warningsMinutes, [10, 5, 1]);
  assert.equal(valid.graceSeconds, 60);
  assert.equal(valid.offlineMaxDays, 7);
  assert.equal(valid.expiryMode, 'fail-open');
  assert.throws(() => validatePolicy({ ...policy(), time: { ...policy().time, weeklySlots: [[true]] } }));
  assert.throws(() => validatePolicy({ ...policy(), time: { ...policy().time, weekdayMinutes: 0 } }));
});

Deno.test('all six web categories are valid and safety exemptions override explicit blocks', () => {
  const valid = policy();
  valid.web.blockedCategories = ['education', 'entertainment', 'social', 'games', 'age-restricted', 'unclassified'];
  assert.equal(validatePolicy(valid).web.blockedCategories.length, 6);
  for (const hostname of ['tongdai111.vn', 'help.tongdai111.vn', 'school.example.edu', 'portal.school.example.edu']) {
    assert.throws(() => validatePolicy({ ...valid, web: { ...valid.web, rules: [{ hostname, enabled: true }] } }));
  }
  assert.throws(() => validatePolicy({ ...valid, web: { ...valid.web, blockedCategories: ['invalid'] } }));
});

Deno.test('a blocked executable needs both its basename and SHA-256 identity', () => {
  const app = { id: 'notepad', name: 'Notepad', processName: 'notepad.exe', sha256: 'a'.repeat(64), allowed: false, limitMinutes: 30, scheduleEnabled: false, schedule: { start: '08:00', end: '20:00' } };
  assert.equal(validatePolicy({ ...policy(), apps: [app] }).apps[0].sha256, app.sha256);
  assert.throws(() => validatePolicy({ ...policy(), apps: [{ ...app, sha256: undefined }] }));
  assert.throws(() => validatePolicy({ ...policy(), apps: [{ ...app, processName: 'C:\\Windows\\notepad.exe' }] }));
  assert.throws(() => validatePolicy({ ...policy(), apps: [{ ...app, processName: '../notepad.exe' }] }));
});

Deno.test('events accept only the seven allowed fields and minimize domain subjects', () => {
  const event = { ts: new Date().toISOString(), device_id: crypto.randomUUID(), child_id: crypto.randomUUID(), type: 'domain_query', subject: 'example.com', duration_sec: 0, policy_id: null };
  assert.equal(validateEvents([event])[0].subject, 'example.com');
  assert.throws(() => validateEvents([{ ...event, url: 'https://example.com/private' }]));
  assert.throws(() => validateEvents([{ ...event, subject: 'www.example.com' }]));
  assert.throws(() => validateEvents([{ ...event, subject: 'https://example.com/private' }]));
  assert.throws(() => validateEvents([{ ...event, type: 'screenshot' }]));
  assert.throws(() => validateEvents([{ ...event, type: 'app_start', subject: 'C:\\Users\\child\\private.exe' }]));
  assert.throws(() => validateEvents([{ ...event, duration_sec: -1 }]));
  assert.throws(() => validateEvents(Array.from({ length: 201 }, () => event)));
});

Deno.test('AES-GCM round-trip authenticates ciphertext and changes nonce per encryption', async () => {
  Deno.env.set('OGK_SESSION_ENCRYPTION_KEY', btoa(String.fromCharCode(...crypto.getRandomValues(new Uint8Array(32)))));
  const first = await encrypt({ refresh_token: 'test-only-value' });
  const second = await encrypt({ refresh_token: 'test-only-value' });
  assert.notEqual(first, second);
  assert.deepEqual(await decrypt(first), { refresh_token: 'test-only-value' });
  const parts = first.split('.');
  const bytes = Uint8Array.from(atob(parts[2]), char => char.charCodeAt(0));
  bytes[0] ^= 1;
  parts[2] = btoa(String.fromCharCode(...bytes));
  await assert.rejects(() => decrypt(parts.join('.')));
});

Deno.test('signed policies bind exact bytes, child, version, expiry and verified parent actor', async () => {
  const key = await crypto.subtle.generateKey('Ed25519', true, ['sign', 'verify']) as CryptoKeyPair;
  const privateBytes = new Uint8Array(await crypto.subtle.exportKey('pkcs8', key.privateKey));
  const publicBytes = new Uint8Array(await crypto.subtle.exportKey('raw', key.publicKey));
  Deno.env.set('OGK_POLICY_PRIVATE_KEY', btoa(String.fromCharCode(...privateBytes)));
  Deno.env.set('OGK_POLICY_PUBLIC_KEY', btoa(String.fromCharCode(...publicBytes)));
  const child = crypto.randomUUID();
  const envelope = await signedPolicy(child, 2, validatePolicy(policy()), 'Phụ huynh kiểm thử');
  const signature = Uint8Array.from(atob(envelope.signature), char => char.charCodeAt(0));
  const encoder = new TextEncoder();
  assert.ok(await crypto.subtle.verify('Ed25519', key.publicKey, signature, encoder.encode(envelope.payload)));
  assert.ok(!await crypto.subtle.verify('Ed25519', key.publicKey, signature, encoder.encode(envelope.payload + ' ')));
  const payload = JSON.parse(envelope.payload);
  assert.equal(payload.child_id, child);
  assert.equal(payload.version, 2);
  assert.equal(payload.actor_name, 'Phụ huynh kiểm thử');
  assert.equal(Date.parse(payload.expires_at) - Date.parse(payload.issued_at), 7 * 86400_000);
});

Deno.test('activity ingestion accepts domain counts and rejects new website duration events', () => {
  const event = { ts: new Date().toISOString(), device_id: crypto.randomUUID(), child_id: crypto.randomUUID(), type: 'domain_query', subject: 'youtube.com', duration_sec: 0, policy_id: null };
  assert.equal(validateEvents([event])[0].type, 'domain_query');
  assert.throws(() => validateEvents([{ ...event, type: 'website_usage', duration_sec: 15 }]));
  assert.equal(validateEvents([{ ...event, type: 'app_stop', subject: 'chrome.exe' }])[0].type, 'app_stop');
  for (const subject of ['https://youtube.com/watch?v=private', 'www.youtube.com']) assert.throws(() => validateEvents([{ ...event, subject }]));
  assert.throws(() => validateEvents([{ ...event, tab_title: 'private' }]));
  assert.throws(() => validateEvents([{ ...event, duration_sec: 0.5 }]));
});
