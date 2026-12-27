import React,{useEffect,useRef,useState} from 'react'
import {Button,Tag} from './ui.jsx'
import {post,useRead} from './liveApi.js'
import './wechatIntake.css'

const route='/api/sales-desk'
const kinds=['下游订货','上游供货','询价','变更取消','售后','待判断']
const labels={local:'本机整理',deepseek:'DeepSeek',openai:'OpenAI',manual:'手工录入'}
const fields={party:'客户 / 供应商',order_no:'原订单号',name:'原品名',spec:'规格',sku:'货号 / 条码',qty:'数量',unit:'单位',price:'单价（元）',recipient:'收件人',phone:'电话',address:'地址',note:'备注'}
const example='客户：青禾优选\n订单号：SIM-0003\n氨基酸洁面乳 120g AA-120 3支 单价26元\n收件人：陈女士\n地址：杭州市西湖区示例路18号\n\n供应商：素植研社\n山茶花保湿精华液 30ml 8瓶 单价18元\n\n客户：山野研究所\n山茶护手霜 50g 2盒，先不发'
export const canIntake=s=>['sample','reports'].includes(s?.localContext)&&!!s.desk_writes?.includes(route)
export const clipboardImages=e=>Array.from(e.clipboardData?.files||[]).filter(f=>f.type.startsWith('image/'))

// Re-encode screenshot pixels to avoid forwarding file names, EXIF or other metadata.
async function pixels(file){
 if(!['image/png','image/jpeg','image/webp'].includes(file.type)||file.size>12*1024*1024)
  throw Error('请使用 12 MB 以内的 PNG、JPG 或 WebP 图片。')
 const bitmap=await createImageBitmap(file)
 try{
  const scale=Math.min(1,3600/Math.max(bitmap.width,bitmap.height))
  const c=document.createElement('canvas')
  c.width=Math.max(1,Math.round(bitmap.width*scale));c.height=Math.max(1,Math.round(bitmap.height*scale))
  const ctx=c.getContext('2d')
  ctx.fillStyle='#fff';ctx.fillRect(0,0,c.width,c.height);ctx.drawImage(bitmap,0,0,c.width,c.height)
  return c.toDataURL('image/jpeg',0.92)
 }finally{bitmap.close()}
}
const empty=()=>({kind:'待判断',selected:'',evidence:'',...Object.fromEntries(Object.keys(fields).map(k=>[k,'']))})
const wrap=row=>({row,choices:[],errors:[],issues:[],uiKey:crypto.randomUUID()})
const keyed=out=>({...out,lines:out.lines.map(item=>({...item,uiKey:crypto.randomUUID()}))})
function Line({item,index,change,remove,split,dirty,full}){
 const {row:r,choices,errors,issues}=item
 const bad=!dirty&&errors.length>0
 return <section className={'wx-line'+(bad?' wx-bad':'')}>
  <div className="between"><strong>明细 {index+1}　{r.name||r.sku||'待补商品'}</strong>
   <div className="row"><Button kind="link" disabled={full} onClick={split}>复制拆行</Button><Button kind="link" onClick={remove}>移除</Button></div></div>
  {r.evidence&&<blockquote>{r.evidence}</blockquote>}
  {!dirty&&errors.length>0&&<p role="alert" className="wx-error">{errors.join(' · ')}</p>}
  {!dirty&&issues.length>0&&<p className="wx-warning">{issues.join(' · ')}</p>}
  <div className="wx-grid">
   <label>业务类型<select value={r.kind} onChange={e=>change('kind',e.target.value)}>{kinds.map(k=><option key={k}>{k}</option>)}</select></label>
   {Object.entries(fields).map(([k,label])=><label key={k} className={['address','note'].includes(k)?'wx-long':''}>{label}
    <input autoComplete="off" value={r[k]||''} inputMode={['price','qty'].includes(k)?'decimal':k==='phone'?'tel':'text'} maxLength={['address','note'].includes(k)?700:120}
     onChange={e=>change(k,e.target.value)}/></label>)}
   <label className="wx-long">吉客云库存商品
    <select value={r.selected||''} onChange={e=>change('selected',e.target.value)}>
     <option value="">保留原品名 · 待匹配</option>
     {choices.map(p=><option key={p.sku} value={p.sku}>{p.name} · {p.spec} · {p.code||p.sku} · {p.owner}</option>)}
    </select>
   </label>
  </div>
  {choices.length>0?<small>{(choices.find(p=>p.sku===r.selected)||choices[0]).reason}。请核实商品和规格。</small>:<small>可补充吉客云货号后重新检查。</small>}
 </section>
}

