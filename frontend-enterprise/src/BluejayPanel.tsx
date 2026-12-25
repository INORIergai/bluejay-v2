import { lazy, Suspense, useCallback, useEffect, useState, type ReactNode } from 'react';
import { CollaborationEntry, collaborationPath, type Seed } from './collaboration/model';
import { authHeader, request, TENANT_ID } from './api/client';
import ManagedApps from './ManagedApps';
import { APP_BASE } from './lib/app-path';

import { notify } from '@/components/ui/app-toast';

const WorkBoard = lazy(()=>import('./WorkBoard'));

type Pending = {id:string; target:string; operation:string; content:string; previous:string; session:string};

export default function BluejayPanel({children}: {children: ReactNode}) {
  const [access, setAccess] = useState({enabled: false, history: false});
  const [seed, setSeed] = useState<Seed>();
  useEffect(() => {
    let live = true;
    request<typeof access>(collaborationPath + '/availability')
      .then(value => { if (live && value) setAccess(value); })
      .catch(() => {}); // Compatible with the RC6 server.
    return () => { live = false; };
  }, []);
  const [mention,mentionApp]=useState<{name:string;text:string}>();
  const [difyApps,setDifyApps]=useState<{agent_id:string;name:string;mode:string;endpoint:string}[]>([]);
  const [difyAgent,setDifyAgent]=useState('');
  const difyName=difyApps.find(app=>app.agent_id===difyAgent)?.name||difyApps[0]?.name||'';
  const [rc5Open,setRc5Open]=useState(false);
  useEffect(()=>{
    function openApp(e:Event){mentionApp((e as CustomEvent).detail);setBoard(false);setOpen(true)}
    window.addEventListener('bluejay-mention',openApp);
    return ()=>window.removeEventListener('bluejay-mention',openApp);
  },[]);
  useEffect(()=>{
    request<{configured:boolean;agent_id?:string;name?:string;apps?:{agent_id:string;name:string;mode:string;endpoint:string}[]}>('/api/bluejay/dify/info')
      .then(info=>{
        const list=info?.apps?.length?info.apps:(info?.configured&&info.name&&info.agent_id?[{agent_id:info.agent_id,name:info.name,mode:'',endpoint:''}]:[]);
        setDifyApps(list);
        if(info?.agent_id)setDifyAgent(info.agent_id);
      })
      .catch(()=>{});
  },[]);
  const [items,setItems]=useState<Pending[]>([]);
  const [board,setBoard]=useState(false);
  const [open,setOpen]=useState(false);
  const [query,setQuery]=useState('');
  const [inputs,setInputs]=useState('{}');
  const [answer,setAnswer]=useState('');
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  useEffect(()=>{
    let active=true;
    const load=()=>request<Pending[]>('/api/bluejay/exports').then(rows=>{
      if(active) setItems(rows);
    }).catch(()=>{if(active)setError('暂时无法同步本人确认');});
    const review = () => { setBoard(false); setOpen(true); void load(); };
    window.addEventListener('bluejay-drive-review', review);
    void load();
    const timer=setInterval(load,5000);
    return ()=>{active=false; clearInterval(timer); window.removeEventListener("bluejay-drive-review", review);};
  },[]);
  async function decide(id:string,choice:string){
    try {
      await request('/api/bluejay/exports/'+id+'/'+choice,{method:'POST'});
      if (choice === 'allow') notify.success('已完成本次文件操作');
      setItems(rows=>rows.filter(row=>row.id!==id));
      setError('');
    } catch {setError('请求已失效或文件发生变化，请重新发起。');}
  }
  const [conversation,setConversation]=useState('');
  const [file,setFile]=useState<File>();
  const [downloads,setDownloads]=useState<string[]>([]);
  const endpoint=(import.meta.env.VITE_API_BASE_URL||APP_BASE)+'/api/bluejay/dify';
  async function download(ticket:string){
    try{
      const response=await fetch(endpoint+'/download',{method:'POST',headers:{...authHeader(),'Content-Type':'application/json'},body:JSON.stringify({ticket,agent_id:difyAgent})});
      if(!response.ok)throw Error();
      const a=document.createElement('a');
      a.href=URL.createObjectURL(await response.blob());a.download='Dify-result';
      a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000);
    }catch{setError('文件已过期或不属于当前应用。');}
  }
  async function send(textOverride?: string, agentOverride?: string){
    const text = typeof textOverride === 'string' ? textOverride : query;
    const activeAgent = agentOverride ?? difyAgent;
    if(!text.trim()) return;
    setBusy(true);setAnswer('');setError('');
    try {
      setDownloads([]);
      let attachment='';
      const form=JSON.parse(inputs);
      if(file){
        const data=new FormData();data.set('file',file);data.set('agent_id',activeAgent);
        const upload=await fetch(endpoint+'/upload',{method:'POST',headers:authHeader(),body:data});
        if(!upload.ok){setError('上传失败，请检查文件类型和大小（最多 10 MB）。');return;}
        attachment=(await upload.json()).attachment;
      }
      const response=await fetch(endpoint,{
        method:'POST',headers:{...authHeader(),'Content-Type':'application/json'},
        body:JSON.stringify({query:text,inputs:form,conversation,attachment,agent_id:activeAgent})
      });
      if(!response.ok||!response.body) throw Error();
      const reader=response.body.pipeThrough(new TextDecoderStream()).getReader();
      let buffer='';
      for(;;){
        const {value,done}=await reader.read();
        if(done) throw Error();
        buffer+=value;
        const lines=buffer.split('\n');
        buffer=lines.pop()||'';
        for(const line of lines){
          const event=JSON.parse(line);
          if(event.error) {setError(event.error); return;}
          if(event.done){setConversation(event.conversation||'');setDownloads(event.files||[]);setQuery('');setFile(undefined);return;}
          setAnswer(old=>old+event.delta);
        }
      }
    }catch{setError('请检查表单 JSON、登录状态和 Dify 连接。');}
    finally{setBusy(false);}
  }
  useEffect(()=>{
    if(!mention) return;
    const app = difyApps.find(item=>item.name===mention.name);
    if(!app) return;
    const text = mention.text;
    mentionApp(undefined);
    setDifyAgent(app.agent_id);
    setOpen(true);
    setBoard(false);
    setRc5Open(true);
    setQuery(text);
    if(!text.trim()){setError('请在 @Dify:'+app.name+' 后换行填写任务。');return;}
    void send(text, app.agent_id);
  },[mention,difyApps]);
  const openBoard = useCallback((initial?: Seed) => {
    setSeed(initial);
    setOpen(false);
    setBoard(true);
  }, []);
  return <CollaborationEntry.Provider value={access.enabled ? openBoard : null}>
  {children}
  <aside className="fixed right-5 bottom-20 z-50 flex flex-col items-end gap-2 text-sm">
    {board&&<Suspense fallback={<span role="status">正在打开工作台…</span>}>
      <WorkBoard close={()=>{setBoard(false);setSeed(undefined);}} seed={seed}
        collaboration={access.enabled || access.history}/>
    </Suspense>}
    {open&&<section className="max-h-[68vh] w-[min(390px,90vw)] space-y-3 overflow-auto rounded-2xl border bg-white p-5 text-slate-800 shadow-xl">
      {items.map(item=><article key={item.id} className="space-y-2 rounded-xl border border-amber-300 bg-amber-50 p-3">
        <strong>本人确认 · {item.operation==='drive_mkdir'?'新建目录':item.operation==='delete'?'删除文件':item.operation.startsWith('drive_')||item.previous==='absent'?'新建文件':'覆盖文件'}</strong>
        <p className="break-all">{item.target}</p><small>来源会话 {item.session}</small>
        <pre className="max-h-44 overflow-auto whitespace-pre-wrap">{item.content}</pre>
        <button className="mr-4 text-red-700" onClick={()=>decide(item.id,'deny')}>拒绝</button>
        <button onClick={()=>decide(item.id,'allow')}>仅允许本次</button>
      </article>)}
      <ManagedApps mention={mention}/>
      <details open={rc5Open} onToggle={e=>setRc5Open(e.currentTarget.open)}><summary>RC5 兼容应用</summary>
      {difyApps.length>1&&<label className="block">应用
        <select aria-label="应用" className="w-full rounded-lg border p-2" value={difyAgent} onChange={e=>{setDifyAgent(e.target.value);setConversation('');setAnswer('');setDownloads([]);}}>
          {difyApps.map(app=><option key={app.agent_id} value={app.agent_id}>{app.name}</option>)}
        </select>
      </label>}
      {difyName&&<small className="block">对话中输入 @Dify:{difyName}，换行填写任务；下方也是同一应用。</small>}
      {conversation&&<button disabled={busy} className="text-blue-700" onClick={()=>{setConversation('');setAnswer('');setDownloads([]);}}>结束当前会话并新建</button>}
      <textarea className="w-full rounded-lg border p-2" aria-label="任务" placeholder="交给应用员工的任务" value={query} onChange={e=>setQuery(e.target.value)}/>
      <label>表单参数 JSON<input className="w-full rounded-lg border p-2" value={inputs} onChange={e=>setInputs(e.target.value)}/></label>
      <input aria-label="附加文件" className="w-full" type="file" key={file?.name||'empty'} disabled={busy} onChange={e=>setFile(e.target.files?.[0])}/>
      {file&&<button onClick={()=>setFile(undefined)}>移除 {file.name}</button>}
      {downloads.map((ticket,i)=><button key={ticket} className="block text-blue-700" onClick={()=>download(ticket)}>下载结果文件 {i+1}</button>)}
      <button disabled={busy||!query.trim()} className="rounded-lg bg-blue-700 px-4 py-2 text-white disabled:opacity-50" onClick={()=>void send()}>{busy?'执行中…':'发送'}</button>
      <p role="status" className="whitespace-pre-wrap">{answer}</p>
      </details>
      {error&&<p role="alert" className="text-red-700">{error}</p>}
    </section>}
    <button className="rounded-full border bg-white px-4 py-2 text-blue-800 shadow" onClick={()=>openBoard()}>协作工作台</button>
    <button className="rounded-full border bg-white px-4 py-2 text-blue-800 shadow" onClick={()=>setOpen(!open)}>{open?'收起': '应用员工'} · 本人确认 {items.length}</button>
  </aside></CollaborationEntry.Provider>;
}
