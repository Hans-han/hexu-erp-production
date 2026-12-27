import InvoicePath from './InvoicePath.jsx'
import {NameSummary} from './FourNames.jsx'
import React,{useState} from 'react'
import {IconArrowRight,IconChevronDown} from '@tabler/icons-react'
import {api,post,useRead} from './liveApi.js'
import {Button,Tag,money,number} from './ui.jsx'
import {reviewEligible as reviewable,reviewDraft,checkRow,collectBatch,pasteRows,groupFaces,IncomingGroups,clearFaceChecks} from './InvoiceBatch.jsx'
import {previewIssued,issuedEntries} from './issuedPaste.js'
import {InvoiceCards} from './InvoiceOverview.jsx'
import ArchiveLink from './ArchiveLink.jsx'
import TaxExport from './TaxExport.jsx'
import './invoicePool.css'

const path='/api/sales-desk'
const stages={
 all:['全部申请'],pending:['待审核','amber','审核'],ready:['待开票','green','登记交接'],
 handoff:['待回录','info','回录实票'],blocked:['需复核','red','查看原因'],
 returned:['已退回','gray','查看详情'],issued:['已开票','green','查看发票']
}
const keyOf=r=>r.source.line_id
const requestOf=r=>r.invoice_request||r.invoice?.request||r.invoice
const returnable=r=>!r.closed&&!r.has_adjustment&&!r.invoice&&r.invoice_request?.status==='pending'&&['pending','blocked'].includes(r.status)
const sum=rows=>rows.reduce((s,r)=>s+r.net,0)

async function exportReady({start,end,q},version,ready){
 const file=await api(path+'?'+new URLSearchParams({view:'invoice_excel',start,end,q}))
 if(file.version!==version||file.count!==ready.count||file.total_cents!==ready.total)
   throw Error('可开票明细已变化，请刷新开票池后重新核对。')
 if(!file.count)throw Error('没有符合条件的待开票记录。')
 const bytes=Uint8Array.from(atob(file.content),c=>c.charCodeAt(0))
 if(bytes[0]!==80||bytes[1]!==75)throw Error('工作簿生成失败，请重试。')
 const link=document.createElement('a')
 link.href=URL.createObjectURL(new Blob([bytes],{type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}))
 link.download=file.filename
 link.click()
 setTimeout(()=>URL.revokeObjectURL(link.href),30000)
 return '已导出 '+file.count+' 行，共 '+money(file.total_cents)+'。'+(file.unchecked?'其中 '+file.unchecked+' 行进项整票待核对。':'')+'请在实际交接后登记交接流水。'
}

function ReturnForm({rows,cancel,commit}){
 const [reason,setReason]=useState('')
 return <form className="ip-panel" onSubmit={e=>{
   e.preventDefault()
   if(reason.trim())commit('invoice_return',rows.map(r=>({line_id:keyOf(r),reason:reason.trim()})))
 }}>
  <h3>退回给申请人 · {rows.length} 行</h3>
  <div className="ip-lines">{rows.map(r=><p key={keyOf(r)}>{r.client} · {r.source.order_no} · {r.source.goods_name} · {requestOf(r).actor}</p>)}</div>
  <label>退回原因（必填）<input autoFocus required value={reason} onChange={e=>setReason(e.target.value)} maxLength={200} placeholder="说明需要补充或更正的资料，申请人可修改后重新提交"/></label>
  <div className="row"><Button type="submit" disabled={!reason.trim()} kind="primary">确认退回 {rows.length} 行</Button><Button onClick={cancel}>取消</Button></div>
 </form>
}

