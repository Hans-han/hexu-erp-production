import DateRange from './DateRange.jsx'
import React,{useMemo,useRef,useState} from 'react'
import {useLocalBook} from './localBook.js'
import {Button,Drawer,Tag,money,number} from './ui.jsx'
import {useRead} from './liveApi.js'
import SalesPerformance from './SalesPerformance.jsx'
import './localAccounts.css'

const statuses={all:'全部订单',difference:'金额不符',review:'需核实',missing:'缺凭证',matched:'金额一致'}
const origins={sales:'销售财务单',settlement:'结算单',payable:'应付单',customer_balance:'客户余额',supplier_balance:'供应商余额'}
const kinds={income:'进款单',receipt:'收款单',expense:'费用单',adInvoice:'广告发票'}
const kindsByPage={'进款单':'income','收款单':'receipt','费用管理':'expense','广告发票结算中心':'adInvoice'}
const isAmount=Number.isSafeInteger
const sum=values=>values.length&&values.every(isAmount)&&isAmount(values.reduce((a,b)=>a+b,0))?values.reduce((a,b)=>a+b,0):null
const search=(q,...parts)=>parts.some(v=>String(v||'').toLowerCase().includes(q.trim().toLowerCase()))
const heading=(title,caption,action)=><header className="la-head"><div><h2>{title}</h2><p>{caption}</p></div>{action}</header>
const cell=(primary,secondary)=><>{primary||'—'}<small>{secondary||'—'}</small></>
const desk=(go,initial)=>go({desk:'collection-desk',initial})
function Metrics({items}){
  return <div className="la-metrics">{items.map(([name,value])=><div key={name}><small>{name}</small><strong>{value}</strong></div>)}</div>
}
function Page({offset,limit=25,total,set}){
  if(total<=limit&&!offset)return null
  return <div className="la-page">
    <Button disabled={!offset} onClick={()=>set(Math.max(0,offset-limit))}>上一页</Button>
    <span>{1+Math.floor(offset/limit)} / {Math.max(1,Math.ceil(total/limit))} 页</span>
    <Button disabled={offset+limit>=total} onClick={()=>set(offset+limit)}>下一页</Button>
  </div>
}
function Table({cols,rows,empty='当前筛选没有匹配项'}){
  return rows.length?<div className="table-wrap la-table"><table><thead><tr>{cols.map(c=><th key={c}>{c}</th>)}</tr></thead>
    <tbody>{rows.map((row,i)=><tr key={i}>{row.map((v,j)=><td data-cell={cols[j]} key={j}>{v}</td>)}</tr>)}</tbody></table></div>:
    <div className="la-empty">{empty}</div>
}
function Read({req,children}){
  if(req.error)return <div role="alert" className="la-empty">{req.error} <Button onClick={req.retry}>重试</Button></div>
  if(!req.data)return <div role="status" className="la-empty">正在核对系统记录…</div>
  return <>{req.stale&&<p className="la-note">更新延迟，当前展示上次记录。</p>}{children(req.data)}</>
}
function Search({placeholder,submit}){
  const [term,set]=useState('')
  return <form className="la-bar" onSubmit={e=>{e.preventDefault();submit(term.trim())}}>
    <input aria-label={placeholder} type="search" maxLength={120} value={term} placeholder={placeholder}
      onChange={e=>{set(e.target.value);if(!e.target.value)submit('')}}/>
    <Button kind="soft" type="submit">查询</Button>
  </form>
}

