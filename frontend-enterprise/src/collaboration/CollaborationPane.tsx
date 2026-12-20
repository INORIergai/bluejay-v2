import { useCallback, useEffect, useRef, useState } from 'react';
import { FileClock, History, Plus, RefreshCw, UsersRound } from 'lucide-react';
import { api, ApiError } from '../api/client';
import {
  collaborationPath, errorText, isLive, jobPath, jobState, jobTone, modeNames, nonce,
  type Detail, type Job, type Overview, type Seed,
} from './model';
import NewTask from './NewTask';
import Report from './Report';

type Props = {seed?: Seed; target?: {id: string}; titles: Map<string, string>};

export default function CollaborationPane({seed, target, titles}: Props) {
  const [overview, setOverview] = useState<Overview>();
  const [selected, setSelected] = useState<string>();
  const [detail, setDetail] = useState<Detail>();
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [retry, setRetry] = useState(0);
  const [draft, setDraft] = useState(seed);
  const [history, showHistory] = useState(false);
  const request = useRef({key: '', id: ''});
  const first = useRef(true);
  const pane = useRef<HTMLElement>(null);

  const open = useCallback((id?: string) => {
    setSelected(id);
    setDetail(d => d?.id === id ? d : undefined);
    showHistory(false);
    setError('');
    pane.current?.scrollTo?.(0, 0);
  }, []);

  useEffect(() => {
    if (target) open(target.id);
  }, [target, open]);

  useEffect(() => {
    const controller = new AbortController();
    api.get<Overview>(collaborationPath, {signal: controller.signal}).then(data => {
      if (controller.signal.aborted) return;
      setOverview(data);
      if (first.current && !seed && !target) {
        const active = data.jobs.find(isLive);
        if (active || !data.enabled) setSelected(active?.id ?? data.jobs[0]?.id);
      }
      first.current = false;
    }).catch(e => {if (!controller.signal.aborted) setError(errorText(e));});
    return () => controller.abort();
  }, [retry, seed, target]);

  useEffect(() => {
    if (!selected) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load(id: string) {
      try {
        const next = await api.get<Detail>(jobPath(id), {signal: controller.signal});
        if (controller.signal.aborted) return;
        setDetail(next);
        setOverview(old => !old ? old : {...old, jobs: old.jobs.map(j => j.id === id ? next : j)});
        if (isLive(next)) timer = setTimeout(() => void load(id), 1400);
      } catch (e) {
        if (controller.signal.aborted) return;
        if (e instanceof ApiError && [401, 403, 404].includes(e.status)) setDetail(undefined);
        setError(errorText(e));
      }
    }
    void load(selected);
    return () => {controller.abort(); clearTimeout(timer);};
  }, [selected, retry]);

  async function submit(body: object, source?: string) {
    if (pending) return;
    setPending(true);
    setError('');
    const key = JSON.stringify([source, body]);
    if (key !== request.current.key) request.current = {key, id: nonce()};
    try {
      const job = await api.post<Job>(source ? jobPath(source) + '/revise' : collaborationPath,
        {...body, request_id: request.current.id});
      request.current = {key:'',id:''};
      setOverview(old => old && {...old, jobs:[job, ...old.jobs.filter(j=>j.id!==job.id)].slice(0,50)});
      if (!source) setDraft({});
      open(job.id);
    } catch (e) {
      setError(errorText(e));
      setRetry(n=>n+1);
    } finally { setPending(false); }
  }

  async function stop(job: Job) {
    setPending(true);
    setError('');
    try {
      const next = await api.post<Job>(jobPath(job.id) + '/stop');
      setOverview(old => old && {...old, jobs:old.jobs.map(row=>row.id===job.id?next:row)});
      setRetry(n=>n+1);
    } catch(e) { setError(errorText(e)); }
    finally { setPending(false); }
  }

  const active = overview?.jobs.find(isLive);
  const allowed = Boolean(overview?.enabled);
  useEffect(() => {
    if (!active || active.id === selected || error) return;
    // A different draft can stay open while the last job finishes in the background.
    const timer = setTimeout(()=>setRetry(n=>n+1),4000);
    return ()=>clearTimeout(timer);
  },[active, selected, error]);
  return <div className="bj-collab">
    <div className="bj-compact-actions">
      <button aria-expanded={history} onClick={()=>showHistory(!history)}><History size={16}/>最近协作</button>
      {allowed && <button disabled={pending} onClick={()=>open()}><Plus size={16}/>新建协作</button>}
    </div>
    <aside className="bj-history" data-open={history} aria-label="最近协作">
      {allowed && <button className="bj-new" disabled={pending} onClick={()=>open()}><Plus size={17}/>新建协作</button>}
      <h3>最近协作</h3>
      {overview?.jobs.map(job => (
        <button key={job.id} className="bj-history-item" aria-current={selected===job.id} disabled={pending}
            onClick={()=>open(job.id)}>
          <span>{job.mode==='writing' ? <FileClock size={16}/> : <UsersRound size={16}/>}
            <b>{job.revision && <>第 {job.revision} 章修订{' · '}</>}{(detail?.id===job.id && detail.document.title) || titles.get(job.session_id) || modeNames[job.mode]}</b>
          </span>
          <small><time dateTime={job.created_at}>{new Date(job.created_at).toLocaleString(undefined, {
            month:'numeric',day:'numeric',hour:'2-digit',minute:'2-digit',hour12:false,
          })}</time><span data-state={jobTone(job)}>{jobState(job)}</span></small>
        </button>
      ))}
      {overview && !overview.jobs.length && <p>开始后可在这里查看进度和历史版本。</p>}
    </aside>
    <main className="bj-manuscript" ref={pane}>
      <div className="bj-paper">
        {error && <div role="alert" className="bj-problem">{error}
          <button onClick={()=>{setError('');setRetry(n=>n+1)}}><RefreshCw size={14}/>刷新</button>
        </div>}
        {!overview && !error && <p role="status">正在读取可用的协作方式…</p>}
        {overview && active && active.id!==selected && <div className="bj-note">
          当前有协作任务正在进行。
          <button onClick={()=>open(active.id)}>查看进度</button>
          <button disabled={pending} onClick={()=>stop(active)}>停止任务</button>
        </div>}
        {!selected && !allowed && overview && <p>当前未开放新任务，可从最近协作查看已有成果。</p>}
        {overview && allowed && <div hidden={Boolean(selected)}>
          <NewTask overview={overview} seed={draft} pending={pending} start={submit} />
        </div>}
        {selected && detail && <Report key={detail.id} job={detail} open={open}
          revise={allowed && !active ? submit : undefined} pending={pending} stop={()=>stop(detail)}
          refill={allowed ? ()=>{setDraft({mode:detail.mode,goal:detail.goal,material:detail.material});open()} : undefined} />}
        {selected && !detail && !error && <p role="status">正在读取协作记录…</p>}
        {selected && !detail && error && active?.id===selected &&
          <button className="bj-secondary" disabled={pending} onClick={()=>stop(active)}>停止任务</button>}
      </div>
    </main>
  </div>;
}
