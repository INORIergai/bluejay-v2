const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { Workspace, output, readFile, entry } = require('./workspace.cjs');
const { Tasks } = require('./tasks.cjs');

function setup(t) {
  const folder = fs.mkdtempSync(path.join(__dirname, '工作目录 '));
  const tasks = new Tasks(':memory:');
  const w = new Workspace(tasks);
  const { id } = w.grant('a', folder);
  fs.writeFileSync(path.join(folder, 'hello.md'), 'example');
  t.after(() => {
    tasks.db.close();
    fs.rmSync(folder, { recursive: true, force: true });
  });
  return { w, id, folder, tasks };
}
test('grants are bound to owner and can be revoked', (t) => {
  const { w, id, folder } = setup(t);
  assert.throws(() => w.root('b', id));
  assert.throws(() => w.revoke('b', id));
  assert.equal(w.root('a', id), folder);
  w.revoke('a', id);
  assert.throws(() => w.root('a', id));
});
test('path, device, hardlink, junction and output protections', (t) => {
  const { folder } = setup(t);
  for (const p of [
    '../file',
    'C:\\Windows',
    'file.txt:stream',
    '.git/config',
    'NUL.txt',
    '\\\\remote\\share',
    'folder.\\file',
  ])
    assert.throws(() => entry(folder, p));
  fs.linkSync(path.join(folder, 'hello.md'), path.join(folder, 'copy.md'));
  assert.throws(() => readFile(folder, 'copy.md', 999));
  fs.symlinkSync(path.dirname(folder), path.join(folder, '_agent_output'), 'junction');
  assert.throws(() => output(folder, 'test'));
});
test('independent results never overwrite existing files', (t) => {
  const { folder } = setup(t);
  const a = output(folder, 'a'),
    b = output(folder, 'b');
  assert.notEqual(a, b);
  assert.equal(fs.readFileSync(a, 'utf8'), 'a');
  assert.equal(path.dirname(b), path.join(folder, '_agent_output'));
});
const request = { agent: 'test', prompt: 'summary' };
const response = (reply) => ({ reply, session_id: 'session_test' });
const yes = { ask: async () => true };
test('local agent reads only approved data, server receives no absolute path', async (t) => {
  const { w, id, folder } = setup(t);
  let n = 0;
  const result = await w.run('a', id, request, yes, async (body) => {
    assert.ok(!body.message.includes(folder));
    n++;
    if (n === 1) return response('{"tool":"list","path":"."}');
    if (n === 2) {
      assert.match(body.message, /hello.md/);
      return response('{"tool":"read","path":"hello.md"}');
    }
    assert.match(body.message, /example/);
    return response('ok');
  });
  assert.equal(fs.readFileSync(result.file, 'utf8'), 'ok');
});
test('refusal, unknown tools, loop bound and logout stop the task', async (t) => {
  const { w, id, folder } = setup(t);
  const list = async () => response('{"tool":"list","path":"."}');
  let first = true;
  await assert.rejects(
    w.run(
      'a',
      id,
      request,
      {
        ask: async () => {
          const ok = first;
          first = false;
          return ok;
        },
      },
      list,
    ),
    /拒绝/,
  );
  await assert.rejects(
    w.run('a', id, request, yes, async () => response('{"tool":"shell"}')),
    /范围/,
  );
  await assert.rejects(w.run('a', id, request, yes, list), /上限/);
  await assert.rejects(
    w.run('a', id, request, yes, async () => {
      w.reset();
      return response('stale');
    }),
  );
  assert.ok(!fs.existsSync(path.join(folder, '_agent_output')));
});
