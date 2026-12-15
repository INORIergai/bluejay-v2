import { useEffect, useState } from 'react';
import { request, TENANT_ID } from './api/client';
import type { AgentProfileRead, ModelConfigRead } from './types';

type Binding = { role:string; model_config_id:string; effective:boolean };

export default function BluejaySettings({models}:{models:ModelConfigRead[]}) {
  const [agents,setAgents]=useState<AgentProfileRead[]>([]);
  const [agent,setAgent]=useState('');
  const [bindings,setBindings]=useState<Binding[]>();
  const [model,setModel]=useState('');
  const [message,setMessage]=useState('');
  const path='/api/enterprise/agents/'+encodeURIComponent(agent)+'/models';
  useEffect(()=>{
    request<AgentProfileRead[]>('/api/enterprise/agents?tenant_id='+TENANT_ID)
      .then(setAgents).catch(()=>setMessage('无法加载员工列表'));
  },[]);
  useEffect(()=>{
    let active=true;
    setBindings(undefined);
    if(agent) request<Binding[]>(path+'?tenant_id='+TENANT_ID).then(rows=>{
      if(!active)return;
      setBindings(rows.filter(row=>row.effective));
      setModel(rows.find(row=>row.effective&&row.role==='default')?.model_config_id||'');
    }).catch(()=>setMessage('无法读取员工模型'));
    return ()=>{active=false;};
  },[agent,path]);
  async function save(){
    const next=bindings?.filter(row=>row.role!=='default').map(({role,model_config_id})=>({role,model_config_id}))||[];
    if(model) next.push({role:'default',model_config_id:model});
    try {
      await request(path,{method:'PUT',body:JSON.stringify({tenant_id:TENANT_ID,bindings:next})});
      setMessage('员工模型已更新');
    } catch {setMessage('无法更新，请检查模型状态和管理权限');}
  }
  return <details className="mt-5 rounded-xl border bg-white p-4 text-sm">
    <summary className="cursor-pointer font-medium">员工模型覆盖</summary>
    <div className="mt-4 flex flex-wrap items-center gap-3">
      <select aria-label="员工" value={agent} onChange={e=>{setAgent(e.target.value);setMessage('');}}>
        <option value="">选择员工</option>
        {agents.filter(a=>!a.is_overall).map(a=><option key={a.id} value={a.id}>{a.name}</option>)}
      </select>
      <select aria-label="模型" value={model} onChange={e=>setModel(e.target.value)}>
        <option value="">沿用全局默认</option>
        {models.filter(m=>m.enabled).map(m=><option key={m.id} value={m.id}>{m.name}</option>)}
      </select>
      <button className="text-blue-700 disabled:opacity-40" disabled={!bindings} onClick={save}>保存覆盖</button>
    </div>
    <form className="mt-4 flex flex-wrap items-center gap-3" onSubmit={async e=>{
      e.preventDefault();
      const data=new FormData(e.currentTarget);
      try {
        await request('/api/bluejay/context-limit/'+encodeURIComponent(String(data.get('config'))),{
          method:'PUT',body:JSON.stringify({tokens:Number(data.get('tokens'))})
        });
        setMessage('模型上下文窗口已保存');
      } catch { setMessage('无法保存上下文窗口'); }
    }}>
      <label>上下文窗口 <select name="config" required defaultValue="">
        <option value="" disabled>选择模型</option>
        {models.map(m=><option key={m.id} value={m.id}>{m.name}</option>)}
      </select></label>
      <input type="number" required min={1} max={100000000} name="tokens" aria-label="窗口总 Token" placeholder="窗口总 Token"/>
      <button className="text-blue-700">保存窗口上限</button>
    </form>
    <p role="status" className="mt-2">{message}</p>
  </details>;
}
