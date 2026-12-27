import React,{useEffect,useRef,useState} from 'react'
import {Button,Drawer,Tag,money,number} from './ui.jsx'
import {useRead} from './liveApi.js'
import {useLocalBook} from './localBook.js'
import './inventoryOperations.css'

const bind='绑定产品辅料管理'
const sourceNames={erp:'本地工单',jackyun_platform:'平台凭证',web:'网页初筛'}
const endpoint=filters=>'/api/local-operations?'+new URLSearchParams(filters)
const value=n=>n==null?'—':number(n)
const limit=50

const currentLink=(link,refs,row)=>!!(link.unit&&link.material_unit&&link.source_ref&&link.material_ref&&
 refs?.[link.code]===link.source_ref&&refs?.[link.material]===link.material_ref&&
 (!row||(row.binding_ref===link.source_ref&&row.unit===link.unit)))

function MaterialUnits({links,refs,row,count}){
 return links.map(link=><p key={link.id}>{link.material_name} · {currentLink(link,refs,row)?
  <>每{link.unit} {link.qty} {link.material_unit} · 合计 {/^\d{1,6}$/.test(count)&&Number(count)>0?Math.round(link.qty*1000)*Number(count)/1000:'—'} {link.material_unit}</>:
  <Tag tone="amber">商品或单位待复核，暂不试算</Tag>}</p>)
}

function BindForm({row,links,save,refs}){
 const [text,type]=useState(''),[query,find]=useState(''),[selected,pick]=useState('')
 const [count,plan]=useState('1'),[offset,page]=useState(0)
 useEffect(()=>{const t=setTimeout(()=>{find(text.trim());page(0);pick('')},250);return()=>clearTimeout(t)},[text])
 const {data,loading,error}=useRead(endpoint({feature:'产品管理',query,limit,offset}))
 const options=(data?.rows||[]).filter(x=>x.key!==row.key&&x.sku&&x.unit&&x.binding_ref&&x.status!=='资料冲突')
 const current=options.find(x=>x.key===selected)
 const existing=links.find(x=>x.material===selected)
 const reusable=existing&&currentLink(existing,refs,row)&&current?.binding_ref===existing.material_ref&&current.unit===existing.material_unit
 const ready=current&&query===text.trim()&&!loading&&!error&&row.status!=='资料冲突'&&row.sku&&row.unit&&row.binding_ref
 return <>
  <form className="lop-fields" onSubmit={e=>{
   e.preventDefault()
   if(!ready)return
   const qty=Number(new FormData(e.currentTarget).get('qty'))
   save({unit:row.unit,source_ref:row.binding_ref,material_unit:current.unit,material_ref:current.binding_ref,material:selected,material_name:[current.goods_name,current.sku,current.spec].filter(Boolean).join(' · '),qty,action:'辅料'})
  }}>
   <label>搜索辅料<input type="search" value={text} maxLength={120} placeholder="商品、SKU 或条码" onChange={e=>type(e.target.value)}/></label>
   <label>辅料规格<select required name="material" value={selected} onChange={e=>pick(e.target.value)}>
    <option value="">{loading?'正在查询…':error?'辅料目录不可用':'请选择辅料'}</option>
    {options.map(x=><option key={x.key} value={x.key}>{x.sku} · {x.goods_name} {x.spec} {x.unit}</option>)}
   </select></label>
   {data?.total>limit&&<div className="row">
    <Button type="button" disabled={!offset} onClick={()=>{page(offset-limit);pick('')}}>上一页</Button>
    <Button type="button" disabled={offset+limit>=data.total} onClick={()=>{page(offset+limit);pick('')}}>下一页</Button>
   </div>}
   {!row.binding_ref&&<p className="live-warn">主商品缺少有效单位或规格存在冲突，请先核对商品档案。</p>}
   <label>每{row.unit||'件'}用量 {current?.unit}<input key={selected+String(reusable)} type="number" name="qty" step="0.001" min="0.001" max="999999" required defaultValue={!existing?1:reusable?existing.qty:''}/></label>
   {existing&&<p className={reusable?'sub':'live-warn'}>{reusable?'已绑定，保存将更新原有用量。':'原记录缺少可核实的商品或单位信息，请重新填写用量。'}</p>}
   <Button type="submit" kind="primary" disabled={!ready}>{existing?'更新用量':'保存绑定'}</Button>
  </form>
  {links.length>0&&<section className="lop-fields">
   <label>试算主商品数量<input type="number" min="1" max="999999" step="1" value={count} onChange={e=>plan(e.target.value)}/></label>
   <MaterialUnits {...{links,refs,row,count}}/>
  </section>}
 </>
}

