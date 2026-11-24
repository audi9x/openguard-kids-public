import { existsSync, mkdirSync, writeFileSync } from 'node:fs';
import { generateKeyPairSync, randomBytes } from 'node:crypto';
import { resolve } from 'node:path';

const target = resolve('.env.local');
if (existsSync(target)) {
  console.log('Local secrets already exist. The existing file was preserved.');
} else {
  const { privateKey, publicKey } = generateKeyPairSync('ed25519');
  const signingKey = privateKey.export({ type: 'pkcs8', format: 'der' }).toString('base64');
  const verificationKey = publicKey.export({ type: 'spki', format: 'der' }).subarray(-32).toString('base64');
  writeFileSync(target, [
    'OGK_ALLOWED_ORIGIN=http://127.0.0.1:5180',
    `OGK_SESSION_ENCRYPTION_KEY=${randomBytes(32).toString('base64')}`,
    `OGK_POLICY_PRIVATE_KEY=${signingKey}`,
    `OGK_POLICY_PUBLIC_KEY=${verificationKey}`,
    '',
  ].join('\n'), { mode: 0o600, flag: 'wx' });
  console.log('Created .env.local with fresh session and signing keys. Values are not printed.');
}
mkdirSync('.tmp', { recursive: true });
console.log('Run npm run local:start, then npm run local:functions.');
const postgresVersion = process.argv[2];
if (postgresVersion !== undefined) {
  if (!/^17\.\d+\.\d+\.\d+$/.test(postgresVersion)) throw new Error('Expected a Supabase PostgreSQL 17 image tag, for example 17.11.0.017.');
  mkdirSync('supabase/.temp', { recursive: true });
  writeFileSync('supabase/.temp/postgres-version', postgresVersion);
  console.log(`Pinned local PostgreSQL image to ${postgresVersion}. The existing data volume is preserved.`);
}
