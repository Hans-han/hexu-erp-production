import React, {useRef, useState} from 'react'
import {IconArrowLeft, IconArrowUpRight, IconChevronLeft, IconChevronRight, IconListCheck, IconSearch, IconX} from '@tabler/icons-react'
import {Button, Modal, Tag, number} from './ui.jsx'
import {post, useRead} from './liveApi.js'
import './autoReview.css'

const endpoint = '/api/local/auto-review'
const filters = {
  all:'全部', exception:'异常', unassigned:'待分配', assigned:'已分配',
  review:'待复核', ready:'可送审', submitted:'已提交', exempt:'免票'
}
const status = {pending:'待跟进', doing:'跟进中', review:'待复核'}
const pct = (n,total) => {
  if (!Number.isSafeInteger(n) || !total) return '—'
  const p = n * 100 / total
  return p > 0 && p < .01 ? '<0.01%' : p < 100 && p > 99.99 ? '>99.99%' : Number(p.toFixed(2)) + '%'
}
const billable = r => r.billable_lines ?? r.lines
const lines = rows => rows.reduce((total,r)=>total + billable(r),0)
const eligible = r => r.state==='ready' && r.matched===true && r.sendable===true && r.order_no && Number.isSafeInteger(billable(r)) && billable(r)>0 && billable(r)<=50

const measured = n => Number.isSafeInteger(n) && n>=0
const collected = [
  ['checked','原单身份已核'], ['batches','销售单 API 查询批次','批'],
  ['direct_sellers','原单有业务员'], ['sales_candidates','额外销售线索'],
  ['crm_accounts','查询客户账号','个'], ['crm_pending','待续查客户账号','个'],
  ['crm_checked','已查客户档案'], ['crm_added','档案补齐编号'],
  ['crm_conflicts','客户档案冲突'], ['masked','账号受限未查档'],
  ['purchase_refs','关联采购单'], ['po_pending','待续查采购单','份'], ['receipt_docs','查回入库单','份'],
  ['receipt_pending','待续查入库单','份'], ['receipts','复查入库'],
  ['priced_receipts','入库金额线索'], ['receipt_unpriced','入库缺价'],
  ['uncosted','原表未核算'], ['verified_supply','供货凭证通过']
]
const customers = [
  ['added','同单补齐编号'], ['confirmed_entities','结算主体明确'], ['code_hints','同组编号线索'],
  ['alias_only','仅见别名'], ['conflicts','归属冲突']
]

function Evidence({data,fields,title,caption,actions,children}) {
  if (!data) return null
  const visible=fields.filter(([key])=>measured(data[key]))
  if (!visible.length && !caption && !actions) return null
  return <details className="ar-evidence">
    <summary>{title}{caption && <small>{caption}</small>}</summary>
    {!!visible.length && <dl>{visible.map(([key,label,unit])=><div key={key}>
      <dt>{label}</dt><dd>{number(data[key])} {unit||'单'}</dd>
    </div>)}</dl>}
    {actions}
    <small>{children}</small>
  </details>
}

function CustomerGroups({groups,go,busy}) {
  return <div className="ar-customer-groups" role="group" aria-label="前往分销客户维护">
    {groups.map(({id,label,orders,code_hint})=><button key={id} type="button" disabled={busy}
      onClick={()=>go({page:'distribution',initialShop:id})}>
      <span>{label}</span><IconArrowUpRight size={15} aria-hidden="true"/>
      <small>{number(orders)} 单{code_hint?' · 有编号线索':''}</small>
    </button>)}
  </div>
}

