import { useCallback, useEffect, useState } from 'react';

import { api } from '../api/client';
import type { EnterpriseAuthUser } from '../auth';
import { notify } from '@/components/ui/app-toast';

type DifyApp = {
  agent_id: string;
  name: string;
  endpoint: string;
  mode: string;
  description: string;
  status: string;
};

type AppForm = {
  name: string;
  endpoint: string;
  api_key: string;
  mode: string;
  description: string;
};

const MODES = ['Chatflow', 'Chatbot', 'Agent', 'Workflow', 'Completion'];

const BLANK_FORM: AppForm = {
  name: '',
  endpoint: '',
  api_key: '',
  mode: 'Chatflow',
  description: '',
};

function errorText(error: unknown): string {
  const text = error instanceof Error ? error.message : String(error);
  return text || '操作失败';
}

export default function DifyAppsPage({ currentUser }: { currentUser: EnterpriseAuthUser }) {
  const [apps, setApps] = useState<DifyApp[]>([]);
  const [loading, setLoading] = useState(false);
  const [form, setForm] = useState<AppForm>(BLANK_FORM);
  const [editingId, setEditingId] = useState('');
  const [showForm, setShowForm] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await api.get<{ apps: DifyApp[] }>('/api/bluejay/dify/apps');
      setApps(data.apps || []);
      setError('');
    } catch (err) {
      setError('读取 Dify 应用失败：' + errorText(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  function startCreate() {
    setEditingId('');
    setForm(BLANK_FORM);
    setShowForm(true);
    setError('');
  }

  function startEdit(app: DifyApp) {
    setEditingId(app.agent_id);
    setForm({
      name: app.name,
      endpoint: app.endpoint,
      api_key: '',
      mode: app.mode,
      description: app.description || '',
    });
    setShowForm(true);
    setError('');
  }

  async function save() {
    if (!form.name.trim() || !form.endpoint.trim()) {
      setError('请填写应用名称和服务地址。');
      return;
    }
    if (!editingId && !form.api_key.trim()) {
      setError('请填写 API Key。');
      return;
    }
    setSaving(true);
    setError('');
    try {
      if (editingId) {
        const payload: Record<string, string> = {
          name: form.name.trim(),
          endpoint: form.endpoint.trim(),
          mode: form.mode,
          description: form.description.trim(),
        };
        if (form.api_key.trim()) payload.api_key = form.api_key.trim();
        await api.put(`/api/bluejay/dify/apps/${editingId}`, payload);
        notify.success('Dify 应用已更新');
      } else {
        await api.post('/api/bluejay/dify/apps', {
          name: form.name.trim(),
          endpoint: form.endpoint.trim(),
          api_key: form.api_key.trim(),
          mode: form.mode,
          description: form.description.trim(),
        });
        notify.success('Dify 应用已创建，员工已发布到广场');
      }
      setShowForm(false);
      setForm(BLANK_FORM);
      setEditingId('');
      await load();
    } catch (err) {
      setError('保存失败：' + errorText(err));
    } finally {
      setSaving(false);
    }
  }

  async function remove(app: DifyApp) {
    if (!window.confirm(`确定删除 Dify 应用「${app.name}」？对应员工将下线。`)) return;
    try {
      await api.delete(`/api/bluejay/dify/apps/${app.agent_id}`);
      notify.success('已删除');
      await load();
    } catch (err) {
      setError('删除失败：' + errorText(err));
    }
  }

  return (
    <div className="mx-auto w-full max-w-5xl space-y-4 p-6 text-slate-800">
      <header className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold">Dify 应用</h1>
          <p className="mt-1 text-sm text-slate-500">
            把内网 Dify 服务器上的工作流注册为 AI 员工。用户只需访问 Bluejay 网页，由 Bluejay 通过服务 API 调用 Dify。
            当前操作人：{currentUser.display_name || currentUser.username}
          </p>
        </div>
        <button
          className="rounded-lg bg-blue-700 px-4 py-2 text-sm text-white disabled:opacity-50"
          onClick={startCreate}
        >
          新增 Dify 应用
        </button>
      </header>

      {error && (
        <p role="alert" className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
          {error}
        </p>
      )}

      {showForm && (
        <section className="space-y-3 rounded-xl border bg-white p-4 shadow-sm">
          <h2 className="font-medium">{editingId ? '编辑 Dify 应用' : '新增 Dify 应用'}</h2>
          <div className="grid gap-3 md:grid-cols-2">
            <label className="text-sm">
              应用名称（将作为员工名）
              <input
                className="mt-1 w-full rounded-lg border px-3 py-2"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
                placeholder="例如：投诉对策AI助手"
              />
            </label>
            <label className="text-sm">
              服务地址（Service API 根地址，通常以 /v1 结尾）
              <input
                className="mt-1 w-full rounded-lg border px-3 py-2"
                value={form.endpoint}
                onChange={(e) => setForm({ ...form, endpoint: e.target.value })}
                placeholder="http://163.50.43.150:9090/v1"
              />
            </label>
            <label className="text-sm">
              API Key{editingId ? '（留空保持不变）' : ''}
              <input
                className="mt-1 w-full rounded-lg border px-3 py-2"
                type="password"
                value={form.api_key}
                onChange={(e) => setForm({ ...form, api_key: e.target.value })}
                placeholder="app-xxxxxxxx"
              />
            </label>
            <label className="text-sm">
              应用模式
              <select
                className="mt-1 w-full rounded-lg border px-3 py-2"
                value={form.mode}
                onChange={(e) => setForm({ ...form, mode: e.target.value })}
              >
                {MODES.map((mode) => (
                  <option key={mode} value={mode}>{mode}</option>
                ))}
              </select>
            </label>
            <label className="text-sm md:col-span-2">
              说明（可选）
              <input
                className="mt-1 w-full rounded-lg border px-3 py-2"
                value={form.description}
                onChange={(e) => setForm({ ...form, description: e.target.value })}
                placeholder="员工卡片上的简介"
              />
            </label>
          </div>
          <div className="flex gap-2">
            <button
              disabled={saving}
              className="rounded-lg bg-blue-700 px-4 py-2 text-sm text-white disabled:opacity-50"
              onClick={() => void save()}
            >
              {saving ? '保存中…' : '保存'}
            </button>
            <button
              className="rounded-lg border px-4 py-2 text-sm"
              onClick={() => { setShowForm(false); setEditingId(''); setError(''); }}
            >
              取消
            </button>
          </div>
        </section>
      )}

      <section className="overflow-hidden rounded-xl border bg-white shadow-sm">
        <table className="w-full text-left text-sm">
          <thead className="bg-slate-50 text-slate-500">
            <tr>
              <th className="px-4 py-3">员工 / 应用</th>
              <th className="px-4 py-3">模式</th>
              <th className="px-4 py-3">服务地址</th>
              <th className="px-4 py-3">状态</th>
              <th className="px-4 py-3">操作</th>
            </tr>
          </thead>
          <tbody>
            {apps.map((app) => (
              <tr key={app.agent_id} className="border-t">
                <td className="px-4 py-3">
                  <div className="font-medium">{app.name}</div>
                  {app.description && <div className="text-xs text-slate-500">{app.description}</div>}
                </td>
                <td className="px-4 py-3">{app.mode}</td>
                <td className="break-all px-4 py-3 text-xs text-slate-600">{app.endpoint}</td>
                <td className="px-4 py-3">{app.status === 'active' ? '启用' : app.status}</td>
                <td className="whitespace-nowrap px-4 py-3">
                  <button className="mr-3 text-blue-700" onClick={() => startEdit(app)}>编辑</button>
                  <button className="text-red-700" onClick={() => void remove(app)}>删除</button>
                </td>
              </tr>
            ))}
            {!apps.length && (
              <tr>
                <td colSpan={5} className="px-4 py-10 text-center text-slate-500">
                  {loading ? '加载中…' : '还没有 Dify 应用，点击右上角「新增 Dify 应用」开始绑定。'}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </section>
    </div>
  );
}
