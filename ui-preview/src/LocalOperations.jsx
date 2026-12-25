import {AuditTag} from './OrderSource.jsx'
import DateRange from './DateRange.jsx'
import React,{useEffect,useState} from 'react'
import {Button,Drawer,Tag,money,number} from './ui.jsx'
import {useRead} from './liveApi.js'
import {useLocalBook} from './localBook.js'
import './localOperations.css'

const stock=['产品管理','绑定产品辅料管理','补货建议','全平台补货建议']
const actions=['核对订单','检查库存','跟进售后','核对物流','核对平台']
const featureHelp={
  产品管理:'创建时间仅取商品档案，缺失时可在本页补录草稿。',
  绑定产品辅料管理:'选主商品，再从库存选辅料，填写每件用量。',
  平台订单:'按吉客云订单去重，合并订单可展开查各商品的网店单号。',
  售后订单:'查看从销售单登记的售后工单。订单取消不等于发生退款或退货。',
  订单管理:'订单金额按商品行汇总，原单只读。',
  自发货管理:'列出未完结订单。发货方式需人工核对，仅做备货记录。',
  订单标发:'只做标发前检查。需已审核、待发货、有承运商及运单号。不会通知平台。',
  订单规则:'按状态与仓库试算命中订单，规则仅保存在自己的当前账套，不自动执行。',
  运营计划:'可安排独立计划，也可从下方订单建立跟进事项。',
  运营待办:'汇集待审核、待复核、待发货及物流异常订单。完成系统内待办不会改变原单。',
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

function Material({row,save}){
  const [q,type]=useState(''),[query,search]=useState('')
  useEffect(()=>{const t=setTimeout(()=>search(q.trim()),250);return()=>clearTimeout(t)},[q])
  const {data,loading,error}=useRead(endpoint({feature:'产品管理',query,limit:30}))
  const options=(data?.rows||[]).filter(x=>x.key!==row.key&&x.sku)
  return <form className="lop-fields" onSubmit={e=>{
    e.preventDefault()
    const fields=new FormData(e.currentTarget)
    const item=options.find(x=>x.key===fields.get('material'))
    if(item&&query===q.trim())save({action:'辅料',material:String(item.key),material_name:[item.goods_name,item.sku].filter(Boolean).join(' · '),qty:+fields.get('qty')})
  }}>
    <label>搜索辅料<input type="search" placeholder="商品名、条码或 SKU" maxLength={120} value={q} onChange={e=>type(e.target.value)}/></label>
    <label>辅料规格<select required name="material" key={query} defaultValue="">
      <option value="">{loading?'搜索中…':error?'读取失败':!options.length?'暂无可选商品':'选择辅料'}</option>
      {options.map(x=><option key={x.key} value={x.key}>{x.sku} · {x.goods_name} {x.spec}</option>)}
    </select></label>
    <label>每件用量<input type="number" name="qty" min=".001" max="999999" step=".001" required defaultValue="1"/></label>
    <Button type="submit" kind="primary" disabled={!options.length||query!==q.trim()}>保存绑定草稿</Button>
  </form>
}

function Editor({feature,row,save,close,go,drafts,locked,saving,problem}){
  const product=stock.includes(feature)
  const plan=feature.startsWith('运营')
  const mark=feature==='订单标发'
  const replenish=feature.endsWith('补货建议')
  const original=row?.order_no||row?.sku
  const code=row?String(row.key):null
  const [confirm,setConfirm]=useState(false)
  const match=drafts.find(d=>d.code===code&&d.feature===feature)
  const options=feature==='自发货管理'?['待核对发货方式','自发货备货','转仓库核对']:actions
  return <Drawer title={feature+' · '+(row?'明细':'新增')} subtitle={original} className="lop-editor" canLeave={()=>!saving} onClose={close}
    footer={<><Button disabled={saving} onClick={close}>返回列表</Button>{original&&go&&<Button kind="soft" disabled={saving} onClick={()=>go({page:'trade',view:product?'stock':'orders',q:original})}>{product?'查库存':'查看销售单'}</Button>}</>}>
    {row&&(product?<><h3>{row.goods_name} {row.spec}</h3>
      <p>条码 {show(row.barcode)} · 创建时间 {when(row.created_at)}</p>
      {row.parts.map((p,i)=><div className="between lop-part" key={i}>{p.warehouse}<b>可用 {number(p.available)} {row.unit}</b></div>)}
      {replenish&&<><p>{row.suggested==null?row.status:'目标库存 '+number(row.target)+' · 建议补货 '+number(row.suggested)}</p>
        <p className="sub">采购交期 {show(row.lead_days)} 天 · 未占用待发 {show(row.pending)} · 交期内在途 {show(row.on_time)} · 超交期在途 {show(row.later)}</p></>}
    </>:<>
      <h3>{show(row.status)} · {row.order_no}</h3>
      <p>网店订单号 {show(row.web_order_no)}</p>
      {row.kind?<p>{row.kind} · {row.goods_name||'商品关联待核'}{row.qty!=null&&' × '+row.qty} · {row.source==='jackyun_platform'?'平台报告金额':'登记退款金额'} {amount(row.refund)}{row.case_id&&' · 售后单 '+row.case_id}</p>:<>
        <p>{show(row.warehouse)} · {show(row.logistics_status)} · {row.audit_status}</p>
        <p>快递 {show(row.carrier)} · 单号 {show(row.tracking_no)}</p>
        {row.platform_after&&<section className="lop-explain" aria-label="平台售后">
          <b>{row.platform_after.state==='identified'?'平台售后 · '+row.platform_after.case_count+' 笔':row.platform_after.state==='not_connected'?'平台售后未同步':'平台售后范围待核对'}</b>
          {row.platform_after.cases.map(c=><p key={c.key}>{c.case_id} · {c.goods_name} · {c.status} · 平台报告金额 {amount(c.refund)}</p>)}
          {row.platform_after.case_count>row.platform_after.cases.length&&<small>其余请在售后订单中按单号查询。</small>}
        </section>}
        {row.items.map(i=><div className="lop-part" key={i.line_id}>
          <b>{i.goods_name} {i.spec} × {i.qty}</b>
          <div className="sub">{i.sku} · 网店 {show(i.web_order_no)} · {show(i.source_platform)} · {amount(i.sale_cents)}</div>
        </div>)}
      </>}
    </>)}
    {problem&&<p role="alert" className="live-warn">{problem}</p>}
    {row?.source==='jackyun_platform'?<p className="sub">快照只读。请核对平台、支付及财务凭证；不会入账、退款或红冲。</p>:<>
    <fieldset disabled={locked} style={{border:0,padding:0,margin:0,minWidth:0}}>
    {feature==='订单规则'?null:feature==='绑定产品辅料管理'?<Material row={row} save={save}/>:<form className="lop-fields" onSubmit={e=>{
      e.preventDefault()
      const form=Object.fromEntries(new FormData(e.currentTarget))
      if(locked||mark&&!confirm)return
      if(form.qty!=null)form.qty=Number(form.qty)
      if(plan)form.title=form.title.trim()||form.action
      save({...form,action:form.action||(mark?'标发检查':feature==='产品管理'?'补录创建时间':'补货')})
    }}>
      {feature==='产品管理'?<label>产品创建时间（手工校对）<input required type="datetime-local" name="created" defaultValue={match?.created||row.created_at?.replace(' ','T').slice(0,16)}/></label>:
        replenish?<label>{row.suggested==null?'手工填写计划补货量（不由系统建议）':'计划补货量'}<input required type="number" min="1" max="999999" step="1" name="qty" defaultValue={match?.qty||row.suggested||''}/></label>:
        mark?<><p>{row.candidate?'审核、发货状态及运单字段已齐，仍需核对平台记录。':'资料或状态未满足标发条件，只能登记复核。'}</p>
          <label className="row"><input required type="checkbox" checked={confirm} onChange={e=>setConfirm(e.target.checked)}/>我已查看订单与运单信息</label>
          <input type="hidden" name="action" value={row.candidate?'标发预检完成':'标发待复核'}/></>:
        <label>处理事项<select name="action" defaultValue={match?.action}>{choices(options)}</select></label>}
      {plan&&<><label>计划标题<input name="title" maxLength={80} defaultValue={match?.title||''} placeholder="如核对活动商品库存，请勿填写收件信息"/></label>
        <label>计划日期<input type="date" name="day" required defaultValue={match?.day}/></label>
        <label>优先级<select name="priority" defaultValue={match?.priority}>{choices(['常规','优先','紧急'])}</select></label></>}
      <Button kind="primary" type="submit">{mark?'保存预检记录':plan?'保存系统内计划':'保存草稿'}</Button>
    </form>}
    </fieldset>
    <p className="sub" role="status">{saving?'正在保存…':'记录保存在当前账号的当前账套，关闭后可继续处理。不会提交给平台。'}</p></>}
  </Drawer>
}

function Workspace({feature,openFeature,go}){
  const product=stock.includes(feature)
  const replenish=feature.endsWith('补货建议')
  const after=feature==='售后订单'
  const plan=feature.startsWith('运营')
  const rules=feature==='订单规则'
  const ship=feature==='订单标发'||feature==='自发货管理'
  const {rows:drafts,save:store,loading:reading,error:loadError,saving}=useLocalBook('operations')
  const locked=!!(reading||loadError||saving)
  const writing=React.useRef(false)
  const [warning,warn]=useState('')
  const problem=loadError?'当前账套读取失败，暂时无法保存。请刷新页面重试。'+(loadError.message||String(loadError)):warning
  const [editing,edit]=useState(null)
  function begin(row){warn('');edit(row)}
  const [q,type]=useState('')
  const [filters,select]=useState({query:'',status:'',warehouse:'',offset:0,days:7,floor:0})
  const [action,choose]=useState(actions[0])
  const [list,toggle]=useState(plan||rules)
  const {data:d,loading,error,retry}=useRead(endpoint({feature,...filters,limit:LIMIT}),{paused:!!editing,auto:true})
  const {offset,query,status,warehouse}=filters
  const missing=filters.created_missing==='1'
  const filtered=!!(status||warehouse||query||q||missing||filters.created_from||filters.created_to)
  const summary=d?.summary||{}
  const visible=drafts.filter(v=>plan?v.feature?.startsWith('运营'):v.feature===feature)
  const anchor=React.useRef()
  function change(values){select(prev=>({...prev,offset:0,...values}))}
  async function record(next){
    if(locked||writing.current)return false
    writing.current=true
    warn('')
    try{await store(next);return true}
    catch(err){warn(err?.message||'本次更改未保存，请重试。');return false}
    finally{writing.current=false}
  }
  async function save(values){
    const code=String(editing?.key??Date.now())
    const id=feature+'-'+code+'-'+(values.material||'')
    const goods=editing?.goods_name||editing?.items?.[0]?.goods_name
    const draft={id,feature,code,...values}
    if(goods)draft.goods_name=String(goods)
    if(editing?.sku)draft.sku=String(editing.sku)
    if(!product&&editing?.order_no)draft.order_no=String(editing.order_no)
    if(replenish&&editing?.warehouses?.length===1)draft.warehouse=editing.warehouses[0]
    if(await record([draft,...drafts.filter(d=>d.id!==id)])){edit(null);toggle(true)}
  }
  const jump=offset=>{change({offset});anchor.current?.scrollIntoView({block:'start'})}
  useEffect(()=>{if(d&&offset&&offset>=d.total)change({offset:Math.max(0,Math.ceil(d.total/LIMIT)-1)*LIMIT})},[d,offset])
  const headers=product?(replenish?['产品 / SKU','仓库','可用','已完成销量','未占用待发','交期内在途','采购交期','目标库存','建议补货']:['产品 / SKU','条码 / 规格','创建时间','仓库','可用量']):
    after?['销售单 / 网店单','商品','工单日期','类型','登记退款金额','状态']:['销售单 / 网店单','平台 / 仓库','商品 / 数量','订单状态',ship?'运单信息':'商品金额']
  return <section className="panel lop-root" ref={anchor}>
    <div className="panel-head">
      <div><h2>{feature}</h2><p className="sub">{featureHelp[feature]||(feature==='补货建议'?'按同仓同 SKU 测算。':'合并各平台需求，仍按仓计算，不用其他仓抵扣。')}</p></div>
      <div className="row">
        {plan&&<Button kind="primary" disabled={locked} onClick={()=>begin({})}>新增计划</Button>}
        {feature==='产品管理'&&openFeature&&<Button onClick={()=>openFeature('绑定产品辅料管理')}>绑定辅料</Button>}
        {after&&go&&<Button onClick={()=>go({page:'trade',view:'orders'})}>从销售单登记售后</Button>}
        {reading?<small role="status">正在读取当前账套…</small>:!loadError&&<Button aria-expanded={list} onClick={()=>toggle(!list)}>{list?'收起':'查看'}系统内记录 · {visible.length}</Button>}
      </div>
    </div>
    {problem&&!editing&&<div role="alert" className="live-warn">{problem}</div>}
    {list&&!reading&&!loadError&&<div className="lop-drafts" aria-busy={saving}>
      <small>{saving?'正在保存…':'当前账号的系统记录 · 关闭后保留，不改动吉客云、库存或发货状态。'}</small>
      {!visible.length&&<p className="sub">暂无系统内记录。</p>}
      {visible.map(d=><div className="between lop-part" key={d.id}>
        <div style={{flex:'1 1 240px',minWidth:0}}>
          <Tag tone={d.done?'green':d.priority==='紧急'?'amber':'gray'}>{d.done?'已办':d.action}</Tag>{' '}
          <b>{d.title&&d.title!==d.action?d.title:d.goods_name||(d.done?d.action:'')}</b>
          <div className="sub">{[d.day,d.priority,d.status,d.warehouse,d.created?.replace('T',' '),
            d.title&&d.title!==d.action?d.goods_name:'',d.sku,d.order_no&&'销售单 '+d.order_no,
            d.material?'辅料 '+(d.material_name||d.material)+' × '+d.qty:d.qty?'补货 '+d.qty:''
          ].filter(Boolean).join(' · ')}</div>
        </div>
        <div className="row">{rules&&<Button kind="link" onClick={()=>{type('');change({query:'',status:d.status,warehouse:d.warehouse})}}>试算匹配</Button>}
          {d.order_no&&go&&<Button kind="link" onClick={()=>go({page:'trade',view:'orders',q:d.order_no})}>查看销售单</Button>}
          {plan&&<Button disabled={locked} kind="soft" onClick={()=>record(drafts.map(v=>v.id===d.id?{...v,done:!v.done}:v))}>{d.done?'恢复':'完成'}</Button>}
          <Button disabled={locked} kind="link" onClick={()=>record(drafts.filter(v=>v.id!==d.id))}>移除</Button></div>
      </div>)}
    </div>}
    <form className="lop-filters" onSubmit={e=>{e.preventDefault();change({query:q.trim()})}}>
      <input type="search" aria-label="查询关键词" maxLength={120} value={q} onChange={e=>type(e.target.value)}
        placeholder={product?'名称、SKU 或条码':after?'订单号、商品或工单类型':'订单号、SKU、商品、快递或平台'}/>
      <select aria-label="筛选状态" value={status} onChange={e=>change({status:e.target.value})}>
        <option value="">全部状态</option>
        {Object.entries(d?.statuses||{}).map(([k,n])=><option key={k} value={k}>{k}（{number(n)}）</option>)}
      </select>
      {!after&&feature!=='全平台补货建议'&&<select aria-label="筛选仓库" value={warehouse} onChange={e=>change({warehouse:e.target.value})}>
        <option value="">全部仓库</option>{choices(d?.warehouses||[])}
      </select>}
      {feature==='产品管理'&&<div className="lop-dates">
        <DateRange label="创建时间" start={filters.created_from} end={filters.created_to} disabled={missing}
          onApply={(created_from,created_to)=>change({created_from,created_to})}/>
        <label><input type="checkbox" checked={missing} onChange={e=>change({created_missing:e.target.checked?'1':'0',created_from:'',created_to:''})}/>仅看未提供</label>
        {d&&summary.undated!=null&&<small>全部商品 · 有创建时间 {number(summary.dated)}，未提供 {number(summary.undated)}</small>}
      </div>}
      {replenish&&<><label>到货后覆盖天数 <select value={filters.days} onChange={e=>change({days:+e.target.value})}>{choices([7,14,30,60])}</select></label>
        <label>最低库存 <input type="number" min={0} max={999999} value={filters.floor} onChange={e=>{
          const floor=+e.target.value;if(Number.isInteger(floor)&&floor>=0&&floor<=999999)change({floor})
        }}/></label></>}
      <Button type="submit" kind="primary">查询</Button>
      {filtered&&<Button kind="link" onClick={()=>{type('');change({status:'',warehouse:'',query:'',created_from:'',created_to:'',created_missing:'0'})}}>重置筛选</Button>}
    </form>
    {rules&&<div className="row lop-rule">
      <span>{status||'全部状态'} · {warehouse||'全部仓库'} →</span>
      <select aria-label="规则动作" value={action} onChange={e=>choose(e.target.value)}>{choices(actions)}</select>
      <Button kind="soft" disabled={locked||!d||!!query||!!q||(!warehouse&&!status)} onClick={()=>save({status,warehouse,action})}>保存筛选为规则</Button>
      <small>按状态或仓库建规则，先清空关键词。</small>
    </div>}
    {after&&d?.summary?.platform_source==='snapshot'&&<div className="lop-explain" role="status">
      吉客云平台售后快照：{number(summary.platform_ticket_count)} 笔，{number(summary.platform_unmatched)} 笔未匹配。系统工单另列；平台报告金额不代表退款已到账。
    </div>}
    {after&&d?.summary?.platform_source==='not_connected'&&<div className="lop-explain" role="status">
      <strong>吉客云平台售后未同步</strong>。本页仅展示系统销售单登记的工单，不能据此判断平台没有售后。
    </div>}
    {loading?<p className="empty" role="status">正在查询…</p>:error||!d?<p role="alert" className="empty">{error} <Button onClick={retry}>重试</Button></p>:
      d.state==='unconfigured'?<p className="empty">{after?'系统销售单工单账本尚未初始化。':`系统缺少${product?'库存':'售后'}资料，暂时无法查询。`}</p>:<>
      {replenish&&<div className="lop-explain">
        {summary.coverage&&<p>历史订单已采 {summary.coverage.days} / {summary.coverage.expected} 天。{!summary.coverage.archive&&'归档订单尚未核齐。'}</p>}
        <p>{summary.days?
          summary.first+' 至 '+summary.last+'（连续 '+summary.days+' 天）：展示已采订单中状态为「已完成」的销量，匹配库存 '+number(summary.matched)+' 项。':
          '系统没有可用于估算的完整下单日。'}</p>
        {summary.blocked?<p role="status"><b>暂不出补货量：</b>{summary.blocked}。库存与已采销量仅供核对。</p>:
          <p>目标库存取最低库存与「日均 ×（采购交期＋到货后覆盖天数）」中的较高值；加未占用待发，减可用库存及交期内在途。超交期在途不抵扣。</p>}
      </div>}
      {feature==='平台订单'&&summary.coverage&&<p className="lop-explain">吉客云订单已采 {summary.coverage.days} / {summary.coverage.expected} 天
        {summary.coverage.since&&' · 最近连续区间自 '+summary.coverage.since}
        {!summary.coverage.archive&&' · 归档待核'}。平台以原单字段为准，缺失不按店铺名猜。</p>}
      <div className="between lop-count"><span role="status">{number(d.total)} {product?'项':after?'个售后记录':'单'}
        <small>{d.observed_at?'　'+(d.state==='stale'?'历史快照':'系统内快照')+' '+when(d.observed_at):'　系统账本'}</small></span>
        <Pager {...{offset,total:d.total,jump}}/></div>
      {!d.rows.length?<div className="empty">{filtered?'没有匹配项，请调整筛选。':after?(summary.platform_source==='snapshot'?'档案与系统当前没有售后记录；不代表所有订单无售后。':'系统尚未登记售后工单，可从销售单进入对应商品行登记。'):'当前范围暂无可处理记录。'}</div>:
      <div className="table-wrap"><table aria-label={feature+'列表'}><thead><tr>{headers.map(k=><th key={k}>{k}</th>)}<th>操作</th></tr></thead>
        <tbody>{d.rows.map(r=>{
          const saved=visible.find(v=>v.code===String(r.key))
          const order=<td><b>{r.order_no}</b><div className="sub">网店 {show(r.web_order_no)}</div></td>
          return <tr key={r.key}>
            {product?<><td><b>{r.goods_name}</b><div className="sub">{r.sku} · {r.spec}</div></td>
              {!replenish&&<><td>{show(r.barcode)}<div className="sub">{show(r.spec)}</div></td>
                <td>{saved?.created?when(saved.created)+'（草稿）':when(r.created_at)}</td></>}
              <td>{r.warehouses.length>1?r.warehouses.length+' 个仓库':show(r.warehouses[0])}</td>
              <td>{number(r.available)} {r.unit}</td>
              {replenish&&<><td>{number(r.sold)}{r.platforms>0&&<small> · {r.platforms} 平台</small>}</td>
                <td>{show(r.pending)}</td><td>{show(r.on_time)}</td><td>{r.lead_days==null?'未提供':r.lead_days+' 天'}</td><td>{number(r.target)}</td><td><Tag tone={r.suggested>0||r.suggested==null?'amber':'gray'}>{r.suggested??r.status}</Tag></td></>}</>:
            after?<>{order}<td>{r.goods_name||'商品关联待核'}{r.qty!=null&&' × '+r.qty}</td><td>{r.day}</td><td>{r.kind}{r.case_id&&<div className="sub">{r.case_id} · {r.match}</div>}</td><td>{amount(r.refund)}</td><td>{r.status}</td></>:
            <>{order}<td>{show(r.platform)}<div className="sub">{show(r.warehouse)}</div></td>
              <td>{r.items[0]?.goods_name}<div className="sub">{r.items.length} 行 · 共 {r.qty} 件</div></td>
              <td>{r.status!==r.audit_status&&<Tag>{r.status}</Tag>}<div className="sub">审核 <AuditTag value={r.audit_status}/></div><div className="sub">{when(r.ordered_at)}</div>
                {r.platform_after?.case_count>0&&<Tag tone="amber">平台售后 {number(r.platform_after.case_count)} 笔</Tag>}</td>
              <td>{ship?<>{show(r.carrier)}<div className="sub">{show(r.tracking_no)}</div></>:amount(r.sale)}</td></>}
            <td>{saved&&<small>{saved.done?'已完成':'已记录'}　</small>}
              <Button disabled={!!(reading||saving)} kind="link" onClick={()=>begin(r)}>{replenish?r.suggested==null?'查看依据':'补货计划':plan?'安排跟进':feature==='绑定产品辅料管理'?'绑定辅料':feature==='订单标发'?'预检':'查看明细'}</Button></td>
          </tr>
        })}</tbody>
      </table></div>}
      {d.total>LIMIT&&<div className="lop-footer"><Pager {...{offset,total:d.total,jump}}/></div>}
    </>}
    {editing&&<Editor {...{feature,save,go,drafts,locked,saving,problem}} row={editing.key!=null?editing:null} close={()=>{if(!writing.current)begin(null)}}/>}
  </section>
}

export default function LocalOperations({feature,openFeature,go,data}){
  const scope=data?.preferenceScope||data?.session?.preferenceScope||'tab'
  return <Workspace key={feature+scope} {...{feature,openFeature,go}}/>
}
