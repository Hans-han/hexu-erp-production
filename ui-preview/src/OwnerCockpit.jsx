import React,{useState} from 'react'
import {IconArrowUpRight} from '@tabler/icons-react'
import {Button,Tabs,money,number} from './ui.jsx'
import {useRead} from './liveApi.js'
import {dates} from './liveReporting.js'
import './ownerCockpit.css'

const currency=n=>Number.isSafeInteger(n)?money(n):'待核实'
const label=state=>({ready:'已接入',stale:'历史快照',error:'读取异常',invalid:'待复核',out_of_range:'超出范围'})[state]||'暂无来源'
const panels=[['risk','异常归因'],['trend','每日趋势'],['people','销售归属'],['pending','开票与资金']]
const invoiceSteps=[['pending','待审核'],['ready','待开票'],['handoff','待回录'],['blocked','异常申请']]

function Item({title,value,note,action,click}){
 return <div className="oc-row">
  <div><strong>{title}</strong><small>{note}</small></div>
  <b>{value}</b>{click&&<Button kind="link" onClick={click}>{action}<IconArrowUpRight size={14}/></Button>}
 </div>
}

const gateLabels={unpriced:'未核价',source:'原单或申请变更',closed:'跨期或调整中',variance:'价差未确认',after_sales:'售后待核',
 net_amount:'净额或数量异常',missing_name:'缺商品名',need:'待确认票种',title_missing:'待补抬头',title_choose:'待选抬头',returned:'已退回'}

function DeliveryCheck({result:r,stale}){
 if(!r)return <small className="oc-caution">未取得同一账套的送审结果，请核实采集范围。</small>
 const holds=Object.entries(gateLabels).filter(([k])=>r.counts[k]>0)
 return <div className="oc-gate">
  <div><span>{stale?'上次预检':'可直接提交财务'}</span><strong>{number(r.sendable)} <small>/ {number(r.total)} 行</small></strong></div>
  <div>
   <b>{holds.length?holds.map(([k,label])=>label+' '+number(r.counts[k])+' 行').join(' · '):'本期无新增待补项'}</b>
   <small>无需开票 {number(r.exempt)} 行 · 已进流程 {number(r.in_progress)} 行 · 待审且可复用进项 {number(r.finance_ready)} 行</small>
   <small>仅预检，未提交。销售确认票种和抬头后送审，财务再核进项。结算单另做应收核对。</small>
  </div>
 </div>
}

function RefundScreen({report:w,openDesk,memory,end}){
 const panel=React.useRef(null)
 React.useLayoutEffect(()=>{
   if(!memory?.refundFocus||!panel.current||!w?.samples)return
   const position=w.samples.findIndex(row=>row.line_id===memory.refundFocus)
   const frame=requestAnimationFrame(()=>{
     const el=panel.current?.querySelectorAll('button')[position]||panel.current?.querySelector('summary')
     el?.focus({preventScroll:true})
     el?.scrollIntoView({block:'center',behavior:'instant'})
     delete memory.refundFocus
   })
   return ()=>cancelAnimationFrame(frame)
 },[w,memory])
 if(!w)return null
 if(w.unavailable)return <small className="oc-caution">{w.order_through?'网页初筛仅覆盖截至 '+w.order_through+' 的原单，当前日期待补证。':'售后筛查与订单快照不一致，请重新核对导出表。'}</small>
 return <details ref={panel} className="oc-refunds" open={memory?.refundsOpen||undefined}
   onToggle={e=>{if(memory)memory.refundsOpen=e.currentTarget.open}}>
   <summary>售后初筛{w.order_through&&w.order_through<end&&"（原单截至 "+w.order_through+"，此后待补证）"} · {number(w.orders)} 单涉及 {number(w.lines)} 行 · 退款成功 {number(w.success)} 笔，待核 {currency(w.amount)}</summary>
   <small>本地导入时间 {w.loaded_at}{w.order_through&&' · 原单截至 '+w.order_through} · {number(w.details)} 行按渠道和售后单号合并为 {number(w.cases)} 笔</small>
   <small>按渠道和网店主单号命中。成功退款涉及 {number(w.success_orders)} 单，其中 {number(w.unique_paid)} 笔的规格、数量和明细金额唯一相符，合计 {currency(w.unique_amount)}。另有 {number(w.closed)} 笔已关闭、{number(w.other)} 笔其他状态。</small>
   <small>缺少整单核验凭据，未冲减任何金额。每行只列优先核对的状态，最多展示 50 行。</small>
   {w.samples.map(row=><button className="oc-case" type="button" key={row.line_id}
    onClick={()=>{
      if(memory){memory.refundFocus=row.line_id;memory.refundsOpen=true}
      openDesk('sales-desk',{initial:'after',order:{...row,screenAt:w.loaded_at}})
    }}><span>{row.reason}</span><span>{row.order_no} · {row.goods_name}</span><IconArrowUpRight size={16}/></button>)}
 </details>
}

