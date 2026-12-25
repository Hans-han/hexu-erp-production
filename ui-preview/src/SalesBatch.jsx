import React, {useState} from 'react'
import {Button, money} from './ui.jsx'
import {api, post} from './liveApi.js'
import {statuses} from '../../static/order-reader.js'
import {assignmentCsv,needsAssignment,proposals,assignmentConflict} from './salesAssignments.js'
import SalesPriceSheet from './SalesPriceSheet.jsx'
import {pricingPreview} from './SalesPricingRules.jsx'
import './salesBatch.css'
import {calibrationReasons as reasons} from './calibrationReasons.js'

const endpoint='/api/sales-desk'
const pending='__unassigned__'
const clientName=value=>value===pending?'客户待确认':value
const cents=raw=>{
  if(!/^\d{1,12}(\.\d{1,2})?$/.test(raw))return null
  const [yuan,fraction='']=raw.split('.')
  return Number(yuan)*100+Number(fraction.padEnd(2,'0'))
}

function resolve(row,form,data){
  const plans=data.plans
  const client=row.client||form.client.trim()
  const platform=row.platform||form.platform.trim()
  const brand=row.brand||form.brand.trim()
  const day=row.ordered_at.slice(0,10)
  const preview=pricingPreview(data,row,{client,brand,platform,sku:row.sku,business_type:form.business_type})
  const rule=plans.find(p=>p.client===client&&p.sku===row.sku&&(!p.starts||p.starts<=day&&day<=p.ends))||preview.contract
  const supply=rule?rule.supply:cents(form.supply)
  const auto=row.suggestion
  const same=!!auto&&auto.client===client&&auto.sku===row.sku
  const sale=rule?rule.sale:!form.sale&&same?auto.sale:cents(form.sale)
  const issue=!client||!brand||!platform?'待补归属':supply===null||sale===null?'缺价目':
    Math.max(supply,sale)*row.qty>1e13?'金额超限':
    preview.conflict?'内部成本规则冲突':preview.missing?'缺有效合同':
    preview.contract&&(preview.contract.supply!==supply||preview.contract.sale!==sale)?'价目与合同冲突':''
  const variance=sale!==null&&supply!==null&&(row.sale_cents!==sale*row.qty||!sale||!supply)
  return {row,day,rule,issue,preview,variance,body:{line_id:row.line_id,signature:row.signature,client,brand,platform,supply,sale}}
}

