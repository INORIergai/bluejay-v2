const fs = require('node:fs');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { randomUUID } = require('node:crypto');
const { DatabaseSync } = require('node:sqlite');

function check(ok, reason) {
  if (!ok) throw Error(reason);
}
function canonical(p) {
  const absolute = path.resolve(p);
  check(!absolute.startsWith('\\\\'), '暂不支持 WSL 或网络目录');
  const real = fs.realpathSync.native(absolute);
  check(path.relative(absolute, real) === '', '拒绝链接或重定向目录');
  return real;
}
function child(parent, name) {
  const p = path.resolve(parent, name);
  check(
    path.dirname(p) === parent && !fs.lstatSync(p, { throwIfNoEntry: false })?.isSymbolicLink(),
    '目录越界',
  );
  return p;
}
function git(cwd, ...args) {
  canonical(cwd);
  const env = Object.fromEntries(Object.entries(process.env).filter(([k]) => !/^GIT_/i.test(k)));
  Object.assign(env, {
    GIT_CONFIG_NOSYSTEM: '1',
    GIT_CONFIG_GLOBAL: 'NUL',
    GIT_TERMINAL_PROMPT: '0',
    GIT_OPTIONAL_LOCKS: '0',
  });
  return new Promise((resolve, reject) => {
    const executable = [
      process.env.LOCALAPPDATA && path.isAbsolute(process.env.LOCALAPPDATA) &&
        path.join(process.env.LOCALAPPDATA, 'Programs', 'Git', 'cmd', 'git.exe')
          .split(path.sep)
          .join('/'),
      'C:/Program Files/Git/cmd/git.exe',
    ].find((candidate) => candidate && fs.existsSync(candidate)) ||
      'C:/Program Files/Git/cmd/git.exe';
    const proc = spawn(
      executable,
      [
        '--no-pager',
        '-c',
        'core.hooksPath=NUL',
        '-c',
        'core.fsmonitor=false',
        '-c',
        'core.symlinks=false',
        '-c',
        'credential.helper=',
        '-c',
        'submodule.recurse=false',
        ...args,
      ],
      { cwd, env, shell: false, windowsHide: true, timeout: 60000, stdio: ['ignore', 'pipe', 'pipe'] },
    );
    let data = '',
      large = false;
    proc.stdout.setEncoding('utf8').on('data', (chunk) => {
      if (large) return;
      data += chunk;
      if (data.length > 2_000_000) {
        large = true;
        proc.kill();
      }
    });
    proc.stderr.resume();
    proc.on('error', () => reject(Error('无法启动 Git for Windows')));
    proc.on('close', (code) =>
      code === 0 && !large
        ? resolve(data.trimEnd())
        : reject(Error(large ? '差异过大，请在 IDE 审阅' : 'Git 操作中止，请检查仓库和分支状态')),
    );
  });
}
async function validate(root) {
  canonical(root);
  const meta = canonical(child(root, '.git'));
  check(fs.statSync(meta).isDirectory(), '仅支持独立 Git 仓库');
  for (const name of ['objects', 'refs', 'worktrees', 'index', 'HEAD', 'logs', 'packed-refs']) {
    const p = child(meta, name);
    if (fs.existsSync(p)) canonical(p);
  }
  const config = canonical(child(meta, 'config'));
  const keys = await git(root, 'config', '--file', config, '--no-includes', '--name-only', '--list');
  check(
    !/^(include|filter\.|diff\.|merge\.|extensions\.|core\.(worktree|sshcommand|attributesfile)|submodule\.)/im.test(
      keys,
    ),
    '仓库含不支持的执行或重定向配置',
  );
  check(
    path.relative(root, await git(root, 'rev-parse', '--show-toplevel')) === '',
    '请选择仓库根目录',
  );
  check(
    !(await git(root, 'ls-tree', '--name-only', 'HEAD', '--', '_agent_output')),
    '输出目录不能由 Git 跟踪',
  );
}
const status = (cwd) =>
  git(cwd, 'status', '--porcelain', '--untracked-files=normal', '--ignore-submodules=all');
const branch = (cwd) => git(cwd, 'symbolic-ref', '--short', 'HEAD');
const head = (cwd) => git(cwd, 'rev-parse', 'HEAD');
const diff = (cwd, base) =>
  git(
    cwd,
    '-c',
    'core.quotePath=false',
    'diff',
    '--no-ext-diff',
    '--no-textconv',
    '--ignore-submodules=all',
    base,
    '--',
  );