function OwnerSummary({data}) {
  if (!data) return null
  const {unbound=[],channels=[],suggestions=[],reviewed,candidates}=data
  if (!unbound.length && !channels.length && !reviewed && !suggestions.length) return null
  return <details className="ar-owners">
    <summary>销售归属核对{measured(candidates) && <small>同客户历史线索 {number(candidates)} 单</small>}</summary>
    {!!unbound.length && <p><strong>待绑定个人账号</strong>
      {unbound.map(r=><span key={r.owner}>{r.owner} · {number(r.orders)} 单</span>)}</p>}
    {!!suggestions.length && <p><strong>历史销售待核实</strong>
      {suggestions.map(r=><span key={r.owner}>{r.owner} · {number(r.orders)} 单</span>)}</p>}
    {reviewed>0 && <p>已确认管理归属 {number(reviewed)} 单，仍需核对个人权限。</p>}
    {!!channels.length && <div className="ar-owner-list">
      {channels.map((r,i)=><div key={i}>
        <span>{r.label}</span><b>{number(r.orders)} 单</b>
        <small>{measured(r.customers)?number(r.customers)+' 个客户编号':'编号待核'}
          {measured(r.prior_owners)?' · 历史销售 '+number(r.prior_owners)+' 人':''}</small>
      </div>)}
    </div>}
    <small>同一渠道可包含多家店铺。历史线索仅供核实，不会自动派单或授权。</small>
  </details>
}

function ReceiptLines({items}) {
  if(!Array.isArray(items) || !items.length) return null
  return <details className="ar-source-doc">
    <summary>核对入库明细</summary>
    {items.map((item,i)=><div key={i}>
      <strong>入库单 {item.receipt_no}</strong>
      <span>{item.sku} · {item.qty} {item.unit}</span>
      <span>{measured(item.taxed_cents) && item.taxed_cents>0 ?
        '入库含税单价 ¥'+(item.taxed_cents/100).toFixed(2) : '入库含税单价待核'}</span>
      <span>{item.purchase_no?'采购单 '+item.purchase_no:'来源未列采购单号'}</span>
    </div>)}
    <small>供货价以审核后的对应采购明细为准</small>
  </details>
}

function Summary({data,go,busy,inspect}) {
  const {stats:s,metrics,supplement,customer_evidence:customer} = data
  const pending=[supplement?.crm_pending,supplement?.receipt_pending,supplement?.po_pending].some(n=>measured(n) && n>0)
  const sourceNote=[supplement?.observed && '截至 '+supplement.observed,
    pending && '部分资料尚未取回，未计入已核'].filter(Boolean).join(' · ')
  const leads=data.reasons?.find(r=>r.label==='入库有价待核采购单')?.count
  const groups=Array.isArray(customer?.top) ? customer.top.filter(r=>r?.id&&r.label&&measured(r.orders)).slice(0,5) : []
  const grouped=measured(customer?.groups) && measured(customer?.candidates)
  const coverage=grouped && customer.groups>0 && measured(customer.top_orders)
    ? ' · 前 '+Math.min(5,customer.groups)+' 组覆盖 '+number(customer.top_orders)+' 单' : ''
  return <section className="panel ar-overview" aria-label="校对结果">
    <div className="ar-source between">
      <span>{number(data.range_orders)} 单 · {number(data.range_lines)} 行，近 30 天汇总，按下单日筛选完单，剔除赠品</span>
      <span>{data.worker_active?'每 5 分钟校对并分配':'自动分配未运行'} · 送审需确认</span>
    </div>
    <dl className="ar-metrics">
      <div><dt>完单范围</dt><dd>{number(s.orders)} <small>单</small></dd><small>{number(s.lines)} 行非赠品</small></div>
      <div><dt>整单自动匹配率</dt><dd>{pct(s.matched,s.orders)}</dd><small>{number(s.matched)} 单资料相符</small></div>
      <div><dt>可直接送审</dt><dd>{number(s.sendable)} <small>单</small></dd><small>{number(s.submitted)} 单已提交</small></div>
      <div><dt>销售已分配</dt><dd>{number(s.assigned)} <small>单</small></dd><small>{number(s.unassigned)} 单待分配</small></div>
    </dl>
    {!!metrics?.length && <details className="ar-breakdown" open>
      <summary>分项匹配率</summary>
      <div>{metrics.map(({label,count,total,unit})=><div className="ar-rate" key={label}>
        <div><span>{label}</span><strong>{pct(count,total)}</strong></div>
        <div className="ar-meter" aria-hidden="true"><i style={{width:total ? Math.min(100,count*100/total)+'%' : 0}}/></div>
        <small>{number(count)} / {number(total)} {unit}</small>
      </div>)}</div>
      <small>分项可能重叠。自动匹配按原单、客户、报价、供货及售后核对，送审还需核价、确认开票需求和抬头。</small>
      {Number.isSafeInteger(data.corroborated_orders) && metrics.some(m=>m.label==='待核入库候选') &&
        <p><small>待核入库候选中，{number(data.corroborated_orders)} 单金额也相符。待入库金额不能证明供货单价，不计入供货价匹配。</small></p>}
    </details>}
    <Evidence data={supplement} fields={collected} title="吉客云补采结果"
      caption={sourceNote}
      actions={leads>0 && <Button kind="soft" disabled={busy} onClick={inspect}>
        查看入库有价的 {number(leads)} 单
      </Button>}>
      入库单价仅供核对。供货价须有对应采购明细和有效凭证，各项可能重叠。
    </Evidence>
    <Evidence data={customer} fields={customers} title="客户编号复核"
      actions={groups.length ? <CustomerGroups groups={groups} go={go} busy={busy}/> : null}
      caption={grouped && (customer.candidates ? number(customer.candidates)+' 单可分为 '+number(customer.groups)+' 组'+coverage : '暂无可分组的订单')}>
      按渠道、客户账号和订单类型归组。同组编号与别名仅作线索，确认前不计入匹配。
    </Evidence>
    {s.exception>0 && <div className="ar-links between">
      <span>{s.sendable?'待核对 '+number(s.exception)+' 单':'暂无可直接送审的订单'} · 先核对缺项</span>
      <div className="row">
        <Button kind="link" disabled={busy} onClick={()=>go({page:'distribution'})}>分销客户关系 <IconArrowUpRight size={15}/></Button>
        <Button kind="link" disabled={busy} onClick={()=>go({page:'exceptions'})}>异常工作台 <IconArrowUpRight size={15}/></Button>
      </div>
    </div>}
  </section>
}

