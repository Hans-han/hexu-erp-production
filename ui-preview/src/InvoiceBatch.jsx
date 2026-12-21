import {NameSummary} from './FourNames.jsx'
import React,{useState} from 'react'
import {Button,money} from './ui.jsx'
import './invoiceBatch.css'

const id=r=>r.source.line_id
const maxRows=50
const quantity=v=>/^\d{1,9}$/.test(v)&&Number(v)>0
const blank=()=>({title_id:'',in_no:'',incoming:'',in_qty:'',in_amount:'',in_diff_reason:'',in_diff_confirmed:false,note:''})

export function eligible(r){
 return ['普票','专票'].includes(r.invoice_kind)&&!r.invoice&&!r.closed&&!r.hold&&!r.has_adjustment&&
   r.source.status==='9090'&&!!r.source.goods_name&&!r.pending&&r.net>0&&r.invoice_qty>0
}

function cents(raw){
 const m=/^(\d{1,12})(?:\.(\d{1,2}))?$/.exec(raw.trim())
 if(!m)return null
 const value=Number(m[1])*100+Number((m[2]||'').padEnd(2,'0'))
 return value<=1e13?value:null
}

export function checkRow(row,draft,titles){
 const t=titles.find(t=>t.id===Number(draft.title_id)&&t.client===row.client)
 const amount=cents(draft.in_amount)
 const diff=quantity(draft.in_qty)&&Number(draft.in_qty)!==row.source.qty
 const errors=[]
 if(!eligible(row))errors.push('本行已不可申请')
 if(!t?.title)errors.push('请选择客户抬头')
 else if(row.invoice_kind==='专票'&&!t.tax)errors.push('专票需有税号的抬头')
 if(!/^[A-Za-z0-9][A-Za-z0-9_/-]{0,63}$/.test(draft.in_no.trim()))errors.push('请核实进项票号')
 if(draft.incoming.trim()!==(row.name_map?.incoming||row.source.goods_name))errors.push(row.name_map?'进项品名须与映射一致':'进项品名须与台账一致')
 if(!quantity(draft.in_qty))errors.push('请填正整数件数')
 if(amount===null||amount!==row.supply_total)errors.push('进项行金额须与供货额一致')
 if(diff&&(!draft.in_diff_confirmed||!draft.in_diff_reason.trim()))errors.push('请复核并说明数量差异')
 const entry=errors.length?null:{line_id:id(row),title_id:t.id,in_no:draft.in_no.trim(),
    incoming:draft.incoming.trim(),in_qty:Number(draft.in_qty),in_amount:amount,
    in_diff_reason:diff?draft.in_diff_reason.trim():'',in_diff_confirmed:diff,note:draft.note.trim()}
 return {entry,errors,diff}
}

export function collectBatch(rows,marks,titles,confirmed){
 if(!confirmed||!rows.length||rows.length>maxRows||new Set(rows.map(id)).size!==rows.length)
   throw Error('请核对并确认 1 至 50 行开票申请')
 const entries=rows.map(r=>{
   const result=checkRow(r,marks[id(r)],titles)
   if(!result.entry)throw Error(r.source.order_no+' · '+result.errors.join('、'))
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
   const key=id(matches[0])
   if(changed.has(key))error('订单和 SKU 重复')
   if(in_no.length>64||incoming.length>120||!quantity(in_qty)||cents(in_amount)===null)error('请检查票号、品名、件数和金额格式')
   changed.add(key)
   next[key]={...marks[key],in_no,incoming,in_qty,in_amount,in_diff_confirmed:false,in_diff_reason:''}
 })
 return next
}

function Titles({titles,value,onChange}){
 return <select value={value} onChange={e=>onChange(e.target.value)}>
   <option value="">请选择抬头</option>
   {titles.map(t=><option value={t.id} key={t.id}>{t.title} · {t.tax||'无税号'}</option>)}
 </select>
}

function Application({data,save,busy}){
 const [q,search]=useState(''),[marks,setMarks]=useState({}),[confirmed,confirm]=useState(false)
 const [number,setNumber]=useState(''),[title,setTitle]=useState(''),[text,paste]=useState(''),[problem,fail]=useState('')
 const rows=data.rows.filter(eligible),titles=data.invoice_titles||[]
 const selected=rows.filter(r=>marks[id(r)])
 const sameClient=selected.length>0&&selected.every(r=>r.client===selected[0].client)
 const choices=sameClient?titles.filter(t=>t.client===selected[0].client):[]
 const matches=rows.filter(r=>[r.source.order_no,r.sku,r.source.goods_name,r.client,r.brand]
   .some(s=>s?.toLowerCase().includes(q.trim().toLowerCase())))
 const update=next=>{setMarks(next);confirm(false);fail('')}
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
 const checks=selected.map(row=>checkRow(row,marks[id(row)],titles))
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
    {!!rows.length&&<>
     <input type="search" aria-label="搜索可申请商品" placeholder="搜订单号、客户、品牌、SKU 或品名" value={q} onChange={e=>search(e.target.value)}/>
     <div className="ib-pick">
      {!matches.length&&<p>没有匹配的商品</p>}
      {matches.map(r=><label key={id(r)}><input type="checkbox" checked={!!marks[id(r)]}
        disabled={selected.length>=maxRows&&!marks[id(r)]} onChange={()=>toggle(r)}/>
        <span>{r.client} · {r.source.order_no} · {r.sku} · {r.source.goods_name}</span>
        <b>{r.invoice_kind} · {money(r.net)}</b></label>)}
     </div>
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
         <input maxLength={size} autoComplete="off" inputMode={mode} value={d[name]} onChange={e=>change({[name]:e.target.value,
           ...(['in_no','incoming','in_qty','in_amount'].includes(name)?{in_diff_confirmed:false}:{})})}/></label>
        return <article key={key}>
         <div className="between"><strong>{i+1} · {r.client} · {r.source.order_no} · {r.sku}</strong><Button kind="link" onClick={()=>toggle(r)}>移出申请</Button></div>
         <NameSummary mapping={r.name_map}/><p>{r.source.goods_name} · 原单 {r.source.qty} 件 · 供货 {money(r.supply_total)} · {r.invoice_kind}申请 {r.invoice_qty} 件 {money(r.net)}</p>
         <div className="ib-fields">
          <label>客户抬头<Titles titles={options} value={d.title_id} onChange={title_id=>change({title_id})}/></label>
          {field('in_no','进项票号',64)}{field('incoming','进项品名',120)}
          {field('in_qty','进项件数',9,'numeric')}{field('in_amount','进项行金额（元）',15,'decimal')}{field('note','备注（选填）',200)}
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
