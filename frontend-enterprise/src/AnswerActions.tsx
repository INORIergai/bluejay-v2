import { useContext, useRef, useState, useEffect } from 'react';
import { Copy, GitFork, MessageSquareReply, Send, Check, X, UsersRound } from 'lucide-react';
import { CollaborationEntry } from './collaboration/model';
import { copyTextToClipboard } from './lib/clipboard';
import { APP_BASE } from './lib/app-path';
import { request, TENANT_ID } from './api/client';
import BluejayMotion from './components/BluejayMotion';


type Employee = {id:string;name:string;metadata?:{runtime?:string}};
type Thread = {session_id:string;agent_id:string;offset:number};
type Result = {session_id:string;reply:string};

export default function AnswerActions({session,id,text,personal}:{
  session:string;id:string;text:string;personal:boolean
}) {
  const [thread,setThread]=useState<Thread>();
  const collaborate = useContext(CollaborationEntry);
  const dialog=useRef<HTMLDialogElement>(null);
  const [agents,setAgents]=useState<Employee[]>([]);
  const [note,setNote]=useState('');
  const [excerpt,setExcerpt]=useState('');
  const [target,setTarget]=useState('');
  const [instructions,setInstructions]=useState('');
  const [pending,setPending]=useState(false);
  const [result,setResult]=useState<Result>();
  const [copied,setCopied]=useState(false);
  const nonce=useRef('');
  const url=(sid:string)=>APP_BASE+'/workspace/chat/'+encodeURIComponent(sid);
  const button='inline-flex items-center gap-1 rounded-lg px-2 py-1.5 text-xs text-slate-500 hover:bg-blue-50 hover:text-blue-700 focus-visible:ring-2 disabled:opacity-50';
  async function copy(){
    try{await copyTextToClipboard(text);setCopied(true);setNote('');setTimeout(()=>setCopied(false),1800);}
    catch{setNote('无法访问剪贴板，请选择正文复制');}
  }
  async function branch(kind:string){
    setPending(true);setNote('');
    try{
      const child=await request<Thread>('/api/bluejay/answers/'+encodeURIComponent(session)+'/'+encodeURIComponent(id)+'/'+kind,{method:'POST'});
      if(kind==='thread'){setThread(child);setPending(false);}
      else window.location.assign(url(child.session_id));
    } catch (error) {
      const status = (error as {status?: number})?.status;
      const detail = error instanceof Error ? error.message : '';
      setNote(status === 404 && /Not Found|404/i.test(detail)
        ? '服务端缺少回答操作接口，请重启 Bluejay 后端。'
        : status === 401 ? '登录已过期，请重新登录。'
        : status && status < 500 ? detail : '暂时无法打开，请检查服务连接后重试。');
      setPending(false);
    }
  }
  async function open(){
    dialog.current?.showModal();
    if(result||pending)return;
    nonce.current=Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2,'0')).join('');setTarget('');setNote('');setExcerpt(text);
    try{
      const rows=await request<Employee[]>('/api/chat/agents?tenant_id='+TENANT_ID);
      const managed=await request<{apps:{id:string;name:string;policy:{employee:boolean}}[]}>('/api/bluejay/catalog').catch(()=>({apps:[]}));
      setAgents([...rows.map(row=>row.metadata?.runtime==="dify"?{...row,id:"dify:"+row.id}:row),...managed.apps.filter(a=>a.policy.employee).map(a=>({id:'catalog:'+a.id,name:'@'+a.name}))]);
    }catch{setNote('无法读取可用员工');}
  }
  async function dispatch(){
    setPending(true);setNote('');
    try{
      const data=await request<Result>('/api/bluejay/dispatch',{method:'POST',body:JSON.stringify({
        source:session,message:id,target,excerpt,instruction:instructions,nonce:nonce.current
      })});
      setResult(data);
    }catch{setNote('未收到结果，请先查看看板。确认失败后可重新转交。');}
    finally{setPending(false);}
  }
  return <>
    <button className={button} onClick={copy} title="复制回答">{copied?<Check size={15}/>:<Copy size={15}/>}{copied?'已复制':'复制'}</button>
    {personal&&session&&<>
      <button className={button} disabled={pending} title="从此处新建独立会话" onClick={()=>branch('branch')}><GitFork size={15}/>分支</button>
      <button className={button} disabled={pending} title="在此回答下继续讨论" onClick={()=>branch('thread')}><MessageSquareReply size={15}/>讨论串</button>
      <button className={button} onClick={open} title="钩子 · 交给员工或 Dify 继续处理"><Send size={15}/>{result?'查看结果':'钩子转交'}</button>
      {collaborate && <button className={button} onClick={()=>collaborate({material:text})} title="将此回答作为参考材料，确认后开始"><UsersRound size={15}/>智能协作</button>}
    </>}
    {note&&!dialog.current?.open&&<span role="status" className="text-xs text-amber-800">{note}</span>}
    {thread&&<Discussion thread={thread} source={text} close={()=>setThread(undefined)}/>}
    <dialog ref={dialog} aria-label="钩子转交" className="m-auto w-[min(92vw,520px)] rounded-2xl border-0 bg-white p-6 text-sm text-slate-800 shadow-2xl backdrop:bg-slate-950/30">
      <div className="mb-4 flex items-center justify-between"><strong className="text-lg">{result?'处理结果':'转交这条回答'}</strong>
        <button aria-label="关闭转交" onClick={()=>dialog.current?.close()}><X size={18}/></button></div>
      {result?<><p className="max-h-[52vh] overflow-auto whitespace-pre-wrap">{result.reply}</p>
        <div className="mt-4 flex gap-4 text-blue-700">{!target.startsWith('catalog:')&&!target.startsWith('dify:')&&<a href={url(result.session_id)}>打开独立会话</a>}
        <button onClick={()=>{setResult(undefined);setTarget('');nonce.current=Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2,'0')).join('');setInstructions('');}}>再次转交</button></div></>
        :<fieldset disabled={pending} className="grid gap-4">
          <label>接收方<select className="mt-1 w-full rounded-lg border p-2" value={target} onChange={e=>setTarget(e.target.value)}>
            <option value="" disabled>请选择接收方</option>{agents.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}

          </select></label>
          <label>仅发送以下正文与要求，不含历史消息和附件<textarea className="mt-1 h-32 w-full rounded-lg border p-3" value={excerpt} onChange={e=>setExcerpt(e.target.value)}/></label>
          <label>处理要求<textarea className="mt-1 w-full rounded-lg border p-3" value={instructions} onChange={e=>setInstructions(e.target.value)} placeholder="例如，整理成给项目负责人的摘要"/></label>
          <button className="flex items-center justify-center rounded-lg bg-blue-700 py-2.5 text-white disabled:opacity-60" disabled={!target||!excerpt.trim()||!instructions.trim()} onClick={dispatch}>{pending?<><BluejayMotion executing size={28}/>处理中，可关闭并在看板查看</>:'确认转交'}</button>
        </fieldset>}
      {note&&<p role="alert" className="mt-3 text-red-700">{note}</p>}
    </dialog>
  </>;
}


