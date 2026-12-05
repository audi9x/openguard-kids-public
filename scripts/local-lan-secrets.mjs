import { generateKeyPairSync, randomBytes } from 'node:crypto';
import { existsSync, readFileSync, writeFileSync, copyFileSync } from 'node:fs';
import { resolve } from 'node:path';

const [directory, origin] = process.argv.slice(2);
const envFile = resolve(directory, '.env.local');
const functionsEnv = resolve(directory, 'supabase/functions/.env');
if (!existsSync(envFile)) {
  const { privateKey, publicKey } = generateKeyPairSync('ed25519');
  writeFileSync(envFile, [
    `OGK_ALLOWED_ORIGIN=${origin}`,
    `OGK_SESSION_ENCRYPTION_KEY=${randomBytes(32).toString('base64')}`,
    `OGK_POLICY_PRIVATE_KEY=${privateKey.export({ type: 'pkcs8', format: 'der' }).toString('base64')}`,
    `OGK_POLICY_PUBLIC_KEY=${publicKey.export({ type: 'spki', format: 'der' }).subarray(-32).toString('base64')}`,
    '',
  ].join('\n'), { flag: 'wx', mode: 0o600 });
}
const config = readFileSync(envFile, 'utf8');
if (!config.split(/\r?\n/).includes(`OGK_ALLOWED_ORIGIN=${origin}`)) {
  throw new Error('The existing Local LAN profile is configured for another HTTPS origin.');
}
copyFileSync(envFile, functionsEnv);
