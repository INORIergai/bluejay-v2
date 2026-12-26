import { useState, useSyncExternalStore, useEffect, useRef } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  ChevronDown,
  FolderOpen,
  FilePlus2,
  FolderSync,
  GitBranch,
  Save,
  X,
  LoaderCircle,
  Sparkles,
} from 'lucide-react';
import { currentFolder, desktop, setFolder } from '@/runtime';
import { notify } from '@/components/ui/app-toast';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu';
import type { UseChatSession } from '../useChatSession';

function subscribe(refresh: () => void) {
  window.addEventListener('bluejay-folder', refresh);
  return () => window.removeEventListener('bluejay-folder', refresh);
}
export default function DirectoryControl({ chat }: { chat: UseChatSession }) {
  const key = chat.activeConversationId || 'home';
  const navigate = useNavigate();
  const active = useRef(true);
  useEffect(() => {
    active.current = true;
    return () => {
      active.current = false;
    };
  }, []);
  const folder = useSyncExternalStore(subscribe, () => currentFolder(key));
  const [busy, setBusy] = useState('');
  const blocked =
    chat.composerIntent === 'scheduled_task' ||
    chat.computerUse ||
    chat.currentSession?.team_id ||
    chat.currentSession?.is_scheduled;
  const latest = [...chat.displayedMessages]
    .reverse()
    .find((m) => m.role === 'assistant' && !m.isStreaming && m.content);
  const title = chat.input.trim();
  async function perform(action: string) {
    if (!desktop || blocked || busy) return;
    setBusy(action);
    try {
      if (action === '选择') {
        const next = await desktop.selectFolder();
        if (!next) return;
        if (folder) await desktop.clearFolder(folder.id);
        setFolder(key, next);
      } else if (folder) {
        if (action === '备用') {
          const backup = await desktop.selectBackup?.(folder.id);
          if (backup && currentFolder(key) === folder) setFolder(key, { ...folder, backup });
        } else if (action === '移除') {
          await desktop.clearFolder(folder.id);
          setFolder(key);
        } else if (action === '上传') {
          const file = await desktop.attachFile(folder.id);
          if (file) chat.uploadComposerFiles([new File([file.bytes], file.name)]);
        } else if (action === '保存' && latest) {
          const path = await desktop.saveReply(folder.id, latest.content);
          if (path) notify.success('回复已保存到 ' + path);
        } else if (action === '创建') {
          const task = await desktop.folderTask(folder.id, title.slice(0, 100) || '本机开发任务');
          if (task) notify.success('已创建工作树，请在开发工作台查看');
        } else if (action === '运行' && chat.displayedAgent) {
          const result = await desktop.runFolder(folder.id, {
            agent: chat.displayedAgent.id,
            model: chat.selectedModelConfig?.id,
            prompt: title,
          });
          notify.success(
            result.file
              ? (result.reason ? '降级保存（' + result.reason + '）：' : '已保存到 ') + result.file
              : '只读任务完成，未写入文件',
          );
          if (active.current && currentFolder(key) === folder) {
            setFolder(key);
            setFolder(result.sid, folder);
            navigate('/workspace/chat/' + encodeURIComponent(result.sid));
          }
        }
      }
    } catch (error) {
      notify.error(String(error).split('Error: ').pop() || '工作目录操作失败');
    } finally {
      setBusy('');
    }
  }
  const style =
    'inline-flex min-h-8 min-w-0 items-center gap-1.5 rounded-xl border px-2.5 text-xs font-medium disabled:opacity-50';
  if (blocked) return <span className="text-xs text-slate-500">此模式不使用本机目录</span>;
  if (!folder)
    return (
      <button
        type="button"
        disabled={!!busy || chat.currentSessionRunning}
        onClick={() => perform('选择')}
        className={style + ' border-[#e9ecf2] bg-[#f6f7fa] text-[#565e6e] hover:bg-[#eef3fd]'}
      >
        <FolderOpen size={15} />
        工作目录
      </button>
    );
  if (chat.folderRunning===folder.id || busy==='运行') return (
    <button type="button" className={style} onClick={()=>desktop?.cancelFolder?.(folder.id).catch(()=>notify.error('取消失败'))}>
      <LoaderCircle size={14} className="motion-safe:animate-spin"/>取消目录任务
    </button>
  );
  return (
    <>
      <DropdownMenu>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            aria-label="管理工作目录"
            title={folder.root}
            disabled={!!busy || chat.currentSessionRunning}
            className={style + ' border-[#d5e2fb] bg-[#eef3fd] text-[#3b63d4]'}
          >
            <FolderOpen size={15} />
            <span className="max-w-28 truncate">{folder.root.split(/[\\/]/).pop()}</span>
            <ChevronDown size={13} />
          </button>
        </DropdownMenuTrigger>
        <DropdownMenuContent align="start" side="top" className="w-72 rounded-2xl p-2">
          <div className="break-all px-2 py-2 text-xs text-slate-500">
            本机 · {folder.root}
            <p className="mt-1">
              {folder.read==='session'?'本会话自动读取。':folder.read==='ask'?'逐次确认读取。':'普通发送不读取目录。'}
              {folder.mode === 'readonly'
                ? '只读'
                : folder.mode === 'direct'
                  ? '工作目录优先，失败后尝试 _agent_output'
                  : '仅写入 _agent_output'}
            </p>
            <p>{folder.backup && '备用：' + folder.backup}</p>
          </div>
          <DropdownMenuItem onSelect={() => perform('上传')}>
            <FilePlus2 />
            从目录上传附件
          </DropdownMenuItem>
          {desktop?.selectBackup && folder.mode !== 'readonly' && (
            <DropdownMenuItem onSelect={() => perform('备用')}>设置本机备用目录</DropdownMenuItem>
          )}
          <DropdownMenuItem
            disabled={!latest || folder.mode === 'readonly'}
            onSelect={() => perform('保存')}
          >
            <Save />
            保存最近回复
          </DropdownMenuItem>
          <DropdownMenuItem disabled={folder.mode === 'readonly'} onSelect={() => perform('创建')}>
            <GitBranch />
            新建 Git 工作树
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => perform('选择')}>
            <FolderSync />
            更换工作目录
          </DropdownMenuItem>
          <DropdownMenuItem onSelect={() => perform('移除')}>
            <X />
            移除工作目录
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
      <button
        type="button"
        disabled={
          !!busy ||
          !title ||
          !chat.displayedAgent ||
          chat.currentSessionRunning ||
          !!chat.composerAttachments.length
        }
        title="输入任务后点击，单独运行并保存结果。附件请用普通发送。"
        className={style + ' border-[#cbebd8] bg-[#edf8f2] text-[#1d7f47]'}
        onClick={() => perform('运行')}
      >
        <Sparkles size={14} />
        {folder.read==='session'?'自动读取':folder.read==='ask'?'逐次确认':'目录助手'}
      </button>
    </>
  );
}
