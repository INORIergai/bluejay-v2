const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { Tasks } = require('./tasks.cjs');
function fixture(t, target = 'dev') {
  const root = fs.mkdtempSync(path.join(__dirname, 'test repo '));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  const git = (dir, ...args) =>
    execFileSync(
      'git',
      [
        '-c',
        'core.hooksPath=NUL',
        '-c',
        'user.name=Test',
        '-c',
        'user.email=t@example.invalid',
        ...args,
      ],
      { cwd: dir },
    );
  git(root, 'init', '-b', target);
  function commit(dir, text) {
    fs.writeFileSync(path.join(dir, 'a.txt'), text + '\n');
    git(dir, 'add', 'a.txt');
    git(dir, 'commit', '-m', 'change');
  }
  commit(root, 'old');
  const tasks = new Tasks(':memory:');
  return { root, tasks, commit, ui: { select: async () => root, confirm: async () => true } };
}
test('snapshot, reauthorization, isolation, stale review, fast forward', async (t) => {
  const { root, tasks, commit, ui } = fixture(t);
  const { dir, id } = await tasks.create('a', root, '修改');
  assert.deepEqual(tasks.list('b'), []);
  await assert.rejects(tasks.run('b', id, 'review', ui));
  await assert.rejects(tasks.run('a', id, 'shell', ui));
  tasks.grants.clear();
  await assert.rejects(tasks.run('a', id, 'review', { select: async () => '' }));
  commit(dir, 'new');
  assert.match((await tasks.run('a', id, 'review', ui)).patch, /\+new/);
  commit(dir, 'newer');
  await assert.rejects(tasks.run('a', id, 'merge', ui), /未经审阅/);
  await tasks.run('a', id, 'review', ui);
  await tasks.run('a', id, 'merge', ui);
  assert.equal(fs.existsSync(dir), false);
  assert.equal(fs.readFileSync(path.join(root, 'a.txt'), 'utf8').trim(), 'newer');
});
test('protected branch', async (t) => {
  const { root, tasks, ui } = fixture(t, 'main');
  const { id } = await tasks.create('a', root, '修改');
  await assert.rejects(tasks.run('a', id, 'merge', ui), /保护分支/);
});
test('reject junction escape', async (t) => {
  const { root, tasks } = fixture(t);
  fs.symlinkSync(path.dirname(root), path.join(root, '_agent_output'), 'junction');
  await assert.rejects(tasks.create('a', root, '修改'), /越界/);
});
test('restore from matching local commit only and serialize repository operations', async (t) => {
  const { root, tasks, commit, ui } = fixture(t);
  const { dir, id } = await tasks.create('a', root, 'sample');
  commit(dir, 'snapshot');
  const snapshot = await tasks.run('a', id, 'review', ui);
  await assert.rejects(tasks.create('a', root, 'bad', { ...snapshot, patch: 'changed' }), /快照不符/);
  await assert.rejects(tasks.create('a', root, 'bad', { ...snapshot, clean: false }), /基线/);
  const [copy, other] = await Promise.all([
    tasks.create('a', root, 'copy', snapshot),
    tasks.create('a', root, 'second'),
  ]);
  assert.notEqual(copy.dir, other.dir);
  assert.equal(fs.readFileSync(path.join(copy.dir, 'a.txt'), 'utf8').trim(), 'snapshot');
  assert.equal(fs.readFileSync(path.join(other.dir, 'a.txt'), 'utf8').trim(), 'old');
});