function Match({go,openFeature,session}){
  const [historic,archive]=useState(false)
  const [query,set]=useState({offset:0,status:'all',keyword:''})
  const [detail,select]=useState(null)
  const req=useRead('/api/local-match?'+new URLSearchParams({...query,...(historic?{history:1}:{})}),{auto:true})
  const change=next=>set({...query,offset:0,...next})
  return <section className="panel la-panel">
    {heading('订单对账','逐单核对订单应收、已审核结算与财务应收。金额相符仍需另核到账。',<Button onClick={()=>openFeature('财务结算')}>查结算单</Button>)}
    {session.historyAccess&&<Button kind="soft" onClick={()=>{archive(!historic);select(null);change({status:'all'})}}>{historic?'返回近期对账':'查历史订单'}</Button>}
    <Search placeholder="客户、吉客云 / 网店单号、结算单或财务单" submit={keyword=>change({keyword})}/>
    <Read req={req}>{d=><>
      <div className="la-counts">{Object.entries(statuses).map(([s,name])=><button key={s} type="button" aria-pressed={query.status===s} onClick={()=>change({status:s})}>
        {name} <strong>{number(d.counts[s])}</strong></button>)}</div>
      {d.budget&&<p className="la-note" role="status">本机采集{d.budget.state} · 今日已知 {d.budget.known} / 300 次 · 历史补采可用 {d.budget.history} 次</p>}
      {d.coverage&&<p className="la-note">订单覆盖 {number(d.coverage.days)} / {number(d.coverage.expected)} 天 · 缺 {number(d.coverage.expected-d.coverage.days)} 天，缺失日期不计为零。</p>}
      {d.excluded_count>0&&<details className="la-origin"><summary>另有 {number(d.excluded_count)} 单数量异常 · 待核对，未计入销售</summary>
        <Table cols={['吉客云 / 网店订单号','下单时间','订单状态','货号','数量','原单金额（元）']} rows={d.excluded_rows.map(r=>[cell(r.order_no,r.web_order_no),r.ordered_at,r.status,r.sku,r.qty,r.amount])}/>
        {d.excluded_rows.length===50&&<p>仅列出最近 50 行</p>}
      </details>}
      {d.reasons&&<details className="la-origin"><summary>有订单应收 {number(d.due_known)} 单 · 查看核对结果分布</summary>
        {Object.entries(d.reasons).sort((a,b)=>b[1]-a[1]).map(([reason,count])=><div key={reason}>{reason}　<b>{number(count)} 单</b></div>)}
      </details>}
      {d.sources?.sales?.total===0&&d.sources?.settlement?.total===0&&<p role="status" className="la-note">本期未查到销售财务单或结算单。订单金额仅供核对，未据此登记收款。{d.sources?.customer_balance?.sync_error&&' 客户余额暂未取得。'}</p>}
      <details className="la-origin"><summary>{d.start.slice(0,10)} 至 {d.end.slice(0,10)} · 查看单据来源</summary>
        {Object.entries(origins).map(([key,label])=>{
          const x=d.sources[key]
          return <div key={key}><b>{label}</b>　{x.origin==='local'?'系统原单':x.origin==='observation'?'仅同步状态':'未接入'}　
            {x.sync_error==='validation'?'来源校验未通过':x.sync_error==='upstream_null'?'吉客云返回异常':x.sync_error?'采集未完成':x.total==null?'暂无记录':number(x.total)+' 条'}
            {x.state==='stale'?' · 已过期':''}　{x.observed_at||x.attempted_at}</div>
        })}
      </details>
      <Table cols={['吉客云 / 网店订单号','客户 / 下单时间','商品额 / 订单应收','结算 / 财务应收','结果','操作']} rows={d.rows.map(r=>[
        cell(r.order_no,r.web_order_nos.join('、')),cell(r.customer,r.ordered_at),cell(money(r.sale_cents),money(r.due_cents)),
        cell(money(r.settlement_cents),money(r.receivable_cents)),
        cell(<Tag tone={r.status==='matched'?'green':r.status==='missing'?'gray':'amber'}>{statuses[r.status]}</Tag>,
          r.status==='difference'?r.reason+' '+money(r.difference_cents||r.settlement_difference_cents):r.reason),
        <Button kind="link" onClick={()=>select(r)}>核对明细</Button>
      ])}/>
      <Page {...d} set={offset=>change({offset})}/>
    </>}</Read>
    {detail&&<Drawer title={detail.order_no} subtitle={detail.reason} className="la-drawer" onClose={()=>select(null)}
      footer={<><Button onClick={()=>select(null)}>返回列表</Button><Button kind="primary" onClick={()=>go({page:'trade',view:'orders',q:detail.order_no})}>查看销售单</Button></>}>
      <dl>{[['客户',detail.customer],['公司',detail.company],['网店订单号',detail.web_order_nos.join('、')],
        [detail.due_source?'订单应收 · '+detail.due_source:'订单应收',money(detail.due_cents)],['结算单号',detail.settlement_nos.join('、')],['结算金额',money(detail.settlement_cents)],
        ['财务单号',detail.bill_nos.join('、')],['财务应收',money(detail.receivable_cents)],['结算减订单',money(detail.settlement_difference_cents)],
        ['财务减订单',money(detail.difference_cents)]].map(([k,v])=><div key={k}><dt>{k}</dt><dd>{v||'—'}</dd></div>)}</dl>
      <p className="sub">只按单号关联。缺少应收时不以商品金额代替，合并结算需核对分配依据。</p>
    </Drawer>}
  </section>
}

