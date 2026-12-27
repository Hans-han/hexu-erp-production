import React from 'react'
import {Button,Drawer,Tag,money} from './ui.jsx'
import {orderRow} from './liveTrade.js'

export const invoiceStages={
  unpriced:['待核价','gray'], none:['未申请','gray'], exempt:['无需开票','gray'], returned:['已退回','red'],
  pending:['待财务审核','amber'], ready:['待开票','info'], handoff:['待回录','info'],
  issued:['已开票','green'], blocked:['需核对','amber']
}
export const invoiceNeeds={pending:'待确认',none:'无需开票',normal:'普票',special:'专票'}

export function orderInvoiceEntry(source,item){
  const row=orderRow(source)
  const priced=!!item&&item.status!=='unpriced'
  const need=item?.invoice_need??({普票:'normal',专票:'special'}[item?.invoice_kind]||'pending')
  const stage=!item?'blocked':need==='none'?'exempt':!priced?'unpriced':item.status==='none'&&item.hold?'blocked':item.status
  const needsTax=need==='special'&&!!item?.titles?.length&&!item.titles.some(t=>t.has_tax)
  const eligible=!!(!needsTax&&priced&&['none','returned'].includes(stage)&&!item.hold&&row.status==='9090'&&
    item.net>0&&item.qty>0&&item.titles?.length)
  const incoming=item?.incoming_status||(priced?'待收票':'待核价')
  const names=item?.name_status||(priced?'待核对':'待核价')
  return {source,row,item,priced,need,stage,eligible,incoming,names,needsTax}
}

export const invoiceFilters=[
  ['上游进项票',['待收票','已收票','进项草稿','待核价'],e=>e.incoming],
  ['品名核对',['待核对','品名一致','异名已审核','品名不一致'],e=>e.names],
  ['下游需求',Object.values(invoiceNeeds),e=>invoiceNeeds[e.need]]
]

export function matchesInvoiceFilter(entry,value){
  return !value||invoiceFilters.some(([name,,read])=>name+'-'+read(entry)===value)
}

export function InvoiceFacet({entries,value,disabled,onChange,upstream,downstream}){
  return <select aria-label={downstream?'本页开票需求':upstream?'本页进项和品名':'本页进项、品名和下游需求'} value={value} disabled={disabled}
    onChange={e=>onChange(e.target.value)}>
    <option value="">{downstream?'全部开票需求':upstream?'进项与品名':'进项、品名和下游需求'}</option>
    {invoiceFilters.filter((_,i)=>downstream?i===2:upstream?i!==2:true).map(([name,items,read])=><optgroup label={name} key={name}>
      {items.map(label=>{
        const count=entries.filter(e=>read(e)===label).length
        return <option key={label} value={name+'-'+label} disabled={!count}>{label}（{count}）</option>
      })}
    </optgroup>)}
  </select>
}

// Suggest a single action without skipping review or booking any payment.
export function orderStep(entry,finance){
  const {item,priced,stage,eligible,need,needsTax,names}=entry
  const cash=finance&&item?.payment
  if(!priced)return finance&&!item?.need_lock?['去核价','price']:['查看原单','source']
  if(item?.distribution_hold&&stage!=='exempt')return finance?['复核分销','price']:['查看原因','request']
  if(names==='品名不一致'&&finance)return ['核对品名','aliases']
  if(stage==='blocked')return finance?['复核异常','invoice']:['查看原因','request']
  if(stage==='pending'&&finance)return ['审核申请','invoice']
  if(stage==='ready'&&finance)return ['登记交接','invoice']
  if(stage==='handoff'&&finance)return ['回录实票','invoice']
  if(['none','returned'].includes(stage)){
    if(need==='pending'&&item.invoice_need==='pending'&&!item.need_lock)return ['确认开票需求','need']
    if(finance&&needsTax)return ['补充税号','invoice']
    if(finance&&!item.titles?.length&&item.hold?.includes('抬头'))return ['补充抬头','invoice']
    if(eligible)return [stage==='returned'?'重新申请':'申请开票','request']
    return ['查看原因','request']
  }
  if(cash?.bill){
    if(cash.issue||cash.excess>0)return ['核对应收','receivable']
    if(cash.balance>0)return [cash.owner?'跟进回款':'认领催款','collect']
    if(cash.balance===0)return ['查看收款','collect']
  }
  if(cash?.can_confirm)return ['确认应收','receivable']
  return [stage==='exempt'?'查看原单':'查看进度',stage==='exempt'?'source':'request']
}

