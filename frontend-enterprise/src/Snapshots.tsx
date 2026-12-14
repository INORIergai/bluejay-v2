import { useState, useEffect } from 'react';
import { api } from './api/client';
import { desktop, type DesktopTask, type Snapshot } from './runtime';
import { History, RefreshCw } from 'lucide-react';

const url = '/api/bluejay/desktop/snapshots';
export default function Snapshots({
  task,
  restored,
}: {
  task?: DesktopTask;
  restored: (id: string) => void;
}) {
  const [interval, setMinutes] = useState(0);
  const [rows, setRows] = useState<Snapshot[]>([]);
  const [preview, show] = useState<Snapshot>();
  const [status, setStatus] = useState('');
  const [busy, setBusy] = useState(false);

  async function request(fn: () => Promise<void>) {
    setBusy(true);
    setStatus('');
    try {
      await fn();
    } catch (error) {
      setStatus(
        '操作失败，请核对服务端版本和仓库基线。' + String(error).split('Error: ').pop()?.slice(0, 100),
      );
    } finally {
      setBusy(false);
    }
  }
  async function sync(id?: string) {
    if (!id) return;
    const task = (await desktop!.list()).find((item) => item.id === id);
    if (!task) throw Error('未找到本机任务');
    const { title, state, target, tip, patch, clean, base } = task;
    await api.put(url, { id, title, state, target, tip, patch, clean, base });
    setStatus('已同步 · ' + new Date().toLocaleTimeString());
  }
  useEffect(() => {
    setMinutes(0);
    setStatus('');
  }, [task?.id]);
  useEffect(() => {
    if (!interval || !task || busy) return;
    const timer = window.setInterval(() => void request(() => sync(task.id)), interval * 60000);
    return () => window.clearInterval(timer);
  }, [interval, task?.id, busy]);
  return (
    <details className="mt-4 text-sm">
      <summary className="cursor-pointer text-blue-700">内网快照与恢复</summary>
      <p>仅同步所选任务的标题、分支、提交和上次审阅的差异。请先排除敏感内容。需新版服务端。</p>
      <div className="flex flex-wrap gap-2">
        <button disabled={!task || busy} onClick={() => request(() => sync(task?.id))}>
          <RefreshCw size={14} />
          立即同步
        </button>
        <button
          disabled={busy}
          onClick={() =>
            request(async () => {
              const result = await api.get<Snapshot[]>(url);
              setRows(result);
              show(undefined);
              if (!result.length) setStatus('暂无快照');
            })
          }
        >
          <History size={14} />
          拉取
        </button>
      </div>
      <label className="mt-2 block">
        当前任务自动同步
        <select
          disabled={!task || busy}
          value={interval}
          onChange={(e) => setMinutes(Number(e.target.value))}
        >
          <option value="0">关闭</option>
          {[1, 5, 10, 30, 60].map((n) => (
            <option key={n} value={n}>
              每 {n} 分钟
            </option>
          ))}
        </select>
      </label>
      <small>切换任务或离开工作台即停止</small>
      <p role="status">{status}</p>
      {rows.map((r) => (
        <button
          className="row"
          key={r.id}
          disabled={busy}
          onClick={() =>
            request(async () => show(await api.get<Snapshot>(url + '/' + encodeURIComponent(r.id))))
          }
        >
          <b>{r.title}</b>
          {r.target} · {r.updated?.slice(0, 16).replace('T', ' ')} UTC
        </button>
      ))}
      {preview && (
        <dialog
          open
          className="fixed inset-0 z-10 m-auto max-h-[80vh] w-3/4 overflow-auto rounded-2xl border p-6 shadow-xl"
        >
          <header>
            <h2>{preview.title}</h2>
            <button onClick={() => show(undefined)}>关闭</button>
          </header>
          <p>
            恢复要求本机已有相同提交，目标分支位于 {preview.base.slice(0, 8)}。未提交的差异仅供查看。
          </p>
          <pre>{preview.patch || '无差异'}</pre>
          <p>{status}</p>
          <button
            className="primary"
            disabled={busy || !preview.clean || !preview.tip}
            onClick={() =>
              request(async () => {
                const created = await desktop!.restore(preview);
                if (created) {
                  show(undefined);
                  restored(created.id);
                }
              })
            }
          >
            选择本地仓库并重建工作树
          </button>
        </dialog>
      )}
    </details>
  );
}
