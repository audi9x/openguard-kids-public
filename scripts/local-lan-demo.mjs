import assert from 'node:assert/strict';
import { randomBytes, randomUUID, X509Certificate } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';

export const state = resolve('.tmp/lan');
export const parentOrigin = 'https://127.0.0.1:8443';
export const demoNames = { parent_name: 'Phụ huynh An', child_name: 'An', device_name: 'Máy tính của An' };

export async function localJson(file) {
  return JSON.parse(await readFile(resolve(state, file), 'utf8'));
}

export async function callLocal(path, { method = 'GET', body, session } = {}) {
  const response = await fetch(parentOrigin + '/api' + path, {
    method,
    signal: AbortSignal.timeout(20000),
    headers: {
      'content-type': 'application/json', origin: parentOrigin,
      ...(session ? { cookie: session.cookie, 'x-csrf-token': session.csrf_token } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const value = await response.json();
  assert.ok(response.ok, method + ' ' + path.split('?')[0] + ' HTTP ' + response.status + ' ' + (value.error?.code ?? ''));
  return { value, response };
}

export async function loginLocal(credentials) {
  const { value, response } = await callLocal('/auth/login', { method: 'POST', body: credentials });
  const cookie = response.headers.get('set-cookie');
  assert.match(cookie, /^ogk_session=[^;]+;/);
  assert.match(cookie, /;\s*HttpOnly/i);
  assert.match(cookie, /;\s*Secure/i);
  assert.match(cookie, /;\s*SameSite=Lax/i);
  return { ...value, cookie: cookie.split(';')[0] };
}

async function demoProfile() {
  const account = 'demo.local.json';
  let credentials;
  try { credentials = await localJson(account); } catch (error) {
    if (error.code !== 'ENOENT') throw error;
    credentials = { email: 'parent@example.test', password: randomBytes(24).toString('base64url') };
    await writeFile(resolve(state, account), JSON.stringify(credentials, null, 2) + '\n', { flag: 'wx', mode: 0o600 });
    await callLocal('/auth/register', { method: 'POST', body: { ...credentials, name: demoNames.parent_name } });
  }
  const session = await loginLocal(credentials);
  let { children, policies, devices } = (await callLocal('/family', { session })).value;
  const active = children.filter(record => !record.deleted_at);
  assert.ok(active.length <= 1, 'The Local demo account must have at most one active child.');
  let child = active[0];
  if (!child) {
    child = (await callLocal('/children', { method: 'POST', session,
      body: { id: randomUUID(), name: demoNames.child_name, age: 10 } })).value;
    ({ policies } = (await callLocal('/family', { session })).value);
    const policy = policies.find(record => record.child_id === child.id);
    const document = policy.document;
    document.web.blockedCategories = ['social', 'games'];
    document.web.schoolDomains = ['khanacademy.org'];
    document.web.rules = [
      { hostname: 'example.org', enabled: true },
      { hostname: 'poki.com', enabled: true },
    ];
    await callLocal('/policy', { method: 'POST', session, body: { child_id: child.id, expected_version: policy.version, document } });
  }
  return { child, session, devices };
}

async function prepare() {
  const { child, session, devices } = await demoProfile();
  const binding = await localJson('gateway.json');
  const cli = await localJson('supabase-status.json');
  assert.equal(new URL(cli.API_URL).origin, binding.upstream);
  const ca = new X509Certificate(await readFile(resolve(state, 'tls/ca.pem')));
  const cert = new X509Certificate(await readFile(resolve(state, 'tls/server.pem')));
  assert.ok(cert.checkIP(binding.hostIp) && cert.verify(ca.publicKey));
  const env = await readFile(resolve(state, '.env.local'), 'utf8');
  const policyKey = env.match(/^OGK_POLICY_PUBLIC_KEY=(.+)$/m)?.[1].trim();
  assert.equal(Buffer.from(policyKey || '', 'base64').length, 32);
  await writeFile(resolve(state, 'agent.local.json'), JSON.stringify({
    supabase_url: 'https://' + binding.hostIp + ':' + binding.port,
    anon_key: cli.ANON_KEY || cli.PUBLISHABLE_KEY,
    certificate_sha256: cert.fingerprint256.replaceAll(':', '').toLowerCase(),
    policy_public_key: policyKey,
    device_name: demoNames.device_name,
  }, null, 2), { mode: 0o600 });
  if (process.argv.includes('--pair')) {
    assert.ok(!devices.some(device => device.child_id === child.id && !device.revoked_at), 'A Local device is already paired.');
    const { value } = await callLocal('/enrollment', { method: 'POST', session,
      body: { child_id: child.id, device_name: demoNames.device_name } });
    await writeFile(resolve(state, 'pairing-code.txt'), value.code + '\n', { mode: 0o600 });
    console.log('One-time Local LAN enrollment is ready in the protected runtime folder.');
  }
  console.log('Local demo profile ready. Credentials are stored in .tmp/lan/demo.local.json.');
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) await prepare();
