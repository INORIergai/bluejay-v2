import { useState, useEffect } from 'react';
import { request, TENANT_ID } from './api/client';
import { authHeader } from './api/client';
import { APP_BASE } from './lib/app-path';
import { desktop, currentFolder } from './runtime';

type Field = { format?: string; title?: string; type?: string; enum?: string[] };
type Policy = {
  auto: boolean;
  confirm: boolean;
  employee: boolean;
  skill: boolean;
  enabled: boolean;
  agents: string[];
};
type App = {
  id: string;
  name: string;
  space: string;
  state: string;
  issue?: string;
  policy: Policy;
  params: { properties?: Record<string, Field>; required?: string[] };
};
type Catalog = { apps: App[]; owned: App[]; developer: boolean; spaces: string[] };
type Run = {
  id: string;
  app: string;
  status: string;
  answer?: string;
  reason?: string;
  elapsed?: number;
  nodes?: { label: string; status: string }[];
};
const base = '/api/bluejay/catalog';
const field = 'block w-full rounded-lg border px-3 py-2 bg-white';
const action = 'rounded-lg bg-blue-700 px-3 py-2 text-white disabled:opacity-50';
const states: Record<string, string> = {
  success: '已完成',
  running: '运行中',
  unknown: '结果待核对',
  cancelled: '已停止',
  failed: '执行失败',
  ready: '可用',
  pending: '待管理员补齐',
  blocked: '未通过验证',
};
function post<T>(path: string, body: unknown) {
  return request<T>(base + path, { method: 'POST', body: JSON.stringify(body) });
}
export default function ManagedApps({ mention }: { mention?: { name: string; text: string } }) {
  const [agents, setAgents] = useState<{ id: string; name: string }[]>([]);
  const [data, set] = useState<Catalog>();
  const [selected, select] = useState('');
  const [hint, show] = useState('');
  const [busy, wait] = useState(false);
  const [run, result] = useState<Run>();
  const [files, attach] = useState<Record<string, File>>({});
  useEffect(() => attach({}), [selected, mention]);
  const [values, fill] = useState<Record<string, string>>({});
  const [query, ask] = useState('');
  const [recent, history] = useState<Run[]>([]);
  const [requestId, rekey] = useState(() => crypto.getRandomValues(new Uint32Array(4)).join('-'));
  const app = data?.apps.find((a) => a.id === selected);
  const specs = app?.params.properties || {};
  useEffect(() => {
    if (!mention || !data) return;
    const matches = data.apps.filter((a) => a.policy.employee && a.name === mention.name);
    if (matches.length !== 1) {
      select('');
      show('没有唯一匹配的应用员工，请手动选择。');
      return;
    }
    const target = matches[0];
    select(target.id);
    ask(mention.text);
    fill(target.params.properties?.query ? { query: mention.text } : {});
    result(undefined);
    show('请核对应用和参数后运行。');
  }, [mention, !!data]);
  async function refresh() {
    const catalog = await request<Catalog>(base);
    set(catalog);
    select((old) => (catalog.apps.some((a) => a.id === old) ? old : catalog.apps[0]?.id || ''));
    history(await request<Run[]>(base + '/runs'));
  }
  useEffect(() => {
    request<{ id: string; name: string }[]>('/api/chat/agents?tenant_id=' + TENANT_ID)
      .then(setAgents)
      .catch(() => setAgents([]));
    void refresh().catch(() => show('无法读取应用目录，请检查服务端版本。'));
  }, []);
  useEffect(() => {
    if (!busy && run?.status !== 'running') return;
    let alive = true;
    const timer = setInterval(async () => {
      try {
        const rows = await request<Run[]>(base + '/runs');
        if (!alive) return;
        history(rows);
        if (!run && busy && rows[0]?.status === 'running' && rows[0].app === selected) {
          const live = await request<Run>(base + '/runs/' + rows[0].id);
          if (alive) result(live);
        }
        if (run?.status === 'running') {
          const updated = await request<Run>(base + '/runs/' + run.id);
          if (alive) result(updated);
        }
      } catch {
        if (alive) show('运行状态暂不可用，请勿重复提交。');
      }
    }, 2500);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [busy, run?.status, run?.id, selected]);
  async function operate(work: () => Promise<void>) {
    wait(true);
    show('');
    try {
      await work();
    } catch (e) {
      show(e instanceof Error ? e.message : '请求失败，请核对运行记录。');
    } finally {
      wait(false);
    }
  }
  function prefill() {
    const next = { ...values };
    for (const [key, s] of Object.entries(specs)) {
      if (next[key]) continue;
      const match = s.enum?.filter((v) => query.includes(v));
      const label = [key, s.title].find((v) => v && query.includes(v));
      if (match?.length === 1) next[key] = match[0];
      else if (label)
        next[key] = query
          .split(label)
          .pop()!
          .replace(/^[\s:：是为]+/, '')
          .split(/[，,。\n]/)[0];
      else if (key === 'query' || Object.keys(specs).length === 1) next[key] = query;
    }
    fill(next);
    const missing = app?.params.required?.filter((k) => !next[k]?.trim() && !files[k]);
    show(
      missing?.length
        ? '请补充 ' + missing.map((k) => specs[k]?.title || k).join('、')
        : '已预填，请检查参数。',
    );
  }
  function execute(retry = '') {
    if (!app) return;
    const inputs: Record<string, unknown> = {};
    for (const [key, s] of Object.entries(specs)) {
      const v = values[key];
      if (!v?.trim()) continue;
      inputs[key] =
        s.type === 'number' || s.type === 'integer'
          ? Number(v)
          : s.type === 'boolean'
            ? v === 'true'
            : s.type === 'object' || s.type === 'array'
              ? JSON.parse(v)
              : v;
    }
    void operate(async () => {
      result(undefined);
      const attachments: Record<string, string> = {};
      for (const [key, file] of Object.entries(files)) {
        if (file.size > 10485760) throw Error('附件超过 10 MB');
        const form = new FormData();
        form.set('file', file);
        const response = await fetch(
          (import.meta.env.VITE_API_BASE_URL || APP_BASE) + base + '/apps/' + app.id + '/files',
          { method: 'POST', headers: authHeader(), body: form },
        );
        if (!response.ok) throw Error('附件上传未完成，请检查授权和文件类型');
        attachments[key] = (await response.json()).ticket;
      }
      const row = await post<Run>('/apps/' + app.id + '/runs', {
        inputs,
        attachments,
        confirmed: true,
        retry_of: retry,
      });
      result(row);
      await refresh();
    });
  }
  function download(text: string) {
    const el = document.createElement('a');
    el.href = URL.createObjectURL(new Blob([text], { type: 'text/plain;charset=utf-8' }));
    el.download = 'Bluejay-' + run?.id + '.txt';
    el.click();
    setTimeout(() => URL.revokeObjectURL(el.href), 1000);
  }
  const folder = currentFolder(location.pathname.split('/').pop() || 'home');
  return (
    <div className="space-y-3">
      <div className="flex items-center justify-between">
        <strong>受管应用</strong>
        <button disabled={busy} onClick={() => operate(refresh)}>
          刷新
        </button>
      </div>
      {data?.developer && (
        <details className="rounded-xl border p-3">
          <summary>导入个人 Dify 应用</summary>
          {data.spaces.length ? (
            <form
              className="mt-3 space-y-2"
              onChange={() => rekey(crypto.getRandomValues(new Uint32Array(4)).join('-'))}
              onSubmit={(e) => {
                e.preventDefault();
                const form = new FormData(e.currentTarget);
                void operate(async () => {
                  const file = form.get('file') as File;
                  if (file.size > 524288) throw Error('DSL 文件不能超过 512 KB');
                  const imported = await post<App>('/imports', {
                    space: form.get('space'),
                    request_id: requestId,
                    dsl: await file.text(),
                    policy: {
                      employee: form.has('employee'),
                      skill: form.has('skill'),
                      auto: form.has('auto'),
                      confirm: form.has('confirm'),
                    },
                  });
                  show(imported.name + ' · ' + states[imported.state]);
                  rekey(crypto.getRandomValues(new Uint32Array(4)).join('-'));
                  await refresh();
                  if (imported.state === 'ready') {
                    select(imported.id);
                    fill({});
                    result(undefined);
                  }
                });
              }}
            >
              <select className={field} name="space">
                {data.spaces.map((k) => (
                  <option key={k}>{k}</option>
                ))}
              </select>
              <input className="w-full" name="file" type="file" accept=".yml,.yaml" required />
              {Object.entries({
                employee: '独立员工',
                skill: '技能',
                auto: '允许自动调度',
                confirm: '运行前确认',
              }).map(([key, title]) => (
                <label key={key} className="mr-3 inline-block">
                  <input
                    name={key}
                    type="checkbox"
                    defaultChecked={['employee', 'confirm'].includes(key)}
                  />{' '}
                  {title}
                </label>
              ))}
              <button className={action} disabled={busy}>
                导入并校验
              </button>
            </form>
          ) : (
            <p>暂无获授权的内网空间。</p>
          )}
          {data.owned.map((a) => (
            <div key={a.id} className="mt-2">
              {a.name} · {states[a.state]} {a.issue}
              {a.state === 'ready' && (
                <div>
                  {Object.entries({
                    employee: '员工',
                    skill: '技能',
                    auto: '自动调度',
                    confirm: '确认',
                  }).map(([key, title]) => (
                    <label key={key} className="mr-2">
                      <input
                        type="checkbox"
                        checked={!!a.policy[key as keyof Policy]}
                        disabled={busy}
                        onChange={(e) => {
                          const next = { ...a.policy, [key]: e.target.checked };
                          void operate(async () => {
                            await request(base + '/apps/' + a.id, {
                              method: 'PUT',
                              body: JSON.stringify(next),
                            });
                            await refresh();
                          });
                        }}
                      />
                      {title}
                    </label>
                  ))}
                </div>
              )}
            </div>
          ))}
        </details>
      )}
      {data && data.apps.length > 0 && !app && (
        <select
          className={field}
          value=""
          onChange={(e) => {
            select(e.target.value);
            fill({});
            ask('');
            result(undefined);
          }}
        >
          <option value="">选择应用</option>
          {data.apps.map((a) => (
            <option key={a.id} value={a.id}>
              {a.name} · {a.space}
            </option>
          ))}
        </select>
      )}
      {app && (
        <form
          className="space-y-2"
          onSubmit={(e) => {
            e.preventDefault();
            try {
              execute();
            } catch {
              show('请检查 JSON 参数');
            }
          }}
        >
          <select
            className={field}
            disabled={busy}
            value={selected}
            onChange={(e) => {
              select(e.target.value);
              fill({});
              ask('');
              result(undefined);
              show('');
            }}
          >
            {data?.apps.map((a) => (
              <option key={a.id} value={a.id}>
                {a.name} · {a.space}
              </option>
            ))}
          </select>
          {app.policy.employee && <small>聊天中输入 @Dify:{app.name}，换行填写任务。</small>}
          <textarea
            className={field}
            placeholder="描述任务，也可以直接填写下方参数"
            value={query}
            onChange={(e) => ask(e.target.value)}
          />
          <button type="button" className="text-blue-700" onClick={prefill}>
            从描述预填参数
          </button>
          {Object.entries(specs).map(([key, s]) => {
            if (s.format === 'binary' || s.format === 'file' || key === 'file')
              return (
                <label key={app.id + key} className="block">
                  {s.title || key}
                  <input
                    type="file"
                    className={field}
                    required={app.params.required?.includes(key)}
                    onChange={(e) => {
                      const next = { ...files };
                      delete next[key];
                      if (e.target.files?.[0]) next[key] = e.target.files[0];
                      attach(next);
                    }}
                  />
                </label>
              );
            const props = {
              className: field,
              value: values[key] || '',
              required: app.params.required?.includes(key),
              onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
                fill({ ...values, [key]: e.target.value }),
            };
            return (
              <label className="block" key={key}>
                {s.title || key}
                {props.required ? ' *' : ''}
                {s.enum || s.type === 'boolean' ? (
                  <select {...props}>
                    <option value="">请选择</option>
                    {(s.enum || ['true', 'false']).map((v) => (
                      <option key={v}>{v}</option>
                    ))}
                  </select>
                ) : (
                  <input
                    {...props}
                    type={['number', 'integer'].includes(s.type || '') ? 'number' : 'text'}
                    step={s.type === 'number' ? 'any' : undefined}
                    placeholder={['array', 'object'].includes(s.type || '') ? 'JSON' : ''}
                  />
                )}
              </label>
            );
          })}
          <button className={action} disabled={busy}>
            {busy ? '处理中…' : app.policy.confirm ? '确认参数并运行' : '运行'}
          </button>
        </form>
      )}
      {recent.slice(0, 4).map((r) => (
        <div key={r.id} className="flex gap-3 text-xs">
          <button
            onClick={() =>
              request<Run>(base + '/runs/' + r.id)
                .then(result)
                .catch(() => show('无法读取该记录'))
            }
          >
            {data?.apps.find((a) => a.id === r.app)?.name || '历史任务'} · {states[r.status]} ·{' '}
            {r.id.slice(0, 6)}
          </button>
          {['unknown', 'running'].includes(r.status) && (
            <button
              onClick={() =>
                post<Run>('/runs/' + r.id + '/stop', {})
                  .then(result)
                  .catch(() => show('未确认停止，远端任务可能仍在运行。'))
              }
            >
              停止
            </button>
          )}
        </div>
      ))}
      {run && (
        <section className="space-y-2 rounded-xl bg-slate-50 p-3">
          <strong>
            {states[run.status]} {run.elapsed} ms
          </strong>
          {run.nodes?.map((n, i) => (
            <p key={i}>
              {n.label} · {n.status}
            </p>
          ))}
          <p className="whitespace-pre-wrap break-words">{run.answer || run.reason}</p>
          {run.answer && <button onClick={() => download(run.answer!)}>下载结果</button>}
          {run.answer && (
            <details>
              <summary>转存到知识库或 SOP 草稿</summary>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const f = new FormData(e.currentTarget);
                  const target = encodeURIComponent(String(f.get('agent')));
                  const title = '运行成果-' + run.id.slice(0, 10);
                  void operate(async () => {
                    if (f.get('kind') === 'knowledge') {
                      const contents = await new Promise<string>((resolve, reject) => {
                        const reader = new FileReader();
                        reader.onload = () => resolve(String(reader.result).split(',')[1]);
                        reader.onerror = () => reject(Error('无法读取成果'));
                        reader.readAsDataURL(new Blob([run.answer!]));
                      });
                      await request('/api/enterprise/knowledge/documents?agent_id=' + target, {
                        method: 'POST',
                        body: JSON.stringify({
                          tenant_id: TENANT_ID,
                          filename: title + '.txt',
                          title,
                          content_base64: contents,
                          capability_scope: 'general',
                        }),
                      });
                      show('已提交入库任务');
                    } else {
                      await request('/api/enterprise/skills?agent_id=' + target, {
                        method: 'POST',
                        body: JSON.stringify({
                          tenant_id: TENANT_ID,
                          status: 'draft',
                          content: {
                            skill_id: 'result_' + run.id,
                            name: title,
                            start_node_id: 'review',
                            terminal_node_ids: ['review'],
                            nodes: [
                              {
                                node_id: 'review',
                                name: '核对成果',
                                type: 'respond',
                                instruction: run.answer,
                              },
                            ],
                          },
                        }),
                      });
                      show('已创建 SOP 草稿，请核对后使用');
                    }
                  });
                }}
              >
                <select name="agent" required className={field} defaultValue="">
                  <option value="" disabled>
                    选择有管理权限的员工
                  </option>
                  {agents.map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.name}
                    </option>
                  ))}
                </select>
                <select name="kind" className={field}>
                  <option value="knowledge">知识库</option>
                  <option value="sop">SOP 草稿</option>
                </select>
                <button disabled={busy}>确认转存</button>
              </form>
            </details>
          )}
          {run.answer && desktop && folder && (
            <button
              onClick={() =>
                operate(async () => {
                  const path = await desktop!.saveReply(folder.id, run.answer!);
                  if (path) show('已保存至 ' + path);
                })
              }
            >
              保存到工作目录
            </button>
          )}
          {run.app === selected && ['failed', 'cancelled'].includes(run.status) && (
            <button
              disabled={busy}
              onClick={() => {
                try {
                  execute(run.id);
                } catch {
                  show('请检查参数');
                }
              }}
            >
              按当前参数重试
            </button>
          )}
        </section>
      )}
      {hint && <p role="status">{hint}</p>}
    </div>
  );
}
