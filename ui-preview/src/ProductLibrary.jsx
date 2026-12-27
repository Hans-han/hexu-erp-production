import React,{useEffect,useState} from 'react'
import {Button,Drawer,Tag,Tabs} from './ui.jsx'
import {api,post,useRead} from './liveApi.js'
import {draw} from '../../static/products.js'
import './productLibrary.css'

const root='/api/products/'
const kind={note:'笔记',link:'网页资料',image:'商品图片',ppt:'演示文稿',pptx:'演示文稿'}
const stamp=v=>v.replace('T',' ').slice(0,16)
const decodeImage=blob=>createImageBitmap(blob)
const detailURL=sku=>root+'detail?sku='+encodeURIComponent(sku)

function download(blob,name){
  const url=URL.createObjectURL(blob)
  const link=document.createElement('a')
  link.href=url
  link.download=name.replace(/[\\/:*?"<>|\u0000-\u001f]/g,'_')
  link.click()
  setTimeout(()=>URL.revokeObjectURL(url),30000)
}

function saveFile(file){
  return new Promise((resolve,reject)=>{
    const reader=new FileReader()
    reader.onload=()=>resolve({filename:file.name,base64:reader.result.split(',')[1]})
    reader.onerror=()=>reject(Error('无法读取文件'))
    reader.readAsDataURL(file)
  })
}

function Loading({request}){
  if(request.loading)return <p role="status">正在读取…</p>
  if(request.error)return <p role="alert">{request.error}<Button onClick={request.retry}>重试</Button></p>
  return null
}

const endpointFor=item=>item.kind==='note'?'notes':item.kind==='link'?'links':'assets'
export function sourceGroups(sources){
  const groups=new Map()
  for(const source of sources){
    const key=source.root_id??source.id
    if(!groups.has(key))groups.set(key,[])
    groups.get(key).push(source)
  }
  return [...groups.values()].map(rows=>rows.sort((a,b)=>b.version-a.version))
}

function SourceRecord({item,byId,downloadFile}){
  const restored=byId.get(item.restored_from)
  const origin=byId.get(item.deck_id||item.page_id)
  return <div className="pl-record">
    <strong>{item.title} · V{item.version||1}</strong>
    <small>#{item.id} · {item.actor||'原记录未标注经手人'} · {stamp(item.created)}</small>
    {restored&&<small>从 V{restored.version||1} 恢复</small>}
    {origin&&<small>提取自 {origin.title} · V{origin.version||1} · #{origin.id}</small>}
    {item.url&&<p>{item.url}</p>}
    {item.content&&<p className="pl-copy">{item.content}</p>}
    {!!item.size&&<>
      <small>{item.size.toLocaleString('zh-CN')} 字节{item.digest?' · SHA-256 '+item.digest.slice(0,12):''}</small>
      <Button onClick={()=>downloadFile(item)}>下载 V{item.version||1} 原件</Button>
    </>}
  </div>
}

export function SourceHistory({versions,byId,edit,busy,save,revise,downloadFile}){
  const [current,...past]=versions
  const [choice,choose]=useState('')
  const [confirm,ask]=useState(false)
  const earlier=past.find(v=>String(v.id)===choice)||past[0]
  const changed=earlier&&[['title','标题'],['url','链接'],['content','正文'],['mime','格式']]
    .filter(([k])=>earlier[k]!==current[k]).map(([,name])=>name)
  if(earlier&&current.size&&earlier.size){
    if(!current.digest||!earlier.digest)changed.push('原件需下载核对')
    else if(current.digest!==earlier.digest)changed.push('文件内容')
  }
  return <details className="pl-card">
    <summary>{current.title} · {kind[current.kind]||'资料'} · V{current.version||1} · {stamp(current.created)}</summary>
    <div className="pl-revisions">
      <div className="between"><b>当前版本</b>
        {edit&&<Button disabled={busy} onClick={()=>revise(current)}>新增版本</Button>}
      </div>
      <SourceRecord item={current} {...{byId,downloadFile}}/>
      {earlier&&<>
        <label>对比历史版本<select disabled={busy} value={earlier.id} onChange={e=>{choose(e.target.value);ask(false)}}>
          {past.map(s=><option key={s.id} value={s.id}>V{s.version||1} · {stamp(s.created)} · {s.title}</option>)}
        </select></label>
        <small>{changed.length?'差异项 · '+changed.join('、'):'与当前版本内容一致'}</small>
        <SourceRecord item={earlier} {...{byId,downloadFile}}/>
        {edit&&changed.length>0&&(confirm?<div className="pl-restore">
          <p>将 V{earlier.version||1} 另存为 V{current.version+1}，保留所有原件和已保存的海报。</p>
          <div className="row"><Button disabled={busy} kind="primary" onClick={()=>save(endpointFor(current),()=>({
            previous_id:current.id,restore_id:earlier.id
          }))}>确认恢复为新版本</Button><Button disabled={busy} onClick={()=>ask(false)}>取消</Button></div>
        </div>:<Button disabled={busy} onClick={()=>ask(true)}>恢复 V{earlier.version||1}</Button>)}
      </>}
    </div>
  </details>
}

export function Sources({sources,edit,busy,save}){
  const [kindTab,setTab]=useState('notes')
  const [previous,select]=useState(null)
  const formRef=React.useRef(null)
  const groups=sourceGroups(sources)
  const byId=new Map(sources.map(s=>[s.id,s]))
  const [error,fail]=useState('')
  function revise(item){
    fail('');select(item);setTab(item?endpointFor(item):'notes')
    if(item)requestAnimationFrame(()=>formRef.current?.scrollIntoView({block:'start'}))
  }
  async function getFile(item){
    fail('')
    try{
      const file=await api(root+'asset?id='+item.id)
      if(!file.base64||file.mime!==item.mime)throw Error('素材已变化，请重新读取')
      const bytes=Uint8Array.from(atob(file.base64),c=>c.charCodeAt(0))
      if(bytes.length!==item.size)throw Error('素材内容不完整')
      download(new Blob([bytes],{type:file.mime}),'V'+(item.version||1)+'-'+file.filename)
    }catch(e){fail(e.message)}
  }
  function add(event){
    event.preventDefault()
    const form=Object.fromEntries(new FormData(event.currentTarget))
    const base=previous?{previous_id:previous.id}:{}
    fail('')
    if(kindTab==='assets'){
      const limit=/\.pptx?$/i.test(form.file.name)?16:4
      if(!form.file.size||form.file.size>limit*1024*1024){fail('文件为空或超过 '+limit+' MiB');return}
      save(kindTab,async()=>({...await saveFile(form.file),...base}))
    }else{
      if(kindTab==='links'){
        let url
        try{url=new URL(form.url)}catch{fail('请填写完整的网址');return}
        if(url.protocol!=='https:'||url.username||url.password||url.search||url.hash){fail('请使用不含账号、密码、查询参数或片段的 HTTPS 地址');return}
      }
      save(kindTab,()=>({...form,...base}))
    }
  }
  return <>
    {edit&&<form key={previous?.id||kindTab} ref={formRef} className="pl-form" onSubmit={add}>
      {previous?<div className="between"><b>更新 {previous.title} · V{previous.version} → V{previous.version+1}</b>
        <Button disabled={busy} onClick={()=>revise(null)}>取消更新</Button>
      </div>:<label>新增资料<select disabled={busy} value={kindTab} onChange={e=>{fail('');setTab(e.target.value)}}>
        <option value="notes">商品笔记</option><option value="assets">商品图或演示文稿</option><option value="links">资料链接</option>
      </select></label>}
      {kindTab==='assets'?<label>选择文件<input type="file" accept=".png,.jpeg,.jpg,.webp,.ppt,.pptx" name="file" required/>
        <small>图片上限 4 MiB，PPT 或 PPTX 上限 16 MiB。</small></label>:<>
        <label>资料标题<input name="title" defaultValue={previous?.title} required maxLength={160}/></label>
        {kindTab==='links'&&<label>HTTPS 地址<input type="url" defaultValue={previous?.url} name="url" required maxLength={2000}/></label>}
        <label>资料内容<textarea required={kindTab==='notes'} defaultValue={previous?.content} rows={3} name="content" maxLength={24000}/></label>
      </>}
      <small>{previous?'将追加新版本，保留原件。':'同名资料会独立保存。更新已有资料请展开下方条目，点「新增版本」。'}仅供内部使用，不自动访问网页。请勿填写个人信息或凭证。</small>
      <Button kind="primary" type="submit" disabled={busy}>{previous?'保存新版本':'保存资料'}</Button>
    </form>}
    {error&&<p role="alert">{error}</p>}
    <h3>资料与笔记 · {groups.length} 份 · 共 {sources.length} 个版本</h3>
    {groups.map(versions=><SourceHistory key={versions[0].id} downloadFile={getFile}
      {...{versions,byId,edit:edit&&!previous,busy,save,revise}}/>)}
  </>
}

export function posterExcerpt(content,start,end){
  const text=typeof content==='string'?content.replace(/\r\n?/g,'\n'):''
  const selected=Number.isInteger(start)&&Number.isInteger(end)&&start>=0&&end>start&&end<=text.length
  const excerpt=(selected?text.slice(start,end):text).trim()
  if(!excerpt)return {error:'所选资料没有可用正文。'}
  if(excerpt.length>160)return {error:'请先在原文框里选取 160 字以内的文案。'}
  return {excerpt}
}

export function Posters({detail,edit,busy,save,onDraftChange}){

  const {product,sources,drafts}=detail
  const active=sourceGroups(sources).map(versions=>versions[0])
  const optionLabel=s=>s.title+(s.version>1||active.some(i=>i.id!==s.id&&i.kind===s.kind&&i.title===s.title)?' · V'+s.version+' · #'+s.id:'')
  const [poster,show]=useState(null)
  const [error,fail]=useState('')
  const [rendering,wait]=useState(false)
  const [draft,update]=useState({title:product.name.slice(0,40),copy:'',theme:'forest',layout:'editorial',image_id:'',source_id:''})
  const [excerptNotice,inform]=useState('')
  const [excerptOrigin,identify]=useState('')
  const source=active.find(i=>String(i.id)===draft.source_id&&i.kind!=='image')
  const excerptRef=React.useRef(null)
  const assets=active.filter(i=>i.kind==='image')
  const paired=i=>!!source&&(String(i.deck_id)===String(source.id)||String(i.page_id)===String(source.id))
  const linked=assets.filter(paired), other=assets.filter(i=>!paired(i))
  function change(key,value){
    update(prev=>({...prev,[key]:value}));show(null);fail('');inform('')
    onDraftChange?.()
  }
  function field(key){
    return {value:draft[key],disabled:busy||rendering,onChange:e=>{
      if(key==='copy'&&!e.target.value.trim())identify('')
      change(key,e.target.value)
    }}
  }
  function insertExcerpt(){
    const el=excerptRef.current
    if(!edit||busy||rendering||!el)return
    const result=posterExcerpt(el.value,el.selectionStart,el.selectionEnd)
    if(result.error){fail(result.error);inform('');return}
    change('copy',result.excerpt)
    identify(draft.source_id)
    inform('已填入原文，仍可编辑。生成预览前请复核。')
  }
  async function preview(record){
    show(null);wait(true);fail('')
    try{
      if(!record&&draft.copy.trim()&&excerptOrigin&&excerptOrigin!==draft.source_id)
        throw Error('文案含上一份资料的摘录。请重新选取当前资料原文，或清空文案后重新填写。')
      const snapshot=record?.snapshot||{...draft,sku:product.sku,brand:product.brand,product:product.name}
      if(!snapshot.title.trim())throw Error('请填写海报标题')
      const canvas=document.createElement('canvas')
      await draw(canvas,snapshot,{api,decodeImage})
      show({version:record?.version,image:canvas.toDataURL('image/png')})
    }catch(e){fail(e.message)}
    finally{wait(false)}
  }
  return <>
    {edit&&<form className="pl-form" onSubmit={e=>{
      e.preventDefault()
      if(!busy&&!rendering&&poster&&!poster.version)save('drafts',()=>draft)
    }}>
      <label>海报标题<input {...field('title')} required maxLength={40}/></label>
      <label>宣传文案<textarea {...field('copy')} rows={2} maxLength={160}/></label>
      <label>引用资料<select {...field('source_id')}><option value="">不引用</option>
        {active.filter(i=>i.kind!=='image').map(i=><option key={i.id} value={i.id}>{optionLabel(i)}</option>)}
      </select></label>
      {source&&<div className="pl-excerpt">
        {source.content?.trim()?<>
          <label>资料原文<textarea key={source.id} ref={excerptRef} value={source.content} rows={5} readOnly/></label>
          <small>可先选一段原文；未选时仅使用不超过 160 字的完整内容。</small>
          <Button disabled={busy||rendering} onClick={insertExcerpt}>{draft.copy?'用所选原文替换文案':'把所选原文填入文案'}</Button>
          {excerptNotice&&<small role="status">{excerptNotice}</small>}
        </>:<small>{source.kind==='link'?'此链接尚无正文摘录，可在「资料与笔记」补充网页原文。':'此资料没有可用正文，可按原件核对后填写文案。'}</small>}
      </div>}
      <label>商品图<select {...field('image_id')}><option value="">纯文字海报</option>
        {!!linked.length&&<optgroup label="该资料附带的图">{linked.map(i=><option key={i.id} value={i.id}>{optionLabel(i)}</option>)}</optgroup>}
        {!!other.length&&<optgroup label="其他商品图">{other.map(i=><option key={i.id} value={i.id}>{optionLabel(i)}</option>)}</optgroup>}
      </select></label>
      <label>主题<select {...field('theme')}><option value="forest">松绿</option><option value="sand">浅沙</option><option value="ink">墨蓝</option></select></label>
      <label>版式<select {...field('layout')}><option value="editorial">标题优先</option><option value="product">商品图优先</option></select></label>
      <div className="row"><Button disabled={busy||rendering} onClick={()=>preview()}>生成预览</Button>
        <Button kind="primary" type="submit" disabled={busy||rendering||!poster||!!poster.version}>保存为新版本</Button></div>
      <small>先核对品名、规格和文案，再保存海报。不会自动分享或发布。</small>
    </form>}
    {rendering&&<p role="status">正在生成海报…</p>}
    {error&&<p role="alert">{error}</p>}
    {poster&&<div className="pl-poster"><img src={poster.image} alt="商品海报预览"/>
      {poster.version&&<a className="btn btn-plain" href={poster.image} download={'海报-V'+poster.version+'.png'}>下载 V{poster.version} PNG</a>}
    </div>}
    <h3>已保存的海报 · {drafts.length}</h3>
    {drafts.map(d=><div key={d.id} className="pl-card">
      <div className="between"><b>V{d.version} · {d.snapshot.title}</b>
        <Button disabled={busy||rendering} onClick={()=>preview(d)}>查看版本</Button></div>
      <small>{stamp(d.created)} · {d.approved_at?'已定稿':'内部草稿'}{d.snapshot.source_title&&' · 依据 '+d.snapshot.source_title}</small>
    </div>)}
  </>
}

function Archive({entry,edit,busy,wait,back,dirty}){
  const {sku}=entry
  const [bound,open]=useState(!entry.sku_id)
  const [tab,pick]=useState('sources')
  const [notice,tell]=useState('')
  const [error,fail]=useState('')
  const known=useRead(bound?'':root+'list?exact_sku='+encodeURIComponent(sku))
  const exists=bound||known.data?.rows?.some(row=>row.sku===sku)
  const detail=useRead(exists?detailURL(sku):'')
  const data=detail.data
  async function save(kind,collect){
    if(!edit||busy)return
    wait(true);fail('');tell('')
    try{
      const payload=await collect()
      const saved=await post(root+kind,{...payload,sku})
      const fresh=await api(detailURL(sku))
      if(fresh.product.sku!==sku||(kind==='drafts'?!fresh.drafts.some(d=>d.id===saved.id&&d.version===saved.version):
         kind!=='list'&&!fresh.sources.some(s=>s.id===saved.id)))throw Error('保存结果未核实，请重新读取档案后核对')
      tell(kind==='drafts'?'海报 V'+saved.version+' 已保存并回读。':kind==='list'?'已按货主和规格建档。':
        saved.version>1?'资料已'+(payload.restore_id?'恢复':'更新')+'为 V'+saved.version+'。原版本仍可查看。':'资料已保存并回读。')
      dirty.current=false
      open(true);detail.retry()
    }catch(e){fail(e.message)}
    finally{wait(false)}
  }
  return <>
    <div className="between"><Button disabled={busy} onClick={back}>返回商品列表</Button>
      <Tag>{data?'内部档案':'吉客云目录'}</Tag></div>
    <div><h3>{data?.product.name||entry.name}</h3><small>{sku} {data?.product.brand}</small>
      {entry.sku_id&&<p>{entry.owner} · {entry.spec} · 货号 {entry.code||'未提供'} · 条码 {entry.barcode||'未提供'}</p>}</div>
    {error&&<p role="alert">{error}</p>}
    {notice&&<p role="status">{notice}</p>}
    <Loading request={known}/><Loading request={detail}/>
    {!exists&&known.data&&(edit?<form className="pl-form" onSubmit={e=>{
      e.preventDefault()
      const brand=new FormData(e.currentTarget).get('brand')
      save('list',()=>({brand,signature:entry.signature}))
    }}>
      <label>品牌（可选）<input name="brand" maxLength={100}/></label>
      <small>请核对货主、商品及规格。只建立 ERP 内部档案，保留吉客云原值。</small>
      <Button type="submit" kind="primary" disabled={busy}>确认建档</Button>
    </form>:<p>此规格尚未建立内部档案。</p>)}
    {data&&<>
      <Tabs value={tab} label="商品资料" options={[['sources','资料与笔记'],['poster','商品海报'],['history','档案变更']]} onChange={v=>{if(!busy){pick(v);tell('');fail('')}}}/>
      {tab==='sources'?<Sources sources={data.sources} {...{edit,busy,save}}/>:
        tab==='poster'?<Posters detail={data} {...{edit,busy,save}} onDraftChange={()=>{dirty.current=true}}/>:
        <><h3>当前档案版本 {data.product.revision} · 最近 20 次修改</h3>
          {!data.changes.length&&<p>建档后未修改过商品名称或品牌。</p>}
          {data.changes.map(c=><article className="pl-card" key={c.revision}>
            <b>版本 {c.revision} · {c.actor} · {stamp(c.changed_at)}</b>
            <p>{c.old_name} {c.old_brand} → {c.new_name} {c.new_brand}</p>
          </article>)}</>}
    </>}
  </>
}

export default function ProductLibrary({session,initial='',close}){
  const [tab,pick]=useState('catalog')
  const [search,input]=useState(initial)
  const [query,load]=useState({q:initial,offset:0})
  const [item,select]=useState(null)
  const [busy,wait]=useState(false)
  const dirty=React.useRef(false)
  const canLeave=()=>!busy&&(!dirty.current||window.confirm('商品档案还未保存，确定离开吗？'))
  const catalog=tab==='catalog'
  const list=useRead(item?'':root+tab+'?'+new URLSearchParams(query),{auto:true})
  const data=list.data
  const edit=session.can_write_products===true
  const read=session.can_read_products===true
  function reset(tab){
    pick(tab);input('');load({q:'',offset:0})
  }
  return <Drawer className="pl-drawer" canLeave={canLeave} title="商品档案" subtitle="按货主和 SKU 识别规格 · 吉客云只读" onClose={()=>{if(!busy)close()}}>
   <div className="stack" onChangeCapture={e=>{if(item&&e.target.closest('.pl-form'))dirty.current=true}}>
    {item?<Archive key={item.sku} entry={item} {...{edit,busy,wait,dirty}} back={()=>{if(canLeave()){dirty.current=false;select(null)}}}/>:<>
      {read?<Tabs label="档案范围" value={tab} options={[['catalog','吉客云商品目录'],['list','内部档案']]} onChange={reset}/>:<p>当前账号只读商品目录。个人账号按岗位查看内部资料。</p>}
      <form className="row" onSubmit={e=>{e.preventDefault();load({q:search.trim(),offset:0});list.retry()}}>
        <input type="search" aria-label="搜索商品档案" placeholder={catalog?'商品、规格、货号、条码或 SKU':'商品、品牌、SKU 或资料关键词'} value={search} maxLength={150} onChange={e=>input(e.target.value)}/>
        <Button type="submit" kind="primary">查询</Button><Button onClick={()=>reset(tab)}>重置</Button>
      </form>
      <Loading request={list}/>
      {data&&catalog&&data.state!=='ready'&&<p role="alert">{({error:'库存快照无法读取，请检查同步记录。',unsupported:'旧库存缺少稳定 SKU 编号，请同步完整库存。',unconfigured:'尚未接入吉客云库存快照。'})[data.state]}</p>}
      {data&&(!catalog||data.state==='ready')&&<>
        {catalog&&<small>共 {data.total} 个规格 · 快照 {stamp(data.observed_at)}</small>}
        {!data.rows.length&&<p>{query.q?'没有匹配商品，请调整关键词。':'暂无内部档案，可从吉客云商品目录按规格建档。'}</p>}
        {data.rows.map(row=><article className="pl-card" key={row.sku}>
          <div className="between"><strong>{row.name||'品名缺失'}</strong>
            {read&&!row.conflict&&<Button onClick={()=>select(row)}>{catalog?'核对档案':'查阅档案'}</Button>}</div>
          {catalog?<><p>{row.spec||'规格未提供'} · 货号 {row.code||'未提供'} · 条码 {row.barcode||'未提供'}</p>
            <small>{row.owner} · SKU {row.sku_id} · {row.warehouses} 仓</small>
            {row.conflict&&<p role="alert">同一规格分仓资料不一致，请核对吉客云后建档。</p>}</>:
           <p>{row.brand} · {row.sku} · {row.resources} 条资料记录（含历史） · {row.drafts} 版海报</p>}
        </article>)}
        <div className="between"><Button disabled={!query.offset} onClick={()=>load({...query,offset:Math.max(0,query.offset-(catalog?25:50))})}>上一页</Button>
          <span>第 {query.offset/(catalog?25:50)+1} 页</span>
          <Button disabled={data.next_offset===null} onClick={()=>load({...query,offset:data.next_offset})}>下一页</Button></div>
      </>}
    </>}
   </div>
  </Drawer>
}
