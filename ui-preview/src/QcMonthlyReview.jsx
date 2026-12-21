import React,{useState} from 'react'
import {Button,money} from './ui.jsx'
import {cell,decimal,downloadCSV} from './adMonitorRows.js'
import {post} from './liveApi.js'
import {reviewSheets} from './qcMonthlyReview.js'

const headers=['期间','正消耗主体','正消耗品牌','明细小计','原表合计','差额','空白格']
function sheetExport({months,errors}){
 const matrix=[[...headers,'需复核']]
 for(const m of months){
  for(const r of [m,...m.days])matrix.push([r.day||r.month,r.clients,r.brands,decimal(r.total),decimal(r.reported),decimal(r.delta),r.missing,
    r.day?(r.missing?'缺报':r.delta===null?'缺合计':r.delta?'金额不符':''):m.issues.join('、')])
 }
 for(const error of errors)matrix.push(['未纳入','','','','','','',error])
 downloadCSV('\uFEFF'+matrix.map(row=>row.map(cell).join(',')).join('\r\n'),'千川月表核对.csv')
}
function Table({rows}){
 return <div style={{overflowX:'auto'}}><table aria-label={rows[0]?.day?'逐日消耗核对':'月度消耗核对'}>
  <thead><tr>{headers.map(h=><th key={h}>{h}</th>)}</tr></thead>
  <tbody>{rows.map(r=><tr key={r.day||r.month}><th>{r.day||r.month}</th>
   <td>{r.clients}</td><td>{r.brands}</td><td>{money(r.total)}</td><td>{money(r.reported)}</td>
   <td style={r.delta?{color:'#a44510',fontWeight:700}:undefined}>{money(r.delta)}</td><td>{r.missing}</td></tr>)}</tbody>
 </table></div>
}
export default function QcMonthlyReview({upload}){
 const [text,edit]=useState(''),[year,change]=useState(''),[sheet,set]=useState(null)
 const [failure,fail]=useState(''),[busy,wait]=useState(false),[meta,info]=useState(null)
 function clear(){set(null);fail('');info(null);edit('')}
 function inspect(source,sourceMeta){
  try{set(reviewSheets(source,year,sourceMeta?.sheets));fail('')}
  catch(e){fail(e.message);set(null)}
 }
 async function load(event){
  const file=event.target.files?.[0]
  event.target.value=''
  if(!file)return
  clear()
  wait(true)
  try{
   if(!/\.xlsx$/i.test(file.name)||!file.size||file.size>3145728)throw Error('请选择 3 MB 以内的 XLSX 文件')
   const bytes=new Uint8Array(await file.arrayBuffer())
   let body=''
   for(let i=0;i<bytes.length;i+=8192)body+=String.fromCharCode(...bytes.subarray(i,i+8192))
   const {text:source,...rest}=await post('/api/ad-monitor',{action:'monthly_preview',content:btoa(body)})
   info(rest)
   edit(source)
   inspect(source,rest)
  }catch(e){fail(e.message)}finally{wait(false)}
 }
 return <details className="am-evidence qc-check">
  <summary>按回款主体和品牌核对千川月表</summary>
  <fieldset disabled={busy}>
   <p>选择横向排列日期的工作簿，或从“回款主体、品牌、总计、日均消耗、消耗差”这一行起粘贴。只核对表内金额。回款主体数和品牌数分别按正消耗去重，不作为投放账户数或赠款依据。</p>
   {upload&&<label>由 ERP 读取可见月表，不保存原文件 <input aria-label="选择千川月表" type="file" accept=".xlsx" onChange={load}/></label>}
   <label>日期缺年份时填写<input inputMode="numeric" maxLength={4} value={year} placeholder="四位年份" onChange={e=>{change(e.target.value);fail('');set(null)}}/></label>
   <textarea rows={3} value={text} readOnly={!!meta} aria-label="千川月表内容" placeholder="粘贴 Excel 月表，仅在当前页面核对" onChange={e=>{set(null);fail('');edit(e.target.value)}}/>
   {meta&&<small>已识别 {meta.sheets.length} 张表，跳过 {meta.skipped} 张无关表。使用 {meta.cached} 个公式缓存值，请先在 Excel 中重算并保存。</small>}
   <div className="row"><Button disabled={!text.trim()} onClick={()=>inspect(text,meta)}>核对月表</Button>
     <Button onClick={clear}>清空月表</Button>
     {sheet&&<Button onClick={()=>sheetExport(sheet)}>导出月表差异</Button>}</div>
   {busy&&<small role="status">正在读取工作簿…</small>}
   {failure&&<p role="alert">{failure}</p>}
   {sheet&&<><p role="status">已核对 {sheet.months.length} 个月。差额按明细小计减原表合计计算。空白金额仅标记为缺报。</p>
    {sheet.errors.map((v,i)=><div className="am-note" key={i}>未纳入　{v}</div>)}
    {sheet.months.length>0&&<Table rows={sheet.months}/>}
    {sheet.months.map(m=><details key={m.month} className="qc-detail"><summary>{m.month} · {m.days.length} 天 · 待核提示 {m.issues.length} 条</summary>
      {m.issues.map((v,i)=><div key={i}>{v}</div>)}<Table rows={m.days}/></details>)}</>}
  </fieldset>
 </details>
}
