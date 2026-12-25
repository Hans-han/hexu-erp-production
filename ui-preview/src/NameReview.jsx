import React,{useRef,useState} from 'react'
import {IconArrowRight,IconSparkles,IconSearch,IconDownload,IconArrowsExchange,IconChecks,IconFileSpreadsheet,IconAlertTriangle,IconArrowBackUp} from '@tabler/icons-react'
import {Button,Tag,Drawer} from './ui.jsx'
import {post} from './liveApi.js'
import {keyOf,reviewItem,differences,changeSelection,measureConflict} from './nameReview.js'
import MappingBoard from './MappingBoard.jsx'
import MappingInput from './MappingInput.jsx'
import './nameReview.css'

const path='/api/sales-desk'
const label=p=>[p.name,p.spec,p.code,p.owner,p.sku].filter(Boolean).join(' · ')
const csv=(name,content)=>{
 const a=document.createElement('a')
 a.href=URL.createObjectURL(new Blob([content],{type:'text/csv;charset=utf-8'}))
 a.download=name+'.csv';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000)
}
async function encode(file){
 if(!file.size||file.size>3*1024*1024)throw Error('文件不能为空或超过 3 MB')
 const bytes=new Uint8Array(await file.arrayBuffer())
 let s=''
 for(let i=0;i<bytes.length;i+=16384)s+=String.fromCharCode(...bytes.subarray(i,i+16384))
 return btoa(s)
}
export function ReviewRow({item,products,change,board}){
 const {row,product,issue,checked,saved,bulk,blocked}=item
 const suggestion=row.options.find(o=>o.sku===row.aiSku)
 const [q,search]=useState('')
 const results=q.trim()?products.filter(p=>[label(p),p.sku,p.barcode].join(' ').toLowerCase().includes(q.trim().toLowerCase())).slice(0,12):board?products.slice(0,6):[]
 const choiceLabel=p=>(measureConflict(row,board?.stockMeasures?.[p.sku])?'规格不符 · ':'')+label(p)
 const replace=!!row.previous&&!!product&&(row.stale||row.previous.product.sku!==product.sku)
 const status=saved?row.unchanged?'已匹配':'已保存映射':blocked?'规格冲突':row.inactive?'已停用':bulk?'唯一匹配':!product?'待选择':'待复核'
 return <article {...board?.props} data-blocked={blocked||undefined} className={'nr-item nr-record '+(issue&&!saved?'nr-diff':'')+(checked?' nr-checked':'')}>
  <div className="nr-source">
   {board?<div className="nm-line">{board.handle||<small>第 {row.row} 行</small>}<strong>{row.name}</strong></div>:
     <><small>第 {row.row} 行 · 发票品名</small><strong>{row.name}</strong></>}
   {'stock_name' in row&&(board?<small>表内全称　{row.stock_name||'未填写'}</small>:<div><small>表内库存全称</small>{row.stock_name||'未填写'}</div>)}
   {board&&<IconArrowRight className="nm-link" size={17} aria-hidden="true"/>}
   {(row.owner||row.sku||row.spec)&&<small>{[row.sku,row.owner,row.spec].filter(Boolean).join(' · ')}</small>}
  </div>
  <div className="nr-target">
   {!board&&<small>吉客云库存</small>}
   {board&&!product&&!saved&&<div className="nm-empty">拖入库存商品</div>}
   {product&&<div><div className="nm-product-name"><b>{product.name}</b>{board?<span className="nm-spec">{product.spec||'无规格'}</span>:' · '+(product.spec||'无规格')}</div>
    <small>{product.code||product.sku} · {product.owner}</small></div>}
   {!saved&&<>
    {issue&&<strong className="nr-issue">{blocked&&<IconAlertTriangle size={15}/>}{issue}</strong>}
    {row.previous&&<small>原映射 · {label(row.previous.product)}</small>}
    {!bulk&&(!board||row.options.length>0)&&<select aria-label={'第'+row.row+'行候选'} value={product?.sku||''} onChange={e=>change({sku:e.target.value})}>
      <option value="">选择商品与规格</option>
      {row.options.map(o=><option key={o.sku} value={o.sku}>{o.score!=null?o.score+' 分 · ':''}{choiceLabel(o.product)}</option>)}
      {product&&!row.options.some(o=>o.sku===product.sku)&&<option value={product.sku}>{choiceLabel(product)}</option>}
    </select>}
    {!bulk&&product&&!blocked&&!board?.edited&&<small>{row.options.find(o=>o.sku===product.sku)?.reason||'人工选定'}</small>}
    {suggestion&&<div className="nm-suggestion">
     <b>{row.mockAI?'模拟 AI 建议':'DeepSeek 建议'}</b> · {[suggestion.product.name,suggestion.product.spec,suggestion.product.code||suggestion.sku,suggestion.product.owner].filter(Boolean).join(' · ')}
     {product?.sku===suggestion.sku?<small>与当前选择一致，仍需人工核对。</small>:
       <Button kind="soft" onClick={()=>change({sku:suggestion.sku})}>改选此项并重新核对</Button>}
    </div>}
    {row.aiSku===null&&<small>暂无可采用的 DeepSeek 建议，请人工核对。</small>}
    <details className={board?'nm-alternative':''}><summary>{board?'搜索并选择库存商品':'另找商品'}</summary>
     <input type="search" aria-label={'第'+row.row+'行搜索商品'} placeholder="搜品名、规格、条码或货号" value={q} onChange={e=>search(e.target.value)}/>
     {q&&!results.length&&<small>未找到，请换个关键词</small>}
     {results.map(p=><button type="button" key={p.sku} onClick={()=>{change({sku:p.sku});search('')}}>{choiceLabel(p)}</button>)}
    </details>
   </>}
  </div>
  <div className="nr-check"><Tag tone={blocked?'red':saved||checked?'green':bulk?'blue':'amber'}>{checked?'已勾选':status}</Tag>
   {!saved&&<label><input type="checkbox" checked={checked} disabled={!product||blocked} onChange={e=>change({checked:e.target.checked})}/>
    {blocked?'核对规格后再勾选':row.inactive?'已核对并确认重新启用此映射':replace?'已核对并同意替换原映射':'已核对品名、货主及规格'}</label>}
   {board?.edited&&<Button kind="link" className="nm-undo" onClick={()=>change({sku:undefined})}><IconArrowBackUp size={15}/>还原本行</Button>}
  </div>
 </article>
}

