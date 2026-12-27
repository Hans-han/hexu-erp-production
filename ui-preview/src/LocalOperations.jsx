import {AuditTag} from './OrderSource.jsx'
import DateRange from './DateRange.jsx'
import React,{useEffect,useState} from 'react'
import {Button,Drawer,Tag,money,number} from './ui.jsx'
import {useRead} from './liveApi.js'
import {useLocalBook} from './localBook.js'
import InventoryOperations from './InventoryOperations.jsx'
import {OrderFields,RulePreview,TaskList} from './OrderWork.jsx'
import {actions,isPlan,personalRecord,ruleFilters,sameRule,applies} from './localOrderFlow.js'
import './localOperations.css'

const delegated=['绑定产品辅料管理','补货建议','全平台补货建议','售后订单']
const featureHelp={
  产品管理:'按商品档案查创建时间，缺失时可在本页补录。',
  平台订单:'按吉客云订单去重，合并订单可展开查各商品的网店单号。',
  订单管理:'按双单号、商品或仓库核对订单。差异和跟进保存在当前账套。',
  自发货管理:'按订单核对发货方式并登记备货进度。此处列出候选单，不推断发货方式。',
  订单标发:'核对审核结果、物流状态、承运商和运单号。仅保存账套凭据，不通知平台。',
  订单规则:'先选状态或仓库，再保存条件并试算。确认后可为命中订单生成个人待办。',
  运营计划:'新增计划自动进入运营待办。也可从下方选择订单安排跟进。',
  运营待办:'个人跟进和原单分开显示。完成跟进不会更改吉客云审核或发货状态。',
}
const endpoint=params=>'/api/local-operations?'+new URLSearchParams(params)
const show=v=>v==null||v===''?'未提供':v
const when=v=>v?v.replace('T',' ').slice(0,16):'未提供'
const amount=v=>Number.isSafeInteger(v)?money(v):'未提供'
const choices=options=>options.map(v=><option key={v} value={v}>{v}</option>)
const LIMIT=50
function Pager({offset,total,jump}){
  return total>LIMIT?<div className="row">
    <Button disabled={!offset} onClick={()=>jump(offset-LIMIT)}>上一页</Button>
    <small>{1+offset/LIMIT} / {Math.ceil(total/LIMIT)} 页</small>
    <Button disabled={offset+LIMIT>=total} onClick={()=>jump(offset+LIMIT)}>下一页</Button>
  </div>:null
}

