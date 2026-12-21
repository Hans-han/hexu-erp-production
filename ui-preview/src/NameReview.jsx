import React,{useRef,useState} from 'react'
import {Button} from './ui.jsx'
import {post} from './liveApi.js'
import {compare,differences,changeSelection} from './nameReview.js'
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
export function ReviewRow({item,products,change}){
 const {row,product,issue,checked,saved}=item
 const suggestion=row.options.find(o=>o.sku===row.aiSku)
 const [q,search]=useState('')
 const results=q.trim()?products.filter(p=>label(p).toLowerCase().includes(q.trim().toLowerCase())||p.barcode?.includes(q.trim())).slice(0,12):[]
 return <article className={'nr-item '+(issue?'nr-diff':'')}>
   <strong>第 {row.row} 行 · {row.name}</strong>
   <small>{row.owner||'未填货主'} · {row.sku||'未填 SKU'} · {row.spec||'未填规格'}</small>
   {row.previous&&<small>原映射 · {label(row.previous.product)}</small>}
   <select aria-label={'第'+row.row+'行候选'} value={product?.sku||''} onChange={e=>change({sku:e.target.value})}>
     <option value="">暂不匹配</option>
     {row.options.map(o=><option key={o.sku} value={o.sku}>{o.score==null?'历史':o.score+' 分'} · {label(o.product)}</option>)}
     {product&&!row.options.some(o=>o.sku===product.sku)&&<option value={product.sku}>{label(product)}</option>}
   </select>
   {product&&<div>吉客云 · <b>{product.name}</b> · {product.spec} · {product.code} · {product.owner}
    <small>{row.options.find(o=>o.sku===product.sku)?.reason||'人工选定'}</small></div>}
   {issue&&<strong className="nr-issue">{issue}</strong>}
   {!saved&&suggestion&&<div>
    <b>DeepSeek 建议</b> · {label(suggestion.product)}
    {product?.sku===suggestion.sku?<small>与当前选择一致，仍需人工核对。</small>:
      <Button kind="soft" onClick={()=>change({sku:suggestion.sku})}>改选此项并重新核对</Button>}
   </div>}
   {!saved&&row.aiSku===null&&<small>暂无可采用的 DeepSeek 建议，请人工核对。</small>}
   <details><summary>另找商品</summary>
    <input type="search" placeholder="搜品名、规格、条码或货号" value={q} onChange={e=>search(e.target.value)}/>
    {q&&!results.length&&<small>未找到，请换个关键词</small>}
    {results.map(p=><button type="button" key={p.sku} onClick={()=>{change({sku:p.sku});search('')}}>{label(p)}</button>)}
   </details>
   {saved?<b>已保存映射</b>:<label><input type="checkbox" checked={checked} disabled={!product} onChange={e=>change({checked:e.target.checked})}/>已核对品名、货主及规格{row.previous&&row.previous.product.sku!==product?.sku?'，同意替换原映射':''}</label>}
 </article>
}