// Confirm reuse separately from approval. Never let pasted data replace evidence.
export function ReviewBatch({rows,titles,cancel,commit}){
 const [marks,setMarks]=useState(()=>Object.fromEntries(rows.map(r=>[keyOf(r),reviewDraft(r)])))
 const [reuseConfirmed,reuse]=useState(false)
 const savedCount=rows.filter(r=>r.incoming_invoice).length
 const [text,paste]=useState(''),[confirmed,confirm]=useState(false),[error,fail]=useState('')
 const groups=groupFaces(rows,marks)
 const checks=rows.map(r=>checkRow(r,marks[keyOf(r)],titles,groups.get(marks[keyOf(r)].in_no.trim().toUpperCase())))
 const complete=checks.every(c=>c.entry)&&!text.trim()
 const valid=complete&&(!savedCount||reuseConfirmed)
 function update(next,review=false){setMarks(review?next:clearFaceChecks(next));reuse(false);confirm(false);fail('')}
 function fill(){
   try{update(pasteRows(text,rows,marks));paste('')}catch(e){fail(e.message)}
 }
 function submit(){
   try{commit('invoice_batch',collectBatch(rows,marks,titles,confirmed,reuseConfirmed).entries)}catch(e){fail(e.message)}
 }
 return <section className="ip-panel" ref={el=>{if(el&&!el.dataset.focused){el.dataset.focused=1;el.scrollIntoView({block:"nearest"})}}}>
  <div className="between"><h3>批量审核 · {rows.length} 行 · {money(sum(rows))}</h3><Button onClick={cancel}>返回开票池</Button></div>
  {!!savedCount&&<p role="status">已带入 {savedCount} 行登记进项，待补 {rows.length-savedCount} 行。审核通过后仍需办理开票。</p>}
  {savedCount<rows.length&&<details>
   <summary>从 Excel 粘贴进项明细</summary>
   <label>按六列粘贴，不含表头。仅可填入未登记的商品行。
    <textarea rows={3} value={text} maxLength={40000} onChange={e=>{paste(e.target.value);reuse(false);confirm(false);fail('')}} placeholder="订单号　SKU　进项票号　进项品名　件数　本行金额（元）"/>
   </label>
   <Button disabled={!text.trim()} onClick={fill}>按订单号与 SKU 填入</Button>
  </details>}
  {error&&<p role="alert">{error}</p>}
  {rows.map((r,i)=>{
    const key=keyOf(r),d=marks[key],check=checks[i],saved=r.incoming_invoice
    const change=patch=>update({...marks,[key]:{...d,...patch}})
    const field=(name,label,size,mode='text')=><label>{label}
     <input value={d[name]??''} maxLength={size} inputMode={mode} autoComplete="off" onChange={e=>change({[name]:e.target.value,in_diff_confirmed:false})}/>
    </label>
    return <article key={key}>
     <strong>{i+1}. {r.client} · {r.source.order_no} · {r.sku}</strong>
     <NameSummary mapping={r.name_map}/><p>{r.source.goods_name} · 原单 {r.source.qty} 件 · 供货 {money(r.supply_total)}</p>
     <p>申请{r.invoice_kind} · {r.invoice_request.title} · {r.invoice_qty} 件 · {money(r.net)}</p>
     {d.note&&<p>申请备注　{d.note}</p>}
     {saved?<div>
      <Tag tone="green">已登记进项</Tag> {saved.supplier} · {saved.in_no} · {saved.incoming} · {saved.in_qty} 件 · {money(saved.in_amount)}
      {saved.reason&&<p>品名依据 · {saved.reason}</p>}
      {saved.receipt_qty!=null&&<p>实收 {saved.receipt_qty} 件 · 凭证 {saved.receipt_ref}</p>}
      {saved.in_diff_reason&&<p>数量差异 · {saved.in_diff_reason}</p>}
      <small>{saved.day} · {saved.actor} 登记 · 如需更正，请返回单行核对</small>
     </div>:<>
     <div className="ip-entry">
      {field('in_no','进项票号',64)}{field('incoming','进项品名',120)}
      {field('in_qty','进项件数',9,'numeric')}{field('in_amount','进项行金额（元）',15,'decimal')}
      {field('receipt_qty','实际收货件数（选填）',9,'numeric')}{field('receipt_ref','收货凭证号（有实收时必填）',120)}
     </div>
     {check.diff&&<>
      {field('in_diff_reason','数量差异说明',200)}
      <label className="ip-tick"><input type="checkbox" checked={d.in_diff_confirmed} onChange={e=>change({in_diff_confirmed:e.target.checked})}/>已核实供货金额，保留实际件数</label>
     </>}
     </>}
     <small>{check.errors.join(' · ')||'核对通过'}</small>
    </article>
  })}
  <IncomingGroups {...{groups,marks,update}}/>
  {text.trim()&&<p role="alert">请先填入粘贴的明细或清空文本。</p>}
  {!!savedCount&&<label className="ip-tick"><input type="checkbox" disabled={!complete} checked={reuseConfirmed}
    onChange={e=>{reuse(e.target.checked);confirm(false)}}/>已复核供应商、票号、明细和差异，沿用 {savedCount} 行原进项</label>}
  <label className="ip-tick"><input type="checkbox" disabled={!valid} checked={confirmed} onChange={e=>confirm(e.target.checked)}/>已逐行核实进项、票种和抬头，确认 {rows.length} 行，共 {money(sum(rows))}</label>
  <div className="row"><Button kind="primary" disabled={!confirmed||!valid} onClick={submit}>审核通过并转待开票</Button><Button onClick={cancel}>取消</Button></div>
 </section>
}