function Editor({feature,row,prior,save,close,go,drafts,locked,saving,problem,stale}){
  const product=feature==='产品管理'
  const original=row?.order_no||row?.sku||prior?.order_no
  const saved=prior||drafts.find(d=>d.feature===feature&&!d.rule_id&&(d.code===String(row?.key)||
    (row?.order_no&&d.order_no===row.order_no&&!isPlan(feature))))
  const match=prior||(saved&&applies(saved,row)?saved:null)
  return <Drawer title={feature+' · '+(prior?'编辑':row?'明细':'新增')} subtitle={original} className="lop-editor" canLeave={()=>!saving} onClose={close}
    footer={<><Button disabled={saving} onClick={close}>返回列表</Button>{original&&go&&<Button kind="soft" disabled={saving} onClick={()=>go({page:'trade',view:product?'stock':'orders',q:original})}>{product?'查库存':'查看销售单'}</Button>}
    {row?.order_no&&go&&<Button disabled={saving} onClick={()=>go({page:'trade',view:'wms',q:row.order_no})}>查物流</Button>}</>}>
    {row&&(product?<><h3>{row.goods_name} {row.spec}</h3>
      <p>条码 {show(row.barcode)} · 创建时间 {when(row.created_at)}</p>
      {row.parts.map((p,i)=><div className="between lop-part" key={i}>{p.warehouse}<b>可用 {number(p.available)} {row.unit}</b></div>)}
    </>:<>
      <h3>{show(row.status)} · {row.order_no}</h3>
      <p>网店订单号 {show(row.web_order_no)} · 客户 {show(row.client)}</p>
      <p>{show(row.warehouse)} · {show(row.logistics_status)} · {row.audit_status}</p>
      <p>快递 {show(row.carrier)} · 单号 {show(row.tracking_no)} {row.logistics_evidence==='historical'?'（历史凭据）':''}</p>
        {row.platform_after&&<section className="lop-explain" aria-label="平台售后">
          <b>{row.platform_after.state==='identified'?'平台售后 · '+row.platform_after.case_count+' 笔':row.platform_after.state==='not_connected'?'平台售后未同步':'平台售后范围待核对'}</b>
          {row.platform_after.cases.map(c=><p key={c.key}>{c.case_id} · {c.goods_name} · {c.status} · 平台报告金额 {amount(c.refund)}</p>)}
          {row.platform_after.case_count>row.platform_after.cases.length&&<small>其余请在售后订单中按单号查询。</small>}
        </section>}
        {row.items.map(i=><div className="lop-part" key={i.line_id}>
          <b>{i.goods_name} {i.spec} × {i.qty}</b>
          <div className="sub">{i.sku} · 网店 {show(i.web_order_no)} · {show(i.source_platform)} · {amount(i.sale_cents)}</div>
        </div>)}
    </>)}
    {saved&&!match&&<p className="live-warn">原单内容已变更，请重新核对后保存。</p>}
    {problem&&<p role="alert" className="live-warn">{problem}</p>}
    {feature!=='订单规则'&&<>
    <fieldset disabled={locked} style={{border:0,padding:0,margin:0,minWidth:0}}>
      <form className="lop-fields" onSubmit={e=>{
        e.preventDefault()
        if(locked)return
        const form=Object.fromEntries(new FormData(e.currentTarget))
        if(isPlan(feature))form.title=form.title.trim()||form.action
        if(form.note!=null)form.note=form.note.trim()
        if(form.evidence!=null)form.evidence=form.evidence.trim()
        if(form.review==='发现差异'&&!form.note)return
        save({...form,action:form.action||'补录创建时间'},feature,prior||match||saved)
      }}>
        {product?<><label>产品创建时间（手工校对）<input required type="datetime-local" name="created" defaultValue={match?.created||row.created_at?.replace(' ','T').slice(0,16)}/></label>
         <Button kind="primary" type="submit">保存草稿</Button></>:<OrderFields {...{feature,row,match,stale}}/>}
      </form>
    </fieldset>
    <p className="sub" role="status">{saving?'正在保存…':'记录仅在当前账号和账套保存，不会提交给平台。'}</p></>}
  </Drawer>
}

