import React,{useEffect,useLayoutEffect,useRef,useState} from 'react'
import {IconArrowLeft,IconUpload,IconSearch,IconArchive,IconFileText,IconPhoto,IconFileSpreadsheet,
 IconEye,IconDownload,IconX,IconFolderOpen,IconPaperclip,IconDeviceDesktop,IconChevronRight,
 IconRestore,IconEdit,IconFileTypePdf,IconFileOff} from '@tabler/icons-react'
import {Button,Modal,Tabs,Tag} from './ui.jsx'
import {archiveRequest} from './localArchiveApi.js'
import './localArchive.css'

const kinds=['进项发票','销项发票','开票资料','开票表','回款凭证','合同','物流单据','商品资料','系统生成报表','其他']
const allowed='.pdf,.png,.jpg,.jpeg,.webp,.txt,.csv,.xlsx,.xls,.docx,.doc,.pptx,.ppt'
const imageTypes={png:'image/png',jpg:'image/jpeg',jpeg:'image/jpeg',webp:'image/webp'}
const suffix=name=>name.split('.').pop().toLowerCase()
const supports=name=>[...Object.keys(imageTypes),'xlsx','csv','txt'].includes(suffix(name))
const normalize=s=>String(s||'').normalize('NFKC').trim().toLowerCase()
const codes=s=>[...new Set(s.split(/[\s,，、;；]+/).filter(Boolean))]
const size=n=>n>=1048576?(n/1048576).toFixed(1)+' MB':n>=1024?Math.ceil(n/1024)+' KB':n+' B'
const stamp=s=>new Date(s).toLocaleString('sv-SE',{timeZone:'Asia/Shanghai'}).slice(0,16)
const stem=file=>(file?.name||'').replace(/\.[^.]+$/,'').slice(0,180)
const invalidFile=files=>files.find(f=>!f.size||f.size>12*1048576||!allowed.split(',').includes('.'+suffix(f.name)))
const encode=file=>new Promise((resolve,reject)=>{
 const reader=new FileReader()
 reader.onerror=()=>reject(Error('文件无法读取，请重新选择。'))
 reader.onload=()=>resolve({name:file.name,content:reader.result.split(',')[1]})
 reader.readAsDataURL(file)
})
function fileIcon(name){
 const ext=suffix(name||'')
 const Icon=!ext?IconFileOff:ext==='pdf'?IconFileTypePdf:['xlsx','xls','csv'].includes(ext)?IconFileSpreadsheet:
   Object.hasOwn(imageTypes,ext)?IconPhoto:IconFileText
 return <span className={'la-icon '+(!ext?'la-wait':ext==='pdf'?'la-pdf':'')}><Icon size={21} aria-hidden="true"/></span>
}

function useLeave(guard,busy,dirty=false){
 const allow=()=>!busy&&(!dirty||window.confirm('还有未保存的资料，确定放弃本次填写吗？'))
 useLayoutEffect(()=>{
   if(!guard)return
   guard.current=allow
   return ()=>{if(guard.current===allow)guard.current=null}
 },[guard,allow])
 useEffect(()=>{
   if(!busy&&!dirty)return
   const warn=e=>{e.preventDefault();e.returnValue=''}
   window.addEventListener('beforeunload',warn)
   return ()=>window.removeEventListener('beforeunload',warn)
 },[busy,dirty])
 return allow
}

function Dialog({title,close,children}){
 return <Modal title={title} onClose={close} className="la-modal">
  <div className="la-sheet">
   <header className="between"><h2>{title}</h2><button className="icon-btn" aria-label="关闭" onClick={close}><IconX size={18}/></button></header>
   {children}
  </div>
 </Modal>
}

