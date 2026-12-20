import {useState} from 'react';
import {ArrowLeft, ArrowUpRight, Check, Circle, CircleAlert, Download, FilePenLine, LoaderCircle, RotateCcw, Square, X} from 'lucide-react';
import {api} from '../api/client';
import {APP_BASE} from '../lib/app-path';
import {errorText, isLive, jobPath, jobState, jobTone, modeNames, stepStates, type Citation, type Detail, type Step} from './model';

type Props = {
  job: Detail; open: (id?: string)=>void; pending: boolean;
  revise?: (body: object, source: string)=>Promise<void>; stop: ()=>void; refill?: ()=>void;
};

function Source({cite, job}: {cite: Citation; job: Detail}) {
  const line = job.fragments[cite.source] || '';
  const offset = line.indexOf(cite.quote);
  return <details className="bj-cite">
    <summary><b>材料 {cite.source}</b> {cite.quote}</summary>
    <blockquote>{offset < 0 ? line : <>
      {line.slice(0,offset)}<mark>{cite.quote}</mark>{line.slice(offset+cite.quote.length)}
    </>}</blockquote>
  </details>;
}

function StepRow({step}: {step: Step}) {
  const ok = step.status === 'completed' || step.status === 'reused';
  const Icon = ok ? Check : step.status==='running' ? LoaderCircle :
    step.status==='failed' ? CircleAlert : step.status==='cancelled' ? X : Circle;
  return <li data-state={step.status}>
    <Icon size={15} aria-hidden="true"/><span>{step.role}</span><span>{stepStates[step.status]}</span>
    <small>{step.tokens != null ? step.tokens.toLocaleString()+' Token' :
      step.reserved && step.status!=='running' ? '用量待核' : '—'}</small>
  </li>;
}

