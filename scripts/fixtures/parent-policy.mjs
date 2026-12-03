import assert from 'node:assert/strict';

// Exercise the Parent API adapter. All family data and policy writes stay in this fixture.
export async function parentPolicyPage(browser, { base, viewport }) {
  const context = await browser.newContext({ viewport, serviceWorkers: 'block', reducedMotion: 'reduce' });
  const parent = { id: 'test-parent', name: 'Gia đình kiểm thử', email: 'parent@example.org' };
  const child = { id: 'test-child', name: 'An', age: 10 };
  const time = { weekdayMinutes: 180, weekendMinutes: 210,
    weeklySlots: Array.from({ length: 7 }, (_, day) => Array.from({ length: 48 }, (_, slot) => slot >= 12 + day && slot < 40)) };
  const web = { enabled: true, safeSearch: true, includeSubdomains: true, blockedCategories: ['games'],
    approvedDomains: ['allow.example.org'], schoolDomains: ['school.example.org'], rules: [], classification: [] };
  const policy = { child_id: child.id, version: 7, document: { timezone: 'Asia/Bangkok', warningsMinutes: [10, 5, 1],
    graceSeconds: 60, offlineMaxDays: 7, expiryMode: 'fail-open', time, web, apps: [] } };
  const writes = [];
  const errors = [];
  let rejectNext = false;
  await context.route('**/*', async route => {
    const request = route.request();
    const url = new URL(request.url());
    if (url.origin !== new URL(base).origin) return route.abort();
    if (!url.pathname.startsWith('/api/')) return request.method() === 'GET' ? route.continue() : route.abort();
    const json = (body, status = 200) => route.fulfill({ json: body, status });
    switch (url.pathname) {
      case '/api/auth/session': return json({ user: { ...parent, role: 'parent' }, csrf_token: 'test-csrf' });
      case '/api/family': return json({ parent, children: [child], policies: [policy], devices: [], requests: [], commands: [] });
      case '/api/audit': return json({ entries: [] });
      case '/api/reports': return json({ child_id: child.id, total_seconds: 0, blocked_count: 0, chart: [], apps: [], domains: [], events: [] });
      case '/api/policy': {
        const body = request.postDataJSON();
        assert.equal(request.method(), 'POST');
        assert.equal(body.child_id, child.id);
        assert.equal(body.expected_version, policy.version);
        writes.push(body);
        if (rejectNext) {
          rejectNext = false;
          return json({ error: { code: 'test_error', message: 'Không thể lưu chính sách thử nghiệm.' } }, 422);
        }
        policy.version++;
        policy.document = body.document;
        return json({ policy });
      }
      default: throw new Error('Unexpected API path ' + url.pathname);
    }
  });
  const page = await context.newPage();
  page.setDefaultTimeout(7000);
  page.on('pageerror', error => { errors.push(error.message); console.error(error.stack); });
  return { context, page, policy, writes, errors, rejectSave: () => { rejectNext = true; } };
}
