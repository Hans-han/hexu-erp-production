import React,{useMemo,useRef,useState} from 'react'
import {IconGripVertical,IconSearch,IconCheck,IconBox,IconAlertTriangle} from '@tabler/icons-react'
import {measureConflict} from './nameReview.js'
import {Button} from './ui.jsx'

const flavor='application/x-hexu-mapping'
const normalize=s=>s.normalize('NFKC').trim().toLowerCase().replace(/\s+/g,'')
const limit=16

// A drag never carries inventory data. Resolve both ends against this live batch.
export default function MappingBoard({current,batch,change,busy,render}){
 const [target,select]=useState(null)
 const [query,search]=useState('')
 const [size,more]=useState(limit)
 const [hover,setHover]=useState(null)
 const [note,announce]=useState(null)
 const buffer=useRef(null), list=useRef(null)
 const editable=current.filter(i=>!i.saved)
 const active=editable.find(i=>i.row.row===target)||editable.find(i=>!i.checked&&!i.bulk)||editable.find(i=>!i.checked)||editable[0]
 const row=active?.row
 const suggestions=query.trim() ? 0 : row?.options.length||0
 const indexed=useMemo(()=>batch.products.map(p=>[p,normalize([p.name,p.spec,p.sku,p.code,p.owner,p.barcode].join(' '))]),[batch.products])
 const ranked=useMemo(()=>new Map((row?.options||[]).map(o=>[o.sku,o])),[row])
 const candidates=useMemo(()=>{
  const terms=query.normalize('NFKC').trim().toLowerCase().split(/\s+/).filter(Boolean)
  if(terms.length)return indexed.filter(([,key])=>terms.every(term=>key.includes(term))).map(([p])=>p)
  return [...Array.from(ranked.values(),o=>o.product),...batch.products.filter(p=>!ranked.has(p.sku))]
 },[indexed,ranked,query,batch.products])
 function focus(item){
  if(item.saved||busy||target===item.row.row)return
  select(item.row.row);announce('');more(limit)
  if(list.current)list.current.scrollTop=0
 }
 function assign(item,product){
  if(!item||item.saved||busy||!product||batch.byId.get(product.sku)!==product)return
  focus(item)
  if(item.product?.sku===product.sku){announce({n:item.row.row,sku:product.sku,text:'本行已选择该商品'});return}
  change(item,{sku:product.sku})
  announce({n:item.row.row,sku:product.sku,text:'第 '+item.row.row+' 行已改选，请核对后勾选。'})
 }
 function stop(){buffer.current=null;setHover(null)}
 function start(e,kind,id){
  if(busy||!e.dataTransfer){e.preventDefault();return}
  buffer.current={kind,id}
  e.dataTransfer.setData(flavor,kind)
  e.dataTransfer.effectAllowed='link'
 }
 function bind(kind,id){
  const key=kind+':'+id
  return {
   'data-over':hover===key||undefined,
   onDragOver(e){
    if(busy||!buffer.current||buffer.current.kind===kind)return
    e.preventDefault();e.dataTransfer.dropEffect='link'
    setHover(key)
   },
   onDragLeave(e){if(!e.currentTarget.contains(e.relatedTarget))setHover(v=>v===key?null:v)},
   onDrop(e){
    e.preventDefault();e.stopPropagation()
    const drag=buffer.current
    stop()
    if(!drag||busy||drag.kind===kind||e.dataTransfer?.getData(flavor)!==drag.kind)return
    const item=editable.find(i=>i.row.row===(kind==='row'?id:drag.id))
    const sku=kind==='product'?id:drag.id
    assign(item,batch.byId.get(sku))
   }
  }
 }
 return <div className="nm-board" onDragEnd={stop} onDrop={stop}>
  <div className="nm-rows">
   <div className="nm-cap"><b>供方发票</b><b>对应库存商品</b><b>人工审核</b></div>
   {current.map(item=>{
    const n=item.row.row
    const props=item.saved?{}:{...bind('row',n),'data-current':active===item||undefined,
      onFocus:()=>focus(item),onClick:()=>focus(item)}
    const handle=!item.saved&&<button type="button" className="nm-handle" draggable={!busy}
      aria-label={'选择第'+n+'行 '+item.row.name} aria-pressed={active===item}
      onDragStart={e=>start(e,'row',n)} onClick={()=>focus(item)}>
     <IconGripVertical size={17}/>第 {n} 行
    </button>
    return render(item,{props,handle,edited:!item.saved&&item.edited,stockMeasures:batch.stock_measures})
   })}
  </div>
  {active&&<aside className="nm-catalog" aria-label="吉客云商品库">
   <div className="nm-catalog-head">
    <div className="between"><h2><IconBox size={18}/>吉客云商品库</h2><small>{candidates.length} 项</small></div>
    <div className="nm-search"><IconSearch size={16}/>
     <input type="search" aria-label="搜索库存商品" placeholder="搜品名、规格、货号或条码" value={query}
      onChange={e=>{search(e.target.value);more(limit);list.current.scrollTop=0}}/>
    </div>
    <div className="nm-current" title={row.name}>第 {row.row} 行 · <b>{row.name}</b></div>
    <small role="status" data-conflict={active.blocked||undefined}>{active.blocked?'规格冲突，请另选库存商品。':note?.n===row.row&&note.sku===active.product?.sku?note.text:'拖到左侧发票行，或点击商品配对。'}</small>
   </div>
   <div className="nm-products" ref={list}>
    {candidates.slice(0,size).map((p,i)=>{
     const selected=p.sku===active.product?.sku
     const reason=ranked.get(p.sku)?.reason
     const mismatch=(selected||ranked.has(p.sku)||query.trim().length>0)&&measureConflict(row,batch.stock_measures?.[p.sku])
     return <React.Fragment key={p.sku}>
      {suggestions>0&&i===0&&<div className="nm-group">本行候选 · {suggestions}</div>}
      {suggestions>0&&i===suggestions&&<div className="nm-group">其他商品</div>}
      <button type="button" className="nm-stock" data-blocked={mismatch||undefined} data-candidate={i<suggestions||undefined} draggable={!busy} aria-pressed={selected}
       {...bind('product',p.sku)} onDragStart={e=>start(e,'product',p.sku)} onClick={()=>assign(active,p)}>
      <IconGripVertical size={17}/>
      <span><span className="nm-product-name"><b>{p.name}</b><span className="nm-spec">{p.spec||'无规格'}</span></span>
       <small>{p.code||p.sku} · {p.owner}</small>
       {mismatch&&<small className="nm-mismatch"><IconAlertTriangle size={14}/> 规格不符</small>}
       {!mismatch&&(row.aiSku===p.sku||reason&&reason!=='库存全称匹配')&&<small className="nm-reason">{row.aiSku===p.sku?(row.mockAI?'模拟 AI 推荐':'AI 推荐'):reason}</small>}
      </span>
      {selected&&!mismatch&&<IconCheck size={16}/>}
     </button></React.Fragment>
    })}
    {!candidates.length&&<p>没有符合条件的商品。<Button kind="link" onClick={()=>search('')}>清除搜索</Button></p>}
    {candidates.length>size&&<Button kind="link" onClick={()=>more(size+limit)}>加载更多商品</Button>}
   </div>
  </aside>}
 </div>
}
