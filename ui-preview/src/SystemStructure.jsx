import {receiptSamples} from './receiptSamples.js'
import React,{useState} from 'react'
import {IconArrowLeft,IconArrowUpRight,IconChevronRight,IconClock,IconSearch} from '@tabler/icons-react'
import {Button,Tabs,number,money} from './ui.jsx'
import {useRead} from './liveApi.js'
import {dates} from './liveReporting.js'
import {Book} from './CustomerPriceBook.jsx'
import {salesNames} from './salesModuleLabels.js'
import {catalogue,filterRows,salesDesk} from './structureModel.js'
import './structure.css'

const SalesGapReview=React.lazy(()=>import('./SalesGapReview.jsx'))
const ReceiptReview=React.lazy(()=>import('./ReceiptReview.jsx'))

const tabs=[['flow','业务流程'],['modules','功能目录'],['data','数据与后台'],['roles','岗位权限']]
const when=t=>t?.slice(0,16)||'待核实'
function ErrorBlock({req,label}){
 return <p role="alert">{label}读取失败，当前数量未知。<Button kind="link" onClick={req.retry}>重新读取</Button></p>
}
function Block({title,action,children}){
 return <section className="panel hx-map-block"><header><h2>{title}</h2>{action}</header>{children}</section>
}
function Note({title,children,action}){
 return <div className="hx-map-note"><div><strong>{title}</strong><p>{children}</p></div>{action}</div>
}
function Timeline({meta,detail}){
 const o=meta.data?.orders
 if(meta.error)return <ErrorBlock req={meta} label="本机快照"/>
 if(!o)return <p role="status">正在核对本机数据范围…</p>
 const warn=o.stale||o.coverage_missing_days>0
 return <div className={'hx-map-fresh'+(warn?' warn':'')}><IconClock size={17}/>
    <span><b>{o.stale?'订单快照已过期':o.coverage_missing_days?'订单存在缺采':'订单快照'}</b>
    {'　'}数据截至 {when(o.coverage_end)} · 文件生成于 {when(o.observed_at)}
    {o.coverage_missing_days>0&&' · 缺 '+number(o.coverage_missing_days)+' 天'}</span>
    {detail&&<button type="button" onClick={detail}>查看来源 <IconChevronRight size={14}/></button>}
 </div>
}
function Flow({meta,go,change}){
 const [book,setBook]=useState(false)
 const o=meta.data?.orders,trial=meta.data?.rehearsal
 const to=o?.coverage_end?.slice(0,10)
 const from=to&&[o.start.slice(0,10),dates(to,30)[0]].sort().at(-1)
 const check=useRead(to&&!trial&&from<=to?'/api/local-stats?'+new URLSearchParams({view:'invoice_review',from,to}):'',{auto:true})
 const inv=useRead('/api/sales-desk?view=invoice_summary',{auto:true})
 const r=check.data?.start===from&&check.data?.end===to?check.data:null
 const counts=inv.data?.counts
 const steps=[
   ['完单非赠品',r?.eligible,'销售单',{page:'trade',view:'orders'}],
   ['原单金额一致',r?.evidence==='ready'?r.matched:undefined,'订单校对',{page:'crosscheck'}],
   ['已登记核价',r?.checked,'核价与进项',{page:'trade',view:'pricing'}],
   ['可新送审',r?.delivery?.sendable,'去销售单申请',{page:'trade',view:'orders'}]]
 const link=(label,route)=><Button onClick={()=>go(route)}>{label}<IconArrowUpRight size={15}/></Button>
 return <>
   <Timeline meta={meta} detail={()=>change('data')}/>
   {trial?<Block title="隔离演练"><p>采用真实订单副本。价格、售后和票据为模拟资料，退出演练服务后清除。</p></Block>:
    <Block title="从销售单到财务" action={<span>{to&&from+' 至 '+to+' · 按商品行独立统计'}</span>}>
     {check.error?<ErrorBlock req={check} label="开票预检"/>:<>
      <div className="hx-map-steps">{steps.map(([name,n,action,route],i)=>
       <React.Fragment key={name}>
        {i>0&&<IconChevronRight aria-hidden="true" size={16} stroke={1.8} className="hx-map-link"/>}
        <button onClick={()=>go(route)}><span><i>{i+1}</i>{name}</span>
        <strong>{number(n)}</strong><span>{action} <IconArrowUpRight size={15}/></span></button></React.Fragment>)}</div>
      {r?<div className="hx-map-callout">
       <div><strong>{r.checked===0&&r.eligible?'先核实客户与价格':r.delivery?.sendable?'有符合送审条件的明细':'核对开票资料'}</strong>
       <p>完单缺客户编码 {number(r.missing_customer)} 行 · 客户报价一致 {number(['web','api'].includes(r.quote_evidence)?r.agreed:null)} 行 · 已录进项 {number(r.receipts)} 行</p>
       <p>送审只统计完单。<Button kind="link" onClick={()=>change('data')}>查看在途报价与送审缺口</Button></p></div>
       <Button kind="primary" onClick={()=>setBook(true)}>客户价格档案</Button></div>:
       <p role="status">{to?'正在核对原单与本机账本…':'等待核实订单覆盖范围'}</p>}
      {book&&to&&<Book key={from+to} {...{from,to}} close={()=>setBook(false)}/>}
     </>}
    </Block>}
   <Block title="财务开票池" action={<span>本机全账本 · 已提交申请</span>}>
    {inv.error?<ErrorBlock req={inv} label="开票池"/>:<div className="hx-map-counts">
     {[['pending','待审核'],['ready','待开票'],['handoff','待回录'],['blocked','异常申请']].map(([k,label])=>
       <button key={k} onClick={()=>go(salesDesk('pool',k))}>{label}<b>{number(counts?.[k]?.count)}</b></button>)}
    </div>}
    <Note title="吉客云订单审核和财务审核分开计算" action={link('查看物流',{page:'trade',view:'wms'})}>
     订单快照全期有 {number(o?.pending_orders)} 单待审核、{number(o?.reviewing_orders)} 单审核中。只有提交开票申请才会进入财务待审核。
    </Note>
    <details><summary>开票、售后和回款如何衔接</summary>
     <Note title="开票申请" action={link('开票池',salesDesk('pool'))}>销售选择免票、普票或专票。免票留存记录，需要开票的明细补齐抬头、品名及凭证后送审。财务可退回补充。</Note>
     <Note title="批量开票" action={link('批量开票',salesDesk('bulk'))}>审核通过后从独立入口选择明细、校验并导出文件。外部开具后回录票号与金额。</Note>
     <Note title="售后工单" action={link('销售单',{page:'trade',view:'orders'})}>按订单和商品行复核退款凭证，处理后再核对净额和发票。网页初筛无法证明没有退款。</Note>
     <Note title="应收与回款" action={link('应收确认',{page:'desk',work:{name:'collection-desk',initial:'candidates'}})}>单独确认应收，再认领、提醒和核销。缺少结算凭证时保留待核状态。</Note>
    </details>
   </Block>
   <Block title="其他业务"><Note title="广告经营" action={link('广告账户',{page:'ads',view:'accounts'})}>千川日报、账户归属、消耗与余额 → 返点、垫款和广告发票结算。</Note>
    <Note title="仓储与履约" action={link('商品与库存',{page:'trade',view:'stock'})}>商品、SKU、仓库库存 → 订单审核、发货、运单和物流状态。</Note>
    <Note title="经营分析" action={link('销售业绩',{page:'trade',view:'performance'})}>按下单日、品牌和销售负责人汇总核价后净额，单列未核价明细。</Note>
   </Block>
 </>
}
function Directory({session,go,hidden,manage,modules,memory}){
 const [q,set]=useState(memory.mapQuery||'')
 const all=catalogue(session,hidden,!modules?.loading&&!modules?.error&&!modules?.saving)
 const ext=all.filter(r=>r.id)
 const rows=filterRows(all,q)
 const sections=[...new Set(rows.map(r=>r.title))]
 return <Block title="功能目录" action={<Button kind="soft" onClick={manage}>管理模块</Button>}>
  <p>扩展目录共 {ext.length} 项，{ext.filter(r=>!r.merged&&r.status!=='未独立开放').length} 项独立发布，{ext.filter(r=>r.merged).length} 项合并，{ext.filter(r=>r.status==='未独立开放').length} 项未独立开放。合并项打开对应的共用页面。</p>
  <label className="hx-map-search"><IconSearch size={18}/><input type="search" value={q} aria-label="搜索功能目录" placeholder="搜索功能、分组或状态" onChange={e=>{memory.mapQuery=e.target.value;set(e.target.value)}}/></label>
  {!rows.length&&<p role="status">没有匹配项，请换个关键词。</p>}
  {sections.map(title=><section key={title} className="hx-map-group"><h3>{title}</h3>
   <div>{rows.filter(r=>r.title===title).map(r=><button key={r.label} disabled={!r.route} onClick={()=>go(r.route)}>
    <span>{r.label}{r.id&&<small>{r.status}</small>}</span>{r.route&&<IconArrowUpRight size={16}/>}</button>)}</div>
  </section>)}
 </Block>
}
const absent=obj=>obj?.state==='invalid'?'校验失败，未使用':'尚未接入'
const missingEvidence=[
 ['customer_quote','客户有效报价'],['purchase','逐行采购凭证'],['client_brand_platform_owner','客户、品牌、平台或负责人'],
 ['invoice_request','客户开票要求及抬头凭证'],['incoming','已审核进项票与采购明细关联'],
 ['after_sales','平台售后核验'],['order_fresh','有效期内的订单快照']
]
const supplierCounts=d=>Number.isSafeInteger(d.supplier_quotes)&&Number.isSafeInteger(d.supplier_quote_lines)?
  number(d.supplier_quotes)+' 张、'+number(d.supplier_quote_lines)+' 行':'尚未取得'