export function OrderProgress({entry,finance,run,saving,downstream}){
  const [label,target]=orderStep(entry,finance&&(!downstream||entry.priced))
  const cash=finance&&entry.item.payment
  const state=!entry.priced?'待核价':!cash?'已核价':cash.issue||cash.excess>0?'回款待复核':
    !cash.bill?cash.can_confirm?'应收待确认':'已核价':cash.balance===0?'已结清':
    Number.isSafeInteger(cash.balance)?'未收 '+money(cash.balance):'待核对'
  return <div className="ow-next">
    {cash&&(cash.bill||cash.can_confirm)&&target!=='collect'&&target!=='receivable'?
      <button type="button" onClick={()=>run(cash.bill?'collect':'receivable')} disabled={saving}>{state}</button>:<small>{state}</small>}
    <Button kind={target==='source'||label==='查看收款'?'link':'soft'} disabled={saving}
      onClick={()=>run(target)}>{label}</Button>
  </div>
}

export function StatusCells({entry,finance,saving,compare,open,action,act,onChange,hasProgress=false,downstream=false}){
  const {item,row,priced,need,incoming,names,stage,eligible}=entry
  const [label,tone]=invoiceStages[stage]||invoiceStages.blocked
  const locked=item.need_lock||(!['none','unpriced','returned'].includes(item.status)&&'申请处理中或已开票')
  const nameTone=names==='品名不一致'?'danger':names==='异名已审核'||names==='品名一致'?'ok':''
  return <div className={downstream?'ow-bills ow-sales':'ow-bills'}>
    {!downstream&&<div>
      <span className="ow-mobile-caption">进项票 / 品名</span>
      <Tag tone={incoming==='已收票'?'green':priced?'amber':'gray'}>{incoming}</Tag>
      {priced&&<button type="button" className={'ow-compare '+nameTone} onClick={compare}
        aria-label={'品名对照 '+row.order_no+' '+row.sku+' '+names}>{names} ›</button>}
      {finance&&(!priced&&locked?<small className="ow-locked">{locked}</small>:
        <Button kind="link" onClick={open} disabled={saving}>
          {incoming==='进项草稿'?(priced?'核对进项草稿':'查看草稿'):!priced?'先录进项':incoming==='已收票'?'查看进项':'登记进项'}</Button>)}
    </div>}
    <div>
      <span className="ow-mobile-caption">下游需求 / 开票进度</span>
      <select id={'ow-need-'+entry.source?.line_id} aria-label={'下游开票需求 '+row.order_no+' '+row.sku} value={need}
        disabled={saving||!!locked||!Object.hasOwn(invoiceNeeds,item.invoice_need)}
        title={locked||'仅保存本行开票需求，不提交申请'} onChange={e=>onChange(e.target.value)}>
        {Object.entries(invoiceNeeds).map(([value,name])=><option value={value} key={value}
          disabled={!!item.distribution_hold&&['normal','special'].includes(value)}>{name}</option>)}
      </select>
      {stage==='exempt'?<small>不进入开票池</small>:item.distribution_hold?<small title={item.distribution_hold}>分销待核</small>:!priced&&finance?
        <small>{locked?'暂不可申请':need==='pending'?'可先选需求':'已记录需求'}</small>:<>
        <Tag tone={tone}>{label}</Tag>
        {(!hasProgress||orderStep(entry,finance)[0]!==action)&&<Button kind="link" onClick={act} disabled={saving}>{action}</Button>}
      </>}
    </div>
  </div>
}

export function NameComparison({entry,finance,close,open}){
  const {row,item,names,incoming,need}=entry
  const mapping=item.name_map
  const product=mapping?.product
  const actual=incoming==='已收票'
  const details=[
    ['销售单原品名',row.goods_name],
    [actual?'供方进项票品名':'供方预填品名',item.incoming_name||mapping?.incoming],
    ...(actual&&mapping?.incoming&&mapping.incoming!==item.incoming_name?
      [['已审核的供方品名',mapping.incoming]]:[]),
    ['吉客云库存品名',[product?.name,product?.spec].filter(Boolean).join(' · ')],
    ['内部台账品名',mapping?.ledger||row.goods_name],
    [need==='none'?'下游开票需求':'下游开票品名',need==='none'?'无需开票':mapping?.outgoing||row.goods_name]
  ]
  return <Drawer title="销售单品名对照" subtitle={row.order_no+' · '+(item.sku||row.sku||'货号待核')}
    onClose={close} className="ow-name-comparison"
    footer={<><Button onClick={close}>返回销售单</Button>
      {finance&&<Button kind="soft" onClick={()=>open('incoming')}>{actual?'核对进项':'登记进项'}</Button>}
      {finance&&<Button kind="primary" onClick={()=>open('aliases')}>四方品名</Button>}</>}>
    <div className="row"><Tag tone={actual?'green':'amber'}>{incoming}</Tag>
      <Tag tone={names==='品名不一致'?'red':names==='待核对'?'amber':'green'}>{names}</Tag></div>
    {finance?<><dl>{details.map(([title,value])=><div key={title}><dt>{title}</dt><dd>{value||'待核对'}</dd></div>)}</dl>
      <p className="sub">保留销售单原名。未设置映射时，台账与下游开票品名沿用原名。{!actual&&'预填品名不能代替收票登记。'}</p>
    </>:<p>销售单原品名　{row.goods_name}。供方及开票明细请联系财务核对。</p>}
  </Drawer>
}