function Settlements({openFeature,go}){
  const [q,set]=useState({offset:0})
  const req=useRead('/api/trade/orders?'+new URLSearchParams({source:'jackyun',view:'settlement',...q}),{auto:true})
  return <section className="panel la-panel">
    {heading('财务结算','按结算单整单展示，合并订单仅计一次。',<Button onClick={()=>openFeature('订单对账')}>订单对账</Button>)}
    <Search placeholder="输入完整吉客云订单编号" submit={v=>set(v?{order_no:v,offset:0}:{offset:0})}/>
    <Read req={req}>{d=><>
      <p className="la-note">{d.start?d.start+' 至 '+d.end+' · '+number(d.total)+' 张':'暂无系统内结算快照'}{d.state==='stale'?' · 已过期':''}{d.sync_error?' · 数据未能核验':''}</p>
      <Table cols={['结算单 / 创建时间','关联订单','审核状态 / 审核时间','结算时间','整单金额']} rows={d.rows.map(r=>[
        cell(r.settle_no,r.created_at),r.order_nos.length?r.order_nos.map(n=><Button key={n} kind="link" onClick={()=>go({page:'trade',view:'orders',q:n})}>{n}</Button>):'未关联',
        cell(r.status,r.audited_at),r.settled_at||'—',money(r.amount_cents)
      ])} empty="该范围未查到结算单，无法据此判断已结清。"/>
      <Page {...d} set={offset=>set({...q,offset})}/>
    </>}</Read>
  </section>
}

function AR({go}){
  const [q,set]=useState({offset:0,q:'',filter:'all',client:'',brand:''})
  const change=next=>set({...q,offset:0,...next})
  const req=useRead('/api/collection-desk?'+new URLSearchParams(q),{auto:true})
  return <section className="panel la-panel">
    {heading('应收报告','仅汇总可催收的已确认余额，待核与超收单独处理。',<Button kind="primary" onClick={()=>desk(go,'unpaid')}>催款与核销</Button>)}
    <Search placeholder="客户、品牌或应收单号" submit={q=>change({q})}/>
    <Read req={req}>{d=><>
      <div className="la-bar">
        <select aria-label="应收状态" value={q.filter} onChange={e=>change({filter:e.target.value})}>
          {Object.entries({all:'全部状态',open:'可催收',late:'已逾期',pending:'待核实',closed:'已收齐 / 核销'}).map(([k,v])=><option key={k} value={k}>{v}</option>)}
        </select>
        {['client','brand'].map(k=><select key={k} aria-label={k==='client'?'客户':'品牌'} value={q[k]}
          onChange={e=>change({...(k==='client'?{brand:''}:{}),[k]:e.target.value})}>
          <option value="">{k==='client'?'全部客户':'全部品牌'}</option>{d[k+'s'].map(v=><option key={v}>{v}</option>)}
        </select>)}
      </div>
      {(d.total>0||d.pending>0)?<Metrics items={[['匹配单据',number(d.total)],['可催未收',d.total?money(sum(d.groups.map(g=>g.amount))):'暂无已确认应收'],['已逾期',d.total?money(sum(d.groups.map(g=>g.late))):'待核实'],['待确认 / 复核',number(d.pending)]]}/>:
        <p className="la-note">当前范围无已确认应收凭证，不能据此判断实际欠款或逾期为零。</p>}
      <Table cols={['客户 / 品牌','应收单 / 来源','负责人','到期日','未收','状态']} empty="没有匹配的应收凭证。订单核价后，请先在销售单中确认应收。"
        rows={d.rows.map(r=>[cell(r.client,r.brand),cell(r.bill,r.origin),r.owner||'待认领',r.due||'未设账期',money(r.balance),
          <Button kind="link" onClick={()=>go({desk:'collection-desk',initialBill:'应收单号='+r.bill})}>{r.status}</Button>])}/>
      <Page {...d} set={offset=>change({offset})}/>
    </>}</Read>
  </section>
}

