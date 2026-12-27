import {NameSummary} from './FourNames.jsx'
import React,{useState} from 'react'
import {Button,money} from './ui.jsx'
import './invoiceBatch.css'

const id=r=>r.source.line_id
const maxRows=50
const quantity=v=>/^\d{1,9}$/.test(v)&&Number(v)>0
const blank=()=>({title_id:'',in_no:'',incoming:'',in_qty:'',in_amount:'',in_diff_reason:'',in_diff_confirmed:false,note:''})

function canApply(r){
 return r.invoice_need!=='none'&&!r.invoice&&!r.closed&&!r.hold&&!r.has_adjustment&&
   r.source.status==='9090'&&!!r.source.goods_name&&!r.pending&&r.net>0&&r.invoice_qty>0
}

// A direct application accepts new evidence only. The finance inbox can
// additionally reference previously recorded receipts without retyping them.
export function eligible(r){
 return canApply(r)&&!r.incoming_invoice&&['普票','专票'].includes(r.invoice_kind)
}

export function reviewEligible(r){
 return r.status==='pending'&&r.invoice_request?.status==='pending'&&
   canApply(r)&&['普票','专票'].includes(r.invoice_kind)&&
   (!r.incoming_invoice||r.incoming_invoice.confirmed===true)
}

export function reviewDraft(row){
 const req=row.invoice_request,receipt=row.incoming_invoice
 const d={...blank(),title_id:req.title_id,note:req.note||'',incoming:row.name_map?.incoming||''}
 if(!receipt)return d
 return {...d,in_no:receipt.in_no||'',incoming:receipt.incoming||'',in_qty:String(receipt.in_qty??''),
   in_amount:Number.isSafeInteger(receipt.in_amount)?(receipt.in_amount/100).toFixed(2):'',
   receipt_qty:String(receipt.receipt_qty??''),receipt_ref:receipt.receipt_ref||'',
   in_diff_reason:receipt.in_diff_reason||'',in_diff_confirmed:receipt.in_diff_confirmed===true}
}

function cents(raw){
 const m=/^(\d{1,12})(?:\.(\d{1,2}))?$/.exec(raw.trim())
 if(!m)return null
 const value=Number(m[1])*100+Number((m[2]||'').padEnd(2,'0'))
 return value<=1e13?value:null
}

const numberOf=d=>d.in_no.trim().toUpperCase()

export function groupFaces(rows,marks){
 const groups=new Map()
 for(const row of rows){
   const draft=marks[id(row)],number=numberOf(draft)
   if(!number)continue
   if(!groups.has(number))groups.set(number,{number,ids:[],supply:0,amount:0,missing:false,missingSupplier:false,diff:false,
      face:draft.in_face_amount||'',reason:draft.in_face_reason||'',suppliers:new Set()})
   const group=groups.get(number),amount=cents(draft.in_amount)
   group.ids.push(id(row))
   const supplier=(row.incoming_invoice?.supplier||row.name_map?.supplier)?.trim()
   if(supplier)group.suppliers.add(supplier)
   else group.missingSupplier=true
   group.supply+=row.supply_total
   if(amount===null)group.missing=true
   else{
     group.amount+=amount
     if(amount!==row.supply_total)group.diff=true
   }
 }
 for(const g of groups.values()){
   if(!g.diff)continue
   g.balanced=g.ids.length>1&&!g.missing&&!g.missingSupplier&&g.suppliers.size===1&&g.amount===g.supply&&g.amount>0
   g.ready=g.balanced&&cents(g.face)===g.amount&&!!g.reason.trim()&&g.reason.length<=200
   g.confirmed=g.ready&&g.ids.every(k=>marks[k].in_face_confirmed===true&&
      marks[k].in_face_amount===g.face&&marks[k].in_face_reason===g.reason)
 }
 return groups
}

export const clearFaceChecks=marks=>Object.fromEntries(Object.entries(marks).map(([k,d])=>
 [k,d.in_face_confirmed?{...d,in_face_confirmed:false}:d]))

