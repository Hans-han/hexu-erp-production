import React,{useEffect,useRef,useState} from 'react'
import {api,useRead} from './liveApi.js'
import {Button,Drawer} from './ui.jsx'
import {Edit} from './SalesFollow.jsx'
import {hasModule} from './moduleAccess.js'
import {cell,downloadCSV} from './adMonitorRows.js'
import './salesClients.css'

const names={my_clients:'客户档案',my_quotes:'销售报价单',repurchase:'复购提醒'}
const money=n=>n==null?'—':'¥'+(n/100).toFixed(2)
const label=c=>[c.name,c.channel,c.code||'编号待核'].filter(Boolean).join(' · ')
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
     const fresh=await api('/api/sales-desk?view=my_quotes'+(historic?'&history=1':''),{signal:request.signal})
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
function Reminders({list,today,session,retry,go,memory}){
 const [filter,apply]=useState(memory.rebuyFilter||'待回访')
 const [max,more]=useState(memory.rebuyMax||20)
 const [q,search]=useState(memory.rebuyQuery||'')
 const [edit,select]=useState(null),[msg,say]=useState('')
 const items=list.flatMap(c=>c.products.map(p=>({...p,customer:c}))).sort((a,b)=>(a.due||'9999').localeCompare(b.due||'9999'))
 const phase=p=>p.task&&!p.task.done?'已安排':p.task?.done&&p.task.note?.startsWith('回访复购需求')?'已跟进':!p.due?'记录不足':p.due<=today?'待回访':'即将复购'
 const visible=items.filter(p=>(filter==='全部'||phase(p)===filter)&&[p.customer.name,p.sku,p.goods_name,p.spec].some(x=>x?.toLowerCase().includes(q.trim().toLowerCase())))
 return <>
  <div className="sc-tabs">{['待回访','即将复购','已安排','已跟进','记录不足','全部'].map(k=><button key={k} aria-pressed={filter===k} onClick={()=>{apply(memory.rebuyFilter=k);more(memory.rebuyMax=20)}}>{k} <b>{k==='全部'?items.length:items.filter(p=>phase(p)===k).length}</b></button>)}</div>
  <input type="search" placeholder="搜索客户、商品、货号或规格" value={q} onChange={e=>{search(memory.rebuyQuery=e.target.value);more(memory.rebuyMax=20)}}/>
  <small>同一客户、渠道、商品按采购日去重，至少 3 天记录。预计日期为最近采购日加上采购间隔中位数，仅供回访参考。</small>
  {!visible.length&&<p>当前没有匹配记录，可切换到其他状态查看。</p>}
  {msg&&<div role="status">{msg}</div>}
  {visible.slice(0,max).map(p=><article key={JSON.stringify([p.customer.id,p.id])}><div>
   <strong>{p.customer.name} · {p.goods_name}</strong><small>{p.sku} · {p.spec} · {p.customer.channel} · {p.visits} 个采购日</small>
   <b>{p.due?'预计 '+p.due+' · 约 '+p.interval+' 天一次':!p.customer.code?'客户编号待核':'暂无可靠预测'}</b>
   {!!p.recent?.length&&<small>最近采购 · {p.recent.join(' / ')}</small>}
   {p.task&&!p.task.done&&<small>已安排 {p.task.due} · {p.task.note}</small>}</div>
   <div className="row">{hasModule(session,'my_quotes')&&<Button onClick={()=>go({page:'my_quotes',clientId:p.customer.id,productId:p.id})}>生成报价</Button>}
   {p.signature&&session.desk_writes?.includes('/api/sales-desk')&&<Button kind="soft" onClick={()=>select(p)}>{p.task&&!p.task.done?'更新跟进':'安排回访'}</Button>}</div></article>)}
  {max<visible.length&&<Button onClick={()=>more(memory.rebuyMax=max+20)}>再看 20 款 · 剩余 {visible.length-max}</Button>}
  {edit&&<Edit item={{...edit,task:edit.task&&!edit.task.done?edit.task:{revision:edit.task?.revision||0,done:true,note:'回访复购需求 · '+edit.goods_name.slice(0,120),due:edit.due>today?edit.due:today}}} today={today} close={()=>select(null)} saved={m=>{select(null);say(m);retry()}}/>}
 </>
}
export default function SalesClients({page,initial,session,go,back,openDesk,productId,memory}){
 const [choice,choose]=useState(memory.rebuyClient??initial??(page==='repurchase'?'*':''))
 const [historic,archive]=useState(!!session.historyAccess&&(memory.historic??true))
 const {data,error,stale,retry}=useRead('/api/sales-desk?view='+page+(historic?'&history=1':''),{auto:false})
 if(error||stale)return <p role="alert">客户数据暂不可用 <Button onClick={retry}>重试</Button></p>
 if(!data)return <p role="status">正在核对吉客云客户编号和订单…</p>
 const list=data.customers
 const c=list.find(x=>x.id===choice)||(choice==='*'&&page==='repurchase'?null:page==='my_quotes'?list.find(x=>x.products.some(p=>p.offer))||list[0]:list[0])
 return <Drawer title={names[page]} subtitle={(session.historyAccess?'共享池 · ':'本人负责 · ')+'吉客云订单快照 '+data.observed.slice(0,16).replace('T',' ')} onClose={back}>
  <div className="sc-space">
   {session.historyAccess&&<Button kind="soft" onClick={()=>{archive(memory.historic=!historic);choose(page==='repurchase'?'*':'')}}>{historic?'查看近期订单':'查看历史订单'}</Button>}
   {data.period&&<details className="sc-period"><summary>吉客云 API · 已采 {data.period.days} / {data.period.expected} 天 · 连续记录 {data.period.since} 至 {data.period.end}{page==='my_quotes'&&!data.period.quotes?' · 报价使用系统内快照，发送前请核对':''}</summary>
    <small>目标 {data.period.start} 至 {data.period.end}。{!data.period.archive&&'归档覆盖待核。'}复购仅统计连续区间内发货在途和已完成的非赠品。{data.period.quotes?'报价更新于 '+data.period.quotes:'报价来自上次吉客云导出，未实时核验。'}</small></details>}
   <div className="between"><select aria-label="客户及渠道" value={c?.id||'*'} onChange={e=>{choose(memory.rebuyClient=e.target.value);memory.rebuyMax=20}}>
    {page==='repurchase'&&<option value="*">全部客户</option>}
    {list.map(x=><option key={x.id} value={x.id}>{label(x)}</option>)}</select>
    <small>已排除取消和赠品{data.missing?' · '+data.missing+' 行待确认客户':''}</small></div>
   {!list.length?<p>暂无可关联的客户订单</p>:page==='my_clients'?<Profile historic={historic} key={c.id} {...{c,session,go,openDesk}} cash={data.cash}/>:page==='my_quotes'?<Quote historic={historic} productId={initial===c.id?productId:null} key={c.id} c={c} enabled={hasModule(session,'orders_excel')}/>:<Reminders key={choice} list={c?[c]:list} {...{session,retry,go,memory}} today={data.today}/>}
  </div></Drawer>
}
