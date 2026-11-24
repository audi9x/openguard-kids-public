// Real public HTTPS checks only. No account, login submission or Cloud writes.
import assert from 'node:assert/strict';
import { chromium } from 'playwright';
import { readFile, writeFile } from 'node:fs/promises';
const origin = 'https://mmt-ogk.vercel.app';
const browser = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe', chromiumSandbox: true });
const checks = [];
try {
  for (const viewport of [{width:1440,height:900},{width:393,height:852}]) {
    const context = await browser.newContext({ viewport, reducedMotion:'reduce' });
    const page = await context.newPage();
    const errors = [];
    const mutations = [];
    page.on('pageerror', error => errors.push(error.name));
    page.on('request', request => { if (new URL(request.url()).origin === origin && request.method() !== 'GET') mutations.push(new URL(request.url()).pathname); });
    try {
      await page.goto(origin);
      await page.waitForURL('**/login');
      await page.getByRole('heading', {name:'Chào mừng bố mẹ trở lại',exact:true}).waitFor();
      const session = await context.request.get(origin + '/api/auth/session');
      assert.equal(session.status(),401);
      checks.push({name:'Actual anonymous Production root opens Login; real session endpoint is401',viewport,passed:true});
      const password = page.getByLabel('Mật khẩu',{exact:true});
      await password.fill('UiOnlyNotSubmitted123!');
      await page.getByRole('button',{name:'Hiện mật khẩu',exact:true}).click();
      assert.equal(await password.getAttribute('type'),'text');
      await page.getByRole('button',{name:'Ẩn mật khẩu',exact:true}).click();
      assert.equal(await password.getAttribute('type'),'password');
      await page.getByRole('button',{name:'Xem bản demo',exact:true}).click();
      await page.waitForURL('**/parent/overview');
      await page.locator('.parent-demo-label').waitFor();
      await page.getByRole('link',{name:'Đăng nhập',exact:true}).click();
      await page.waitForURL('**/login');
      const size = await page.evaluate(()=>({width:document.documentElement.scrollWidth,height:document.documentElement.scrollHeight}));
      assert.ok(size.width<=viewport.width&&size.height<=viewport.height);
      assert.equal(errors.length,0);
      assert.equal(mutations.length,0);
      checks.push({name:'Real public password toggle, explicit Demo and Login CTA work with no runtime error or state-changing API call',viewport,passed:true});
    } catch(error) { checks.push({name:'Public UI smoke',viewport,passed:false,error_type:error.name,message:String(error.message).slice(0,200)}); }
    await context.close();
  }
  const release = await (await fetch(origin+'/agent-release.json')).json();
  assert.equal(release.sha256,'dc4ba5eca38db9676d61b65565df3c34f9311647196b578a8026487d49b1c804');
  assert.equal(release.code_signing,'unsigned');
  checks.push({name:'Existing unsigned Agent release metadata is unchanged',passed:true});
} finally {
  await browser.close();
  await writeFile('docs/testing/uiux-public-smoke-results.json',JSON.stringify({checked_at:new Date().toISOString(),target:origin,scope:'Actual public Production HTTPS and browser; no intercepted API, account or state-changing request',checks},null,2));
}
console.log('Public UI smoke '+checks.filter(row=>row.passed).length+'/'+checks.length);
process.exitCode=checks.every(row=>row.passed)?0:1;
