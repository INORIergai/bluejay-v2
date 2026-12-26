const {
  app,
  BrowserWindow,
  desktopCapturer,
  dialog,
  ipcMain,
  safeStorage,
  session,
  net,
} = require('electron');
const fs = require('node:fs');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { pathToFileURL } = require('node:url');
const { createHash } = require('node:crypto');
const { Tasks } = require('./tasks.cjs');
const { Workspace, readFile, output } = require('./workspace.cjs');

const {endpoint}=require('./connection.cjs');

function readAddress(file) {
  return fs.existsSync(file) ? fs.readFileSync(file,'utf8').trim() : '';
}
async function approve(value) {
  const server=await endpoint(value);
  if (server.startsWith('http:') && new URL(server).hostname!=='127.0.0.1') {
    const choice=await dialog.showMessageBox({
      type:'warning',message:'此连接未加密',
      detail: server + '\n密码、会话令牌和业务文件可能被截获。请仅在受控隔离网络使用测试账号及脱敏数据。',
      buttons:['取消','仅本次继续'],defaultId:0,cancelId:0,
    });
    if (choice.response!==1) throw Error('已取消明文连接');
  }
  return server;
}
async function chooseAddress(file) {
  const wizard=new BrowserWindow({width:520,height:425,autoHideMenuBar:true,
    webPreferences:{sandbox:true,contextIsolation:true,nodeIntegration:false,devTools:false,
      preload:path.join(__dirname,'connect-preload.cjs')}});
  wizard.webContents.setWindowOpenHandler(()=>({action:'deny'}));
  wizard.webContents.on('will-navigate',e=>e.preventDefault());
  const page=pathToFileURL(path.join(__dirname,'connect.html')).href;
  return new Promise((resolve,reject)=>{
    ipcMain.handle('connect',async(e,input)=>{
      if(e.sender!==wizard.webContents || e.senderFrame!==wizard.webContents.mainFrame ||
          e.senderFrame.url!==page) throw Error('来源不可信');
      try {
        const server=await approve(input);
        const probe=await fetch(server+'/api/auth/me',{redirect:'error',signal:AbortSignal.timeout(8000)});
        if (![200,401,403].includes(probe.status) || !probe.headers.get('content-type')?.includes('application/json'))
          return '该地址未提供 Bluejay 服务';
        fs.writeFileSync(file,String(input).trim(),{mode:0o600});
        wizard.hide();
        resolve({server,wizard});
        return '';
      } catch(error) {
        return error.cause ? '无法建立连接，请核对地址、网络及证书。' : error.message;
      }
    });
    wizard.on('closed',()=>ipcMain.removeHandler('connect'));
    wizard.loadURL(page).catch(reject);
  });
}
async function start() {
  const data = app.getPath('userData');
  const managed=readAddress(path.join(process.env.ProgramData || 'C:\\ProgramData','Bluejay','server.txt'));
  const config=path.join(data,'server.txt');
  const preset=managed || process.env.BLUEJAY_SERVER ||
    (!process.argv.includes('--configure-server') && readAddress(config));
  const {server,wizard}=preset?{server:await approve(preset)}:await chooseAddress(config);
  const idp = process.env.BLUEJAY_IDP && await endpoint(process.env.BLUEJAY_IDP,{idp:true});
  const previous=path.join(data,'last-origin.txt');
  const digest=createHash('sha256').update(server).digest('hex');
  if (readAddress(previous) && readAddress(previous)!==digest)
    fs.rmSync(path.join(data,digest+'.bin'),{force:true});
  fs.writeFileSync(previous,digest);
  const vault = path.join(data, createHash('sha256').update(server).digest('hex') + '.bin');
  const tasks = new Tasks(path.join(data, 'tasks.sqlite'));
  const workspace = new Workspace(tasks);
  const ses = session.fromPartition('bluejay');
  const dist = fs.existsSync(path.join(__dirname, 'dist'))
    ? path.join(__dirname, 'dist')
    : path.resolve(__dirname, '../frontend-enterprise/dist');
  if (!fs.existsSync(path.join(dist, 'index.html'))) throw Error('请先构建 frontend-enterprise');
  ses.setPermissionRequestHandler((_wc, _perm, cb) => cb(false));
  ses.setPermissionCheckHandler(() => false);
  ses.webRequest.onBeforeRequest((details, cb) => {
    const u = new URL(details.url);
    const local = u.origin === server;
    const deny = !local && u.origin !== idp && !['data:', 'blob:'].includes(u.protocol);
    const api = local && u.pathname.startsWith('/api/');
    cb({
      cancel:
        deny ||
        details.resourceType === 'subFrame' ||
        (api &&
          (details.resourceType === 'script' ||
            (details.resourceType === 'mainFrame' && u.pathname !== '/api/bluejay/sso/start'))),
    });
  });
  // Resolve the employee UI from the local distribution, never from an API response.
  ses.protocol.handle(new URL(server).protocol.slice(0, -1), async (request) => {
    const url = new URL(request.url);
    if (url.origin !== server || url.pathname.startsWith('/api/'))
      return ses.fetch(request, { bypassCustomProtocolHandlers: true });
    const asset = /^\/(assets\/[\w.-]+|bluejay\.svg|favicon\.(png|ico))$/.test(url.pathname);
    const file = path.join(dist, asset ? url.pathname : 'index.html');
    const res = await net.fetch(pathToFileURL(file).href);
    if (asset) return res;
    return new Response(res.body, {
      headers: {
        'content-type': 'text/html; charset=utf-8',
        'content-security-policy':
          "default-src 'self'; connect-src 'self' data:; script-src 'self' " +
          server +
          "/assets/; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; object-src 'none'; frame-src 'none'; base-uri 'none'",
      },
    });
  });
  const win = new BrowserWindow({
    icon: path.join(dist, 'favicon.ico'),
    width: 1450,
    height: 950,
    minWidth: 980,
    minHeight: 660,
    autoHideMenuBar: true,
    webPreferences: {
      session: ses,
      preload: path.join(__dirname, 'preload.cjs'),
      additionalArguments: ['--bluejay-origin=' + server],
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webviewTag: false,
      devTools: false,
    },
  });
  wizard?.destroy();
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  function trusted(e) {
    const frame = e.senderFrame;
    return (
      e.sender === win.webContents &&
      frame &&
      frame === win.webContents.mainFrame &&
      frame.url.startsWith(server + '/') &&
      !new URL(frame.url).pathname.startsWith('/api/')
    );
  }
  function read() {
    return fs.existsSync(vault) ? safeStorage.decryptString(fs.readFileSync(vault)) : null;
  }
  ipcMain.on('session-read', (e) => {
    try {
      e.returnValue = trusted(e) ? read() : null;
    } catch {
      e.returnValue = null;
    }
  });
  ipcMain.on('session-write', (e, value) => {
    try {
      if (!trusted(e)) throw Error();
      if (value === null) {
        fs.rmSync(vault, { force: true });
        tasks.grants.clear();
        workspace.reset();
      } else {
        if (
          typeof value !== 'string' ||
          value.length > 5000000 ||
          !JSON.parse(value)?.token ||
          !safeStorage.isEncryptionAvailable()
        )
          throw Error();
        const previous = JSON.parse(read())?.user;
        const next = JSON.parse(value).user;
        if (previous?.id !== next?.id || previous?.tenant_id !== next?.tenant_id) {
          tasks.grants.clear();
          workspace.reset();
        }
        fs.writeFileSync(vault, safeStorage.encryptString(value));
      }
      e.returnValue = true;
    } catch {
      e.returnValue = false;
    }
  });
  const ui = {
    ask: async (message, detail) =>
      (
        await dialog.showMessageBox(win, {
          type: 'question',
          message,
          detail,
          buttons: ['取消', '继续'],
          cancelId: 0,
          defaultId: 0,
        })
      ).response === 1,
    select: async () =>
      (
        await dialog.showOpenDialog(win, {
          title: '授权 Bluejay 在此仓库创建和管理工作树',
          properties: ['openDirectory'],
        })
      ).filePaths[0],
    confirm: async (t) =>
      (
        await dialog.showMessageBox(win, {
          type: 'question',
          message: '快进合并并移除干净的工作树？',
          detail: t.root + '\n' + t.ref + ' → ' + t.target + '\n' + t.tip,
          buttons: ['取消', '合并'],
          cancelId: 0,
          defaultId: 0,
        })
      ).response === 1,
    open: async (dir) => {
      const exe = [process.env.ProgramFiles, process.env.LOCALAPPDATA + '\\Programs']
        .map((p) => path.join(p, 'Microsoft VS Code', 'Code.exe'))
        .find((p) => fs.existsSync(p));
      if (!exe) throw Error('未检测到 VS Code');
      if (
        (
          await dialog.showMessageBox(win, {
            message: '用 VS Code 打开此目录？',
            detail: dir,
            buttons: ['取消', '打开'],
            cancelId: 0,
          })
        ).response !== 1
      )
        return;
      await new Promise((resolve, reject) => {
        const p = spawn(exe, ['--new-window', '--disable-extensions', dir], {
          shell: false,
          stdio: 'ignore',
          windowsHide: true,
        });
        p.once('error', reject).once('spawn', () => {
          p.unref();
          resolve();
        });
      });
    },
  };
  function activeOwner() {
    const user = JSON.parse(read())?.user;
    return user && JSON.stringify([server, user.tenant_id, user.id]);
  }
  // Cancellation must remain available while the service is offline.
  ipcMain.handle('folder-cancel', (e, id) => {
    if (!trusted(e) || !activeOwner()) throw Error('请登录');
    workspace.cancel(activeOwner(), id);
  });
  function bind(channel, fn) {
    ipcMain.handle(channel, async (e, ...args) => {
      if (!trusted(e)) throw Error('来源不可信');
      const token = JSON.parse(read())?.token;
      if (!token) throw Error('请登录');
      const result = await fetch(server + '/api/auth/me', {
        headers: { Authorization: 'Bearer ' + token },
        redirect: 'error',
        signal: AbortSignal.timeout(8000),
      });
      if (!result.ok) throw Error('请重新登录');
      const user = await result.json();
      if (!user.id || !user.tenant_id || JSON.parse(read())?.token !== token)
        throw Error('身份校验失败');
      const owner = JSON.stringify([server, user.tenant_id, user.id]);
      const turn = async (body, signal) => {
        if (JSON.parse(read())?.token !== token) throw Error('登录状态已变化');
        const response = await fetch(server + '/api/chat/turn', {
          method: 'POST',
          redirect: 'error',
          signal: AbortSignal.any([signal, AbortSignal.timeout(600000)]),
          headers: { Authorization: 'Bearer ' + token, 'Content-Type': 'application/json' },
          body: JSON.stringify({ ...body, tenant_id: user.tenant_id }),
        });
        if (!response.ok) throw Error('内网任务失败 HTTP ' + response.status);
        const data = await response.json();
        if (JSON.parse(read())?.token !== token) throw Error('登录状态已变化');
        return data;
      };
      try {
        return channel === 'folder-run'
          ? await fn(owner, args[0], args[1], turn)
          : await fn(owner, ...args);
      } catch (error) {
        tasks.audit(owner, '', '操作中止', channel + ' ' + error.message);
        throw error;
      }
    });
  }
  bind('screen-once', async (owner) => {
    if (
      !(await ui.ask(
        '截取主显示器当前画面？',
        'Bluejay 将短暂隐藏。只截取一帧，预览后由你决定是否上传。请先隐藏敏感窗口。',
      ))
    )
      return;
    const primary = require('electron').screen.getPrimaryDisplay();
    win.hide();
    try {
      await new Promise((done) => setTimeout(done, 450));
      const sources = await desktopCapturer.getSources({
        types: ['screen'],
        thumbnailSize: { width: 1920, height: 1200 },
      });
      const source =
        sources.find((s) => s.display_id === String(primary.id)) ||
        (sources.length === 1 ? sources[0] : null);
      if (!source || source.thumbnail.isEmpty()) throw Error('系统未允许截屏，请选择截图文件');
      tasks.audit(owner, '', '主屏幕单帧预览', '未自动上传');
      return source.thumbnail.toDataURL();
    } finally {
      if (!win.isDestroyed()) win.show();
    }
  });
  bind('note-create', async (owner, text) => {
    if (typeof text !== 'string' || !text.trim() || text.length > 100000)
      throw Error('请输入有效文本');
    const folder = (
      await dialog.showOpenDialog(win, {
        title: '选择新建文本的目录，保存后用记事本打开',
        properties: ['openDirectory'],
      })
    ).filePaths[0];
    if (!folder) return;
    const grant = workspace.grant(owner, folder);
    try {
      const file = output(workspace.root(owner, grant.id), text);
      tasks.audit(owner, grant.id, '新建记事本文本', file);
      await new Promise((resolve, reject) => {
        const proc = spawn('C:\\Windows\\System32\\notepad.exe', [file], {
          shell: false,
          stdio: 'ignore',
        });
        proc.once('error', reject).once('spawn', () => {
          proc.unref();
          resolve();
        });
      });
      return file;
    } finally {
      workspace.revoke(owner, grant.id);
    }
  });
  bind('tasks-list', (owner) => tasks.list(owner));
  bind('tasks-restore', async (owner, snapshot) => {
    const root = await ui.select();
    if (root) return tasks.create(owner, root, snapshot.title, snapshot);
  });
  bind('folder-select', async (owner) => {
    const chosen = await dialog.showOpenDialog(win, {
      title: '选择工作目录（本机、映射盘或 UNC 共享的具体子目录）',
      properties: ['openDirectory'],
    });
    const folder = chosen.filePaths[0];
    if (!folder) return;
    const { response } = await dialog.showMessageBox(win, {
      message: '此会话允许在哪个位置新建文本？',
      detail: folder + '\n仅新建，不覆盖。仅在本次授权有效期间使用。',
      buttons: ['只读', '仅 _agent_output', '工作目录优先', '取消'],
      defaultId: 1,
      cancelId: 3,
    });
    if (response === 3) return;
    const choice = await dialog.showMessageBox(win, {
      message: '普通发送时是否使用本机目录？',
      detail: folder + '\n默认不读取。选择读取后会使用独立内网会话并按前一步授权保存结果。自动读取可将目录列表及文本发送至内网模型，请先排除敏感文件。',
      buttons: ['不读取', '逐次确认', '仅本会话自动读取', '取消'],
      defaultId: 0, cancelId: 3,
    });
    if (choice.response === 3) return;
    if (owner !== activeOwner()) throw Error('账号已变化');
    return workspace.grant(owner, folder, ['readonly', 'output', 'direct'][response],
      ['off','ask','session'][choice.response]);
  });
  bind('folder-backup', async (owner, id) => {
    workspace.root(owner, id);
    const grant = workspace.roots.get(id);
    if (grant.mode === 'readonly') throw Error('当前目录只读');
    const { filePaths } = await dialog.showOpenDialog(win, {
      title: '选择主目录不可写时允许自动保存的本机备用目录',
      properties: ['openDirectory'],
    });
    if (!filePaths[0]) return;
    workspace.root(owner, id);
    if (
      /^\\\\/.test(filePaths[0]) ||
      path.parse(filePaths[0]).root.toLowerCase() !==
        path.parse(app.getPath('home')).root.toLowerCase()
    )
      throw Error('请选择本机用户主目录所在磁盘');
    if (grant.backup) workspace.revoke(owner, grant.backup);
    const backup = workspace.grant(owner, filePaths[0], 'backup');
    grant.backup = backup.id;
    return backup.root;
  });
  bind('folder-clear', (owner, id) => workspace.revoke(owner, id));
  bind('folder-run', (owner, id, request, turn) => workspace.run(owner, id, request, ui, turn));
  bind('folder-attach', async (owner, id) => {
    const root = workspace.root(owner, id);
    const chosen = await dialog.showOpenDialog(win, {
      title: '选择上传至内网会话的附件（最大 16 MB）',
      defaultPath: root,
      properties: ['openFile'],
    });
    const file = chosen.filePaths[0];
    if (!file) return;
    const bytes = readFile(workspace.root(owner, id), path.relative(root, file), 16 * 1024 * 1024);
    tasks.audit(owner, id, '选择会话附件', path.basename(file));
    return { name: path.basename(file), bytes: new Uint8Array(bytes) };
  });
  bind('folder-save', async (owner, id, text) => {
    const grant = workspace.roots.get(id);
    if (grant?.owner !== owner || grant.mode === 'readonly') throw Error('未授权写入');
    if (!(await ui.ask('按当前授权另存回复为新文本文件？', grant.root))) return;
    const { file, reason } = workspace.save(owner, id, text);
    return reason ? file + '（降级保存：' + reason + '）' : file;
  });
  bind('folder-task', async (owner, id, title) => {
    if (workspace.roots.get(id)?.mode === 'readonly') throw Error('当前目录只读');
    if (await ui.ask('在工作目录中创建 Git 工作树？', workspace.root(owner, id)))
      return tasks.create(owner, workspace.root(owner, id), title);
  });
  bind('tasks-create', async (owner, title) => {
    const root = await ui.select();
    if (root) return tasks.create(owner, root, title);
  });
  bind('tasks-action', (owner, id, op) => tasks.run(owner, id, op, ui));
  await win.loadURL(server + '/chat/');
}
if (!app.requestSingleInstanceLock()) app.quit();
else
  app
    .whenReady()
    .then(start)
    .catch((err) => {
      dialog.showErrorBox('Bluejay', err.message);
      app.quit();
    });
app.on('window-all-closed', () => app.quit());
