import React,{useEffect,useRef,useState} from 'react'
import {IconArrowLeft,IconArrowRight,IconCheck,IconDownload,IconFileSpreadsheet,IconChevronRight,IconFileInvoice} from '@tabler/icons-react'
import {Button,money} from './ui.jsx'
import {post} from './liveApi.js'
import {taxSelection,taxEntries,templateIssue,encodeTemplate,checkTaxFile} from './taxExportModel.js'
import TaxReviewLines from './TaxReviewLines.jsx'
import TaxProducts,{focusBlank} from './TaxProducts.jsx'
import {incomplete} from './taxFill.js'
import TaxIntake from './TaxIntake.jsx'
import {arrange,readSources,priorLinks} from './taxArrange.js'
import {ArchiveContext,archiveRequest} from './localArchiveApi.js'
import {collectSources,taxBundle} from './taxArchive.js'
import './taxExport.css'

function BatchHeading({rows,total,preview,result,sample,busy,back,invalid}){
 const kinds=['专票','普票'].map(kind=>{
   const count=rows.filter(r=>r.invoice?.kind===kind).length
   return count?kind+' '+count+' 张':''
 }).filter(Boolean).join(' · ')
 const buyers=new Set(rows.map(r=>r.invoice?.title?.tax)).size
 return <header className="tx-heading">
   <div className="between tx-top">
    <Button kind="link" disabled={busy} onClick={back}><IconArrowLeft size={16}/>返回批量开票</Button>
    {result?<span className="tx-ok"><IconCheck size={16}/>{result.draft?'草稿已生成':'文件已生成'}</span>:
     <div className="tx-step" aria-label="开票步骤">
      <span aria-current={!preview?'step':undefined}><i>{preview?<IconCheck size={13}/>:'1'}</i>填写资料</span>
      <IconChevronRight size={14}/>
      <span aria-current={preview?'step':undefined}><i>2</i>核对明细</span>
     </div>}
   </div>
   <div className="tx-summary">
    <span className="tx-mark"><IconFileInvoice size={24}/></span>
    <div className="tx-caption">
     <h1>{rows.length===1?'税局开票表':'税局批量开票'}</h1>
     {!invalid&&<div>{rows.length===1?rows[0].invoice.title.title+' · '+rows[0].source.order_no:buyers+' 家购方'} · {kinds}</div>}
    </div>
    {!invalid&&<div className="tx-total">价税合计<strong>{money(total)}</strong></div>}
   </div>
   {sample&&<span className="tx-sample">本机演练 · 模拟资料请勿提交税局</span>}
 </header>
}

function ExportResult({rows,result,handoff,sample}){
 const [note,say]=useState('')
 const {filename,mode,serials,draft}=result
 async function copy(){
   // Tabs/newlines must not create extra spreadsheet cells or formulas.
   const safe=value=>String(value).replace(/[\t\r\n]/g,' ').replace(/^\s*[=+@-]/,m=>"'"+m)
   const data=rows.map((r,i)=>[safe(r.source.order_no),safe(r.sku),serials[i]].join('\t'))
   try{
     await navigator.clipboard.writeText(['订单号\tSKU\t发票流水号',...data].join('\n'))
     say('已复制，请先将 Excel 中的三列设为文本，保留全部 20 位流水号。')
   }catch{say('未能复制，请在下方明细中查看流水号。')}
 }
 return <div className="tx-result">
   <strong role="status">已生成 {filename}</strong>
   {draft?<p>草稿已保留空白编码列，请勿上传或登记交接。</p>:mode==='reference'?<p>仅供核对，请勿上传税务局。取得税局空白模板后，可返回上一步沿用已填内容。</p>:<>
    <p>{sample?'演练文件仅供检查，请勿上传。':'请核对税局的开票主体和已开票记录，再到「蓝字发票开具 → 批量开具」导入并确认。'} ERP 尚未登记交接或开票，请勿重复导入。</p>
    <div className="row">
     {mode==='general'&&<small>通用表使用公开字段，请先确认税局校验结果。若需换模板，可点上一步。</small>}
     <Button kind="primary" onClick={()=>handoff(Object.fromEntries(rows.map((r,i)=>[r.source.line_id,serials[i]])))}>登记交接</Button>
     <Button onClick={copy}>复制订单与流水号</Button>
    </div>
    {note&&<small role="status">{note}</small>}
   </>}
 </div>
}

