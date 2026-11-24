// One-off bounded verification of the fixed curated list; no URL discovery/crawler.
import assert from 'node:assert/strict';
import dns from 'node:dns/promises';
import { readFile, writeFile } from 'node:fs/promises';
const catalog = JSON.parse(await readFile('supabase/functions/_shared/website-classification.json', 'utf8'));
const resolver = new dns.Resolver();
resolver.setServers(['1.1.1.1']);
const categories = ['education', 'entertainment', 'social', 'games', 'age-restricted', 'unclassified'];
assert.equal(new Set(catalog.entries.map(row => row.hostname)).size, catalog.entries.length);
assert.ok(catalog.entries.length >= 200);
assert.deepEqual(catalog.categories, categories);
const results = [];
const queue = [...catalog.entries];
await Promise.all(Array.from({ length: 12 }, async () => {
  while (queue.length) {
    const row = queue.shift();
    assert.ok(categories.includes(row.category) && !row.synthetic);
    assert.match(row.hostname, /^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,}$/);
    assert.ok(!/(^|\.)(example\.(com|org|net)|test|invalid|localhost)$/.test(row.hostname));
    const observation = { hostname: row.hostname, category: row.category, source: row.source, dns_resolved: false, https_status: null };
    try {
      let records = await resolver.resolve4(row.hostname).catch(() => []);
      observation.verification_hostname = row.hostname;
      // Some institutional apex domains publish mail/SOA but serve their real
      // website only at www. The first-party source must remain within that domain.
      if (!records.length) {
        const sourceHost = new URL(row.source).hostname;
        assert.ok(sourceHost === row.hostname || sourceHost.endsWith('.' + row.hostname));
        records = await resolver.resolve4(sourceHost);
        observation.verification_hostname = sourceHost;
      }
      observation.dns_resolved = records.some(address => !/^(127\.|0\.|10\.|192\.168\.|169\.254\.)/.test(address));
      // Metadata-only HEAD to first-party source, no account/cookie/browser activity.
      try {
        const response = await fetch(row.source, { method: 'HEAD', redirect: 'follow', signal: AbortSignal.timeout(10000) });
        observation.https_status = response.status;
      } catch { observation.https_unavailable = true; }
    } catch { observation.dns_error = true; }
    results.push(observation);
  }
}));
results.sort((a, b) => a.hostname.localeCompare(b.hostname));
const valid = results.filter(row => row.dns_resolved);
const report = { checked_at: new Date().toISOString(), resolver: '1.1.1.1', scope: 'Static manually curated public hostname syntax, uniqueness, DNS existence and bounded first-party HEAD reachability. DNS/HEAD does not certify every page as age-safe or validate content classification automatically.',
  total: results.length, dns_verified: valid.length, synthetic: 0, by_category: Object.fromEntries(categories.map(category => [category, valid.filter(row => row.category === category).length])),
  passed: valid.length >= 200 && categories.every(category => valid.some(row => row.category === category)), results };
await writeFile('docs/testing/website-catalog-results.json', JSON.stringify(report, null, 2));
console.log(JSON.stringify({ total: report.total, dns_verified: report.dns_verified, by_category: report.by_category, invalid: results.filter(row => !row.dns_resolved).map(row => row.hostname), passed: report.passed }));
process.exitCode = report.passed ? 0 : 1;