export function IncomingGroups({groups,marks,update}){
 return Array.from(groups.values()).filter(g=>g.diff).map(g=>{
   const change=patch=>{
     const next={...marks}
     for(const k of g.ids)next[k]={...marks[k],in_face_amount:g.face,in_face_reason:g.reason,in_face_confirmed:false,...patch}
     update(next,true)
   }
   return <article key={g.number}>
    <strong>进项整票核对 · {g.number} · {g.ids.length} 行</strong>
    <p>供货合计 {money(g.supply)} · 进项合计 {g.missing?'待补齐':money(g.amount)}
      {!g.missing&&' · 差额 '+money(g.amount-g.supply)}</p>
    {!g.balanced&&<p className="sd-error">{g.suppliers.size>1?'不能跨供应商抵差。':g.missingSupplier?'请先在四方品名映射中核对每行的供应商，再做整票抵差。':'请一次选全同一张票的明细，进项合计须等于供货合计。'}</p>}
    <div className="ib-fields">
      <label>票面总额（元）<input autoComplete="off" inputMode="decimal" maxLength={15} value={g.face} onChange={e=>change({in_face_amount:e.target.value})}/></label>
      <label>行金额差异说明<input maxLength={200} value={g.reason} onChange={e=>change({in_face_reason:e.target.value})}/></label>
    </div>
    {g.face&&cents(g.face)!==g.amount&&<small className="sd-error">票面总额与进项明细合计不一致</small>}
    <label className="ib-check"><input type="checkbox" checked={g.confirmed} disabled={!g.ready}
     onChange={e=>change({in_face_confirmed:e.target.checked})}/>已核实同一供应商、完整明细和整票总额，确认保留行金额差异</label>
   </article>
 })
}

export function checkRow(row,draft,titles,group){
 const t=titles.find(t=>t.id===Number(draft.title_id)&&t.client===row.client)
 const amount=cents(draft.in_amount)
 const receipt=!!(draft.receipt_qty||draft.receipt_ref)
 const receiptOK=/^\d{1,9}$/.test(draft.receipt_qty)&&!!draft.receipt_ref?.trim()
 const diff=quantity(draft.in_qty)&&(Number(draft.in_qty)!==row.source.qty||
   (receiptOK&&Number(draft.in_qty)!==Number(draft.receipt_qty)))
 const errors=[]
 const saved=row.incoming_invoice
 if(!eligible(row)&&!(saved&&reviewEligible(row)))errors.push('本行已不可申请')
 if(saved&&reviewEligible(row)){
   const req=row.invoice_request
   if(Object.entries(reviewDraft(row)).some(([k,v])=>draft[k]!==v))errors.push('已登记进项不可覆盖，请重新核对')
   if(group?.diff||amount!==row.supply_total)errors.push('已登记进项不能参与整票抵差')
   if(!saved.supplier||row.name_map&&saved.supplier!==row.name_map.supplier)errors.push('请核对进项供应商')
   if(req.title!==t?.title||req.kind!==row.invoice_kind||req.qty!==row.invoice_qty||req.amount!==row.net)
     errors.push('申请内容发生变化，请退回重提')
 }
 if(!t?.title)errors.push('请选择客户抬头')
 else if(row.invoice_kind==='专票'&&!t.tax)errors.push('专票需有税号的抬头')
 if(!/^[A-Za-z0-9][A-Za-z0-9_/-]{0,63}$/.test(draft.in_no.trim()))errors.push('请核实进项票号')
 if(!draft.incoming.trim()||draft.incoming.trim()!==(row.name_map?.incoming||saved?.incoming||row.source.goods_name))errors.push(row.name_map?'进项品名须与映射一致':'进项品名须与台账一致')
 if(!quantity(draft.in_qty))errors.push('请填正整数件数')
 if(receipt&&!receiptOK)errors.push('请成对填写实际收货件数和凭证')
 if(amount===null||(!group?.diff&&amount!==row.supply_total))errors.push('进项行金额须与供货额一致')
 if(group?.diff&&!group.confirmed)errors.push('请完成下方整票核对')
 if(diff&&(!draft.in_diff_confirmed||!draft.in_diff_reason.trim()))errors.push('请复核并说明数量差异')
 const entry=errors.length?null:{line_id:id(row),title_id:t.id,in_no:draft.in_no.trim(),
    incoming:draft.incoming.trim(),in_qty:Number(draft.in_qty),in_amount:amount,
    ...(receipt?{receipt_qty:Number(draft.receipt_qty),receipt_ref:draft.receipt_ref.trim()}:{}),
    ...(group?.diff?{in_face_amount:group.amount,in_face_confirmed:true,in_face_reason:group.reason.trim()}:{}),
    in_diff_reason:diff?draft.in_diff_reason.trim():'',in_diff_confirmed:diff,note:draft.note.trim()}
 return {entry,errors,diff}
}

