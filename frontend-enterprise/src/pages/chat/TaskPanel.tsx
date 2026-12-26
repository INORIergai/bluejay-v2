import { lazy, Suspense, useEffect, useState } from 'react';
import DocumentPreview from './DocumentPreview';
import { PanelRight, X, FileText, Download, ArrowLeft } from 'lucide-react';
import { api } from '@/api/client';
import type { HarnessWorkspaceArtifact as File } from '@/types';
import type { UseChatSession } from './useChatSession';
import { harnessWorkspaceArtifacts } from './chatHelpers';
import { artifactApiPath } from './components/HarnessArtifactDownloads';

const PdfPreview=lazy(()=>import('./PdfPreview'));

type Activity={steps:{label:string;status:string}[];jobs:{id:string;title:string;agent:string;status:string}[]};
type Block={text?:string;style?:string;slide?:number;rows?:string[][]};
const names:Record<string,string>={completed:'已完成',done:'已完成',running:'执行中',failed:'失败',queued:'排队中',pending:'等待中',cancelled:'已取消'};
const filename=(f:File)=>f.display_name||f.path.split('/').pop()||f.path;
const key=(f:File)=>JSON.stringify([f.task_frame_id,f.path,f.sha256]);

function Preview({file,url}:{file:File;url:string}){
 const ext=file.path.split('.').pop()?.toLowerCase()||'';
 const [blocks,setBlocks]=useState<Block[]>([]);
 const [pdf,setPdf]=useState<Blob>();
 const [src,setSrc]=useState('');
 const [note,setNote]=useState('加载中…');
 const image=['png','jpg','jpeg','gif','webp'].includes(ext);
 const office=['docx','pptx','xlsx'].includes(ext);
 useEffect(()=>{
  let active=true,object='';
  async function load(){
   if((file.size||0)>8388608){setNote('文件超过 8 MB，请下载原件。');return;}
   if(office){
    const data=await api.get<{blocks:Block[]}>(url+'&preview=true');
    if(active)setBlocks(data.blocks);
   }else{
    const blob=await api.blob(url);
    if(!active)return;
    if(blob.size>8388608){setNote('文件超过 8 MB，请下载原件。');return;}
    if(ext==='pdf')setPdf(blob);
    else if(image){
     object=URL.createObjectURL(blob.slice(0,blob.size,'image/'+(ext==='jpg'?'jpeg':ext)));
     setSrc(object);
    }else if('txt md markdown py js jsx css ts tsx html htm svg json csv sql yaml yml log xml go java rs sh'.split(' ').includes(ext)){
     const text=await blob.text();
     if(active)setBlocks([{text}]);
    }else throw Error();
   }
   if(active)setNote('');
  }
  load().catch(()=>{if(active)setNote('无法预览此文件，请下载原件。')});
  return ()=>{active=false;if(object)URL.revokeObjectURL(object)};
 },[url]);
 async function save(){
  try{
   const blob=await api.blob(url),link=document.createElement('a');
   link.href=URL.createObjectURL(blob);link.download=filename(file);link.click();
   setTimeout(()=>URL.revokeObjectURL(link.href),30000);
  }catch{setNote('下载失败，请核对文件状态。')}
 }
 return <div className="p-4">
  <div className="mb-4 flex items-center gap-2"><FileText size={16}/><strong className="min-w-0 flex-1 truncate">{filename(file)}</strong>
  <button className="flex items-center gap-1 text-blue-700" onClick={save}><Download size={14}/>下载</button></div>
  {note&&<p role="status">{note}</p>}
  {src&&<img src={src} alt={filename(file)}/>}
  {pdf&&<Suspense fallback={<p>加载中…</p>}><PdfPreview file={pdf}/></Suspense>}
  {office&&<p className="mb-3 text-xs text-slate-500">内容摘录 · 完整排版请下载原件</p>}
  {blocks.length>0&&'html htm svg md markdown csv json yaml yml xml'.split(' ').includes(ext)?<DocumentPreview ext={ext} text={blocks[0].text||''}/>:blocks.map((b,i)=><article key={i} className={b.slide?'mb-3 rounded-xl border bg-white p-4 shadow-sm':'mb-3'}>
   {b.slide&&<small className="text-blue-600">第 {b.slide} 页</small>}
   {b.text&&<div className={'whitespace-pre-wrap break-words '+(office?b.style?.match(/Title|Heading/)?'text-lg font-semibold text-blue-900':'leading-7':'font-mono text-xs leading-6')}>{b.text}</div>}
   {b.rows&&<div className="overflow-auto"><table className="w-full text-xs">{<tbody>{b.rows.map((r,j)=><tr key={j} className={j?'':'bg-blue-50 font-semibold'}>{r.map((v,k)=><td key={k} className="min-w-20 border border-slate-200 p-2">{v}</td>)}</tr>)}</tbody>}</table></div>}
  </article>)}
 </div>
}

