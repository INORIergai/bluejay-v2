const fs = require('node:fs');
const path = require('node:path');
const { randomUUID } = require('node:crypto');
// Keep Git worktree restrictions separate from authorized directory access.
function canonical(value, allowMappedDrive = false) {
  const absolute = path.resolve(value);
  requireSafe(!/^\\\\(?:[?.]|wsl\$|wsl\.localhost)\\/i.test(absolute));
  const real = fs.realpathSync.native(absolute);
  if (allowMappedDrive && /^[a-z]:\\/i.test(absolute) && real.startsWith('\\\\')) {
    // Only translate the drive at selection time. Pin the verified UNC path
    // so remapping the drive cannot redirect an existing grant.
    const drive = path.parse(absolute).root;
    const base = fs.realpathSync.native(drive);
    requireSafe(base.startsWith('\\\\'));
    const expected = path.join(base, path.relative(drive, absolute));
    requireSafe(path.relative(expected, real) === '');
    return canonical(expected);
  }
  requireSafe(path.relative(absolute, real) === '');
  return real;
}

function requireSafe(ok, message = '拒绝访问授权目录以外的内容') {
  if (!ok) throw Error(message);
}
function entry(root, relative) {
  requireSafe(typeof relative === 'string' && relative.length <= 512);
  let p = canonical(root);
  if (relative === '.') return p;
  for (const piece of relative.split(/[\\/]/)) {
    requireSafe(
      piece && !/^[.]|[. ]$|[:*?"<>|\x00-\x1f]|^(con|aux|prn|nul|com\d|lpt\d)(\.|$)/i.test(piece),
    );
    const child = path.resolve(p, piece);
    requireSafe(path.dirname(child) === p && !fs.lstatSync(child).isSymbolicLink());
    p = canonical(child);
  }
  return p;
}
function readFile(root, relative, max) {
  const p = entry(root, relative);
  const stat = fs.statSync(p);
  requireSafe(
    stat.isFile() && stat.nlink === 1 && stat.size > 0 && stat.size <= max,
    '只支持大小限制内的非空普通文件，禁止硬链接',
  );
  const fd = fs.openSync(p, 'r');
  try {
    const after = fs.fstatSync(fd);
    requireSafe(
      after.ino === stat.ino &&
        after.dev === stat.dev &&
        after.nlink === 1 &&
        after.size === stat.size,
    );
    const data = Buffer.alloc(stat.size);
    requireSafe(fs.readSync(fd, data, 0, data.length, 0) === data.length);
    return data;
  } finally {
    fs.closeSync(fd);
  }
}
function validate(text, name) {
  requireSafe(
    typeof text === 'string' && text.trim() && Buffer.byteLength(text) <= 1000000,
    '回复为空或超过 1 MB',
  );
  requireSafe(
    typeof name === 'string' &&
      name.length <= 120 &&
      !/^[. ]|[\\/:*?"<>|\x00-\x1f]|^(con|aux|prn|nul|com\d|lpt\d)([ .]|$)/i.test(name) &&
      /\.(txt|md)$/i.test(name),
    '只允许新建单个 txt 或 md 文件',
  );
}
function saveNew(dir, name, text) {
  for (let i = 0; i < 100; i++) {
    const file = path.resolve(dir, i ? name.replace(/\.[^.]+$/, ' (' + i + ')$&') : name);
    requireSafe(path.dirname(file) === dir);
    let fd;
    try {
      fd = fs.openSync(file, 'wx', 0o600);
    } catch (e) {
      if (e.code === 'EEXIST') continue;
      throw e;
    }
    try {
      try {
        fs.writeFileSync(fd, text);
        fs.fsyncSync(fd);
        requireSafe(fs.fstatSync(fd).size === Buffer.byteLength(text));
      } finally {
        fs.closeSync(fd);
      }
      requireSafe(canonical(file) === file);
    } catch {
      throw Error('写入结果未确认，请检查文件后再试：' + file);
    }
    return file;
  }
  throw Error('同名文件过多，请更换文件名');
}
function output(root, text, name = 'Bluejay-' + randomUUID() + '.txt') {
  validate(text, name);
  const dir = path.resolve(canonical(root), '_agent_output');
  if (!fs.existsSync(dir)) fs.mkdirSync(dir);
  return saveNew(entry(root, '_agent_output'), name, text);
}
class Workspace {
  constructor(tasks) {
    this.tasks = tasks;
    this.roots = new Map();
    this.running = new Map();
  }
  reset() {
    for (const c of this.running.values()) c.abort();
    this.roots.clear();
  }
  grant(owner, folder, mode = 'output', read = 'off') {
    requireSafe(['off', 'ask', 'session'].includes(read));
    requireSafe(['output', 'direct', 'readonly', 'backup'].includes(mode));
    const selected = path.resolve(folder);
    requireSafe(path.dirname(selected) !== selected, '请选择磁盘或共享中的具体子目录');
    const root = canonical(selected, mode !== 'backup');
    requireSafe(mode !== 'backup' || !root.startsWith('\\\\'), '备用目录必须位于本机');
    const stat = fs.statSync(root, { bigint: true });
    requireSafe(stat.isDirectory() && path.dirname(root) !== root, '请选择具体工作目录');
    const id = randomUUID();
    this.roots.set(id, { owner, root, mode, read, ino: stat.ino, dev: stat.dev });
    this.tasks.audit(owner, id, '授权工作目录', JSON.stringify({ root, mode, read }));
    return { id, root, mode, read };
  }
  root(owner, id) {
    const grant = this.roots.get(id);
    requireSafe(grant && grant.owner === owner, '工作目录授权已失效，请重新选择');
    const stat = fs.statSync(canonical(grant.root), { bigint: true });
    requireSafe(stat.ino === grant.ino && stat.dev === grant.dev, '工作目录已变化，请重新授权');
    return grant.root;
  }
  revoke(owner, id) {
    requireSafe(this.roots.get(id)?.owner === owner);
    this.running.get(id)?.abort();
    this.roots.delete(this.roots.get(id).backup);
    this.roots.delete(id);
    this.tasks.audit(owner, id, '撤销工作目录', '');
  }
  save(owner, id, text, name = 'Bluejay-' + randomUUID() + '.txt') {
    const grant = this.roots.get(id);
    requireSafe(
      grant?.owner === owner && ['output', 'direct'].includes(grant.mode),
      '目录未获写入授权',
    );
    validate(text, name);
    const choices = [];
    if (grant.mode === 'direct') choices.push(() => saveNew(this.root(owner, id), name, text));
    choices.push(() => output(this.root(owner, id), text, name));
    if (grant.backup) choices.push(() => saveNew(this.root(owner, grant.backup), name, text));
    let reason = '';
    for (const write of choices) {
      let file;
      try {
        file = write();
      } catch (e) {
        if (
          ![
            'EACCES',
            'EPERM',
            'EROFS',
            'ENOENT',
            'ENOSPC',
            'ENETUNREACH',
            'ENOTCONN',
            'ENODEV',
            'EHOSTUNREACH',
          ].includes(e.code)
        )
          throw e;
        reason = e.code;
        continue;
      }
      this.tasks.audit(owner, id, reason ? '降级保存 ' + reason : '保存回复', file);
      return { file, reason };
    }
    throw Error('所有已授权目录均不可用，未保存：' + reason);
  }
  cancel(owner, id) {
    requireSafe(this.roots.get(id)?.owner === owner);
    this.running.get(id)?.abort();
  }
  async run(owner, id, request, ui, turn) {
    this.root(owner, id);
    const grant = this.roots.get(id);
    const ordinary = request.ordinary === true;
    requireSafe(!ordinary || grant.read !== 'off', '本次授权不允许普通发送读取目录');
    requireSafe(!grant.agent || grant.agent === request.agent, '员工已变更，请重新授权目录');
    const { prompt, agent, model } = request;
    requireSafe(
      typeof prompt === 'string' &&
        prompt.trim() &&
        prompt.length <= 12000 &&
        typeof agent === 'string' &&
        agent.length > 0 &&
        agent.length <= 200,
      '请输入请求并选择数字员工',
    );
    requireSafe(!this.running.has(id), '目录任务正在执行');
    const controller = new AbortController();
    this.running.set(id, controller);
    const root = () => {
      controller.signal.throwIfAborted();
      return this.root(owner, id);
    };
    let sid = grant.sid;
    let message = prompt;
    const observations = [];
    try {
      requireSafe(
        ordinary || await ui.ask(
          '启动目录助手？',
          root() +
            '\n使用独立内网会话。' + (grant.read === 'session' ? '本会话自动读取。' : '每次读取前会询问。') + '按授权保存新文件，只读时不保存。\n\n' +
            prompt.slice(0, 500),
        ),
        '已取消',
      );
      for (let step = 0; step <= 4; step++) {
        root();
        this.tasks.audit(owner, id, '目录助手请求', JSON.stringify({ sid, step, agent }));
        const res = await turn(
          {
            agent_id: agent,
            model_config_id: model || undefined,
            session_id: sid,
            message,
            local_folder_assistant: true,
            folder_prompt: prompt,
            client_turn_id: 'turn_' + randomUUID(),
            channel: 'web',
          },
          controller.signal,
        );
        controller.signal.throwIfAborted();
        requireSafe(this.roots.get(id)?.owner === owner, '授权失效');
        requireSafe(
          !res.runtime_error_code &&
            typeof res.reply === 'string' &&
            /^session_[\w-]+$/.test(res.session_id) &&
            (!sid || res.session_id === sid),
          '服务端没有返回有效的任务结果',
        );
        sid = res.session_id;
        grant.sid = sid;
        grant.agent = agent;
        const reply = res.reply.trim();
        this.tasks.audit(owner, id, '目录助手回复', JSON.stringify({ sid, length: reply.length }));
        let call;
        try {
          call = JSON.parse(reply.replace(/^```json\s*|\s*```$/g, ''));
        } catch {
          // A truncated or mixed tool response is not a completed text result.
          requireSafe(!/["']tool["']\s*:/.test(reply), '目录指令格式错误，未保存文件');
        }
        if (!call || typeof call !== 'object' || !Object.hasOwn(call, 'tool')) {
          requireSafe(
            reply && !(Array.isArray(call) && call.some((item) => item?.tool)),
            '目录助手未返回有效正文，未保存文件',
          );
          if (this.roots.get(id).mode === 'readonly') return { sid, reply, file: '' };
          return { sid, reply, ...this.save(owner, id, reply) };
        }
        if (call.tool === 'write') {
          requireSafe(this.roots.get(id).mode !== 'readonly', '目录只读，未保存');
          const name = typeof call.path === 'string' ? call.path.replace(/^_agent_output[\\/]/, '') : '';
          return { sid, reply: call.content, ...this.save(owner, id, call.content, name) };
        }
        requireSafe(
          step < 4 && ['list', 'read'].includes(call.tool),
          '超出工具范围或已达到四次读取上限',
        );
        const p = entry(root(), call.path);
        const list = call.tool === 'list';
        requireSafe(
          list || /\.(txt|md|csv|tsv|js|jsx|ts|tsx|css|py|java|go|rs|html|c|cpp|h|sql)$/i.test(p),
          '仅允许读取受支持的文本文件',
        );
        requireSafe(
          grant.read === 'session' || await ui.ask(
            list ? '向内网会话发送目录名称列表？' : '向内网会话发送该文件全文？',
            p + '\n请确认不含凭证或敏感数据。',
          ),
          '用户拒绝读取',
        );
        root();
        const data = list
          ? fs
              .readdirSync(entry(root(), call.path), { withFileTypes: true })
              .filter((x) => !x.name.startsWith('.') && (x.isFile() || x.isDirectory()))
              .slice(0, 100)
              .map((x) => x.name + (x.isDirectory() ? '/' : ''))
          : new TextDecoder('utf-8', { fatal: true }).decode(readFile(root(), call.path, 48000));
        this.tasks.audit(owner, id, call.tool, JSON.stringify({ sid, path: call.path }));
        observations.push({ path: call.path, data });
        message = JSON.stringify({ prompt, observations });
      }
    } catch (e) {
      this.tasks.audit(owner, id, '目录任务中止', JSON.stringify({ sid, reason: e.message }));
      if (controller.signal.aborted) throw Error('目录任务已取消');
      if (e.name === 'TimeoutError')
        throw Error('目录任务超时，未确认保存。目录授权保留，请核对后重试');
      throw e;
    } finally {
      this.running.delete(id);
    }
  }
}
module.exports = { Workspace, entry, readFile, output };