function Editor({item,initial,files:incoming=[],guard,cancel,complete,changed}){
 const [files,setFiles]=useState(incoming)
 const [over,setOver]=useState(false)
 const [form,setForm]=useState(()=>({
  title:item?.title||(!item&&incoming.length===1?stem(incoming[0]):''),
  kind:item?.kind||initial.kind||'自动识别',brand:item?.brand||initial.brand||'',month:item?.month||'',
  party:item?item.party:initial.party||'',batch:item?item.batch:initial.batch||'',
  orders:item?item.orders.join('，'):initial.order||'',invoices:item?item.invoices.join('，'):initial.invoice||'',
  note:item?.note||''
 }))
 const [busy,wait]=useState(''),[dirty,mark]=useState(!!incoming.length),[error,fail]=useState('')
 const picker=useRef(null),saved=useRef([]),alert=useRef(null)
 const allow=useLeave(guard,!!busy,dirty)
 const close=()=>{if(allow())cancel()}
 const multiple=files.length>1
 const bind=field=>({value:form[field],onChange:e=>{
   mark(true);setForm({...form,[field]:e.target.value});fail('')
 }})
 useEffect(()=>{if(error)alert.current?.scrollIntoView?.({block:'nearest'})},[error])
 function replace(next){
  if(busy)return
  if(item&&next.length>1){fail('每个版本只接受一份文件。');return}
  if(!item&&(!form.title||form.title===stem(files[0]))){
   setForm({...form,title:next.length===1?stem(next[0]):''})
  }
  setFiles(next);mark(true);fail('')
 }
 function add(list){
   if(!list?.length||busy)return
   const next=item?[...list]:[...files,...list]
   const invalid=invalidFile(next)
   if(invalid){fail('请检查「'+invalid.name+'」的格式和大小，单个文件须非空且不超过 12 MB。');return}
   replace(next)
 }
 async function save(e){
   e.preventDefault()
   if(busy)return
   if(!multiple&&!form.title.trim()){fail('请填写资料名称。');return}
   const records=files.length?files:[null]
   const meta={...form,orders:codes(form.orders),invoices:codes(form.invoices)}
   if(meta.orders.length>200||meta.invoices.length>200||[...meta.orders,...meta.invoices].some(s=>s.length>120)){
    fail('订单号和发票号各最多 200 个，每个编号最多 120 字。');return
   }
   if(item)Object.assign(meta,{id:item.id,expected:item.updated})
   fail('')
   for(const [i,file] of records.entries()){
     wait(multiple?'保存 '+(i+1)+' / '+records.length:'保存中…')
     try{
       const payload={...meta,action:'save',title:multiple?stem(file):form.title.trim()}
       if(file)payload.file=await encode(file)
       const result=await archiveRequest(payload)
       saved.current.push(result.item)
       changed(result.item)
     }catch(err){
       if(i)replace(records.slice(i))
       fail((i?'已保存 '+i+' 份，剩余文件请核对后重试。':'')+(file?'「'+file.name+'」':'')+err.message)
       wait('');return
     }
   }
   complete(saved.current)
 }
 return <Dialog title={item?(item.version?'编辑资料':'补充资料'):'新增资料'} close={close}>
  <form onSubmit={save} onDragOver={e=>{e.preventDefault();if(!busy)setOver(true)}}
   onDragLeave={e=>{if(!e.relatedTarget?.nodeType||!e.currentTarget.contains(e.relatedTarget))setOver(false)}}
   onDrop={e=>{e.preventDefault();e.stopPropagation();setOver(false);add(e.dataTransfer.files)}}>
   <fieldset className="la-fields" disabled={!!busy}>
    <div className="la-span">
     <input ref={picker} type="file" accept={allowed} multiple={!item} hidden aria-label="选择附件"
      onChange={e=>{add(e.target.files);e.target.value=''}}/>
     <button type="button" className={'la-drop'+(over?' is-over':'')} onClick={()=>picker.current.click()}>
      <IconUpload size={20}/><strong>{item?.version?'上传新版本':files.length&&!item?'继续添加':'拖入或选择文件'}</strong>
      <small>{item?.version?'保留所有历史版本':'支持 PDF、图片、Office、CSV、TXT'} · 每份 ≤ 12 MB</small>
     </button>
     {item?.version>0&&!files.length&&<p className="sub">原件　{item.filename} · V{item.version}</p>}
     {!!files.length&&<ul className="la-files">{files.map((f,i)=><li key={i}>
      <IconPaperclip size={14}/><span>{f.name}</span><small>{size(f.size)}</small>
      <button type="button" className="icon-btn" aria-label={'移除 '+f.name} onClick={()=>replace(files.filter((_,j)=>j!==i))}><IconX size={16}/></button>
     </li>)}</ul>}
    </div>
    {multiple?<p className="la-span la-info">将按文件名分别保存 {files.length} 份资料，留空时逐份识别，手填信息优先。</p>:
     <label className="la-span">资料名称<input required data-focus maxLength={180} placeholder="例如 12 月进项发票" {...bind('title')}/></label>}
    <label>分类<select {...bind('kind')}>{[...new Set([...(item?[]:['自动识别']),...kinds,form.kind])].map(k=><option key={k}>{k}</option>)}</select></label>
    <label>客户 / 供应商<input {...bind('party')} maxLength={180} placeholder="企业或客户名称"/></label>
    <label>品牌<input {...bind('brand')} maxLength={180} placeholder="自动识别或手填"/></label>
    <label>资料月份<input type="month" {...bind('month')}/></label>
    <small className="la-span">支持文件名「客户：甲公司_品牌：禾序_2026-12_合同」。月份未识别时按入库月归类。</small>
    <label>订单号<input {...bind('orders')} placeholder="多个用逗号或空格分隔"/></label>
    <label>发票号<input {...bind('invoices')} placeholder="可关联多张发票"/></label>
    <label className="la-span">批次号<input maxLength={120} {...bind('batch')} placeholder="可选"/></label>
    <label className="la-span">备注<textarea {...bind('note')} placeholder="可选" maxLength={3000}/></label>
   </fieldset>
   <footer className="la-foot">
    {error&&<p className="la-error" ref={alert} role="alert">{error}</p>}
    <small>{!files.length&&!item?.version?'暂无文件，可先标记待补。':'仅保存在此电脑'}</small>
    <Button disabled={!!busy} onClick={close}>取消</Button>
    <Button type="submit" kind="primary" disabled={!!busy}>{busy||(multiple?'保存 '+files.length+' 份':!files.length&&!item?.version?'保存为待补':'保存资料')}</Button>
   </footer>
  </form>
 </Dialog>
}