export function collectBatch(rows,marks,titles,confirmed,reuseConfirmed=false){
 if(!confirmed||!rows.length||rows.length>maxRows||new Set(rows.map(id)).size!==rows.length)
   throw Error('请核对并确认 1 至 50 行开票申请')
 const groups=groupFaces(rows,marks)
 const entries=rows.map(r=>{
   const result=checkRow(r,marks[id(r)],titles,groups.get(numberOf(marks[id(r)])))
   if(!result.entry)throw Error(r.source.order_no+' · '+result.errors.join('、'))
   if(r.incoming_invoice){
     if(reuseConfirmed!==true||confirmed!==true)throw Error('请核实沿用的已登记进项，再确认审核')
     return {line_id:id(r),reuse_incoming:true,review_confirmed:true}
   }
   return result.entry
 })
 return {entries}
}

// Exact keys keep the pasted lines independent of display order.
export function pasteRows(text,selected,marks){
 const lines=text.trimEnd().split(/\r?\n/)
 if(!text.trim()||lines.length>maxRows)throw Error('请粘贴 1 至 50 行')
 const changed=new Set(),next={...marks}
 lines.forEach((str,i)=>{
   const cells=str.split('\t').map(v=>v.trim())
   const error=message=>{throw Error('粘贴第 '+(i+1)+' 行 · '+message)}
   if(cells.length!==6||cells.some(v=>!v))error('请完整填写六列')
   const [order,sku,in_no,incoming,in_qty,in_amount]=cells
   const matches=selected.filter(r=>r.source.order_no===order&&r.sku===sku)
   if(matches.length!==1)error('已选行中订单号与 SKU 无法唯一匹配，请逐行核对')
   if(matches[0].incoming_invoice)error('本行已有登记进项，请勿覆盖')
   const key=id(matches[0])
   if(changed.has(key))error('订单和 SKU 重复')
   if(in_no.length>64||incoming.length>120||!quantity(in_qty)||cents(in_amount)===null)error('请检查票号、品名、件数和金额格式')
   changed.add(key)
   next[key]={...marks[key],in_no,incoming,in_qty,in_amount,in_diff_confirmed:false,in_diff_reason:''}
 })
 return clearFaceChecks(next)
}

function Titles({titles,value,onChange}){
 return <select value={value} onChange={e=>onChange(e.target.value)}>
   <option value="">请选择抬头</option>
   {titles.map(t=><option value={t.id} key={t.id}>{t.title} · {t.tax||'无税号'}</option>)}
 </select>
}