function InventoryDetail({row,feature,links,book,save,close,go,warning,filters,summary,refs}){
 const after=feature==='售后订单'
 const refill=feature.endsWith('补货建议')
 const original=after?row.order_no||row.web_order_no:row.sku
 const [qty,change]=useState(String(row.suggested??''))
 return <Drawer title={feature+' · '+(original||'详情')} onClose={close} canLeave={()=>!book.saving} className="lop-editor"
  footer={<><Button disabled={book.saving} onClick={close}>返回列表</Button>
   {go&&original&&<Button disabled={book.saving} kind="soft" onClick={()=>go({page:'trade',view:after?'orders':'stock',q:original})}>{after?'查看销售单':'查库存'}</Button>}</>}>
  <h3>{row.goods_name||'商品待核对'} {row.spec}</h3>
  {after?<><p>{sourceNames[row.source]||'本地工单'} · {row.status} · {row.match||row.kind}</p>
   <p>吉客云单号 {row.order_no||'待核对'}<br/>网店订单号 {row.web_order_no||'未提供'}{row.web_sub_order_no&&<><br/>网店子单号 {row.web_sub_order_no}</>}</p>
   <p>{row.case_id&&'售后单号 '+row.case_id+' · '}{row.sku||'SKU 待核'} · {row.refund==null?'金额未提供':money(row.refund)}</p>
   {row.source==='web'&&<p className="live-warn">网页导出仅作关联线索，按售后单显示原报告金额，不拆分至商品。{row.pending?'导出时待转入审核。':''}</p>}
   <p className="sub">请回到销售单核对。保存仅记录跟进，不改变售后、退款或开票状态。</p>
  </>:<><p>{row.sku} · {row.barcode||'条码未提供'} · {row.unit||'单位未提供'}</p>
   {row.parts.map((p,i)=><div className="between lop-part" key={i}>{p.warehouse}<b>可用 {value(p.available)} {row.unit}</b></div>)}
   {refill&&<>
    {row.web_stock&&<section className="lop-explain">
      <strong>分仓导出 · {summary.web_stock?.downloaded_at}</strong>
      <p>现存 {value(row.web_stock.current)} · 可用 {value(row.web_stock.available)} · 锁定待发 {value(row.web_stock.locked)} · 采购在途 {value(row.web_stock.purchasing)} {row.unit}</p>
      <small>锁定待发已扣减，未占用待发需另核。导出缺货主编号，仅用于比对。</small>
    </section>}
    <h3>各平台完单数量</h3>
    {row.restored_lines>0&&<p className="sub">{number(row.restored_lines)} 行从吉客云商品档案、价目表与库存核实条码或单位。原单保持不变。</p>}
    {row.channels?.length?row.channels.map(p=><div className="between lop-part" key={p.name}>{p.name||'平台未提供'}<b>{value(p.qty)}</b></div>):<p>没有可核实的渠道销量。</p>}
    {row.suggested!=null?<p>目标量 {value(row.target)}，取安全下限 {filters.floor} 和日均完单量 ×（覆盖 {filters.days} 天 ＋ 交期 {row.lead_days} 天）向上取整的较大值。</p>:<p className="live-warn">{row.scope_issue||row.status}</p>}
    {row.purchasing!=null&&<p>库存接口采购在途 {value(row.purchasing)} {row.unit} · {row.on_time==null?'待核预计到货日，暂不抵扣。':'按明细到货日分开抵扣。'}</p>}
    <p>建议量 {value(row.suggested)} · 目标量 ＋ 未占用待发 {value(row.pending)} − 可用 {value(row.available)} − 交期内在途 {value(row.on_time)}，最低为零。</p>
    <p className="sub">交期后到货 {value(row.later)} 不抵扣。{summary.platform&&'已选择平台筛选，计算仍按全渠道共用库存。'}</p>
    {links.length>0&&<><h3>关联辅料需求</h3><MaterialUnits {...{links,refs,row}} count={qty}/></>}
   </>}
  </>}
  {warning&&<p role="alert" className="live-warn">{warning}</p>}
  <fieldset disabled={book.loading||book.error||book.saving} className="inv-form">
   {feature===bind?<BindForm {...{row,save,links,refs}}/>:<form className="lop-fields" onSubmit={e=>{
    e.preventDefault()
    save(refill&&row.suggested>0?{action:'补货',qty:Number(qty)}:{action:after?'跟进售后':'检查库存'})
   }}>
    {refill&&row.suggested>0&&<label>本地备货量<input type="number" min="1" max="999999" step="1" required value={qty} onChange={e=>change(e.target.value)}/></label>}
    <Button type="submit" kind="primary">{after?'加入售后跟进':row.suggested>0?'保存备货草稿':'记录库存待核'}</Button>
   </form>}
  </fieldset>
 </Drawer>
}

