import {useEffect, useRef, useState} from 'react';
import {ArrowUp, BookOpenCheck, FileUp, ListTree, PenLine, ScanLine, UsersRound} from 'lucide-react';
import {api} from '../api/client';
import {collaborationPath, errorText, isLive, modeNames, type Mode, type Overview, type Seed} from './model';

const examples: Record<Mode,string> = {
  writing: '为部门例会写一份项目阶段报告，说明已完成的工作、现有问题和下一步安排。',
  decision: '对照两种实施方案，说明采用条件、代价和需要补证的关键问题。',
  supply: '结合来料检验、可用库存和排产情况，判断本周订单有哪些交付风险。',
  sfdx: '检查课题申报材料，列出缺少的基线、收益口径和技术验证依据。',
};

type Props = {
  overview: Overview; seed?: Seed; pending: boolean;
  start: (body: object) => Promise<void>;
};

export default function NewTask({overview, seed, pending, start}: Props) {
  const [mode, setMode] = useState<Mode>('writing');
  const [goal, setGoal] = useState(seed?.goal ?? '');
  const [material, setMaterial] = useState(seed?.material ?? '');
  const [reading, setReading] = useState(false);
  const [problem, setProblem] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const goalInput = useRef<HTMLTextAreaElement>(null);
  const writing = mode === 'writing';
  const template = overview.templates.find(t=>t.mode===mode);
  const busy = pending || reading;
  const tooLong = goal.length > 1000 || material.length > 12000;
  const blocked = busy || !goal.trim() || !material.trim() || tooLong || !template
    || !!template.reason || overview.jobs.some(isLive);

  useEffect(()=>{
    setGoal(seed?.goal || '');
    setMaterial(seed?.material || '');
    if (seed?.mode) setMode(seed.mode);
    setProblem('');
  },[seed]);

  async function importFiles(files: File[]) {
    setReading(true);
    setProblem('');
    let next = material.trim();
    try {
      for (const file of files) {
        if (!/\.(md|txt|docx)$/i.test(file.name) || !file.size || file.size > 2 * 1024 * 1024) {
          setProblem('请选取 2 MB 以内的 TXT、MD 或 DOCX 文件。');
          return;
        }
        const form = new FormData();
        form.append('file',file);
        const {text} = await api.postForm<{text:string}>(collaborationPath+'/material', form);
        next = [next, text].filter(Boolean).join('\n\n');
        if (next.length > 12000) {
          setProblem('合并后超过 12000 字，本次未追加。请分批导入或粘贴关键段落。');
          return;
        }
      }
      setMaterial(next);
    } catch (e) {setProblem(errorText(e));}
    finally {setReading(false);}
  }

  function change(next: Mode){
    setMode(next);
    setProblem('');
  }
  return <form className="bj-compose" onSubmit={event=>{
    event.preventDefault();
    if (!blocked) void start({mode,goal:goal.trim(),material:material.trim()});
  }}>
    <div className="bj-modes" role="group" aria-label="协作方式">
      <button type="button" aria-pressed={writing} disabled={busy} onClick={()=>change('writing')}>
        <PenLine size={20}/>蜂群写作
      </button>
      <button type="button" aria-pressed={!writing} disabled={busy} onClick={()=>change(writing?'decision':mode)}>
        <UsersRound size={20}/>Agent Team
      </button>
    </div>
    {!writing && <div className="bj-team-types" role="group" aria-label="研判类型">
      {overview.templates.filter(t=>t.mode!=='writing').map(t=>
        <button key={t.mode} type="button" aria-pressed={mode===t.mode} disabled={busy}
          onClick={()=>change(t.mode)}>{modeNames[t.mode]}</button>)}
    </div>}
    <div className="bj-flow" aria-label="协作步骤">
      <span><ListTree/>{writing?'主编拟纲':'负责人分工'}</span>
      <span className="bj-flow-workers"><UsersRound/>
        {writing?'三章分写':<span className="bj-worker-list">{template?.roles.map(name=><span key={name}>{name}</span>)}</span>}</span>
      <span><BookOpenCheck/>{writing?'主编统稿':'综合研判'}</span>
      <span><ScanLine/>独立复核</span>
    </div>
    {template?.notice && <p className="bj-caption">{template.notice}</p>}
    {template?.reason && <p className="bj-problem" role="alert">{template.reason}</p>}
    <fieldset disabled={busy}>
      <div className="bj-field">
        <div className="bj-field-head">
          <label htmlFor="bj-goal">{writing?'写作要求':'研判目标'}</label>
          {!goal ? <button type="button" className="bj-link" onClick={()=>{setGoal(examples[mode]);goalInput.current?.focus()}}>填入示例</button>
            : <small data-warn={goal.length>1000}>{goal.length} / 1000</small>}
        </div>
        <textarea id="bj-goal" ref={goalInput} rows={3} value={goal} onChange={e=>setGoal(e.target.value)}
          placeholder={examples[mode]} required/>
      </div>
      <div className="bj-field">
        <div className="bj-field-head">
          <label htmlFor="bj-material">参考材料</label>
          <input hidden ref={input} type="file" multiple accept=".txt,.md,.docx" onChange={e=>{
            const files=Array.from(e.currentTarget.files || []);
            e.currentTarget.value='';
            if(files.length) void importFiles(files);
          }}/>
          <button type="button" className="bj-link" onClick={()=>input.current?.click()}><FileUp size={15}/>{reading?'读取中…':'导入材料'}</button>
        </div>
        <textarea id="bj-material" className="bj-material" value={material} required
          onChange={e=>{setMaterial(e.target.value);setProblem('')}}
          placeholder="粘贴已授权的资料，或导入文件。可在这里核对和删改内容。"/>
        <div className="bj-caption bj-between"><span>TXT、MD、DOCX，每份最多 2 MB，仅读取文字与表格文本。</span>
          <span data-warn={material.length>12000}>{material.length} / 12000</span>
        </div>
      </div>
    </fieldset>
    {problem && <p className="bj-problem" role="alert">{problem}</p>}
    {tooLong && <p className="bj-problem" role="alert">内容超出长度限制，请精简后再开始。</p>}
    <footer className="bj-submit">
      <div><p>最多调用 6 次，合计上限 {overview.budget.toLocaleString()} Token</p>
        <small>仅提交以上内容，成稿保存到个人会话。</small>
      </div>
      <button className="bj-primary" disabled={blocked} type="submit">
        {pending?'提交中…':writing?'开始写作':'开始研判'}<ArrowUp size={16}/>
      </button>
    </footer>
  </form>;
}