function Profit({session,go,records}){
  const [q,set]=useState({start:session.today.slice(0,7)+'-01',end:session.today,segment:0,q:''})
  const valid=q.start&&q.end&&q.start<=q.end&&q.end<=session.today
  const req=useRead(valid?'/api/sales-desk?'+new URLSearchParams({view:'report',...q}):null,{auto:true})
  const change=next=>set({...q,segment:0,...next})
  const fees=records.filter(r=>r.kind==='expense'&&r.day>=q.start&&r.day<=q.end)
  return <section className="panel la-panel">
    {heading('利润报表','按下单日展示已核价明细。预计毛利扣除供货、运费、包装、其他成本和平台手续费。',<Button onClick={()=>go({page:'trade',view:'pricing'})}>查看核价</Button>)}
    <div className="la-bar">
      <DateRange label="下单日期" start={q.start} end={q.end} max={session.today} allowClear={false}
        onApply={(start,end)=>change({start,end})}/>
      <Search placeholder="客户、订单或商品" submit={q=>change({q})}/>
    </div>
    {!valid?<p role="alert">请选择有效日期范围。</p>:<Read req={req}>{d=>{
      const rows=d.rows.filter(r=>!r.hold), known=rows.filter(r=>isAmount(r.margin))
      return <>
        <Metrics items={[['本批已核净额',rows.length?money(d.summary.net):'暂无已核价明细'],['本批供货额',rows.some(r=>isAmount(r.supply_total))?money(d.summary.supply_total):'尚无可核供货额'],['可计算行预计毛利',known.length?money(sum(known.map(r=>r.margin))):'暂不可计算'],['缺成本或有售后',number(rows.length-known.length)+' 行']]}/>
        <p className="la-note">本批排除 {d.held} 行待复核记录。同期费用草稿 {fees.length} 笔 · {money(sum(fees.map(r=>r.amount)))}，尚未计入毛利。</p>
        <Table cols={['订单 / 客户','净销售','供货额','手续费','预计毛利']} rows={rows.map(r=>[cell(r.source.order_no,r.client),money(r.net),money(r.supply_total),money(r.fee),money(r.margin)])}
          empty="本批尚无可计算的核价明细。请核对订单价格和成本。"/>
        <Page offset={q.segment*d.batch_size} limit={d.batch_size} total={d.matched} set={n=>change({segment:n/d.batch_size})}/>
      </>
    }}</Read>}
  </section>
}

function adAmount(cents){
  return sum(cents.filter(isAmount))
}
function Advertising({edit,go,saving}){
  const [q,filter]=useState('')
  const [offset,move]=useState(0)
  const req=useRead('/api/local-brand-spend')
  return <section className="panel la-panel">
    {heading('广告发票结算中心','从已报消耗选中付款主体，再按对账结果填写开票金额。',<Button onClick={()=>go({page:'ads',view:'brands'})}>查看品牌日耗</Button>)}
    <Read req={req}>{d=>{
      if(d.state!=='ready')return <p className="la-note">{d.state==='invalid'?'品牌日耗合计校验失败。':'尚无品牌日耗明细。'}可凭核准的对账单手动建草稿。</p>
      const rows=d.rows.filter(r=>search(q,r.brand,r.payer))
      return <>
        <div className="la-bar"><input type="search" placeholder="付款主体或品牌" aria-label="查找付款主体或品牌" value={q} onChange={e=>{filter(e.target.value);move(0)}}/>
          <span>{d.days[0]} 至 {d.days.at(-1)} · 已报 {d.days.length} 天</span></div>
        <Table cols={['付款主体','品牌','有金额天数','已报消耗','操作']} rows={rows.slice(offset,offset+10).map(r=>[
          r.payer,r.brand,r.cents.filter(isAmount).length,money(adAmount(r.cents)),
          <Button kind="link" disabled={saving} onClick={()=>edit({kind:'adInvoice',party:r.payer,brand:r.brand,
            note:d.days[0]+' 至 '+d.days.at(-1)+'，已报消耗 '+money(adAmount(r.cents))})}>拟开票</Button>
        ])}/>
        <Page {...{offset,total:rows.length,limit:10,set:move}}/>
      </>
    }}</Read>
  </section>
}

