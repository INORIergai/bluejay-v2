// @vitest-environment jsdom
import { cleanup, render, screen, fireEvent } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import AnswerActions from './AnswerActions';
import { request } from './api/client';

vi.mock('./api/client', () => ({ TENANT_ID: 'test', request: vi.fn() }));
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

it('keeps personal actions out of group replies', () => {
  render(<AnswerActions session="s" id="m" text="正文" personal={false}/>);
  expect(screen.getAllByRole('button')).toHaveLength(1);
  expect(screen.getByTitle('复制回答')).toBeTruthy();
});

it('loads recipients without dispatching or choosing one automatically', async () => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', {
    configurable: true, value() { this.open = true; }
  });
  vi.mocked(request).mockResolvedValueOnce([{id:'a',name:'项目助理'}]).mockResolvedValueOnce({apps:[{id:'b',name:'质量分析',policy:{employee:true}},{id:'c',name:'仅技能',policy:{employee:false}}]});
  render(<AnswerActions session="s" id="m" text="正文" personal/>);
  fireEvent.click(screen.getByText('钩子转交'));
  expect(await screen.findByText('项目助理')).toBeTruthy();
  expect((screen.getByRole('combobox') as HTMLSelectElement).value).toBe('');
  expect(screen.getByDisplayValue('正文')).toBeTruthy();
  expect(screen.getByText('@质量分析')).toBeTruthy();
  expect(screen.queryByText('@仅技能')).toBeNull();
  expect(request).toHaveBeenCalledTimes(2);
  expect(request).toHaveBeenCalledWith('/api/bluejay/catalog');
  expect(request).toHaveBeenCalledWith('/api/chat/agents?tenant_id=test');
});