function Workspace({feature,openFeature,go,lookup}){
  const product=feature==='产品管理'
  const plan=isPlan(feature)
  const rules=feature==='订单规则'
  const ship=feature==='订单标发'||feature==='自发货管理'
  const {rows:drafts,save:store,loading:reading,error:loadError,saving}=useLocalBook('operations')
  const locked=!!(reading||loadError||saving)
  const writing=React.useRef(false)
  const [warning,warn]=useState(''),[notice,notify]=useState('')
  const problem=loadError?'当前账套读取失败，暂时无法保存。请刷新页面重试。'+(loadError.message||String(loadError)):warning
  const [editing,edit]=useState(null)
  function begin(row,kind=feature,prior){warn('');notify('');edit(row||prior?{row,kind,prior}:null)}
  const [q,type]=useState(lookup?.query||'')
  const [filters,select]=useState(()=>({query:q,status:'',warehouse:'',offset:0,
    ...(lookup?{order_from:lookup.order_from,order_to:lookup.order_to}:{})}))
  const [action,choose]=useState(actions[0])
  const [preview,trial]=useState('')
  const [list,toggle]=useState(plan||rules)
  const {data:d,loading,error,retry}=useRead(endpoint({feature,...filters,limit:LIMIT}),{paused:!!editing,auto:true})
  const {offset,query,status,warehouse}=filters
  const missing=filters.created_missing==='1'
  const filtered=!!(status||warehouse||query||q||missing||filters.created_from||filters.created_to||filters.order_from||filters.order_to||filters.candidate)
  const summary=d?.summary||{}
  const visible=drafts.filter(v=>plan?isPlan(v.feature):v.feature===feature)
  const rule=rules&&visible.find(v=>v.id===preview)
  const anchor=React.useRef()
  function change(values){trial('');notify('');select(prev=>({...prev,offset:0,...values}))}
  async function record(next,message='已保存至当前账套'){
    if(locked||writing.current)return false
    if(next.length>2000){warn('当前账号的运营记录已达容量限制，请先整理历史记录。');return false}
    writing.current=true
    warn('');notify('')
    try{await store(next);notify(message);return true}
    catch(err){warn(err?.message||'本次更改未保存，请重试。');return false}
    finally{writing.current=false}
  }
  async function save(values,kind=feature,prior){
    const draft=personalRecord(kind,editing?.row?.key!=null?editing.row:null,values,prior)
    if(kind==='订单规则'&&visible.some(item=>sameRule(item,draft))){warn('已有相同规则，请直接试算。');return}
    const next=[draft,...drafts.filter(v=>v.id!==draft.id)]
    if(await record(next,isPlan(kind)?'已加入个人跟进，可在运营待办查看。':'已保存至当前账套')){
      edit(null)
      if(kind===feature&&!rules)toggle(true)
      if(kind==='订单规则')trial(draft.id)
    }
  }
  const jump=offset=>{select(prev=>({...prev,offset}));anchor.current?.scrollIntoView({block:'start'})}
  useEffect(()=>{if(d&&offset&&offset>=d.total)jump(Math.max(0,Math.ceil(d.total/LIMIT)-1)*LIMIT)},[d,offset])
  const headers=product?['产品 / SKU','条码 / 规格','创建时间','仓库','可用量']:
    ['销售单 / 网店单','平台 / 仓库','商品 / 数量','订单状态',ship?'运单信息':'商品金额']
  const workTask=feature==='订单管理'||feature==='自发货管理'||feature==='订单标发'
  return <section className="panel lop-root" ref={anchor}>
    <div className="panel-head">
      <div><h2>{feature}</h2><p className="sub">{featureHelp[feature]}</p></div>
      <div className="row">
        {plan&&<Button kind="primary" disabled={locked} onClick={()=>begin({})}>新增计划</Button>}
        {product&&openFeature&&<Button onClick={()=>openFeature('绑定产品辅料管理')}>绑定辅料</Button>}
        {reading?<small role="status">正在读取当前账套…</small>:!loadError&&<Button aria-expanded={list} onClick={()=>toggle(!list)}>{list?'收起':'查看'}个人记录 · {visible.length}</Button>}
      </div>
    </div>
    {problem&&!editing&&<div role="alert" className="live-warn">{problem}</div>}
    {notice&&<div className="lop-feedback" role="status">{notice}
      {openFeature&&!product&&feature!=='运营待办'&&<Button kind="link" onClick={()=>openFeature('运营待办')}>运营待办</Button>}</div>}
    {list&&!reading&&!loadError&&<div className="lop-drafts" aria-busy={saving}>
      {plan?<TaskList rows={visible} {...{record,drafts,locked,go}} edit={item=>begin(null,item.feature,item)}/>:<>
      {!visible.length&&<p className="sub">暂无个人记录。</p>}
      {visible.map(d=><div className="between lop-part" key={d.id}>
        <div style={{flex:'1 1 240px',minWidth:0}}>
          <Tag>{d.review||d.action}</Tag>{' '}<b>{d.goods_name}</b>
          <div className="sub">{[d.status,d.warehouse,d.order_from&&d.order_from+' 至 '+d.order_to,d.created?.replace('T',' '),
            d.sku,d.order_no&&'销售单 '+d.order_no,d.note,d.evidence&&'账套凭据 '+d.evidence].filter(Boolean).join(' · ')}</div>
        </div>
        <div className="row">{rules&&<Button kind="link" onClick={()=>{type('');change({query:'',...ruleFilters(d)});choose(d.action);trial(d.id)}}>试算匹配</Button>}
          {d.order_no&&go&&<Button kind="link" onClick={()=>go({page:'trade',view:'orders',q:d.order_no})}>查看销售单</Button>}
          <Button disabled={locked} kind="link" onClick={()=>record(drafts.filter(v=>v.id!==d.id),'已移除个人记录')}>移除</Button></div>
      </div>)}</>}
    </div>}
    {plan&&<h3 className="lop-queue">{feature==='运营待办'?'待跟进原单':'从订单安排跟进'}</h3>}
    <form className="lop-filters" onSubmit={e=>{e.preventDefault();change({query:q.trim()})}}>
      <input type="search" aria-label="查询关键词" maxLength={120} value={q} onChange={e=>{type(e.target.value);trial('')}}
        placeholder={product?'名称、SKU 或条码':'双单号、客户、SKU、快递或平台'}/>
      <select aria-label="筛选状态" value={status} onChange={e=>change({status:e.target.value})}>
        <option value="">全部状态</option>
        {status&&!Object.hasOwn(d?.statuses||{},status)&&<option value={status}>{status}（0）</option>}
        {Object.entries(d?.statuses||{}).map(([k,n])=><option key={k} value={k}>{k}（{number(n)}）</option>)}
      </select>
      <select aria-label="筛选仓库" value={warehouse} onChange={e=>change({warehouse:e.target.value})}>
        <option value="">全部仓库</option>{choices(d?.warehouses||[])}
      </select>
      {feature==='产品管理'&&<div className="lop-dates">
        <DateRange label="创建时间" start={filters.created_from} end={filters.created_to} disabled={missing}
          onApply={(created_from,created_to)=>change({created_from,created_to})}/>
        <label><input type="checkbox" checked={missing} onChange={e=>change({created_missing:e.target.checked?'1':'0',created_from:'',created_to:''})}/>仅看未提供</label>
        {d&&summary.undated!=null&&<small>全部商品 · 有创建时间 {number(summary.dated)}，未提供 {number(summary.undated)}</small>}
      </div>}
      {!product&&<DateRange label="下单日期" start={filters.order_from} end={filters.order_to} onApply={(order_from,order_to)=>change({order_from,order_to})}/>}
      {feature==='订单标发'&&<Button kind={filters.candidate?'soft':'plain'} aria-pressed={!!filters.candidate} onClick={()=>change({candidate:filters.candidate?'':'1'})}>仅可预检</Button>}
      <Button type="submit" kind="primary">查询</Button>
      {filtered&&<Button kind="link" onClick={()=>{type('');trial('');select({query:'',status:'',warehouse:'',offset:0})}}>重置筛选</Button>}
    </form>
    {rules&&<div className="row lop-rule">
      <span>{status||'全部状态'} · {warehouse||'全部仓库'} →</span>
      <select aria-label="规则动作" value={action} onChange={e=>{choose(e.target.value);trial('')}}>{choices(actions)}</select>
      <Button kind="soft" disabled={locked||loading||!d||!!query||!!q||(!warehouse&&!status)} onClick={()=>save({...ruleFilters(filters),action})}>保存筛选为规则</Button>
      <small>至少选择状态或仓库。规则不包含搜索词。</small>
    </div>}
    {rule&&d&&!loading&&!error&&<RulePreview key={rule.id} {...{rule,drafts,locked}} data={d} clear={()=>trial('')}
      generate={tasks=>record([...tasks,...drafts],'已生成 '+tasks.length+' 条运营待办')}/>}
    {loading?<p className="empty" role="status">正在查询…</p>:error||!d?<p role="alert" className="empty">{error} <Button onClick={retry}>重试</Button></p>:
      d.state==='unconfigured'?<div className="empty" role="status">
        {product?'未取得吉客云商品和库存快照，请检查库存采集。':'未取得吉客云订单快照，请检查销售单采集。'}
        <Button kind="link" onClick={()=>go({page:'trade',view:product?'stock':'orders'})}>{product?'查库存来源':'查销售单来源'}</Button>
      </div>:<>
      {!product&&summary.coverage&&<p className="lop-explain">吉客云订单已采 {summary.coverage.days} / {summary.coverage.expected} 天 · 数据截至 {when(d.coverage_end)}
        {!summary.coverage.archive&&' · 归档待核'}{ship&&d.state==='stale'&&' · 快照已过期，仅供核对'}</p>}
      <div className="between lop-count"><span role="status">{number(d.total)} {product?'项':'单'}
        {!product&&summary.start&&summary.end&&<small>　吉客云 {summary.start.slice(0,10)} 至 {summary.end.slice(0,10)}</small>}
        <small>{d.observed_at?'　'+(d.state==='stale'?'历史快照':'账套快照')+' '+when(d.observed_at):'　系统账本'}</small></span>
        <Pager {...{offset,total:d.total,jump}}/></div>
      {!d.rows.length?<div className="empty" role="status">
        {filtered?'没有匹配项，请调整筛选。':product?'当前吉客云库存快照未列出商品，请核对仓库与采集范围。':'当前吉客云订单范围没有可处理记录，请核对原单状态。'}
        {!filtered&&<Button kind="link" onClick={()=>go({page:'trade',view:product?'stock':'orders'})}>{product?'查看吉客云库存':'查看吉客云销售单'}</Button>}
      </div>:
      <div className="table-wrap"><table aria-label={feature+'列表'}><thead><tr>{headers.map(k=><th key={k}>{k}</th>)}<th>操作</th></tr></thead>
        <tbody>{d.rows.map(r=>{
          const saved=visible.find(v=>v.code===String(r.key)||(!plan&&r.order_no&&v.order_no===r.order_no))
          const order=<td><b>{r.order_no}</b><div className="sub">网店 {show(r.web_order_no)}</div><div className="sub">{r.client}</div></td>
          return <tr key={r.key}>
            {product?<><td><b>{r.goods_name}</b><div className="sub">{r.sku} · {r.spec}</div></td>
              <td>{show(r.barcode)}<div className="sub">{show(r.spec)}</div></td>
              <td>{saved?.created?when(saved.created)+'（草稿）':when(r.created_at)}</td>
              <td>{r.warehouses.length>1?r.warehouses.length+' 个仓库':show(r.warehouses[0])}</td>
              <td>{number(r.available)} {r.unit}</td></>:
            <>{order}<td>{show(r.platform)}<div className="sub">{show(r.warehouse)}</div></td>
              <td>{r.items[0]?.goods_name}<div className="sub">{r.items.length} 行 · 共 {r.qty} 件</div></td>
              <td>{r.status!==r.audit_status&&<Tag>{r.status}</Tag>}<div className="sub">审核 <AuditTag value={r.audit_status}/></div><div className="sub">{when(r.ordered_at)}</div>
                {r.platform_after?.case_count>0&&<Tag tone="amber">平台售后 {number(r.platform_after.case_count)} 笔</Tag>}</td>
              <td>{ship?<>{show(r.carrier)}<div className="sub">{show(r.tracking_no)}</div>{feature==='订单标发'&&<Tag tone={r.candidate?'green':'gray'}>{r.candidate?'可预检':'待核实'}</Tag>}</>:amount(r.sale)}</td></>}
            <td>{saved&&<div className="sub">{!applies(saved,r)?'原单已变，待核':saved.done?'已完成':saved.review||saved.action}</div>}
              <Button disabled={!!(reading||saving)} kind="link" onClick={()=>begin(r)}>{plan?'安排跟进':feature==='订单标发'?'预检':'查看明细'}</Button>
              {workTask&&<Button kind="link" disabled={locked} onClick={()=>begin(r,'运营计划')}>安排跟进</Button>}</td>
          </tr>
        })}</tbody>
      </table></div>}
      {d.total>LIMIT&&<div className="lop-footer"><Pager {...{offset,total:d.total,jump}}/></div>}
    </>}
    {editing&&<Editor {...{save,go,drafts,locked,saving,problem}} feature={editing.kind} prior={editing.prior} stale={d?.state!=='ready'} row={editing.row?.key!=null?editing.row:null} close={()=>{if(!writing.current)begin(null)}}/>}
  </section>
}

export default function LocalOperations({feature,openFeature,go,data}){
  const scope=data?.preferenceScope||data?.session?.preferenceScope||'tab'
  const View=delegated.includes(feature)?InventoryOperations:Workspace
  return <View key={feature+scope} {...{feature,openFeature,go}} lookup={data?.lookup}/>
}
