// @vitest-environment jsdom
import { cleanup, render, screen, fireEvent } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { request } from './api/client';
import ManagedApps from './ManagedApps';

vi.mock('./api/client', () => ({ request: vi.fn(), TENANT_ID: 'test', authHeader: () => ({}) }));
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});
const app = {
  id: 'qa',
  name: '质量分析',
  space: 'QA',
  policy: { employee: true, confirm: true },
  params: {
    properties: {
      query: { title: '任务', type: 'string' },
      department: { title: '责任部门', type: 'string' },
    },
    required: ['query', 'department'],
  },
};
it('prefills an explicitly mentioned employee and only submits confirmed fields', async () => {
  const calls: string[] = [];
  vi.mocked(request).mockImplementation(async (path, options) => {
    if (path.endsWith('/catalog')) return { developer: false, apps: [app], owned: [], spaces: [] };
    if (options?.method === 'POST') {
      calls.push(String(options.body));
      return { id: 'r', status: 'success', app: 'qa', answer: '检查完成', elapsed: 10 };
    }
    return [];
  });
  render(<ManagedApps mention={{ name: '质量分析', text: '分析异常' }} />);
  expect(await screen.findAllByDisplayValue('分析异常')).toHaveLength(2);
  expect(calls).toEqual([]);
  fireEvent.change(screen.getByLabelText(/责任部门/), { target: { value: 'QA' } });
  fireEvent.click(screen.getByText('确认参数并运行'));
  await screen.findByText('检查完成');
  expect(calls).toHaveLength(1);
  expect(JSON.parse(calls[0])).toMatchObject({
    inputs: { query: '分析异常', department: 'QA' },
    confirmed: true,
  });
});
it('asks the user to disambiguate identical employee names across spaces', async () => {
  vi.mocked(request).mockImplementation(async (path) =>
    path.endsWith('/catalog')
      ? {
          developer: false,
          apps: [app, { ...app, id: 'qa2', space: 'QA2' }],
          owned: [],
          spaces: [],
        }
      : [],
  );
  render(<ManagedApps mention={{ name: '质量分析', text: '分析异常' }} />);
  await screen.findByText('没有唯一匹配的应用员工，请手动选择。');
  expect(screen.queryByText('确认参数并运行')).toBeNull();
});
