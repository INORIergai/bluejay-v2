// @vitest-environment jsdom
import {cleanup, fireEvent, render, screen, waitFor} from '@testing-library/react';
import {afterEach, beforeEach, expect, it, vi} from 'vitest';
import {api, request} from '../api/client';
import WorkBoard from '../WorkBoard';
import CollaborationPane from './CollaborationPane';
import Report from './Report';
import {collaborationPath, type Detail, type Overview} from './model';

vi.mock('../api/client', async importOriginal => ({
  ...await importOriginal<typeof import('../api/client')>(),
  api: {get: vi.fn(), post: vi.fn(), postForm: vi.fn(), blob: vi.fn()},
  request: vi.fn(),
}));

const overview: Overview = {
  enabled: true, budget: 160000, jobs: [],
  templates: [
    {mode: 'writing', name: '蜂群写作', notice:'', reason:'', roles:[]},
    {mode: 'decision', name:'方案研判', notice:'', reason:'', roles:['事实','可行性','风险']},
    {mode: 'supply', name:'交付风险研判', notice:'仅限所交资料', reason:'岗位不可用', roles:[]},
  ],
};
const job: Detail = {
  id:'test', session_id:'session_a', mode:'writing', goal:'整理进展', material:'首轮验证结束',
  status:'completed', created_at:'2026-01-02T03:00:00Z', reason:'', verdict:'attention',
  budget:10000, fragments:{1:'首轮验证结束'},
  steps:[{key:'review',role:'独立复核',agent:'a',status:'completed',tokens:123,reserved:1500}],
  document:{
    title:'阶段报告',summary:'首轮结束',facts:[],notice:'',outline:[],issues:['效益缺少依据'],
    sections:[{index:1,heading:'背景',body:'正文',gaps:[],citations:[{source:1,quote:'验证结束'}]}],
  },
};

beforeEach(()=>{
  vi.mocked(request).mockResolvedValue([]);
  vi.mocked(api.get).mockImplementation(async path=>path===collaborationPath?overview:job);
});
afterEach(()=>{cleanup();vi.resetAllMocks();});

it('keeps the original board usable while availability loads, then shows private work', async()=>{
  const close=vi.fn();
  const view=render(<WorkBoard close={close} collaboration={false}/>);
  expect(await screen.findByText('最近会话与讨论串')).toBeTruthy();
  expect(screen.queryByText('智能协作')).toBeNull();
  view.rerender(<WorkBoard close={close} collaboration/>);
  expect(await screen.findByLabelText('参考材料')).toBeTruthy();
  fireEvent.keyDown(document,{key:'Escape'});
  expect(close).toHaveBeenCalledTimes(1);
});

it('previews only the supplied text and waits for an explicit submission',async()=>{
  vi.mocked(api.post).mockResolvedValue(job);
  render(<CollaborationPane seed={{material:'回答节选'}} titles={new Map()}/>);
  const field = await screen.findByLabelText('参考材料') as HTMLTextAreaElement;
  expect(field.value).toBe('回答节选');
  const submit = screen.getByRole('button',{name:'开始写作'}) as HTMLButtonElement;
  expect(submit.disabled).toBe(true);
  fireEvent.change(field,{target:{value:'只保留这一段'}});
  fireEvent.change(screen.getByLabelText('写作要求'),{target:{value:'编写周报'}});
  expect(api.post).not.toHaveBeenCalled();
  fireEvent.click(submit);
  await screen.findByText('效益缺少依据');
  expect(api.post).toHaveBeenCalledTimes(1);
  expect(api.post).toHaveBeenCalledWith(collaborationPath,{
    goal:'编写周报',material:'只保留这一段',mode:'writing',request_id:expect.stringMatching(/^[a-f0-9]{32}$/),
  });
});

it('disables unavailable templates without silently falling back',async()=>{
  render(<CollaborationPane seed={{goal:'交付建议',material:'库存'}} titles={new Map()}/>);
  fireEvent.click(await screen.findByRole('button',{name:'Agent Team'}));
  fireEvent.click(screen.getByRole('button',{name:'交付风险研判'}));
  expect(screen.getByText('岗位不可用')).toBeTruthy();
  expect((screen.getByRole('button',{name:'开始研判'}) as HTMLButtonElement).disabled).toBe(true);
  expect(api.post).not.toHaveBeenCalled();
});

it('shows exact excerpts, review notes and a bounded single-section revision',async()=>{
  const revise=vi.fn();
  render(<Report job={job} open={vi.fn()} stop={vi.fn()} pending={false} revise={revise}/>);
  expect(screen.getByText('效益缺少依据')).toBeTruthy();
  expect(screen.getByRole('status').getAttribute('data-state')).toBe('attention');
  expect(screen.getByText('验证结束',{selector:'mark'})).toBeTruthy();
  fireEvent.click(screen.getByRole('button',{name:'重写本章'}));
  fireEvent.change(screen.getByLabelText(/章修订要求/),{target:{value:'压缩为两句'}});
  fireEvent.click(screen.getByRole('button',{name:'生成新版本'}));
  expect(revise).toHaveBeenCalledWith({section:1,instruction:'压缩为两句'},job.id);
});

it('reuses the request ID when retrying after a lost response',async()=>{
  vi.mocked(api.post).mockRejectedValueOnce(new Error('network')).mockResolvedValue(job);
  render(<CollaborationPane seed={{goal:'复盘',material:'总结'}} titles={new Map()}/>);
  const start=await screen.findByRole('button',{name:'开始写作'});
  fireEvent.click(start);
  await screen.findByRole('alert');
  fireEvent.click(start);
  await waitFor(()=>expect(api.post).toHaveBeenCalledTimes(2));
  expect(vi.mocked(api.post).mock.calls[0]).toEqual(vi.mocked(api.post).mock.calls[1]);
  await screen.findByText('效益缺少依据');
});

it('opens an active task after refresh and never offers export or revision while it runs',async()=>{
  const active = {...job,status:'running',verdict:'incomplete'};
  vi.mocked(api.get).mockImplementation(async path=>path===collaborationPath?{...overview,jobs:[active]}:active);
  vi.mocked(api.post).mockResolvedValue({...active,status:'cancelled'});
  render(<CollaborationPane titles={new Map()}/>);
  const stop=await screen.findByRole('button',{name:'停止任务'});
  expect(screen.queryByText('下载 Word')).toBeNull();
  expect(screen.queryByText('重写本章')).toBeNull();
  fireEvent.click(stop);
  expect(api.post).toHaveBeenCalledWith(collaborationPath+'/test/stop');
});