// A SKU can occur twice on one order. Use the immutable line ID from the workbook.
export function pasteHandoff(rows,text) {
 const lines=text.replace(/(?:\r?\n)+$/,'').split(/\r?\n/)
 if(!text.trim()||lines.length!==rows.length)throw Error('请粘贴全部已选商品行的两列明细，不含表头。')
 const refs={}
 lines.forEach((line,i)=>{
   const cells=line.split('\t').map(v=>v.trim())
   const [key,ref]=cells
   if(cells.length!==2||!rows.some(r=>keyOf(r)===key)||!ref||Object.hasOwn(refs,key))
     throw Error('第 '+(i+1)+' 行请核实商品行 ID 和交接流水，勿漏填或重复。')
   refs[key]=ref
 })
 return refs
}

export function handoffEntries(rows,refs,evidence) {
 const seen=new Set()
 return rows.map(r=>{
   const line_id=keyOf(r),reference=(refs[line_id]||'').trim().toUpperCase()
   if(!/^[A-Z0-9][A-Z0-9_/-]{0,63}$/.test(reference)||/^\d+E[+-]?\d+$/.test(reference))
     throw Error('请逐行核实交接流水，使用文本格式，保留前导零。')
   if(seen.has(reference))throw Error('交接流水不能重复，每行需填写唯一流水。')
   seen.add(reference)
   return {line_id,reference,evidence:evidence.trim(),confirmed:true}
 })
}

function HandoffBatch({rows,cancel,commit,serials}){
 const [refs,fill]=useState(serials||{}),[text,paste]=useState(''),[evidence,record]=useState('')
 const [confirmed,confirm]=useState(false),[problem,fail]=useState('')
 let entries,warning
 try{entries=handoffEntries(rows,refs,evidence)}catch(e){warning=e.message}
 const ready=entries&&evidence.trim()&&!text.trim()&&!problem
 function load(){
   try{fill(pasteHandoff(rows,text));paste('');fail('');confirm(false)}catch(e){fail(e.message)}
 }
 return <section className="ip-panel">
  <div className="between"><h3>批量登记交接 · {rows.length} 行 · {money(sum(rows))}</h3><Button onClick={cancel}>返回批量开票</Button></div>
  <p>{serials?'已带入税局表中的发票流水号。请逐一核实交接凭据，流水号不等于已开具的发票号码。':'每行填写实际交接流水，整批共用一份凭据。收到销项实票后另行回录。'}</p>
  <details>
   <summary>从待开票 Excel 粘贴交接流水</summary>
   <label>按商品行 ID、交接流水两列粘贴，包含全部勾选行，不含表头。
    <textarea value={text} rows={3} maxLength={10000} onChange={e=>{paste(e.target.value);confirm(false);fail('')}}/>
   </label>
   <Button disabled={!text.trim()} onClick={load}>按商品行 ID 填入</Button>
  </details>
  {text.trim()&&<p role="alert">{problem||'请先填入粘贴的流水或清空文本。'}</p>}
  {rows.map(r=><article key={keyOf(r)}>
    <strong>{r.client} · {r.source.order_no} · {r.sku} · {money(r.net)}</strong>
    <p>{r.invoice.title.title} · {r.invoice.kind} · {r.invoice.name} · {r.invoice.out_qty} 件</p>
    <label>本行交接流水号<input autoComplete="off" value={refs[keyOf(r)]||''} maxLength={64}
     onChange={e=>{fill({...refs,[keyOf(r)]:e.target.value});confirm(false)}}/></label>
    <small style={{overflowWrap:'anywhere'}}>商品行 ID {keyOf(r)}</small>
  </article>)}
  {warning&&<p>{warning}</p>}
  <label>本批交接凭据编号或依据<input value={evidence} maxLength={180} onChange={e=>{record(e.target.value);confirm(false)}}/></label>
  <label className="ip-tick"><input type="checkbox" checked={confirmed} disabled={!ready} onChange={e=>confirm(e.target.checked)}/>
    已逐行核对并实际交给财务，尚未取得实票</label>
  <Button kind="primary" disabled={!ready||!confirmed} onClick={()=>commit('invoice_handoff_batch',entries)}>确认登记 {rows.length} 行交接</Button>
 </section>
}

