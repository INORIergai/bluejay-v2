import {useEffect, useState} from 'react';
import {request,authHeader} from './api/client';
import {APP_BASE} from './lib/app-path';
import {notify} from '@/components/ui/app-toast';

type Field={variable:string;label:string;type:string;hint:string;options:string[];required:boolean;default?:string|number;max_length?:number};
type Values=Record<string,string|number>;
export type DifyApp={id:string;name:string;server:string};
export const endpoint=(import.meta.env.VITE_API_BASE_URL||APP_BASE)+'/api/bluejay/dify';

export function useDifyForm(id:string,session=''){
  const [schema,set]=useState<{key:string;fields:Field[];error?:string}>();
  const [values,fill]=useState<Values>({});
  const key=JSON.stringify([id,session]);
  useEffect(()=>{
    let active=true;
    set(undefined);
    fill({});
    if(id)request<Field[]>('/api/bluejay/dify/apps/'+encodeURIComponent(id)+'/form')
      .then(fields=>{
        if(!active)return;
        fill(Object.fromEntries(fields.map(f=>[f.variable,f.default??''])));
        set({key,fields});
      }).catch(()=>{if(active)set({key,fields:[],error:'无法加载应用表单，请检查服务配置。'})});
    return ()=>{active=false};
  },[id,key]);
  const fields=schema?.key===key?schema.fields:[];
  const missing=fields.find(f=>f.required&&!String(values[f.variable]??'').trim());
  const error=!id?'':schema?.key!==key?'正在加载表单…':schema.error||(missing?'请先填写：'+missing.label:'');
  const inputs=Object.fromEntries(fields.filter(f=>values[f.variable]!=='').map(f=>[f.variable,f.type==='number'?Number(values[f.variable]):values[f.variable]]));
  return {id,fields,values,fill,inputs,error};
}

export function DifyFields({form}:{form:ReturnType<typeof useDifyForm>}){
  if(!form?.id)return null;
  return <div className="grid max-h-52 gap-2 overflow-auto p-2 text-sm sm:grid-cols-2">
    {form.fields.map(f=>{
      const props={className:'mt-1 w-full rounded-lg border bg-transparent p-2',required:f.required,
        value:form.values[f.variable]??'',onChange:(e:{target:{value:string}})=>form.fill({...form.values,[f.variable]:e.target.value})};
      return <label key={f.variable}>{f.label}{f.required?' *':''}
        {f.type==='select'?<select {...props}><option value="">请选择</option>{f.options.map(i=><option key={i}>{i}</option>)}</select>:
        f.type==='paragraph'?<textarea {...props} maxLength={f.max_length||undefined}/>:
        <input {...props} type={f.type==='number'?'number':'text'} step="any" maxLength={f.max_length||undefined}/>}
        {f.hint&&<small>{f.hint}</small>}
      </label>;
    })}
    {form.error&&<small role="status">{form.error}</small>}
  </div>;
}

async function fetchFile(agent_id:string,ticket:string,gateway:boolean,signal?:AbortSignal){
  const result=await fetch(endpoint+'/download',{method:'POST',redirect:'error',signal,
    headers:{...authHeader(),'Content-Type':'application/json'},body:JSON.stringify({agent_id,ticket,gateway})});
  if(!result.ok)throw Error();
  return result.blob();
}

export function DifyImage({agent,ticket,alt}:{agent:string;ticket:string;alt:string}){
  const [src,setSrc]=useState('');
  useEffect(()=>{
    const controller=new AbortController();
    let url='';
    setSrc('');
    fetchFile(agent,ticket,true,controller.signal).then(blob=>{
      if(controller.signal.aborted || !blob.type.startsWith('image/'))return;
      url=URL.createObjectURL(blob);
      setSrc(url);
    }).catch(()=>{ /* Keep the authenticated download fallback. */ });
    return ()=>{controller.abort();if(url)URL.revokeObjectURL(url)};
  },[agent,ticket]);
  return src?<img src={src} alt={alt} className="max-w-full" onError={()=>setSrc('')}/>:
    <button className="underline" onClick={()=>downloadDify(agent,ticket,true)}>{alt} · 下载附件</button>;
}

export async function downloadDify(agent_id:string,ticket:string,gateway=false){
  try{
    const link=document.createElement('a');
    link.href=URL.createObjectURL(await fetchFile(agent_id,ticket,gateway));
    link.download='Dify-result';
    link.click();
    setTimeout(()=>URL.revokeObjectURL(link.href),30000);
  }catch{notify.error('文件不可用，请检查授权或重新生成附件。')}
}
