'use strict';
let token = '', tenant = '';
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
  const res = await fetch(path.startsWith('/api/') ? path : '/api/bluejay/catalog' + path, {
    redirect: 'error',
    cache: 'no-store',
    method: body || method === 'DELETE' ? method : 'GET',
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
  const inventory = $('dify-inventory');
  inventory.replaceChildren();
  try {
    const result = await api('/admin/dify-inventory');
    if (result.migration_issue) add(inventory, 'p', result.migration_issue);
    if (!result.apps.length) add(inventory, 'p', '暂无已登记的 Dify 应用');
    for (const app of result.apps) {
      const row = add(inventory, 'article');
      add(row, 'b', app.name || app.agent_id);
      if (app.legacy && result.migration_issue.startsWith('旧绑定与现场应用不一致')) {
        action(row,'备份旧绑定并采用现场应用',async()=>{
          if(!confirm('确认以 '+app.agent_id+' 的现场地址、模式和密钥为准？原绑定将加密备份。'))return;
          await api('/admin/dify-inventory/'+encodeURIComponent(app.agent_id)+'/use-field',{});
          await load();
        });
      }
      const state = { active: '启用', inactive: '停用', unmatched: '员工不匹配' };
      add(row, 'small', [
        app.mode, state[app.employee_status] || '待核对',
        app.legacy ? '关联旧绑定' : '独立绑定', app.agent_id,
      ].join(' · '));
    }
  } catch {
    inventory.replaceChildren();
    add(inventory, 'p', '无法读取绑定，请核对权限及服务版本。');
  }
  if ($('registry').open) await loadRegistry();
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
  tenant = session.user.tenant_id || v.tenant_id;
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

let revision = 0;
const usersPath = '/api/auth/users';
const tenantQuery = () => '?tenant_id=' + encodeURIComponent(tenant);
function action(parent,label,fn){
  const button=add(parent,'button',label);
  button.type='button';
  button.onclick=async()=>{
    button.disabled=true;
    try { await fn(); }
    catch(error){note(error.message);}
    finally {button.disabled=false;}
  };
}
function field(parent,name,value,type='text'){
  const label=add(parent,'label',name+' ');
  const input=add(label,'input');
  input.value=value;
  input.type=type;
  return input;
}
async function showAccount(row){
  const current=++revision;
  const id=encodeURIComponent(row.id);
  const path='/api/bluejay/accounts/'+id;
  const root=$('account');
  root.replaceChildren();
  const policy=await api(path+'/permissions');
  if(current!==revision)return;
  const panel=add(root,'article');
  add(panel,'h3',row.username+' · '+(row.role==='admin'?'管理员':'成员'));
  const info=add(panel,'div');
  info.className='row';
  const display=field(info,'姓名',row.display_name||'');
  const department=field(info,'部门',row.department||'');
  action(info,'保存资料',async()=>{
    const updated=await api(usersPath+'/'+id,{tenant_id:tenant,display_name:display.value,department:department.value},'PUT');
    await showAccount(updated);
    $('matches').replaceChildren();
    note('账号已更新');
  });
  if(row.role!=='admin')action(info,'删除账号',async()=>{
    if(!confirm('确定删除账号 '+row.username+'？该操作无法撤销。'))return;
    await api(usersPath+'/'+id+tenantQuery(),undefined,'DELETE');
    root.replaceChildren();
    $('matches').replaceChildren();
    note('账号已删除');
  });
  const form=add(panel,'form');
  const password=field(form,'新密码','','password');
  password.name='secret';
  password.autocomplete='new-password';
  password.required=true;
  password.minLength=12;
  password.placeholder='至少 12 位';
  add(form,'button','重置密码');
  submit(form,async({secret})=>{
    form.reset();
    await api(path+'/reset-password',{password:secret});
  });
  add(panel,'h4',policy.month+' UTC · 已用 '+policy.used_tokens+' Token · 计量中 '+policy.running_calls+' 次 · 待核对 '+policy.unknown_calls+' 次');
  const quota=add(panel,'form');
  const limit=field(quota,'月限额（0 表示不限）',policy.token_limit,'number');
  limit.required=true;
  limit.min=0;
  limit.max=Number.MAX_SAFE_INTEGER;
  limit.name='amount';
  add(quota,'button','保存限额');
  if(policy.exempt)add(quota,'small','管理员不受限额约束');
  submit(quota,async({amount})=>{
    await api(path+'/quota',{monthly_token_limit:Number(amount)},'PUT');
    await showAccount(row);
  });
  for(const item of policy.pending){
    const line=add(panel,'form');
    add(line,'small',[item.source,item.started,item.reference].join(' · '));
    const amount=field(line,'核实用量','','number');
    amount.min=0;
    amount.name='tokens';
    amount.required=true;
    add(line,'button','确认补录');
    submit(line,async({tokens})=>{
      await api(path+'/reconcile',{reference:item.reference,tokens:Number(tokens)});
      await showAccount(row);
    });
  }
  const details=add(panel,'details');
  add(details,'summary','隐藏 AI 员工（已隐藏 '+policy.hidden_agent_ids.length+' 个）');
  add(details,'p','勾选后禁止该账号调用。取消勾选仍须满足原有权限。');
  const selected=new Set(policy.hidden_agent_ids);
  for(const agent of policy.agents){
    const label=add(details,'div');
    const box=field(label,agent.name+(agent.is_dify?' · Dify':' '),'','checkbox');
    box.checked=selected.has(agent.id);
    box.onchange=()=>box.checked?selected.add(agent.id):selected.delete(agent.id);
  }
  action(details,'保存显隐',async()=>{
    await api(path+'/visibility',{hidden_agent_ids:[...selected]},'PUT');
    await showAccount(row);
    note('员工显隐已保存');
  });
}
submit($('lookup'),async({q})=>{
  revision++;
  $('account').replaceChildren();
  const root=$('matches');
  root.replaceChildren();
  const needle=q.trim().toLowerCase();
  const rows=(await api(usersPath+tenantQuery())).filter(row=>[row.username,row.display_name,row.department].some(v=>v?.toLowerCase().includes(needle)));
  add(root,'small','匹配 '+rows.length+' 人'+(rows.length>50?'，仅显示前 50 人，请缩小查询范围':''));
  for(const row of rows.slice(0,50))action(root,[row.username,row.display_name,row.department].filter(Boolean).join(' · '),()=>showAccount(row));
});
submit($('new-account'),async({employee,initial,...values})=>{
  $('new-account').reset();
  const row=await api(usersPath,{...values,tenant_id:tenant,username:employee.trim(),password:initial});
  await showAccount(row);
});
submit($('hr'),async({batch,only})=>{
  if(batch.size>8*1024*1024)throw Error('文件不能超过 8 MB');
  const employees=(await batch.text()).trimEnd().split(/\r?\n/).map((line,i)=>{
    const fields=line.split('\t').map(v=>v.trim());
    if(fields.length!==3||!fields.every(Boolean))throw Error('请检查第 '+(i+1)+' 行');
    const [username,display_name,department]=fields;
    return {username,display_name,department};
  });
  const payload={employees,departments_only:Boolean(only)};
  const summary=r=>'新增 '+r.added.length+' 人，更新部门 '+r.updated.length+' 人，跳过 '+r.skipped.length+' 人';
  const preview=summary(await api('/api/bluejay/hr',payload));
  $('hr-result').textContent='预检 · '+preview;
  if(confirm(preview+'。确认执行？')){
    const result=await api('/api/bluejay/hr',{...payload,confirm:true});
    $('hr-result').textContent='已执行 · '+summary(result);
    $('hr').reset();
  }
});

const registryPath='/api/bluejay/dify';
let editing;
function selectApp(app){
  const form=$('register-app');
  form.reset();
  editing=app;
  const fields=form.elements;
  for(const key of ['name','server','mode','operation'])if(app)fields.namedItem(key).value=app[key];
  fields.audience.value=app?.audience.join(',')||'';
  fields.enabled.checked=app?.enabled??true;
  fields.scopes.value=JSON.stringify(app?.scopes||{});
  fields.access.value=app?.operation?'scoped':'shared';
  fields.access.onchange=()=>{$('restricted').hidden=fields.access.value==='shared'};
  fields.access.onchange();
  form.querySelector('button').textContent=app?'更新 '+app.name:'创建应用';
}
async function loadRegistry(){
  const {apps,servers}=await api(registryPath+'/registry');
  const list=$('registered-apps');
  list.replaceChildren();
  $('app-server').replaceChildren(new Option('选择已登记的服务',''));
  for(const server of servers)$('app-server').add(new Option(server.name+' · '+server.endpoint,server.id));
  action(list,'新增应用',()=>selectApp());
  for(const app of apps)action(list,app.name+' · '+app.endpoint+' · '+app.agent_id.slice(-6)+(app.enabled?'':'（停用）'),()=>selectApp(app));
  selectApp();
}
$('registry').ontoggle=()=>{
  if($('registry').open)loadRegistry().catch(e=>note(e.message));
};
submit($('register-server'),async body=>{
  await api(registryPath+'/servers',body);
  $('register-server').reset();
  await loadRegistry();
});
submit($('register-app'),async({access,enabled,audience,operation,scopes,...rest})=>{
  const scoped=access==='scoped';
  if(scoped&&!operation.trim())throw Error('需要登记的只读操作');
  if(editing?.operation&&!scoped&&!confirm('切换后获准使用此应用的员工将共享相同查询范围。确认切换？'))return;
  const payload={...rest,enabled:Boolean(enabled),audience:split(audience),operation:scoped?operation.trim():'',
    scopes:scoped?JSON.parse(scopes):{},revision:editing?.revision||0};
  $('register-app').elements.api_key.value='';
  await api(registryPath+'/apps'+(editing?'/'+encodeURIComponent(editing.agent_id):''),payload,editing?'PUT':'POST');
  await load();
});