function Ledger({initial,download,lookup,run,onPause}){
 const [q,search]=useState(''),[snapshotPage,display]=useState(null),[volume,choose]=useState(1)
 // A search or page turn uses a fixed export snapshot. Only the default list follows GET updates.
 const result=snapshotPage||initial
 const {entries,page=1,pages=1,total=entries.length,snapshot,q:applied='',parts=1}=result
 const changed=q.trim()!==applied
 const paused=!!snapshotPage||changed||volume!==1
 React.useLayoutEffect(()=>{
   onPause(paused)
   return ()=>onPause(false)
 },[paused,onPause])
 function load(phrase,number=1,preserve=false){
  if(!phrase&&!preserve){display(null);search('');choose(1);return}
  run('正在查询台账',async()=>{
   const next=await post(route,{action:'wechat_history',q:phrase,page:number,...(preserve?{snapshot}:{})})
   display(next)
   search(next.q)
   if(!preserve)choose(1)
  })
 }
 return <div className="wx-ledger">
   <div className="between"><strong>我的收单台账</strong><Tag tone="gray">{applied?'筛选结果':'已登记'} {total} 行</Tag></div>
   <p>当前为临时本地账套，关闭服务前请导出。不会修改吉客云、库存、应收或开票池。</p>
   <div className="wx-search">
    <input type="search" aria-label="搜索全部收单" placeholder="客户、商品、订单号或电话" maxLength={120} value={q}
     onChange={e=>search(e.target.value)} onKeyDown={e=>{if(changed&&e.key==='Enter'&&!e.nativeEvent.isComposing){e.preventDefault();load(q.trim())}}}/>
    <Button disabled={!changed} onClick={()=>load(q.trim())}>查询</Button>
    {(q||applied||snapshotPage)&&<Button kind="link" onClick={()=>load('')}>重置</Button>}
   </div>
   {changed&&<small>查询后可翻页或导出筛选结果。</small>}
   <div className="row">
    {parts>1&&<label>分卷导出（从最新记录开始）
     <select aria-label="选择导出卷" value={volume} disabled={changed} onChange={e=>choose(Number(e.target.value))}>
      {Array.from({length:parts},(_,i)=><option key={i} value={i+1}>第 {i+1} 卷，共 {parts} 卷</option>)}
     </select>
    </label>}
    <Button disabled={!entries.length||changed} onClick={()=>download({q:applied,snapshot,part:volume})}>
     {parts>1?'导出本卷 Excel':applied?'导出筛选结果 Excel':'全部导出 Excel'}
    </Button>
   </div>
   {pages>1&&<div className="row">
    <Button disabled={page<=1||changed} onClick={()=>load(applied,page-1,true)}>上一页</Button>
    <span>第 {page} / {pages} 页</span>
    <Button disabled={page>=pages||changed} onClick={()=>load(applied,page+1,true)}>下一页</Button>
   </div>}
   {!entries.length&&<p>{applied?'没有符合条件的明细':'暂无已确认明细'}</p>}
   {entries.map(({id,created,source,row:r,issues,product})=><details key={id}>
    <summary>{r.kind} · {r.party}　{r.name||r.sku} {r.spec}　{r.qty}{r.unit}</summary>
    <p>{created} · {labels[source]}　{r.price&&'单价 ¥'+r.price}</p>
    <p>{product?[product.name,product.spec,product.sku,product.owner].join(' · '):'库存待匹配'}　{r.sku}</p>
    <p>{[r.recipient,r.phone,r.address,r.note].filter(Boolean).join('　')}</p>
    {r.evidence&&<blockquote>{r.evidence}</blockquote>}
    {!!issues.length&&<p className="wx-warning">{issues.join(' · ')}</p>}
    {r.order_no&&<div className="row">{r.order_no}{lookup&&<Button onClick={()=>lookup(r.order_no)}>查对应销售单</Button>}</div>}
   </details>)}
 </div>
}