const categories={expense:['运费','包装','平台手续费','广告','办公','其他'],adInvoice:['普票','专票'],income:['银行转账','平台打款','其他'],receipt:['销售回款','广告回款','客户预存','其他']}
const fields=['party','day','ref','order','category','note','brand','sourceId']
const clean=value=>String(value||'').trim()
function balancesFor(records){
  const used=new Map()
  for(const r of records){
    if(r.kind==='receipt')used.set(r.sourceId,(used.get(r.sourceId)??0)+r.amount)
  }
  return record=>record.amount-(used.get(record.id)??0)
}
function validBook(rows){
  return Array.isArray(rows)&&rows.every(r=>r&&Object.hasOwn(kinds,r.kind)&&isAmount(r.amount)&&r.amount>0&&
    typeof r.id==='string'&&fields.every(k=>typeof r[k]==='string'))
}

export function draftRecord(input,records,today,id){
  const r={kind:input.kind,id,...Object.fromEntries(fields.map(k=>[k,clean(input[k])]))}
  if(!categories[r.kind]?.includes(r.category)||!r.party||!r.ref||!/^\d{4}-\d\d-\d\d$/.test(r.day)||r.day>today||
    !Number.isFinite(Date.parse(r.day))||new Date(r.day).toISOString().slice(0,10)!==r.day)throw Error('请核对日期、主体、类别和单号。')
  const raw=clean(input.amount)
  if(!/^\d{1,11}(\.\d{1,2})?$/.test(raw))throw Error('请填写正数金额，最多两位小数。')
  const [yuan,fen='']=raw.split('.')
  r.amount=Number(yuan)*100+Number(fen.padEnd(2,'0'))
  if(r.amount<=0)throw Error('金额须大于零。')
  const others=records.filter(x=>x.id!==r.id)
  if(others.some(x=>x.kind===r.kind&&x.ref.toLowerCase()===r.ref.toLowerCase()))throw Error('同类草稿已有这个单号，请检查是否重复。')
  if(r.kind==='receipt'){
    const src=others.find(x=>x.id===r.sourceId&&x.kind==='income')
    if(!src||src.party!==r.party||src.day>r.day)throw Error('请核对进款来源、付款主体和日期。')
    if(balancesFor(others)(src)<r.amount)throw Error('金额超过该笔进款的可分配额。')
    if(!r.order)throw Error('请填写应收单号或业务单号。')
  }else r.sourceId=''
  if(r.kind==='income'&&others.some(x=>x.sourceId===r.id))throw Error('该进款已关联收款草稿，请先撤销关联草稿。')
  return r
}

