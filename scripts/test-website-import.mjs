import assert from 'node:assert/strict';
import { readFile, mkdir, writeFile } from 'node:fs/promises';
import { resolve } from 'node:path';
import { pathToFileURL } from 'node:url';
import ts from 'typescript';

const output = resolve('.tmp/website-import-tests');
await mkdir(output, { recursive: true });
const catalog = JSON.parse(await readFile('supabase/functions/_shared/website-classification.json', 'utf8'));
await writeFile(`${output}/website-catalog.mjs`, `export const BASE_CLASSIFICATION = ${JSON.stringify(catalog.entries.map(({ hostname, category }) => ({ hostname, category })))};\n`);
for (const name of ['seed', 'websiteImport', 'store']) {
  const source = await readFile(`src/state/${name}.ts`, 'utf8');
  const compiled = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext, verbatimModuleSyntax: true } }).outputText
    .replace("from './seed'", "from './seed.mjs'").replace("from './websiteImport'", "from './websiteImport.mjs'").replace("from '../lib/website-catalog'", "from './website-catalog.mjs'");
  await writeFile(`${output}/${name}.mjs`, compiled);
}
const { checkWebsiteImportFile, normalizeImportHostname, previewWebsiteImport, validateWebsiteImportBatch } = await import(pathToFileURL(`${output}/websiteImport.mjs`).href);
const policy = { safeSearch: true, includeSubdomains: true, blockedCategories: [], schoolDomains: ['school.edu.vn'], approvedDomains: ['safe.example.com'] };
const results = [];
function run(name, check) { check(); results.push({ name, passed: true }); console.log(`PASS ${name}`); }
run('File extension, empty, size boundaries and UTF-8', () => {
  assert.equal(checkWebsiteImportFile({ name: 'domains.CSV', size: 262144 }), 'csv');
  assert.equal(checkWebsiteImportFile({ name: 'domains.txt', size: 2 }), 'txt');
  for (const file of [{ name: 'file.exe', size: 10 }, { name: 'file.txt', size: 0 }, { name: 'file.csv', size: 262145 }]) assert.throws(() => checkWebsiteImportFile(file));
  for (const text of ['', '\ufeffdomain\r\n', '\u0000example.com', '\ufffdexample.com', 'x'.repeat(262145)]) assert.throws(() => previewWebsiteImport(text, 'csv', [], policy));
});
run('Canonical hostnames discard paths, query, fragment and URL ports', () => {
  assert.equal(normalizeImportHostname(' HTTPS://WWW.Example.COM:8080/private?q=secret#anchor '), 'example.com');
  assert.equal(normalizeImportHostname('Example.com./path'), 'example.com');
  assert.equal(normalizeImportHostname('https://bücher.de/path'), 'xn--bcher-kva.de');
  for (const input of ['not a domain', 'javascript://example.com', 'ftp://example.com', 'https://user:password@example.com', '127.0.0.1', 'localhost', 'bad_.com', 'bad..com', '-bad.com', 'example.com\\@evil.com']) assert.equal(normalizeImportHostname(input), null);
});
run('BOM/header/quoted CSV normalize and count every physical data line', () => {
  const result = previewWebsiteImport('\ufeffdomain\r\n" NEW.example.com "\r\nhttps://new.example.com/a?q=private\r\nexisting.com\r\nnot valid\r\none.com,two.com\r\n\r\n', 'csv', [{ hostname: 'existing.com' }], policy);
  assert.deepEqual(result.hostnames, ['new.example.com']);
  assert.deepEqual([result.valid, result.duplicate, result.invalid, result.protected], [1, 2, 2, 0]);
  assert.deepEqual(result.rows.map(row => row.line), [2, 3, 4, 5, 6]);
  assert.equal(JSON.stringify(result).includes('q=private'), false, 'URLs and private paths must not be retained in the preview');
});
run('111, school descendants and approved exact hosts cannot be imported', () => {
  const result = previewWebsiteImport('tongdai111.vn\nhelp.tongdai111.vn\nschool.edu.vn\nclass.school.edu.vn\nsafe.example.com\nexample.com\n', 'txt', [], policy);
  assert.deepEqual(result.hostnames, ['example.com']);
  assert.equal(result.protected, 5);
  for (const name of ['tongdai111.vn', 'class.school.edu.vn', 'safe.example.com']) assert.throws(() => validateWebsiteImportBatch([name], [], policy));
});
run('Large allowed input is bounded; extra line and extra policy rule fail', () => {
  const text = Array.from({ length: 1000 }, (_, index) => `domain-${index}.example.com`).join('\n');
  const result = previewWebsiteImport(text, 'txt', [], policy);
  assert.equal(result.valid, 1000);
  assert.throws(() => previewWebsiteImport(`${text}\nextra.example.com`, 'txt', [], policy));
  assert.doesNotThrow(() => validateWebsiteImportBatch(result.hostnames, Array.from({ length: 1000 }, (_, index) => ({ hostname: `old-${index}.example.com` })), policy));
  assert.throws(() => validateWebsiteImportBatch(result.hostnames, Array.from({ length: 1001 }, (_, index) => ({ hostname: `old-${index}.example.com` })), policy));
  assert.throws(() => validateWebsiteImportBatch(['same.com', 'same.com'], [], policy));
  assert.throws(() => validateWebsiteImportBatch(['existing.com'], [{ hostname: 'existing.com' }], policy));
});
class Storage {
  values = new Map();
  getItem(key) { return this.values.get(key) ?? null; }
  setItem(key, value) { this.values.set(key, value); }
}
const storage = new Storage();
globalThis.window = Object.assign(new EventTarget(), { localStorage: storage });
const { demoStore } = await import(pathToFileURL(`${output}/store.mjs`).href);
run('Demo batch commits one revision and preserves every exemption', () => {
  demoStore.actions.resetDemo();
  const old = demoStore.getSnapshot();
  const result = demoStore.actions.importWebsites(['one.example.com', 'two.example.com'], { revision: old.policy.revision });
  const saved = demoStore.getSnapshot();
  assert.equal(result.added, 2);
  assert.equal(saved.policy.revision, old.policy.revision + 1);
  assert.equal(saved.webFilter.rules.length, old.webFilter.rules.length + 2);
  assert.deepEqual(saved.policy.web, old.policy.web);
  assert.equal(saved.audit.filter(entry => entry.revision === result.revision).length, 1);
});
run('Revision conflict, duplicate and exempt batches leave state unchanged', () => {
  const before = JSON.stringify(demoStore.getSnapshot());
  const revision = demoStore.getSnapshot().policy.revision;
  for (const [names, expected] of [[['new.example.com'], revision - 1], [['new.example.com', 'one.example.com'], revision], [['new.example.com', 'tongdai111.vn'], revision]]) {
    assert.throws(() => demoStore.actions.importWebsites(names, { revision: expected }));
    assert.equal(JSON.stringify(demoStore.getSnapshot()), before);
  }
});
await mkdir('docs/testing', { recursive: true });
await writeFile('docs/testing/website-import-unit-results.json', JSON.stringify({ checkedAt: new Date().toISOString(), passed: results.length, failed: 0, checks: results }, null, 2));
