import React,{useRef,useState} from 'react'
import {IconUpload,IconFileSpreadsheet,IconDownload,IconSparkles,IconBuildingStore,IconClipboardText,IconHistory,IconArrowUp,IconFileText} from '@tabler/icons-react'
import {Button} from './ui.jsx'

export function DropSheet({scope,upload,busy,fail,supplierRef}){
 const [over,highlight]=useState(false)
 function accept(files){
  highlight(false)
  if(busy)return
  if(!scope.trim())return fail('请先填写供应商或来源，再拖入表格。')
  if(files?.length!==1)return fail('每次只接收一张表格，请单独拖入一个文件。')
  if(!/\.(xlsx|csv)$/i.test(files[0].name))return fail('请选择 Excel（.xlsx）或 CSV 文件。')
  upload(files[0])
 }
 const ready=!!scope.trim()
 return <label className={'nr-file nm-drop'+(!ready?' nr-disabled':'')+(over&&ready?' is-over':'')}
  onClick={()=>{if(!ready)supplierRef?.current?.focus()}}
  onDragOver={e=>{e.preventDefault();highlight(true)}}
  onDragLeave={e=>{if(!e.currentTarget.contains(e.relatedTarget))highlight(false)}}
  onDrop={e=>{e.preventDefault();e.stopPropagation();accept(e.dataTransfer.files)}}>
  <span className="nm-sheet-icon" aria-hidden="true">
   <IconFileText size={36}/><IconFileSpreadsheet size={44}/><IconArrowUp size={21}/>
  </span>
  <strong>将 Excel 或 CSV 拖到这里</strong>
  <small>读取首个可见工作表，最多 1,000 行，文件不超过 3 MB</small>
  {ready?<span className="btn btn-primary"><IconUpload size={16}/>选择表格</span>:
    <span className="nm-next"><IconArrowUp size={15}/>先填写上方的供应商或来源</span>}
  <input aria-label="选择表格" type="file" accept=".xlsx,.csv" disabled={!scope.trim()}
   onChange={e=>{if(e.target.files?.length)accept(e.target.files);e.target.value=''}}/>
 </label>
}

export default function MappingInput({scope,source,sources,listId,template,mappingList,upload,busy,fail,noHeader,setNoHeader,sample}){
 const supplierRef=useRef(null)
 const [paste,setPaste]=useState(''),[typing,mode]=useState(false)
 function fromText(text,supplier=scope){
  const rows=text.trimEnd().split(/\r?\n/).filter(s=>s.trim()).map(s=>s.split('\t'))
  if(!rows.length||rows.some(c=>c.length>2||!c[0].trim()))return fail('每行左侧填写发票品名，右侧可粘贴库存全称，最多两列。')
  const quote=value=>'"'+value.trim().replaceAll('"','""')+'"'
  const body=rows.map(([a,b=''])=>quote(a)+','+quote(b)).join('\r\n')
  upload(new File(['\uFEFF发票品名,吉客云库存全称\r\n'+body],'手工品名.csv',{type:'text/csv'}),supplier,false)
 }
 function example(){
  source(sample.supplier)
  fromText(sample.text,sample.supplier)
 }
 return <div className="panel nm-start">
  <section className="nr-start">
   <div className="nm-source-input">
    <div className="between">
     <label htmlFor={listId+'-source'}>供应商或来源</label>
     <Button kind="link" disabled={!scope.trim()} onClick={mappingList}><IconHistory size={16}/>维护映射</Button>
    </div>
    <div className="nm-search"><IconBuildingStore size={18}/>
     <input id={listId+'-source'} type="text" ref={supplierRef} aria-label="供应商或来源" list={listId} value={scope} placeholder="输入供应商全称，或选择已有供应商"
      maxLength={100} onChange={e=>{source(e.target.value);fail('')}}/>
    </div>
    <datalist id={listId}>{sources.map(s=><option key={s} value={s}/>)}</datalist>
   </div>
   {!!sources.length&&<div className="row nm-recent"><small>最近使用</small>{sources.slice(0,3).map(s=>
    <Button kind="link" key={s} onClick={()=>source(s)}>{s}</Button>)}</div>}
   <nav className="tabs" aria-label="录入品名">
    <button type="button" aria-pressed={!typing} className={typing?'':'active'} onClick={()=>{mode(false);fail('')}}><IconUpload size={17}/>上传表格</button>
    <button type="button" aria-pressed={typing} className={typing?'active':''} onClick={()=>{mode(true);fail('')}}><IconClipboardText size={17}/>直接输入或粘贴</button>
   </nav>
   {typing?<><textarea aria-label="输入发票品名" rows={6} value={paste} placeholder={'每行一个发票品名，也能从 Excel 粘贴两列，不含表头。\n产品 1\n产品 2'} onChange={e=>setPaste(e.target.value)}/>
    <div className="between"><small>输入内容会作为 CSV 留在本账套。</small><Button kind="primary" disabled={!scope.trim()||!paste.trim()} onClick={()=>fromText(paste)}>开始配对</Button></div></>:
    <><DropSheet {...{scope,busy,upload,fail,supplierRef}}/>
     <label className="nr-opt"><input type="checkbox" checked={noHeader} onChange={e=>setNoHeader(e.target.checked)}/>表格没有表头，从第一行读取 A、B 列</label></>}
   {sample&&<div className="nm-demo"><Button kind="soft" onClick={example}>试用 4 行示例</Button><small>仅用于当前临时账套</small></div>}
  </section>
  <aside className="nm-guide">
   <div className="between">
    <h2>表格示例</h2>
    <Button kind="link" onClick={template}><IconDownload size={16}/>下载 Excel 模板</Button>
   </div>
   <div className="nm-sheet">
    <table aria-label="两列填写示例">
     <thead><tr><th scope="col"><b>A</b>发票品名</th><th scope="col"><b>B</b>吉客云库存全称</th></tr></thead>
     <tbody>
      <tr><td>白茶沐浴露</td><td>白茶香氛沐浴露 500ml</td></tr>
      <tr><td>山茶精华</td><td>山茶花保湿精华液 50ml</td></tr>
      <tr><td>护手霜</td><td><span>可留空</span></td></tr>
     </tbody>
    </table>
   </div>
   <p>每家供应商单独一张表。B 列不确定时可留空，导入后再<span className="nm-wide">拖拽或</span>点选库存商品。</p>
   <div className="nm-guide-note">
    <h3><IconSparkles size={18}/>AI 辅助校对</h3>
    <p>系统优先使用已审核的映射。遇到同名商品，可让 AI 推荐，核对后再保存。</p>
    <small>原表保存在本账套。发送给 AI 前可预览，需单独确认。</small>
   </div>
  </aside>
 </div>
}