function Editor({draft,records,close,save,today,saving}){
  const [err,fail]=useState('')
  const [source,pick]=useState(draft.sourceId||'')
  const {kind}=draft
  const receipt=kind==='receipt',invoice=kind==='adInvoice'
  const available=useMemo(()=>records.filter(r=>r.id!==draft.id),[records,draft.id])
  const remaining=useMemo(()=>balancesFor(available),[available])
  const candidates=available.filter(r=>r.kind==='income'&&remaining(r)>0)
  const selected=candidates.find(r=>r.id===source)
  const amount=selected&&source!==draft.sourceId?remaining(selected):draft.amount??(selected&&remaining(selected))
  async function submit(e){
    e.preventDefault()
    if(saving)return
    fail('')
    try{
      const raw=Object.fromEntries(new FormData(e.currentTarget))
      await save(draftRecord({...raw,kind},records,today,draft.id||crypto.randomUUID()))
    }catch(error){fail(error.message||'草稿未保存，请重试。')}
  }
  return <Drawer className="la-drawer" title={kinds[kind]+'草稿'} subtitle="保存至系统独立账套，未过账。" onClose={close}>
    <form className="la-editor" onSubmit={submit} aria-busy={saving}>
      <fieldset disabled={saving} style={{display:'contents'}}>
      {receipt&&<label>进款来源<select required name="sourceId" value={source} onChange={e=>pick(e.target.value)}>
        <option value="">请选择进款流水</option>{candidates.map(r=><option key={r.id} value={r.id}>{r.ref} · {r.party} · 可分配 {money(remaining(r))}</option>)}
      </select></label>}
      <label>{kind==='expense'?'收款方':'付款主体'}<input key={source} required name="party" maxLength={100} readOnly={receipt} defaultValue={selected?.party||draft.party||''}/></label>
      <label>{kind==='income'?'到账日期':'业务日期'}<input type="date" required name="day" defaultValue={draft.day||today} max={today} min={selected?.day}/></label>
      <label>{kind==='income'?'进款流水号':invoice?'对账单号':kind==='expense'?'费用凭证号':'收款单号'}<input required name="ref" maxLength={80} defaultValue={draft.ref}/></label>
      <label>{invoice?'发票类型':'类别'}<select name="category" defaultValue={draft.category}>{categories[kind].map(k=><option key={k}>{k}</option>)}</select></label>
      <label>{invoice?'核准开票金额':'金额'}（元）<input key={source} name="amount" inputMode="decimal" required placeholder="0.00" defaultValue={isAmount(amount)?(amount/100).toFixed(2):''}/></label>
      {kind!=='income'&&<label>{receipt?'应收单号或业务单号':'关联业务单号（选填）'}<input name="order" required={receipt} maxLength={120} defaultValue={draft.order}/></label>}
      <label>品牌（选填）<input name="brand" maxLength={80} defaultValue={draft.brand}/></label>
      <label>备注（选填）<input name="note" maxLength={160} defaultValue={draft.note}/></label>
      {err&&<p role="alert">{err}</p>}
      <div className="la-bar"><Button onClick={close}>取消</Button><Button type="submit" kind="primary" disabled={saving}>{saving?'保存中…':'保存草稿'}</Button></div>
      </fieldset>
    </form>
  </Drawer>
}

function Posted({go,openFeature}){
  const [q,set]=useState({offset:0,q:'',settlement:''})
  const req=useRead('/api/collection-desk?'+new URLSearchParams(q),{auto:true})
  return <section className="panel la-panel">
    {heading('应收与回款流水','按应收单分页，展开查每笔凭证。已确认收款与系统草稿分列。',<Button onClick={()=>openFeature('资金报表')}>按日查收支</Button>)}
    <div className="la-bar">
      <Search placeholder="客户、品牌或应收单号" submit={term=>set({...q,q:term,offset:0})}/>
      <select value={q.settlement} aria-label="按核销情况筛选" onChange={e=>set({...q,offset:0,settlement:e.target.value})}>
        <option value="">全部状态</option><option value="partial">部分核销</option><option value="paid">已核销</option>
      </select>
    </div>
    <Read req={req}>{d=><>
      <Table cols={['应收单 / 客户','收款','退回','净收','凭证明细']} rows={d.rows.map(r=>{
        const proof=[...(r.proofs||[]),...(r.returns||[]).map(p=>({...p,amount:-p.amount}))]
        return [cell(r.bill,r.client),money(r.gross_received),money(r.returned),money(r.received),
          <details className="la-proofs"><summary>{proof.length} 笔 · {r.status}</summary>
            {proof.map(p=><p key={p.ref}>{p.paid_on} · {money(p.amount)}<small>{p.ref}{p.original?' · 退回 '+p.original:''}</small></p>)}
            <Button kind="link" onClick={()=>go({desk:'collection-desk',initialBill:'应收单号='+r.bill})}>查看应收单</Button>
          </details>]
      })} empty="当前范围暂无应收记录。"/>
      <Page {...d} set={offset=>set({...q,offset})}/>
    </>}</Read>
  </section>
}