function InvoiceReview({start,end,openDesk,go,finance,memory}){
 const query=new URLSearchParams({view:'invoice_review',from:start,to:end})
 const req=useRead('/api/local-stats?'+query,{auto:true})
 const d=req.data
 if(req.error)return <p role="alert">原单校对暂不可用。<Button kind="link" onClick={req.retry}>重试</Button></p>
 if(!d||d.start!==start||d.end!==end)return <small role="status">正在比对双单号、商品与价格…</small>
 const rate=d.eligible&&d.evidence==='ready'?(100*d.matched/d.eligible).toFixed(2)+'%':'—'
 const quotes=['web','api'].includes(d.quote_evidence)
 const n=k=>Number.isInteger(d[k])?number(d[k]):'—'
 return <section className="oc-verify" aria-label="开票前校对">
   <div className="between"><strong>开票前校对</strong><small>{start} 至 {end} · 完单 {n('orders')} 单 · 已排除 {n('gifts')} 行赠品</small></div>
   <DeliveryCheck result={d.delivery} stale={req.stale}/>
   <div className="oc-kpis">
     <div><span>原单金额一致</span><strong>{rate}</strong><small>{n('matched')} / {n('eligible')} 行</small></div>
     <div><span>档案与品牌匹配</span><strong>{d.catalog_available?n('catalog_matched'):'—'}</strong><small>按 SKU 核对</small></div>
     <div><span>客户报价一致</span><strong>{quotes?n('agreed'):'—'}</strong><small>{quotes?n('quotes')+' 张生效报价单'+(d.web_screen?.pending_quotes?' · 已排除待审 '+number(d.web_screen.pending_quotes)+' 张':''):'缺少可用报价'}</small></div>
     <div><span>已登记核价</span><strong>{n('checked')}</strong><small>其中已录进项 {n('receipts')} 行</small></div>
   </div>
   <small>{req.stale?'上次结果 · ':''}原单校对只检查双单号、商品、数量、单价与行金额。仍需确认供货价和客户约定价。</small>
   {d.delivery&&<small className="oc-caution">平台整单核验通过 {number(d.delivery.after_sales.verified)} 行 · 待核 {number(d.delivery.after_sales.missing+d.delivery.after_sales.conflict+d.delivery.after_sales.expired)} 行。网页初筛不能证明无退款。</small>}
   <RefundScreen report={d.web_screen} {...{openDesk,memory,end}}/>
   {finance&&<Item title="结算与应收" value={number(finance.counts.matched||0)+' 单对齐'} note={finance.reasons.length?finance.reasons.map(([k,count])=>k+' '+number(count)+' 单').join(' · ')+'。缺凭证不能认定未付款。':'按销售单号对账'} action="看对账" click={()=>go({page:'suite',view:'match'})}/>}
   <Item title="原单差异" value={n('zero')+' 行零价'} note={'冲突 '+n('conflicts')+' 行 · 证据不足 '+n('missing')+' 行'} action="订单校对" click={()=>go({page:'crosscheck'})}/>
   <Item title="客户价格" value={quotes?n('quoted')+' 行有报价':'待补资料'} note={quotes?'客户编码缺失 '+n('missing_customer')+' 行 · 客户无报价 '+n('no_customer_quote')+' 行 · 价差 '+n('quote_conflicts')+' 行':'请核实客户报价来源。'} action="核价与进项" click={()=>go({page:'trade',view:'pricing'})}/>
   {!!d.exceptions?.length&&<details><summary>查看待核明细 · 优先列出金额差异，最多 50 行</summary>
    {d.exceptions.map(row=><button className="oc-case" key={row.line_id} type="button"
     onClick={()=>openDesk('sales-desk',{initial:'price',order:row})}><span>{row.reason}</span><span>{row.order_no} · {row.goods_name}</span><IconArrowUpRight size={16}/></button>)}
   </details>}
 </section>
}

