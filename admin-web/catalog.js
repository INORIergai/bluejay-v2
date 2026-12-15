'use strict';
let token = '';
const $ = (id) => document.getElementById(id);
const note = (msg) => ($('status').textContent = msg);
const split = (v) =>
  v
    .split(/[,，]/)
    .map((x) => x.trim())
    .filter(Boolean);
const add = (el, tag, text = '') => {
  const n = document.createElement(tag);
  n.textContent = text;
  el.append(n);
  return n;
};
async function api(path, body, method = 'POST') {
  const login = path === '/api/auth/login';
  const res = await fetch(login ? path : '/api/bluejay/catalog' + path, {
    redirect: 'error',
    cache: 'no-store',
    method: body ? method : 'GET',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: 'Bearer ' + token } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json();
  if (!res.ok) throw Error(typeof data.detail === 'string' ? data.detail : '请检查输入与账号权限');
  return data;
}
function submit(form, fn) {
  form.onsubmit = async (e) => {
    e.preventDefault();
    const button = form.querySelector('button');
    button.disabled = true;
    note('处理中…');
    try {
      await fn(Object.fromEntries(new FormData(form)));
      note('操作完成');
    } catch (error) {
      note(error.message);
    } finally {
      button.disabled = false;
    }
  };
}
const tags = { ready: '就绪', pending: '待补齐', blocked: '已阻止' };
async function load() {
  const data = await api('/admin');
  const mount=await api('/delivery');
  $('mounts').replaceChildren(new Option('默认服务端交付目录',''));
  for(const name of mount.mounts)$('mounts').add(new Option(name,name));
  $('mounts').value=mount.name;
  $('access').hidden = true;
  $('console').hidden = false;
  for (const id of ['spaces', 'presets', 'grants', 'apps', 'audit', 'stats'])
    $(id).replaceChildren();
  $('presets').add(new Option('使用地址或配置', ''));
  for (const space of data.spaces)
    for (const id of ['spaces', 'presets']) $(id).add(new Option(space, space));
  for (const g of data.grants)
    add($('grants'), 'div', g.subject + ' · ' + (g.allow ? '允许' : '排除'));
  for (const a of data.apps) {
    const box = add($('apps'), 'article');
    add(box, 'b', a.name);
    add(
      box,
      'small',
      [a.space, tags[a.state], a.policy.public ? '公共' : '个人', a.id].join(' · '),
    );
    if(a.issue)add(box,'p',a.issue);
    if (a.state !== 'ready') {
      const retry = add(box, 'form');
      Object.assign(add(retry, 'input'), {
        name: 'remote',
        placeholder: '已补齐的远端应用 ID（可选）',
      });
      add(retry, 'button', '重新验证并继续');
      submit(retry, async (v) => {
        await api('/imports/' + a.id + '/resume', v);
        await load();
      });
    }
    const f = add(box, 'form');
    for (const [key, title] of Object.entries({
      enabled: '启用',
      employee: '独立员工',
      skill: '挂载技能',
      auto: '自动调度',
      confirm: '运行前确认',
    })) {
      const label = add(f, 'label');
      Object.assign(add(label, 'input'), { type: 'checkbox', checked: a.policy[key], name: key });
      label.append(title);
    }
    if (a.policy.public)
      Object.assign(add(f, 'input'), {
        value: a.policy.audience.join(','),
        name: 'audience',
        placeholder: 'dept:部门,user:工号',
        required: true,
      });
    Object.assign(add(f, 'input'), {
      value: a.policy.agents.join(','),
      name: 'agents',
      placeholder: '限定员工 ID，逗号分隔',
    });
    add(f, 'button', '保存策略');
    submit(f, async (v) => {
      const policy = { ...a.policy, agents: split(v.agents), audience: split(v.audience || '') };
      for (const k of ['enabled', 'employee', 'skill', 'auto', 'confirm']) policy[k] = !!v[k];
      await api('/apps/' + a.id, policy, 'PUT');
      await load();
    });
  }
  for (const s of data.stats) {
    const label = data.apps.find((a) => a.id === s.app)?.name || s.app;
    add(
      $('stats'),
      'article',
      label +
        ' · ' +
        (s.department || '未分部门') +
        '　' +
        s.total +
        ' 次　成功率 ' +
        Math.round((100 * (s.status.success || 0)) / s.total) +
        '%　平均 ' +
        Math.round(s.elapsed / s.total) +
        ' ms　' +
        JSON.stringify(s.status) +
        '　' +
        Object.keys(s.errors).join('、'),
    );
  }
  for (const a of data.audit)
    add(
      $('audit'),
      'div',
      [new Date(a.at * 1000).toLocaleString(), a.actor_id, a.resource, a.event].join(' · '),
    );
}
submit($('login'), async (v) => {
  $('login').reset();
  const session = await api('/api/auth/login', v);
  if (!session.token || session.user?.role !== 'admin') throw Error('需要有效的管理员账号');
  token = session.token;
  await load();
});
$('exit').onclick = () => {
  token = '';
  location.reload();
};
$('refresh').onclick = () =>
  load()
    .then(() => note(''))
    .catch((e) => note(e.message));
submit($('mount'),async v=>{await api('/delivery',v,'PUT');await load()});
submit($('grant'), async (v) => {
  await api(
    '/grants',
    { subject: v.kind + ':' + v.subject.trim(), allow: JSON.parse(v.mode) },
    'PUT',
  );
  await load();
});
submit($('discover'), async ({ file, ...values }) => {
  $('tools').replaceChildren();
  if (file.size > 16384) throw Error('配置文件不能超过 16 KB');
  const data = await api('/discover', file.size ? JSON.parse(await file.text()) : values);
  add(
    $('tools'),
    'p',
    data.space + ' · 可连接 · ' + new Date(data.checked * 1000).toLocaleString(),
  );
  for (const tool of data.tools) {
    const d = add($('tools'), 'details');
    add(d, 'summary', tool.name + (tool.allowed ? ' · 允许接入' : ' · 未授予只读权限'));
    add(d, 'pre', JSON.stringify(tool.params, null, 2));
    if (tool.allowed)
      add(d, 'button', '选择此工具').onclick = () => {
        $('spaces').value = data.space;
        $('create').elements.tool.value = tool.name;
        $('create').elements.file.value = '';
        $('create').elements.audience.focus();
      };
  }
});
let requestId = crypto.randomUUID();
$('create').oninput = () => (requestId = crypto.randomUUID());
submit($('create'), async (v) => {
  if (v.file.size > 524288) throw Error('文件不能超过 512 KB');
  await api('/imports', {
    request_id: requestId,
    space: v.space,
    dsl: await v.file.text(),
    tool: v.tool.trim(),
    policy: { public: true, audience: split(v.audience) },
  });
  $('create').reset();
  requestId = crypto.randomUUID();
  await load();
});
