import React from 'react'
import './invoicePath.css'

const steps=[['none','确认需求'],['pending','财务审核'],['ready','待开票'],['handoff','待回录'],['issued','已开票']]
const hints={
 all:'按商品行跟进。免票订单可单独登记上游进项。',
 unpriced:'可以先选票种。订单完成并核价后再提交申请。',
 returned:'查看退回原因，修改后重新申请。',
 blocked:'先复核原单、售后和发票差异，再继续处理。',
 pending:'核对购方抬头、票种、进项整票与销项明细。',
 ready:'按批次导出税局表，交给财务时登记流水号。下载不会开票。',
 handoff:'核实税局实际开票结果，按票面回录。请勿重复导入。',
 issued:'已登记实票。出现退款时保留原票，另行核对更正凭据。'
}
export default function InvoicePath({status,need,compact=false}){
 if(status==='exempt'||(need==='none'&&['none','unpriced'].includes(status)))return <small>无需开票 · 进项与回款仍可独立处理</small>
 const step=status==='returned'||status==='unpriced'?'none':status==='month'?'issued':status
 const index=steps.findIndex(([key])=>key===step)
 return <div className="hx-inv-path">
   <ol aria-label="下游开票流程">{steps.map(([key,label],i)=><li key={key} className={i<index?'done':''} aria-current={i===index?'step':undefined}>{label}</li>)}</ol>
   {!compact&&hints[status]&&<small>{hints[status]}</small>}
 </div>
}
