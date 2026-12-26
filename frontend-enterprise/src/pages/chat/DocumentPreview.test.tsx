// @vitest-environment jsdom
import {render,cleanup,fireEvent} from '@testing-library/react';
import {it,expect,afterEach} from 'vitest';
import DocumentPreview from './DocumentPreview';
import {chartOptions} from './Chart';

afterEach(cleanup);

it('keeps markup inert and preserves the exact source',()=>{
  const text='<h1 onclick="bad()">Report</h1><img src="/test"><iframe></iframe><script>bad()</script>';
  const view=render(<DocumentPreview text={text} ext="html"/>);
  expect(view.getByRole('heading').textContent).toBe('Report');
  expect(view.container.querySelector('img,script,iframe,[onclick]')).toBeNull();
  fireEvent.click(view.getByRole('button',{name:'查看源码'}));
  expect(view.container.querySelector('pre')?.textContent).toBe(text);
});

it('preserves quoted delimiters',()=>{
  const view=render(<DocumentPreview text={'a,b\n"x,y","a""b"'} ext="csv"/>);
  expect(view.getAllByRole('cell').map(cell=>cell.textContent)).toEqual(['a','b','x,y','a"b']);
});

it('only accepts bounded chart data',()=>{
  const series={type:'pie',data:[{name:'A',value:3}]};
  expect(chartOptions(JSON.stringify({series})).series).toEqual([{...series,name:''}]);
  for(const extra of [{formatter:'bad'},{symbol:'image://host'},{data:Array(501).fill(1)},{type:'custom'}]){
    expect(()=>chartOptions(JSON.stringify({series:{...series,...extra}}))).toThrow();
  }
});