function IssuedBatch({rows,cancel,commit}){
 const [text,paste]=useState(''),[preview,show]=useState(null),[confirmed,confirm]=useState(false),[error,fail]=useState('')
 const [reading,setReading]=useState(false)
 async function fileAction(file){
   if(reading)return
   setReading(true);fail('');show(null);confirm(false)
   try{
     if(!file){
       const result=await post(path,{action:'issued_template'})
       const a=document.createElement('a')
       a.download='实票批量回录模板.xlsx'
       a.href='data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64,'+result.content
       a.click()
       return
     }
     paste('')
     if(!file.size||file.size>3145728)throw Error('请选择不超过 3 MB 的实票文件')
     const bytes=new Uint8Array(await file.arrayBuffer())
     let raw=''
     for(let i=0;i<bytes.length;i+=16384)raw+=String.fromCharCode(...bytes.subarray(i,i+16384))
     const {text:loaded}=await post(path,{action:'issued_preview',format:file.name.split('.').pop().toLowerCase(),content:btoa(raw)})
     paste(loaded);show(previewIssued(loaded,rows))
   }catch(e){fail(e.message)}finally{setReading(false)}
 }
 function check(){
   confirm(false);fail('')
   try{show(previewIssued(text,rows))}catch(e){show(null);fail(e.message)}
 }
 return <section className="ip-panel">
  <div className="between"><h3>批量回录实票</h3><Button onClick={cancel}>返回开票池</Button></div>
  <div className="row"><Button disabled={reading} onClick={()=>fileAction(null)}>下载回录模板</Button>
   <label>上传实票结果 <input type="file" disabled={reading} accept=".xlsx,.csv" onChange={e=>{const f=e.target.files[0];e.target.value='';if(f)fileAction(f)}}/></label>
   {reading&&<span role="status">正在读取…</span>}</div>
  <p>上传时保留模板表头，也可直接从 Excel 粘贴本页已交接的 1 至 50 行，粘贴时不含表头。订单号、SKU、票号请使用文本格式。多行共用一张票时，填写每行金额。</p>
  <label>订单号、SKU、抬头、票种（专票或普票）、销项票号、品名、数量、金额（元）
   <textarea disabled={reading} rows={4} aria-label="粘贴实票明细" placeholder="按上方八列顺序粘贴" value={text}
    onChange={e=>{paste(e.target.value);show(null);confirm(false);fail('')}}/>
  </label>
  <div><Button disabled={reading||!text.trim()} onClick={check}>核对并预览</Button></div>
  {error&&<p className="sd-error" role="alert">{error}</p>}
  {preview&&<>
   <div className="table-wrap ip-table"><table aria-label="实票回录预览">
    <thead><tr><th>订单号 / SKU</th><th>客户 / 抬头</th><th>票种 / 销项票号</th><th>品名</th><th>数量</th><th>票面行金额</th></tr></thead>
    <tbody>{preview.map(({entry:e,order,sku,title,client})=><tr key={e.line_id}>
     <td data-label="订单号 / SKU">{order}<small>{sku}</small></td>
     <td data-label="客户 / 抬头">{client}<small>{title}</small></td>
     <td data-label="票种 / 销项票号">{e.kind}<small>{e.out_no}</small></td>
     <td data-label="品名">{e.name}</td><td data-label="数量">{e.qty}</td><td data-label="行金额">{money(e.amount)}</td>
    </tr>)}</tbody>
   </table></div>
   <label className="ip-tick"><input type="checkbox" checked={confirmed} onChange={e=>confirm(e.target.checked)}/>已逐行核实销项实票，共 {preview.length} 行，合计 {money(preview.reduce((s,p)=>s+p.entry.amount,0))}。仅登记实票，整票金额另行核对。</label>
   <div><Button kind="primary" disabled={!confirmed} onClick={()=>commit('invoice_issued_batch',issuedEntries(preview,confirmed))}>确认回录 {preview.length} 行</Button></div>
  </>}
 </section>
}

