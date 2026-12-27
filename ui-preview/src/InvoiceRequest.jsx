import React,{useRef,useState} from 'react'
import {Button,Drawer,Tag,money,number} from './ui.jsx'
import {post} from './liveApi.js'
import './invoiceRequest.css'

const stages={
  none:['未申请','gray'], pending:['待财务审核','amber'], returned:['已退回','red'],
  ready:['待开票','green'], handoff:['待回录','info'], issued:['已开票','green'], blocked:['暂不可申请','amber']
}
const chosenKind=row=>row.invoice_kind||({normal:'普票',special:'专票'})[row.invoice_need]
const kinds=['普票','专票']
const editable=r=>r.invoice_need!=='none'&&!r.hold&&['none','returned'].includes(r.status)

// A shared choice applies only to the same customer. Preserve distinct returned drafts.
function groupItems(items){
  const groups=new Map()
  for(const row of items){
    const prior=row.invoice_request
    const key=JSON.stringify([row.client,chosenKind(row),prior?.kind,prior?.title_id,prior?.note])
    if(!groups.has(key))groups.set(key,{key,client:row.client,rows:[],titles:row.titles||[]})
    groups.get(key).rows.push(row)
  }
  return [...groups.values()].map(group=>{
    const {rows,titles}=group
    const prior=rows[0].invoice_request
    const shared=titles.filter(t=>rows.every(r=>r.titles?.some(x=>x.id===t.id&&x.title===t.title&&x.has_tax===t.has_tax)))
    const previous=shared.find(t=>t.id===prior?.title_id&&t.title===prior?.title)
    const fixedKind=chosenKind(rows[0])
    const compatible=shared.filter(t=>fixedKind!=='专票'||t.has_tax)
    const choice=rows.some(row=>row.reselect_title)?null:prior?.title_id?previous:compatible.length===1?compatible[0]:null
    return {...group,titles:shared,fixedKind,initial:{kind:fixedKind||prior?.kind||'',title_id:choice?.id||'',note:prior?.note||''}}
  })
}

function issue(group,draft){
  const chosen=group.titles.find(t=>t.id===draft.title_id)
  if(!group.titles.length)return '暂无可用抬头，请联系财务补充客户资料。'
  if(!kinds.includes(draft.kind))return '请选择发票类型。'
  if(!chosen)return '请选择发票抬头。'
  if(draft.kind==='专票'&&!chosen.has_tax)return '专票需要税号，请更换抬头或联系财务补充税号。'
  return ''
}

function RequestFields({group,draft,update,index}){
  const selected=group.titles.find(t=>t.id===draft.title_id)
  const error=issue(group,draft)
  return <>
    <fieldset className="ir-kinds">
      <legend>发票类型{group.fixedKind&&<small>　已预选，变更请返回销售单调整需求</small>}</legend>
      {kinds.map(kind=><label key={kind} className={draft.kind===kind?'ir-selected':''}>
        <input type="radio" name={'ir-kind-'+index} value={kind} disabled={!!group.fixedKind&&kind!==group.fixedKind} checked={draft.kind===kind}
          onChange={()=>update({kind})}/>{kind==='普票'?'增值税普通发票':'增值税专用发票'}
      </label>)}
    </fieldset>
    <label>发票抬头
      <select value={draft.title_id} onChange={e=>update({title_id:Number(e.target.value)||''})} disabled={!group.titles.length}>
        <option value="">请选择抬头</option>
        {group.titles.map(t=><option key={t.id} value={t.id}>{t.title}</option>)}
      </select>
    </label>
    {selected&&<div className="sub">{selected.has_tax?'已登记税号':'未登记税号'}</div>}
    {error&&<p className={draft.kind||!group.titles.length?'ir-warning':'sub'}>{error}</p>}
    <label>给财务的备注 <small>选填</small>
      <input maxLength={200} value={draft.note} onChange={e=>update({note:e.target.value})} placeholder="如需特殊处理，请在此说明"/>
    </label>
  </>
}

