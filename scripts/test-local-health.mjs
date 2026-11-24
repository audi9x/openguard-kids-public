import assert from 'node:assert/strict';
import { readFile, writeFile } from 'node:fs/promises';
const status = JSON.parse(await readFile('.tmp/supabase-status.json', 'utf8'));
const frontend = process.env.UI_BASE_URL || 'http://127.0.0.1:5180';
const key = status.ANON_KEY || status.PUBLISHABLE_KEY;
const checks = [
  ['Supabase Auth health', status.API_URL + '/auth/v1/health', 200, { apikey: key }],
  ['Supabase Data API', status.API_URL + '/rest/v1/', 200, { apikey: key }],
  ['Supabase Studio', status.STUDIO_URL, 200, {}],
  ['React frontend', frontend + '/login', 200, {}],
  ['React to real Edge API', frontend + '/api/auth/session', 401, {}],
];
const results = [];
for (const [name, url, expected, headers] of checks) {
  const response = await fetch(url, { headers, signal: AbortSignal.timeout(15000) });
  await response.arrayBuffer();
  assert.equal(response.status, expected, name);
  results.push({ name, status: response.status, expected, passed: true });
  console.log('PASS ' + name + ' HTTP ' + response.status);
}
await writeFile('docs/testing/supabase-health-results.json', JSON.stringify({ checked_at: new Date().toISOString(), results }, null, 2));