function PoolNavigation({data,range,navigate,preflight,download,bulk}){
 const ready=range.status==='ready'
 const count=data.counts.ready.count
 if(bulk)return <div className="between ip-bulk-heading">
   <div><strong>已审核 · {number(count)} 行 · {money(data.counts.ready.total)}</strong>
    <p className="sub">仅列未交接的申请。核对进项整票后可导出，导出不会自动开票。</p></div>
   <Button disabled={!count} onClick={preflight}>检查开票资料</Button>
 </div>
 return <>
  <InvoiceCards data={data} active={range.status} select={status=>navigate({status,offset:0})}/>
  <div className="ip-options">
   <nav className="io-other" aria-label="其他开票进度">
    {['all','returned','issued'].map(k=><Button key={k} aria-pressed={range.status===k} onClick={()=>navigate({status:k,offset:0})}>{stages[k][0]} · {number(data.counts[k]?.count)}</Button>)}
   </nav>
   <details className="ip-extras" onKeyDown={e=>{
     if(e.key==='Escape'&&e.currentTarget.open){
       e.preventDefault();e.stopPropagation();e.currentTarget.open=false;e.currentTarget.querySelector('summary').focus()
     }
   }}>
    <summary>{ready?'内部操作与说明':'统计口径'}<IconChevronDown size={14}/></summary>
    <div className="ip-tools">
     {ready&&<>
      <div className="row">
       <Button disabled={!count} onClick={preflight}>检查开票资料</Button>
       <Button disabled={!count} onClick={()=>download(data)}>内部交接 Excel（全部 {number(count)} 行）</Button>
      </div>
      <p className="ip-warning">内部表含供货成本和进项资料，请勿上传税局。导出不会登记交接。</p>
     </>}
     <p>前四项按下单日统计商品行与销售净额。本月按回录日统计票面金额，含重开，未扣红字。</p>
    </div>
   </details>
  </div>
 </>
}