export function NameAnalysis({rows,revision,call,act,credential,apply,simulation=false,stockMeasures}){
 const [proposal,preview]=useState(null)
 const key=useRef(null)
 if(!rows.length)return null
 const entries=rows.map(({row:r})=>({row:r.row,name:r.name,sku:r.sku||'',owner:r.owner||'',
  spec:r.spec||'',...('stock_name' in r?{stock_name:r.stock_name}:{}),options:r.options.map(o=>o.sku)}))
 if(simulation)return <div className="row nm-ai">
  <Button kind="soft" className="nm-suggest-button" onClick={()=>apply(rows.map(({row:r})=>{
    const only=r.options.filter(o=>r.measures?.length&&r.measures.every(m=>stockMeasures?.[o.sku]?.includes(m)))
    return {row:r.row,sku:only.length===1?only[0].sku:null}
  }),true)}><IconSparkles size={16}/>模拟 AI 校对 · {rows.length} 行</Button>
  <small>仅模拟，不联网</small>
 </div>
 const prepare=()=>act(async()=>{
  const result=await call('names_ai',{mode:'preview',entries,revision})
  if(result.preview?.length!==entries.length||!result.receipt)throw Error('未获取完整预览，已保留本地匹配。')
  preview(result)
 })
 const analyze=()=>act(async()=>{
  const api_key=credential?.current||key.current?.value.trim()
  if(!api_key||!(/^[!-~]{1,4096}$/).test(api_key))throw Error('请填写有效的 DeepSeek API Key')
  if(key.current)key.current.value=''
  preview(null)
  const result=await call('names_ai',{mode:'confirm',entries,revision,api_key,
   receipt:proposal.receipt,confirm_analysis:true,confirm_self_pay:true})
  if(result.suggestions?.length!==entries.length||!entries.every((r,i)=>{
   const s=result.suggestions[i]
   return s?.row===r.row&&(s.sku===null||r.options.includes(s.sku))
  }))throw Error('未获取有效建议，已保留本地匹配。')
  apply(result.suggestions)
 })
 if(!proposal)return <div className="row nm-ai">
  <Button kind="soft" className="nm-suggest-button" onClick={prepare}><IconSparkles size={16}/>预览 DeepSeek 校对 · 本页 {rows.length} 行</Button>
  <small>预览不计费</small>
 </div>
 const describe=fields=>fields.filter(Boolean).join(' · ')
 return <section className="nr-item" aria-label="DeepSeek 品名校对">
  <strong>核对即将发送的品名与规格</strong>
  <small>请确认下列文字不含敏感信息。原表、货主、价格、货号和条码列不发送。仅给出候选建议，仍需你逐行确认。</small>
  {proposal.preview.map((item,i)=><div key={entries[i].row}>
   第 {entries[i].row} 行 · {describe(item.原商品)}
   {item.表内库存全称&&<small>表内库存全称 · {item.表内库存全称}</small>}
   <small>候选 · {item.候选.map(describe).join(' / ')}</small>
  </div>)}
  {credential?.current?<small>使用本次助手窗口已填写的 DeepSeek API Key。</small>:
   <label>本次 DeepSeek API Key<input ref={key} type="password" autoComplete="off" maxLength={4096}
    spellCheck={false} placeholder="仅本次使用，不保存"/></label>}
  <small>由此密钥的账号付费。本页合并为一次请求，失败不会自动重试。</small>
  <div className="row"><Button kind="primary" onClick={analyze}>确认自费校对 {entries.length} 行</Button>
   <Button onClick={()=>preview(null)}>取消</Button></div>
 </section>
}

