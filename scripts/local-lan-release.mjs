import assert from 'node:assert/strict';
import { createHash, randomUUID, X509Certificate } from 'node:crypto';
import { createReadStream, constants } from 'node:fs';
import { copyFile, mkdir, readFile, rename, rm, stat, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import { localJson, state } from './local-lan-demo.mjs';

const installer = 'OpenGuardKids-Setup.exe';
const manifestFile = 'installer-release.json';

export function releasePath({ version, sha256 }) {
  return '/downloads/' + version + '/' + sha256 + '/' + installer;
}

function validRelease({ version, sha256, bytes } = {}) {
  return /^\d+\.\d+\.\d+$/.test(version) && /^[a-f0-9]{64}$/.test(sha256)
    && Number.isSafeInteger(bytes) && bytes > 0;
}

export async function readInstallerRelease(directory) {
  const metadata = JSON.parse(await readFile(resolve(directory, manifestFile), 'utf8').catch(error => {
    if (error.code === 'ENOENT') return '{}';
    throw error;
  }));
  if (!validRelease(metadata)) return null;
  const pathname = releasePath(metadata);
  const file = resolve(directory, '.' + pathname);
  const entry = await stat(file).catch(error => {
    if (error.code === 'ENOENT') return null;
    throw error;
  });
  if (!entry?.isFile() || entry.size !== metadata.bytes) return null;
  return { file, pathname, version: metadata.version, sha256: metadata.sha256, bytes: metadata.bytes };
}

async function fileHash(path) {
  const hash = createHash('sha256');
  for await (const chunk of createReadStream(path)) hash.update(chunk);
  return hash.digest('hex');
}

async function prepare() {
  const binding = await localJson('gateway.json');
  const cli = await localJson('supabase-status.json');
  assert.equal(new URL(cli.API_URL).origin, binding.upstream);
  const ca = await readFile(resolve(state, 'tls/ca.pem'));
  const certificate = new X509Certificate(await readFile(resolve(state, 'tls/server.pem')));
  const issuer = new X509Certificate(ca);
  assert.ok(issuer.ca && certificate.checkIP(binding.hostIp) && certificate.verify(issuer.publicKey));
  const environment = await readFile(resolve(state, '.env.local'), 'utf8');
  const policyKey = environment.match(/^OGK_POLICY_PUBLIC_KEY=(.+)$/m)?.[1].trim() || '';
  assert.equal(Buffer.from(policyKey, 'base64').length, 32);
  const { version } = JSON.parse(await readFile(new URL('../windows-agent/release/public-config.json', import.meta.url), 'utf8'));
  const output = resolve(state, 'installer-input');
  await mkdir(output, { recursive: true });
  await writeFile(resolve(output, 'lan-ca.pem'), ca, { mode: 0o600 });
  await writeFile(resolve(output, 'public-config.json'), JSON.stringify({
    version,
    supabase_url: 'https://' + binding.hostIp + ':' + binding.port,
    anon_key: cli.ANON_KEY || cli.PUBLISHABLE_KEY,
    certificate_sha256: certificate.fingerprint256.replaceAll(':', '').toLowerCase(),
    policy_public_key: policyKey,
    ca_file: 'lan-ca.pem',
  }, null, 2), { mode: 0o600 });
  console.log('Local installer public inputs prepared.');
}

async function publish(directory) {
  const receipt = JSON.parse(await readFile(resolve(directory, 'release-manifest.json'), 'utf8'));
  assert.ok(validRelease(receipt) && receipt.filename === installer && receipt.code_signing === 'unsigned');
  assert.equal(receipt.public_config_sha256, await fileHash(resolve(state, 'installer-input/public-config.json')));
  assert.equal(receipt.public_ca_sha256, await fileHash(resolve(state, 'installer-input/lan-ca.pem')));
  const { version, sha256, bytes } = receipt;
  const source = resolve(directory, installer);
  assert.equal((await stat(source)).size, bytes);
  assert.equal(await fileHash(source), sha256);
  const path = releasePath(receipt);
  const target = resolve(state, '.' + path);
  await mkdir(resolve(target, '..'), { recursive: true });
  await copyFile(source, target, constants.COPYFILE_EXCL).catch(error => {
    if (error.code !== 'EEXIST') throw error;
  });
  assert.equal(await fileHash(target), sha256);
  const temporary = resolve(state, manifestFile + '.' + randomUUID() + '.pending');
  try {
    await writeFile(temporary, JSON.stringify({ version, sha256, bytes }) + '\n', { flag: 'wx', mode: 0o600 });
    await rename(temporary, resolve(state, manifestFile));
  } finally {
    await rm(temporary, { force: true });
  }
  console.log(JSON.stringify({ version, sha256, bytes, path }));
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const [command, directory] = process.argv.slice(2);
  if (command === 'prepare' && !directory) await prepare();
  else if (command === 'publish' && directory) await publish(directory);
  else throw new Error('Usage: local-lan-release.mjs prepare | publish <candidate-directory>');
}