function Item({row,readOnly}){
  const req=row.invoice_request
  const [label,tone]=stages[row.status]||['状态待核','amber']
  return <div className="ir-item">
    <div className="between"><span className="sub">{row.order_no}</span><Tag tone={tone}>{label}</Tag></div>
    <div className="between"><strong>{row.name_map?.ledger||row.name||'品名待补'}</strong><strong>{money(row.net)}</strong></div>
    <p className="sub">{row.sku} · 售后净数量 {number(row.qty)} · 单价 {money(row.sale)}</p>
    <p className="sub">销售额 {money(row.gross)} · 已退款 {money(row.refund)}</p>
    {row.timeline?.length>0?<ol className="ir-timeline" aria-label="本次开票进度">
      {row.timeline.map(step=><li key={step.label}><b>{step.label}</b><span>{step.actor}</span><time>{step.day}</time></li>)}
    </ol>:req&&<p className="sub">{[req.actor,req.day,'提交申请'].filter(Boolean).join(' · ')}</p>}
    {req?.batch&&<small>申请批次 · {req.batch}</small>}
    {readOnly&&req&&<p>{[req.kind,req.title,req.note].filter(Boolean).join(' · ')}</p>}
    {req?.reason&&<p className="ir-warning">退回原因　{req.reason}</p>}
    {row.hold&&<p className="ir-warning">{row.hold}</p>}
    {row.name_map&&<p>已核对销项品名 · {row.name_map.outgoing}</p>}
    {row.status==='blocked'&&!row.hold&&<p className="ir-warning">请联系财务复核原申请和售后记录。</p>}
  </div>
}

export default function InvoiceRequest({items,version,close,onSaved}){
  const [drafts,setDrafts]=useState({})
  const [busy,setBusy]=useState(false)
  const [problem,setProblem]=useState('')
  const lock=useRef(false)
  const groups=groupItems(items)
  const draftFor=g=>drafts[g.key]||g.initial
  const apply=items.length>0&&items.every(editable)
  const total=items.every(r=>Number.isSafeInteger(r.net))?items.reduce((n,r)=>n+r.net,0):null
  const invalid=items.length>50||new Set(items.map(r=>r.line_id)).size!==items.length||
    !Number.isSafeInteger(total)||items.some(r=>!r.line_id||r.net<=0||!r.client)
  const incomplete=groups.filter(g=>issue(g,draftFor(g))).length
  const dismiss=()=>{
    if(busy)return
    if(problem)window.dispatchEvent(new Event('invoice-changed'))
    close()
  }
  async function submit(){
    if(lock.current||!apply||invalid||incomplete)return
    lock.current=true
    setBusy(true)
    const entries=groups.flatMap(g=>g.rows.map(row=>({line_id:row.line_id,...draftFor(g),note:draftFor(g).note.trim()})))
    let result
    try{
      result=await post('/api/sales-desk',{action:'invoice_request',version,entries})
      if(result.count!==entries.length)throw Error('未能确认全部申请，请刷新销售订单核对。')
    }catch(e){
      setBusy(false)
      setProblem(e.message)
      return
    }
    onSaved(result)
    close()
  }
  const title=!apply?'开票进度':items.length>1?'批量申请开票':items[0].status==='returned'?'重新申请开票':'申请开票'
  return <Drawer title={title} className="invoice-request" onClose={dismiss}
    subtitle={items.length+' 行商品 · '+new Set(items.map(r=>r.client)).size+' 家客户'}
    footer={<>
      {problem&&<p className="ir-warning" role="alert">{problem} 请关闭后重新核对申请状态。</p>}
      {apply&&invalid&&<p className="ir-warning" role="alert">请重新选择 1 至 50 行已核价且净额有效的商品。</p>}
      {apply&&!invalid&&groups.length>1&&incomplete>0&&<p className="sub">还有 {incomplete} 组资料待补充</p>}
      <Button disabled={busy} onClick={dismiss}>{apply&&!problem?'取消':'返回列表'}</Button>
      {apply&&<Button kind="primary" disabled={busy||invalid||!!incomplete||!!problem} onClick={submit}>
        {busy?'正在提交…':'提交财务审核'}
      </Button>}
    </>}>
    <div className="ir-total">
      <span>{apply?'本次申请金额':'销售净额'}</span><strong>{money(total)}</strong>
      <p>{apply?'按退款后净额申请，提交后由财务审核。':'按销售明细显示当前退款后净额。'}</p>
    </div>
    {apply&&<div className="ir-check" role="status"><strong>送审前校对</strong>
      <p>{items.length} 行已通过订单、核价记录与售后净额检查。{incomplete?'还有 '+incomplete+' 组抬头或票种待确认。':'票种和抬头已齐。'}</p>
      <small>提交后进入财务待审核。进项、销项品名及整票金额由财务复核。</small>
    </div>}
    {groups.map((g,index)=><fieldset className="ir-group" key={g.key} disabled={busy||!!problem}>
      <legend>{g.client||'待核对客户'}</legend>
      {g.rows.map(row=><Item key={row.line_id} row={row} readOnly={!apply}/>)}
      {apply&&<RequestFields group={g} index={index} draft={draftFor(g)}
        update={patch=>setDrafts(prev=>({...prev,[g.key]:{...(prev[g.key]||g.initial),...patch}}))}/>}
    </fieldset>)}
  </Drawer>
}
