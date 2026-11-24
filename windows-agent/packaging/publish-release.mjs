// Publish only the exact installer that passed the explicit Windows lab.
// Run from the React project root; credentials are read from an ignored file.
import assert from 'node:assert/strict';
import { createHash } from 'node:crypto';
import { readFile, writeFile } from 'node:fs/promises';
const jsonFile = async path => JSON.parse((await readFile(path, 'utf8')).replace(/^\uFEFF/, ''));

assert.equal(process.argv[2], '--authorize-tested-release');
const credentialsFile = process.argv[3];
assert.ok(credentialsFile, 'Supply an ignored operator credential file');
const c = await jsonFile(credentialsFile);
assert.equal(c.API_URL, 'https://ihwddyjjivdeaztlhpvx.supabase.co');
assert.ok(c.SERVICE_ROLE_KEY);
const folder = 'windows-agent/dist/0.1.0/';
const manifest = await jsonFile(folder + 'release-manifest.json');
const installer = await readFile(folder + 'OpenGuardKids-Setup.exe');
const sha = createHash('sha256').update(installer).digest('hex');
assert.equal(sha, manifest.sha256);
assert.equal(installer.length, manifest.bytes);
assert.equal(manifest.version, '0.1.0');
for (const secret of [c.SERVICE_ROLE_KEY, c.test_password, c.cookie, c.csrf].filter(Boolean)) {
  assert.ok(!installer.includes(Buffer.from(secret)), 'Known private value found in installer');
}
const installation = await jsonFile('docs/testing/agent-installer-install-results.json');
const removal = await jsonFile('docs/testing/agent-installer-uninstall-results.json');
assert.equal(installation.passed, true);
assert.equal(removal.passed, true);
assert.ok(Date.parse(removal.checked_at) > Date.parse(manifest.built_at));
assert.ok(installation.results.some(row => row.sha256 === sha && row.passed));
for (const path of ['agent-host-application-results.json', 'agent-host-restart-results.json', 'agent-host-stop-tray-results.json', 'agent-installed-child-peer-results.json']) {
  const evidence = await jsonFile('docs/testing/' + path);
  assert.ok(evidence.checks?.length && evidence.checks.every(row => row.passed), path);
}
const command = await jsonFile('docs/testing/agent-remote-command-results.json');
assert.equal(command.passed, true);
manifest.installer_install_uninstall = 'verified-windows-host-lab';
manifest.validation_scope = 'Installed standard-user secondary-logon lab: enrollment, visible Tray, Service restart and stop-on-Tray-close, application hash enforcement, grant execution and uninstall. Not full Windows acceptance.';
manifest.not_verified = ['Child browser rendering in a separate signed-in Windows session (secondary-logon Chromium startup failed)', 'Windows workstation lock/unlock and staged quota/idle warnings on a real child session', 'OS reboot/crash recovery, one-hour accuracy, full offline and purge lifecycle', 'SmartScreen reputation and code signing (unsigned)', 'Browser SafeSearch/DoH bypass prevention'];
manifest.host_dns_rollback = 'Original unique resolver endpoints restored. Raw IPv6 duplicate-list equality failed; see lab report.';
await writeFile(folder + 'release-manifest.json', JSON.stringify(manifest, null, 2));
const bucket = 'agent-releases';
const prefix = manifest.version + '/' + sha.slice(0, 12) + '/';
async function storage(path, options = {}) {
  const response = await fetch(c.API_URL + '/storage/v1' + path, {
    ...options, headers: { apikey: c.SERVICE_ROLE_KEY, Authorization: 'Bearer ' + c.SERVICE_ROLE_KEY, ...options.headers }, signal: AbortSignal.timeout(90000),
  });
  return response;
}
let bucketResponse = await storage('/bucket/' + bucket);
if (bucketResponse.status === 404 || bucketResponse.status === 400) {
  // A missing bucket is the only creation case. Never change another bucket.
  const lookup = await bucketResponse.json();
  assert.ok(/not found/i.test(lookup.message || lookup.error || ''), 'Bucket lookup failed for another reason');
  bucketResponse = await storage('/bucket', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ id: bucket, name: bucket, public: true, file_size_limit: 20971520, allowed_mime_types: ['application/octet-stream', 'application/json', 'text/plain'] }) });
  assert.ok(bucketResponse.ok, 'Creating dedicated release bucket failed HTTP ' + bucketResponse.status);
  bucketResponse = await storage('/bucket/' + bucket);
}
assert.ok(bucketResponse.ok, 'Release bucket unavailable HTTP ' + bucketResponse.status);
assert.equal((await bucketResponse.json()).public, true, 'Preserve an existing private bucket');
const objects = [
  ['OpenGuardKids-Setup.exe', installer, 'application/octet-stream'],
  ['release-manifest.json', await readFile(folder + 'release-manifest.json'), 'application/json'],
  ['SHA256SUMS.txt', await readFile(folder + 'SHA256SUMS.txt'), 'text/plain'],
];
for (const [name, content, type] of objects) {
  const publicURL = c.API_URL + '/storage/v1/object/public/' + bucket + '/' + prefix + name;
  const existing = await fetch(publicURL, { signal: AbortSignal.timeout(30000) });
  if (existing.ok) {
    assert.deepEqual(Buffer.from(await existing.arrayBuffer()), content, 'Immutable release path already contains different bytes: ' + name);
    continue;
  }
  assert.ok([400, 404].includes(existing.status), 'Public object check failed HTTP ' + existing.status);
  const response = await storage('/object/' + bucket + '/' + prefix + name, { method: 'POST', headers: { 'Content-Type': type, 'Cache-Control': 'max-age=31536000', 'x-upsert': 'false' }, body: content });
  assert.ok(response.ok, 'Uploading ' + name + ' failed HTTP ' + response.status);
}
const url = c.API_URL + '/storage/v1/object/public/' + bucket + '/' + prefix + 'OpenGuardKids-Setup.exe?download=OpenGuardKids-Setup.exe';
const download = await fetch(url, { signal: AbortSignal.timeout(90000) });
assert.equal(download.status, 200);
const downloaded = Buffer.from(await download.arrayBuffer());
assert.equal(createHash('sha256').update(downloaded).digest('hex'), sha);
assert.equal(downloaded.length, manifest.bytes);
const release = { version: manifest.version, status: 'lab-tested', windows: 'Windows 10/11 x64', code_signing: 'unsigned', url, sha256: sha, bytes: manifest.bytes,
  validation_note: 'Bản thử nghiệm đã cài/gỡ và kiểm tra Service, Cloud, cộng giờ, chặn ứng dụng trên máy lab. Chưa nghiệm thu đầy đủ khóa Windows, offline và giao diện trong phiên đăng nhập riêng của trẻ.' };
await writeFile('public/agent-release.json', JSON.stringify(release, null, 2));
await writeFile('docs/testing/agent-release-results.json', JSON.stringify({ checked_at: new Date().toISOString(), passed: true, ...release, public_download_status: download.status, downloaded_sha256: sha, known_private_values_absent: true, manifest_public_url: c.API_URL + '/storage/v1/object/public/' + bucket + '/' + prefix + 'release-manifest.json' }, null, 2));
console.log('PASS: exact lab-tested installer uploaded; anonymous HTTPS download checksum verified.');
