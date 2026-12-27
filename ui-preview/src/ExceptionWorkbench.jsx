import React,{useState} from 'react'
import {IconArrowRight,IconArrowLeft,IconSearch,IconChevronLeft,IconChevronRight} from '@tabler/icons-react'
import {Drawer,number,money,Button} from './ui.jsx'
import {useRead} from './liveApi.js'
import {Book} from './CustomerPriceBook.jsx'
import ReceiptReview from './ReceiptReview.jsx'
import './structure.css'
import './exceptions.css'

const groups=[
 ['customer','客户归属','同一渠道、店铺和交易方式集中核对。名称只作预填，客户编号与结算主体需要独立依据。'],
 ['quote','客户报价','同客户、店铺、商品与规格一起检查。原单成交价只作参考，不能充当协议。'],
 ['purchase','入库差异','优先核对条码、单位和采购入库行。未核定成本的入库金额不会带入供货价。'],
 ['refund','售后待核','核对未关闭的售后记录及实际退款凭证。此处不扣减应收。'],
 ['zero','零价商品','检查非赠品零价行的促销或调价依据。'],
 ['paired','金额复核','销售导出的供应商结算金额与待核入库剩余金额相符，仍需核定成本与原件。']
]
const show=n=>Number.isSafeInteger(n)?number(n):'—'
const ratio=(n,t)=>Number.isSafeInteger(n)&&t>0?(100*n/t).toFixed(2)+'%':'—'
const salesLine=(row,initial)=>({page:'desk',work:{name:'sales-desk',initial,order:{
 line_id:row.line_id,order_no:row.order_no,web_order_no:row.web_order_no,sku:row.sku,qty:row.qty,spec:row.spec
}}})
const init={kind:'customer',q:'',offset:0,group:'',origin:0}
const labelFor=(r,kind)=>kind==='customer'?r.account||'缺少店铺标识':kind==='quote'?r.goods_name||r.sku||'商品待核':r.order_no||'订单待核'

function PairSummary({data:s}){
 const a=s.observed
 return <section className="ex-pair-summary" aria-label="整批核对结果">
  <div><strong>整批 {show(s.lines)} 行 · {show(s.qty)} 件</strong>
   <span>商品销售金额 {money(s.sales)}　入库待结 {money(s.purchase)}</span></div>
  <div className="ex-checks">
   <div><small>ERP 未核价</small><b>{show(s.unpriced)} 行</b></div>
   <div><small>客户有效报价匹配</small><b>{show(s.customer_quotes)} 行</b></div>
   <div><small>供方参考金额相符</small><b>{show(s.matches)} 行</b></div>
   <div><small>规格或单位待核</small><b>{show(s.warnings)} 行</b></div>
  </div>
  <small>缺客户编号 {show(s.missing_codes)} 行。同供方报价与入库金额相符 {show(s.sheets)} 行。参考价不能直接登记为成本。</small>
  {a&&<details><summary>吉客云查询范围 · {a.settlement_to.slice(0,16)}</summary>
   <p>供方价目　{a.reference_at} 按 {a.barcodes} 个条码核对，单位和参考单价一致。</p>
   <p>销售结算　{a.settlement_from.slice(0,10)} 至 {a.settlement_to.slice(0,16)}，当前库与历史库均返回空列表。不能据此判断收款状态。</p>
   <p>进项发票　{a.invoice_from.slice(0,10)} 至 {a.invoice_to.slice(0,16)}，分段查询的票头和明细首页均为空，需查原件。</p>
  </details>}
 </section>
}

function PairDetail({row:r,observed,onClient,onPrice}){
 const d=r.diagnosis
 return <details className="ex-pair">
  <summary>四项核对　{d.price_state} · 入库待结 {money(d.paired_cents)}{d.product_warning?' · 规格待核':''}</summary>
  <div className="ex-pair-lines">
   <div><strong>客户报价</strong><div>{d.customer_reason}
    <small>商品销售金额 {money(d.sale_cents)}　{r.sku} · {r.spec||'规格待核'} · {show(d.qty)} {r.unit}</small></div>
    {r.client_code&&r.sku?<Button kind="link" onClick={onPrice}>查价格档案</Button>:r.shop?<Button kind="link" onClick={onClient}>核对归属</Button>:null}
   </div>
   <div><strong>供货价</strong><div>{d.supplier_reason}
    {d.supplier_reference_cents!=null&&<small>参考 {money(d.supplier_reference_cents)} × {show(d.qty)}　{d.supplier_match===true?'与入库待结金额相符':''}</small>}
    {d.product_warning&&<small className="ex-conflict">{d.product_warning}</small>}</div></div>
   <div><strong>结算单</strong><div>{observed&&d.settlement_reason.startsWith('销售结算快照为空')?'本次销售结算查询未返回记录':d.settlement_reason}
    <small>入库单 {d.receipt_no||'待查'} · {d.receipt_reason}</small></div></div>
   <div><strong>进项发票</strong><div>{d.invoice_reason}<small>{d.refund_reason}</small></div></div>
  </div>
 </details>
}