export default function TaskPanel({chat}:{chat:UseChatSession}){
 const sid=chat.activeConversationId||'';
 const [open,toggle]=useState(false),[selected,select]=useState('');
 const [activity,set]=useState<Activity>(),[failed,fail]=useState(false);
 const files=[...new Map(chat.displayedMessages.filter(m=>m.role==='assistant').flatMap(m=>harnessWorkspaceArtifacts(m)).map(f=>[key(f),f])).values()].reverse();
 const file=files.find(f=>key(f)===selected);
 useEffect(()=>{
  const show=(e:Event)=>{const detail=(e as CustomEvent).detail;if(detail.session===sid){select(key(detail.file));toggle(true)}};
  window.addEventListener('bluejay-preview',show);
  return ()=>window.removeEventListener('bluejay-preview',show);
 },[sid]);
 useEffect(()=>{
  if(!open||!sid||sid.startsWith('draft:')||chat.currentSession?.team_id)return;
  let active=true;
  const load=()=>api.get<Activity>('/api/bluejay/activity/'+encodeURIComponent(sid)).then(a=>{if(active){set(a);fail(false)}}).catch(()=>{if(active)fail(true)});
  void load();const timer=setInterval(load,4500);
  return ()=>{active=false;clearInterval(timer)};
 },[open,sid,chat.currentSessionRunning]);
 useEffect(()=>{function close(e:KeyboardEvent){if(e.key==='Escape')toggle(false)}window.addEventListener('keydown',close);return()=>window.removeEventListener('keydown',close)},[]);
 const jobs=activity?.jobs||[],steps=activity?.steps||[];
 return <>
 <button aria-label="任务与交付物" aria-expanded={open} onClick={()=>toggle(!open)} className="inline-flex items-center gap-1.5 rounded-full border border-slate-200 bg-white px-3 py-1.5 text-xs text-slate-600 hover:bg-blue-50"><PanelRight size={15}/><span className="hidden sm:inline">{chat.currentSessionRunning?'执行中':'任务'}</span>{files.length>0&&<span className="text-blue-600">{files.length}</span>}</button>
 {open&&<aside aria-label="任务详情" className={'fixed inset-y-3 right-3 z-[60] flex max-w-[calc(100vw-24px)] flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white text-left text-sm font-normal text-slate-700 shadow-xl '+(file?'w-[620px]':'w-[352px]')}>
 <div className="flex items-center gap-2 border-b border-slate-100 p-4 font-semibold">{file&&<button aria-label="返回任务" onClick={()=>select('')}><ArrowLeft size={17}/></button>}{file?'交付物预览':'任务详情'}<button className="ml-auto" aria-label="关闭任务详情" onClick={()=>toggle(false)}><X size={18}/></button></div>
 <div className="min-h-0 overflow-auto">
 {file?<Preview key={key(file)} file={file} url={artifactApiPath(file,chat.tenantId,sid)}/>:<div className="divide-y divide-slate-100 px-4 [&_details]:py-4 [&_summary]:mb-2 [&_summary]:cursor-pointer [&_summary]:font-medium">
 <details open><summary>工作环境</summary><p>{chat.displayedAgent?.name||'通用工作区'}</p><p className="mt-1 truncate text-xs text-slate-500">{chat.selectedModelConfig?.name||'默认模型'} · 会话工作区</p></details>
 <details open><summary>当前进度 · {chat.currentSessionRunning?'执行中':'无运行任务'}</summary>
 {failed&&<p>暂时无法同步任务</p>}
 {steps.map((s,i)=><p key={i} className="my-2 flex gap-2"><span className="shrink-0 text-xs text-blue-700">{names[s.status]||s.status}</span>{s.label}</p>)}
 {!steps.length&&!failed&&<p className="text-xs text-slate-500">执行记录随对话更新</p>}</details>
 <details open><summary>后台转交 · {jobs.length}</summary>{jobs.map(j=><button key={j.id} className="block w-full truncate py-2 text-left hover:text-blue-700" onClick={()=>chat.openSession(j.id)}>{names[j.status]||j.status} · {j.agent} · {j.title}</button>)}</details>
 <details open><summary>交付物 · {files.length}</summary>{files.map(f=><button key={key(f)} onClick={()=>select(key(f))} className="flex w-full items-center gap-2 rounded-lg p-2 text-left hover:bg-blue-50"><FileText size={16}/><span className="truncate">{filename(f)}</span></button>)}{!files.length&&<p className="text-xs text-slate-500">生成的文件将在这里显示</p>}</details>
 </div>}
 </div></aside>}
 </>
}