export default function SalesBatch({data,edit,filters,search,choose,retry,pricing,report,onPause,reloadBatch,exceptions=false,setExceptions,nextFromBatch}){
  const [q,setQ]=useState(filters.q||'')
  const [form,setForm]=useState({client:'',brand:'',platform:'',business_type:'',supply:'',sale:'',note:''})
  const [picked,pick]=useState([])
  const [confirm,check]=useState(false),[error,fail]=useState(''),[busy,wait]=useState(false)
  const [saved,receipt]=useState(false)
  const [mapping,confirmMapping]=useState(false)
  const [undo,cancelMapping]=useState({id:'',note:'',confirmed:false})
  const [paste,type]=useState(''),[matched,preview]=useState(new Map())
  const [problem,warn]=useState('')
  const [sheetOpen,pauseSheet]=useState(false)
  const editing=!!(picked.length||confirm||mapping||undo.id||paste||matched.size||Object.values(form).some(Boolean))
  const paused=!!(editing||busy||saved||sheetOpen)
  React.useLayoutEffect(()=>{
    onPause?.(paused)
    return ()=>onPause?.(false)
  },[paused,onPause])
  const {snapshot:s,plans,platforms,customer_directory:directory}=data
  if(!edit)return <p>当前账号为只读状态，请联系财务核价。</p>
  if(!['ready','stale'].includes(s.state))return <p role="alert">销售快照暂不可用。<Button onClick={retry}>重试</Button></p>
  const rows=s.rows.map(row=>resolve(row,{...form,...matched.get(row.line_id)},data))
  const displayRows=exceptions?rows.filter(item=>reasons(item).length):rows
  const missing=s.rows.filter(needsAssignment)
  const available=displayRows.filter(({row})=>!row.block)
  const selected=available.filter(({row})=>picked.includes(row.line_id))
  const matchedPrices=available.filter(r=>r.rule&&!r.issue&&!r.variance&&!r.row.suggestion?.conflicts.length)
  const manual=selected.some(r=>!r.rule)
  const manualAllowed=manual&&selected.every(r=>!r.rule)&&
    new Set(selected.map(({body:b,row:r})=>JSON.stringify([b.client,b.platform,r.sku,r.goods_name]))).size===1
  const total=selected.reduce((v,r)=>v+r.body.sale*r.row.qty,0)
  const incomplete=selected.filter(r=>r.issue)
  const variances=selected.filter(r=>r.variance)
  const conflict=assignmentConflict(selected)
  const readyForMap=selected.length>0&&!conflict&&selected.every(r=>r.issue!=='待补归属'&&!r.row.assignment)
  const issue=conflict||(!picked.length?'请选择要核价的商品行。':selected.some(r=>r.issue==='待补归属')?'请补全下游客户、品牌和平台。':
    manual&&!manualAllowed?'多种货号、客户或平台请先配好价目，或分开核价。':
    incomplete.length?'请检查供货、对下单价、合同和成本规则。':
    variances.length&&data.contracts&&!form.note.trim()?'原单金额缺失、金额差异或零价须在核价依据中说明。':manual&&!form.note.trim()?'请填写本批手动定价的依据。':'')
  const months=new Map()
  for(const {day} of selected)if(!months.has(day.slice(0,7)))months.set(day.slice(0,7),day)
  function reset(){check(false);confirmMapping(false);fail('')}
  function select(ids){reset();pick(ids)}
  function clearPaste(text=''){
    type(text);warn('');preview(new Map());select([])
  }
  function applyPaste(raw=paste){
    try{
      const proposed=proposals(s.rows,raw)
      warn('');preview(proposed);select([...proposed.keys()])
      setForm({...form,supply:'',sale:'',note:''})
    }catch(e){clearPaste(raw);warn(e.message)}
  }
  async function readFile(event){
    const file=event.target.files?.[0]
    event.target.value=''
    if(!file||busy)return
    clearPaste();wait(true)
    try{
      if(!/\.csv$/i.test(file.name)||file.size>128000)throw Error('请使用本页导出的 UTF-8 CSV 模板，最大 128 KB。')
      const raw=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer())
      type(raw);applyPaste(raw)
    }catch(e){warn(e instanceof TypeError?'文件读取失败，请另存为 UTF-8 CSV。':e.message)}
    finally{wait(false)}
  }
  function readBack(ids){
    // Assigning an order can remove it from the active customer filter.
    const scope=filters.client||filters.pricing?{recheck_ids:JSON.stringify(ids)}:filters
    return api(endpoint+'?'+new URLSearchParams({view:'batch',...scope}))
  }
  function continueBatch(){
    if((!filters.client&&!filters.pricing)||(!filters.ids&&!filters.offset))return retry()
    const {ids,...scope}=filters
    search({...scope,offset:0})
  }
  async function saveMapping(removing=false){
    if(busy||saved)return
    const note=(removing?undo.note:form.note).trim()
    if(!note||(removing?(!undo.confirmed||!undo.id):(!readyForMap||!mapping)))return
    const mapped=selected.map(({body:b})=>({line_id:b.line_id,signature:b.signature,client:b.client,platform:b.platform,brand:b.brand}))
    wait(true);fail('')
    try{
      const payload=removing?{action:'batch_unassign',line_id:undo.id}:{action:'batch_assign',rows:mapped}
      const result=await post(endpoint,{version:data.version,confirmed:true,note,...payload})
      window.dispatchEvent(new Event('invoice-changed'))
      const current=await readBack(removing?[undo.id]:mapped.map(r=>r.line_id))
      const readback=id=>current.snapshot.rows.find(r=>r.line_id===id)
      const changed=removing?(!readback(undo.id)||!!readback(undo.id).assignment):
       mapped.some(item=>{
        const row=readback(item.line_id)
        return !row?.assignment||row.assignment.changed||row.registered||
         ['client','platform','brand'].some(k=>row.assignment[k]!==item[k])||
         row.source_signature!==row.assignment.source_hash||row.assignment.evidence!==note
       })
      if(!result.ok||current.version!==result.version||changed)throw Error('归属未能逐行回查，请重新读取后再核对。')
      receipt(removing?'removed':'mapped')
    }catch(e){fail(e.message);confirmMapping(false);cancelMapping({...undo,confirmed:false})}
    finally{wait(false)}
  }
  function download(){
    const url=URL.createObjectURL(new Blob([assignmentCsv(s.rows)],{type:'text/csv;charset=utf-8'}))
    const link=document.createElement('a')
    link.href=url;link.download='待补归属-第'+(1+Math.floor(s.offset/s.limit))+'页.csv'
    link.click();setTimeout(()=>URL.revokeObjectURL(url),5000)
  }
  function field(k,title,list,placeholder){
    return <label>{title}<input value={form[k]} list={list} maxLength={k==='q'?250:k==='note'?200:120}
      inputMode={['supply','sale'].includes(k)?'decimal':undefined} placeholder={placeholder}
      onChange={e=>{reset();setForm({...form,[k]:e.target.value})}}/></label>
  }
  async function submit(){
    if(busy||issue||!confirm||saved)return
    wait(true);fail('')
    try{
      const result=await post(endpoint,{action:'batch_price',version:data.version,rows:selected.map(r=>r.body),
        note:form.note.trim(),confirmed:true,...(data.contracts?{business_type:form.business_type,confirm_variance:!!variances.length}:{})})
      window.dispatchEvent(new Event('invoice-changed'))
      const current=await readBack(selected.map(r=>r.body.line_id))
      if(!result.ok||current.version!==result.version||selected.some(({body:b,row:before})=>{
        const r=current.snapshot.rows.find(v=>v.line_id===b.line_id)
        return !r?.registered||!before.source_signature||r.source_signature!==before.source_signature||
          ['client','brand','platform','supply','sale'].some(k=>r.registered[k]!==b[k])
      }))throw Error('订单或快照有变化，无法逐行复查，请重新读取核实，避免重复提交。')
      receipt(true)
    }catch(e){fail(e.message);check(false)}
    finally{wait(false)}
  }
  if(saved==='mapped'||saved==='removed')return <section className="sd-section">
    <h3 role="status">{saved==='mapped'?'已回查 '+picked.length+' 行归属':'已撤销并回查原归属'}</h3>
    <p>本次只维护订单归属，没有改原价、登记销售、创建应收或写入吉客云。</p>
    <div className="row"><Button kind="primary" onClick={continueBatch}>返回批量核价</Button><Button onClick={pricing}>维护客户价目</Button></div>
  </section>
  if(saved)return <section className="sd-section">
    <h3 role="status">已回查 {picked.length} 行核价 · 对下销售额 {money(total)}</h3>
    <p>已纳入销售对账，尚未确认应收。核实未收凭据后可在对账单逐行登记。</p>
    <div className="row">
      {[...months].map(([month,day])=><Button kind="primary" key={month} onClick={()=>report(day)}>查看 {month} 对账单</Button>)}
      <Button onClick={continueBatch}>继续核价</Button>
    </div>
  </section>
  const client=filters.client||''
  const customers=new Set(s.clients||[])
  const suggestions=new Set([...plans,...(data.contracts||[])].map(p=>p.client))
  if(directory?.state==='ready')directory.names.forEach(name=>suggestions.add(name))
  if(client)customers.add(client)
  if(s.unassigned)customers.add(pending)
  return <fieldset className="stack sb-panel" disabled={busy}>
    {filters.ids?<div className="sd-hint between"><strong>仅核对当前范围内的 {s.rows.length} 行{client?' · '+clientName(client):''}{filters.until?' · 截至 '+filters.until:''}{filters.q?' · '+filters.q:''}</strong>
      <Button kind="link" onClick={()=>{select([]);search({q:'',offset:0})}}>清除范围，查看全部</Button></div>:
    <form className="row sb-filter" onSubmit={e=>{e.preventDefault();select([]);search({...filters,q:q.trim(),offset:0})}}>
      <select aria-label="按客户核价" value={client} onChange={e=>{select([]);search({...filters,client:e.target.value,q:q.trim(),offset:0})}}>
        <option value="">全部客户</option>
        {[...customers].map(c=><option key={c} value={c}>{clientName(c)}</option>)}
      </select>
      <input type="search" maxLength={250} title="精确查单可粘贴订单编号和网店订单号，中间用空格或制表符分隔" value={q} placeholder="订单编号、网店单号、商品或条码" aria-label="搜索待核价商品" onChange={e=>setQ(e.target.value)}/>
      <Button type="submit">查询</Button>
      <Button kind="link" onClick={pricing}>维护客户价目</Button>
    </form>}
    <div className="sub">{filters.pricing&&<>仅待核价 · </>}{filters.until&&<>下单截至 {filters.until} · </>}共 {s.total} 行，本页可核价 {available.length} 行。
      <p>已核归属优先。吉客云预填的客户请核对后再确认。可点订单编号逐行调整。</p>
    </div>
    {s.state==='stale'&&<p role="alert" className="sd-error">销售快照已超 24 小时，请同步后再批量核价。</p>}
    {setExceptions&&<div className="row sb-filter" aria-label="异常筛选">
      <Button aria-pressed={exceptions} onClick={()=>{select([]);setExceptions(true)}}>只看本页异常（{rows.filter(r=>reasons(r).length).length}）</Button>
      <Button aria-pressed={!exceptions} onClick={()=>{select([]);setExceptions(false)}}>本页全部（{rows.length}）</Button>
      <small className="sub">翻页继续检查；缺成本与缺供货方不等于价格为零。</small>
    </div>}
    <SalesPriceSheet {...{filters,wait}} pageRows={s.rows} onPause={pauseSheet} onSaved={editing?null:filters.pricing?continueBatch:reloadBatch}/>
    {missing.length>0&&<details className="sd-section sb-assign">
      <summary>本页待补归属 {missing.length} 行 · 导出或从表格粘贴</summary>
      <p className="sub">缺客户 {missing.filter(r=>!r.client).length} 行，缺品牌 {missing.filter(r=>!r.brand).length} 行，缺平台 {missing.filter(r=>!r.platform).length} 行。每行可能缺多项。</p>
      <div className="row">
        <Button onClick={download}>导出本页待补清单</Button>
        <label>导入本页 CSV 预览<input type="file" accept=".csv" onChange={readFile}/></label>
      </div>
      <p className="sub">下载后填写下游客户、品牌和销售平台，保留订单号、货号、商品行 ID 及原单签名，另存为 UTF-8 CSV 导入。也可粘贴前五列，同单重复货号请使用完整模板。文件仅在本机解析。</p>
      <textarea aria-label="粘贴归属表" rows={4} maxLength={40000} value={paste} onChange={e=>clearPaste(e.target.value)}/>
      <div className="row"><Button kind="soft" disabled={!paste.trim()} onClick={()=>applyPaste()}>匹配并预览</Button>
        <Button kind="link" onClick={()=>clearPaste()}>清空粘贴</Button></div>
      {problem&&<p role="alert" className="sd-error">{problem}</p>}
    </details>}
    {!!matched.size&&<p role="status">已按表格预填 {matched.size} 行，仅供核对。核价前可单独保存归属，未确认的预填会在翻页时清空。</p>}
    {available.length>0&&<section className="sd-section">
      <h3>补齐本批缺项</h3>
      <p className="sub">只给缺少归属的行填值，已有匹配会保留。若不一致请单独核对。</p>
      <div className="sd-grid">
        {field('client','下游客户','sb-clients')}{field('brand','品牌')}{field('platform','销售平台','sb-platforms')}
        {field('business_type','本批业务类型',undefined,'用于逐行匹配成本规则')}
        {field('note','核价依据',undefined,'保存归属、手填单价或差异时必填')}
        <datalist id="sb-clients">{[...suggestions].map(c=><option key={c} value={c}/>)}</datalist>
        {directory&&<p className="sub sd-wide">{directory.state==='ready'
          ?`吉客云客户名录 · ${directory.names.length} 家${directory.complete?'':'（部分）'}，输入客户名即可选择。`
          :`吉客云客户名录${directory.state==='stale'?'已过期':'暂不可用'}，可手动填写客户。`}</p>}
        <datalist id="sb-platforms">{platforms.map(p=><option key={p} value={p}/>)}</datalist>
        {manualAllowed&&<>
          <p className="sub sd-wide">所选行无客户价目，以下单价只用于本批同一种商品。</p>
          {field('supply','供货单价（元）',undefined,'上游供货价 · 元 / 件')}{field('sale','对下销售单价（元）',undefined,'给客户的售价 · 元 / 件')}
        </>}
      </div>
      <div className="row">
        <Button onClick={()=>select(picked.length===available.length?[]:available.map(r=>r.row.line_id))}>
          {picked.length===available.length?'取消全选':'全选本页可核价行'}</Button>
        <Button disabled={!matchedPrices.length}
          onClick={()=>select(matchedPrices.map(r=>r.row.line_id))}>仅选已匹配价目行</Button>
        <strong>已选 {picked.length} 行{!incomplete.length&&picked.length>0?' · 对下 '+money(total):''}</strong>
      </div>
      {!!variances.length&&<p className="sd-warn">有 {variances.length} 行销售额差异、缺原单金额或零价，请逐行核对。</p>}
      {selected.length>0&&<details className="sb-assign">
        <summary>逐单核对 · {new Set(selected.map(v=>v.row.order_no)).size} 单 · {selected.length} 行</summary>
        {selected.map(({row:r,body:b,preview})=><div className="sd-hint" key={r.line_id}>
          <strong>{r.order_no} · {r.sku} · {r.goods_name} × {r.qty}</strong>
          <p>{b.client||'缺客户'} · {b.brand||'缺品牌'} · {b.platform||'缺平台'}</p>
          <p>原单销售额 {money(r.sale_cents)} · 供货单价 {money(b.supply)} · 对下单价 {money(b.sale)}</p>
          <p>对下减原单 {b.sale==null||r.sale_cents==null?'待核':money(b.sale*r.qty-r.sale_cents)} · {preview.contract?'供货合同 '+preview.contract.supply_ref+' / 对下合同 '+preview.contract.sale_ref:'未核合同'}</p>
          <p>{preview.costs?'整行运费 '+money(preview.costs.freight)+' · 包装 '+money(preview.costs.packing)+' · 其他 '+money(preview.costs.other):preview.conflict?'内部成本规则冲突':'未匹配成本规则'}</p>
          <Button kind="link" onClick={()=>select(picked.filter(id=>id!==r.line_id))}>移出本行</Button>
        </div>)}
      </details>}
      {readyForMap&&selected.some(r=>needsAssignment(r.row))&&<div className="sd-hint">
        <p>价目未齐时，可先填上方核价依据并保存归属，之后再核价。</p>
        <label className="sd-ar-check"><input type="checkbox" disabled={!form.note.trim()} checked={mapping}
          onChange={e=>{check(false);confirmMapping(e.target.checked)}}/>已核对所选订单的客户、品牌、平台和依据，仅保存归属</label>
        <Button disabled={!mapping||!form.note.trim()} onClick={()=>saveMapping()}>确认归属 {picked.length} 行</Button>
      </div>}
      {issue?<p className="sub">{issue}</p>:<>
        <label className="sd-ar-check"><input type="checkbox" checked={confirm} onChange={e=>{confirmMapping(false);check(e.target.checked)}}/>
          已逐行核对归属、供货和对下单价。{variances.length>0&&'已确认金额异常并填写差异说明。'}本次只登记核价，不入应收、不改吉客云。</label>
        <div><Button disabled={!confirm} kind="primary" onClick={submit}>{busy?'正在保存并回查…':'确认核价 '+picked.length+' 行'}</Button></div>
      </>}
    </section>}
    {error&&<p className="sd-error" role="alert">{error} <Button kind="link" onClick={retry}>重试</Button></p>}
    <div className="sb-rows" aria-label="批量核价商品行">
      {displayRows.map(item=>{
        const {row:r,rule,issue,body:b,day,preview}=item
        const current=r.registered||b
        const chosen=picked.includes(r.line_id)
        return <article key={r.line_id} className={chosen?'sb-chosen':''}>
          <input type="checkbox" aria-label={'选择 '+r.order_no+' '+r.sku} disabled={!!r.block} checked={chosen}
            onChange={()=>select(chosen?picked.filter(k=>k!==r.line_id):[...picked,r.line_id])}/>
          <div>
            <Button kind="link" onClick={()=>{if(nextFromBatch)nextFromBatch(displayRows.map(x=>x.row),r);else choose(r)}}>{r.order_no}</Button>
            {r.web_order_no&&<p>网店单号 {r.web_order_no}</p>}
            <p>{r.goods_name}{r.spec?' · '+r.spec:''} × {r.qty}</p>
            <small>{day} · {r.sku} · {statuses.get(r.status)||r.status}</small>
          </div>
          <div>
            <p>{current.client||'缺客户'} · {current.brand||'缺品牌'}</p>
            <small>{current.platform||'缺平台'}{r.assignment?' · 已确认归属':r.source_prefill&&!r.registered?' · 吉客云预填':!r.registered&&r.client?' · 同单匹配':''}{!r.registered&&r.brand?' · 品牌匹配':''}{matched.has(r.line_id)?' · 表格预填':''}</small>
          </div>
          <div>
            {r.assignment&&!r.registered&&r.block!=='已关账'&&<div className="sb-undo">
              <Button kind="link" onClick={()=>cancelMapping({id:undo.id===r.line_id?'':r.line_id,note:'',confirmed:false})}>核对归属</Button>
              {undo.id===r.line_id&&<>
                <p>{r.assignment.actor} · {r.assignment.day} · {r.assignment.evidence}</p>
                <label>撤销依据<input value={undo.note} maxLength={200} onChange={e=>cancelMapping({...undo,note:e.target.value,confirmed:false})}/></label>
                <label className="sd-ar-check"><input type="checkbox" checked={undo.confirmed} onChange={e=>cancelMapping({...undo,confirmed:e.target.checked})}/>已核对原归属</label>
                <Button disabled={!undo.confirmed||!undo.note.trim()} onClick={()=>saveMapping(true)}>撤销本行归属</Button>
              </>}
            </div>}
            {!!setExceptions&&!!reasons(item).length&&<p className="sub">待核原因：{reasons(item).join(' · ')}</p>}
            <strong className={r.block||issue?'sb-muted':''}>{r.block||issue||(rule?(rule===preview.contract?'合同价':rule.starts?'活动价':'基础价'):'本批手填')}</strong>
            {!r.block&&!r.registered&&r.suggestion&&<small>{r.suggestion.conflicts.length?r.suggestion.conflicts.join('、'):!rule&&!form.sale&&b.sale!=null?'销售价 · '+r.suggestion.sources.sale:''}</small>}
            {(!r.block||r.registered)&&<p>供货 {money(current.supply)}<br/>对下 {money(current.sale)}</p>}
          </div>
        </article>
      })}
      {!displayRows.length&&<p>{rows.length?'本页没有异常，可继续翻页或查看本页全部。':'当前查询范围没有商品行。'}</p>}
    </div>
    {(s.total>s.limit||s.offset>0)&&<div className="row">
      <Button disabled={!s.offset} onClick={()=>search({...filters,offset:Math.max(0,s.offset-s.limit)})}>上一页</Button>
      {rows.length?(Math.floor(s.offset/s.limit)+1)+' / '+Math.ceil(s.total/s.limit):'本页已无明细'}
      <Button disabled={s.next_offset==null} onClick={()=>search({...filters,offset:s.next_offset})}>下一页</Button>
      <small>翻页后需重新选择</small>
    </div>}
  </fieldset>
}