const dateTime=s=>s?new Date(s.replace(' ','T')+'Z').toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false}):''
const matches=(q,...parts)=>parts.join(' ').toLowerCase().includes(q.trim().toLowerCase())
const confirmedExit=()=>window.confirm('有改选或勾选的映射尚未保存，确定放弃这些更改吗？')

export function NameDesk({close}){
 const guard=useRef(null)
 const exit=()=>{if(guard.current?.()!==false)close()}
 return <Drawer title="商品品名映射" subtitle="供方发票品名与吉客云库存对照" className="nr-desk" onClose={exit}>
   <NameReview standalone guard={guard}/>
 </Drawer>
}

export default function NameReview({credential,standalone=false,guard,workspace=false,sample=false,goOrders}){
 const [scope,source]=useState(''),[batch,load]=useState(null),[list,manage]=useState(null)
 const [marks,mark]=useState({}),[busy,wait]=useState(false),[msg,tell]=useState(''),[error,fail]=useState('')
 const [page,go]=useState(0),[filter,select]=useState('all'),[query,find]=useState('')
 const [inactive,showInactive]=useState(false)
 const [noHeader,setNoHeader]=useState(false),[sources,setSources]=useState([]),[history,showHistory]=useState(null)
 const listId=React.useId()
 const call=(action,body={})=>post(path,{action,scope:scope.trim(),...body})
 React.useEffect(()=>{
   if(!standalone)return
   let live=true
   post(path,{action:'names_sources'}).then(x=>{if(live)setSources(x.sources||[])}).catch(()=>{})
   return ()=>{live=false}
 },[standalone])
 const act=async (fn,needSource=true)=>{
   if(busy)return
   wait(true);fail('');tell('')
   try{if(needSource&&!scope.trim())throw Error('请先填写供应商或来源');await fn()}catch(e){fail(e.message)}finally{wait(false)}
 }
 const reset=()=>{load(null);manage(null);mark({});go(0);find('');select('all');fail('');tell('');showHistory(null);showInactive(false)}
 const items=React.useMemo(()=>(batch?.rows||[]).map(row=>({
   ...reviewItem(row,batch.byId,marks[row.row],batch.stock_measures),edited:marks[row.row]?.sku!=null
 })),[batch,marks])
 const dirty=items.some(i=>!i.saved&&(i.checked||i.edited))
 const chosen=items.filter(i=>i.checked)
 const paired=items.length>0&&'stock_name' in items[0].row
 const diff=items.filter(i=>i.issue)
 const accepted=items.filter(i=>i.saved).length
 const pendingManual=items.filter(i=>!i.saved&&!i.bulk)
 const filters=[['all','全部',items],['ready','唯一匹配',items.filter(i=>i.bulk)],
   ['manual','待人工处理',pendingManual],['checked','已勾选',chosen],['saved','已保存',items.filter(i=>i.saved)]]
 const shown=filters.find(([key])=>key===filter)[2].filter(({row:r,product:p})=>
   matches(query,r.name,r.stock_name,r.sku,r.owner,r.spec,p&&label(p)))
 const hiddenCount=chosen.length-shown.filter(i=>i.checked).length
 const index=Math.min(page,Math.max(0,Math.ceil(shown.length/10)-1))
 const current=shown.slice(index*10,index*10+10)
 const available=shown.filter(i=>i.bulk)
 const allMarked=available.length>0&&available.every(i=>i.checked)
 const pending=current.filter(({row:r,issue,checked,saved,bulk,blocked,edited})=>!checked&&!saved&&!bulk&&!blocked&&!edited&&
    !r.previous&&!r.inactive&&!r.exact_sku&&r.aiSku===undefined&&r.options.length>0&&r.options.length<=10&&(issue||r.options.length>1))
 React.useLayoutEffect(()=>{
   if(guard)guard.current=()=>!busy&&(!dirty||confirmedExit())
   const warn=e=>{e.preventDefault();e.returnValue=true}
   if(workspace&&(dirty||busy))window.addEventListener('beforeunload',warn)
   return ()=>{if(guard)guard.current=null;window.removeEventListener('beforeunload',warn)}
 },[guard,busy,dirty,workspace])
 const change=(item,patch)=>{
   if(busy||item.saved)return
   const k=item.row.row
   mark(old=>({...old,[k]:changeSelection(old[k],patch)}));tell('');fail('')
 }
 const apply=(suggestions,simulation=false)=>{
   const byRow=new Map(suggestions.map(s=>[s.row,s.sku]))
   load({...batch,rows:batch.rows.map(r=>byRow.has(r.row)?{...r,aiSku:byRow.get(r.row),mockAI:simulation}:r)})
   tell((simulation?'离线模拟已完成，':'AI 已对比 '+suggestions.length+' 行，')+suggestions.filter(s=>s.sku).length+' 行有建议。当前选择未改动。')
 }
 const upload=(file,supplier=scope,headerless=noHeader)=>act(async()=>{
   if(!supplier.trim())throw Error('请先填写供应商或来源')
   const result=await call('names_match',{filename:file.name,scope:supplier.trim(),content:await encode(file),no_header:headerless})
   const byId=new Map(result.products.map(p=>[p.sku,p]))
   for(const r of result.rows)for(const o of r.options)o.product=byId.get(o.sku)
   reset();load({...result,byId,filename:file.name})
 },false)
 const bulkSelect=()=>{
   const next={...marks}
   for(const {row} of available)next[row.row]={checked:!allMarked,bulk:!allMarked}
   mark(next);fail('');tell('')
 }
 const save=()=>act(async()=>{
   if(hiddenCount&&!window.confirm('将保存全部 '+chosen.length+' 行，其中 '+hiddenCount+' 行在当前筛选范围外。取消后可点「已勾选」查看。确认保存吗？'))return
   const bySource=new Map()
   const entries=chosen.map(({row,product,bulk})=>{
     const key=keyOf(row), prior=bySource.get(key)
     if(prior&&prior.product.sku!==product.sku)throw Error('第 '+prior.row+'、'+row.row+' 行的同一发票品名选了不同商品，请统一后再保存。')
     bySource.set(key,{product,row:row.row})
     return {name:row.name,owner:row.owner,sku:row.sku,spec:row.spec||'',product,
       stock_name:row.stock_name,bulk:bulk&&!!marks[row.row]?.bulk,reactivate:!!row.inactive&&!bulk}
   })
   const result=await call('names_save',{entries,revision:batch.revision,confirmed:true})
   if(!Number.isSafeInteger(result.count)||!Number.isSafeInteger(result.revision))throw Error('请重新读取已保存映射，核对保存结果')
   const next={...marks}
   const rows=batch.rows.map(row=>{
     const item=bySource.get(keyOf(row))
     if(!item)return row
     const {product}=item
     if(marks[row.row]?.checked||row.exact_sku===product.sku){
       next[row.row]={sku:product.sku,saved:true}
     }else{
       next[row.row]={sku:marks[row.row]?.sku??row.exact_sku??'',checked:false}
     }
     return {...row,previous:{product},stale:false,inactive:false,unchanged:false,bulk_ok:false,
       issue:row.issue||(!next[row.row].saved?'已有同名映射，请逐行核对':'')}
   })
   go(0);find('');mark(next);load({...batch,rows,revision:result.revision})
   const remaining=rows.filter(r=>!reviewItem(r,batch.byId,next[r.row],batch.stock_measures).saved)
   select(remaining.length&&paired&&remaining.every(r=>!r.bulk_ok)?'manual':'all')
   setSources(old=>[scope.trim(),...old.filter(s=>s!==scope.trim())])
   const kept=bySource.size-result.count
   const summary=(result.count?'已保存 '+result.count+' 组映射。':'')+(kept?'沿用原映射 '+kept+' 组。':'')
   tell(summary+(remaining.length?'还需处理 '+remaining.length+' 行。':'本表已核对完成。')+'原始单据及发票品名未改动。')
 })
 const mappingList=()=>act(async()=>{const result=await call('names_list');reset();manage(result)})
 const revoke=r=>act(async()=>{
   await call('names_revoke',{id:r.id,revision:list.revision,confirmed:true})
   manage(await call('names_list'));go(0)
   showHistory(null);tell('已停用该映射，历史单据保持原样。')
 })
 const template=()=>act(async()=>{
   const result=await call('names_template')
   const raw=Uint8Array.from(atob(result.content),v=>v.charCodeAt(0))
   const link=document.createElement('a')
   link.href=URL.createObjectURL(new Blob([raw],{type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}))
   link.download='商品品名映射模板.xlsx';link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000)
 },false)
 const viewHistory=r=>act(async()=>{
   if(history?.id===r.id)return showHistory(null)
   const entry={name:r.name,sku:r.sku,owner:r.owner,spec:r.spec}
   const result=await call('names_history',{entry})
   showHistory({id:r.id,rows:result.history})
 })
 const library=(inactive?list?.inactive:list?.mappings)?.filter(r=>matches(query,r.name,r.sku,r.owner,r.spec,r.product&&label(r.product)))||[]
 const back=()=>{if(!dirty||confirmedExit())reset()}
 const analysis=batch&&(batch.deepseek||sample)&&pending.length>0&&<NameAnalysis stockMeasures={batch.stock_measures} simulation={sample&&!batch.deepseek} key={batch.revision+'-'+pending.map(i=>i.row.row).join('-')}
    rows={pending} {...{call,act,credential,apply}} revision={batch.revision}/>
 const body=<fieldset disabled={busy}>
  {!batch&&!list?workspace?<MappingInput {...{scope,source,sources,listId,template,mappingList,upload,busy,fail,noHeader,setNoHeader,sample}}/>:<div className="nr-start">
   <div className="nr-intro"><div><strong>1　准备品名对照表</strong>
     <small>每家供应商单独一张表。可在全称后连写规格，也可另填 SKU、货主或规格型号。</small></div>
     <Button kind="soft" onClick={template}>下载 Excel 模板</Button>
   </div>
   <div className="nr-example" aria-label="两列填写示例">
    <b>A　发票品名</b><b>B　吉客云库存全称</b>
    <span>产品1</span><span>白茶香氛沐浴露500ml</span>
   </div>
   <strong>2　选择供应商并上传</strong>
   <div className="nr-input">
    <label>供应商或来源
     <input data-focus={standalone?'true':undefined} aria-label="供应商或来源" list={listId} value={scope}
       placeholder="输入供应商全称或选择历史来源" maxLength={100} onChange={e=>source(e.target.value)}/>
    </label>
    <datalist id={listId}>{sources.map(s=><option key={s} value={s}/>)}</datalist>
    <Button disabled={!scope.trim()} onClick={mappingList}>维护映射</Button>
   </div>
   <label className="nr-opt"><input type="checkbox" checked={noHeader} onChange={e=>setNoHeader(e.target.checked)}/>
     无表头，从第一行开始，仅按 A、B 两列读取</label>
   <label className={'nr-file'+(!scope.trim()?' nr-disabled':'')}>选择表格
    <input type="file" accept=".xlsx,.csv" disabled={!scope.trim()} onChange={e=>{const file=e.target.files?.[0];e.target.value='';if(file)upload(file)}}/></label>
   <small>支持 XLSX、CSV，首个可见工作表，最多 1,000 行、3 MB。长货号请设为文本。上传后先预览，勾选并保存后才会推荐给销售和财务。</small>
  </div>:<div className="nr-intro">
   <div>{workspace&&<IconFileSpreadsheet size={18}/>}<strong>{scope.trim()}</strong><small>{batch?batch.filename:'已保存的对照关系'} · {batch?items.length+' 行':list.mappings.length+' 组'}</small></div>
   {batch&&workspace&&<span className="nm-progress"><progress aria-label="已保存进度" value={accepted} max={items.length}/>已保存 {accepted} / {items.length}</span>}
   <Button kind={workspace?'link':'plain'} onClick={back}>{workspace&&<IconArrowsExchange size={16}/>}{list?'返回上传 / 改配':'换表或切换供应商'}</Button>
  </div>}
  {busy&&<p role="status">正在核对…</p>}{error&&<p role="alert">{error}</p>}{msg&&<p role="status" className="nr-saved">{msg}</p>}
  {list&&<>
    <small>同一来源重新上传即可改配。停用后不再推荐，原单保留原记录。时间为北京时间。</small>
    {!!list.inactive?.length&&<div className="nr-filter" role="group" aria-label="映射状态">
     {[false,true].map(flag=><Button key={String(flag)} aria-pressed={inactive===flag} onClick={()=>{showInactive(flag);go(0);find('');showHistory(null)}}>
      {flag?'已停用 '+list.inactive.length:'使用中 '+list.mappings.length}</Button>)}
    </div>}
    <input type="search" placeholder="搜发票品名、货号或吉客云商品" value={query} onChange={e=>{find(e.target.value);go(0)}}/>
    {!library.length&&<p>没有符合条件的映射。</p>}
    {library.slice(page*20,page*20+20).map(r=><article className="nr-item" key={r.id}>
     <strong>{[r.name,r.sku,r.owner,r.spec].filter(Boolean).join(' · ')}</strong>
     <div>{r.product?label(r.product):'已停用 · 查看修改记录可核对原商品'}
      {r.conflict&&<small className="nr-issue">规格冲突，已暂停推荐。请重新上传改配或停用。</small>}</div><small>{r.actor} · {dateTime(r.time)}</small>
     <div className="row">
      <Button onClick={()=>viewHistory(r)}>{history?.id===r.id?'收起记录':'修改记录'}</Button>
      {!inactive&&<Button kind="link" onClick={()=>{if(window.confirm('确认停用 '+r.name+' 的映射？'))revoke(r)}}>停用映射</Button>}
     </div>
     {history?.id===r.id&&history.rows.map(log=><small key={log.id}>{dateTime(log.time)} · {log.actor} · {log.product?label(log.product):'已停用'}</small>)}
    </article>)}
    {library.length>20&&<Pages {...{page,go}} count={library.length} size={20}/>}
  </>}
  {batch&&<>
    {!paired&&<p className="nr-issue">未识别到“吉客云库存全称”列，已按旧表推荐候选。请逐行核对，或换用双列模板。</p>}
    <div className={workspace?'nm-range':'nr-filter-wrap'}>
    <div className="nr-filter" role="group" aria-label="校对范围">
     {filters.map(([key,label,values])=><Button key={key} aria-pressed={filter===key} onClick={()=>{select(key);go(0);if(key==='checked')find('')}}>{label} <span>{values.length}</span></Button>)}
    </div>
    <div className={workspace?'nm-search':undefined}>{workspace&&<IconSearch size={16}/>}
     <input type="search" aria-label="筛选表内品名" placeholder="查发票品名、库存全称、SKU 或货主" value={query} onChange={e=>{find(e.target.value);go(0)}}/>
    </div>
    </div>
    <div className="nr-actions">
     {available.length>0&&<Button kind="soft" onClick={bulkSelect}>{workspace&&<IconChecks size={16}/>}{allMarked?'取消勾选':'勾选'}唯一匹配 {available.length} 行</Button>}
     {workspace&&analysis}
     <Button className="nm-export" disabled={!diff.length} kind="link" onClick={()=>csv('品名差异报告',differences(items,scope))}>{workspace&&<IconDownload size={16}/>}导出全部差异 CSV</Button>
     <Button kind="primary" disabled={!chosen.length} onClick={save}>保存已审核 {chosen.length} 行</Button>
    </div>
    {(!workspace||chosen.length>0||shown.length>10)&&<small>批量勾选覆盖当前筛选的所有页。保存包含全部已勾选行{hiddenCount?'，含筛选外 '+hiddenCount+' 行':''}。
      {chosen.length>0&&<Button kind="link" onClick={()=>mark(Object.fromEntries(Object.entries(marks).map(([k,v])=>[k,{...v,checked:false,bulk:false}])))}>清空勾选</Button>}</small>}
    {accepted===items.length?<div className="nr-saved"><b>本表 {accepted} 行已核对</b>
      <p>到销售单打开「登记进项」或「财务核票」，按库存规格选用已审品名。</p>
      <Button kind="link" onClick={mappingList}>查看已保存映射</Button>
      {goOrders&&<Button kind="soft" onClick={goOrders}>去销售单登记进项</Button>}</div>:
      !workspace&&pendingManual.length>0&&filter!=='manual'&&<small>重名、规格冲突、未匹配和改配需逐行确认。<Button kind="link" onClick={()=>{go(0);select('manual');find('')}}>只看待人工处理</Button></small>}
    {!workspace&&analysis}
    {!shown.length&&<p>当前范围没有记录。<Button kind="link" onClick={()=>{go(0);select('all');find('')}}>查看全部</Button></p>}
    {workspace&&pending.length>0&&!batch.deepseek&&!sample&&<small>当前未启用云端校对，可直接拖拽或搜索库存。</small>}
    {workspace&&current.length>0?<MappingBoard key={index+'-'+filter+'-'+query} {...{current,batch,change,busy}}
     render={(item,board)=><ReviewRow key={item.row.row} {...{item,board}} products={batch.products} change={patch=>change(item,patch)}/>}/>:
     current.map(item=><ReviewRow key={item.row.row} item={item} products={batch.products} change={patch=>change(item,patch)}/>)}
    {shown.length>10&&<Pages page={index} go={go} count={shown.length} size={10}/>}
  </>}
 </fieldset>
 return standalone?<section className="nr-panel">{body}</section>:
  <details className="nr-panel"><summary>上传 Excel / CSV · 开票品名校对</summary>{body}</details>
}

function Pages({page,go,count,size}){
 return <div className="row"><Button disabled={!page} onClick={()=>go(page-1)}>上一页</Button>
  <small>第 {page+1} / {Math.ceil(count/size)} 页 · 共 {count} 项</small>
  <Button disabled={(page+1)*size>=count} onClick={()=>go(page+1)}>下一页</Button></div>
}