export default function Report({job, open, pending, revise, stop, refill}: Props) {
  const [editing, setEditing] = useState<number>();
  const [changes, setChanges] = useState('');
  const [downloading, setDownloading] = useState(false);
  const [issue,setIssue] = useState('');
  const live = isLive(job);
  const doc = job.document;
  const completed = job.steps.filter(s=>s.status==='completed'||s.status==='reused').length;
  const tokens = job.steps.reduce((sum,s)=>sum+(s.tokens || 0),0);
  const missing = job.steps.some(s=>s.reserved && s.tokens==null && s.status!=='running');
  const canEdit = job.status==='completed' && job.mode==='writing' && revise;
  const hasDraft = !live && doc.sections.length>0;
  async function download(kind: 'docx' | 'md') {
    setDownloading(true);
    setIssue('');
    try {
      const blob = await api.blob(jobPath(job.id)+'/export/'+kind);
      const link = document.createElement('a');
      const url = URL.createObjectURL(blob);
      link.href = url;
      const name = doc.title.replace(/[\\/:*?"<>|\u0000-\u001f]/g,'_').slice(0,65);
      link.download = (job.verdict==='checked'?'':'待核稿-') + name + '.' + kind;
      link.click();
      window.setTimeout(()=>URL.revokeObjectURL(url),30000);
    } catch(e) {setIssue(errorText(e));}
    finally {setDownloading(false);}
  }
  return <article className="bj-result">
    <div className="bj-result-bar">
      <small>{modeNames[job.mode]}{job.source && <> · 第 {job.revision} 章修订</>}</small>
      <div>
        {job.source && <button onClick={()=>open(job.source)} className="bj-link"><ArrowLeft size={14}/>查看原版</button>}
        {live && <button className="bj-stop" disabled={pending} onClick={stop}><Square size={13}/>停止任务</button>}
        {!live && refill && <button className="bj-link" disabled={pending} onClick={refill}><RotateCcw size={14}/>重新填写</button>}
      </div>
    </div>
    <h2>{doc.title}</h2>
    {doc.notice && <p className="bj-note">{doc.notice}</p>}
    <details className="bj-task-info">
      <summary>任务要求与参考材料</summary>
      <p>{job.goal}</p>
      {job.instruction && <p>修订要求　{job.instruction}</p>}
      {Object.entries(job.fragments).map(([id, text])=><p key={id}><b>材料 {id}</b>　{text}</p>)}
    </details>
    <details className="bj-progress" open={live}>
      <summary><span role="status" data-state={jobTone(job)}>{jobState(job)}　{completed} / {job.steps.length} 步</span>
        <small>{tokens>0 ? tokens.toLocaleString()+' Token' : '—'}{missing && '　部分用量待核'}</small>
      </summary>
      <ol>{job.steps.map(step=><StepRow key={step.key} step={step}/>)}</ol>
      <p className="bj-caption">预算上限 {job.budget.toLocaleString()} Token，沿用内容不重复计量。</p>
    </details>
    {job.reason && <p className="bj-problem" role="alert">{job.reason}</p>}
    {live && <p className="bj-caption">关闭工作台后任务会继续。未复核的内容可能发生变化。</p>}
    {doc.outline.length>0 && <details className="bj-outline" open={live && !doc.sections.length}>
      <summary>分工与事实依据</summary>
      {doc.outline.map((part,i)=><p key={i}><b>{part.heading}</b>　{part.focus}</p>)}
      {doc.facts.map((cite,i)=><Source key={i} cite={cite} job={job}/>)}
    </details>}
    {hasDraft && <div className={job.verdict==='checked'?'bj-verified':'bj-problem'}>
      <b>{job.verdict==='checked'?'模型复核未发现问题，使用前请核对原文。':
          job.verdict==='attention'?'以下内容待核对':'部分草稿，未完成复核'}</b>
      {doc.issues.map((line,i)=><p key={i}>{line}</p>)}
    </div>}
    {hasDraft && <div className="bj-download">
      <button className="bj-primary" disabled={downloading} onClick={()=>download('docx')}><Download size={16}/>下载 Word</button>
      <button className="bj-secondary" disabled={downloading} onClick={()=>download('md')}>Markdown</button>
      {job.status==='completed' && <a className="bj-link" href={APP_BASE+'/workspace/chat/'+encodeURIComponent(job.session_id)}>
        在会话中继续<ArrowUpRight size={14}/></a>}
    </div>}
    {issue && <p className="bj-problem" role="alert">{issue}</p>}
    {doc.summary && <p className="bj-summary">{doc.summary}</p>}
    {doc.sections.map(part=><section className="bj-part" key={part.index}>
      <div className="bj-between">
        <h3>{part.index}. {part.heading}</h3>
        {canEdit && editing!==part.index && <button className="bj-link" disabled={pending} onClick={()=>{
          setEditing(part.index);setChanges('');
        }}><FilePenLine size={15}/>重写本章</button>}
      </div>
      <p>{part.body}</p>
      {part.gaps.map((gap,i)=><p className="bj-gap" key={i}>待核实　{gap}</p>)}
      {part.citations.map((cite,i)=><Source key={i} cite={cite} job={job}/>)}
      {canEdit && editing===part.index && <form className="bj-revise" onSubmit={event=>{
        event.preventDefault();
        if (changes.trim() && !pending) void revise({section:part.index,instruction:changes.trim()},job.id);
      }}>
        <label htmlFor="bj-changes">第 {part.index} 章修订要求</label>
        <textarea id="bj-changes" autoFocus required value={changes} maxLength={600} rows={3} disabled={pending}
          onChange={event=>setChanges(event.target.value)} placeholder="说明希望保留或调整的内容"/>
        <p className="bj-caption">保留原版本，仅重写本章、更新摘要并重新复核，最多调用 3 次。</p>
        <div className="bj-download">
          <button type="submit" className="bj-primary" disabled={pending || !changes.trim()}>生成新版本</button>
          <button type="button" className="bj-secondary" disabled={pending} onClick={()=>setEditing(undefined)}>取消修改</button>
        </div>
      </form>}
    </section>)}
  </article>;
}