function Channels({clusters,current,change,disabled}) {
  if (!clusters?.top?.length) return null
  const selected=clusters.top.find(item=>item.id===current)
  return <details className="ar-channels">
    <summary>渠道线索 · {number(clusters.groups)} 组 · 前 {Math.min(5,clusters.top.length)} 组覆盖 {number(clusters.top_orders)} 单
      {current && <strong> · 已选 {selected?.label || '渠道待更新'}</strong>}
    </summary>
    <small>按渠道、客户账号和订单类型筛选，不改变销售权限。</small>
    <div>{clusters.top.slice(0,5).map(c=>
      <button key={c.id} type="button" disabled={disabled} aria-pressed={current===c.id}
        onClick={()=>change({q:'',reason:'',cluster:current===c.id?'':c.id})}>
        <span>{c.label}</span> <b>{number(c.orders)} 单</b>
      </button>)}</div>
  </details>
}

function OrderReasons({row,filterBy}) {
  const [expanded,setExpanded]=useState(false)
  const reasons=row.reasons||[]
  return <div className="ar-reasons">
    {row.state!=='exception' && <Tag tone={row.sendable?'green':'gray'}>{filters[row.state] || '需核实'}</Tag>}
    {row.matched && <Tag tone="green">整单匹配</Tag>}
    {row.state==='exception' && !reasons.length && <Tag tone="amber">待核对</Tag>}
    {(expanded ? reasons : reasons.slice(0,2)).map(label=>
      <button type="button" className="ar-reason" key={label} title={'筛选'+label} onClick={()=>filterBy(label)}>{label}</button>)}
    {reasons.length>2 && <button type="button" aria-expanded={expanded} onClick={()=>setExpanded(!expanded)}>
      {expanded?'收起':'另 '+(reasons.length-2)+' 项'}
    </button>}
  </div>
}

function Assignment({row:r,admin,locked,perform}) {
  if (r.state!=='exception') return <span className="sub">—</span>
  const progress = status[r.progress]
  const action = r.version && (admin ? r.progress==='review' && '退回跟进' :
    r.progress==='pending' ? '开始跟进' : r.progress==='doing' && '提交复核')
  return <div className="ar-assignment">
    {admin ? <>
      <b>{r.owner || r.account || '待分配'}</b>
      {r.owner && !r.account && <small>待分配</small>}
      {r.account && <small>{[r.owner && r.account!==r.owner && r.account, progress].filter(Boolean).join(' · ')}</small>}
      {r.reason && <small>{r.reason}</small>}
      {r.owner_hint && <small>待确认销售 · {r.owner_hint}</small>}
    </> : <Tag tone={r.progress==='review'?'green':'gray'}>{progress || '待同步'}</Tag>}
    {action && <Button kind="link" disabled={locked} onClick={()=>perform({
      action:'progress', order_no:r.order_no, version:r.version, progress:r.progress==='doing'?'review':'doing'
    })}>{action}</Button>}
  </div>
}