class Tasks {
  constructor(file) {
    this.db = new DatabaseSync(file);
    this.db.exec(
      'CREATE TABLE IF NOT EXISTS tasks(id TEXT PRIMARY KEY, owner TEXT, body TEXT); CREATE TABLE IF NOT EXISTS events(owner TEXT, id TEXT, at TEXT DEFAULT CURRENT_TIMESTAMP, action TEXT, detail TEXT)',
    );
    this.locks = new Map();
    this.grants = new Set();
  }
  audit(owner, id, action, detail) {
    this.db
      .prepare('INSERT INTO events(owner,id,action,detail) VALUES(?,?,?,?)')
      .run(owner, id, action, detail);
  }
  save(owner, t) {
    this.db
      .prepare(
        'INSERT INTO tasks VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET body=excluded.body WHERE owner=excluded.owner',
      )
      .run(t.id, owner, JSON.stringify(t));
    return t;
  }
  list(owner) {
    return this.db
      .prepare('SELECT body FROM tasks WHERE owner=? ORDER BY rowid DESC')
      .all(owner)
      .map((r) => JSON.parse(r.body));
  }
  async locked(owner, root, id, op, work) {
    const key = root.toLowerCase();
    const previous = this.locks.get(key);
    let release;
    const current = new Promise((done) => {
      release = done;
    });
    this.locks.set(key, current);
    if (previous) await previous;
    try {
      await validate(root);
      this.audit(owner, id, op, '开始');
      const result = await work();
      this.audit(owner, id, op, '完成');
      return result;
    } catch (e) {
      this.audit(owner, id, '拒绝', e.message);
      throw e;
    } finally {
      release();
      if (this.locks.get(key) === current) this.locks.delete(key);
    }
  }
  async create(owner, folder, title, restore) {
    const root = canonical(folder),
      id = randomUUID();
    check(typeof title === 'string' && title.trim() && title.length <= 100, '请输入任务名称');
    return this.locked(owner, root, id, '创建', async () => {
      const base = await head(root),
        target = await branch(root);
      if (restore) {
        check(
          restore.clean &&
            restore.target === target &&
            base === restore.base &&
            /^[a-f0-9]{40}(?:[a-f0-9]{24})?$/.test(restore.tip),
          '需要相同的基线分支和已提交的快照',
        );
        await git(root, 'merge-base', '--is-ancestor', base, restore.tip);
        check(
          (await git(
            root,
            '-c',
            'core.quotePath=false',
            'diff',
            '--no-ext-diff',
            '--no-textconv',
            '--ignore-submodules=all',
            base,
            restore.tip,
            '--',
          )) === restore.patch,
          '本地提交差异与快照不符',
        );
      }
      const out = child(root, '_agent_output');
      if (!fs.existsSync(out)) fs.mkdirSync(out);
      const dir = child(canonical(out), id),
        ref = 'codex/bluejay-' + id;
      check(!fs.existsSync(dir), '工作树已存在');
      await git(root, 'worktree', 'add', '-b', ref, dir, restore?.tip || base);
      this.grants.add(id);
      return this.save(owner, {
        id,
        title,
        root,
        dir,
        ref,
        base,
        target,
        state: '开发中',
        patch: '',
        log: '',
      });
    });
  }
  async run(owner, id, op, ui) {
    const t = this.list(owner).find((row) => row.id === id);
    if (!t || !['review', 'redo', 'merge', 'open', 'status', 'history', 'check'].includes(op)) {
      this.audit(owner, '', '拒绝', '未知任务或操作');
      throw Error('拒绝未知任务或操作');
    }
    check(t.state !== '已合并', '任务已结束');
    if (!this.grants.has(id)) {
      check((await ui.select()) === t.root, '请重新授权原仓库');
      this.grants.add(id);
    }
    return this.locked(owner, t.root, id, op, async () => {
      check(
        JSON.stringify(this.list(owner).find((row) => row.id === id)) === JSON.stringify(t),
        '排队期间任务发生变化，请刷新',
      );
      const { root, dir, base, ref, target } = t;
      check(dir === child(canonical(child(root, '_agent_output')), id), '工作树越界');
      canonical(dir);
      const link = canonical(child(dir, '.git'));
      const meta = canonical(child(canonical(child(child(root, '.git'), 'worktrees')), id));
      check(
        canonical(
          path.resolve(meta, fs.readFileSync(canonical(child(meta, 'commondir')), 'utf8').trim()),
        ) === child(root, '.git'),
        '共享仓库越界',
      );
      check(
        canonical(fs.readFileSync(canonical(child(meta, 'gitdir')), 'utf8').trim()) === link,
        '工作树反向链接异常',
      );
      check(
        fs.readFileSync(link, 'utf8').trim().replaceAll('\\', '/') ===
          'gitdir: ' + meta.replaceAll('\\', '/'),
        '工作树指向异常',
      );
      check(
        (await branch(dir)) === ref &&
          path.relative(dir, await git(dir, 'rev-parse', '--show-toplevel')) === '',
        '工作树分支已变更',
      );
      if (op === 'open') await ui.open(dir);
      else if (op === 'redo') t.state = '需修改';
      else if (op === 'review') {
        t.patch = await diff(dir, base);
        t.tip = await head(dir);
        t.log = await status(dir);
        t.clean = !t.log;
        t.state = t.patch ? '待审阅' : '开发中';
      } else if (op === 'merge') {
        check(!/^(main|master|release(?:\/|$))/i.test(target), '保护分支禁止直接合并');
        check(t.state === '待审阅' && t.patch && t.tip !== base, '请先在 IDE 提交并重新审阅');
        check(await ui.confirm(t), '已取消合并');
        check((await head(root)) === base && (await branch(root)) === target, '目标分支发生变化');
        check(!(await git(root, 'status', '--porcelain', '--untracked-files=no')), '目标工作区有修改');
        check(
          !(await status(dir)) && (await head(dir)) === t.tip && (await diff(dir, base)) === t.patch,
          '存在未提交或未经审阅的修改',
        );
        check(
          !(await git(dir, 'ls-tree', '--name-only', t.tip, '--', '_agent_output')),
          '禁止合并输出目录',
        );
        check(
          !(await git(dir, 'ls-files', '--others', '--directory')),
          '工作树含额外文件，请先自行保留或移出',
        );
        await git(root, 'merge', '--ff-only', '--no-overwrite-ignore', t.tip);
        t.state = '已合并';
        this.save(owner, t);
        try {
          await git(root, 'worktree', 'remove', dir);
          t.log = '已快进合并并移除工作树，保留任务分支';
        } catch {
          t.log = '已合并，工作树未移除，请手动检查';
        }
      } else {
        t.log =
          op === 'status'
            ? await status(dir)
            : op === 'history'
              ? await git(dir, 'log', '-8', '--oneline', '--no-decorate')
              : await git(dir, 'diff', '--check', base, '--');
        this.audit(owner, id, op, t.log);
      }
      return this.save(owner, t);
    });
  }
}
module.exports = { Tasks, canonical };
