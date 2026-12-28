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
test('mapped drive grants pin the exact UNC subtree', { skip: process.platform !== 'win32' }, (t) => {
  const w = new Workspace({ audit() {} });
  const base = '\\\\server\\share\\employee';
  const target = base + '\\download';
  const paths = new Map([
    ['M:\\', base],
    ['M:\\download', target],
    ['M:\\redirect', '\\\\other\\share\\employee\\redirect'],
    ['M:\\link', base + '\\elsewhere\\link'],
  ]);
  t.mock.method(fs.realpathSync, 'native', (p) => paths.get(p) ?? p);
  t.mock.method(fs, 'statSync', () => ({ isDirectory: () => true, ino: 1n, dev: 2n }));
  for (const p of ['M:\\', '\\\\server\\share', '\\\\server\\share\\', 'M:\\redirect', 'M:\\link'])
    assert.throws(() => w.grant('a', p));
  assert.throws(() => w.grant('a', 'M:\\download', 'backup'));
  const { id } = w.grant('a', 'M:\\download');
  paths.set('M:\\', '\\\\other\\share');
  assert.equal(w.root('a', id), target);
  assert.equal(w.grant('a', target).root, target);
  paths.set(target, '\\\\other\\share\\download');
  assert.throws(() => w.root('a', id));
});

test('timeout after a read never saves or retries and keeps the grant', async (t) => {
  const { w, id, folder } = setup(t);
  let turns = 0;
  await assert.rejects(w.run('a', id, request, yes, async () => {
    if (++turns === 1) return response('{"tool":"read","path":"hello.md"}');
    throw new DOMException('timeout', 'TimeoutError');
  }), /超时/);
  assert.equal(turns, 2);
  assert.equal(w.root('a', id), fs.realpathSync.native(folder));
  assert.ok(!w.running.has(id));
  assert.ok(!fs.existsSync(path.join(folder, '_agent_output')));
});

test('incomplete or batched tool replies never become saved text', async (t) => {
  const { w, id, folder } = setup(t);
  for (const reply of ['{"tool":"write","path":', '[{"tool":"write"}]', '   ']) {
    await assert.rejects(w.run('a', id, request, yes, async () => response(reply)), /目录/);
  }
  assert.ok(!fs.existsSync(path.join(folder, '_agent_output')));
});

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
test('folder assistant accepts only one exact output prefix', async (t) => {
  const { w, folder } = setup(t);
  const { id } = w.grant('a', folder, 'output');
  const run = (name) => w.run('a', id, request, yes, async () =>
    response(JSON.stringify({ tool: 'write', path: name, content: 'ok' })));
  for (const name of ['_agent_output/../x.md', '_agent_output//x.md', 'other/x.md', '_agent_output/sub/x.md'])
    await assert.rejects(run(name));
  for (const name of ['_agent_output/a.md', '_agent_output\\b.md'])
    assert.equal(path.dirname((await run(name)).file), path.join(folder, '_agent_output'));
});
test('explicit writes, read-only, collisions, backup and protocol', async (t) => {
  const { w, folder } = setup(t);
  const { id } = w.grant('a', folder, 'direct');
  const run = () =>
    w.run('a', id, request, yes, async (body) => {
      assert.equal(body.local_folder_assistant, true);
      assert.equal(body.message, request.prompt);
      return response(JSON.stringify({ tool: 'write', path: 'hello.md', content: 'new' }));
    });
  assert.equal((await run()).file, path.join(folder, 'hello (1).md'));
  assert.equal(fs.readFileSync(path.join(folder, 'hello.md'), 'utf8'), 'example');
  const backup = fs.mkdtempSync(path.join(folder, 'backup'));
  const b = w.grant('a', backup, 'backup');
  w.roots.get(id).backup = b.id;
  const ro = w.grant('a', folder, 'readonly');
  assert.throws(() => w.save('a', ro.id, 'test'));
  assert.throws(() => w.save('a', id, 'x', '../out.txt'));
  assert.throws(() => w.save('b', id, 'x'));
  const open = fs.openSync;
  const mock = t.mock.method(fs, 'openSync', (p, ...args) => {
    if (path.dirname(p) === folder) throw Object.assign(Error(), { code: 'EACCES' });
    return open(p, ...args);
  });
  assert.equal(path.dirname((await run()).file), path.join(folder, '_agent_output'));
  mock.mock.mockImplementation((p, ...args) => {
    if (path.dirname(p) !== backup) throw Object.assign(Error(), { code: 'EROFS' });
    return open(p, ...args);
  });
  assert.equal(path.dirname((await run()).file), backup);
  w.revoke('a', id);
  assert.throws(() => w.root('a', b.id));
});
test('disconnected primary after model turn still permits the authorized backup', async (t) => {
  const {w,folder}=setup(t);
  const primary=fs.mkdtempSync(path.join(folder,'primary'));
  const {id}=w.grant('a',primary,'direct');
  w.roots.get(id).backup=w.grant('a',folder,'backup').id;
  const done=await w.run('a',id,request,yes,async ()=>{
    fs.rmdirSync(primary);
    return response('complete');
  });
  assert.equal(done.reason,'ENOENT');
  assert.equal(path.dirname(done.file),folder);
  assert.equal(fs.readFileSync(done.file,'utf8'),'complete');
});

test('ordinary turns require an explicit grant and reuse only its session',async t=>{
  const {w,id,folder}=setup(t);
  const req={...request,ordinary:true};
  const never=()=>assert.fail('unexpected action');
  await assert.rejects(w.run('a',id,req,yes,never),/不允许/);
  for(const read of ['ask','session']){
    const key=w.grant('a',folder,'readonly',read).id;
    let asks=0;
    const ui={ask:async()=>{asks++;return true;}};
    const result=await w.run('a',key,req,ui,async body=>{
      if(!body.session_id)return response(JSON.stringify({tool:'read',path:'hello.md'}));
      assert.match(body.message,/example/);
      return response('complete');
    });
    assert.equal(asks,read==='ask'?1:0);
    assert.equal(result.file,'');
    await w.run('a',key,req,ui,async body=>{
      assert.equal(body.session_id,result.sid);
      return response('continued');
    });
    await assert.rejects(w.run('a',key,{...req,agent:'another'},ui,never),/变更/);
    await assert.rejects(w.run('a',key,req,ui,async ()=>{
      w.cancel('a',key);
      return response('late result');
    }),/取消/);
    assert.equal(w.root('a',key),folder);
  }
  assert.ok(!fs.existsSync(path.join(folder,'_agent_output')));
});
