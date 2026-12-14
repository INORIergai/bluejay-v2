import { useEffect, useState } from 'react';
import {
  FolderGit2,
  GitBranch,
  Monitor,
  Terminal,
  Plus,
  ArrowLeft,
  Code2,
  RefreshCw,
} from 'lucide-react';
import { desktop, type Action, type DesktopTask } from './runtime';
import './desktop.css';
import Snapshots from './Snapshots';

export default function Desktop({ close }: { close: () => void }) {
  const [rows, setRows] = useState<DesktopTask[]>([]);
  const [id, select] = useState('');
  const [title, setTitle] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const task = rows.find((r) => r.id === id) ?? rows[0];
  async function run(op?: Action | 'new') {
    setBusy(true);
    setError('');
    try {
      const updated =
        op === 'new'
          ? await desktop!.create(title.trim())
          : op && task
            ? await desktop!.action(task.id, op)
            : undefined;
      if (updated) {
        select(updated.id);
        if (op === 'new') setTitle('');
      }
      setRows(await desktop!.list());
    } catch (e) {
      setError(String(e).split('Error: ').pop() || '操作失败');
    } finally {
      setBusy(false);
    }
  }
  useEffect(() => {
    void run();
  }, []);
  const lines = task?.patch.split('\n') || [];
  const ended = task?.state === '已合并';
  return (
    <div className="bj-desk">
      <header>
        <img width="38" src="/bluejay.svg" alt="" />
        <strong>Bluejay</strong> 开发工作台
        <span style={{ flex: 1 }} />
        <Monitor size={16} /> Windows 本机
        <button onClick={close}>
          <ArrowLeft size={16} />
          员工对话
        </button>
      </header>
      <main>
        <aside>
          <h2>
            <FolderGit2 />
            工作树 <small>{rows.length}</small>
          </h2>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void run('new');
            }}
          >
            <input
              placeholder="输入任务名称"
              aria-label="任务名称"
              value={title}
              maxLength={100}
              onChange={(e) => setTitle(e.target.value)}
            />
            <button className="primary" disabled={busy || !title.trim()}>
              <Plus size={16} />
              选择仓库并创建
            </button>
          </form>
          <Snapshots
            task={task}
            restored={(id) => {
              select(id);
              void run();
            }}
          />
          {rows.map((r) => (
            <button
              key={r.id}
              className="row"
              aria-pressed={task === r}
              onClick={() => {
                select(r.id);
                setError('');
              }}
              disabled={busy}
            >
              <small>
                {r.state} · {r.target}
              </small>
              <b>{r.title}</b>
              {r.root}
            </button>
          ))}
        </aside>
        <div>
          {error && <p role="alert">{error}</p>}
          {!task ? (
            <section className="empty">
              <img src="/bluejay.svg" alt="" width="76" />
              <h2>从一个本地仓库开始</h2>
              <p>选择已有提交的 Git 仓库，任务将在独立分支中打开。</p>
              <p>在 VS Code 中修改并提交，再回到这里审阅差异。</p>
            </section>
          ) : (
            <fieldset disabled={busy || ended}>
              <section>
                <header>
                  <h2>{task.title}</h2>
                  <small>{task.state}</small>
                  <span style={{ flex: 1 }} />
                  <button onClick={() => run('open')}>
                    <Code2 size={16} />
                    VS Code
                  </button>
                  <button className="primary" onClick={() => run('review')}>
                    <RefreshCw size={16} />
                    读取差异
                  </button>
                </header>
                <p>
                  <GitBranch size={15} /> {task.ref} → {task.target}
                </p>
                <p>{task.dir}</p>
              </section>
              <section>
                <header>
                  <h2>变更审阅</h2>
                  <small>{task.tip?.slice(0, 8)}</small>
                  <span style={{ flex: 1 }} />
                  <button onClick={() => run('redo')}>标记需修改</button>
                  <button
                    className="accept"
                    disabled={
                      task.state !== '待审阅' || /^(main|master|release(\/|$))/i.test(task.target)
                    }
                    onClick={() => run('merge')}
                  >
                    验收并合并
                  </button>
                </header>
                {task.patch ? (
                  <pre>
                    {lines.map((s, i) => (
                      <span
                        key={i}
                        className={
                          s.startsWith('+')
                            ? 'add'
                            : s.startsWith('-')
                              ? 'del'
                              : s.startsWith('@@')
                                ? 'hunk'
                                : ''
                        }
                      >
                        {s + '\n'}
                      </span>
                    ))}
                  </pre>
                ) : (
                  <p>
                    {task.tip
                      ? '暂无已跟踪文件差异。新文件需先加入 Git。'
                      : '修改后点击「读取差异」。仅支持向非保护分支快进合并。'}
                  </p>
                )}
              </section>
              <section className="console">
                <header>
                  <Terminal size={18} /> Git 检查
                  <button onClick={() => run('status')}>工作区状态</button>
                  <button onClick={() => run('history')}>提交记录</button>
                  <button onClick={() => run('check')}>空白检查</button>
                </header>
                <pre>{busy ? '正在执行…' : task.log || '无输出'}</pre>
              </section>
            </fieldset>
          )}
        </div>
      </main>
    </div>
  );
}
