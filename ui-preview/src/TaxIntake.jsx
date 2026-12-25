import React,{useEffect,useRef,useState} from 'react'
import {IconCircleCheck,IconPaperclip,IconX,IconClipboardText} from '@tabler/icons-react'
import {Button} from './ui.jsx'
import {checkSources,labelValues,sourceSummary} from './taxArrange.js'

function Attention({need,decide}){
 const {id,source,fields,text,options}=need
 return <div className="tx-check">
   <div><strong>{text}</strong>{source&&<small>{source}　{labelValues(fields)}</small>}</div>
   <div className="row">
    {!!options.length&&<select aria-label={text} value="" onChange={e=>{if(e.target.value)decide(id,e.target.value)}}>
      <option value="">请选择</option>{options.map(([k,label])=><option value={k} key={k}>{label}</option>)}
    </select>}
    {source&&<Button onClick={()=>decide(id,'skip')}>忽略此条</Button>}
   </div>
 </div>
}

export default function TaxIntake({sample,rows,notes,setNotes,files,setFiles,run,working,report,decide,undo}){
 const [error,fail]=useState(''),[drag,highlight]=useState(false)
 const input=useRef(null),area=useRef(null)
 const [open,expand]=useState(false)
 useEffect(()=>{if(open)area.current?.focus()},[open])
 const pending=!!report?.needs.length
 const origins=sourceSummary(report?.sources||[])
 function process(text,attachments){
   fail('');expand(false);run(text,attachments)
 }
 function add(list){
   if(working||pending||!list?.length)return
   try{
     const next=[...files,...list]
     checkSources(next)
     setFiles(next);fail('')
     if(!notes.trim()&&!files.length)process(notes,next)
     else expand(true)
   }catch(e){fail(e.message)}
 }
 function paste(e){
   if(working||pending||notes||files.length||!e.clipboardData)return
   const text=e.clipboardData.getData('text/plain')
   if(!text.trim())return
   e.preventDefault()
   if(text.length>30000){fail('一次最多粘贴 3 万字，请分批整理。');return}
   setNotes(text);process(text,[])
 }
 function example(){
   const seen=new Set(),data=['销方名称：模拟销方有限公司']
   const sampleSpec={'AA-120':'120g','CH-030':'30ml','CH-050':'50ml','BT-500':'500ml'}
   for(const r of rows){
     const key=JSON.stringify([r.sku,r.invoice.name])
     if(seen.has(key))continue
     seen.add(key)
     const spec=sampleSpec[r.sku]
     data.push('单位：件，税率：13%，SKU：'+r.sku+'，订单号：'+r.source.order_no+(spec?'，规格：'+spec:''))
   }
   const text=data.join('\n\n')
   setNotes(text);process(text,[])
 }
 const visible=!report||open||!!notes||files.length>0
 return <section className={'tx-incoming'+(drag?' is-drag':'')} aria-label="整理开票资料"
    onDragOver={e=>{e.preventDefault();if(!working&&!pending)highlight(true)}} onDragLeave={()=>highlight(false)}
    onDrop={e=>{e.preventDefault();highlight(false);add(e.dataTransfer.files)}}>
   {report&&<div className="between tx-bar">
     <div className="row">
       <strong role="status" className={pending?'tx-attention':'tx-ok'}>
        {!pending&&!!origins.length&&<IconCircleCheck size={17}/>}
        {pending?report.needs.length+' 项待核对':origins.length?'资料已整理':'未采用资料'}
       </strong>
       {!!report.skipped&&<small>已忽略 {report.skipped} 条</small>}
       {!!origins.length&&<details className="tx-evidence">
        <summary>资料来源</summary>
        <ul>{origins.map(({name,count})=><li key={name}><span>{name}</span><small>{count} 条</small></li>)}</ul>
       </details>}
     </div>
     <div className="row">
      {undo&&<Button kind="link" onClick={undo}>{pending?'返回修正资料':'撤销整理'}</Button>}
      {!pending&&!visible&&<Button onClick={()=>expand(true)}>继续补资料</Button>}
     </div>
   </div>}
   {pending&&<div className="tx-uncertain">{report.needs.map(n=><Attention key={n.id} need={n} decide={decide}/>)}</div>}
   {!pending&&visible&&<>
    <div className="tx-paste">
     <IconClipboardText size={20} aria-hidden="true"/>
     <textarea aria-label="零散开票资料" ref={area} rows={notes?4:1} maxLength={30000} value={notes}
       placeholder="粘贴开票资料，或拖入 Excel / CSV"
       onPaste={paste} onKeyDown={e=>{
        if((e.metaKey||e.ctrlKey)&&e.key==='Enter'&&!e.nativeEvent.isComposing&&(notes.trim()||files.length)){
          e.preventDefault();process(notes,files)
        }
       }} onChange={e=>{setNotes(e.target.value);fail('')}}/>
     <div className="row">
      <input type="file" hidden ref={input} multiple accept=".xlsx,.csv" aria-label="开票资料文件"
       onChange={e=>{add(e.target.files);e.target.value=''}}/>
      <Button onClick={()=>input.current.click()} title="支持 Excel 和 CSV，最多 5 份，合计 3 MB"><IconPaperclip size={15}/>添加资料表</Button>
     </div>
    </div>
    {!!files.length&&<div className="row tx-files">{files.map((f,i)=><Button key={i} onClick={()=>{setFiles(files.filter((_,j)=>i!==j));fail('')}} aria-label={'移除 '+f.name}><span>{f.name}</span><IconX size={13}/></Button>)}</div>}
    <div className="between tx-intake-actions">
      <div className="row">
       <small>{working?'正在核对所选订单…':notes||files.length?'可继续补充后一起整理':'粘贴或上传后自动整理，可撤销'}</small>
       {sample&&!files.length&&!notes&&!report&&<Button kind="link" onClick={example}>填入演练资料</Button>}
      </div>
      <div className="row">
       {(notes||files.length>0||open)&&<Button kind="link" onClick={()=>{setNotes('');setFiles([]);expand(false);fail('')}}>{report&&!notes&&!files.length?'取消补充':'清空输入'}</Button>}
       {(!!notes.trim()||!!files.length||working)&&<Button kind="primary" onClick={()=>process(notes,files)} disabled={working}>{working?'正在整理…':'整理并填入'}</Button>}
      </div>
    </div>
   </>}
   {error&&<p className="sd-error" role="alert">{error}</p>}
 </section>
}