function decode(text){
 const raw=atob(text),bytes=new Uint8Array(raw.length)
 for(let i=0;i<raw.length;i++)bytes[i]=raw.charCodeAt(i)
 return bytes
}
function previewData(res){
 const ext=suffix(res.filename)
 if(ext==='xlsx'){
   if(!res.rows?.length)throw Error('此工作表不支持预览，请下载原件查看。')
   return {rows:res.rows}
 }
 const bytes=decode(res.content)
 if(Object.hasOwn(imageTypes,ext)){
   return {url:URL.createObjectURL(new Blob([bytes],{type:imageTypes[ext]}))}
 }
 if(ext!=='txt'&&ext!=='csv')throw Error('此文件请下载后查看。')
 let text
 try{text=new TextDecoder('utf-8',{fatal:true}).decode(bytes)}
 catch{text=new TextDecoder('gb18030').decode(bytes)}
 return {text:text.slice(0,32000),truncated:text.length>32000}
}

function Detail({id,guard,close,edit,changeArchive}){
 const [data,setData]=useState(null),[error,fail]=useState(''),[busy,wait]=useState(false)
 const [preview,show]=useState(null)
 const allow=useLeave(guard,busy)
 const seq=useRef(0)
 async function load(){
  const seqNo=++seq.current
  try{
    const result=await archiveRequest({action:'detail',id})
    if(seqNo===seq.current)setData(result)
  }catch(e){if(seqNo===seq.current)fail(e.message)}
 }
 useEffect(()=>{load();return ()=>{seq.current++}},[id])
 useEffect(()=>()=>{if(preview?.url)URL.revokeObjectURL(preview.url)},[preview?.url])
 const item=data?.item
 const leave=()=>{if(allow()){if(preview){show(null);fail('')}else close()}}
 async function run(fn){
   if(busy)return
   fail('');wait(true)
   try{await fn()}catch(err){fail(err.message)}
   finally{wait(false)}
 }
 function read(v,purpose){
   run(async()=>{
     const res=await archiveRequest({action:'read',id,version:v.version,purpose})
     if(purpose==='preview')show({...previewData(res),v})
     else{
       const a=document.createElement('a')
       a.href=URL.createObjectURL(new Blob([decode(res.content)],{type:'application/octet-stream'}))
       a.download=res.filename
       try{a.click()}finally{setTimeout(()=>URL.revokeObjectURL(a.href),30000)}
     }
     load()
   })
 }
 function archive(){
   run(async()=>{
    const saved=await archiveRequest({action:'archive',id,expected:item.updated,archived:!item.archived})
    changeArchive(saved.item)
   })
 }
 return <Dialog title={preview?'预览 · V'+preview.v.version:'资料详情'} close={leave}>
   {error&&<p role="alert" className="la-error">{error}</p>}
   {!item?!error&&<p className="empty">正在读取…</p>:preview?<div className="la-preview">
     <strong>{preview.v.filename}</strong>
     {preview.url?<img src={preview.url} alt={preview.v.filename}/>:preview.rows?
      <><small>首张可见工作表 · 最多显示前 30 行、12 列，每格最多 140 字</small>
       <div className="table-wrap" tabIndex={0} role="region" aria-label="工作表预览">
        <table><tbody>{preview.rows.map((row,i)=><tr key={i}>{row.map((s,j)=><td key={j}>{s}</td>)}</tr>)}</tbody></table>
       </div></>:<><pre>{preview.text}</pre>{preview.truncated&&<small>仅显示前 32,000 字。</small>}</>}
     <footer className="la-foot">
      <Button disabled={busy} onClick={leave}>返回详情</Button>
      <Button kind="primary" disabled={busy} onClick={()=>read(preview.v,'download')}>下载原件</Button>
     </footer>
   </div>:<>
    <div className="la-detail">
     <div className="la-summary">{fileIcon(item.filename)}<div>
      <h2>{item.title}</h2>
      <small>{item.kind} · {item.archived?'已归档':item.version?'V'+item.version:'待补附件'}</small>
     </div></div>
     <dl>{[['客户 / 供应商',item.party],['订单号',item.orders.join('、')],['发票号',item.invoices.join('、')],['批次号',item.batch],['备注',item.note]]
       .map(([k,v])=>v?<React.Fragment key={k}><dt>{k}</dt><dd>{v}</dd></React.Fragment>:null)}</dl>
     {data.versions.length>0?<section>
       <h3>附件 · {data.versions.length} 个版本</h3>
       {data.versions.map(v=><div key={v.version} className="la-version">
        <div><strong>V{v.version}　{v.filename}</strong><small>{size(v.size)} · {stamp(v.created)} · {v.actor}</small></div>
        {supports(v.filename)&&<Button kind="link" disabled={busy} aria-label={'预览 V'+v.version} onClick={()=>read(v,'preview')}><IconEye size={15}/>预览</Button>}
        <Button kind="link" disabled={busy} aria-label={'下载 V'+v.version} onClick={()=>read(v,'download')}><IconDownload size={15}/>下载</Button>
       </div>)}
       {data.versions.some(v=>!supports(v.filename))&&<p className="sub">PDF 和其他文档请下载到本机查看。</p>}
     </section>:<p className="la-info">此资料还没有附件。</p>}
     <details className="la-history"><summary>操作记录</summary>
      {data.events.map((e,i)=><div key={i}><time>{stamp(e.created)}</time><span>{e.actor}</span><span>{e.action}</span></div>)}
     </details>
    </div>
    <footer className="la-foot">
     <Button disabled={busy} onClick={archive}>{item.archived?<><IconRestore size={16}/>还原</>:<><IconArchive size={16}/>归档</>}</Button>
     {!item.archived&&<Button disabled={busy} kind="primary" onClick={()=>edit(item)}>
      {item.version?<><IconEdit size={16}/>编辑资料</>:<><IconUpload size={16}/>补充附件</>}
     </Button>}
    </footer>
   </>}
 </Dialog>
}

