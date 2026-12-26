const { _electron } = require('playwright-core');
const http = require('http'),
  path = require('path'),
  fs = require('fs');
const user = { id: 'test', tenant_id: 'sample', role: 'member', username: 'test' };
let snapshot;
const server = http.createServer((req, res) => {
  res.setHeader('Content-Type', 'application/json');
  if (req.url.startsWith('/api/bluejay/desktop/snapshots')) {
    if (req.method === 'PUT') {
      let body = '';
      req
        .setEncoding('utf8')
        .on('data', (chunk) => (body += chunk))
        .on('end', () => {
          snapshot = JSON.parse(body);
          res.end('{"saved":true}');
        });
    } else res.end(JSON.stringify(req.url.endsWith('/snapshots') ? [snapshot] : snapshot));
    return;
  }
  if (req.url.startsWith('/api/enterprise/model-configs'))
    return res.end(JSON.stringify([{id:'test-model',name:'Test',model:'test',enabled:true,is_default:true}]));
  if (req.url.startsWith('/api/chat/agents?'))
    return res.end(
      JSON.stringify([
        { id: 'bluejay-workspace', name: 'Bluejay', status: 'active', metadata: {}, resources: [] },
      ]),
    );
  if (req.url === '/api/chat/turn') {
    let body = '';
    req
      .setEncoding('utf8')
      .on('data', (data) => (body += data))
      .on('end', () => {
        const request = JSON.parse(body);
        const reply = request.message.startsWith('按以下要求编辑文本')
          ? '编辑结果已生成'
          : request.session_id
            ? request.message.includes('# Bluejay Desktop') && request.local_folder_assistant
              ? JSON.stringify({ tool: 'write', path: 'summary.txt', content: '本机文件读取成功' })
              : '数据错误'
            : request.local_folder_assistant && request.message === '总结 README.md' && !request.context_injection
              ? '{"tool":"read","path":"README.md"}'
              : '协议错误';
        res.end(JSON.stringify({ session_id: 'session_smoke', reply }));
      });
    return;
  }
  res.end(
    JSON.stringify(
      req.url === '/api/auth/login'
        ? { token: 'synthetic', user }
        : req.url === '/api/auth/me'
          ? user
          : req.url.includes('enabled')
            ? { enabled: false }
            : [],
    ),
  );
});
server.listen(0, '127.0.0.1', async () => {
  const dir = fs.mkdtempSync(path.join(__dirname, 'profile-'));
  let app;
  try {
    app = await _electron.launch({
      executablePath: process.argv[2],
      args: [
        ...(process.argv[2].endsWith('electron.exe') ? [__dirname] : []),
        '--user-data-dir=' + dir,
      ],
      env: { ...process.env, BLUEJAY_SERVER: process.env.TEST_WIZARD ? '' : 'http://127.0.0.1:' + server.address().port },
      timeout: 15000,
    });
    let page = await app.firstWindow();
    if (process.env.TEST_WIZARD) {
      const next = app.waitForEvent('window', {timeout:15000});
      await page.locator('input').fill('http://127.0.0.1:' + server.address().port + '/chat/');
      await page.getByRole('button',{name:'连接并保存'}).click();
      page = await next;
    }
    page.on('pageerror', (e) => console.log(e.message.slice(0, 120)));
    page.on('console', (m) => {
      if (m.type() === 'error') console.log(m.text().slice(0, 100));
    });
    page.setDefaultTimeout(4500);
    await page.waitForSelector('input', { state: 'attached' });
    await page.getByRole('button', { name: '登录' }).click();
    await page.getByPlaceholder('请输入账号').fill('test');
    await page.getByPlaceholder('请输入密码').fill('synthetic');
    await page.locator('[type=submit]').click();
    await page.waitForSelector('text=开发工作台');
    const result = await page.evaluate(async () => {
      localStorage.setItem('staffdeck_onboarding_guide_seen', '1');
      localStorage.setItem('staffdeck_quick_start_guide_seen', '1');
      return [
        localStorage.getItem('ultrarag_auth'),
        await window.agentAPI.list(),
        await (await fetch('/api/auth/me')).json(),
      ];
    });
    require('node:assert/strict').deepEqual(result, [null, [], user]);
    await page.reload();
    await page.waitForTimeout(400);
    console.log(await page.locator('[role=dialog]').allInnerTexts());
    if (await page.getByText('稍后配置').isVisible()) await page.getByText('稍后配置').click();
    await page.getByRole('button', { name: '添加', exact: true }).click();
    await page.getByText('操作电脑', { exact: true }).click();
    await page.getByRole('dialog', { name: '操作电脑' }).waitFor();
    await page
      .locator('input[accept="image/png,image/jpeg"]')
      .setInputFiles(path.resolve('frontend-enterprise/public/favicon.png'));
    await page.getByAltText('本机画面预览').waitFor();
    await page.getByText('丢弃', { exact: true }).click();
    await page.getByLabel('本机文本', { exact: true }).fill('测试编辑输入');
    await page.getByLabel('编辑要求').fill('整理');
    await page.getByText('发送给员工编辑', { exact: true }).click();
    await page.getByText('采纳修改', { exact: true }).click();
    require('node:assert/strict').equal(
      await page.getByLabel('本机文本', { exact: true }).inputValue(),
      '编辑结果已生成',
    );
    await page.getByRole('dialog', { name: '操作电脑' }).locator('[data-slot="dialog-close"]').click();
    await page.getByText('开发工作台', { exact: true }).click();
    await page.waitForSelector('.bj-desk');
    console.log(await page.locator('.bj-desk').innerText());
    const root = fs.mkdtempSync(path.join(dir, 'workspace-'));
    const commit = (cwd, text) => {
      const git = (...args) =>
        require('node:child_process').execFileSync(
          'git',
          [
            '-c',
            'core.hooksPath=NUL',
            '-c',
            'user.name=Test',
            '-c',
            'user.email=test@example.invalid',
            ...args,
          ],
          { cwd },
        );
      if (cwd === root) git('init', '-b', 'dev');
      fs.writeFileSync(path.join(cwd, 'README.md'), text + '\n');
      git('add', 'README.md');
      git('commit', '-m', 'docs');
    };
    commit(root, '# Bluejay');
    await app.evaluate(({ dialog }, root) => {
      dialog.showOpenDialog = async () => ({ filePaths: [root] });
      dialog.showMessageBox = async () => ({ response: 1 });
    }, root);
    await page.getByPlaceholder('输入任务名称').fill('补充工作区使用说明');
    await page.getByText('选择仓库并创建').click();
    await page.getByText('读取差异', { exact: true }).waitFor();
    const [task] = await page.evaluate(() => window.agentAPI.list());
    commit(task.dir, '# Bluejay Desktop');
    await page.getByText('读取差异', { exact: true }).click();
    await page.getByText('+# Bluejay Desktop').waitFor();
    await page.getByText('内网快照与恢复').click();
    await page.getByText('立即同步').click();
    await page.getByText(/已同步 ·/).waitFor();
    require('node:assert/strict').ok(
      snapshot.clean &&
        snapshot.patch.includes('+# Bluejay Desktop') &&
        !snapshot.root &&
        !snapshot.dir &&
        !snapshot.log,
    );
    await page.getByText('拉取', { exact: true }).click();
    await page.locator('details button.row').click();
    await page.getByText('选择本地仓库并重建工作树').waitFor();
    await page.locator('dialog').getByText('关闭', { exact: true }).click();
    await page.getByText('内网快照与恢复').click();
    if (process.argv[3]) await page.screenshot({ path: process.argv[3] });
    await page.getByText('验收并合并').click();
    await page.getByText('已合并', { exact: true }).first().waitFor();
    require('node:assert/strict').equal(
      fs.readFileSync(path.join(root, 'README.md'), 'utf8').trim(),
      '# Bluejay Desktop',
    );
    await page.getByText('员工对话', { exact: true }).click();
    await page.getByRole('button', { name: '工作目录', exact: true }).click();
    await page.getByRole('button', { name: '管理工作目录' }).click();
    await page.getByText('移除工作目录', { exact: true }).click();
    await page.getByRole('button', { name: '工作目录', exact: true }).click();
    await page.locator('textarea:visible').first().fill('总结 README.md');
    if (process.argv[4]) await page.screenshot({ path: process.argv[4] });
    await page.getByRole('button', { name: '逐次确认', exact: true }).waitFor();
    await page.locator('textarea:visible').first().press('Enter');
    await page.waitForURL('**/workspace/chat/session_smoke');
    const out = path.join(root, '_agent_output');
    require('node:assert/strict').equal(
      fs.readFileSync(path.join(out, 'summary.txt'), 'utf8'),
      '本机文件读取成功',
    );
    console.log('Desktop smoke OK');
  } catch (e) {
    console.log(String(e).slice(0, 1200));
    process.exitCode = 1;
  } finally {
    await app?.close();
    server.close();
    fs.rmSync(dir, { recursive: true, force: true, maxRetries: 3 });
  }
});
