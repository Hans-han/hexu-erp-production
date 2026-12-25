import React,{useState} from 'react'
import {Button,money} from './ui.jsx'

const empty={owner:'',spend:'',evidence:''}
function cents(text){
 if(text==='')return null
 if(!/^\d{1,12}(\.\d{1,2})?$/.test(text))throw Error('本行投放分摊请填写非负金额，最多两位小数。')
 const [yuan,part='']=text.split('.')
 return Number(yuan)*100+Number(part.padEnd(2,'0'))
}

export default function SalesAttribution({data,edit,save,busy}){
 const line=data.line
 const a=line?.attribution
 const fromOrder=data.live?.row?.source_salesperson||line?.source?.source_salesperson||''
 const initial={owner:a?.owner||fromOrder,spend:Number.isSafeInteger(a?.spend)?(a.spend/100).toFixed(2):'',evidence:a?.evidence||''}
 const [draft,set]=useState(initial)
 if(!line||!data.rights.finance)return null
 const locked=!edit||!!line.hold||line.closed
 const changed=Object.keys(initial).some(k=>draft[k]!==initial[k])
 function input(key){
   return {value:draft[key],onChange:e=>set({...draft,[key]:e.target.value})}
 }
 return <section className="sd-section" aria-label="销售归属与投放">
   <div className="between"><h3>销售归属与投放</h3><small>{a?.owner||(fromOrder?fromOrder+' · 吉客云原单':'待分配')} · {a?.spend==null?'未分摊':money(a.spend)}</small></div>
   <small>只填分给本商品行的广告费，留空表示未知。用于核对，不改变毛利、应收和开票金额。</small>
   <fieldset className="sd-grid" disabled={locked||busy}>
     <label>销售负责人<input {...input('owner')} maxLength={60} placeholder="待分配"/></label>
     <label>本行投放分摊（元）<input {...input('spend')} inputMode="decimal" maxLength={15} placeholder="未分摊"/></label>
     <label className="sd-wide">分摊依据<input {...input('evidence')} maxLength={180} placeholder="填写投放金额时必填，如账户、期间和分摊比例"/></label>
     <div className="row sd-wide">
       <Button type="button" kind="primary" disabled={!changed} onClick={()=>save('attribution',()=>({...draft,owner:draft.owner.trim()===fromOrder?'':draft.owner.trim(),spend:cents(draft.spend.trim())}))}>保存销售归属</Button>
       <Button type="button" onClick={()=>set(fromOrder?{...draft,owner:fromOrder}:empty)}>{fromOrder?'恢复原单归属':'清空填写'}</Button>
       {changed&&<Button type="button" kind="link" onClick={()=>set(initial)}>撤销修改</Button>}
     </div>
   </fieldset>
 </section>
}
