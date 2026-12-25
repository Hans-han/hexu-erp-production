import React,{useEffect,useRef,useState} from 'react'
import {Button,Drawer,money,number,Tag} from './ui.jsx'
import {api,post} from './liveApi.js'
import './priceGroups.css'

const endpoint='/api/sales-desk'
const tabs=['可确认','缺供货价','单独核对']
const pageSize=10
function cents(value){
  if(!/^\d{1,12}(\.\d{1,2})?$/.test(value))return null
  const [yuan,tail='']=value.split('.')
  const n=Number(yuan)*100+Number(tail.padEnd(2,'0'))
  return n>0&&n<=1e13?n:null
}
function total(qty,unit){
  if(!unit)return '待补'
  const n=BigInt(qty)*BigInt(unit)
  return '¥'+(n/100n).toLocaleString('zh-CN')+'.'+String(n%100n).padStart(2,'0')
}
function Paged({items,render}){
  const [offset,move]=useState(0)
  return <>
    {items.slice(offset,offset+pageSize).map(render)}
    {items.length>pageSize&&<nav aria-label="分组翻页" className="row">
      <Button disabled={!offset} onClick={()=>move(offset-pageSize)}>上页</Button>
      <small>{offset/pageSize+1} / {Math.ceil(items.length/pageSize)}</small>
      <Button disabled={offset+pageSize>=items.length} onClick={()=>move(offset+pageSize)}>下页</Button>
    </nav>}
  </>
}

function Group({item:g,onSave,busy,disabled,drafts}){
  const [{input,note,excluded},update]=useState(()=>drafts.get(g.group)||{input:'',note:'',excluded:new Set()})
  function edit(change){
    const next={input,note,excluded,...change}
    if(next.input||next.note||next.excluded.size)drafts.set(g.group,next)
    else drafts.delete(g.group)
    update(next)
    check(false)
  }
  const [confirmed,check]=useState(false)
  const manual=g.supply==null
  const supply=manual?cents(input):g.supply
  const count=g.orders.length-excluded.size
  const selected=g.orders.filter(o=>!excluded.has(o.line_id))
  const qty=selected.reduce((v,o)=>v+o.qty,0)
  const over=supply&&selected.some(o=>supply*o.qty>1e13)
  function toggle(id){
    const next=new Set(excluded)
    if(next.has(id))next.delete(id)
    else next.add(id)
    edit({excluded:next})
  }
  return <article className="pg-item">
    <div className="between"><b>{g.client} · {g.brand}</b><Tag tone={manual?'amber':'green'}>{g.sources.supply||'待补供货价'}</Tag></div>
    <strong>{g.goods_name}</strong>
    <small>{[g.day,g.platform,g.seller,'SKU '+g.sku,g.spec,g.barcode&&'条码 '+g.barcode].filter(Boolean).join(' · ')}</small>
    {g.supplier&&<small>进项草稿 · {g.supplier} · {g.incoming}</small>}
    <div className="pg-amount">
      <div><small>供货单价</small><b>{money(supply)}</b></div>
      <div><small>对下单价</small><b>{money(g.sale)}</b></div>
      <div><small>供货合计</small><b>{total(qty,supply)}</b></div>
      <div><small>销售合计</small><b>{total(qty,g.sale)}</b></div>
    </div>
    <details>
      <summary>已选 {number(count)} / {number(g.orders.length)} 行 · {number(qty)} 件　查看单号与来源</summary>
      <p className="sub">客户 · {g.sources.client}　品牌 · {g.sources.brand}　平台 · {g.sources.platform}　对下 · {g.sources.sale}</p>
      <Paged items={g.orders} render={o=><label className="pg-check" key={o.line_id}>
        <input type="checkbox" disabled={busy} checked={!excluded.has(o.line_id)}
          onChange={()=>toggle(o.line_id)} aria-label={'选中 '+o.order_no+' '+o.web_order_no}/>
        <span>{o.order_no}<small>网店 {o.web_order_no||'未提供'}</small></span>
        <span>{number(o.qty)} 件</span>
      </label>}/>
    </details>
    {manual&&<div className="pg-fill">
      <label>供货单价（元）<input disabled={busy} inputMode="decimal" placeholder="填一次" value={input}
        onChange={e=>edit({input:e.target.value})}/></label>
      <label>本组补价依据<input disabled={busy} maxLength={200} placeholder="供方报价单或核对记录" value={note}
        onChange={e=>edit({note:e.target.value})}/></label>
    </div>}
    {(over||manual&&input&&!supply)&&<small role="alert" className="live-warn">{over?'单行金额超限':'请填写正数，最多两位小数'}</small>}
    <label className="pg-check"><input type="checkbox" disabled={busy||!count||!supply||!!over} checked={confirmed}
      onChange={e=>check(e.target.checked)}/>已核对所选 {number(count)} 行的归属、规格和价格，确认供货条件一致</label>
    <Button kind="primary" disabled={busy||disabled||!confirmed||!count||!supply||!!over||(manual&&!note.trim())}
      onClick={()=>onSave({group:g.group,supply,note:note.trim(),exclude:[...excluded],confirmed:true},count)}>
      确认核价 {number(count)} 行</Button>
  </article>
}