function Confirm({rows,close,submit,busy}) {
  return <Modal title="确认送审" className="ar-modal" onClose={close}>
    <section>
      <h2>将 {number(rows.length)} 单送至财务待审核？</h2>
      <p>共 {number(lines(rows))} 行商品。确认后会重新校验整单，仅在本地生成开票申请，不会对外开票。</p>
      <ul>{rows.map(r=><li key={r.order_no}><b>{r.order_no}</b><span>网店 {r.web_order_no}</span><span>{billable(r)} 行</span></li>)}</ul>
      <footer className="row">
        <Button data-focus="" onClick={close} disabled={busy}>取消</Button>
        <Button kind="primary" disabled={busy} onClick={submit}>{busy?'正在送审…':'确认送审'}</Button>
      </footer>
    </section>
  </Modal>
}

// Only the filters survive a round trip to the order. Selection belongs to one page and revision.
export default function AutoReview({go,back,memory,initialFilter,initialReason='',initialQuery='',initialExact=false}) {
  const [query,setQuery]=useState(()=>memory?.autoReview || {
    filter:Object.hasOwn(filters,initialFilter)?initialFilter:'all', q:initialQuery||'', reason:initialReason||'', offset:0, ...(initialExact && initialQuery ? {exact:'1'} : {})
  })
  const [search,setSearch]=useState(query.q)
  const [header,remember]=useState(null)
  const [busy,setBusy]=useState('')
  const [message,tell]=useState(null)
  const [selection,select]=useState(null)
  const [confirm,ask]=useState(false)
  const sending=useRef(false), queue=useRef(null)
  const req=useRead(endpoint+'?'+new URLSearchParams(query),{auto:true, paused:!!(busy || selection)})
  // Keep the filters stable while paging, never reuse previous order rows or permission tokens.
  const data=req.data || (req.loading ? header : null)
  const locked=!!(busy || req.stale || !req.data)
  const admin=data?.admin===true
  const rows=data?.rows||[]
  const available=admin && data.revision && !data.stale ? rows.filter(eligible) : []
  const selected=selection && selection.revision===data?.revision ?
    available.filter(r=>selection.orders.includes(r.order_no)) : []
  const lineCount=lines(selected)
  const valid=selected.length>0 && selected.length===selection.orders.length && selected.length<=20 && lineCount<=50 && !req.stale
  const choose=items=>{
    ask(false)
    select(items.length ? {orders:items.map(r=>r.order_no),revision:data.revision} : null)
  }
  function preserveHeader(){
    if (!req.data) return
    const {rows,revision,...rest}=req.data
    remember(rest)
  }
  function change(patch) {
    const next={...query,offset:0,...patch}
    if ('q' in patch) delete next.exact
    if (!next.cluster || next.filter!=='unassigned' || !patch.cluster && ('filter' in patch || 'q' in patch || 'reason' in patch)) {
      delete next.cluster
    }
    if (memory) memory.autoReview=next
    preserveHeader()
    choose([])
    tell(null)
    setQuery(next)
    setSearch(next.q)
  }
  async function perform(body) {
    if (sending.current || locked) return
    sending.current=true
    setBusy(body.action)
    tell(null)
    try {
      const result=await post(endpoint,body)
      if (result.ok!==true) throw Error('结果未确认，请重新核对列表。')
      if (body.action==='submit') window.dispatchEvent(new Event('invoice-changed'))
      if (rows.length && query.offset && (body.action!=='progress'||query.filter==='review')) {
        change({offset:0})
      }
      tell({text:result.message||'操作完成，已更新本地记录。'})
    } catch (error) {
      tell({error:true,text:error.message||'未能确认结果，请核对最新记录。'})
    } finally {
      sending.current=false
      preserveHeader()
      setBusy('')
      choose([])
      req.retry()
    }
  }
  const stats=data?.stats
  const page=n=>{
    change({offset:n})
    queue.current?.scrollIntoView?.({block:'start'})
  }
  return <section className="workspace-page ar-page" data-workspace-page="" aria-label="自动校对">
    <header className="workspace-head">
      {back && <Button className="workspace-back" aria-label="返回上一页" onClick={back}><IconArrowLeft size={18}/></Button>}
      <div>
        <h1>{data && !admin?'我的异常订单':'自动校对'}</h1>
        <p className="sub">{data ? <>{data.start} 至 {data.end} <span style={{display:'inline-block'}}>吉客云订单截至 {data.coverage_end}</span></> : req.loading?'正在读取本地订单和校对依据…':''}</p>
      </div>
      {admin && <div className="workspace-tools row">
        {data.updated_at && <small>上次复检 {data.updated_at}</small>}
        <Button kind="primary" disabled={locked || data.stale || !!selection} onClick={()=>perform({action:'run'})}>
          <IconListCheck size={17}/>{busy==='run'?'正在校对…':'重新校对并分配'}
        </Button>
      </div>}
    </header>
    {message && <p role={message.error?'alert':'status'} className="ar-message">{message.text}</p>}
    {req.error && <div role="alert" className="ar-message">{req.error} <Button onClick={req.retry}>重试</Button>
      {query.cluster && <Button onClick={()=>change({cluster:''})}>返回全部待分配</Button>}
    </div>}
    {admin && data.worker_error && <div role="alert" className="ar-message">本机自动校对未完成，请核对最新数据后重新分配。</div>}
    {(req.stale || data?.stale) && <div className="ar-message" role="alert">数据更新延迟，送审已暂停。请核实订单快照和凭证。</div>}
    {admin && <Summary data={data} go={go} busy={!!busy} inspect={()=>{
      change({filter:'exception',reason:'入库有价待核采购单',q:''})
      queue.current?.scrollIntoView?.({block:'start'})
    }}/>}
    {data && <section className="panel ar-queue" aria-label="订单列表" ref={queue}>
      <div className="ar-filters">
        <nav aria-label="处理状态">{(admin?Object.keys(filters):['all','review']).map(key=>
          <button type="button" key={key} aria-pressed={query.filter===key} disabled={!!busy}
            onClick={()=>change({filter:key,reason:''})}>
            {filters[key]} <b>{number(stats[key==='ready'?'sendable':key==='all'?'orders':key])}</b>
          </button>)}</nav>
        <div className="between">
          <div className="row">
            <select value={query.reason} aria-label="按异常原因筛选" disabled={!!busy}
              onChange={e=>change({reason:e.target.value})}>
              <option value="">全部异常原因</option>
              {query.reason && !data.reasons.some(item=>item.label===query.reason) && <option>{query.reason}</option>}
              {data.reasons.map(r=><option key={r.label} value={r.label}>{r.label}（{number(r.count)} 单）</option>)}
            </select>
            <span className="sub">{req.loading?'查询中…':'共 '+number(data.total)+' 单'}</span>
            {(query.q||query.reason||query.cluster) && <Button kind="link" disabled={!!busy} onClick={()=>change({q:'',reason:''})}><IconX size={14}/>清除筛选</Button>}
          </div>
          <form className="row" onSubmit={e=>{e.preventDefault();if(!busy) change({q:search.trim()})}}>
            <input type="search" aria-label="搜索订单" maxLength={80} value={search} placeholder="吉客云单号、网店单号或商品"
              onChange={e=>setSearch(e.target.value)} disabled={!!busy}/>
            <Button type="submit" kind="soft" disabled={!!busy}><IconSearch size={15}/>查询</Button>
          </form>
        </div>
        {admin && query.filter==='unassigned' && stats.unassigned>0 && <div className="ar-hint between">
          <div>
            <b>{data.assignment_reasons?.map(r=>r.label+' '+number(r.count)+' 单').join(' · ')||'待核对销售归属'}</b>
            <small>已知负责人可绑定个人销售账号，需开放销售单与订单校对。归属缺失或冲突时，先核对原单。</small>
          </div>
          <Button kind="link" disabled={!!busy} onClick={()=>go({page:'staff'})}>账号管理 <IconArrowUpRight size={15}/></Button>
        </div>}
        {admin && query.filter==='unassigned' && <OwnerSummary data={data.owner_summary}/>}
        {admin && query.filter==='unassigned' && <Channels clusters={data.clusters} current={query.cluster} change={change} disabled={locked}/>}
      </div>
      {available.length>0 && <div className="ar-send between">
        <div className="row">
          {lines(available)<=50 && available.length<=20 && <label>
            <input type="checkbox" disabled={locked} checked={available.length===selected.length}
              onChange={e=>choose(e.target.checked?available:[])}/>全选本页可送审订单
          </label>}
          <span>{selection?'已选 '+selected.length+' 单 · '+lineCount+' 行':'每批最多 20 单、50 行商品'}</span>
          {selection && <Button disabled={locked} kind="link" onClick={()=>choose([])}>取消选择</Button>}
        </div>
        <Button kind="primary" disabled={locked || !valid} onClick={()=>ask(true)}>送财务审核</Button>
      </div>}
      {selection && !valid && <p role="alert" className="ar-message">列表已更新，请重新勾选。</p>}
      {req.loading ? <p className="ar-loading empty" role="status">正在核对订单…</p> : rows.length ? <div className="ar-orders">
        <div className="ar-grid ar-titles"><span>吉客云 / 网店单号</span><span>商品 / 下单时间</span><span>核对结果</span><span>{admin?'销售跟进':'我的进度'}</span></div>
        {rows.map(row=>{
          const active=selected.includes(row)
          return <article className="ar-grid" key={row.order_no} data-selected={active||undefined}>
            <div className="ar-identity">
              {available.includes(row) && <input type="checkbox" aria-label={'选择 '+row.order_no} checked={active}
                disabled={locked || !active && (lineCount+billable(row)>50 || selected.length>=20)}
                onChange={()=>choose(active?selected.filter(r=>r!==row):[...selected,row])}/>}
              <div><button type="button" className="ar-open" onClick={()=>go({
                page:'trade',view:'orders',q:row.order_no,tradeUntil:row.ordered_at?.slice(0,10)
              })} disabled={!!busy || !row.order_no}>{row.order_no||'单号待核'} <IconArrowUpRight size={14}/></button>
                <small>网店 {row.web_order_no||'未提供'}</small>
              </div>
            </div>
            <div><span>{row.goods_name||row.sku||'商品待核'}</span>
              <small>{number(row.lines)} 行{row.sendable && billable(row)!==row.lines?' · 送审 '+number(billable(row))+' 行':''} · {row.ordered_at?.slice(0,16)}</small>
              {admin && <ReceiptLines items={row.receipts}/>}
            </div>
            <OrderReasons row={row} filterBy={label=>{if (!busy) change({reason:query.reason===label?'':label})}}/>
            <Assignment row={row} {...{admin,locked,perform}}/>
          </article>
        })}
      </div> : <p className="empty" role="status">
        {query.q||query.reason||query.cluster||query.offset?'当前筛选没有匹配的订单。':query.filter==='ready'?
          '暂没有整单达到送审条件。请先查看异常订单，补齐缺少的资料。':admin?'暂无这类订单。':'当前没有分配给你的此类订单。'}
      </p>}
      {!req.loading && (data.offset>0||data.total>data.size) && <nav className="ar-pages row" aria-label="订单分页">
        <Button disabled={!!busy || !data.offset} onClick={()=>page(Math.max(0,data.offset-data.size))}><IconChevronLeft size={16}/>上一页</Button>
        <span>第 {Math.floor(data.offset/data.size)+1} / {Math.max(1,Math.ceil(data.total/data.size))} 页</span>
        <Button disabled={!!busy || data.offset+data.size>=data.total} onClick={()=>page(data.offset+data.size)}>下一页<IconChevronRight size={16}/></Button>
      </nav>}
    </section>}
    {confirm && valid && <Confirm rows={selected} busy={!!busy} close={()=>{if (!busy) ask(false)}}
      submit={()=>perform({action:'submit',orders:selected.map(r=>r.order_no),revision:data.revision,confirm:true})}/>}
  </section>
}