function Summary({data:d,panel,invoices,lateCount,go,openDesk,adsAllowed,memory}){
 const {finance:f,ads:a}=d
 const finance=()=>go({page:'suite',view:'match'})
 const owner=()=>go({page:'suite',view:'analysis'})
 const ads=adsAllowed?()=>go({page:'ads',view:'brands'}):null
 const outstanding=(f.counts.difference||0)+(f.counts.missing||0)+(f.counts.review||0)
 const issue=f.reasons.map(([k,n])=>k+' '+number(n)+' 单').join(' · ')
 const stock=d.stock
 const dayText=d.start+' 至 '+d.end
 return <>
 <div className="oc-kpis">
   <div><span>完单销售额</span><strong>{currency(d.sale)}</strong><small>{number(d.orders)} 单 · {number(d.lines)} 行{d.missing?' · 金额缺 '+number(d.missing)+' 行':''}</small></div>
   <div><span>核价后销售净额</span><strong>{currency(d.approved_net)}</strong><small>已核 {number(d.priced)} 行 · 非赠品待核 {number(d.unpriced)} 行</small></div>
   <div><span>可核毛利小计</span><strong>{currency(d.profit)}</strong><small>含可比出库成本 {number(d.profit_lines)} / {number(d.lines)} 行</small></div>
   <div><span>千川已报消耗</span><strong>{currency(a.spend)}</strong><small>日报 {a.days} / {d.expected} 天 · 缺金额 {a.unknown} 户次</small></div>
 </div>
 <small>{dayText} · 按下单日统计已完成订单，已核价优先用核定售价。订单采集 {d.days??'—'} / {d.expected} 天。缺失不补零。</small>
 {panel==='risk'&&<div>
   <Item title="销售与应收未对齐" value={number(outstanding)+' 单'} note={(issue||'快照内暂无差异')+' · 财务单'+label(f.state)+'，结算单'+label(f.settlements)+(f.recovered?' · 已核对历史订单头 '+number(f.recovered)+' 单':'')+'。缺凭证不代表未回款。'} action="查订单对账" click={finance}/>
   {f.examples.map(r=><small key={r.order}>{r.order} · {r.reason} · 差额 {currency(r.delta)}</small>)}
   <Item title="广告账户未归到品牌" value={currency(a.unmapped)} note={'仅统计已报消耗。归属冲突或不在有效期 '+a.conflict+' 户次 · 账户日报'+label(a.state)} action="查归属" click={ads}/>
   <Item title="有消耗，未找到同日同品牌完单" value={a.matched||a.no_sale?a.no_sale+' 个品牌':'缺可比数据'}
    note={['仅比对核实的品牌日耗与同名完单，不能据此判断投放亏损。',a.examples.map(([k,v])=>k+' '+currency(v)).join('、'),d.missing_brand?'完单缺品牌 '+number(d.missing_brand)+' 行':'',a.skipped?'缺日期覆盖或品牌 '+a.skipped+' 项':''].filter(Boolean).join(' · ')} action="查品牌日耗" click={ads}/>
   <Item title="待核销售负责人" value={number(d.unassigned)+' 行'} note={'按原单及已核准的销售归属统计。'+(d.unpriced?'另有 '+number(d.unpriced)+' 行非赠品待核价。':'')} action="查销售归属" click={owner}/>
   {d.negative>0&&<Item title="核价净额为负" value={d.negative+' 行'} note="核对退货和调整记录" action="查核价" click={()=>go({page:'trade',view:'pricing'})}/>}
 </div>}
 {panel==='people'&&<div>
   <Item title="未分配负责人" value={number(d.unassigned)+' 行'} note="下方为已归属销售的前五名，按已知完单销售额排序。" action="核对负责人" click={owner}/>
   {d.leaders.map(r=><Item key={r.name} title={r.name} value={currency(r.sale)} note={number(r.lines)+' 行 · 缺金额 '+number(r.missing)+' 行'}/>)}
   {!d.leaders.length&&<small>所选期间暂无已归属的完单明细。</small>}
 </div>}
 {panel==='pending'&&<div>
   <InvoiceReview start={d.start} end={d.end} finance={f} {...{go,openDesk,memory}}/>
   <small>以下按各业务池当前状态统计，不随上方天数切换。</small>
   <div className="oc-flow">{invoiceSteps.map(([stage,text])=><button key={stage} onClick={()=>openDesk('sales-desk',{initial:'pool',stage})}>
    {text}<strong>{number(invoices?.data?.counts?.[stage]?.count)} 行</strong>
    {stage==='pending'&&invoices?.data?.awaiting_receipt>0&&<small>其中待签收 {number(invoices.data.awaiting_receipt)} 行</small>}
   </button>)}</div>
   <Item title="批量开票" value="" note={'仅处理审核通过的申请，导出后需回录票号。'+(invoices?.error?'开票池读取失败。':'')} action="进入批量开票" click={()=>openDesk('sales-desk',{initial:'bulk'})}/>
   <Item title="已确认逾期" value={number(lateCount)+' 笔'} note="按应收账单到期日核对" action="查应收" click={()=>openDesk('collection-desk',{initial:'late'})}/>
   <Item title="上游应付单据" value={number(f.payables)+' 笔'} note={label(f.payable_state)+' · '+(f.payable_date||'日期待核')+' · 单据数不代表未付款余额'} action="看资金来源" click={()=>go({page:'suite',view:'fund-report'})}/>
   <Item title="分仓负库存" value={number(stock?.negative)+' 组'} note={stock?stock.as_of+' · 共 '+number(stock.total)+' 个货品分组，待核 '+number(stock.unknown)+' 组':'无可核库存快照'} action="查分仓" click={()=>go({page:'trade',view:'stock',status:'negative'})}/>
 </div>}
 {panel==='trend'&&<Trend rows={d.trend}/>}
 </>
}

