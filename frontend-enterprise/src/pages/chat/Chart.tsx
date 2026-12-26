import {useEffect,useRef,useState} from 'react';
import {init,use,type EChartsCoreOption} from 'echarts/core';
import {BarChart,LineChart,PieChart} from 'echarts/charts';
import {GridComponent,LegendComponent,TitleComponent,TooltipComponent} from 'echarts/components';
import {CanvasRenderer} from 'echarts/renderers';

use([BarChart,LineChart,PieChart,GridComponent,LegendComponent,TitleComponent,TooltipComponent,CanvasRenderer]);

function label(value:unknown){
  if(typeof value!=='string'||value.length>150)throw Error();
  return value;
}
function number(value:unknown){
  if(typeof value!=='number'||!Number.isFinite(value))throw Error();
  return value;
}

// Only construct options from bounded labels and numeric data.
export function chartOptions(code:string):EChartsCoreOption{
  if(code.length>100000)throw Error();
  const data=JSON.parse(code,(key,value)=>{
    if(/^(?:__proto__|prototype|constructor|formatter|renderItem|graphic|link|image|symbol|toolbox)$/i.test(key)
       ||(typeof value==='string'&&/https?:|javascript:|data:|image:\/\/|function\s*\(|=>/i.test(value)))throw Error();
    return value;
  });
  const items: Array<{type:string;name?:string;data:unknown}>=Array.isArray(data.series)?data.series:[data.series];
  if(!items.length||items.length>12)throw Error();
  const pie=items[0].type==='pie';
  const series=items.map(item=>{
    if(!['bar','line','pie'].includes(item.type)||pie!==(item.type==='pie')||!Array.isArray(item.data)||item.data.length>500)throw Error();
    return {type:item.type,name:label(item.name??''),data:item.data.map((v:unknown)=>{
      if(!v||typeof v!=='object')return number(v);
      const point=v as {value:number;name?:string};
      return {value:number(point.value),name:label(point.name??'')};
    })};
  });
  const axis=Array.isArray(data.xAxis)?data.xAxis[0]:data.xAxis;
  if(!pie&&(!Array.isArray(axis?.data)||axis.data.length>500))throw Error();
  return {animation:false,title:{text:label(data.title?.text??''),textStyle:{fontSize:14}},
    legend:{top:30,type:'scroll'},tooltip:{renderMode:'richText'},
    ...(!pie?{grid:{left:55,right:20,top:80,bottom:45},xAxis:{type:'category',data:axis.data.map(label)},yAxis:{type:'value'}}:{}),series};
}

export default function Chart({code}:{code:string}){
  const ref=useRef<HTMLDivElement>(null);
  const [error,fail]=useState(false);
  useEffect(()=>{
    const el=ref.current;
    if(!el)return;
    let chart:ReturnType<typeof init>|undefined;
    const observer=new ResizeObserver(()=>chart?.resize());
    try{
      const options=chartOptions(code);
      chart=init(el,undefined,{renderer:'canvas'});
      chart.setOption(options);
      observer.observe(el);
      fail(false);
    }catch{fail(true)}
    return ()=>{observer.disconnect();chart?.dispose()};
  },[code]);
  return <figure><div ref={ref} className="h-80 w-full" hidden={error} role="img" aria-label="数据图表"/>
    {error&&<p>图表配置不支持或不安全，已禁用渲染。</p>}
    <details open={error}><summary>图表数据</summary><pre className="overflow-auto">{code}</pre></details>
  </figure>;
}