const reports={
 invoice_pool:['开票池工作清单','按下单日期筛选，包含等待审核、交接、回录及已开的申请。不是税局导入表。'],
 finance:['经营财务盘点','原始订单金额、已核价净额、已登记资金和来源覆盖分开列示。不是银行余额或利润表。'],
 parcel_outbound:['出库与运单明细','按记录的发货日期筛选。每行一订单，不把同一运单推定为同一个包裹。']
}
function ReportGenerator({guard,cancel,complete}){
 const [report,choose]=useState('invoice_pool'),[start,from]=useState(''),[end,to]=useState(''),[keyword,search]=useState('')
 const [busy,wait]=useState(false),[error,fail]=useState('')
 const allow=useLeave(guard,busy)
 const close=()=>{if(allow())cancel()}
 async function generate(e){
   e.preventDefault()
   if(busy||start&&end&&start>end)return
   wait(true);fail('')
   try{
    const result=await archiveRequest({action:'generate',report,start,end,keyword:report==='finance'?'':keyword.trim()})
    if(!result?.item?.id||!result?.item?.version)throw Error('未确认报表已保存，请在资料列表核对。')
    complete([result.item])
   }catch(e){fail(e.message||'暂未生成，请核对日期或稍后重试。')}
   finally{wait(false)}
 }
 return <Dialog title="生成并保存 Excel" close={close}>
  <form onSubmit={generate} className="la-editor">
   <fieldset disabled={busy} className="stack">
    <label>报表类型<select aria-label="报表类型" value={report} onChange={e=>{choose(e.target.value);fail('')}}>
     {Object.entries(reports).map(([key,[name]])=><option value={key} key={key}>{name}</option>)}
    </select></label>
    <p className="sub">{reports[report][1]}</p>
    <div className="row">
     <label>开始日期<input type="date" value={start} max={end||undefined} onChange={e=>from(e.target.value)}/></label>
     <label>结束日期<input type="date" value={end} min={start||undefined} onChange={e=>to(e.target.value)}/></label>
    </div>
    {report!=='finance'&&<label>关键词（选填）<input value={keyword} onChange={e=>search(e.target.value)} maxLength={120}/></label>}
    <p className="sub">日期留空代表不限制该端。生成后保存到资料空间，可预览或下载；不改账、不外发。</p>
   </fieldset>
   {error&&<p className="la-error" role="alert">{error}</p>}
   <footer className="la-foot">
    <Button onClick={close} disabled={busy}>取消</Button>
    <Button type="submit" kind="primary" disabled={busy||!!(start&&end&&start>end)}>{busy?'正在生成…':'生成并归档'}</Button>
   </footer>
  </form>
 </Dialog>
}