function Discussion({thread,source,close}:{thread:Thread;source:string;close:()=>void}){
  const dialog=useRef<HTMLDialogElement>(null);
  const [messages,setMessages]=useState<{role:string;content:string}[]>([]);
  const [input,setInput]=useState('');
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  async function load(){
    const rows=await request<typeof messages>('/api/chat/sessions/'+thread.session_id+'/messages?tenant_id='+TENANT_ID);
    setMessages(rows.filter(m=>['assistant','user'].includes(m.role)).slice(thread.offset));
  }
  useEffect(()=>{
    dialog.current?.showModal();
    load().catch(()=>setError('加载讨论失败'));
  },[thread]);
  async function send(){
    setBusy(true);setError('');
    try{
      const r=await request<Result&{runtime_error_code?:string}>('/api/chat/turn',{method:'POST',body:JSON.stringify({
        tenant_id:TENANT_ID,session_id:thread.session_id,agent_id:thread.agent_id,message:input
      })});
      if(r.runtime_error_code)throw Error();
      setInput('');await load();
    }catch{setError('回复未完成，请在独立会话中查看。');}
    finally{setBusy(false);}
  }
  return <dialog ref={dialog} onClose={close} aria-label="回答讨论串" className="ml-auto mr-0 h-dvh max-h-dvh w-[min(96vw,460px)] border-0 bg-white p-0 text-sm text-slate-800 shadow-xl backdrop:bg-slate-950/10">
    <div className="flex h-full flex-col gap-4 p-5">
      <div className="flex items-center gap-3"><strong className="mr-auto text-base">讨论串</strong>
        <a className="text-blue-700" href={APP_BASE+'/workspace/chat/'+thread.session_id}>独立打开</a>
        <button aria-label="关闭讨论" onClick={close}><X size={18}/></button></div>
      <div className="max-h-40 overflow-auto whitespace-pre-wrap rounded-lg border-l-2 border-blue-500 bg-slate-50 p-3">{source}</div>
      <div className="flex-1 overflow-auto" aria-live="polite">
        {!messages.length&&<p className="text-xs text-slate-500">从这条回答继续，之后的主对话不会带入。</p>}
        {messages.map((m,i)=><div key={i} className={'my-3 whitespace-pre-wrap rounded-lg p-3 '+(m.role==='user'?'ml-8 bg-blue-50':'mr-8 bg-slate-50')}>{m.content}</div>)}
        {busy&&<BluejayMotion alt="正在思考"/>}
        {error&&<p role="alert">{error}</p>}
      </div>
      <textarea className="rounded-xl border p-3" value={input} disabled={busy} placeholder="在讨论串中追问" onChange={e=>setInput(e.target.value)}/>
      <button className="rounded-lg bg-blue-700 py-2 text-white disabled:opacity-50" disabled={busy||!input.trim()} onClick={send}>发送追问</button>
    </div>
  </dialog>;
}