function SupplyPrices({d,go,hidden}){
 const cat=d.supplier_catalog
 const [mode,pick]=useState('catalog')
 const available=cat?.state==='ready'
 const catalogMode=available&&(mode==='catalog'||!d.supplier_groups?.length)
 const lines=catalogMode?cat.groups:d.supplier_groups
 return <>
  {available?<p>供应商货品价目 {number(cat.rows)} 条 · 可作参考 {number(cat.eligible)} 条 · 零价 {number(cat.zero_rows)} 条。
   关联 {number(cat.matched_skus)} 个 SKU、{number(cat.covered)} 行，其中与报价单重叠 {number(cat.overlap)} 行，按商品行去重后共 {number((d.supplier_quote_covered??0)+cat.covered-cat.overlap)} 行。价目未列明供应商及有效期。</p>:
    <p>供应商货品价目{cat?.state==='invalid'?'校验失败，未采用':'尚未取得'}。</p>}
  {available&&d.supplier_groups?.length>0&&<Tabs label="供应商参考来源" options={[['catalog','货品价目'],['sheets','报价单']]} value={mode} onChange={pick}/>}
    {lines?.length>0&&<section aria-label="供应商参考报价" className="hx-map-supplier">
     <h3>{catalogMode?'货品价目 · 最多 50 组':'供应商报价单 · 最多 30 组'}</h3>
     {lines.map((g,i)=><article key={i}>
       <div><strong>{g.name}</strong> · {g.spec} <small>SKU {g.sku} · 含税参考 ¥{g.reference} / {g.unit}</small></div>
       <div>关联 {number(g.lines)} 行 · 待核 {number(g.warnings)} 行
        {Object.entries(g.issues).map(([k,n])=><small key={k}>{k} {number(n)} 行</small>)}</div>
       {g.sku.length<=120&&!hidden?.includes('order-center')&&<Button kind="link"
         onClick={()=>go({page:'suite',view:'order-center',lookup:{query:g.sku,order_from:d.start,order_to:d.end}})}>查同期订单 <IconArrowUpRight size={14}/></Button>}
     </article>)}
     <small>同一行可能有多项差异。查同期订单按 SKU 关键词检索，包含其他状态的订单。</small>
    </section>}
 </>
}
function PurchaseReceipts({data:p}){
 if(p?.state!=='ready')return <p>采购待结算明细{absent(p)}。</p>
 return <section aria-label="采购入库关联" className="hx-map-receipts">
   <h3>采购入库 · 已关联 {number(p.matched)} 行，涉及 {number(p.matched_orders)} 单</h3>
   <p>直接对应 {number(p.direct)} 行 · 库存档案补齐 {number(p.restored)} 行 · 信息冲突 {number(p.conflicts)} 行 · 多重候选 {number(p.ambiguous)} 行 · 未匹配 {number(p.unmatched)} 行</p>
   <p>采购待结算表共 {number(p.headers)} 单、{number(p.details)} 行，未成本核算 {number(p.requires_costing)} 单。
    {!p.has_unit_price&&'原表未列成交单价。'}剩余结算金额不能用作供货价，余额为零也不能按零成本核价。</p>
 </section>
}
function TransitQuotes({req,period,memory,go,hidden}){
 const [review,openReview]=useState(memory.transitOpen===period.coverage_end)
 const t=req.data
 if(req.error)return <ErrorBlock req={req} label="在途报价"/>
 if(!t)return <p role="status">正在比对在途报价…</p>
 if(t.state!=='ready'||t.coverage_end!==period.coverage_end||t.start!==period.start||t.end!==period.end||
    t.matched+t.differences+t.conflicts!==t.candidates||t.tax_verified+t.tax_pending!==t.matched)
  return <p role="status">在途报价与本期快照未核齐，数量未知。<Button kind="link" onClick={req.retry}>重新核对</Button></p>
 return <><Note title={'在途报价预核对 · 金额一致 '+number(t.matched)+' 行 · 有价差 '+number(t.differences)+' 行 · 资料冲突 '+number(t.conflicts)+' 行'}>
  同期在途非赠品 {number(t.eligible)} 行，按客户、商品和有效期找到报价 {number(t.candidates)} 行，涉及 {number(t.orders)} 单、{number(t.skus)} 个 SKU。
  {t.differences>0&&Number.isSafeInteger(t.variance_cents)&&<>按数量加总，价差行原单金额减报价为 {money(t.variance_cents)}，不含冲突行。</>}
  {t.tax_pending>0&&<>其中金额一致的 {number(t.tax_pending)} 行仍需确认含税口径。</>}在途明细不计入完单送审。
  {(req.stale||t.stale)&&'快照已过期，仅供参考。'}
 </Note>
 {t.differences+t.conflicts>0&&<>
  <Button kind="soft" aria-expanded={review} onClick={()=>{memory.transitOpen=review?null:period.coverage_end;openReview(!review)}}>
   {review?'收起在途差异':'逐单查在途差异（'+number(t.differences+t.conflicts)+' 行）'}
  </Button>
  {review&&<React.Suspense fallback={<p role="status">正在读取差异…</p>}>
   <ReceiptReview transit period={t} memory={memory} go={go} tasks={!hidden?.includes('ops-tasks')} stale={req.stale||t.stale}/>
  </React.Suspense>}
 </>}
 </>
}
function FinanceEvidence({orders,go,hidden,memory}){
 // Sources mounts only on the administrator's data tab. No report load on home or workflow pages.
 const [review,openReview]=useState(memory.receiptOpen===orders.coverage_end)
 const [gapsOpen,toggleGaps]=useState(memory.gapsOpen===orders.coverage_end)
 const req=useRead('/api/local-finance-evidence',{auto:true})
 const transit=useRead('/api/local-transit-quotes',{auto:true})
 const d=req.data
 if(req.error)return <ErrorBlock req={req} label="送审资料"/>
 if(!d)return <p role="status">正在核对送审资料…</p>
 if(d.state!=='ready'||d.coverage_end!==orders.coverage_end||!d.missing)
  return <p role="status">送审资料与本机订单、账本暂未核齐，数量未知。<Button kind="link" onClick={req.retry}>重新核对</Button></p>
 const gaps=missingEvidence.filter(([key])=>d.missing[key]!==0)
 return <>
  <Note title={'送审资料核对 · 可新送审 '+number(d.sendable)+' 行 · 可复核已提交申请 '+number(d.finance_ready)+' 行'}>
    {d.start} 至 {d.end} · 完单非赠品 {number(d.lines)} 行 · 已核价 {number(d.priced)} 行 · 已登记进项 {number(d.registered)} 行
    {(d.stale||req.stale)&&' · 数据已过期，仅供核对'}
  </Note>
  {(d.zero_amount>0||['web','api'].includes(d.quote_source)&&(d.customer_missing>0||d.no_offer>0))&&<>
    <Button kind="soft" aria-expanded={gapsOpen} onClick={()=>{memory.gapsOpen=gapsOpen?null:d.coverage_end;toggleGaps(!gapsOpen)}}>
     {gapsOpen?'收起客户与报价缺项':'查客户与报价缺项'}
    </Button>
    {gapsOpen&&<React.Suspense fallback={<p role="status">正在读取缺项…</p>}>
      <SalesGapReview key={[d.coverage_end,d.zero_amount,d.customer_missing,d.no_offer].join('/')} period={d} {...{go,memory}} stale={req.stale||d.stale}/>
    </React.Suspense>}
  </>}
  {d.pending_receipts?.state==='ready'&&<>
    <Button kind="soft" aria-expanded={review} onClick={()=>{memory.receiptOpen=review?null:orders.coverage_end;openReview(!review)}}>{review?'收起采购核对':'逐单查采购入库'}</Button>
    {review&&<React.Suspense fallback={<p role="status">正在读取采购关联…</p>}>
      <ReceiptReview key={d.coverage_end} period={d} memory={memory} go={go} tasks={!hidden?.includes('ops-tasks')} stale={req.stale||d.stale}/>
    </React.Suspense>}
  </>}
  <TransitQuotes key={d.coverage_end} req={transit} period={d} {...{memory,go,hidden}}/>
  <details><summary>查看完单凭证匹配与资料缺口</summary>
    {['api','web'].includes(d.quote_source)&&<p>客户报价 {number(d.quotes)} 张 · 缺客户编码 {number(d.customer_missing)} 行 · 客户无对应报价 {number(d.no_offer)} 行</p>}
    <p>客户报价一致 {number(d.quoted)} 行 · 采购凭证匹配 {number(d.purchased)} 行 · 进项核验通过 {number(d.invoice_verified)} 行 · 售后核验通过 {number(d.after_verified)} 行</p>
    {receiptSamples&&Number.isSafeInteger(d.platform_resolved)&&d.present&&<p>按吉客云渠道核实销售平台 {number(d.platform_resolved)} 行，仍缺 {number(d.lines-d.present.source_platform)} 行。仅用于本机核对，原单不变。</p>}
    <PurchaseReceipts data={d.pending_receipts}/>
    {receiptSamples&&d.observations?.state==='ready'&&<p>出入库明细账抽查 {number(d.observations.sample)} 行，关联本期 {number(d.observations.matched)} 行，含税金额 {money(d.observations.amount)}。成本来源为「未计算」，暂不自动核价。</p>}
    {receiptSamples&&d.observations?.state==='invalid'&&<p role="alert">出入库明细账抽查资料失效，未使用。</p>}
    <p>供应商报价 {supplierCounts(d)}{d.supplier_quote_covered!=null&&<> · 商品关联 {number(d.supplier_quote_covered)} 行（直接对应 {number(d.supplier_quote_direct)} 行，库存档案补齐 {number(d.supplier_quote_restored)} 行），其中 {number(d.supplier_quote_warnings)} 行有原单差异待核</>}。</p>
    <p>{d.supplier_quote_undated>0&&<>{number(d.supplier_quote_undated)} 张未注明有效期。</>}供应商报价只作商品参考，不能代替实际采购成本或进项发票。</p>
    <SupplyPrices {...{d,go,hidden}}/>
    <p>已关联结算单的订单 {number(d.orders_with_settlement)} / {number(d.orders)} 单。未关联不代表未回款。</p>
    {gaps.length>0?<><p>以下资料缺失或尚未核实。同一行可缺多项，数量不能相加。</p>
     <ul className="hx-map-sales">{gaps.map(([k,label])=><li key={k}>{label} · <b>{number(d.missing[k])} 行</b></li>)}</ul></>:
      <p>本批资料未发现上述缺口，实际送审仍按本机账本状态校验。</p>}
  </details>
 </>
}
function Sources({meta,session,go,hidden,memory}){
 const o=meta.data?.orders,src=meta.data?.sources
 const ads=src?.ads,stock=src?.stock,f=src?.['finance-history'],w=src?.['invoice-web-screen']
 return <><Timeline meta={meta}/>
 {o&&<Block title="本机数据范围" action={<span>读取历史文件 · 未触发线上同步</span>}>
  <Note title={'吉客云销售单　'+number(o.orders)+' 单 · '+number(o.lines)+' 行'}>
   {o.start.slice(0,10)} 至 {o.coverage_end?.slice(0,10)||'待核实'} · {o.days!=null?'日历覆盖 '+o.days+' / '+o.expected+' 天':'按快照时间窗'}{o.imported_days!=null?' · 表格导入 '+o.imported_days+' 天':''}{o.import_issues>0?' · 导入异常 '+number(o.import_issues)+' 项':''}
  </Note>
  {!meta.data.rehearsal&&!session.financeRehearsal&&<FinanceEvidence memory={memory} orders={o} go={go} hidden={hidden}/>}
  <Note title="库存与物流">{stock.state==='snapshot'?number(stock.lines)+' 行库存 · '+when(stock.end):'库存'+absent(stock)} · 物流记录 {number(o.delivery)} 条</Note>
  <Note title="报价与平台售后">{w.state==='snapshot'?'已生效报价 '+number(w.active)+' 张、'+number(w.active_rows)+' 行 · 待审报价 '+number(w.pending_quotes)+' 张 · 售后初筛 '+number(w.cases)+' 条':absent(w)}</Note>
  <Note title="历史财务包">{f.state==='snapshot'?<>销售结算 {number(f.sales?.lines)} 行 · 应付 {number(f.payable?.lines)} 行 · 客户余额 {number(f.customer_balance?.lines)} 行 · 供应商余额 {number(f.supplier_balance?.lines)} 行<br/>销售结算截至 {when(f.sales?.end)}。空表只表示本机没有对应记录，横线表示未取得该数据。</>:absent(f)}</Note>
  <Note title="千川广告日报">{ads.state==='snapshot'?ads.start+' 至 '+ads.end+' · 有数据 '+number(ads.days)+' 天':absent(ads)}</Note>
 </Block>}
 <Block title="系统如何运行" action={<span>本机验收环境</span>}>
  <Note title="页面与权限">React 按需加载页面。Python 服务校验登录、角色、模块和业务范围，再查询对应数据。</Note>
  <Note title="原始数据与业务账本">吉客云和千川文件只读。核价、申请、审核、回录写入独立的本机 SQLite 账本，按操作记录留痕。演练使用临时副本。</Note>
  <Note title="业务助手与定时任务">{session.localRules?'本次启动使用本机规则。':session.realAgent?'当前助手已配置模型入口。':'未启用模型入口。'}助手不能替财务审批。{session.reportAutomation?'可查看报表自动化配置，任务执行情况请核对记录。':'本次未启用报表自动推送。'}</Note>
  <details><summary>查看本页使用的后台接口</summary><p>以下查询均经过本机登录校验。</p>
   {['/api/local-structure','/api/local-finance-evidence','/api/local-receipt-review','/api/local-transit-quotes','/api/local-transit-exceptions?offset=0','/api/local-stats?view=invoice_review','/api/sales-desk?view=invoice_summary','/api/local-price-book'].map(p=><code key={p}>{p}</code>)}
  </details>
 </Block></>
}
function Roles({go,meta}){
 const items=meta.data?.sales_modules
 return <Block title="岗位权限" action={<Button kind="soft" onClick={()=>go({page:'staff'})}>账号管理</Button>}>
  <p>个人可用模块以账号分配和实际数据范围为准。</p>
  <Note title="管理员">可核价、查看成本、维护资料、处理财务申请和分配员工模块。本页仅向本机完整验收管理员开放。</Note>
  <Note title="销售">个人模式按负责人和平台限制，共享池按授权范围查看。不可见成本及供货价。导出和归档分别校验权限。</Note>
  {meta.error?<ErrorBlock req={meta} label="销售岗位模块"/>:items?<details open>
   <summary>销售岗位可分配的 {items.length} 项功能</summary>
   <ul className="hx-map-sales">{items.map(key=><li key={key}>{Object.hasOwn(salesNames,key)?salesNames[key]:key}</li>)}</ul>
  </details>:<p role="status">正在核对可分配模块…</p>}
  <Note title="广告">受限广告账号只读授权范围的账户数据。没有分销核价、开票审批和账号管理权限。</Note>
  <Note title="财务处理">由具备财务权限的人员处理。销售发起申请，财务审核、批量导出及回录。开票申请与吉客云原单审核分别留痕。</Note>
  <Note title="外部系统">查看本页不会修改正式人员权限、回写吉客云、发送飞书或提交税局。</Note>
 </Block>
}
export default function SystemStructure(props){
 const {memory,back,session}=props
 const [tab,set]=useState(memory.mapTab||'flow')
 const meta=useRead(tab!=='modules'?'/api/local-structure':'',{auto:true})
 const change=v=>{memory.mapTab=v;set(v)}
 return <div className="hx-map">
  <header className="hx-map-title"><Button aria-label="返回" onClick={()=>back()}><IconArrowLeft size={18}/></Button>
   <h1>系统结构</h1><span>{session.financeRehearsal?'隔离演练':'本机验收'}</span></header>
  <Tabs options={tabs} value={tab} onChange={change} label="系统结构"/>
  {tab==='flow'?<Flow {...{meta,change}} go={props.go}/>:tab==='modules'?<Directory {...props}/>:tab==='data'?<Sources memory={memory} meta={meta} session={props.session} go={props.go} hidden={props.hidden}/>:<Roles meta={meta} go={props.go}/>}
 </div>
}
