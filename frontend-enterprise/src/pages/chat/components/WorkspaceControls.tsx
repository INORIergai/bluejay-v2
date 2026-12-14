import {desktop} from '@/runtime';
import { useEffect, useState } from 'react';
import { Check, ChevronDown, ShieldCheck, Shield } from 'lucide-react';
import { request } from '@/api/client';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@/components/ui/dropdown-menu';
import { CHAT_MENU_CONTENT_CLASS } from '../chatPageStyles';

type Usage = {
  used: number | null;
  limit: number | null;
  tokens: number | null;
  cached: number | null;
  base: number | null;
  model: string | null;
};
const modes = {
  confirm: ['越界确认', '沙箱内自动读写，越界写删由本人确认'],
  sandbox: ['仅限沙箱', '禁用 M 盘访问和越界写删'],
};
type Mode = keyof typeof modes;
const fmt = (n?: number | null) => n == null ? '—' : n.toLocaleString('zh-CN');
const trigger = 'inline-flex h-8 shrink-0 items-center justify-center gap-1 rounded-[9px] text-xs text-[#616c86] hover:bg-[#f1f4fa] aria-expanded:bg-[#eef3ff] focus-visible:outline-blue-500';

export function UsageRing({ data, error, refresh }: { data?: Usage; error: boolean; refresh: () => void }) {
  const percent = data?.limit && data.used != null ? 100 * data.used / data.limit : null;
  const cache = data?.base && data.cached != null ? (100 * data.cached / data.base).toFixed(1) + '%' : '未上报';
  const title = percent == null ? '查看上下文与 Token 用量' : '上下文占用约 ' + percent.toFixed(1) + '%';
  return <DropdownMenu onOpenChange={open => { if (open) refresh(); }}>
    <DropdownMenuTrigger asChild>
      <button type="button" className={trigger + ' w-8'} aria-label={title} title={title}>
        <svg width="22" height="22" viewBox="0 0 24 24" fill="none" aria-hidden="true">
          <circle cx="12" cy="12" r="9" stroke="#d6ddeb" strokeWidth="2.5"/>
          {percent == null ? <circle cx="12" cy="12" r="2" fill="currentColor"/> :
            <circle cx="12" cy="12" r="9" stroke={percent >= 85 ? '#c67b21' : '#3977ed'} strokeWidth="2.5"
              pathLength="100" strokeDasharray={Math.min(100, percent) + ' 100'} transform="rotate(-90 12 12)"/>}
        </svg>
      </button>
    </DropdownMenuTrigger>
    <DropdownMenuContent side="top" align="end" className={CHAT_MENU_CONTENT_CLASS + ' w-72 p-4 text-xs text-slate-600'}>
      <div className="mb-3 flex justify-between font-medium text-slate-900">上下文窗口 <span>{percent == null ? '—' : '约 ' + percent.toFixed(1) + '%'}</span></div>
      {error ? <p role="alert">用量读取失败，请检查服务连接和版本。</p> : <>
        <p className="truncate">{data?.model}</p>
        <p className="my-2 tabular-nums">{fmt(data?.used)} / {data?.limit ? fmt(data.limit) : '未配置上限'} Token</p>
        <dl className="grid grid-cols-[1fr_auto] gap-y-2 border-t border-slate-100 py-3 tabular-nums">
          <dt>会话累计 Token</dt><dd>{fmt(data?.tokens)}</dd>
          <dt>缓存命中率</dt><dd>{cache}</dd>
        </dl>
        <p className="leading-5 text-slate-500">窗口按最近一次主对话调用的输入量估算。命中率仅统计上报缓存的调用。</p>
      </>}
    </DropdownMenuContent>
  </DropdownMenu>;
}

export default function WorkspaceControls({ session, model, running }: { session: string; model?: string; running: boolean }) {
  const [mode,setMode] = useState<Mode>();
  const [busy,setBusy] = useState(false);
  const [warning,setWarning] = useState('');
  const [data,setData] = useState<Usage>();
  const [failed,setFailed] = useState(false);
  const [revision,refresh] = useState(0);
  const sid = session.startsWith('draft:') ? '' : session;
  useEffect(() => {
    request<{mode: Mode}>('/api/bluejay/export-mode').then(r => setMode(r.mode)).catch(() => setWarning('授权读取失败'));
  }, []);
  useEffect(() => { setData(undefined); }, [sid,model]);
  useEffect(() => {
    let active = true;
    const params = new URLSearchParams({sid, config_id: model || ''});
    async function load() {
      try {
        const result = await request<Usage>('/api/bluejay/meter?' + params);
        if (active) { setData(result); setFailed(false); }
      } catch { if (active) setFailed(true); }
    }
    void load();
    const timer = running && sid ? window.setInterval(load, 5000) : undefined;
    return () => { active = false; window.clearInterval(timer); };
  }, [sid,model,running,revision]);

  async function choose(next: Mode) {
    setBusy(true);
    try {
      const saved = await request<{mode: Mode}>('/api/bluejay/export-mode?mode=' + next,{method:'PUT'});
      setMode(saved.mode);
      setWarning('');
    } catch { setWarning('授权设置失败'); }
    finally { setBusy(false); }
  }
  const Icon = mode === 'sandbox' ? Shield : ShieldCheck;
  return <>
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button type="button" className={trigger + ' px-1.5'} disabled={busy} title="个人文件授权" aria-label={'文件授权 · ' + (mode ? modes[mode][0] : '选择模式')}>
          <Icon size={15}/><span className="hidden sm:inline">{warning || (mode ? modes[mode][0] : '文件授权')}</span><ChevronDown size={12}/>
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent side="top" align="end" className={CHAT_MENU_CONTENT_CLASS + ' w-72'}>
        <p className="px-3 py-2 text-xs text-slate-500">文件授权 · 本人所有会话</p>
        <p className="px-3 pb-2 text-xs leading-5 text-slate-600">{desktop ? '此设置管理服务端沙箱与个人 M 盘。通过输入框左下角的工作目录单独授权本机。' : '网页无法直接访问电脑磁盘。请上传文件，或使用 IT 挂载的个人 M 盘。写入仅限已挂载的 _agent_output 目录，每次需本人确认。'}</p>
        {(Object.keys(modes) as Mode[]).map(key => <DropdownMenuItem key={key} onSelect={() => void choose(key)} className="flex justify-between gap-2 p-3">
          <div>{modes[key][0]}<p className="mt-1 text-xs text-slate-500">{modes[key][1]}</p></div>
          {key === mode && <Check size={15} className="text-blue-600"/>}
        </DropdownMenuItem>)}
      </DropdownMenuContent>
    </DropdownMenu>
    <UsageRing data={data} error={failed} refresh={() => refresh(n => n + 1)}/>
  </>;
}