function PoolPage({today,data,edit,choose,range,navigate,commit,download,preflight,pause,sample,focusReady,bulk,onBulk}){
 const {rows,total,offset,limit,counts}=data
 const [keys,select]=useState([]),[action,act]=useState(null)
 // A newer version remounts this page. Hold the version throughout review, handoff and entry.
 const reviewing=!!keys.length||!!action
 React.useLayoutEffect(()=>{
   if(!reviewing)return
   pause(true)
   return ()=>pause(false)
 },[reviewing,pause])
 const handing=bulk&&range.status==='ready'
 const selectable=edit?rows.filter(r=>handing?r.status==='ready'&&r.tax_verified===true:returnable(r)):[]
 const unchecked=handing?rows.filter(r=>r.tax_verified!==true).length:0
 const selected=selectable.filter(r=>keys.includes(keyOf(r)))
 const all=!!selectable.length&&selectable.length===selected.length
 // Keep the only select-all control outside the table. Its header is hidden on narrow screens.
 const selectPage=!!selectable.length&&<label className="ip-select-page">
  <input type="checkbox" aria-label="全选本页可处理申请" checked={all}
   ref={el=>{if(el)el.indeterminate=!!selected.length&&!all}}
   onChange={()=>select(all?[]:selectable.map(keyOf))}/>全选本页
 </label>
 const toggle=key=>select(keys.includes(key)?keys.filter(k=>k!==key):[...keys,key])
 const pages=Math.ceil(total/limit)
 if(action?.type==='issued')return <IssuedBatch rows={rows} cancel={()=>act(null)} commit={commit}/>
 if(action?.type==='tax')return <TaxExport rows={action.rows} version={data.version} sample={sample}
    cancel={()=>{focusReady.current=action.single?{key:keyOf(action.rows[0])}:true;act(null)}} handoff={serials=>act({type:'handoff',rows:action.rows,serials})}/>
 if(action?.type==='handoff')return <HandoffBatch rows={action.rows} serials={action.serials} cancel={()=>act(null)} commit={commit}/>
 if(action?.type==='return')return <ReturnForm rows={action.rows} cancel={()=>act(null)} commit={commit}/>
 if(action?.type==='review')return <ReviewBatch rows={action.rows} titles={data.invoice_titles||[]} cancel={()=>act(null)} commit={commit}/>
 return <>
  <PoolNavigation {...{data,range,navigate,preflight,download,bulk}}/>
  {range.q&&<p className="sd-hint">{range.q.startsWith('销项票号=')?'按销项票号精确匹配，含历史回录。':'仅统计命中行，同一张票可能只显示部分金额。'}
    <Button kind="link" onClick={()=>navigate({q:'',offset:0})}>清除搜索</Button></p>}
  {range.status==='month'?<MonthInvoices today={today} month={data.month_issued} navigate={navigate}/>:<>
  {(!handing||!edit)&&<div className="between ip-actions">
   <div className="row"><strong>{stages[range.status]?.[0]} · {number(total)} 行</strong>{!handing&&selectPage}</div>
   {edit&&range.status==='handoff'?
    <Button kind="primary" disabled={!rows.length} onClick={()=>act({type:'issued'})}>批量回录实票</Button>:
    edit&&onBulk&&!!counts.ready.count&&<Button kind="soft" onClick={onBulk}>前往批量开票（{number(counts.ready.count)}）</Button>}
  </div>}
  {(!!selected.length||handing&&edit&&!!rows.length)&&<div className="ip-bulk between" ref={node=>{
    if(node&&handing&&focusReady.current===true){
      focusReady.current=false
      // Leave the heading and filters in view if the toolbar and first row already fit.
      const {top,bottom,height}=node.getBoundingClientRect()
      if(height&&(top<60||bottom>window.innerHeight-120))node.scrollIntoView?.({block:'center'})
    }
  }}>
   <div className="row">
    {handing&&selectPage}
    {!!selected.length&&<strong role="status">已选 {selected.length} 行 · {money(sum(selected))}</strong>}
    {handing&&!selected.length&&<small className="ip-limit">每批最多 50 行</small>}
    {!!unchecked&&<small className="ip-warning">本页 {unchecked} 行需先核对进项整票</small>}
   </div>
   <div className="row">
    {!!selected.length&&<Button kind="link" onClick={()=>select([])}>清空</Button>}
    {handing?<>
     {!!selected.length&&<Button onClick={()=>act({type:'handoff',rows:selected})}>批量登记交接</Button>}
     <Button kind="primary" disabled={!selected.length} onClick={()=>act({type:'tax',rows:selected})}>导出税局开票表<IconArrowRight size={15}/></Button>
    </>:<>
     {selected.every(r=>r.status==='pending'&&!r.invoice_request?.received)&&
      <Button kind="soft" onClick={()=>commit('invoice_ack',selected.map(r=>({line_id:keyOf(r)})))}>签收并更新进度</Button>}
     <Button onClick={()=>act({type:'return',rows:selected})}>批量退回</Button>
     <Button kind="primary" disabled={!selected.every(reviewable)} onClick={()=>act({type:'review',rows:selected})}>批量审核</Button>
    </>}
   </div>
   {!handing&&!selected.every(reviewable)&&<small>选中项含需复核的申请，请单独处理。</small>}
  </div>}
  {range.status==='pending'&&!!rows.length&&<p className="sub">待签收 {number(data.awaiting_receipt)} 行 · 勾选后可签收，或直接审核。签收只更新销售端进度。</p>}
  {!rows.length?<div className="empty">{bulk?'当前范围没有已审核且未交接的申请。':'当前筛选条件下没有申请。'}
    {!bulk&&(offset>0||range.status!=='all')&&<Button kind="link" onClick={()=>navigate({offset:0,status:'all'})}>查看全部申请</Button>}</div>:
   <div className={'table-wrap ip-table'+(handing?' ip-ready':'')}><table aria-label={bulk?'批量开票明细':'财务开票池'}>
    <thead><tr>
     {edit&&<th className="ip-select-column" aria-label="选择申请"/>}
     <th>客户 / 订单编号</th><th>商品 / SKU</th><th>票种 / 购买方抬头</th><th>申请人 / 日期</th><th className="num">销售净额</th><th>进度</th><th>操作</th>
    </tr></thead>
    <tbody>{rows.map(r=>{
      const key=keyOf(r),req=requestOf(r),[label,tone,verb]=stages[r.status]
      const reason=r.hold||req?.reason||r.invoice?.flags?.join('、')
      return <tr key={key} className={keys.includes(key)?'ip-selected':''}>
       {edit&&<td className="ip-check">{selectable.includes(r)&&<input type="checkbox" checked={keys.includes(key)} aria-label={'选择 '+r.source.order_no+' '+r.sku} onChange={()=>toggle(key)}/>}</td>}
       <td className="ip-client" data-label="客户 / 订单编号"><strong>{r.client}</strong><small>{r.source.order_no}</small>
         {r.source.web_order_no&&<small>网店 {r.source.web_order_no}</small>}</td>
       <td className="ip-product" data-label="商品 / SKU">{r.source.goods_name||'品名待查'}
        <div className="ip-name-links"><small>{r.sku}</small>
         <Button kind="link" onClick={()=>choose(r.source,'aliases')}>四方品名</Button>
         <ArchiveLink order={r.source.order_no} party={r.client} invoice={r.invoice?.issued?.out_no||r.invoice?.in_no}/>
        </div>
        {handing&&r.name_map?<details className="ip-mapping"><summary>查看已审映射</summary><NameSummary mapping={r.name_map}/></details>:<NameSummary mapping={r.name_map}/>}
       </td>
       <td className="ip-title" data-label="票种 / 抬头">{req?.kind||r.invoice_kind}{r.invoice?.issued?.out_no&&<small>{r.invoice.issued.out_no}</small>}<small>{r.invoice?.title?.title||(typeof req?.title==='string'?req.title:'待确认')}</small></td>
       <td className="ip-actor" data-label="申请人 / 日期">{req?.actor||'—'}<small>{req?.day||'—'}</small>
        {req?.batch&&<Button kind="link" title="查看本批次在当前日期范围内的全部申请" onClick={()=>navigate({q:req.batch,status:bulk?'ready':'all',offset:0})}>{req.batch}</Button>}
        {r.status==='pending'&&<small>{req?.received?req.received.actor+' 已签收':'待签收'}</small>}</td>
       <td data-label="销售净额" className="num"><strong>{money(r.net)}</strong></td>
       <td className="ip-status" data-label="进度"><Tag tone={tone}>{label}</Tag>{handing&&r.tax_verified!==true&&<small className="ip-warn">进项整票待核对</small>}{reason&&<small className="ip-warn">{reason}</small>}</td>
       <td className="ip-row-actions">
        {edit&&handing&&r.status==='ready'&&r.tax_verified===true&&!selected.length&&<Button className="ip-single" kind="link"
         aria-label={'单笔导出 '+r.source.order_no+' '+r.sku} ref={node=>{
          if(node&&focusReady.current?.key===key){
           focusReady.current=false
           node.focus({preventScroll:true});node.scrollIntoView?.({block:'center'})
          }
         }} onClick={()=>act({type:'tax',rows:[r],single:true})}>单笔导出</Button>}
        {handing&&r.tax_verified!==true?<Button kind="link" onClick={()=>choose(r.source,'incoming')}>核对进项</Button>:
          <Button kind="link" onClick={()=>choose(r.source,'invoice')}>{edit?verb:'查看详情'}</Button>}
        {edit&&returnable(r)&&<Button kind="link" onClick={()=>act({type:'return',rows:[r]})}>退回</Button>}
       </td>
      </tr>
    })}</tbody>
   </table></div>}
  {pages>1&&<div className="row ip-pages">
   <Button disabled={offset===0} onClick={()=>navigate({offset:Math.max(0,offset-limit)})}>上一页</Button>
   第 {Math.floor(offset/limit)+1} / {pages} 页
   <Button disabled={offset+limit>=total} onClick={()=>navigate({offset:offset+limit})}>下一页</Button>
  </div>}
  </>}
 </>
}

