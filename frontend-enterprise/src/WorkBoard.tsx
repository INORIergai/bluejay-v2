import { useEffect, useState } from 'react';
import { ArrowUpRight, ChartColumn, Columns3, UsersRound, X } from 'lucide-react';
import { Dialog } from 'radix-ui';
import CollaborationPane from './collaboration/CollaborationPane';
import type { Seed } from './collaboration/model';
import './collaboration/workspace.css';
import { APP_BASE } from './lib/app-path';
import { request } from './api/client';

type Row={id:string;title:string;kind:string;agent:string;agent_id:string;status:string;tokens:number|null;source?:string;dify:boolean;collaboration_id?:string};
type Detail={events:{label:string;time:string;tokens:number|null}[];answer:string};
const columns=[['pending','待处理'],['running','进行中'],['failed','失败'],['completed','已完成']];
const link=(id:string)=>APP_BASE+'/workspace/chat/'+encodeURIComponent(id);
export default function WorkBoard({close, collaboration, seed}:{close:()=>void;collaboration?:boolean;seed?:Seed}){
 const [rows,setRows]=useState<Row[]>([]);
 const [selected,select]=useState<Row>();
 const [preferred,setTab]=useState<'work'|'board'|'usage'>('work');
 const tab=preferred==='work' && !collaboration ? 'board' : preferred;
 const [target,setTarget]=useState<{id:string}>();
 const usage=tab==='usage';
 function openRow(row:Row){
   if(collaboration && row.collaboration_id){
     setTarget({id:row.collaboration_id});
     select(undefined);
     setTab('work');
   } else select(row);
 }
 const [detail,setDetail]=useState<Detail>();
 const [error,setError]=useState('');
 useEffect(()=>{
   let live=true;
   const load=()=>request<Row[]>('/api/bluejay/board').then(data=>{if(live){setRows(data);setError('');}}).catch(()=>{if(live)setError('看板读取失败');});
   void load();const timer=setInterval(load,4000);
   return ()=>{live=false;clearInterval(timer);};
 },[]);
 useEffect(()=>{
   setDetail(undefined);
   if(!selected)return;
   let live=true;
   request<Detail>('/api/bluejay/trace/'+encodeURIComponent(selected.id)).then(d=>{if(live)setDetail(d);}).catch(()=>{if(live)setError('记录不可用');});
   return ()=>{live=false;};
 },[selected,rows]);
 const totals=new Map<string,{name:string;count:number;tokens:number;measured:number}>();
 for(const r of rows){
   const v=totals.get(r.agent_id)||{name:r.agent,count:0,tokens:0,measured:0};
   v.count++;if(r.tokens!==null){v.tokens+=r.tokens;v.measured++;}
   totals.set(r.agent_id,v);
 }
 return <Dialog.Root open onOpenChange={opened=>{if(!opened)close()}}>
 <Dialog.Portal>
 <Dialog.Overlay className="bj-work-shade"/>
 <Dialog.Content className="bj-work" aria-describedby={undefined} onEscapeKeyDown={e=>{
   if(selected){e.preventDefault();select(undefined)}
 }}>
 <header className="bj-work-header">
   <Dialog.Title>协作工作台</Dialog.Title>
   <nav aria-label="工作台视图">
     {collaboration&&<button aria-pressed={tab==='work'} onClick={()=>{select(undefined);setTab('work')}}><UsersRound size={17}/>智能协作</button>}
     <button aria-pressed={tab==='board'} onClick={()=>{select(undefined);setTab('board')}}><Columns3 size={17}/>任务看板</button>
     <button aria-pressed={usage} onClick={()=>{select(undefined);setTab('usage')}}><ChartColumn size={17}/>用量统计</button>
   </nav>
   <Dialog.Close aria-label="关闭工作台"><X size={20}/></Dialog.Close>
 </header>
 {collaboration&&<div className="bj-work-body" hidden={tab!=='work'}>
   <CollaborationPane seed={seed} target={target} titles={new Map(rows.map(r=>[r.id,r.title]))}/>
 </div>}
 {tab!=='work'&&<section className="overflow-y-auto bg-slate-50 p-5 text-sm text-slate-800">
 {error&&<p role="alert">{error}</p>}
 {usage?<><p className="mb-4 text-slate-500">最近 100 个会话 · 仅汇总已上报的 Token，未上报显示为 —</p>
 <div className="mb-6 grid gap-3 sm:grid-cols-3">{[...totals].map(([id,v])=><div key={id} className="rounded-xl border bg-white p-4">{v.name}<div className="my-2 text-2xl font-semibold">{v.measured?v.tokens.toLocaleString():'—'}</div>{v.measured} / {v.count} 个会话有用量</div>)}</div></>
 :<div className="mb-6 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">{columns.map(([status,label])=>{
 const items=rows.filter(r=>(r.kind==='转交'||r.collaboration_id)&&r.status===status);
 return <div key={status} className="min-h-36 rounded-xl bg-slate-100 p-3"><h3 className="mb-3 font-medium">{label} · {items.length}</h3>
 {items.map(r=><button key={r.id} onClick={()=>openRow(r)} className="mb-2 grid w-full gap-3 rounded-xl border bg-white p-3 text-left shadow-sm hover:border-blue-400"><b className="break-all">{r.title}</b><span className="text-xs text-slate-500">{r.agent} · {r.tokens??'—'} Token</span></button>)}
 {!items.length&&<p className="py-4 text-center text-xs text-slate-400">暂无任务</p>}</div>;})}</div>}
 <h3 className="mb-2 font-medium">{usage?'按任务与会话查看':'最近会话与讨论串'}</h3>
 {rows.map(r=><button key={r.id} onClick={()=>openRow(r)} className="flex w-full items-center gap-3 border-b bg-white p-3 text-left hover:bg-blue-50">
 <span className="rounded bg-blue-50 px-2 text-xs text-blue-700">{r.kind}</span><span className="min-w-0 flex-1 truncate">{r.title}</span><span>{r.agent}</span><span className="w-24 text-right">{r.tokens??'—'} Token</span><ArrowUpRight size={15}/></button>)}
 {selected&&<aside className="fixed inset-y-0 right-0 w-[min(400px,100vw)] overflow-y-auto border-l bg-white p-5 shadow-xl">
 <button onClick={()=>select(undefined)} className="float-right" aria-label="关闭详情"><X size={18}/></button>
 <h3 className="mb-3 mr-6 font-semibold">{selected.title}</h3>
 <div className="mb-5 flex gap-3 text-blue-700">{!selected.dify&&<a href={link(selected.id)}>打开会话</a>}{selected.source&&<a href={link(selected.source)}>返回来源</a>}</div>
 {detail?.answer&&<p className="mb-5 whitespace-pre-wrap break-words rounded-xl bg-slate-50 p-3">{detail.answer}</p>}
 <h4 className="mb-2 font-semibold">执行记录</h4>
 {detail?.events.map((e,i)=><div key={i} className="border-l-2 border-blue-200 p-3"><small>{e.time}</small><div>{e.label} {e.tokens!==null?e.tokens+' Token':''}</div></div>)}
 {!detail?.events.length&&<p>暂无执行记录</p>}</aside>}
 </section>}
 </Dialog.Content>
 </Dialog.Portal>
 </Dialog.Root>;
}
