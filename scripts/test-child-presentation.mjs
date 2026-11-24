import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import ts from 'typescript';

// Pure presentation checks: no browser, Service, IPC, network or fixture writes.
const source = await readFile(new URL('../src/child/presentation.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, {
  compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
}).outputText;
const { remainingTime, cloudConnection } = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);

const cases = [
  ['zero is a loaded quota', 0, { minutes: 0, label: '0 phút', hours: 0, remainder: 0 }],
  ['59 seconds does not round up', 59, { minutes: 0, label: '0 phút', hours: 0, remainder: 0 }],
  ['one complete minute', 60, { minutes: 1, label: '1 phút', hours: 0, remainder: 1 }],
  ['3599 seconds stays below one hour', 3599, { minutes: 59, label: '59 phút', hours: 0, remainder: 59 }],
  ['one exact hour', 3600, { minutes: 60, label: '1 giờ', hours: 1, remainder: 0 }],
  ['6965 seconds displays 1 hour 56 minutes', 6965, { minutes: 116, label: '1 giờ 56 phút', hours: 1, remainder: 56 }],
  ['fractional seconds never produce fractional minutes', 6965.75, { minutes: 116, label: '1 giờ 56 phút', hours: 1, remainder: 56 }],
  ['negative seconds clamp to loaded zero', -5, { minutes: 0, label: '0 phút', hours: 0, remainder: 0 }],
  ['more than one day does not wrap at 24 hours', 90061, { minutes: 1501, label: '25 giờ 1 phút', hours: 25, remainder: 1 }],
  ...[
    ['null has not loaded', null],
    ['undefined has not loaded', undefined],
    ['NaN is not a zero quota', NaN],
    ['positive Infinity is not a zero quota', Infinity],
    ['negative Infinity is not a zero quota', -Infinity],
  ].map(([name, input]) => [name, input, { minutes: null, label: 'Chưa có dữ liệu', hours: 0, remainder: 0 }]),
];

for (const [name, input, expected] of cases) {
  const actual = remainingTime(input);
  assert.deepEqual(actual, expected, name);
  if (actual.minutes !== null) {
    assert.ok(Number.isInteger(actual.minutes), `${name}: whole minutes`);
    assert.ok(Number.isInteger(actual.hours), `${name}: whole hours`);
    assert.ok(Number.isInteger(actual.remainder), `${name}: whole remainder`);
    assert.equal(actual.hours * 60 + actual.remainder, actual.minutes, `${name}: exact decomposition`);
    assert.ok(actual.remainder >= 0 && actual.remainder < 60, `${name}: minute remainder range`);
  }
  console.log(`PASS ${name}`);
}

const syncedAt = '2026-11-16T08:00:00.000Z';
const cloudCases = [
  ['missing Cloud status stays unverified', undefined, 'Cloud chưa xác minh'],
  ['online without a sync receipt stays unverified', { online: true, last_sync: null }, 'Cloud chưa xác minh'],
  ['online with an invalid sync timestamp stays unverified', { online: true, last_sync: 'not-a-date' }, 'Cloud chưa xác minh'],
  ['online with a valid sync receipt is policy synced', { online: true, last_sync: syncedAt }, 'Đã đồng bộ chính sách'],
  ['offline after a valid sync refers specifically to Cloud', { online: false, last_sync: syncedAt }, 'Cloud ngoại tuyến'],
  ['a network error before first sync is not connected', { online: false, last_sync: null, network_error: 'NetworkError' }, 'Chưa kết nối Cloud'],
];

for (const [name, input, expected] of cloudCases) {
  assert.equal(cloudConnection(input), expected, name);
  console.log(`PASS ${name}`);
}

console.log(`Child presentation: ${cases.length + cloudCases.length}/${cases.length + cloudCases.length} PASS (${cases.length} time, ${cloudCases.length} Cloud)`);
