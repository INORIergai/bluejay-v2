import { lazy, Suspense, useCallback, useEffect, useState, type ReactNode } from 'react';
import { CollaborationEntry, collaborationPath, type Seed } from './collaboration/model';
import { authHeader, request } from './api/client';
import {renderMarkdownBlocks} from './pages/chat/chatHelpers';
import ManagedApps from './ManagedApps';
import { endpoint, DifyFields, useDifyForm, downloadDify, type DifyApp } from './DifyFields';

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
  useEffect(()=>{
    function openApp(e:Event){mentionApp((e as CustomEvent).detail);setBoard(false);setOpen(true)}
    window.addEventListener('bluejay-mention',openApp);
    return ()=>window.removeEventListener('bluejay-mention',openApp);
  },[]);
  const [items,setItems]=useState<Pending[]>([]);
  const [board,setBoard]=useState(false);
  const [open,setOpen]=useState(false);
  const [query,setQuery]=useState('');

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
  const [apps,setApps]=useState<DifyApp[]>([]);
  const [aid,choose]=useState('');
  const form=useDifyForm(aid);
  const [managedMention,forward]=useState<typeof mention>();
  const [expanded,expand]=useState(false);
  function switchApp(id:string){
    choose(id);setConversation('');setDownloads([]);setAnswer('');setFile(undefined);setQuery('');setError('');
  }
  useEffect(()=>{
    if(!open)return;
    let live=true;
    Promise.all([request<DifyApp[]>('/api/bluejay/dify/apps'),request<{apps:{name:string;policy:{employee:boolean}}[]}>('/api/bluejay/catalog')])
      .then(([available,catalog])=>{
        if(!live)return;
        setApps(available);
        if(aid&&!available.some(a=>a.id===aid))switchApp('');
        if(!mention)return;
        const direct=available.filter(a=>a.name===mention.name);
        const managed=catalog.apps.filter(a=>a.policy.employee&&a.name===mention.name);
        if(direct.length+managed.length!==1){
          forward(undefined);switchApp('');setError('没有唯一匹配项，请按服务与应用标识手动选择。');expand(true);
        }else if(direct.length){
          switchApp(direct[0].id);setQuery(mention.text);expand(true);forward(undefined);
        }else{forward(mention);expand(false);}
        mentionApp(undefined);
      }).catch(()=>{if(live)setError('暂时无法加载应用，请刷新。')});
    return ()=>{live=false};
  },[open,mention]);
  async function send(){
    setBusy(true);setAnswer('');setError('');
    try {
      setDownloads([]);
      let attachment='';

      if(file){
        const data=new FormData();data.set('file',file);
        const upload=await fetch(endpoint+'/upload?agent_id='+encodeURIComponent(aid),{method:'POST',headers:authHeader(),body:data});
        if(!upload.ok){setError('上传失败，请检查文件类型和大小（最多 10 MB）。');return;}
        attachment=(await upload.json()).attachment;
      }
      const response=await fetch(endpoint,{
        method:'POST',headers:{...authHeader(),'Content-Type':'application/json'},
        body:JSON.stringify({query,inputs:form.inputs,conversation,attachment,agent_id:aid})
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
          if(event.done){if(event.notice)notify.warning(event.notice);setConversation(event.conversation||'');setDownloads(event.files||[]);setQuery('');setFile(undefined);return;}
          setAnswer(old=>old+event.delta);
        }
      }
    }catch{setError('响应未确认，请核对运行记录后再试。');}
    finally{setBusy(false);}
  }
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
      <ManagedApps mention={managedMention}/>
      <details open={expanded} onToggle={e=>expand(e.currentTarget.open)}><summary>Dify 应用</summary>
      <select aria-label="应用" value={aid} disabled={busy} className="w-full rounded-lg border p-2" onChange={e=>switchApp(e.target.value)}>
        <option value="">请选择应用</option>{apps.map(a=><option key={a.id} value={a.id}>{a.name} · {a.server} · {a.id.slice(-6)}</option>)}
      </select>
      <DifyFields form={form}/>
      {conversation&&<button disabled={busy} className="text-blue-700" onClick={()=>{setConversation('');setAnswer('');setDownloads([]);}}>结束当前会话并新建</button>}
      <textarea className="w-full rounded-lg border p-2" aria-label="任务" placeholder="交给应用员工的任务" value={query} onChange={e=>setQuery(e.target.value)}/>

      <input aria-label="附加文件" className="w-full" type="file" key={file?.name||'empty'} disabled={busy} onChange={e=>setFile(e.target.files?.[0])}/>
      {file&&<button onClick={()=>setFile(undefined)}>移除 {file.name}</button>}
      {downloads.map((ticket,i)=><button key={ticket} className="block text-blue-700" onClick={()=>downloadDify(aid,ticket)}>下载结果文件 {i+1}</button>)}
      <button disabled={busy||!aid||!!form.error||!query.trim()} className="rounded-lg bg-blue-700 px-4 py-2 text-white disabled:opacity-50" onClick={send}>{busy?'执行中…':'发送'}</button>
      <div role="status" className="bj-document">{renderMarkdownBlocks(answer,true,{offline:true})}</div>
      </details>
      {error&&<p role="alert" className="text-red-700">{error}</p>}
    </section>}
    <button className="rounded-full border bg-white px-4 py-2 text-blue-800 shadow" onClick={()=>openBoard()}>协作工作台</button>
    <button className="rounded-full border bg-white px-4 py-2 text-blue-800 shadow" onClick={()=>setOpen(!open)}>{open?'收起': '应用员工'} · 本人确认 {items.length}</button>
  </aside></CollaborationEntry.Provider>;
}
