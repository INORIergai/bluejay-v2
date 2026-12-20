// Invoked only by backend/bluejay_collaboration_check.py with throwaway login data.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium} = require(process.env.BLUEJAY_PLAYWRIGHT_PATH || 'playwright');
const {port, password, root, output} = JSON.parse(fs.readFileSync(0, 'utf8'));
assert(Number.isInteger(port) && port > 0 && port < 65536);
const origin = 'http://127.0.0.1:' + port;

async function check() {
  const profiles = path.join(process.env.APPDATA, 'AgentDesk', 'browser_profiles');
  fs.mkdirSync(profiles, {recursive:true});
  const profile = fs.mkdtempSync(path.join(profiles, 'bluejay-collab-'));
  const ctx = await chromium.launchPersistentContext(profile, {
    executablePath: process.env.BLUEJAY_EDGE_PATH || path.join(process.env['PROGRAMFILES(X86)'], 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
    headless:true, serviceWorkers:'block', acceptDownloads:true,
    viewport:{width:1400,height:900}, locale:'zh-CN',
    args:['--disable-background-networking','--disable-component-update','--no-first-run'],
  });
  const page = ctx.pages()[0];
  const blocked = [], errors = [];
  page.setDefaultTimeout(12500);
  page.on('pageerror', e=>errors.push(e.name));
  page.on('response',r=>{
    if(r.url().includes('/api/bluejay/collaboration') && r.status()>=400) console.error('API',r.status(),new URL(r.url()).pathname);
  });
  await page.route('**/*',route=>{
    const url = new URL(route.request().url());
    if(url.origin === origin || ['blob:', 'data:'].includes(url.protocol)) return route.continue();
    blocked.push(url.hostname);
    return route.abort();
  });
  if(page.routeWebSocket) await page.routeWebSocket('**/*',socket=>socket.close());
  await page.addInitScript(()=>{
    localStorage.setItem('staffdeck_onboarding_guide_seen','1');
    localStorage.setItem('staffdeck_quick_start_guide_seen','1');
  });
  const shot = name=>page.screenshot({path:path.join(output,name+'.png'),animations:'disabled'});
  const btn = name=>page.getByRole('button',{name,exact:true});
  const text = name=>page.getByText(name,{exact:true});
  const dialog = page.getByRole('dialog',{name:'协作工作台'});
  const records = [];
  page.on('request',req=>{
    if(req.method()==='POST' && req.url().endsWith('/api/bluejay/collaboration')) records.push(true);
  });
  try {
    await page.goto(origin+'/workspace/chat');
    await btn('登录').first().click();
    await page.getByLabel('账号',{exact:true}).fill('admin');
    await page.getByLabel('密码',{exact:true}).fill(password);
    await btn('登录').last().click();
    await btn('协作工作台').waitFor();
    await btn('添加').first().click();
    await page.getByRole('menuitem',{name:'智能协作'}).click();
    await page.getByLabel('写作要求').fill('为生产例会撰写交付进展报告，区分已核实的情况和仍需确认的事项。');
    await dialog.locator('input[type=file]').setInputFiles(path.join(root,'sample.txt'));
    await page.waitForFunction(()=>document.querySelector('#bj-material')?.value.includes('确认可用库存'));
    assert.equal(records.length,0);
    await shot('writing');
    await btn('开始写作').click();
    await btn('停止任务').waitFor();
    await shot('running');
    await btn('下载 Word').waitFor({timeout:30000});
    const download=page.waitForEvent('download');
    await btn('下载 Word').click();
    await (await download).saveAs(path.join(output,'report.docx'));
    const md=page.waitForEvent('download');
    await btn('Markdown').click();
    await (await md).saveAs(path.join(output,'report.md'));
    assert.match(fs.readFileSync(path.join(output,'report.md'),'utf8'),/补料日期/);
    await dialog.locator('.bj-part summary').first().click();
    await dialog.locator('.bj-part mark').first().waitFor();
    await shot('report');
    await btn('重写本章').nth(1).click();
    await dialog.locator('#bj-changes').fill('把本节改成简短的例会发言。');
    await btn('生成新版本').click();
    await dialog.locator('.bj-part p').filter({hasText:'修订后'}).first().waitFor();
    await btn('下载 Word').waitFor();
    await dialog.locator('.bj-history-item').filter({hasText:'第 2 章修订'}).waitFor();
    await dialog.locator('.bj-progress [data-state="attention"]').waitFor();
    await shot('revision');
    await btn('查看原版').click();
    await btn('重写本章').first().waitFor();
    assert.equal(await dialog.locator('.bj-part p').filter({hasText:'修订后'}).count(),0);
    await btn('重新填写').click();
    await btn('Agent Team').click();
    await btn('交付风险研判').click();
    await page.getByLabel('研判目标').fill('请从来料质量、供料和排产角度研判试点交付风险。');
    await shot('team');
    await page.setViewportSize({width:390,height:844});
    await shot('mobile');
    assert(await dialog.evaluate(el=>el.scrollWidth<=el.clientWidth));
    await btn('开始研判').click();
    await btn('下载 Word').waitFor({timeout:30000});
    await page.setViewportSize({width:1400,height:900});
    await text('星河试点线交付风险研判').last().waitFor();
    await dialog.locator('.bj-progress summary').click();
    await shot('team-result');
    await btn('重新填写').click();
    await page.getByLabel('研判目标').fill('停止测试');
    await btn('开始研判').click();
    await btn('停止任务').click();
    await dialog.getByText(/已停止后续工作/).waitFor();
    await btn('关闭工作台').click();
    await page.reload();
    await btn('协作工作台').click();
    await dialog.locator('.bj-history-item').first().waitFor();
    assert.equal(await dialog.locator('.bj-history-item').count(),4);
    await dialog.locator('.bj-history-item').last().click();
    await btn('下载 Word').waitFor();
    await btn('任务看板').click();
    await text('最近会话与讨论串').waitFor();
    await btn('用量统计').click();
    await text('按任务与会话查看').waitFor();
    await page.keyboard.press('Escape');
    await dialog.waitFor({state:'hidden'});
    assert.equal(records.length,3);
    assert.deepEqual(errors,[]);
    assert.deepEqual(blocked,[]);
    console.log('Passed login, composer, import, writing, export, revision, team, mobile, stop, reload, board and usage.');
  } catch(error) {
    await shot('diagnostic');
    console.error('Visible UI', (await page.locator('body').innerText()).slice(-680));
    throw error;
  } finally {
    await ctx.close();
    const target=fs.realpathSync(profile);
    if(path.dirname(target)===fs.realpathSync(profiles) && path.basename(target).startsWith('bluejay-collab-')){
      fs.rmSync(target,{recursive:true,maxRetries:4});
    }
  }
}
check().catch(e=>{
  // Never echo password values from failed fill actions.
  console.error(String(e).replaceAll(password,'[redacted]').slice(0,900));
  process.exitCode=1;
});
