import React,{useState} from 'react'
import {Button,money} from './ui.jsx'

const dimensions=['client','brand','platform','business_type']
const fees=['freight','packing','other']
const scopeOf=r=>Object.fromEntries(dimensions.map(k=>[k,r[k]]))
const scopeName=r=>dimensions.map(k=>r[k]||'全部').join(' / ')
const amounts=r=>'运费 '+money(r.freight)+' · 包装 '+money(r.packing)+' · 其他 '+money(r.other)
const contractLabel=c=>'供货 '+money(c.supply)+'（'+c.supply_ref+'） · 对下 '+money(c.sale)+'（'+c.sale_ref+'）'
const parse=s=>/^\d{1,12}(\.\d{1,2})?$/.test(s)?Math.round(Number(s)*100):null

export function pricingPreview(data,row,p){
  const day=row.ordered_at.slice(0,10)
  const contracts=(data.contracts||[]).filter(r=>r.client===p.client.trim())
  const contract=contracts.find(r=>r.sku===(p.sku||'').trim()&&r.starts<=day&&day<=r.ends)
  const rules=(data.cost_rules||[]).filter(r=>dimensions.every(k=>!r[k]||r[k]===(p[k]||'').trim()))
  const weight=r=>dimensions.filter(k=>r[k]).length
  rules.sort((a,b)=>weight(b)-weight(a))
  const conflict=rules.length>1&&weight(rules[0])===weight(rules[1])
  const rule=conflict?null:rules[0]
  const costs=rule?Object.fromEntries(fees.map(k=>[k,rule[k]*(rule.basis==='unit'?row.qty:1)])):null
  return {contract,missing:contracts.length>0&&!contract,rule,costs,conflict}
}

export function PricingRules({data,save,fields,yuan,value}){
  const [p,edit]=useState({client:'',sku:'',starts:'',ends:'',supply:'',sale:'',supply_ref:'',sale_ref:''})
  const [c,set]=useState({client:'',brand:'',platform:'',business_type:'',basis:'line',freight:'',packing:'',other:'',note:''})
  const [remove,pick]=useState(null)
  const f=fields(p,edit),g=fields(c,set)
  return <>
    <section className="sd-section">
      <h3>合同价格核对</h3>
      <p className="sub">按上下游合同分别填入单价和凭据编号。按客户、SKU、下单日核对，含起止日。相同起始日保存会替换原规则，已核订单保留当时的依据。</p>
      <fieldset className="sd-grid">
        {f('client','合同客户')}{f('sku','合同 SKU')}{f('starts','合同开始',{type:'date'})}{f('ends','合同结束',{type:'date'})}
        {f('supply','合同供货价（元）',{money:true})}{f('supply_ref','供货合同依据')}
        {f('sale','合同对下价（元）',{money:true})}{f('sale_ref','对下合同依据')}
        <Button kind="primary" onClick={()=>save('contract_price',()=>({...p,supply:value(p.supply),sale:value(p.sale)}))}>保存合同价格</Button>
      </fieldset>
      {data.contracts?.length?data.contracts.map((r,i)=><div className="sd-hint" key={i}>
        <b>{r.client} / {r.sku}</b> · {r.starts} 至 {r.ends}<p>{contractLabel(r)}</p>
        <Button onClick={()=>edit({...r,supply:yuan(r.supply),sale:yuan(r.sale)})}>编辑合同价格</Button>
      </div>):<small>尚未录入合同。没有对应凭据的订单会标为未核合同。</small>}
    </section>
    <section className="sd-section">
      <h3>内部成本规则</h3>
      <p className="sub">客户、品牌、平台、业务类型至少填一项，其余留空表示不限。匹配项多的优先，同级冲突会拦截。相同条件保存会更新规则。新核价行自动补齐空白成本，已登记行不追溯。</p>
      <fieldset className="sd-grid">
        {g('client','适用客户')}{g('brand','适用品牌')}{g('platform','适用平台')}{g('business_type','适用业务类型')}
        <label>计费单位<select value={c.basis} onChange={e=>set({...c,basis:e.target.value})}>
          <option value="line">每行</option><option value="unit">每件</option>
        </select></label>
        {g('freight','规则运费（元）',{money:true})}{g('packing','规则包装费（元）',{money:true})}
        {g('other','规则其他费用（元）',{money:true})}{g('note','成本依据')}
        <Button kind="primary" onClick={()=>save('cost_rule',()=>({...c,freight:value(c.freight),packing:value(c.packing),other:value(c.other)}))}>保存成本规则</Button>
      </fieldset>
      {data.cost_rules?.map((r,i)=><div className="sd-hint" key={i}>
        <b>{scopeName(r)}</b><p>{r.basis==='unit'?'每件':'每行'} · {amounts(r)} · {r.note}</p>
        <Button onClick={()=>set({...r,...Object.fromEntries(fees.map(k=>[k,yuan(r[k])]))})}>编辑成本规则</Button>
        {remove===r?<><Button onClick={()=>save('remove_cost_rule',()=>({...scopeOf(r),confirmed:true}))}>确认停用</Button>
          <Button onClick={()=>pick(null)}>取消停用</Button></>:<Button onClick={()=>pick(r)}>停用</Button>}
      </div>)}
    </section>
  </>
}

