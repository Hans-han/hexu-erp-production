import React,{useEffect,useId,useRef,useState} from 'react'
import {Button,Drawer,Tag,WorkspaceContext,money,number} from './ui.jsx'
import {api,post,useRead} from './liveApi.js'
import './salesMaintenance.css'
import {UNKNOWN_CUSTOMER,customerDisplayName} from './businessCustomer.js'

const endpoint='/api/sales-desk'
const fields={orders:'订单明细',statement:'销售对账',invoice:'待开票明细',price:'核价模板',performance:'销售业绩'}
const product={name:'商品名称',spec:'规格',barcode:'条码'}
const sourceLabels={client:'下游客户',brand:'品牌',platform:'平台'}
const original=row=>({name:row.goods_name,spec:row.spec||'',barcode:row.barcode||''})

function DistributionCustomerFilter({value,change,data}){
 const [open,toggle]=useState(false),[term,type]=useState('')
 const root=useRef(null),trigger=useRef(null),input=useRef(null)
 const id=useId()
 useEffect(()=>{
  if(!open)return
  input.current?.focus()
  const outside=e=>{if(!root.current?.contains(e.target))toggle(false)}
  document.addEventListener('pointerdown',outside)
  return ()=>document.removeEventListener('pointerdown',outside)
 },[open])
 const pick=next=>{toggle(false);type('');change(next);trigger.current?.focus()}
 const key=term.trim().normalize('NFKC').toLowerCase()
 const groups=(Array.isArray(data?.client_groups)?data.client_groups:(data?.clients||[]).map(name=>({name})))
  .filter(g=>!!customerDisplayName(g.name))
  .sort((a,b)=>(b.orders??0)-(a.orders??0)||a.name.localeCompare(b.name,'zh-CN'))
 const found=groups.filter(g=>!key||g.name.normalize('NFKC').toLowerCase().includes(key))
 const known=customerDisplayName(value)
 const selected=value?known||'业务客户待确认':'全部分销客户'
 const availableUnknown=!!data?.unassigned||value===UNKNOWN_CUSTOMER
 function option(name,next,count){
  return <button type="button" key={next} aria-current={next===value?'true':undefined} onClick={()=>pick(next)}>
   <span>{name}</span>{Number.isSafeInteger(count)&&<small>{number(count)} 单</small>}</button>
 }
 return <div className="sm-customer-filter" ref={root} onKeyDown={e=>{
   if(e.key==='Escape'&&open){e.preventDefault();toggle(false);trigger.current?.focus()}
 }}>
  <button className="sm-customer-trigger" type="button" ref={trigger} aria-label="按客户筛选订单" aria-expanded={open}
   aria-controls={id} onClick={()=>{type('');toggle(!open)}}><span>{selected}</span><i aria-hidden="true"/></button>
  {open&&<section className="sm-customer-menu" aria-label="分销客户选项" id={id}>
   <label><span>查业务客户</span><input ref={input} type="search" placeholder="输入客户档案名称" value={term} onChange={e=>type(e.target.value)}
    onKeyDown={e=>{if(e.key==='Enter'){e.preventDefault();if(found.length===1)pick(found[0].name)}}}/></label>
   {!key&&<div className="sm-customer-fixed">
    {option('全部分销客户','')}{availableUnknown&&option('业务客户待确认',UNKNOWN_CUSTOMER,data?.unassigned_orders)}
   </div>}
   <div className="sm-customer-list" aria-label="匹配的客户档案">
    {found.slice(0,60).map(g=>option(g.name,g.name,g.orders))}
    {!found.length&&<p>{key?'没有匹配的客户档案名称。':data?'本范围没有可用的业务客户名称。':'正在读取客户名称…'}</p>}
   </div>
   <small className="sm-customer-note">{found.length>60?'按单数优先展示前 60 个，输入名称可查其余客户。':'按档案名称归集，多行按订单号去重。'} 不按终端买家或店铺拼客户。</small>
  </section>}
 </div>
}
export function ClientFilter({value,change,data,distribution=false}){
  if(distribution)return <DistributionCustomerFilter {...{value,change,data}}/>
  const options=(data?.clients||[]).filter(customerDisplayName)
  return <select aria-label="按客户筛选订单" className="sw-filter" value={value} onChange={e=>change(e.target.value)}>
    <option value="">全部客户</option>
    {value&&value!==UNKNOWN_CUSTOMER&&!options.includes(value)&&<option value={value}>{customerDisplayName(value)||'客户待核对'}</option>}
    {options.map(name=><option key={name} value={name}>{name}</option>)}
    {(!!data?.unassigned||value===UNKNOWN_CUSTOMER)&&<option value={UNKNOWN_CUSTOMER}>客户待核对</option>}
  </select>
}