export default function InventoryOperations({feature,openFeature,go}){
 const after=feature==='售后订单',refill=feature.endsWith('补货建议'),all=feature==='全平台补货建议'
 const book=useLocalBook('operations'),writing=useRef(false)
 const [filters,set]=useState({offset:0,query:'',status:'',warehouse:'',platform:'',source:'',floor:0,days:7})
 const [q,type]=useState(''),[row,edit]=useState(null),[error,warn]=useState(''),[shown,toggle]=useState(false)
 const change=next=>set(prev=>({...prev,offset:0,...next}))
 const {data,loading,error:readError,retry,stale}=useRead(endpoint({feature,...filters,limit}),{auto:true,paused:!!row})
 const summary=data?.summary||{},drafts=book.rows.filter(d=>d.feature===feature)
 const links=row&&!after?book.rows.filter(d=>d.feature===bind&&d.code===String(row.sku_id||row.key)):[]
 const check=useRead((links.length||feature===bind&&shown&&drafts.length)?endpoint({feature:bind,material_refs:'1'}):null,{auto:true})
 const refs=check.stale?null:check.data?.refs
 const warning=book.error?'本地记录不可用，暂不能保存。':error
 const locked=!!(book.loading||book.error||book.saving)
 async function write(rows){
  if(writing.current||locked)return
  writing.current=true;warn('')
  try{await book.save(rows);edit(null);toggle(true)}
  catch(err){warn(err.message||'保存失败，请重新核对。')}
  finally{writing.current=false}
 }
 function save(fields){
  const code=String(row.key)
  const old=drafts.find(d=>d.code===code&&d.material===fields.material)
  const draft={id:old?.id||feature+'-'+code+'-'+(fields.material||''),feature,code,...fields}
  if(row.sku)draft.sku=row.sku
  if(row.goods_name)draft.goods_name=row.goods_name
  if(after&&row.order_no)draft.order_no=row.order_no
  if(refill&&row.warehouses.length===1)draft.warehouse=row.warehouses[0]
  return write([draft,...book.rows.filter(d=>d.id!==draft.id)])
 }
 const pager=data?.total>limit||filters.offset>0?<div className="row">
  <Button disabled={!filters.offset} onClick={()=>change({offset:filters.offset-limit})}>上一页</Button>
  <small>{1+filters.offset/limit} / {Math.max(1,Math.ceil((data?.total||0)/limit))} 页</small>
  <Button disabled={filters.offset+limit>=data?.total} onClick={()=>change({offset:filters.offset+limit})}>下一页</Button>
 </div>:null
 const sources=[['erp',summary.local_ticket_count],['jackyun_platform',summary.platform_ticket_count],['web',summary.web_ticket_count]]
 return <section className="panel lop-root inv-root">
  <div className="panel-head between">
   <div><h2>{feature}</h2><p className="sub">{after?'各来源可能对应同一售后，金额分开核对。':refill?'按仓库和规格独立核算，各平台共用库存只抵扣一次。':'从库存选择主商品和辅料，设置单位用量。'}</p></div>
   <div className="row">
    {refill&&openFeature&&<Button onClick={()=>openFeature(all?'补货建议':'全平台补货建议')}>{all?'按平台查看':'全平台汇总'}</Button>}
    <Button kind="soft" onClick={()=>toggle(!shown)}>{shown?'收起记录':feature===bind?'已绑定':'本地记录'} · {drafts.length}</Button>
   </div>
  </div>
  {shown&&<div className="lop-drafts">{!drafts.length?'暂无本地记录':drafts.map(d=><div className="between lop-part" key={d.id}>
   <span>{d.goods_name||d.order_no||d.sku} · {d.material_name||d.warehouse||d.action} {d.qty!=null&&' × '+d.qty+(d.material_unit||'')}{feature===bind&&!currentLink(d,refs)&&<Tag tone="amber">{check.loading?'核对中':'用量待复核'}</Tag>}</span>
   <div className="row">{(d.order_no||d.sku)&&<Button kind="link" onClick={()=>{const term=d.order_no||d.sku;type(term);change({query:term,warehouse:'',platform:'',source:'',status:''})}}>定位</Button>}
    <Button disabled={locked} kind="link" onClick={()=>write(book.rows.filter(x=>x.id!==d.id))}>{feature===bind?'解除绑定':'移除记录'}</Button></div>
  </div>)}</div>}
  {warning&&!row&&<p role="alert" className="live-warn">{warning}</p>}
  {after&&<div className="inv-sources">
   {sources.map(([source,count])=><button key={source} aria-pressed={filters.source===source} onClick={()=>change({source:filters.source===source?'':source,status:''})}>
    {sourceNames[source]} <b>{count==null?'未接入':number(count)}</b>
    <small>{source==='web'?(summary.web_source==='invalid'?'来源待核对':summary.web_loaded_at?'导入于 '+summary.web_loaded_at:'仅作线索'):source==='erp'?'ERP 已登记':summary.platform_stale?'凭证已过期':data?.observed_at||'按平台单号核对'}</small>
   </button>)}
  </div>}
  {after&&summary.web_order_through&&<p className="lop-explain">网页初筛仅覆盖截至 {summary.web_order_through} 的原单，此后订单待补证。</p>}
  {refill&&<form className="lop-filters" onSubmit={e=>{e.preventDefault();const f=new FormData(e.currentTarget);change({days:+f.get('days'),floor:+f.get('floor')})}}>
   <label>覆盖天数 <input type="number" name="days" min="1" max="90" required defaultValue={filters.days}/></label>
   <label>安全下限 <input type="number" name="floor" min="0" max="999999" required defaultValue={filters.floor}/></label>
   <Button type="submit" kind="soft">重新试算</Button>
   <small>{summary.days?summary.first+' 至 '+summary.last+' · '+summary.days+' 个完整日':'暂无完整采集日'}</small>
  </form>}
  <form className="lop-filters" onSubmit={e=>{e.preventDefault();change({query:q.trim()})}}>
   <input type="search" aria-label="搜索" placeholder={after?'吉客云、网店单号或售后单号':'品名、SKU 或条码'} maxLength={120} value={q} onChange={e=>type(e.target.value)}/>
   <Button kind="primary" type="submit">搜索</Button>
   {!after&&<select aria-label="筛选仓库" value={filters.warehouse} onChange={e=>change({warehouse:e.target.value})}>
    <option value="">全部仓库</option>{data?.warehouses.map(w=><option key={w}>{w}</option>)}
   </select>}
   {refill&&!all&&<select aria-label="筛选平台" value={filters.platform} onChange={e=>change({platform:e.target.value,status:'',warehouse:''})}>
    <option value="">全部平台</option>{data?.platforms?.map(p=><option key={p}>{p}</option>)}
   </select>}
   <select aria-label="筛选状态" value={filters.status} onChange={e=>change({status:e.target.value})}><option value="">全部状态</option>
    {Object.entries(data?.statuses||{}).map(([s,n])=><option key={s} value={s}>{s}（{n}）</option>)}
   </select>
  </form>
  {refill&&summary.web_stock?.state==='partial'&&<div className="lop-explain">
    <strong>分仓导出</strong> · 下载于 {summary.web_stock.downloaded_at}，仅 {summary.web_stock.warehouses} 仓。单独比对，不更新全量库存时间。
    {!filters.platform&&['分仓导出','分仓数量变化'].map((key,i)=><Button key={key} kind={filters.status===key?'primary':'link'}
      onClick={()=>{type('');change({status:filters.status===key?'':key,query:'',warehouse:''})}}>
      {filters.status===key?'返回全部':(i?'数量变化':'查看明细')+'（'+number(data?.statuses?.[key])+'）'}</Button>)}
  </div>}
  {refill&&summary.web_stock?.state==='invalid'&&<p role="status" className="lop-explain">分仓导出与现有库存未核齐，已暂停展示该份导出。</p>}
  {refill&&summary.restored_items>0&&<p className="sub">
   {summary.platform?'所选平台':'全部仓库'} · 已核销量 {number(summary.matched)} 项，其中 {number(summary.restored_items)} 项由商品档案补齐 · 待发、在途和交期齐全 {number(summary.supply_verified)} 项
  </p>}
  {refill&&summary.blocked&&<div role="status" className="lop-explain">
    <strong>暂停补货试算</strong> · {(summary.blockers||[summary.blocked]).join('、')}。缺采不计为零。
    {data?.statuses?.['仓库或规格待核']>0&&<Button kind="link" onClick={()=>{
      const active=filters.status==='仓库或规格待核'
      type('');change({status:active?'':'仓库或规格待核',query:'',warehouse:''})
    }}>{filters.status==='仓库或规格待核'?'返回全部':'查仓库与规格差异（'+number(data.statuses['仓库或规格待核'])+'）'}</Button>}
  </div>}
  {refill&&summary.platform&&<p className="lop-explain">仅显示在该平台有匹配销量的仓库商品。目标和建议仍按所有平台合计计算。</p>}
  {loading?<p className="empty">正在读取{feature}…</p>:readError?<p className="empty" role="alert">{readError} <Button onClick={retry}>重试</Button></p>:data?.state==='unconfigured'?
   <p className="empty">{after?'尚无已接入的售后来源，无法核实退款状态。':'未读取到库存快照，暂不能核对。'}</p>:data&&<>
   <div className="between lop-count"><span role="status">{number(data.total)} {after?'条来源记录':'项'}{refill&&summary.pending!=null&&' · 建议补货 '+summary.suggested+' · 无需补货 '+summary.no_need+' · 待核 '+summary.pending}
   {!after&&data.observed_at&&' · 库存 '+data.observed_at}{(stale||data.state==='stale')&&' · 数据已过期'}</span>{pager}</div>
   {!data.rows.length?<p className="empty">{after?'当前来源和筛选下无记录，不代表没有退款。':'没有匹配项，请调整筛选。'}</p>:
    <div className="inv-scroll"><table aria-label={feature+'列表'}>
     <thead><tr>{(after?['吉客云 / 网店单号','商品','来源 / 日期','报告金额','处理状态']:refill?['商品 / SKU','仓库','完单销量','可用库存','建议量 / 状态']:['商品 / SKU','规格 / 条码','所在仓库','可用库存','绑定辅料']).map(h=><th key={h}>{h}</th>)}<th>操作</th></tr></thead>
     <tbody>{data.rows.map(item=>{
      const links=drafts.filter(d=>d.code===String(item.key))
      return <tr key={item.key}>
       {after?<><td>{item.order_no||'关联待核'}<div className="sub">{item.web_order_no}</div></td>
        <td>{item.goods_name||item.match||'待核对'}<div className="sub">{item.sku}</div></td>
        <td>{sourceNames[item.source]||'本地工单'}<div className="sub">{item.day||'日期未提供'}</div></td>
        <td>{item.refund==null?'—':money(item.refund)}</td><td>{item.status}<div className="sub">{item.case_id||item.match}</div></td></>:
        <><td><b>{item.goods_name}</b><div className="sub">{item.sku} · {item.unit}</div></td>
         {!refill&&<td>{item.spec||'—'}<div className="sub">{item.barcode}</div></td>}
         <td>{item.warehouses.join('、')}</td>
         {refill&&<td>{value(item.sold)}{item.restored_lines>0&&<small className="sub"> · 档案补齐</small>}<div className="sub">{filters.platform?'所选平台 '+value(item.platform_sold):item.channels?.map(c=>(c.name||'平台待核')+' '+c.qty).join(' · ')}</div></td>}
         <td>{item.web_stock?<><b>导出 {value(item.web_stock.available)}</b>
           <div className="sub">原库存 {value(item.available)} · 采购在途 {value(item.web_stock.purchasing)}</div></>:value(item.available)}</td>
         <td>{refill?<><b>{value(item.suggested)}</b><div className="sub">{item.status}</div></>:links.length?'已绑定 '+links.length+' 项':item.status}</td></>}
       <td><Button kind="link" onClick={()=>{warn('');edit(item)}}>{after?'核对':refill?'试算明细':'绑定辅料'}</Button></td>
      </tr>
     })}</tbody>
    </table></div>}
   {pager&&<div className="lop-footer">{pager}</div>}
  </>}
  {row&&<InventoryDetail {...{row,feature,go,book,warning,filters,save,summary,links,refs}} close={()=>{warn('');edit(null)}}/>}
 </section>
}