export function LineChecks({data,row,p,set,matched,yuan}){
  const {contract,missing,rule,costs,conflict}=pricingPreview(data,row,p)
  const supply=parse(p.supply),sale=parse(p.sale)
  const line=data.line
  const changed=!line||line.sku!==p.sku.trim()||line.client!==p.client.trim()||line.sale!==sale||line.supply!==supply
  const delta=sale!==null&&row.sale_cents!=null?sale*row.qty-row.sale_cents:null
  const issues=[...(data.variance_issues??data.suggestion?.variance_issues??[])]
  const amountIssue='吉客云单价与商品销售金额不一致'
  if(!issues.includes(amountIssue)&&row.source_sale_unit_cents!=null&&row.sale_cents!=null&&row.source_sale_unit_cents*row.qty!==row.sale_cents)issues.push(amountIssue)
  if(missing)issues.push('该客户下单日无适用 SKU 合同')
  for(const [source,label] of [[contract,'合同'],[matched,'价目']]){
    if(source&&supply!==null&&source.supply!==supply)issues.push('供货价与'+label+'不符')
    if(source&&sale!==null&&source.sale!==sale)issues.push('对下价与'+label+'不符')
  }
  if(sale===0||supply===0)issues.push('存在零价')
  if(sale!==null&&delta!==0)issues.push(delta===null?'原单销售金额缺失':'对下合计与原单销售金额不符')
  return <div className="sd-hint sd-wide">
    <b>下单日合同</b> · {contract?contractLabel(contract):'未核合同'}
    {contract&&<Button kind="link" onClick={()=>set({...p,supply:yuan(contract.supply),sale:yuan(contract.sale)})}>应用合同价</Button>}
    <p>原单销售金额 {row.sale_cents==null?'缺失':money(row.sale_cents)} · 对下合计 {sale==null?'待填':money(sale*row.qty)} · 对下减原单 {delta==null?'待核':money(delta)}</p>
    {(changed||!line?.price_check?.confirmed)&&!!issues.length&&<label className="sd-ar-check"><input type="checkbox" checked={p.confirm_variance}
      onChange={e=>set({...p,confirm_variance:e.target.checked})}/>已复核{issues.join('、')}，并在备注说明原因</label>}
    {!changed&&!issues.length&&!line?.price_check?.contract&&contract&&<label className="sd-ar-check"><input type="checkbox" checked={p.confirm_variance}
      onChange={e=>set({...p,confirm_variance:e.target.checked})}/>将当前合同依据补录到这笔核价记录</label>}
    {changed&&!matched&&!contract&&<p>无适用合同和价目，须在备注中填写定价依据。</p>}
    {conflict&&<p role="alert">内部成本规则同级冲突，请先调整规则。</p>}
    {rule?<><p>匹配成本 · {scopeName(rule)} · {rule.basis==='unit'?'按件':'按行'} · {rule.note}</p>
      <p>整行 {amounts(costs)} <Button kind="link" onClick={()=>set({...p,apply_costs:true,...Object.fromEntries(fees.map(k=>[k,yuan(costs[k])]))})}>应用成本规则</Button></p>
      <small>新单空白成本自动带入。手动覆盖须备注原因，已核订单可点击重新套用。</small></>:!conflict&&<small>未匹配成本规则，按手填费用核算。</small>}
  </div>
}

export function SavedCheck({line,detail=false}){
  const check=line.price_check,cost=line.cost_check
  const missing=!check?.contract
  return <div className="sub">
    <span>{missing?'未核合同':check.issues.length?'合同已比对':'合同与原单一致'}</span>
    {!!check?.issues.length&&<span className="sd-warn"> · {check.confirmed?'差异已确认':'有差异待核'}</span>}
    {detail&&<>
      {check?.contract&&<p>登记时合同 · {contractLabel(check.contract)}</p>}
      {!!check?.issues.length&&<p>{check.issues.join('、')} {check.confirmed&&' · '+check.actor+' · '+check.reason}</p>}
      {cost?.rule&&<p>登记时成本 · {scopeName(cost.rule)} · {cost.rule.basis==='unit'?'每件':'每行'} {amounts(cost.rule)} · {cost.rule.note}
        {cost.overrides.length>0&&' · 手填覆盖 · '+cost.actor+' · '+cost.reason}</p>}
    </>}
  </div>
}