export default function WechatIntake({session,lookup,initial,consumed,model,secret}){
 const [mode,select]=useState('local'),[text,type]=useState(''),[images,show]=useState([])
 const [active,focus]=useState(0),[sending,consent]=useState(false),[ack,confirm]=useState(false)
 const [result,display]=useState(null),[busy,wait]=useState(''),[failure,fail]=useState(''),[message,say]=useState('')
 const [include,pick]=useState(true),key=useRef(null),file=useRef(null),received=useRef(null)
 const cloud=mode!=='local',lines=result?.lines||[],dirty=result&&!result.revision
 const invalid=lines.filter(i=>i.errors.length).length, flagged=lines.filter(i=>i.issues.length).length
 const [ledgerPaused,pauseLedger]=useState(false)
 const {data,error,retry}=useRead(route+'?view=wechat',{auto:true,paused:!!(busy||text||images.length||result||cloud||ledgerPaused)})
 const hasKey=!!data?.providers?.[mode]||!!(model?.id===mode&&secret?.current)
 const attached=include?images:[]
 const reset=()=>{type('');show([]);display(null);confirm(false);consent(false);pick(true);focus(0);if(key.current)key.current.value=''}
 async function run(label,task){
  if(busy)return
  fail('');say('');wait(label)
  try{await task()}catch(e){fail(e.message||'操作未完成，请检查内容后重试。')}
  finally{wait('')}
 }
 function add(files){
  if(!files.length||busy)return
  run('正在读取截图',async()=>{
   if(images.length+files.length>4)throw Error('每次最多 4 张截图，建议按客户分批整理。')
   const values=[...images]
   for(const f of files)values.push(await pixels(f))
   if(values.reduce((n,s)=>n+s.length,0)>7*1024*1024)throw Error('图片总量过大，请分批整理。')
   show(values);focus(images.length);consent(false);pick(true)
  })
 }
 useEffect(()=>{
  if(!initial||received.current===initial)return
  received.current=initial
  if(initial.text)type(initial.text)
  if(initial.files?.length)add(initial.files)
  consumed?.()
 },[initial])
 function paste(e){
  const files=clipboardImages(e)
  if(files.length&&!result){e.preventDefault();add(files)}
 }
 async function parse(ocr=false){
  await run(ocr?'正在本机提取文字':'正在整理明细',async()=>{
   const source=ocr?'local':mode
   const payload={action:ocr?'wechat_ocr':'wechat_parse',text,images:ocr?images:attached,source}
   if(!ocr&&cloud){
    if(!sending)throw Error('请先确认本次发送范围。')
    payload.consent=true
    payload.api_key=key.current?.value.trim()||(model?.id===mode?secret?.current:'')||''
    if(!hasKey&&!payload.api_key)throw Error('请填写所选服务商的 API Key。')
    if(key.current)key.current.value=''
   }
   consent(false)
   const out=await post(route,payload)
   if(source==='local'){
    type(out.text);pick(false)
   }
   if(ocr){say('文字已提取，可先删去无关信息。原图已从下一次提交中取消勾选。');return}
   confirm(false);display(keyed(out))
  })
 }
 function edit(next){display({...result,lines:next,revision:'',notice:''});confirm(false);fail('')}
 function change(i,k,v){
  const rematch=['name','sku','spec','party'].includes(k)
  edit(lines.map((it,j)=>j!==i?it:{...it,choices:rematch?[]:it.choices,row:{...it.row,[k]:v,...(rematch?{selected:''}:{})}}))
 }
 function update(save){
  run(save?'正在登记':'正在重新匹配',async()=>{
   const out=await post(route,{action:save?'wechat_save':'wechat_check',source:result.source,
     rows:lines.map(it=>it.row),...(save?{revision:result.revision,confirm:ack}:{})})
   if(save){
    reset();select('local');retry();say('已登记 '+out.saved+' 行，可在下方展开或导出。')
   }else{display(keyed(out));confirm(false)}
  })
 }
 function download(params){
  run('正在生成 Excel',async()=>{
   const out=await post(route,{action:'wechat_export',...params})
   const bytes=Uint8Array.from(atob(out.content),ch=>ch.charCodeAt(0))
   const link=document.createElement('a')
   link.href=URL.createObjectURL(new Blob([bytes],{type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}))
   link.download=out.filename;link.click();setTimeout(()=>URL.revokeObjectURL(link.href),30000)
   say('已生成 '+out.count+' 行，共 '+out.total+' 行。请核对下载文件并妥善保管收件信息。')
  })
 }
 if(error)return <div role="alert">{error} <Button onClick={retry}>重试</Button></div>
 if(!data)return <p role="status">正在读取收单台账…</p>
 return <fieldset className="wx-intake" disabled={!!busy}>
  <div className="between"><h3>微信收单</h3><Tag tone="gray">{session.localContext==='sample'?'演练账套':'本地账套'} · {session.username}</Tag></div>
  <p>一次整理一段对话。不同客户请空行分隔。截图只用于本次识别，核对后仅登记明细和原文摘录。</p>
  <div className={result?'wx-review':'wx-start'}>
   <div className="wx-material" onPaste={paste} onDragOver={e=>e.preventDefault()} onDrop={e=>{e.preventDefault();if(!result)add([...e.dataTransfer.files])}}>
    {!result&&<>
     <input type="file" hidden ref={file} multiple accept="image/png,image/jpeg,image/webp" onChange={e=>{add([...e.target.files]);e.target.value=''}}/>
     <button type="button" className="wx-drop" onClick={()=>file.current.click()}>
      <strong>＋ 添加微信截图</strong><span>点选、拖入或粘贴，最多 4 张</span>
     </button>
    </>}
    {!!images.length&&<>
     <div className="row">{images.map((s,i)=><Button key={i} kind={active===i?'soft':'plain'} onClick={()=>focus(i)}>截图 {i+1}</Button>)}
     {!result&&<Button kind="link" onClick={()=>{show(images.filter((_,i)=>i!==active));focus(0);consent(false)}}>移除本张</Button>}</div>
     <div className="wx-shot"><img src={images[active]} alt={'微信原图 '+(active+1)}/></div>
    </>}
    <label>{result?'核对原文':'聊天原文或补充说明'}
     <textarea rows={result?5:6} value={text} readOnly={!!result} maxLength={16000} onChange={e=>{type(e.target.value);consent(false)}} placeholder="粘贴聊天，例如　客户：有间好物　氨基酸洁面乳 120g 3支"/>
    </label>
    {!result&&<div className="row">
     {session.localContext==='sample'&&<Button kind="link" disabled={!!text||!!images.length} onClick={()=>{type(example);select('local');consent(false)}}>填入演练示例</Button>}
     {!!images.length&&<Button onClick={()=>parse(true)}>仅本机提取文字</Button>}
     <Button kind="link" onClick={()=>{reset();fail('');say('')}}>清空</Button>
    </div>}
   </div>
   {!result?<div className="wx-method">
    <div className="wx-options">{['local',...Object.keys(data.providers)].map(id=><button type="button" key={id} aria-pressed={mode===id}
      onClick={()=>{if(key.current)key.current.value='';select(id);consent(false);fail('')}}>{labels[id]}</button>)}</div>
    {!!images.length&&<label className="wx-check"><input type="checkbox" checked={include} onChange={e=>{pick(e.target.checked);consent(false)}}/>本次包含 {images.length} 张原图</label>}
    {cloud?<><label>{labels[mode]} API Key {hasKey?'· 已有可用配置，留空沿用':'· 仅本次使用'}
     <input ref={key} type="password" autoComplete="new-password" placeholder={hasKey?'可留空':'在这里填写，不要贴到聊天原文里'}/></label>
     <label className="wx-check"><input type="checkbox" checked={sending} onChange={e=>consent(e.target.checked)}/>
      确认将 {attached.length} 张截图、{text.length} 字原文交给 {labels[mode]} 处理，可能产生费用。请先遮盖无关个人信息。</label></>:
     <p>本机按文字规则拆单，不调用外部 API。{!data.ocr&&'若本机识图不可用，可直接粘贴文字或选择云端读图。'}</p>}
    <div className="row">
     <Button kind="primary" disabled={(!text.trim()&&!attached.length)||(cloud&&!sending)} onClick={()=>parse()}>整理并核对</Button>
     <Button onClick={()=>{display({source:'manual',lines:[wrap(empty())]});consent(false);if(key.current)key.current.value=''}}>手工录入</Button>
    </div>
   </div>:<div className="wx-items">
    <div className="between"><strong>{labels[result.source]} · 共 {lines.length} 行</strong>
    <Button onClick={()=>{display(null);confirm(false);fail('')}}>返回原文</Button></div>
    {result.notice&&<p className="wx-warning">{result.notice}</p>}
    {lines.map((item,i)=><Line key={item.uiKey} item={item} index={i} dirty={dirty} full={lines.length>=40}
      change={(k,v)=>change(i,k,v)} remove={()=>edit(lines.filter((_,j)=>j!==i))}
      split={()=>{if(lines.length<40)edit([...lines.slice(0,i+1),wrap({...item.row,qty:'',selected:''}),...lines.slice(i+1)])}}/>)}
    <div className="row"><Button disabled={lines.length>=40} onClick={()=>edit([...lines,wrap(empty())])}>＋ 新增明细</Button>
     <Button disabled={!lines.length} kind={dirty?'primary':'plain'} onClick={()=>update(false)}>重新匹配并检查</Button></div>
    {dirty?<p className="wx-warning">内容已修改，请重新匹配并检查。</p>:<>
     <p role="status" className={invalid?'wx-error':'wx-note'}>{invalid} 行需修正 · {flagged} 行有提醒。仅登记本人已核对的内容。</p>
     <label className="wx-check"><input type="checkbox" disabled={!!invalid} checked={ack} onChange={e=>confirm(e.target.checked)}/>我已逐行核对原话、数量、规格及提醒，未匹配项保留待核。</label>
     <Button kind="primary" disabled={!ack||!!invalid||!lines.length} onClick={()=>update(true)}>确认登记 {lines.length} 行</Button>
    </>}
   </div>}
  </div>
  {busy&&<p role="status">{busy}…</p>}
  {failure&&<p role="alert" className="wx-error">{failure}</p>}
  {message&&<p role="status" className="wx-note">{message}</p>}
  <Ledger initial={data} onPause={pauseLedger} {...{lookup,download,run}}/>
 </fieldset>
}
