import {createElement, useMemo, useState, type ReactNode} from 'react';
import {load, JSON_SCHEMA} from 'js-yaml';
import {renderMarkdownBlocks} from './chatHelpers';

const html=new Set('article section header footer div span p br strong b i em u small pre code h1 h2 h3 h4 h5 h6 hr blockquote ul ol li table thead tbody tfoot tr th td caption sub sup'.split(' '));
const svg=new Set('svg g circle ellipse rect path line polygon polyline text tspan title desc'.split(' '));
const numeric=new Set('x y x1 y1 x2 y2 cx cy r rx ry width height dx dy opacity'.split(' '));
const aliases:Record<string,string>={'stroke-width':'strokeWidth','text-anchor':'textAnchor','font-size':'fontSize','font-weight':'fontWeight','viewbox':'viewBox'};

// A detached template is inert. Rebuild only data and geometry as fresh React nodes.
// No source node, inline style, URL, handler, id or custom element is ever mounted.
export function markup(source:string, vector:boolean){
  const template=document.createElement('template');
  template.innerHTML=source;
  let budget=4000;
  function children(parent:Node, depth:number, inside:boolean):ReactNode[]{
    if(depth>40)throw Error();
    return Array.from(parent.childNodes).map((node,index)=>{
      if(--budget<0)throw Error();
      if(node.nodeType===3)return node.textContent;
      if(node.nodeType!==1)return null;
      const el=node as Element;
      const tag=el.localName.toLowerCase();
      const draw=inside||tag==='svg';
      if(!(draw?svg:html).has(tag))return null;
      const props:Record<string,string|number>={key:index};
      if(draw)for(const attr of Array.from(el.attributes)){
        const name=attr.name.toLowerCase(),v=attr.value.trim();
        if((numeric.has(name)||name==='stroke-width'||name==='font-size'||name==='font-weight')&&/^-?[\d.]{1,8}%?$/.test(v))
          props[aliases[name]||name]=v;
        if(['fill','stroke'].includes(name)&&/^(#[a-fA-F0-9]{3,8}|[a-zA-Z]{1,20})$/.test(v))props[name]=v;
        if(name==='text-anchor'&&['start','middle','end'].includes(v))props.textAnchor=v;
        if(name==='viewbox'&&/^[\d., +eE-]{1,96}$/.test(v))props.viewBox=v;
        if(['d','points'].includes(name)&&/^[MmZzLlHhVvCcSsQqTtAaEe\d., +\s-]{1,60000}$/.test(v))props[name]=v;
        if(name==='transform'&&/^(?:translate|scale|rotate|matrix)\([\d., +eE-]{1,80}\)$/.test(v))props.transform=v;
      }
      if(tag==='br'||tag==='hr')return createElement(tag,props);
      return createElement(tag,props,children(el,depth+1,draw));
    });
  }
  if(vector&&!template.content.querySelector('svg'))throw Error();
  return children(template.content,0,vector);
}

export function csv(text:string){
  const rows:string[][]=[];
  let row:string[]=[],cell='',quoted=false;
  for(let i=0;i<text.length;i++){
    const c=text[i];
    if(c==='"'){
      if(quoted&&text[i+1]==='"'){cell+='"';i++;}
      else quoted=!quoted;
    }else if(!quoted&&(c===','||c==='\n'||c==='\r')){
      row.push(cell);cell='';
      if(row.length>100)throw Error();
      if(c!==','){
        if(c==='\r'&&text[i+1]==='\n')i++;
        rows.push(row);row=[];
        if(rows.length>=500)return rows;
      }
    }else cell+=c;
  }
  if(quoted)throw Error();
  if(cell||row.length)rows.push([...row,cell]);
  return rows;
}

function structured(source:string,ext:string){
  if(ext==='xml'){
    if(/<!DOCTYPE|<!ENTITY|<\?xml-stylesheet/i.test(source))throw Error();
    const doc=new DOMParser().parseFromString(source,'application/xml');
    if(doc.querySelector('parsererror'))throw Error();
    let count=0;
    function tree(el:Element,depth:number):ReactNode{
      if(depth>40||++count>3000)throw Error();
      const title=el.tagName+Array.from(el.attributes,a=>' '+a.name+'='+a.value).join('');
      return <details open={depth<3} key={count} className="pl-3"><summary>{title}</summary>
        {Array.from(el.childNodes,n=>n.nodeType===1?tree(n as Element,depth+1):n.textContent)}</details>;
    }
    return tree(doc.documentElement,0);
  }
  if(ext!=='json'&&/(^|\s)[&*!]|<<:/.test(source))throw Error();
  const parsed=ext==='json'?JSON.parse(source):load(source,{schema:JSON_SCHEMA});
  const seen=new WeakSet();
  let count=0;
  const formatted=JSON.stringify(parsed,(_k,v)=>{
    if(++count>20000)throw Error();
    if(v&&typeof v==='object'){
      if(seen.has(v))throw Error();
      seen.add(v);
    }
    return v;
  },2);
  return <pre>{formatted}</pre>;
}

function render(text:string,ext:string){
  if(text.length>200000)throw Error();
  if(ext==='html'||ext==='htm'||ext==='svg')return markup(text,ext==='svg');
  if(ext==='md'||ext==='markdown'){
    if(/^\s*(?:>\s*){20}/m.test(text))throw Error();
    return renderMarkdownBlocks(text,true,{offline:true});
  }
  if(ext==='csv'){
    const rows=csv(text);
    return <>{rows.length===500&&<small>最多显示前 500 行</small>}<table><tbody>{rows.map((row,i)=><tr key={i}>
      {row.map((value,j)=><td key={j}>{value}</td>)}
    </tr>)}</tbody></table></>;
  }
  return structured(text,ext);
}

export default function DocumentPreview({text,ext}:{text:string;ext:string}){
  const [source,toggle]=useState(false);
  const [scale,setScale]=useState(100);
  const content=useMemo(()=>{try{return render(text,ext)}catch{return null}},[text,ext]);
  return <div className="min-w-0">
    <div className="sticky top-0 z-10 mb-3 flex items-center gap-2 border-b bg-white py-2 text-sm">
    <button type="button" className="mr-auto text-blue-700" onClick={()=>toggle(!source)}>{source?'返回预览':'查看源码'}</button>
    <button type="button" aria-label="缩小" className="size-8 rounded border disabled:opacity-40" disabled={scale<=50} onClick={()=>setScale(scale-25)}>−</button>
    <button type="button" aria-label="重置缩放" className="w-14 tabular-nums" onClick={()=>setScale(100)}>{scale}%</button>
    <button type="button" aria-label="放大" className="size-8 rounded border disabled:opacity-40" disabled={scale>=200} onClick={()=>setScale(scale+25)}>+</button>
    </div>
    {!source&&content===null&&<p>格式无效或内容过于复杂，已显示源码。</p>}
    <div className="bj-document" style={{zoom:scale/100}}>{source||content===null?<pre>{text}</pre>:content}</div>
  </div>;
}
