// Inspect only Git candidates; report file paths and rule names, never values.
import { execFileSync } from 'node:child_process';
import { readFile, writeFile } from 'node:fs/promises';
const paths = [...new Set([
  ...execFileSync('git', ['ls-files', '--others', '--exclude-standard', '-z']).toString('utf8').split('\0'),
  ...execFileSync('git', ['ls-files', '-z']).toString('utf8').split('\0'),
])].filter(Boolean);
const privateValues = [];
try {
  const local = await readFile('.env.local', 'utf8');
  for (const line of local.split(/\r?\n/)) {
    const match = line.match(/^([A-Z0-9_]+)\s*=\s*(.+)$/);
    if (match && /SERVICE_ROLE|SECRET|PRIVATE_KEY|ENCRYPTION_KEY|AES_KEY/.test(match[1])) {
      const value = match[2].replace(/^['"]|['"]$/g, '');
      if (value.length > 20 && !/placeholder|replace|example/i.test(value)) privateValues.push(value);
    }
  }
} catch (error) { if (error.code !== 'ENOENT') throw error; }
const findings = [];
for (const path of paths) {
  if (/\.(png|jpg|ico|woff2|docx|zip)$/i.test(path)) continue;
  const buffer = await readFile(path);
  if (buffer.includes(0)) continue;
  const text = buffer.toString('utf8');
  const rules = new Set();
  if (privateValues.some(value => text.includes(value))) rules.add('known-private-env-value');
  if (/-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----/.test(text)) rules.add('private-key-pem');
  if (/sb_secret_[A-Za-z0-9_-]{20,}/.test(text)) rules.add('supabase-secret-key');
  for (const token of text.matchAll(/eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}/g)) {
    try {
      const claims = JSON.parse(Buffer.from(token[0].split('.')[1], 'base64url'));
      if (claims.role !== 'anon') rules.add('non-public-jwt');
    } catch { rules.add('unrecognized-jwt'); }
  }
  if (rules.size) findings.push({ path, rules: [...rules] });
}
const result = { checked_at: new Date().toISOString(), candidate_files: paths.length, scope: 'Known private .env values, private PEM and non-anon JWT/secret-key patterns in Git candidates; not a comprehensive security audit', findings, passed: findings.length === 0 };
await writeFile('docs/testing/source-secret-check.json', JSON.stringify(result, null, 2));
console.log(JSON.stringify({ candidate_files: paths.length, findings, passed: result.passed }));
process.exitCode = result.passed ? 0 : 1;