function MonthInvoices({month,navigate,today}){
 if(!month?.rows)return <p role="alert">本月回录明细暂不可用</p>
 return <>
  <strong>{month.month} · 本月已开票 {number(month.count)} 张 · {money(month.total)}</strong>
  <p className="sub">按本月回录日和票号汇总，含重开，未扣红字。与下单日期无关，搜索时仅汇总命中行。</p>
  {!month.count?<p className="empty">本月暂无匹配的实票回录</p>:<div className="table-wrap"><table aria-label="本月开票明细">
   <thead><tr><th>销项票号</th><th>客户</th><th>最后回录日</th><th>商品行</th><th className="num">票面行金额</th></tr></thead>
   <tbody>{month.rows.map(r=><tr key={r.out_no}><td><Button kind="link" onClick={()=>navigate({status:'all',start:'2000-01-01',end:today,q:'销项票号='+r.out_no,offset:0})}>{r.out_no}</Button></td><td>{r.client}</td><td>{r.day}</td><td>{r.lines}</td><td className="num">{money(r.total)}</td></tr>)}</tbody>
  </table></div>}
  {month.count>50&&<div className="row"><Button disabled={!month.offset} onClick={()=>navigate({offset:month.offset-50})}>上一页</Button>
   第 {month.offset/50+1} 页 <Button disabled={month.offset+50>=month.count} onClick={()=>navigate({offset:month.offset+50})}>下一页</Button></div>}
 </>
}

export default function InvoicePool({bulk=false,range,...props}){
 // A new workflow must never inherit checkboxes, unsubmitted fields or selection from a previous list.
 const query=bulk&&range.status!=='ready'?{...range,status:'ready',offset:0}:range
 return <InvoiceWorkspace key={bulk?'bulk':'pool'} {...props} bulk={bulk} range={query}/>
}

