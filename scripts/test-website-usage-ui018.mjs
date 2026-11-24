// Rendering/API-contract fixtures only. Never writes usage or calls Production.
import assert from 'node:assert/strict';
import { writeFile } from 'node:fs/promises';
import { chromium } from 'playwright';
const base = 'http://127.0.0.1:5198';
const browser = await chromium.launch({ channel: 'chromium', headless: true, args: ['--no-proxy-server'] });
const results = [], errors = [];
const document = { timezone: 'Asia/Bangkok', time: { weekdayMinutes: 120, weekendMinutes: 180, weeklySlots: Array.from({length:7},()=>Array(48).fill(true)) }, apps: [], web: { enabled: true, includeSubdomains: true, safeSearch: true, schoolDomains: [], approvedDomains: ['youtube.com'], blockedCategories: [], classification: [], rules: [{hostname:'facebook.com',enabled:true}] } };
const report = {child_id:'child',period:'today',total_seconds:2100,blocked_count:0,chart:[{label:'09h',seconds:2100}],apps:[{name:'chrome.exe',seconds:300}],domains:[{hostname:'youtube.com',seconds:1200,queries:0,blocked:0},{hostname:'facebook.com',seconds:600,queries:0,blocked:0}],events:[],website_tracking:{connected:true,checked_at:new Date().toISOString()}};
const device = { id:'device',child_id:'child',name:'Thiết bị kiểm thử giao diện',online:true,used_seconds:2100,effective_limit_seconds:7200,policy_version:10,locked:false,desired_locked:false,purge_generation:0,purge_acked_generation:0 };
const family = {parent:{id:'parent',name:'Phụ huynh kiểm thử giao diện',email:'test@example.org'},children:[{id:'child',name:'con',age:10,deleted_at:null}],devices:[device],policies:[{id:'policy',child_id:'child',version:10,document}],requests:[],commands:[]};
const status = {...device,device_id:device.id,remaining_seconds:5100,online:true,last_sync:new Date().toISOString(),actor:'Bố mẹ',management_active:true,policy_expired:false,network_error:null,generation:0,dns:{state:'error',error:'port_unavailable'},website_tracking:{connected:true,reporting_supported:true,rules_version:10}};
async function bounds(page) {
  await page.evaluate(()=>document.fonts.ready);
  const result = await page.evaluate(()=>({w:innerWidth,h:innerHeight,sw:document.documentElement.scrollWidth,sh:document.documentElement.scrollHeight}));
  assert.ok(result.sw<=result.w+1 && result.sh<=result.h+1, JSON.stringify(result));
}
try {
  for (const viewport of [{width:1440,height:900},{width:393,height:852}]) {
    const context = await browser.newContext({viewport,reducedMotion:'reduce'});
    await context.route('**/api/**', async route => {
      const url = new URL(route.request().url());
      const value = url.pathname === '/api/auth/session' ? {user:{...family.parent,role:'parent'},csrf_token:'contract-only'} : url.pathname === '/api/family' ? family : url.pathname === '/api/reports' ? report : {entries:[]};
      await route.fulfill({json:value});
    });
    const page = await context.newPage(); page.setDefaultTimeout(12000); console.log('Parent',viewport); page.on('pageerror',e=>{errors.push(e.message);console.error(e.message)});
    await page.goto(base+'/parent/reports',{waitUntil:'domcontentloaded'});
    await page.locator('.reports-app-row').filter({hasText:'YouTube'}).waitFor();
    for (const [name,time,icon] of [['YouTube','20 phút','youtube'],['Facebook','10 phút','facebook'],['Google Chrome','5 phút','chrome']]) {
      const row=page.locator('.reports-app-row').filter({hasText:name});
      assert.ok((await row.innerText()).includes(time));
      assert.equal(await row.locator('.app-mark-'+icon).count(),1);
    }
    assert.equal(await page.locator('.reports-chart-heading strong').innerText(),'35 phút');
    await bounds(page);
    results.push(`Report contract ${viewport.width}×${viewport.height}: independent website/app durations, names/icons, total and bounds`);
    report.website_tracking.connected=false;
    await page.reload();
    await page.getByText('Website chưa được theo dõi hiện tại. Số liệu đã ghi nhận vẫn được giữ.').waitFor();
    results.push('Disconnected extension explicitly shown; recorded durations remain visible');
    await context.close();
  }
  const context=await browser.newContext({viewport:{width:480,height:600},reducedMotion:'reduce'});
  await context.route('**/bridge/**', async route=>{
    const key=new URL(route.request().url()).pathname.split('/').pop();
    const value=key==='session'?{csrf_token:'contract-only',mode:'child',agent:{version:'0.1.8',service_state:'running',paired:true,reason:'paired_child'}}:key==='status'?status:key==='rules'?{document,actor:'Bố mẹ',version:10}:key==='reports'?{data:report,online:true,last_sync:status.last_sync}:key==='requests'?{data:{requests:[]},online:true}:{data:{entries:[]},online:true};
    await route.fulfill({json:value});
  });
  const page=await context.newPage();page.setDefaultTimeout(12000);console.log('Child');page.on('pageerror',e=>{errors.push(e.message);console.error(e.message)});
  await page.goto(base+'/child?agent=1');
  await page.getByRole('heading',{name:'Xin chào, con!'}).waitFor();
  await page.getByText('DNS chưa bảo vệ: cổng 53 đang bận hoặc bị từ chối.').waitFor();
  assert.equal(await page.locator('.child-connection').innerText(),'Đã đồng bộ chính sách');
  await bounds(page);
  results.push('Child 480×600: policy synced and DNS failure coexist explicitly without overflow');
  assert.deepEqual(errors,[]);
  await writeFile('docs/testing/agent-0.1.8-ui-contract.json',JSON.stringify({at:new Date().toISOString(),scope:'React rendering using intercepted API/Bridge contract fixtures; no real website activity, Cloud or installed Agent acceptance claimed',results,runtime_errors:errors},null,2));
  console.log(`${results.length} rendering/contract checks passed; live usage E2E NOT VERIFIED.`);
} finally {await browser.close();}
