import assert from 'node:assert/strict';
import { writeFile } from 'node:fs/promises';
import { requestSources } from '../supabase/functions/ogk-api/request-source.ts';

const local = 'http://supabase_kong_openguard-ui-v2:8000';
const cloud = 'https://exampleproject.supabase.co';
const results = [];
function check(name, action) { action(); results.push({ name, passed: true }); console.log('PASS ' + name); }
function request(headers) { return new Request('https://example.test/auth/login', { headers }); }

check('Local Kong ignores caller Cloudflare IP and retains the last appended peer', () => {
  for (const forged of ['198.51.100.1', '203.0.113.6', '2001:db8::1']) {
    assert.equal(requestSources(request({ 'cf-connecting-ip': forged, 'x-forwarded-for': `${forged}, 192.0.2.12` }), local).peer, '192.0.2.12');
  }
});
check('Managed Cloud selects platform CF peer instead of changing forwarding hops', () => {
  for (const hop of ['192.0.2.1', '192.0.2.2', '192.0.2.3']) {
    assert.equal(requestSources(request({ 'cf-connecting-ip': '198.51.100.9', 'x-forwarded-for': `203.0.113.9, ${hop}` }), cloud).peer, '198.51.100.9');
  }
});
check('Caller Host cannot opt Local into trusting a forged CF header', () => {
  assert.equal(requestSources(request({ host: 'exampleproject.supabase.co', 'cf-connecting-ip': '198.51.100.8', 'x-forwarded-for': '192.0.2.8' }), local).peer, '192.0.2.8');
});
check('A forged Vercel label never replaces or rotates the trusted peer', () => {
  for (const client of ['203.0.113.1', '203.0.113.2', '203.0.113.3']) {
    const source = requestSources(request({ 'cf-connecting-ip': '198.51.100.9', 'x-vercel-forwarded-for': client }), cloud);
    assert.equal(source.peer, '198.51.100.9');
    assert.equal(source.client, client);
  }
});
check('Stable Vercel label supplies an extra budget across varied proxy peers', () => {
  for (const peer of ['198.51.100.1', '198.51.100.2', '198.51.100.3']) {
    assert.equal(requestSources(request({ 'cf-connecting-ip': peer, 'x-vercel-forwarded-for': '203.0.113.4' }), cloud).client, '203.0.113.4');
  }
});
check('Missing or invalid Cloud peer cannot fall back to a caller-selected forwarding value', () => {
  for (const peer of ['', 'invalid', '198.51.100.1, 203.0.113.1']) {
    assert.equal(requestSources(request({ 'cf-connecting-ip': peer, 'x-forwarded-for': '203.0.113.4' }), cloud).peer, '127.0.0.1');
  }
});
check('Supplemental labels reject lists, ports and non-IP values', () => {
  for (const client of ['203.0.113.1, 203.0.113.2', '203.0.113.1:123', 'client.example', '1..2']) {
    assert.equal(requestSources(request({ 'x-vercel-forwarded-for': client }), cloud).client, undefined);
  }
});
check('IPv6 values are valid single addresses and normalized to lower case', () => {
  const source = requestSources(request({ 'cf-connecting-ip': ' 2001:DB8::1 ', 'x-vercel-forwarded-for': '2001:DB8::2' }), cloud);
  assert.equal(source.peer, '2001:db8::1');
  assert.equal(source.client, '2001:db8::2');
});

await writeFile('docs/testing/request-source-results.json', JSON.stringify({ checked_at: new Date().toISOString(), scope: 'Pure ingress-selection tests using reserved synthetic addresses only. Does not prove hosted proxy overwrite behavior; actual Cloud spoofing/threshold evidence is required separately.', passed: results.length, failed: 0, results }, null, 2));