function InvoiceWorkspace({session,edit,choose,range,setRange,bulk,onBulk}){
 const [form,set]=useState(range),[busy,wait]=useState(false),[notice,say]=useState(''),[problem,fail]=useState('')
 const url=path+'?'+new URLSearchParams({...range,...(range.status==='month'?{status:'all',month_offset:range.offset,offset:0}:{}),view:'invoice_pool'})
 const dirty=['start','end','q'].some(k=>range[k]!==form[k])
 const [reviewing,pause]=useState(false)
 // Reveal the order selector once on entry, never during a background refresh.
 const focusReady=React.useRef(range.status==='ready')
 const {data,error,loading,retry}=useRead(url,{auto:true,paused:busy||dirty||reviewing})
 const change=patch=>set({...form,...patch})
 function navigate(patch){
   fail('');say('')
   const next={...range,...patch,...(bulk?{status:'ready'}:{})}
   focusReady.current=next.status==='ready'&&range.status!=='ready'
   setRange(next);set(next)
   if(Object.keys(next).every(k=>range[k]===next[k]))retry()
 }
 async function run(task){
   if(busy)return
   wait(true);fail('');say('')
   try{say(await task())}catch(e){fail(e.message)}finally{wait(false)}
 }
 function preflight(){
   run(async()=>{
     const {start,end,q}=range
     const result=await api(path+'?'+new URLSearchParams({view:'invoice_preflight',start,end,q:q||''}))
     if(result.version!==data.version||result.count+result.unchecked!==data.counts.ready.count)
       throw Error('可开票明细已变化，请刷新开票池后重新核对。')
     return '已核对 '+number(result.count)+' 行，合计 '+money(result.total_cents)+'。另有 '+number(result.unchecked)+' 行待核对进项整票。本次仅检查资料，未提交开票。'
   })
 }
 function commit(action,entries){
   run(async()=>{
     const result=await post(path,{action,entries,version:data.version})
     if(!result?.ok||result.count!==entries.length)throw Error('处理结果待核实，请先刷新开票池。')
     window.dispatchEvent(new Event('invoice-changed'))
     retry()
     if(action==='invoice_ack')return '已签收 '+entries.length+' 行，销售可在开票进度查看。仍需财务审核。'
     if(action==='invoice_handoff_batch')return '已登记 '+entries.length+' 行交接，请在待回录中核对实票。'
     if(action==='invoice_issued_batch')return '已回录 '+entries.length+' 行销项实票，请按票号复核整票金额。'
     return (action==='invoice_return'?'已退回 ':'已审核 ')+entries.length+' 行。'+(action==='invoice_return'?'申请人可补充资料后重提。':'可到「批量开票」核对并导出，尚未实际开票。')
   })
 }
 return <fieldset className="ip-pool" data-pool-status={range.status} disabled={busy} aria-label={bulk?'批量开票筛选与处理':'财务开票池筛选与处理'}>
  <InvoicePath status={range.status}/>
  <form className="ip-filters" onSubmit={e=>{e.preventDefault();navigate({start:form.start,end:form.end,q:form.q.trim(),offset:0})}}>
   <label>下单开始日<input type="date" required value={form.start} onChange={e=>change({start:e.target.value})}/></label>
   <label>下单结束日<input type="date" required value={form.end} onChange={e=>change({end:e.target.value})}/></label>
   <label>搜索申请<input type="search" maxLength={250} title="精确查单可粘贴订单编号和网店订单号，中间用空格或制表符分隔" value={form.q} placeholder="申请批次、客户、双单号、票号、品名或 SKU" onChange={e=>change({q:e.target.value})}/></label>
   <Button type="submit" kind={dirty?'primary':'soft'} disabled={form.start>form.end}>查询</Button>
  </form>
  {form.start>form.end&&<p role="alert">开始日不能晚于结束日。</p>}
  {notice&&<p className="sd-hint" role="status">{notice}</p>}
  {problem&&<p className="sd-error" role="alert">{problem} <Button onClick={()=>navigate({})}>重新核对</Button></p>}
  {busy&&<p role="status">正在处理，请稍候…</p>}
  {dirty?<p className="sub row">筛选条件已变更，请点击查询。<Button kind="link" onClick={()=>navigate({})}>取消修改</Button></p>:loading?<p role="status">正在读取开票池…</p>:
   error||!data?<div role="alert" className="sd-error">{error||'无法读取开票池'} <Button onClick={()=>navigate({offset:0})}>重新查询</Button></div>:
   <PoolPage today={session.today} sample={session.localContext==='sample'} pause={pause} focusReady={focusReady} key={url+'-'+data.version} {...{data,edit,choose,range,navigate,commit,preflight,bulk,onBulk}} download={d=>run(()=>exportReady(range,d.version,d.counts.ready))}/>}
 </fieldset>
}