export function NameAnalysis({rows,revision,call,act,credential,apply}){
 const [proposal,preview]=useState(null)
 const key=useRef(null)
 if(!rows.length)return null
 const entries=rows.map(({row:r})=>({row:r.row,name:r.name,sku:r.sku||'',owner:r.owner||'',
  spec:r.spec||'',options:r.options.map(o=>o.sku)}))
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
 if(!proposal)return <div className="row">
  <Button kind="soft" onClick={prepare}>预览 DeepSeek 校对 · 本页 {rows.length} 行</Button>
  <small>仅预览，不计费。已审核或有历史映射的行会跳过。</small>
 </div>
 const describe=fields=>fields.filter(Boolean).join(' · ')
 return <section className="nr-item" aria-label="DeepSeek 品名校对">
  <strong>核对即将发送的品名与规格</strong>
  <small>请确认下列文字不含敏感信息。原表、货主、价格、货号和条码列不发送。仅给出候选建议，仍需你逐行确认。</small>
  {proposal.preview.map((item,i)=><div key={entries[i].row}>
   第 {entries[i].row} 行 · {describe(item.原商品)}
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

export default function NameReview({credential}){
 const [scope,source]=useState(''),[batch,load]=useState(null),[list,manage]=useState(null)
 const [marks,mark]=useState({}),[busy,wait]=useState(false),[msg,tell]=useState(''),[error,fail]=useState('')
 const [page,go]=useState(0),[filter,select]=useState('all'),[query,find]=useState('')
 const call=(action,body={})=>post(path,{action,scope:scope.trim(),...body})
 const act=async fn=>{
   if(busy)return
   wait(true);fail('');tell('')
   try{if(!scope.trim())throw Error('请先填写供应商或来源');await fn()}catch(e){fail(e.message)}finally{wait(false)}
 }
 const reset=()=>{load(null);manage(null);mark({});go(0);find('');select('all');fail('');tell('')}
 const items=(batch?.rows||[]).map(row=>{
   const cur=marks[row.row]||{}
   const product=batch.byId.get(cur.sku??row.options[0]?.sku)
   return {row,product,issue:compare(row,product),checked:!!cur.checked,saved:!!cur.saved}
 })
 const chosen=items.filter(i=>i.checked&&!i.saved)
 const diff=items.filter(i=>i.issue)
 const shown=items.filter(i=>filter==='all'||(filter==='diff'?i.issue:!i.product)||(!i.saved&&marks[i.row.row]?.sku))
 const current=shown.slice(page*10,page*10+10)
 const pending=current.filter(({row:r,issue,checked,saved})=>!checked&&!saved&&!r.previous&&
    r.aiSku===undefined&&r.options.length&&(issue||r.options.length>1))
 const apply=suggestions=>{
   const byRow=new Map(suggestions.map(s=>[s.row,s.sku]))
   load({...batch,rows:batch.rows.map(r=>byRow.has(r.row)?{...r,aiSku:byRow.get(r.row)}:r)})
   tell('已核对 '+suggestions.length+' 行，其中 '+suggestions.filter(s=>s.sku).length+' 行有建议。当前选择未改动。')
 }
 const upload=file=>act(async()=>{
   const result=await call('names_match',{filename:file.name,content:await encode(file)})
   const byId=new Map(result.products.map(p=>[p.sku,p]))
   for(const r of result.rows)for(const o of r.options)o.product=byId.get(o.sku)
   reset();load({...result,byId,filename:file.name})
 })
 const save=()=>act(async()=>{
   const entries=chosen.map(({row,product})=>({name:row.name,owner:row.owner,sku:row.sku,spec:row.spec||'',product}))
   const result=await call('names_save',{entries,revision:batch.revision,confirmed:true})
   const next={...marks}
   for(const {row,product} of chosen)next[row.row]={sku:product.sku,saved:true}
   const same=(a,b)=>['name','owner','sku','spec'].every(k=>(a[k]||'')===(b[k]||''))
   for(const item of items){
     const change=chosen.find(c=>same(c.row,item.row))
     if(change&&item.saved&&item.product.sku!==change.product.sku)next[item.row.row]={sku:change.product.sku}
   }
   go(0);mark(next);load({...batch,revision:result.revision});tell('已保存 '+result.count+' 组映射。原始单据及发票品名未改动。')
 })
 const mappingList=()=>act(async()=>{const result=await call('names_list');reset();manage(result)})
 const revoke=r=>act(async()=>{
   const result=await call('names_revoke',{id:r.id,revision:list.revision,confirmed:true})
   manage({revision:result.revision,mappings:list.mappings.filter(x=>x.id!==r.id)});tell('已停用该映射')
 })
 return <details className="nr-panel">
  <summary>上传 Excel / CSV · 开票品名校对</summary>
  <fieldset disabled={busy}>
   <p>上传后先在 ERP 内对照吉客云库存，逐条勾选后保存。仅在主动确认 DeepSeek 校对时发送预览中的品名与规格。</p>
   <input aria-label="供应商或来源" value={scope} placeholder="先填写供应商或来源，区分不同的品名表" maxLength={100} disabled={!!batch||!!list} onChange={e=>source(e.target.value)}/>
   <div className="row">
    {!batch&&!list?<><label className="nr-file">选择表格<input type="file" accept=".xlsx,.csv" disabled={!scope.trim()} onChange={e=>{const file=e.target.files?.[0];e.target.value='';if(file)upload(file)}}/></label>
     <Button disabled={!scope.trim()} onClick={mappingList}>维护映射</Button>
     <Button kind="link" onClick={()=>csv('品名校对模板','\ufeff品名,SKU,货主,规格型号\r\n')}>下载模板</Button></>:
     <Button onClick={()=>{if(!chosen.length||window.confirm('尚有勾选未保存，确定退出本次校对？'))reset()}}>返回上传</Button>}
   </div>
   {!batch&&!list&&<small>首个可见工作表，品名必填，SKU、货主和规格型号选填。最多 1,000 行、3 MB。请将长货号设为文本。</small>}
   {busy&&<p role="status">正在处理…</p>}{error&&<p role="alert">{error}</p>}{msg&&<p role="status">{msg}</p>}
   {list&&<>
    <p>已保存 {list.mappings.length} 组 · 重新上传同来源表格可改配。停用后不再优先推荐。</p>
    <input type="search" placeholder="查原品名、货号或吉客云商品" value={query} onChange={e=>find(e.target.value)}/>
    {list.mappings.filter(r=>[r.name,r.sku,r.owner,r.spec,label(r.product)].join(' ').includes(query)).map(r=><article className="nr-item" key={r.id}>
     <b>{r.name} · {r.sku} · {r.owner} · {r.spec}</b><div>{label(r.product)}</div><small>{r.actor} · {r.time} UTC</small>
     <Button onClick={()=>{if(window.confirm('确认停用 '+r.name+' 的映射？'))revoke(r)}}>停用映射</Button>
    </article>)}
   </>}
   {batch&&<>
    <p>{batch.filename} · 共 {items.length} 行 · 差异 {diff.length} 行 · 已保存 {items.filter(x=>x.saved).length} 行</p>
    <div className="row">
     <select aria-label="校对范围" value={filter} onChange={e=>{select(e.target.value);go(0)}}>
      <option value="all">全部</option><option value="diff">仅差异</option><option value="none">未匹配</option>
     </select>
     <Button disabled={!diff.length} onClick={()=>csv('品名差异报告',differences(items,scope))}>导出全部差异 CSV</Button>
     <Button kind="primary" disabled={!chosen.length} onClick={save}>保存已审核 {chosen.length} 行</Button>
    </div>
    <div className="row"><Button disabled={!page} onClick={()=>go(page-1)}>上一页</Button>
      <small>第 {page+1} 页 · 筛选后 {shown.length} 行</small>
      <Button disabled={(page+1)*10>=shown.length} onClick={()=>go(page+1)}>下一页</Button></div>
    {batch.deepseek?(pending.length?<NameAnalysis key={batch.revision+'-'+pending.map(i=>i.row.row).join('-')}
     rows={pending} {...{call,act,credential,apply}} revision={batch.revision}/>:
     <small>本页没有待 DeepSeek 校对的差异候选。未匹配的品名可用「另找商品」手工选择。</small>):
     <small>当前仅本地匹配。DeepSeek 校对需开通员工 AI 与财务权限，并使用 HTTPS 或本机访问。</small>}
    {current.map(item=><ReviewRow key={item.row.row} item={item} products={batch.products}
      change={patch=>{const k=item.row.row;mark({...marks,[k]:changeSelection(marks[k],patch)})}}/>)}
   </>}
  </fieldset>
 </details>
}