export default function TaxExport({rows,version,cancel,handoff,sample}){
 const [seller,setSeller]=useState(''),[settings,setSettings]=useState({})
 const [mode,setMode]=useState('general'),[file,setFile]=useState(null)
 const [preview,show]=useState(null),[confirmed,confirm]=useState(false)
 const [busy,wait]=useState(false),[error,fail]=useState(''),[result,finish]=useState(null)
 const [notes,setNotes]=useState(''),[files,setFiles]=useState([]),[round,setRound]=useState(null)
 const [inputError,inform]=useState(''),[fileError,fileFail]=useState('')
 const [patch,setPatch]=useState([])
 const openArchive=React.useContext(ArchiveContext)
 const [retain,setRetain]=useState(true), [stored,markStored]=useState(null)
 const pendingArchive=useRef(null)
 const request=useRef(null),panel=useRef(null),upload=useRef(null)
 const {groups,total,issues}=taxSelection(rows)
 const missing=groups.filter(g=>incomplete(settings[g.key])).length
 const template=mode==='template',general=mode==='general'
 const missingCodes=preview?preview.filter(entry=>!entry.code).length:
   groups.reduce((sum,g)=>sum+(settings[g.key]?.code?.trim()?0:g.count),0)
 const draft=missingCodes>0
 const report=round?.report
 const unresolved=!!report?.needs.length,unread=!!notes.trim()||files.length>0
 const blocked=unresolved||unread||busy
 const dirty=!result&&(unread||unresolved||!!report?.sources.length||!!file||!!seller.trim()||Object.values(settings).some(entry=>Object.values(entry).some(Boolean)))
 useEffect(()=>()=>request.current?.abort(),[])
 useEffect(()=>{
   panel.current?.focus({preventScroll:true})
   panel.current?.scrollIntoView?.({block:'start'})
 },[preview,result])
 function back(){
   if(!dirty||window.confirm('返回批量开票会清除本次填写的开票资料，确定返回吗？'))cancel()
 }
 function edit(){
   pendingArchive.current=null;markStored(null)
   finish(null);show(null);confirm(false);fail('')
 }
 function apply(next){
   const report=arrange(rows,next)
   setPatch([]);setSeller(report.draft.seller);setSettings(report.draft.settings)
   setRound({...next,report});fail('');inform('')
 }
 function decide(id,value){
   apply({...round,decisions:{...round.decisions,[id]:value}})
 }
 function undo(){
   setPatch(round.base.patch||[]);setSeller(round.base.seller);setSettings(round.base.settings)
   setNotes(round.notes);setFiles(round.files);setRound(round.previous?{report:round.previous,edited:true,inputs:round.priorInputs}:null);fail('');inform('')
 }
 function manual(){
   if(round&&!round.edited)setRound({...round,edited:true})
   fail('')
 }
 async function run(text=notes,sourceFiles=files){
   if(request.current||(!text.trim()&&!sourceFiles.length)||unresolved||preview)return
   const controller=new AbortController()
   request.current=controller
   wait(true);inform('');fail('')
   try{
     const encoded=await readSources(sourceFiles)
     const data=await post('/api/sales-desk',{action:'tax_arrange',version,text,links:priorLinks(report),files:encoded,
        entries:rows.map(r=>({line_id:r.source.line_id}))},{signal:controller.signal})
     if(controller.signal.aborted)return
     if(!data?.ok||data.version!==version||!Array.isArray(data.parts)||!data.parts.length)
       throw Error('开票资料已变化，请返回批量开票重新核对。')
     const priorInputs=round?.inputs||[]
     const inputs=openArchive?collectSources(priorInputs,text,encoded):[]
     apply({base:{seller,settings,patch},previous:report,parts:data.parts,decisions:{},notes:text,files:sourceFiles,inputs,priorInputs})
     setFiles([]);setNotes('')
   }catch(e){
     if(!controller.signal.aborted)inform(e.message.includes('提交结果未知')?'资料整理中断，可重新整理。尚未生成开票表。':e.message)
   }finally{
     request.current=null
     if(!controller.signal.aborted)wait(false)
   }
 }
 function startReview(e){
   e.preventDefault()
   fail('')
   if(issues.length||blocked)return
   if(!seller.trim()||missing){focusBlank(panel.current);return}
   try{
     if(seller.trim().length<2||seller.trim().length>100)throw Error('请填写 2 至 100 字的销方名称。')
     if(rows.some(r=>r.invoice.title.title.trim()===seller.trim()))throw Error('销方与购买方名称相同，请核实税局登录主体。')
     if(template&&templateIssue(file))throw Error(templateIssue(file))
     const entries=taxEntries(rows,settings)
     show(entries)
   }catch(e){fail(e.message)}
 }
 async function saveArchive(){
   if(!pendingArchive.current)return
   wait(true)
   const {batch,data}=pendingArchive.current
   try{
     const bundle=taxBundle(rows,data,round?.inputs||[],seller.trim(),batch)
     const saved=await archiveRequest(bundle)
     if(!saved.items?.length)throw Error('请核对资料空间中的保存记录。')
     markStored({batch,count:new Set(saved.items.map(it=>it.id)).size})
     pendingArchive.current=null
   }catch(err){
     markStored({error:err.message})
   }finally{wait(false)}
 }
 async function download(){
   if(!confirmed||request.current||!preview||issues.length||result)return
   const controller=new AbortController()
   request.current=controller
   wait(true);fail('')
   try{
     const data=await post('/api/sales-desk',{
       action:'tax_export',version,mode,seller:seller.trim(),confirmed:true,
       template:template?await encodeTemplate(file):'',entries:preview
     },{signal:controller.signal})
     if(controller.signal.aborted)return
     const blob=checkTaxFile(data,{mode,version,count:rows.length,total,missingCodes})
     const link=document.createElement('a')
     link.download=data.filename
     link.href=URL.createObjectURL(blob)
     try{link.click()}finally{setTimeout(()=>URL.revokeObjectURL(link.href),30000)}
     if(openArchive&&retain){
       pendingArchive.current={batch:'KP-'+Date.now()+'-'+data.serials[0].slice(-6),data}
       await saveArchive()
     }
     finish({filename:data.filename,serials:data.serials,mode,draft:data.draft})
   }catch(e){
     if(!controller.signal.aborted){
       fail(e.message.includes('提交结果未知')?'生成文件时连接中断，未调用税局开票。请重试。':e.message)
       confirm(false)
     }
   }finally{
     request.current=null
     if(!controller.signal.aborted)wait(false)
   }
 }
 return <section className="ip-panel tx-panel" ref={panel} tabIndex={-1} aria-label={preview?'核对开票明细':'填写开票资料'} data-tax-export={busy?'busy':dirty?'dirty':'ready'}>
  <BatchHeading {...{rows,total,preview,result,sample,busy,back}} invalid={!!issues.length}/>
  {issues.length?<div className="sd-error" role="alert">{issues.map((s,i)=><div key={i}>{s}</div>)}</div>:<>
   {!preview?<form onSubmit={startReview} className="tx-form" autoComplete="off" onKeyDown={e=>{
     if(e.key!=='Enter'||e.nativeEvent.isComposing||e.target.tagName!=='INPUT'||!e.target.closest('.tx-fields,.tx-seller'))return
     if(unread||unresolved||missing||!seller.trim()||template&&!file){
       e.preventDefault()
       if(unread||unresolved)return
       if(missing||!seller.trim())focusBlank(panel.current)
       else panel.current.querySelector('.tx-file button')?.focus()
     }
   }}>
    <fieldset className="tx-inputs" disabled={busy}>
     <TaxIntake {...{sample,rows,notes,files,run,report,decide}} working={busy} undo={round&&!round.edited&&!unread?undo:null}
       setNotes={value=>{inform('');setNotes(value)}} setFiles={value=>{inform('');setFiles(value)}}/>
     {inputError&&<p className="sd-error" role="alert">{inputError}</p>}
    </fieldset>
    <fieldset className="tx-inputs" disabled={busy||unresolved}>
     <div className="tx-company">
      <label className="tx-seller">销方名称<input required value={seller} maxLength={100} onChange={e=>{setSeller(e.target.value);manual()}} placeholder="填写税局开票主体全称"/></label>
      <small>蓝字发票 · 一般计税，无优惠</small>
     </div>
     <TaxProducts {...{groups,settings,patch,setPatch}} disabled={busy||unresolved}
       change={value=>{setSettings(value);manual()}}/>
    </fieldset>
    <footer className="tx-footer">
     <div className="row tx-format">
      <label>导出格式
       <select disabled={busy||unresolved} value={mode} onChange={e=>{setMode(e.target.value);fileFail('');fail('')}}>
        <option value="general">通用格式</option><option value="template">税局空白模板</option><option value="reference">参考样表</option>
       </select>
      </label>
      {template?<div className="row tx-file">
       <Button disabled={busy||unresolved} onClick={()=>upload.current.click()}><IconFileSpreadsheet size={16}/>{file?'更换模板':'选择模板'}</Button>
       <input ref={upload} type="file" disabled={busy||unresolved} hidden accept=".xlsx" aria-label="税局通用空白模板" onChange={e=>{
        const f=e.target.files?.[0];e.target.value=''
        if(!f)return
        const message=templateIssue(f);fileFail(message);fail('');setFile(message?null:f)
       }}/>
       {file&&<small>{file.name}</small>}
      </div>:<small>{general?'需在税局校验':'仅供核对，不可上传税局'}</small>}
     </div>
     {template&&<small className="tx-help">在「蓝字发票开具 → 批量开具」下载空白 .xlsx（限 3 MB）。请勿上传含数据的文件或内部交接表。</small>}
     {fileError&&<p className="sd-error" role="alert">{fileError}</p>}
     {error&&<p className="sd-error" role="alert">{error}</p>}
     {draft&&!missing&&!unresolved&&!unread&&<p className="tx-draft" role="status">
       {missingCodes} 行缺税收分类编码，目前只能下载草稿。可在上方粘贴 SKU 和编码补齐。
     </p>}
     <div className="row tx-next">
      {unresolved?<small>请先核对资料</small>:unread?<small>请先整理或清空输入</small>:!seller.trim()&&Object.keys(settings).length>0?<Button kind="link" onClick={()=>focusBlank(panel.current)}>补填销方名称</Button>:null}
      <Button type="submit" kind="primary" disabled={blocked||(template&&!file)||!seller.trim()||!!missing}>下一步，核对明细<IconArrowRight size={16}/></Button>
     </div>
    </footer>
   </form>:<>
    <div className="between tx-review"><span>销方　<strong>{seller.trim()}</strong></span><small>{template?file.name:general?'通用格式 · 待税局校验':'参考样表 · 不可直接导入'}</small></div>
    {result&&<ExportResult {...{rows,result,handoff,sample}}/>}
    {result&&stored&&(stored.error?<p className="sd-error" role="alert">文件已生成，本机留存未确认。{stored.error}
      <Button disabled={busy} onClick={saveArchive}>重试保存</Button></p>:
      <div className="tx-local row" role="status">已存入本机资料空间 · {stored.count} 份
       <Button kind="link" onClick={()=>openArchive({batch:stored.batch})}>查看本批资料</Button></div>)}
    <TaxReviewLines key={result?'result':'review'} rows={rows} entries={preview} serials={result?.serials}/>
    {!result&&<>
     {draft&&<p className="tx-draft" role="status">{missingCodes} 行缺税收分类编码，补齐后可交接。</p>}
     {preview.some(e=>e.code)&&<details className="tx-codes">
       <summary>核对随资料带入的编码</summary>
       <ul>{groups.map(g=>settings[g.key]?.code&&<li key={g.key}><span>{g.name} · {g.sku}</span><span>{settings[g.key].code}</span></li>)}</ul>
     </details>}
     {error&&<p className="sd-error" role="alert">{error}</p>}
    </>}
    {!result&&openArchive&&<label className="ip-tick tx-local"><input type="checkbox" disabled={busy} checked={retain} onChange={e=>setRetain(e.target.checked)}/>
     下载时将开票表{round?.inputs?.length?'和本批原始资料（含粘贴原文）':''}存入本机资料空间
    </label>}
    {(!result||!template||draft)&&<footer className="between tx-confirm">
     {!result&&<label className="ip-tick"><input type="checkbox" disabled={busy} checked={confirmed} onChange={e=>confirm(e.target.checked)}/>{draft?'已核对草稿内容，下载不会开票。':'已核对开票主体、购方和明细，确认无重复开票。'}</label>}
     {draft&&!missing&&!unresolved&&!unread&&<p className="tx-draft" role="status">
       {missingCodes} 行缺税收分类编码，目前只能下载草稿。可在上方粘贴 SKU 和编码补齐。
     </p>}
     <div className="row tx-next">
      <Button disabled={busy} onClick={edit}>上一步</Button>
      {!result&&<Button kind="primary" disabled={busy||!confirmed} onClick={download}><IconDownload size={16}/>{busy?'生成中…':draft?'下载草稿':template?'下载税局导入表':general?'下载通用开票表':'下载参考样表'}</Button>}
     </div>
    </footer>}
   </>}
  </>}
 </section>
}