export function DownloadOrders({data,q,client,version,onError,disabled}){
  const [busy,wait]=useState(false)
  async function download(){
    if(busy)return
    onError('');wait(true)
    try{
      const {until,observed_at,total}=data
      const file=await api(endpoint+'?'+new URLSearchParams({view:'orders_excel',until,observed_at,total,client,q,revision:version}))
      if(!file.content||file.count!==total)throw Error('导出行数已变化，请重新核对筛选条件。')
      const blob=new Blob([Uint8Array.from(atob(file.content),c=>c.charCodeAt(0))],{type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'})
      const a=document.createElement('a')
      a.download=file.filename;a.href=URL.createObjectURL(blob);a.click()
      setTimeout(()=>URL.revokeObjectURL(a.href),3000)
    }catch(e){onError(e.message)}finally{wait(false)}
  }
  return <Button disabled={disabled||busy||version==null} onClick={download}
    title="按客户、下单截至日和关键词导出全部匹配行，不受本页开票状态影响">{busy?'生成中…':'下载订单表（'+data.total+' 行）'}</Button>
}

function Edit({row,close,data,saved}){
  const [values,set]=useState(()=>{
    if(!row)return data.filenames
    return Object.fromEntries(Object.keys(product).map(k=>[k,row.display[k]||'']))
  })
  const [busy,wait]=useState(false),[problem,fail]=useState('')
  const reset=row?original(row):data.defaults
  const before=row?row.display:data.filenames
  const labels=row?product:fields
  const changed=Object.keys(labels).some(k=>before[k]!==values[k])
  function cancel(){if(!busy&&(!changed||window.confirm('放弃本次资料修改？')))close()}
  async function save(e){
    e.preventDefault()
    if(busy||!changed)return
    fail('');wait(true)
    try{
      const result=await post(endpoint,{version:data.version,values,...(row?
        {action:'product_label',line_id:row.line_id,signature:row.signature}:{action:'file_labels'})})
      if(!result.ok)throw Error('保存未确认，请重新核对。')
      saved()
    }catch(err){fail(err.message);wait(false)}
  }
  return <WorkspaceContext.Provider value={null}><Drawer title={row?'修改商品资料':'修改下载文件名'} onClose={cancel}
    footer={<><Button kind="link" disabled={busy} onClick={()=>set(reset)}>{row?'恢复原资料':'恢复默认'}</Button>
      <Button disabled={busy} onClick={cancel}>取消</Button><Button form="sw-edit" type="submit" kind="primary" disabled={busy||!changed}>保存修改</Button></>}>
    <form onSubmit={save} id="sw-edit" className="stack">
      {row?<><h3>{row.goods_name} · {row.sku||row.order_no}</h3>
        <p className="sub">{row.sku?'同 SKU、原品名、原规格和原条码相同的订单行一起更新。':'无 SKU，仅本行生效。'}留空沿用吉客云原值。</p></>:
        <p className="sub">只填文件名，日期和扩展名由系统添加。</p>}
      {Object.entries(labels).map(([k,title])=><label key={k} className="sw-field">{title}
        <input maxLength={row?180:50} required={!row} value={values[k]} disabled={busy}
          placeholder={reset[k]||'未提供'} onChange={e=>set({...values,[k]:e.target.value})}/>
        {row&&<small>吉客云原值　{reset[k]||'未提供'}</small>}</label>)}
      {problem&&<p role="alert" className="sd-error">{problem}</p>}
    </form>
  </Drawer></WorkspaceContext.Provider>
}

const clientLabels={jackyun:'吉客云原单',priced:'已确认核价',reviewed:'人工确认'}
function SourceCell({value,hint,empty='待核对',pending=false,manual=false,channel}){
  return <td>{value?<span>{value}</span>:pending?<Tag tone="amber">待补录</Tag>:<span className="sub">{empty}</span>}
    {value&&(manual?<div className="sub">人工补录 · 本地</div>:hint&&<div className="sub">{hint}</div>)}
    {channel&&<div className="sub">销售渠道（吉客云导出）：{channel}</div>}</td>
}

function SourceEdit({row,data,close,saved}){
  const source=row.maintenance_source
  const editable=[...new Set([...source.needs_input,...source.manual])]
  const before=Object.fromEntries(editable.map(k=>[k,source.manual.includes(k)?source[k]:'']))
  const [values,set]=useState(before)
  const [reason,setReason]=useState('')
  const [busy,wait]=useState(false),[problem,fail]=useState('')
  const supplied=Object.fromEntries(Object.entries(values).filter(([k,v])=>v.trim()!==before[k]).map(([k,v])=>[k,v.trim()]))
  const dirty=Object.keys(supplied).length>0||!!reason.trim()
  function cancel(){if(!busy&&(!dirty||window.confirm('放弃本次补录？')))close()}
  async function save(e){
    e.preventDefault()
    if(busy||!Object.keys(supplied).length||!reason.trim())return
    wait(true);fail('')
    try{
      const result=await post(endpoint,{action:'maintenance_source_fill',version:data.version,line_id:row.line_id,
        signature:row.signature,values:supplied,reason:reason.trim()})
      if(!result.ok||result.version!==data.version+1)throw Error('保存未确认，请刷新后核对。')
      saved()
    }catch(e){fail(e.message||'保存失败。');wait(false)}
  }
  return <WorkspaceContext.Provider value={null}><Drawer title="补录缺失来源" onClose={cancel}
    footer={<><Button disabled={busy} onClick={cancel}>取消</Button>
      <Button form="sw-source-edit" kind="primary" type="submit" disabled={busy||!Object.keys(supplied).length||!reason.trim()}>保存补录</Button></>}>
    <form id="sw-source-edit" className="stack" onSubmit={save}>
      <h3>{row.goods_name} · {row.order_no}</h3>
      <p className="sub">可补缺项或修正人工补录。清空已补录字段会恢复为待补录。只保存到本地资料维护，不改吉客云原单、开票记录或正式核价。</p>
      {editable.map(k=><label className="sw-field" key={k}>{sourceLabels[k]}
        <input maxLength={120} value={values[k]||''} disabled={busy}
          onChange={e=>set({...values,[k]:e.target.value})} placeholder="不确定可以留空"/></label>)}
      <label className="sw-field">凭证或业务依据<input required maxLength={200} value={reason}
        disabled={busy} onChange={e=>setReason(e.target.value)} placeholder="例如合同或订单编号"/></label>
      {problem&&<p role="alert" className="sd-error">{problem}</p>}
    </form>
  </Drawer></WorkspaceContext.Provider>
}

export default function SalesMaintenance({openDesk}){
  const [q,setQ]=useState(''),[search,setSearch]=useState(''),[offset,page]=useState(0)
  const [client,setClient]=useState(''),[profile,setProfile]=useState(''),[edit,open]=useState(null),[notice,say]=useState('')
  const result=useRead(endpoint+'?'+new URLSearchParams({view:'maintenance',q,offset,client,profile}),{auto:true,paused:!!edit})
  const data=result.data, list=data?.snapshot
  const rows=list?.rows||[]
  function change(row){say('');open({row,data})}
  return <div className="stack sw-maintenance">
    <section className="panel">
      <div className="panel-head"><div><h2>下载文件名</h2><p className="sub">保存后供团队后续下载使用。</p></div>
        <Button disabled={!data} onClick={()=>change(null)}>修改文件名</Button></div>
      {data&&<div className="sw-names">{Object.entries(fields).map(([k,label])=>
        <div key={k}><small>{label}</small><div>{data.filenames[k]}</div></div>)}</div>}
    </section>
    <section className="panel">
      <div className="panel-head"><div><h2>商品资料与吉客云来源</h2><p className="sub">按原订单行显示。可调整显示和导出品名，不改变吉客云原单、历史发票或开票映射。</p></div></div>
      <form className="row lt-tools" onSubmit={e=>{e.preventDefault();setQ(search.trim());page(0)}}>
        <ClientFilter value={client} data={list} change={v=>{setClient(v);page(0)}}/>
        <input type="search" aria-label="查找原商品" placeholder="原品名、SKU、条码或订单号" maxLength={250} title="精确查单可粘贴订单编号和网店订单号，中间用空格或制表符分隔" value={search} onChange={e=>setSearch(e.target.value)}/>
        <Button kind="soft" type="submit">查找</Button>
        <Button type="button" kind={profile?'primary':'soft'} aria-pressed={!!profile}
          title="筛选原单含客户、品牌或平台，以及已确认客户的订单"
          onClick={()=>{setProfile(profile?'':'known');page(0)}}>{profile?'只看已带来源 · 已开启':'只看已带来源'}</Button>
      </form>
      {(list?.state==='ready'||list?.state==='stale')&&<p className="sub sw-source">默认先显示最新单据，可能尚未回传资料；可切到「只看已带来源」。黄色「待补录」标出缺项。点「补录来源」只填有凭证的字段；不要用收件人、店名或推测值替代。</p>}
      {notice&&<p className="sd-hint" role="status">{notice}</p>}
      {result.error?<p role="alert">{result.error} <Button onClick={result.retry}>重试</Button></p>:result.loading?<p className="empty">读取中…</p>:
        list?.state==='unavailable'?<p className="empty">尚无吉客云销售快照</p>:<>
        <div className="table-wrap"><table aria-label="商品资料维护"><thead><tr><th>原品名 / 订单</th><th>显示与导出品名</th><th>下游客户</th><th>品牌</th><th>平台 / 销售渠道</th>{data?.can_view_cost&&<th>出库成本单价</th>}<th>规格 / 条码</th><th>操作</th></tr></thead>
          <tbody>{rows.map(r=>{
            const source=r.maintenance_source||{}, cost=source.cost
            const needs=source.needs_input||[]
            const isManual=k=>source.manual?.includes(k)
            const isPending=k=>source.can_fill&&needs.includes(k)
            return <tr key={r.line_id}><td>{r.goods_name}<div className="sub">{r.sku&&r.sku+' · '}{r.order_no}</div></td>
              <td>{r.display.name} {r.display.modified&&<Tag tone="green">已维护</Tag>}</td>
              <SourceCell value={source.client} hint={clientLabels[source.client_source]} pending={isPending('client')} manual={isManual('client')}/>
              <SourceCell value={source.brand} hint={[source.brand_source,source.brand_conflict?'品牌来源冲突，待复核':null].filter(Boolean).join(' · ')}
                empty={source.brand_conflict?'来源冲突 · 待复核':'待核对'} pending={isPending('brand')} manual={isManual('brand')}/>
              <SourceCell value={source.platform} hint="吉客云原单平台" channel={source.sales_channel} empty="平台未回传" pending={isPending('platform')} manual={isManual('platform')}/>
              {data.can_view_cost&&<td>{Number.isSafeInteger(cost?.cost_cents)?money(cost.cost_cents):
                <Tag tone="amber">{cost?.can_override?'待补录 · 管理员':'待核对'}</Tag>}
                {cost?.cost_source&&<div className="sub">{cost.cost_source}</div>}
                {cost?.can_override&&openDesk&&<Button kind="link" onClick={()=>openDesk('sales-desk',{order:r,initial:'sale'})}>
                  {Number.isSafeInteger(cost.cost_cents)?'复核成本':'去原单补录成本'}</Button>}</td>}
              <td>{r.display.spec||'—'}<div className="sub">{r.display.barcode||'—'}</div></td><td>
                {source.can_fill&&(needs.length>0||source.manual?.length>0)&&<Button kind="soft" className="sw-source-fill" onClick={()=>{say('');open({row:r,data,mode:'source'})}}>
                  {needs.length?'补录来源（'+needs.length+'）':'修改补录'}</Button>}
                <Button kind="link" onClick={()=>change(r)}>修改资料</Button></td></tr>
          })}</tbody>
        </table></div>
        {!rows.length&&<p className="empty">没有匹配的原商品</p>}
        {list&&<div className="row lt-tools"><span className="sub">共 {list.total} 行 · 本页 {rows.length} 行{list.observed_at&&' · 吉客云快照 '+list.observed_at}</span>
          <Button disabled={!offset} onClick={()=>page(Math.max(0,offset-list.limit))}>上一页</Button>
          <Button disabled={list.next_offset==null} onClick={()=>page(list.next_offset)}>下一页</Button></div>}
      </>}
    </section>
    {data?.recent.length>0&&<details className="panel sw-history"><summary>最近修改</summary>
      {data.recent.map(item=><div key={item.id}><strong>{item.label}</strong> · {item.actor} · {item.created}
        <p className="sub">{Object.entries(item.values).map(([k,v])=>(fields[k]||product[k]||sourceLabels[k]||'依据')+' '+v).join(' · ')||'恢复原资料'}</p></div>)}</details>}
    {edit&&(edit.mode==='source'?<SourceEdit {...edit} close={()=>open(null)} saved={()=>{open(null);say('来源已补录，仅保存在本地。');result.retry()}}/>:
      <Edit {...edit} close={()=>open(null)} saved={()=>{open(null);say('资料已保存，下次下载使用新名称。');result.retry()}}/>)}
  </div>
}