function Trend({rows}){
 const peak=k=>Math.max(1,...rows.map(r=>Math.abs(r[k]||0)))
 const sales=peak('sale'),ads=peak('spend')
 return <div className="oc-trend"><small>两列各自按峰值缩放。两类业务分开统计，不能相减求利润。</small>
   <div className="oc-trend-row"><span>日期</span><span>完单销售额</span><span>已报消耗</span></div>
   {rows.slice().reverse().map(r=><div className="oc-trend-row" key={r.day}><span>{r.day.slice(5)}{!r.collected?' *':''}</span>
     <span style={{'--w':Math.abs(r.sale||0)*100/sales+'%'}}>{money(r.sale)}{r.missing?' 部分':''}</span>
     <span style={{'--w':Math.abs(r.spend||0)*100/ads+'%'}}>{money(r.spend)}</span>
   </div>)}<small>* 采集覆盖待核，— 表示无可核记录。</small>
 </div>
}

export default function OwnerCockpit({through,...props}){
 const {memory}=props
 const [span,setSpan]=useState(memory?.ownerSpan??30)
 const [panel,setPanel]=useState(memory?.ownerPanel??'risk')
 const change=n=>{if(memory)memory.ownerSpan=n;setSpan(n)}
 const show=key=>{if(memory)memory.ownerPanel=key;setPanel(key)}
 const path='/api/local-stats?'+new URLSearchParams({view:'cockpit',from:dates(through,span)[0],to:through})
 const req=useRead(path,{auto:true})
 return <section className="oc-panel panel" aria-label="老板经营驾驶舱">
   <header><h2>老板经营驾驶舱</h2>
   <div className="oc-range">{[7,14,30].map(n=><button key={n} aria-pressed={span===n} onClick={()=>change(n)}>近 {n} 天</button>)}</div></header>
   <Tabs label="驾驶舱视图" options={panels} value={panel} onChange={show}/>
   {req.loading&&<small role="status">正在核对完单、资金与投放…</small>}
   {req.error&&<p role="alert">经营数据暂不可读。<Button kind="link" onClick={req.retry}>重试</Button></p>}
   {req.stale&&<p role="alert">数据更新延迟，保留上次核对结果。</p>}
   {req.data?.finance&&<Summary data={req.data} panel={panel} {...props}/>}
 </section>
}