const emptyInitial={}
export default function LocalArchive({initial=emptyInitial,back,guard,generateEnabled=false}){
 const anchor=initial.order||initial.invoice||initial.batch||initial.party||''
 const [term,search]=useState(anchor),[exact,setExact]=useState(!!anchor),[kind,pick]=useState(initial.kind||'')
 const [rows,update]=useState(null),[error,fail]=useState(''),[status,say]=useState('')
 const [facets,setFacets]=useState({})
 const dimensions=React.useMemo(()=>[['party','客户 / 供应商'],['brand','品牌'],['month','月份'],['format','文件类型']].map(([key,label])=>{
   const values=[...new Set((rows||[]).map(r=>key==='format'?(r.filename?suffix(r.filename).toUpperCase():'待补附件'):r[key]||'待确认'))].sort()
   return [key,label,key==='month'?values.reverse():values]
 }),[rows])
 const grouped=React.useMemo(()=>(rows||[]).map(r=>({...r,format:r.filename?suffix(r.filename).toUpperCase():'待补附件'})),[rows])
 const hasFilters=Object.keys(facets).length>0
 const [view,select]=useState('active'),[limit,more]=useState(50)
 const [dialog,open]=useState(initial.id?{id:initial.id}:null),[over,highlight]=useState(false)
 const picker=useRef(null),seq=useRef(0)
 async function refresh(){
   const n=++seq.current
   try{
     const {items}=await archiveRequest({action:'list'})
     if(n===seq.current){update(items);fail('')}
   }catch(e){if(n===seq.current)fail(e.message)}
 }
 useEffect(()=>{
  if(dialog)return
  refresh()
  window.addEventListener('focus',refresh)
  return ()=>{seq.current++;window.removeEventListener('focus',refresh)}
 },[dialog])
 const q=normalize(term).trim()
 const tokens=q?q.split(/\s+/):[]
 const choices=[...new Set([...kinds,...(rows||[]).map(r=>r.kind),kind].filter(Boolean))]
 const linked=r=>(initial.order?r.orders:initial.invoice?r.invoices:[initial.batch?r.batch:r.party]).some(v=>normalize(v)===normalize(anchor))
 const filtered=grouped.filter(r=>{
   if(Object.entries(facets).some(([key,value])=>(r[key]||'待确认')!==value))return false
   if(kind&&r.kind!==kind)return false
   if(!q)return true
   if(exact)return linked(r)
   const index=[r.title,r.filename,r.kind,r.party,r.brand,r.month,r.format,...r.orders,...r.invoices,r.batch,r.note].map(normalize).join('\n')
   return tokens.every(t=>index.includes(t))
 })
 const active=filtered.filter(r=>!r.archived)
 const lists={active,pending:active.filter(r=>!r.version),archive:filtered.filter(r=>r.archived)}
 const visible=lists[view]
 function clear(){setFacets({});search('');setExact(false);pick('');select('active');more(50)}
 function changed(item){
   update(prev=>[item,...(prev||[]).filter(r=>r.id!==item.id)])
 }
 function complete(saved){
   if(saved.length===1){
    const item=saved[0]
    say('已保存「'+item.title+'」')
    open({id:item.id})
   }else{say('已保存 '+saved.length+' 份资料');open(null)}
   if(!dialog.item){
    clear()
    if(exact&&saved.every(linked)){setExact(true);search(anchor)}
   }
 }
 function add(files){
   if(!files?.length||dialog)return
   const next=[...files]
   const invalid=invalidFile(next)
   if(invalid){fail('请检查「'+invalid.name+'」的格式和大小，单个文件须非空且不超过 12 MB。');return}
   fail('');say('');highlight(false);open({editing:true,files:next})
 }
 const reset=()=>{clear();say('')}
 const empty=!rows?.length&&!term&&!kind&&view==='active'
 return <section className="la-page" aria-label="本机资料空间"
  onDragOver={e=>{e.preventDefault();if(!dialog&&e.dataTransfer.types?.includes('Files'))highlight(true)}}
  onDragLeave={e=>{if(!e.relatedTarget?.nodeType||!e.currentTarget.contains(e.relatedTarget))highlight(false)}}
  onDrop={e=>{e.preventDefault();highlight(false);add(e.dataTransfer.files)}}>
  <header className="page-heading">
   <div className="row">
    <Button className="la-back" aria-label="返回上一页" onClick={back}><IconArrowLeft size={18}/></Button>
    <h1>资料空间</h1><small><IconDeviceDesktop size={15}/> 仅本机</small>
   </div>
   <div className="row">
    <Button onClick={()=>{clear();pick('系统生成报表')}}><IconDownload size={16}/>已生成报表</Button>
    {generateEnabled&&<Button onClick={()=>{say('');open({generate:true})}}><IconFileSpreadsheet size={16}/>生成报表</Button>}
    <Button kind="primary" onClick={()=>{say('');open({editing:true})}}><IconUpload size={16}/>新增资料</Button>
   </div>
  </header>
  <input ref={picker} type="file" accept={allowed} multiple hidden aria-label="选择多份资料"
   onChange={e=>{add(e.target.files);e.target.value=''}}/>
  {error&&<p className="la-error" role="alert">{error} <Button kind="link" onClick={()=>{fail('');refresh()}}>重试</Button></p>}
  {status&&<div className="la-status" role="status"><span>{status}</span><button aria-label="关闭提示" className="icon-btn" onClick={()=>say('')}><IconX size={15}/></button></div>}
  <div className={'panel la-panel'+(over?' is-over':'')}>
   <Tabs label="资料状态" value={view} onChange={v=>{select(v);more(50);say('')}} options={[
     ['active','全部资料 '+active.length],['pending','待补附件 '+lists.pending.length],['archive','已归档 '+lists.archive.length]
   ]}/>
   <div className="la-tools">
    <label><IconSearch size={17}/>
     <input aria-label="搜索资料" type="search" autoComplete="off" placeholder="资料名、客户、订单号、票号或批次" value={term}
      onChange={e=>{search(e.target.value);setExact(false);more(50);say('')}}/>
    </label>
    <select aria-label="按分类筛选" value={kind} onChange={e=>{pick(e.target.value);more(50)}}>
     <option value="">全部分类</option>{choices.map(k=><option key={k}>{k}</option>)}
    </select>
    {(term||kind||hasFilters)&&<Button kind="link" onClick={reset}>清除筛选</Button>}
   </div>
   {!!grouped.length&&<div className="la-facets">
    {dimensions.map(([key,label,choices])=>{
     return <select key={key} aria-label={'按'+label+'筛选'} value={facets[key]||''} onChange={e=>{
       const next={...facets}
       if(e.target.value)next[key]=e.target.value
       else delete next[key]
       setFacets(next);more(50)
     }}><option value="">全部{label}</option>{choices.map(v=><option key={v}>{v}</option>)}</select>
    })}
   </div>}
   {rows===null?<div className="empty">{error?'暂时无法读取资料。':'正在读取资料…'}</div>:
    empty?<button className="la-drop la-empty" onClick={()=>picker.current.click()}>
      <span><IconFolderOpen size={35}/></span>
      <strong>拖入文件，或点击选择</strong>
      <small>支持 PDF、图片、Office、CSV、TXT，每份 ≤ 12 MB</small>
      <small>可多选文件，并关联多笔订单或发票。</small>
     </button>:visible.length===0?<div className="empty">
      {term||kind||hasFilters?'没有符合条件的资料':view==='archive'?'还没有已归档的资料':'没有待补附件'}
      {exact&&<p className="sub">新增资料时会自动带入关联信息。</p>}
     </div>:<>
      <div className="la-line la-cols" aria-hidden="true"><span>资料名称</span><span>关联业务</span><span>更新时间</span><span/></div>
      {visible.slice(0,limit).map(r=>{
       const refs=[...r.orders,...r.invoices,r.batch].filter(Boolean)
       const shown=q?(refs.find(v=>normalize(v)===q)||refs.find(v=>tokens.includes(normalize(v)))||
          refs.find(v=>tokens.some(t=>normalize(v).includes(t)))||refs[0]):refs[0]
       return <button key={r.id} className="la-line la-item" onClick={()=>{say('');open({id:r.id})}}>
        <div className="la-summary">{fileIcon(r.filename)}<div>
         <strong>{r.title}</strong><small>{[r.month,r.kind,r.brand||(r.note?.includes('多品牌')?'多品牌或信息不全':'')].filter(Boolean).join(' · ')}{r.version?' · V'+r.version+' · '+size(r.size):<Tag tone="amber">待补附件</Tag>}</small>
        </div></div>
        <div className="la-refs"><span>{r.party||(r.note?.includes('多客户')?'多客户或信息不全':!refs.length?'—':'')}</span>
         {refs.length>0&&<small>{shown}{refs.length>1?' 等 '+refs.length+' 项':''}</small>}</div>
        <time>{stamp(r.updated)}</time>
        <IconChevronRight size={16}/>
       </button>
      })}
      {visible.length>limit&&<Button kind="link" className="la-more" onClick={()=>more(limit+50)}>查看更多 · 剩余 {visible.length-limit} 份</Button>}
      <button className="la-add" onClick={()=>picker.current.click()}><IconUpload size={15}/> 拖入文件，或点击选择</button>
     </>}
  </div>
  {dialog&&(dialog.generate?<ReportGenerator guard={guard} cancel={()=>open(null)} complete={complete}/>:
   dialog.editing?
   <Editor item={dialog.item} initial={{...(exact?initial:{}),kind}} files={dialog.files} guard={guard} changed={changed}
     cancel={()=>open(dialog.item?{id:dialog.item.id}:null)} complete={complete}/>:
   <Detail id={dialog.id} guard={guard} close={()=>open(null)} edit={item=>open({editing:true,item})}
    changeArchive={item=>{changed(item);say((item.archived?'已归档':'已还原')+'「'+item.title+'」');open(null)}}/>)}
 </section>
}
