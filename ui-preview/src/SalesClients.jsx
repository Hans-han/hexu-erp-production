import SmartSelect from './SmartSelect.jsx'
import React,{useEffect,useMemo,useRef,useState} from 'react'
import {api,useRead} from './liveApi.js'
import {Button,Drawer} from './ui.jsx'
import {Edit} from './SalesFollow.jsx'
import {hasModule} from './moduleAccess.js'
import {cell,downloadCSV} from './adMonitorRows.js'
import './salesClients.css'

const names={my_clients:'客户档案',my_quotes:'销售报价单',repurchase:'复购提醒'}
const money=n=>n==null?'—':'¥'+(n/100).toFixed(2)
function clientRequest(page,historic,customer,criteria={}){
 const query=new URLSearchParams({view:page,compact:1,...criteria})
 if(historic)query.set('history','1')
 if(customer&&customer!=='*')query.set('customer',customer)
 return '/api/sales-desk?'+query
}
const phases=['待回访','即将复购','已安排','已跟进','记录不足','全部']
const date=r=>r.ordered_at?.slice(0,10)||'日期待核'
function Profile({c,session,go,openDesk,cash,historic}){
 const [max,more]=useState(20)
 const titles=[...new Set(c.lines.flatMap(r=>r.titles))]
 const bills=c.lines.filter(r=>r.payment)
 return <>
  <div className="between"><div><h2>{c.name}</h2><small>{c.code||'客户编号待核'} · {c.channel||'渠道待核'}</small></div>
   <div className="row">{['repurchase','my_quotes'].map(page=>hasModule(session,page)&&<Button key={page} kind={page==='my_quotes'?'primary':'soft'} onClick={()=>go({page,clientId:c.id})}>{page==='my_quotes'?'生成报价':names[page]}</Button>)}</div></div>
  <div className="sc-facts"><div>有效订单<b>{c.orders} 单</b></div><div>最近下单<b>{date(c.lines[0])}</b></div><div>已购商品<b>{new Set(c.lines.map(x=>JSON.stringify([x.sku,x.spec]))).size} 款</b></div></div>
  <div><h3>开票抬头</h3>{titles.join(' / ')||'暂无已关联抬头'}</div>
  {cash&&<div><h3>回款记录</h3>{bills.length?bills.map(r=><div key={r.line_id}>{r.order_no} · {r.payment.status} · 已收 {money(r.payment.received)} · 余额 {money(r.payment.balance)}</div>):'暂无已关联回款记录'}</div>}
  <h3>历史订单 · 原单单价</h3>
  {c.lines.slice(0,max).map(r=><article key={r.line_id}><div><strong>{r.goods_name}</strong><small>{r.spec} · {date(r)} · {r.status_name}</small>
    <button disabled={historic} className="sf-link" onClick={()=>openDesk('sales-desk',{order:r,initial:'sale'})}>{r.order_no}</button></div>
    <b>{money(r.source_sale_unit_cents)} × {r.qty}</b></article>)}
  {max<c.lines.length&&<Button onClick={()=>more(max+20)}>加载更多订单 · 还有 {c.lines.length-max} 行</Button>}
 </>
}
function Quote({c,enabled,productId,historic}){
 const [selection,set]=useState(productId?{[productId]:{on:true}}:{})
 const [exporting,busy]=useState(false),[notice,inform]=useState('')
 const exportingRequest=useRef(null)
 useEffect(()=>()=>exportingRequest.current?.abort(),[])
 const entries=c.products.map(p=>{
   const draft=selection[p.id]||{}
   const price=p.offer?p.offer.cents:/^\d{1,7}(\.\d{1,2})?$/.test(draft.price)?Math.round(Number(draft.price)*100):0
   const qty=draft.qty??'1'
   return {p,draft,price,qty,valid:!!p.unit?.trim()&&price>0&&/^[1-9]\d{0,5}$/.test(qty)}
 })
 if(productId)entries.sort((a,b)=>Number(b.p.id===productId)-Number(a.p.id===productId))
 const picked=entries.filter(x=>x.draft.on)
 const valid=picked.length>0&&picked.every(x=>x.valid)
 const total=picked.reduce((s,x)=>s+x.price*Number(x.qty),0)
 function change(p,v){set(old=>({...old,[p.id]:{...old[p.id],...v}}))}
 async function save(){
   if(!valid||!enabled||exportingRequest.current||!c.code)return
   const request=new AbortController()
   exportingRequest.current=request
   busy(true);inform('')
   try{
     // Refresh the role-scoped projection so a stale tab cannot export a
     // changed or expired quote, or export after a module is withdrawn.
     const fresh=await api(clientRequest('my_quotes',historic,c.id),{signal:request.signal})
     if(request.signal.aborted)return
     const customer=fresh.quote_export&&fresh.customers.find(x=>x.id===c.id)
     const matching=picked.every(({p})=>{
       const latest=customer?.products.find(x=>x.id===p.id)
       if(!latest||latest.unit!==p.unit)return false
       return ['cents','sheet','unit','start','end'].every(key=>latest.offer?.[key]===p.offer?.[key])
     })
     if(!matching){inform('报价、单位或导出权限已变化，请重新载入并核对后再导出。');return}
     const rows=[['销售报价单',c.name,'客户编号',c.code,'报价日期',fresh.today],['商品名称','货品编号','规格','单位','数量','单价（元）','小计（元）','有效期至'],
      ...picked.map(({p,qty,price})=>[p.goods_name,'\u200b'+p.sku,p.spec,p.unit,qty,(price/100).toFixed(2),(price*qty/100).toFixed(2),p.offer?.end||'未注明']),
      ['合计','','','','','',(total/100).toFixed(2)]]
     downloadCSV('\uFEFF'+rows.map(r=>r.map(cell).join(',')).join('\r\n'),(c.name+'-销售报价单-'+fresh.today+'.csv').replace(/[\\/:*?"<>|]/g,'_'))
   }catch{if(!request.signal.aborted)inform('无法重新核对报价和权限，未导出。请重试。')}
   finally{exportingRequest.current=null;if(!request.signal.aborted)busy(false)}
 }
 return <>
  <div className="between"><h2>{c.name}</h2><Button onClick={()=>set(Object.fromEntries(c.products.filter(p=>p.offer).map(p=>[p.id,{...selection[p.id],on:true}])))} disabled={!c.products.some(p=>p.offer)}>选中有专属价的商品</Button></div>
  <p className="sub">已购商品 · 按吉客云快照匹配有效报价。历史单价仅供参考，不随表导出。</p>
  {entries.map(({p,qty,price,draft,valid})=><article key={p.id}>
   <div><label><input type="checkbox" checked={!!draft.on} onChange={e=>change(p,{on:e.target.checked})}/> {p.goods_name}</label>
    <small>{p.sku} · {p.spec} · 最近原单 {money(p.source_sale_unit_cents)}</small>
    {p.offer?<strong>专属价 {money(price)} / {p.offer.unit}<small>{p.offer.sheet} · {p.offer.end||'未注明截止日期'}</small></strong>:<>
     <small>{p.quote_reason||'无唯一有效报价'}</small>
     {p.unit?.trim()&&c.code&&<label>手填单价（元） / {p.unit}<input aria-label="本次报价" placeholder="仅用于本次报价" inputMode="decimal" value={draft.price||''} onChange={e=>change(p,{price:e.target.value,on:true})}/></label>}
    </>}
   </div><div><label>数量 <input value={qty} inputMode="numeric" aria-label={'数量 '+p.sku} onChange={e=>change(p,{qty:e.target.value,on:true})}/></label>
   {draft.on&&<small>{valid?money(qty*price):!p.unit?.trim()?'缺少原单单位，不能导出':'请核对正整数数量及单价'}</small>}</div></article>)}
  {!c.code&&<p role="status">客户编号待核，暂不能导出报价。</p>}
  {notice&&<p role="status">{notice}</p>}
  <div className="between sc-total"><b>已选 {picked.length} 款 · {valid?money(total):'—'}</b>
   {enabled?<Button kind="primary" disabled={!valid||!c.code||exporting} onClick={save}>{exporting?'核对中…':'下载报价单 CSV'}</Button>:<small>未授权导出</small>}</div>
 </>
}
function Reminders({data,today,session,retry,go,criteria,change,search,type}){
 const [edit,select]=useState(null),[msg,say]=useState('')
 const loading=!data||search.trim()!==criteria.q
 const visible=loading?[]:data.reminders
 return <>
  <div className="sc-tabs">{phases.map(k=><button key={k} aria-pressed={criteria.phase===k} onClick={()=>change({phase:k})}>{k} <b>{data?.counts[k]??'—'}</b></button>)}</div>
  <input type="search" maxLength={180} placeholder="搜索客户、商品、货号或规格" value={search} onChange={e=>type(e.target.value)}/>
  <small>同一客户、渠道、商品按采购日去重，至少 3 天记录。预计日期为最近采购日加上采购间隔中位数，仅供回访参考。</small>
  {loading?<p role="status">正在整理回访计划…</p>:!visible.length&&<p>当前没有匹配记录，可切换到其他状态查看。</p>}
  {msg&&<div role="status">{msg}</div>}
  {visible.map(p=><article key={JSON.stringify([p.customer.id,p.id])}><div>
   <strong>{p.customer.name} · {p.goods_name}</strong><small>{p.sku} · {p.spec} · {p.customer.channel} · {p.visits} 个采购日</small>
   <b>{p.due?'预计 '+p.due+' · 约 '+p.interval+' 天一次':!p.customer.code?'客户编号待核':'暂无可靠预测'}</b>
   {!!p.recent?.length&&<small>最近采购 · {p.recent.join(' / ')}</small>}
   {p.task&&!p.task.done&&<small>已安排 {p.task.due} · {p.task.note}</small>}</div>
   <div className="row">{hasModule(session,'my_quotes')&&<Button onClick={()=>go({page:'my_quotes',clientId:p.customer.id,productId:p.id})}>生成报价</Button>}
   {p.signature&&session.desk_writes?.includes('/api/sales-desk')&&<Button kind="soft" onClick={()=>select(p)}>{p.task&&!p.task.done?'更新跟进':'安排回访'}</Button>}</div></article>)}
  {!loading&&data.total>data.size&&<div className="row">
   <Button disabled={data.page===1} onClick={()=>change({page:data.page-1})}>上一页</Button>
   <span>第 {data.page} / {Math.ceil(data.total/data.size)} 页 · {data.total} 款</span>
   <Button disabled={data.page*data.size>=data.total} onClick={()=>change({page:data.page+1})}>下一页</Button>
  </div>}
  {edit&&<Edit item={{...edit,task:edit.task&&!edit.task.done?edit.task:{revision:edit.task?.revision||0,done:true,note:'回访复购需求 · '+edit.goods_name.slice(0,120),due:edit.due>today?edit.due:today}}} today={today} close={()=>select(null)} saved={m=>{select(null);say(m);retry()}}/>}
 </>
}
export default function SalesClients(props){
 return <ClientDesk key={JSON.stringify([props.page,props.initial,props.productId])} {...props}/>
}

function ClientDesk({page,initial,session,go,back,openDesk,productId,memory}){
 const reminders=page==='repurchase'
 const [choice,choose]=useState(initial??memory.clientByPage?.[page]??'')
 const [historic,archive]=useState(!!session.historyAccess&&(memory.historic??true))
 const [criteria,setCriteria]=useState(initial?{phase:'全部',page:1,q:''}:memory.rebuyCriteria||{phase:'待回访',page:1,q:''})
 const [search,type]=useState(criteria.q)
 function change(patch){setCriteria(memory.rebuyCriteria={...criteria,page:1,...patch})}
 function select(id){
  choose(id)
  memory.clientByPage={...memory.clientByPage,[page]:id}
  if(reminders)change({page:1})
 }
 useEffect(()=>{
  if(!reminders||search.trim()===criteria.q)return
  const id=setTimeout(()=>change({q:search.trim()}),260)
  return ()=>clearTimeout(id)
 },[search,criteria,reminders])
 const {data,error,stale,retry}=useRead(clientRequest(page,historic,choice,reminders?criteria:{}),{auto:false})
 const options=useMemo(()=>[
  ...(reminders?[{value:'*',label:'全部客户'}]:[]),
  ...(data?.directory||[]).map(([value,label])=>({value,label}))
 ],[data,reminders])
 if(error||stale)return <p role="alert">客户数据暂不可用 <Button onClick={retry}>重试</Button> <Button onClick={back}>返回</Button></p>
 const c=data?.customers?.[0]
 const subtitle=data?(data.order_pool?'共享订单池 · ':'本人负责 · ')+'吉客云订单快照 '+data.observed.slice(0,16).replace('T',' '):'正在核对吉客云客户编号和订单…'
 return <Drawer title={names[page]} subtitle={subtitle} onClose={back}>
  <div className="sc-space">
   {session.historyAccess&&<Button kind="soft" onClick={()=>{archive(memory.historic=!historic);select('')}}>{historic?'查看近期订单':'查看历史订单'}</Button>}
   {data?.period&&<details className="sc-period"><summary>吉客云 API · 已采 {data.period.days} / {data.period.expected} 天 · 连续记录 {data.period.since} 至 {data.period.end}{page==='my_quotes'&&!data.period.quotes?' · 报价使用系统内快照，发送前请核对':''}</summary>
    <small>目标 {data.period.start} 至 {data.period.end}。{!data.period.archive&&'归档覆盖待核。'}复购仅统计连续区间内发货在途和已完成的非赠品。{data.period.quotes?'报价更新于 '+data.period.quotes:'报价来自上次吉客云导出，未实时核验。'}</small></details>}
   <div className="between">{data?<SmartSelect label="客户及渠道" value={c?.id||choice||'*'} onChange={select}
    options={options}/>:<p role="status">正在核对客户及渠道…</p>}
    <small>已排除取消和赠品{data?.missing?' · '+data.missing+' 行待确认客户':''}</small></div>
   {data?.unavailable?<p role="status">该客户不在当前范围内，请重新选择。<Button onClick={()=>select('')}>重置客户</Button></p>:
    data&&!data.directory.length?<p>暂无可关联的客户订单</p>:reminders?
    <Reminders key={choice} {...{data,session,retry,go,criteria,change,search,type}} today={data?.today||session.today}/>:
    !c?null:page==='my_clients'?<Profile historic={historic} key={c.id} {...{c,session,go,openDesk}} cash={data.cash}/>:
    <Quote historic={historic} productId={initial===c.id?productId:null} key={c.id} c={c} enabled={hasModule(session,'orders_excel')}/>}
  </div></Drawer>
}