function CrossPage({scope,close,openDesk}){
  const [revision,reload]=useState(0)
  const [data,setData]=useState(null)
  const [notice,notify]=useState('')
  const [error,fail]=useState('')
  const [busy,wait]=useState(false)
  const writing=useRef(false)
  const drafts=useRef(new Map()).current
  const [mode,setMode]=useState(0)
  const url=endpoint+'?'+new URLSearchParams({view:'price_groups',...scope})
  useEffect(()=>{
    const c=new AbortController()
    api(url,{signal:c.signal}).then(obj=>{
      if(c.signal.aborted)return
      if(!obj.rights?.finance||!Array.isArray(obj.groups)||!Array.isArray(obj.blocked))throw Error('无法读取核价范围')
      setData(obj)
      setMode(obj.groups.some(g=>g.supply!=null)?0:obj.groups.length?1:2)
    }).catch(e=>{if(!c.signal.aborted)fail(e.message)})
    return ()=>c.abort()
  },[url,revision])
  function retry(){
    drafts.clear()
    fail('');setData(null);reload(n=>n+1)
  }
  function discard(except){
    return ![...drafts.keys()].some(k=>k!==except)||window.confirm('其他未保存的补价或勾选会清空，确定继续吗？')
  }
  function dismiss(){
    if(writing.current||!discard())return false
    close()
    if(notice||error){
      window.dispatchEvent(new Event('invoice-changed'))
      window.dispatchEvent(new Event('hexu:group-priced'))
    }
    return true
  }
  async function save(fields,count){
    if(writing.current||error||!discard(fields.group))return
    writing.current=true
    wait(true)
    try{
      const result=await post(endpoint,{...scope,...fields,action:'group_price',version:data.version})
      if(!result.ok||result.count!==count)throw Error('提交结果待核对，请重新读取后检查已核价行')
      notify('已保存 '+number(count)+' 行核价。')
      retry()
    }catch(e){fail(e.message)}
    finally{writing.current=false;wait(false)}
  }
  const lists=data?[data.groups.filter(g=>g.supply!=null),data.groups.filter(g=>g.supply==null),data.blocked]:[]
  return <Drawer className="pg-drawer" title="跨页分组核价" subtitle={[scope.client==='__unassigned__'?'未归属':scope.client||'全部客户',scope.q,'截至 '+scope.until].filter(Boolean).join(' · ')}
    onClose={dismiss} footer={<><small>只保存核价，不修改价目表或吉客云。</small><Button disabled={busy} onClick={dismiss}>返回列表</Button></>}>
    {notice&&<p className="pg-confirmed" role="status">{notice}</p>}
    {error&&<div role="alert" className="live-warn">{error} <Button onClick={()=>discard()&&retry()}>重新核对范围</Button></div>}
    {!data?!error&&<p role="status">正在核对全部待核价行…</p>:data.total===0?<p className="empty">当前范围已无待核价行。</p>:<>
      <div className="between"><b>全部待核价 {number(data.total)} 行</b><small>同步于 {data.observed_at}</small></div>
      <div className="seg pg-tabs" role="group" aria-label="跨页核价状态">
        {lists.map((items,i)=><button type="button" key={i} aria-pressed={mode===i} disabled={busy}
          onClick={()=>setMode(i)}>{tabs[i]} {number(i===2?items.length:items.reduce((n,g)=>n+g.orders.length,0))}</button>)}
      </div>
      {busy&&<p role="status">正在复核整组订单并保存…</p>}
      {!lists[mode].length?<p className="empty">此分类没有待处理行。</p>:<Paged key={mode} items={lists[mode]} render={item=>mode!==2?
        <Group key={item.group} drafts={drafts} item={item} busy={busy} disabled={!!error} onSave={save}/>:
        <article key={item.line_id} className="pg-item"><strong>{item.goods_name} · {item.sku}</strong>
          <small>{item.order_no} · 网店 {item.web_order_no||'未提供'}</small>
          <div className="between"><span>{item.reason}</span>
          {openDesk&&<Button kind="soft" onClick={()=>{if(dismiss())openDesk('sales-desk',{order:{line_id:item.line_id},initial:'price'})}}>单独核对</Button>}</div>
        </article>}/>}
    </>}
  </Drawer>
}

export default function PriceGroups({q,day,client,disabled,openDesk}){
  const [open,show]=useState(false)
  return <>
    <Button kind="soft" disabled={disabled} title="按客户、截止日和关键词跨页分组，使用前请清除本页过滤" onClick={()=>show(true)}>跨页分组核价</Button>
    {open&&<CrossPage scope={{q,until:day,client}} openDesk={openDesk} close={()=>show(false)}/>}
  </>
}
