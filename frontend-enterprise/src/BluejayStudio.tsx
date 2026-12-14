import {useEffect,useState} from 'react';
import {BookOpen, WandSparkles, X} from 'lucide-react';
import {request,TENANT_ID} from './api/client';
import {APP_BASE} from './lib/app-path';
import jay from './assets/bluejay.svg';
import BluejayMotion from './components/BluejayMotion';

type Skill={id:string;name:string;agent:string;body:string;status:string;mine:boolean;review:boolean};
const statuses:Record<string,string>={official:'官方',private:'仅自己',pending:'待审核',public:'全员可用',rejected:'已退回'};
const field='mt-1 mb-3 w-full rounded-lg border bg-white p-2';
const btn='rounded-lg bg-blue-700 px-4 py-2 text-white disabled:opacity-50';
export function SkillStudio(){
 const [open,show]=useState(false);
 const [name,setName]=useState('');
 const [tags,setTags]=useState('');
 const [body,setBody]=useState('');
 const [question,ask]=useState('');
 const [session,setSession]=useState('');
 const [rows,setRows]=useState<Skill[]>([]);
 const [busy,setBusy]=useState(false);
 const [note,setNote]=useState('');
 async function load(){setRows(await request<Skill[]>('/api/bluejay/skills'));}
 useEffect(()=>{if(open)load().catch(()=>setNote('读取技能失败'));},[open]);
 async function run(fn:()=>Promise<void>){
   setBusy(true);setNote('');
   try{await fn();}catch{setNote('操作未完成，请检查权限和配置后重试。');}finally{setBusy(false);}
 }
 function generate(){return run(async()=>{
   const r=await request<{session_id:string;reply:string;runtime_error_code?:string}>('/api/chat/turn',{method:'POST',body:JSON.stringify({
     tenant_id:TENANT_ID,agent_id:'bluejay-workspace',session_id:session||undefined,
     message:'请仅起草可复用的技能 Markdown 正文，禁止实际执行任务。技能名：'+name+'\n原稿：'+body+'\n修改要求：'+question
   })});
   if(r.runtime_error_code)throw Error();
   setBody(r.reply);setSession(r.session_id);ask('');
 });}
 function save(submit:boolean){return run(async()=>{
   await request('/api/bluejay/skills',{method:'POST',body:JSON.stringify({name,tags:tags.split(/[,，]/).map(t=>t.trim()).filter(Boolean),body,submit})});
   setName('');setBody('');setTags('');setSession('');ask('');setNote(submit?'已提交管理员审核':'已绑定个人技能助手');await load();
 });}
 function act(row:Skill,action:string){return run(async()=>{
   await request('/api/bluejay/skills/'+row.id+'/'+action,{method:'POST'});await load();
 });}
 return <>
 <div className="mt-5 flex flex-wrap items-center gap-4 rounded-2xl border border-blue-100 bg-gradient-to-r from-blue-50 to-white p-5 text-sm">
 <img src={jay} width="54" alt=""/><div className="mr-auto"><h2 className="text-lg font-semibold">AI 员工广场</h2><p className="text-slate-600">选择员工开始对话，或将已有回答转交给其他员工。</p></div>
 <a href={APP_BASE+'/workspace/chat'} className="text-blue-700">通用工作区</a>
 <button className={btn} onClick={()=>show(true)}><BookOpen className="mr-2 inline" size={16}/>公司技能市场</button></div>
 {open&&<div className="fixed inset-0 z-[80] overflow-auto bg-slate-950/25 p-5 text-sm">
 <section className="mx-auto max-w-5xl rounded-2xl bg-white p-6 shadow-xl">
 <button aria-label="关闭技能市场" className="float-right" onClick={()=>show(false)}><X/></button>
 <h2 className="mb-5 text-xl font-semibold">公司技能市场</h2>
 <div className="grid gap-7 md:grid-cols-2">
 <fieldset disabled={busy}><h3 className="mb-3 font-semibold">新建个人技能</h3>
 <label>名称<input className={field} value={name} onChange={e=>setName(e.target.value)}/></label>
 <label>标签<input className={field} placeholder="用逗号分隔" value={tags} onChange={e=>setTags(e.target.value)}/></label>
 <label>指令正文<textarea className={field+' h-40'} value={body} onChange={e=>setBody(e.target.value)}/></label>
 <div className="mb-4 rounded-xl bg-blue-50 p-3">
 <label>AI 辅助起草与修改<input className={field} value={question} onChange={e=>ask(e.target.value)} placeholder="希望助手完成什么？"/></label>
 <button disabled={!question.trim()} className="flex items-center gap-2 text-blue-700" onClick={generate}>{busy?<BluejayMotion size={22}/>:<WandSparkles size={16}/>} {session?'继续修改':'生成草稿'}</button></div>
 <button disabled={!name.trim()||!body.trim()} className={btn} onClick={()=>save(false)}>保存为个人技能</button>
 <button disabled={!name.trim()||!body.trim()} className="ml-4 text-blue-700" onClick={()=>save(true)}>申请公开</button>
 </fieldset>
 <div><h3 className="mb-3 font-semibold">已发布、个人与待审核技能</h3>
 {!rows.length&&<p className="text-slate-500">暂时没有可见技能</p>}
 {rows.map(row=><details key={row.id} className="mb-3 rounded-xl border p-3"><summary className="cursor-pointer">{row.name}<span className="float-right text-xs text-blue-700">{statuses[row.status]}</span></summary>
 <pre className="my-3 whitespace-pre-wrap break-words bg-slate-50 p-3">{row.body}</pre>
 <div className="flex gap-3 text-blue-700">
 {['official','public'].includes(row.status)&&<button onClick={()=>{setName(row.name);setBody(row.body.replace(/^---[\s\S]*?\n---\s*/,''));setNote('已填入个人草稿，保存后可使用。');}}>复制为个人草稿</button>}
 {row.mine&&<a href={APP_BASE+'/workspace/chat/draft/'+row.agent}>使用个人助手</a>}
 {row.mine&&['private','rejected'].includes(row.status)&&<button disabled={busy} onClick={()=>act(row,'submit')}>申请公开</button>}
 {row.review&&<><button disabled={busy} onClick={()=>act(row,'approve')}>审核通过</button><button disabled={busy} onClick={()=>act(row,'reject')}>退回</button></>}
 </div></details>)}</div></div>
 <p role="status" className="mt-3 text-blue-800">{note}</p></section></div>}
 </>;
}

