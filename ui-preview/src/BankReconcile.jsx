import React,{useState} from 'react'
import {Button,money} from './ui.jsx'
import {post} from './liveApi.js'
import {csvCell} from './invoiceRows.js'

export const bankColumns=['流水号','订单号','到账日','往来单位','SKU','我方主体','销项票号','金额（元）']
const header=bankColumns.join('\t')
const saleColumns=['订单号','SKU','客户','销项票号','销售净额','销项净额','票减销售','银行净收','其中退回','银行减销售','核定应收','账面净收','结论','流水号','应收单号','商品行 ID']
const keys=['ref','order','day','client','sku','company','number','amount']
const saleKeys=['order','sku','client','invoice','sale','issued','invoice_delta','bank','refund','delta','principal','received','status','refs','bill','line_id']
const amountKeys=new Set(['sale','issued','invoice_delta','bank','refund','delta','principal','received','amount'])
const display=(r,k,raw)=>k==='invoice'&&r.exempt?'无需开票':!amountKeys.has(k)?r[k]??'':Number.isSafeInteger(r[k])?(raw?(r[k]/100).toFixed(2):money(r[k])):''
function csv(filename,cols,records){
 const a=document.createElement('a')
 const csv=[cols,...records].map(row=>row.map(csvCell).join(',')).join('\r\n')
 a.href=URL.createObjectURL(new Blob(['\ufeff',csv],{type:'text/csv;charset=utf-8'}))
 a.download=filename+'.csv';document.body.appendChild(a);a.click();a.remove()
 setTimeout(()=>URL.revokeObjectURL(a.href),2000)
}

export function BankResult({result,range,choose,onCollection}){
 const [view,setView]=useState('lines'),[start,page]=useState(0),[only,filter]=useState(false)
 const sales=view==='lines'
 const rows=result[view].filter(r=>!only||(sales?r.status!=='核对一致':!r.included||!r.booked))
 const cols=sales?saleColumns:[...bankColumns,'匹配状态']
 const fields=sales?saleKeys:[...keys,'status']
 const title=sales?'银行与销售逐行核对':'银行流水匹配明细'
 return <div className="stack">
   <div role="status" className="sd-hint">
     {result.bank.length} 条流水 · 排除 {result.excluded} 条 · 纳入银行净额 {money(result.total)} · 核对一致 {result.balanced} / {result.lines.length} 行
     <p>按本批银行流水合计与销售全额比较。未导入的流水不会自动补齐。差额为银行净收或销项净额减销售净额。空白表示缺依据。</p>
   </div>
   <div className="row">
     <Button kind={sales?'primary':'soft'} onClick={()=>{setView('lines');page(0)}}>订单与发票</Button>
     <Button kind={!sales?'primary':'soft'} onClick={()=>{setView('bank');page(0)}}>逐笔流水</Button>
     <label><input type="checkbox" checked={only} onChange={e=>{filter(e.target.checked);page(0)}}/> 只看待核对</label>
     <Button disabled={!rows.length} onClick={()=>csv(title+'_'+range.start+'_'+range.end,cols,
       rows.map(r=>fields.map(k=>display(r,k,true))))}>导出本表 CSV（{rows.length}）</Button>
   </div>
   <div className="table-wrap sd-statement">
     <table aria-label={title}>
       <thead><tr>{sales&&choose&&<th>处理</th>}{cols.map(col=><th key={col}>{col}</th>)}</tr></thead>
       <tbody>{rows.slice(start,start+20).map(r=><tr key={r.line_id||r.row}>{sales&&choose&&<td>
         <Button kind="link" onClick={()=>choose({line_id:r.line_id})}>查看原单</Button>
         <Button kind="link" onClick={()=>choose({line_id:r.line_id},'receivable')}>核对应收</Button>
         {r.bill&&onCollection&&<Button kind="link" onClick={()=>onCollection(r.client,r.bill,r.line_id)}>去核销</Button>}
       </td>}{fields.map(k=><td key={k}>{display(r,k,false)||'—'}</td>)}</tr>)}</tbody>
     </table>
   </div>
   {!rows.length?<small>没有符合条件的记录</small>:rows.length>20&&<div className="row">
     <Button disabled={!start} onClick={()=>page(start-20)}>上一页</Button>
     {start+1}–{Math.min(rows.length,start+20)} / {rows.length}
     <Button disabled={start+20>=rows.length} onClick={()=>page(start+20)}>下一页</Button>
   </div>}
 </div>
}

export default function BankReconcile({range,data,choose,onCollection,expanded}){
 const [text,setText]=useState(''),[file,select]=useState(null),[busy,wait]=useState(false)
 const [error,fail]=useState(''),[result,show]=useState(null)
 function clear(){fail('');show(null)}
 async function check(){
   clear();wait(true)
   try{
     let content=text,format='paste'
     if(file){
       if(!file.size||file.size>3145728)throw Error('请选择 3 MB 以内的银行流水。')
       format=file.name.split('.').pop().toLowerCase()
       const bytes=new Uint8Array(await file.arrayBuffer())
       let raw=''
       for(let i=0;i<bytes.length;i+=8192)raw+=String.fromCharCode(...bytes.subarray(i,i+8192))
       content=btoa(raw)
     }
     const res=await post('/api/sales-desk',{action:'bank_check',...range,version:data.version,
       segment:data.segment,page_check:data.page_check,format,content})
     show(res)
   }catch(e){fail(e.message)}finally{wait(false)}
 }
 // A checked bank statement is a read-only comparison, not a pending write.
 const status=busy?'busy':!result&&(file||text.trim())?'draft':'ready'
 return <details className="sd-section" data-bank-check={status} open={expanded||undefined}>
   <summary><strong>银行流水逐笔核对</strong> · 销售单、销项发票与收退款</summary>
   <div className="stack">
     <p>核对当前下单日期及关键词内的全部批次。按订单号及原单 SKU 匹配，整组重复流水、同单同码多行和无匹配的流水会单列。仅比对，不会入账或留存上传文件。</p>
     <small>每次最多 1,000 条。到账日用 YYYY-MM-DD 文本，编号和 SKU 用文本，金额单位为元，退款填负数。销项票号可空，退款时我方主体仍填原收款方。</small>
     <div className="row">
       <Button onClick={()=>csv('银行流水核对模板',bankColumns,[])}>下载流水模板</Button>
       <label>选择流水文件 <input type="file" accept=".xlsx,.csv" disabled={busy} onChange={e=>{
         const f=e.target.files?.[0];e.target.value=''
         if(f){clear();select(f);setText('')}
       }}/></label>
     </div>
     {file?<div>{file.name} <Button disabled={busy} onClick={()=>{clear();select(null)}}>移除文件</Button></div>:
       <label>从 Excel 粘贴八列，按以下顺序排列
         <small style={{display:'block'}}>{bankColumns.join(' · ')}</small>
         <textarea rows={3} style={{width:'100%'}} disabled={busy} value={text} placeholder={header}
           onChange={e=>{clear();setText(e.target.value)}}/>
       </label>}
     <div className="row">
       <Button kind="primary" disabled={busy||(!file&&!text.trim())||data.matched>20000} onClick={check}>{busy?'核对中…':'核对银行流水'}</Button>
       <Button disabled={busy} onClick={()=>{clear();select(null);setText('')}}>清空流水</Button>
     </div>
     {error&&<div className="sd-error" role="alert">{error}</div>}
     {result&&<BankResult {...{result,range,choose,onCollection}}/>}
   </div>
 </details>
}