function exportDrafts(title,rows,records){
  const refs=new Map(records.map(r=>[r.id,r.ref]))
  const header=['状态','单据类型','业务日期','往来主体','品牌','单号','类别','金额（元）','进款流水号','关联业务单号','备注']
  const data=rows.map(r=>['未过账草稿',kinds[r.kind],r.day,r.party,r.brand,r.ref,r.category,(r.amount/100).toFixed(2),
    refs.get(r.sourceId)||'',r.order,r.note])
  const quote=value=>{
    const text=String(value).replace(/[\r\n\t]/g,' ')
    return '"'+(/^\s*[=+@-]/.test(text)?"'":'')+text.replaceAll('"','""')+'"'
  }
  const csv='\uFEFF'+[header,...data].map(row=>row.map(quote).join(',')).join('\r\n')
  const url=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8'}))
  const link=document.createElement('a')
  link.href=url
  link.download=title+'-未过账.csv'
  link.click()
  setTimeout(()=>URL.revokeObjectURL(url),30000)
}

function Book({feature,session,openFeature,records,store,saving,go}){
  const lock=useRef(false)
  const [draft,edit]=useState(null)
  const [notice,say]=useState('')
  const [q,filter]=useState('')
  const [offset,jump]=useState(0)
  const [type,choose]=useState('')
  const income=useMemo(()=>records.filter(x=>x.kind==='income'),[records])
  const incomeById=useMemo(()=>new Map(income.map(r=>[r.id,r])),[income])
  const remaining=useMemo(()=>balancesFor(records),[records])
  const pool=feature==='进款池',journal=feature==='往来流水'
  const key=pool?'income':journal?type:kindsByPage[feature]
  const choices=income.filter(r=>remaining(r)>0)
  const rows=(pool?choices:records).filter(x=>(!key||x.kind===key)&&search(q,x.party,x.ref,x.order,x.brand,x.note))
  const title=key==='adInvoice'?'广告发票草稿':feature
  async function update(next,message){
    if(lock.current||saving)return
    lock.current=true
    say('')
    try{
      await store(next)
      jump(0);filter('');choose('');edit(null)
      say(message)
    }finally{lock.current=false}
  }
  function save(item){
    return update([item,...records.filter(r=>r.id!==item.id)],kinds[item.kind]+' '+item.ref+(session.full_suite?' 已保存至当前账套。':' 已保存至本机。'))
  }
  async function remove(item){
    if(lock.current||saving||!window.confirm('从系统独立账套撤销草稿 '+item.ref+'？'))return
    try{await update(records.filter(r=>r.id!==item.id),'已撤销草稿。')}
    catch(e){say(e.message||'撤销失败，请重试。')}
  }
  const hint='草稿保存在系统独立账套，关闭页面后仍可查看。未过账，不核销、不开票，也不回写吉客云。'
  const take=r=>edit({kind:'receipt',sourceId:r.id})
  const create=key==='receipt'&&!choices.length?'income':key
  return <>
    {key==='adInvoice'&&!journal&&<Advertising edit={edit} go={go} saving={saving}/>}
    {journal&&<Posted go={go} openFeature={openFeature}/>}
    <section className="panel la-panel">
      {heading(title,hint,journal?<Button onClick={()=>openFeature('进款池')}>进款池</Button>:
        <Button kind="primary" disabled={saving} onClick={()=>edit({kind:create})}>{create!==key?'先登记进款':'新建'+kinds[key]}</Button>)}
      {(pool||key==='income'||key==='receipt')&&!journal&&<>
        <Metrics items={[['进款草稿合计',money(sum(income.map(r=>r.amount)))],['已分配至收款草稿',money(sum(income.map(r=>r.amount-remaining(r))))],
          ['剩余可分配',money(sum(income.map(r=>remaining(r))))]]}/>
        <div className="la-bar">{['进款池','进款单','收款单'].filter(v=>v!==feature).map(v=><Button key={v} onClick={()=>openFeature(v)}>{v}</Button>)}
          <Button kind="link" onClick={()=>desk(go,'unpaid')}>去核销应收</Button></div>
      </>}
      <div className="la-bar">
        <input type="search" aria-label="筛选草稿" placeholder="查主体、单号、品牌、备注" value={q} onChange={e=>{filter(e.target.value);jump(0)}}/>
        {journal&&<select aria-label="单据类别" value={type} onChange={e=>{choose(e.target.value);jump(0)}}>
          <option value="">全部单据</option>{Object.entries(kinds).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select>}
        <span>{rows.length} 笔{key?' · '+money(sum(rows.map(r=>pool?remaining(r):r.amount))):' · 进款与收款关联展示，不重复汇总'}</span>
        {!pool&&rows.length>0&&<Button kind="link" onClick={()=>exportDrafts(title,rows,records)}>导出筛选草稿</Button>}
      </div>
      {notice&&<p className="la-note" role="status">{notice}</p>}
      <Table cols={['单号 / 日期','主体 / 品牌','类型 / 分类','草稿金额','关联或余额','操作']}
        empty={q?'没有符合筛选的草稿。':pool?'暂无待分配进款。登记流水后，可分笔生成收款单。':key==='receipt'?'先登记进款，再按应收单号分配到账金额。':'尚无'+title+'记录。'}
        rows={rows.slice(offset,offset+25).map(r=>{
          const source=incomeById.get(r.sourceId)
          const locked=r.kind==='income'&&remaining(r)<r.amount
          return [cell(r.ref,r.day),cell(r.party,r.brand),cell(kinds[r.kind],r.category),money(r.amount),
            r.kind==='income'?'可分配 '+money(remaining(r)):cell(r.order||r.note,source?.ref||r.note),
            <div className="la-actions">
              {r.kind==='income'&&remaining(r)>0&&<Button kind="soft" disabled={saving} onClick={()=>take(r)}>认领收款</Button>}
              {locked?<Button kind="link" onClick={()=>openFeature('收款单')}>查看收款</Button>:<>
                <Button kind="link" disabled={saving} onClick={()=>edit(r)}>编辑</Button><Button kind="link" disabled={saving} onClick={()=>remove(r)}>撤销</Button></>}
            </div>]
        })}/>
      <Page offset={offset} total={rows.length} set={jump}/>
      {draft&&<Editor draft={draft} records={records} close={()=>{if(!saving&&!lock.current)edit(null)}} saving={saving} save={save} today={session.today}/>}
    </section>
    {!journal&&key==='receipt'&&<Posted go={go} openFeature={openFeature}/>}
  </>
}

function Ledger(props){
  const {rows:records,save:store,loading,error,saving}=useLocalBook('accounts')
  if(loading)return <p role="status">正在读取系统财务草稿…</p>
  if(error||!validBook(records))return <p role="alert">系统财务草稿读取失败，已暂停编辑。请重新打开该模块再试。</p>
  return props.feature==='利润报表'?<Profit {...props} records={records}/>:
    <Book {...props} records={records} store={store} saving={saving}/>
}

function Screen(props){
  const {session,feature,go}=props
  if(feature==='订单对账')return <Match {...props}/>
  if(feature==='财务结算')return <Settlements {...props}/>
  if(feature==='应收报告')return <AR {...props}/>
  if(feature==='业绩报表')return <SalesPerformance session={session} openDesk={(desk,options)=>go({desk,...options})}/>
  if(Object.hasOwn(kindsByPage,feature)||['进款池','往来流水','利润报表'].includes(feature))return <Ledger {...props}/>
  return <Button onClick={()=>props.openFeature('订单对账')}>返回订单对账</Button>
}

export default function LocalAccounts({feature,openFeature,go,data}){
  const session=data?.session
  if(session?.role!=='admin'||(!session.full_suite&&session.localContext!=='acceptance')||session.ad_scoped||session.modules!=null)return <p role="alert">仅限系统验收管理员查看。</p>
  return <div className="la-root"><Screen key={session.username+':'+feature} {...{session,feature,openFeature,go}}/></div>
}