function Application({data,save,busy,choose}){
 const [q,search]=useState(''),[marks,setMarks]=useState({}),[confirmed,confirm]=useState(false)
 const [number,setNumber]=useState(''),[title,setTitle]=useState(''),[text,paste]=useState(''),[problem,fail]=useState('')
 const rows=data.rows.filter(eligible),titles=data.invoice_titles||[]
 const recorded=data.rows.filter(r=>r.incoming_invoice&&canApply(r))
 const selected=rows.filter(r=>marks[id(r)])
 const sameClient=selected.length>0&&selected.every(r=>r.client===selected[0].client)
 const choices=sameClient?titles.filter(t=>t.client===selected[0].client):[]
 const match=r=>[r.source.order_no,r.sku,r.source.goods_name,r.client,r.brand,r.incoming_invoice?.incoming,r.incoming_invoice?.in_no]
   .some(s=>s?.toLowerCase().includes(q.trim().toLowerCase()))
 const matches=rows.filter(match),single=recorded.filter(match)
 const update=(next,review=false)=>{setMarks(review?next:clearFaceChecks(next));confirm(false);fail('')}
 const toggle=r=>{
   const key=id(r),next={...marks}
   if(next[key])delete next[key]
   else next[key]={...blank(),incoming:r.name_map?.incoming||''}
   update(next);setTitle('')
 }
 const fill=patch=>{
   const key=Object.keys(patch)[0]
   update(Object.fromEntries(Object.entries(marks).map(([k,d])=>[k,d[key]?d:{...d,...patch}])))
 }
 const groups=groupFaces(selected,marks)
 const checks=selected.map(row=>checkRow(row,marks[id(row)],titles,groups.get(numberOf(marks[id(row)]))))
 const incomplete=checks.filter(c=>!c.entry).length
 const total=k=>selected.reduce((sum,r)=>sum+r[k],0)
 const applyPaste=()=>{
   try{update(pasteRows(text,selected,marks));paste('')}
   catch(e){fail(e.message)}
 }
 return <details className="ib">
   <summary>批量开票申请 · 本批可选 {rows.length} 行{selected.length>0?' · 已选 '+selected.length+' 行':''}</summary>
   <fieldset disabled={busy} className="ib-body">
    <p>先在对账单选票种。仅列已完成、未申请且无待核问题的商品，最多 50 行。切换对账批次或变更票种会重置草稿。</p>
    {(!!rows.length||!!recorded.length)&&<>
     <input type="search" aria-label="搜索可申请商品" placeholder="搜订单号、客户、品牌、SKU 或品名" value={q} onChange={e=>search(e.target.value)}/>
     {!!single.length&&<details open={!matches.length}>
      <summary>已登记进项 · {single.length} 行请逐行申请</summary>
      <p>打开商品行可沿用已核进项，无需重填。{selected.length>0&&'请先提交批量草稿或移出已选行。'}</p>
      <div className="ib-pick">{single.map(r=><div className="between" key={id(r)}>
        <span>{r.client} · {r.source.order_no} · {r.sku} · {r.source.goods_name} · 进项 {r.incoming_invoice.in_no}</span>
        {choose&&<Button kind="link" disabled={selected.length>0} onClick={()=>choose(r.source,'invoice')}>打开商品行</Button>}
      </div>)}</div>
     </details>}
     {!matches.length&&!single.length&&<p>没有匹配的商品</p>}
     {!!matches.length&&<div className="ib-pick">
      {matches.map(r=><label key={id(r)}><input type="checkbox" checked={!!marks[id(r)]}
        disabled={selected.length>=maxRows&&!marks[id(r)]} onChange={()=>toggle(r)}/>
        <span>{r.client} · {r.source.order_no} · {r.sku} · {r.source.goods_name}</span>
        <b>{r.invoice_kind} · {money(r.net)}</b></label>)}
     </div>}
     {!!selected.length&&<>
      <div className="sd-hint">已选 {selected.length} 行 · 供货合计 {money(total('supply_total'))} · 销项申请 {money(total('net'))} · {incomplete} 行待补</div>
      <div className="ib-shared">
       <label>同一进项票号<input autoComplete="off" value={number} maxLength={64} onChange={e=>setNumber(e.target.value)}/></label>
       <Button disabled={!number.trim()} onClick={()=>{fill({in_no:number.trim()});setNumber('')}}>填入空白票号</Button>
       {sameClient&&<>
        <label>{selected[0].client} 的抬头<Titles titles={choices} value={title} onChange={setTitle}/></label>
        <Button disabled={!title} onClick={()=>{fill({title_id:title});setTitle('')}}>填入空白抬头</Button>
       </>}
      </div>
      <details><summary>从 Excel 粘贴进项明细</summary>
       <label>按以下顺序粘贴六列，不含表头。匹配的已选行会替换原进项信息并清除数量差异确认。
        <textarea rows={3} maxLength={40000} placeholder="订单号　SKU　进项票号　进项品名　件数　本行金额（元）"
         value={text} onChange={e=>{paste(e.target.value);confirm(false);fail('')}}/>
       </label>
       <Button disabled={!text.trim()} onClick={applyPaste}>按订单号与 SKU 填入</Button>
       {problem&&<p role="alert">{problem}</p>}
      </details>
      {selected.map((r,i)=>{
        const key=id(r),d=marks[key],check=checks[i],options=titles.filter(t=>t.client===r.client)
        const change=patch=>update({...marks,[key]:{...d,...patch}})
        const field=(name,label,size,mode='text')=><label>{label}
         <input maxLength={size} autoComplete="off" inputMode={mode} value={d[name]??''} onChange={e=>change({[name]:e.target.value,
           ...(['in_no','incoming','in_qty','in_amount','receipt_qty','receipt_ref','in_diff_reason'].includes(name)?{in_diff_confirmed:false}:{})})}/></label>
        return <article key={key}>
         <div className="between"><strong>{i+1} · {r.client} · {r.source.order_no} · {r.sku}</strong><Button kind="link" onClick={()=>toggle(r)}>移出申请</Button></div>
         <NameSummary mapping={r.name_map}/><p>{r.source.goods_name} · 原单 {r.source.qty} 件 · 供货 {money(r.supply_total)} · {r.invoice_kind}申请 {r.invoice_qty} 件 {money(r.net)}</p>
         <div className="ib-fields">
          <label>客户抬头<Titles titles={options} value={d.title_id} onChange={title_id=>change({title_id})}/></label>
          {field('in_no','进项票号',64)}{field('incoming','进项品名',120)}
          {field('in_qty','进项件数',9,'numeric')}{field('in_amount','进项行金额（元）',15,'decimal')}{field('note','备注（选填）',200)}
          {field('receipt_qty','实际收货件数（选填）',9,'numeric')}{field('receipt_ref','收货凭证号（有实收时必填）',120)}
         </div>
         {!options.length&&<p className="sd-error">请在该客户的商品行先登记发票抬头。</p>}
         {check.diff&&<>
          {field('in_diff_reason','数量差异说明',200)}
          <label className="ib-check"><input type="checkbox" checked={d.in_diff_confirmed}
           onChange={e=>change({in_diff_confirmed:e.target.checked})}/>已核实进项总额一致，保留实际件数</label>
         </>}
         <small>{check.errors.join(' · ')||'本行核对通过'}</small>
        </article>
      })}
      <IncomingGroups {...{groups,marks,update}}/>
      {!!text.trim()&&<p role="alert">仍有未应用的粘贴内容，请先填入或清空。</p>}
      <label className="ib-check"><input type="checkbox" disabled={!!incomplete||!!text.trim()} checked={confirmed} onChange={e=>confirm(e.target.checked)}/>
       已逐行核实进项、票种及抬头，确认提交 {selected.length} 行，共 {money(total('net'))}。本操作仅提交内部申请。</label>
      <div><Button kind="primary" disabled={!confirmed||!!incomplete||!!text.trim()} onClick={()=>save('invoice_batch',()=>collectBatch(selected,marks,titles,confirmed))}>提交批量开票申请</Button></div>
     </>}
    </>}
   </fieldset>
 </details>
}

export default function InvoiceBatch(props){
 const {data}=props
 if(!data.rights?.finance||!props.save)return null
 return <Application key={JSON.stringify([data.version,data.segment])} {...props}/>
}
