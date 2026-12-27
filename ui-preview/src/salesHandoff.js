// A read-only handoff model; each action opens an existing, permission-checked form.
const financeRole='财务'
const salesRole='销售'

export function salesHandoff({item,line,row,finance,sales,financeWrite=finance,canCollect=false,pendingAdjustment=false}){
 const queue=(state,owner,reason,action=null)=>({state,owner,reason,action})
 const open=(target,label)=>({target,label})
 const invoiceLink=(label)=>open('invoice',label)
 const reviewSource=finance?open('price','去核对原单') : null
 const invoice=(()=>{
   if(line?.hold)return queue('原单待复核',financeRole,'原单与登记记录需要核对，暂不可推进。',reviewSource)
   if(pendingAdjustment)return queue('跨期调整待审批','另一位财务或管理员','审批完成后再核对开票。',finance?open('after','查看调整单'):null)
   if(line?.closed&&['none','returned','unpriced'].includes(item.status))
     return queue('原月已关账',financeRole,'历史行仅供查阅；后续变动走当期调整。',finance?open('after','查看调整入口'):null)
   if(item.status==='blocked')return queue('开票需复核',financeRole,item.hold||'请核对原单、申请或已登记的实票。',invoiceLink(finance?'去复核开票':'查看开票进度'))
   if(item.status==='issued')return queue('实票已回录',null,'本行已登记实票，不等同于已收款。',invoiceLink(finance?'查看实票':'查看开票进度'))
   if(item.status==='handoff')return queue('待回录实票',financeRole,'已登记交接，收到实票后按票面回录。',invoiceLink(financeWrite?'去回录实票':'查看开票进度'))
   if(item.status==='ready')return queue('待登记交接',financeRole,'审核已通过。实际交付后登记交接流水，不代表已开票。',invoiceLink(financeWrite?'去登记交接':'查看开票进度'))
   if(item.status==='pending'&&item.timeline?.some(t=>t.label==='财务签收'))
     return queue('财务已签收',financeRole,'正在等待审核，可查看签收人和日期。',invoiceLink(financeWrite?'去审核申请':'查看开票进度'))
   if(item.status==='pending')return queue('待财务审核',financeRole,'销售已提交申请；请核对资料，不要重复提交。',invoiceLink(financeWrite?'去审核申请':'查看开票进度'))
   if(item.invoice_need==='none')return queue('无需开票',null,'已明确无需下游开票；应收仍单独处理。')
   if(item.status==='unpriced')return queue('待核价',financeRole,'核价完成后才能申请；销售可先登记开票需求。',finance?open('price',financeWrite?'去核价':'查看核价'):sales?invoiceLink('去登记开票需求'):null)
   if(item.status==='returned')return queue('已退回，待处理',salesRole,item.invoice_request?.reason||'按退回原因补齐资料后重新提交。',invoiceLink(sales?'去看退回原因':'查看原申请'))
   if(item.hold?.includes('抬头')||(item.invoice_need==='special'&&item.titles?.length&&!item.titles.some(t=>t.has_tax)))
     return queue('待补开票资料',financeRole,'请核对客户抬头，专票须有税号。',invoiceLink(financeWrite?'去补开票资料':'查看开票进度'))
   if(item.hold)return queue('暂不可申请',financeRole,item.hold,invoiceLink(finance?'查看开票条件':'查看开票进度'))
   if(item.invoice_need==='pending')return queue('待确认开票需求',salesRole,'先确认无需开票、普票或专票，再提交申请。',invoiceLink(sales?'去确认需求':'查看开票需求'))
   if(item.status==='none')return queue('待销售提交',salesRole,'票种已登记，但尚未进入财务审核。',invoiceLink(sales?'去提交开票申请':'查看开票资料'))
   return queue('进度待核对',financeRole,'当前状态无法识别；不据此办理。')
 })()
 const payment=item.payment
 const bill=finance?line?.receivable?.bill:sales?line?.receivable_bill:null
 const receivableLink=label=>open('receivable',label)
 const cash=(()=>{
   if(line?.hold||pendingAdjustment||line?.invoice?.review)return queue('应收待复核',financeRole,'先处理本行原单、调整或票据异常，再确认余额。',line?.hold?reviewSource:finance?receivableLink('查看应收状态'):null)
   if(bill&&payment?.bill===bill){
     if(payment.issue||payment.excess>0)return queue('回款待复核',financeRole,'已有应收记录，但当前回款或余额有待核实。',receivableLink('去核对应收'))
     if(payment.balance===0)return queue('本池余额已结清',null,'以登记的核销凭证为准。',canCollect?open('collect','查看收款记录'):receivableLink('查看应收状态'))
     if(Number.isSafeInteger(payment.balance)&&payment.balance>0)return queue('尚有未收款',payment.owner||'应收待认领','按本单应收记录跟进，不以销售金额代替到账。',canCollect?open('collect',payment.owner?'去跟进回款':'查看并认领'):receivableLink('查看应收状态'))
   }
   if(bill)return queue('已登记应收','应收经办人','可查看本单应收记录；此处不推断未收金额。',canCollect?open('collect',sales?'去应收池跟进':'查看本单应收'):receivableLink('查看应收状态'))
   if(line?.closed)return queue('原月已关账',financeRole,'历史行不直接新增应收。',finance?open('after','查看调整入口'):null)
   if(!line)return queue('待核价',financeRole,'先完成核价；不把销售金额当欠款。',finance?open('price',financeWrite?'去核价':'查看核价'):null)
   if(row.status!=='9090')return queue('待订单完成','销售跟进订单','完成后再按凭据核对应收。')
   if(payment?.can_confirm)return queue('应收待确认',financeRole,'先核对是否实际欠款、到账记录及重复登记。',receivableLink(financeWrite?'去确认应收':'查看应收状态'))
   return queue('应收未确认',financeRole,'暂无已登记应收；不能据此判断客户是否欠款。',finance?receivableLink('查看应收状态'):null)
 })()
 return {invoice,cash,bill}
}
