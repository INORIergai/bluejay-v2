import {createContext} from 'react';
import { ApiError } from '../api/client';

export const collaborationPath = '/api/bluejay/collaboration';
export type Seed = {goal?: string; material?: string; mode?: Mode};
export const CollaborationEntry = createContext<((seed: Seed) => void) | null>(null);

export type Mode = 'writing' | 'decision' | 'supply' | 'sfdx';
export type Template = {mode: Mode; name: string; notice: string; reason: string; roles: string[]};
type Status = 'pending' | 'running' | 'failed' | 'completed' | 'cancelled';
type Verdict = 'incomplete' | 'checked' | 'attention';
export type Job = {
  id: string;
  session_id: string;
  status: Status;
  mode: Mode;
  created_at: string;
  source?: string;
  revision?: number;
  reason: string;
  verdict: Verdict;
};
export type Overview = {enabled: boolean; budget: number; templates: Template[]; jobs: Job[]};
export type Citation = {source: number; quote: string};
export type Step = {
  key: string; role: string; agent: string; status: Status | 'reused' | 'skipped';
  tokens: number | null; reserved: number;
};
export type Detail = Job & {
  goal: string;
  material: string;
  fragments: Record<number,string>;
  instruction?: string;
  budget: number;
  steps: Step[];
  document: {
    title: string; summary: string; facts: Citation[]; notice: string;
    outline: {heading: string; focus: string; sources: number[]}[];
    issues: string[];
    sections: {index: number; heading: string; body: string; gaps: string[]; citations: Citation[]}[];
  };
};

export const modeNames: Record<Mode, string> = {
  writing: '蜂群写作', decision: '方案研判', supply: '交付风险研判', sfdx: 'SF/DX 材料预检',
};
export const stepStates: Record<Step['status'], string> = {
  pending: '等待中', running: '进行中', failed: '未完成', completed: '已完成', cancelled: '已停止',
  skipped: '未执行', reused: '沿用原稿',
};
export const isLive = (job: Job) => job.status === 'pending' || job.status === 'running';
export const jobTone = (job: Job) => job.verdict === 'attention' ? 'attention' : job.status;
export const jobState = (job: Job) => job.verdict === 'attention' ? '待核对' : stepStates[job.status];
export const jobPath = (id: string) => collaborationPath + '/' + encodeURIComponent(id);
export const nonce = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2,'0')).join('');
export function errorText(error: unknown) {
  if (error instanceof ApiError && error.status < 500) {
    if (error.status === 422 && error.body.includes('"loc"')) return '请检查内容长度、分段数量和特殊字符。';
    return error.message;
  }
  return '暂时无法连接，请刷新任务记录后再试。';
}