function Stock({go}){
 const {data,error}=useRead('/api/local-operations?'+new URLSearchParams({feature:'补货建议',limit:10}),{auto:true})
 const s=data?.summary,w=s?.web_stock
 return <div className="ex-stock">
  <div><strong>分仓库存</strong>
  <span>{error?'读取失败':!data?'正在读取库存…':w?.rows?
   '网页核对 '+show(w.warehouses)+' 仓 '+show(w.rows)+' 项，'+show(w.changed)+' 项数量变化':
   '全仓快照 '+(data.observed_at||'待同步')}</span>
   {s&&<span>{s.blocked?'补货暂停 · '+s.blocked:'建议补货 '+show(s.suggested)+' 项'}</span>}</div>
  <Button kind="link" onClick={()=>go({page:'suite',view:'restock'})}>查库存与在途 <IconArrowRight size={15}/></Button>
 </div>
}

export default function ExceptionWorkbench({go,memory,back}){
 const [view,update]=useState(()=>memory.exQueue||init)
 const [draft,type]=useState(view.q)
 const [itemPrice,book]=useState(null)
 const [receipt,showReceipt]=useState(null)
 const paused=!!(itemPrice||receipt)
 const {kind,group,q,offset}=view
 const req=useRead('/api/local-exceptions?'+new URLSearchParams({kind,q,offset,group}),{auto:true,paused})
 const report=useRead('/api/local-finance-evidence',{auto:true,paused})
 const f=report.data?.state==='ready'?report.data:null
 const d=req.data
 const aligned=!!f&&d&&d.start===f.start&&d.end===f.end&&d.coverage_end===f.coverage_end&&d.lines===f.lines&&d.kind===kind
 const stats=aligned?d.stats:null, checks=f?.delivery_checks
 const valid=aligned&&d.state==='ready'&&d.offset===offset&&d.group===group&&Array.isArray(d.rows)&&d.total>=offset&&
    d.rows.length===Math.min(10,d.total-offset)&&!req.stale&&!report.stale
 const item=groups.find(g=>g[0]===kind)
 function set(next){
  const v={...view,...next}
  update(v);type(v.q);memory.exQueue=v
 }
 function receipts(code){
  const query={kind:kind==='paired'?'corroborated':'all',offset:0,q:code}
  showReceipt({receiptFilter:{through:f.coverage_end,query}})
 }
 const sources=()=>go({page:'structure'})
 const shop=r=>go({page:'distribution',initialShop:r.shop})
 const cards=[
  ['完单范围',f?.orders,show(f?.lines)+' 行非赠品'],
  ['双单号与金额一致',checks?.export_orders,ratio(checks?.export_orders,f?.orders)+' 与导出一致'],
  ['整单关联入库',checks?.receipt_orders,ratio(checks?.receipt_orders,f?.orders)+' · 成本另核'],
  ['可直接送审',f?.sendable_orders,'已提交可复核 '+show(f?.finance_ready_orders)+' 单']
 ]
 const unavailable=!!(req.error||report.error||report.data&&!f||d&&d.state==='unavailable')
 return <Drawer title="异常工作台" subtitle={f?f.start+' 至 '+f.end+' · 按下单日核对':'正在读取吉客云历史订单'} onClose={back}
   footer={<><Button kind="soft" onClick={sources}>查看数据来源</Button><Button onClick={()=>go({page:'distribution'})}>分销历史试算 <IconArrowRight size={15}/></Button></>} className="ex-work">
  <div className="ex-body">
   {f&&(f.stale||report.stale)&&<div className="ex-warn" role="status">历史快照截至 {f.coverage_end}，仅供核对。更新订单和凭证后再送审。</div>}
   <div className="ex-metrics">{cards.map(([title,n,caption])=><div key={title}><span>{title}</span><strong>{show(n)} <small>单</small></strong><span>{caption}</span></div>)}</div>
   <details className="ex-proof">
    <summary>送审条件　有效报价 {show(checks?.quote_orders)} 单 · 已核采购 {show(checks?.purchase_orders)} 单 · 进项齐全 {show(checks?.incoming_orders)} 单</summary>
    <p>已关联结算单 {show(checks?.settlement_orders)} 单。上方各项均按整单分别统计。送审还需核实订单时效、业务归属、开票需求与售后状态。</p>
    <p>客户名称已带入 {show(stats?.names)} 行，结算主体原始字段有值 {show(stats?.entities)} 行。客户名称与店铺同名时仍需核对主体。</p>
   </details>
   {f&&<Stock go={go}/>}
   <section className="ex-list" aria-label="待核明细">
    <div className="ex-header"><h2>按问题处理</h2><small>各项可能涉及同一订单，数量不相加</small></div>
    <div className="ex-tabs">{groups.map(([id,text])=><button type="button" key={id} aria-pressed={kind===id} onClick={()=>set({...init,kind:id})}>
     {text} <b>{show(stats?.[id]?.orders)}</b></button>)}</div>
    <div className="ex-filters">
     <div>{group?<Button kind="link" onClick={()=>set({group:'',offset:view.origin})}><IconArrowLeft size={15}/> 返回分组</Button>:
      <strong>{show(stats?.[kind]?.groups)} 组 · {show(stats?.[kind]?.orders)} 单 · {show(stats?.[kind]?.lines)} 行</strong>}
      {kind==='customer'&&<span> 可预填名称 {show(stats?.missing_named)} 行</span>}</div>
     <form onSubmit={e=>{e.preventDefault();set({q:draft.trim(),offset:0,origin:0,group:''})}}>
      <label><IconSearch size={16}/><input aria-label="查询异常订单" placeholder={kind==='paired'?'双单号、入库号、SKU':'店铺、双单号、SKU'} type="search" maxLength={90} value={draft} onChange={e=>type(e.target.value)}/></label>
      <Button type="submit" kind="soft">查询</Button>
      {q&&<Button type="button" kind="link" onClick={()=>set({...init,kind})}>清除</Button>}
     </form></div>
     {valid&&kind==='paired'&&d.reconcile?<PairSummary data={d.reconcile}/>:<p className="ex-tip">{item[2]}</p>}
    {unavailable||d&&f&&!valid&&d.state!=='missing'&&d.kind===kind&&d.group===group&&d.offset===offset?<div role="alert">数据范围变化或读取失败。<Button kind="link" onClick={()=>{set(init);req.retry();report.retry()}}>重新核对</Button></div>:
     d?.state==='missing'?<p>暂未取得这项核对的完整来源。</p>:!valid?<p role="status">正在核对订单…</p>:
     !d.total?<p role="status">{q?'没有符合条件的记录。':'当前没有这类差异。'}</p>:<>
      {d.rows.map(r=><article key={group?r.line_id:r.group}>
       <div><strong>{group?r.goods_name:labelFor(r,kind)}</strong>
        <small>{group?[r.sku,r.spec,r.unit,'数量 '+show(r.qty)].filter(Boolean).join(' · '):
         [r.channel,r.order_type,kind==='quote'?r.sku:r.customer_name!==r.account?r.customer_name:'',r.client_code&&'客户 '+r.client_code].filter(Boolean).join(' · ')}</small>
        {group&&<small>吉客云 {r.order_no}　网店 {r.web_order_no||'待核'}</small>}
       </div>
       <div>{group?r.reason||[r.account,r.client_code&&'客户 '+r.client_code,r.entity].filter(Boolean).join(' · ')||'待确认归属':
         r.diagnosis?<><b>{r.goods_name}</b><small>网店 {r.web_order_no}</small></>:<><b>{show(r.orders)} 单</b><small>{show(r.lines)} 行 · {show(r.skus)} 个 SKU</small></>}</div>
       <div className="ex-actions">
        {!group&&<Button kind="link" onClick={()=>set({group:r.group,origin:offset,offset:0})}>展开订单</Button>}
        {kind==='customer'&&r.shop&&<Button kind="soft" onClick={()=>shop(r)}>核对归属</Button>}
        {kind==='quote'&&r.sku&&r.client_code&&<Button kind="soft" onClick={()=>book(r)}>查价格档案</Button>}
        {['purchase','paired'].includes(kind)&&r.order_no&&<Button kind="soft" onClick={()=>receipts(r.order_no)}>查入库</Button>}
        {group&&<Button kind="link" onClick={()=>go(salesLine(r,kind==='refund'?'after':'price'))}>{kind==='refund'?'查看售后':'核价详情'}</Button>}
       </div>
       {kind==='paired'&&r.diagnosis&&<PairDetail row={r} observed={d.reconcile?.observed} onClient={()=>shop(r)} onPrice={()=>book(r)}/>}
      </article>)}
      <div className="ex-footer"><span>{q?'筛选后 ':''}共 {show(d.total)} {group?'行':'组'}</span>
       <Button kind="link" disabled={offset===0} onClick={()=>set({offset:offset-10})}><IconChevronLeft size={17}/>上一页</Button>
       <span>{offset/10+1} / {Math.ceil(d.total/10)}</span>
       <Button kind="link" disabled={offset+10>=d.total} onClick={()=>set({offset:offset+10})}>下一页<IconChevronRight size={17}/></Button>
      </div>
     </>}
   </section>
   {itemPrice&&f&&<Book from={f.start} to={f.end} initialQuery={itemPrice.sku} source={itemPrice} close={()=>book(null)}/>}
   {receipt&&f&&<Drawer title="订单入库凭据" subtitle={f.start+' 至 '+f.end} onClose={()=>showReceipt(null)}>
     <div className="hx-map"><ReceiptReview period={f} memory={receipt} go={r=>{showReceipt(null);go(r)}}
       stale={!!(f.stale||report.stale)} tasks={false}/></div>
   </Drawer>}
  </div>
 </Drawer>
}