export function HrImport({refresh}:{refresh:()=>Promise<void>}){
 const [only,setOnly]=useState(false);
 const [legacy,setLegacy]=useState(false);
 const [text,setText]=useState('');
 const [preview,setPreview]=useState(false);
 const [status,setStatus]=useState('');
 const [busy,setBusy]=useState(false);
 function change(v:string){setText(v);setPreview(false);setStatus('');}
 async function submit(){
   setBusy(true);
   try{
    const employees=text.trim().split(/\r?\n/).filter(Boolean).map(line=>{
      const [username,display_name,third='',fourth='',...extra]=line.split(/[,\t]/).map(x=>x.trim());
      if(extra.length || (legacy && fourth)) throw Error();
      return {username,display_name,department:legacy?'':third,subject:only?'':legacy?third:fourth};
    });
    const r=await request<{added:string[];updated:string[];skipped:string[]}>('/api/bluejay/hr',{method:'POST',body:JSON.stringify({employees,departments_only:only,confirm:preview})});
    setStatus((preview?'已新增 ':'预计新增 ')+r.added.length+' 人，更新部门 '+r.updated.length+' 人，跳过 '+r.skipped.length+' 人。'+r.added.join('、'));
    if(preview){setText('');await refresh();}
    setPreview(!preview);
   }catch{setStatus('请检查格式、重复工号、SSO 绑定及管理员权限。');setPreview(false);}
   finally{setBusy(false);}
 }
 return <details className="mt-4 rounded-xl border bg-white p-4 text-sm"><summary className="cursor-pointer">HR 批量建号</summary>
 <p className="my-3">每行依次填写工号、姓名、部门、可选 OIDC subject。已有工号仅更新非空部门，建号每批最多 500 人。使用逗号或制表符分隔，无表头。新账号仅为普通员工，未绑定 SSO 的用户需另设密码。</p>
 <label className="block mb-2"><input type="checkbox" checked={only} disabled={busy} onChange={e=>{setOnly(e.target.checked);setLegacy(false);change(text);}}/> 仅回填已有账号部门（最多 15000 人，工号须唯一，不建号）</label>
 <label className="block mb-2"><input type="checkbox" checked={legacy} disabled={busy||only} onChange={e=>{setLegacy(e.target.checked);change(text);}}/> 使用旧格式（第三列为 OIDC subject，不导入部门）</label>
 <input type="file" disabled={busy} accept=".csv,.tsv,.txt" onChange={async e=>{const f=e.target.files?.[0];if(f)change(await f.text());}}/>
 <textarea className={field} disabled={busy} value={text} onChange={e=>change(e.target.value)}/>
 <button className={btn} disabled={!text.trim()||busy} onClick={submit}>{preview?'确认变更':'预览变更'}</button><p role="status">{status}</p></details>;
}
