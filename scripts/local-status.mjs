import { spawnSync } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';

// Capture CLI credentials privately. Only public endpoint locations are printed.
const result = spawnSync(process.execPath, [
  resolve('node_modules/supabase/dist/supabase.js'), 'status', '-o', 'json',
], { encoding: 'utf8', windowsHide: true });
if (result.status !== 0) {
  console.error('Supabase local is not ready. Run npm run local:start and inspect its diagnostics.');
  process.exit(result.status || 1);
}
let status;
try { status = JSON.parse(result.stdout); }
catch {
  console.error('Supabase CLI returned an unreadable status response.');
  process.exit(1);
}
mkdirSync('.tmp', { recursive: true });
writeFileSync('.tmp/supabase-status.json', JSON.stringify(status), { mode: 0o600 });
for (const field of ['API_URL', 'STUDIO_URL', 'REST_URL', 'GRAPHQL_URL', 'INBUCKET_URL', 'MAILPIT_URL']) {
  if (typeof status[field] === 'string') console.log(`${field} ${status[field]}`);
}
console.log('Private CLI credentials were saved only in ignored .tmp/supabase-status.json for local integration tests.');
