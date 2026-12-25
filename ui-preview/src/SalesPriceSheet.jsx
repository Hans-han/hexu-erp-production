import React,{useState} from 'react'
import {Button,money} from './ui.jsx'
import {post} from './liveApi.js'
import {csvCell} from './invoiceRows.js'

const endpoint='/api/sales-desk'
const fields=['order_no','sku','client','brand','platform','qty','supply','sale','line_id']
const amount=n=>Number.isSafeInteger(n)?(n/100).toFixed(2):''
const digest=rows=>JSON.stringify(rows.map(r=>fields.map(k=>r.values[k])))
const rate=line=>line?'供货 '+money(line.supply)+' · 对下 '+money(line.sale):'无'
function download(blob,name){
  const a=document.createElement('a')
  a.href=URL.createObjectURL(blob)
  a.download=name
  a.click()
  setTimeout(()=>URL.revokeObjectURL(a.href),5000)
}

export function priceCheckCsv(items){
  const rows=[['表格行','订单编号','网店订单号','SKU','下游客户','品牌','销售平台','件数','原单件数','表列供货单价','表列对下单价','原单销售额','对下减原单金额','ERP供货单价','ERP对下单价','适用供货价','适用对下价','核对结果','商品行 ID']]
  for(const r of items){
    const v=r.values
    rows.push([r.pos,v.order_no,r.web_order_no||'',v.sku,v.client,v.brand,v.platform,v.qty,r.qty,
      ...[v.supply,v.sale,r.amount,r.delta,r.saved?.supply,r.saved?.sale,r.rule?.supply,r.rule?.sale].map(amount),
      r.issues.join('、')||(r.registered?'已核价一致':'待确认')+(r.variance?' · 需复查金额':''),v.line_id])
  }
  return '\ufeff'+rows.map(row=>row.map(csvCell).join(',')).join('\r\n')
}

export function PriceChecks({items}){
  return <div className="sb-price-rows">{items.map(r=>{
    const v=r.values
    return <article key={r.pos}>
      <strong className={r.issues.length?'sd-error':''}>表格第 {r.pos} 行 · {v.order_no}{r.web_order_no&&' · 网店 '+r.web_order_no} · {v.sku} {r.name} · {v.qty??'缺'} 件
        {r.qty!=null&&r.qty!==v.qty?'（原单 '+r.qty+' 件）':''}</strong>
      <p>{v.client||'缺客户'} · {v.brand||'缺品牌'} · {v.platform||'缺平台'} ｜ {rate(v)}</p>
      <small>吉客云商品销售额 {money(r.amount)} · 对下减原单 {money(r.delta)} · {r.rule?(r.rule.starts?'活动价':'基础价')+' '+rate(r.rule):'无适用客户价目'}</small>
      <p>{r.contract?'下单日合同 · '+rate(r.contract)+' · '+r.contract.supply_ref+' / '+r.contract.sale_ref:'未核合同'}</p>
      {r.saved&&<p>已核 {r.saved.client} · {r.saved.brand} · {r.saved.platform} · {r.saved.sku} ｜ {rate(r.saved)}</p>}
      <p className={r.issues.length?'sd-error':r.variance?'sd-warn':'sub'}>{r.issues.join('、')||(r.registered?'与已核价记录一致，跳过写入':'可新增核价')}{r.variance?' · 金额差异、原单销售额缺失或零价须复核':''}</p>
    </article>
  })}</div>
}

export default function SalesPriceSheet({filters,wait,onPause,onSaved,pageRows}){
  const [message,say]=useState(''),[sheet,setSheet]=useState(null),[notice,alert]=useState('')
  const [business,changeBusiness]=useState('')
  const [note,record]=useState(''),[confirmed,agree]=useState(false),[variance,accept]=useState(false)
  React.useLayoutEffect(()=>{
    onPause?.(!!sheet)
    return ()=>onPause?.(false)
  },[sheet,onPause])
  const items=sheet?.items||[]
  const fresh=items.filter(r=>!r.registered)
  const issues=items.filter(r=>r.issues.length)
  const needCheck=fresh.some(r=>r.variance)
  const canSave=!!fresh.length&&!issues.length&&confirmed&&!!note.trim()&&(!needCheck||variance)
  async function run(fn){
    wait(true);say('');alert('')
    try{await fn()}catch(e){alert(e.message);agree(false);accept(false)}
    finally{wait(false)}
  }
  function template(){
    run(async()=>{
      const result=await post(endpoint,{action:'price_sheet_template',...filters})
      download(new Blob([Uint8Array.from(atob(result.content),s=>s.charCodeAt(0))],{type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}),result.filename||'客户核价表.xlsx')
    })
  }
  function upload(file){
    run(async()=>{
      setSheet(null);record('');agree(false);accept(false)
      if(!/\.(xlsx|csv)$/i.test(file.name)||!file.size||file.size>3*1024*1024)throw Error('请上传 3 MB 以内的 XLSX 或 CSV')
      const bytes=new Uint8Array(await file.arrayBuffer())
      let content=''
      for(let i=0;i<bytes.length;i+=16384)content+=String.fromCharCode(...bytes.subarray(i,i+16384))
      const input={action:'price_sheet_preview',format:file.name.split('.').pop().toLowerCase(),content:btoa(content)}
      const out=await post(endpoint,input)
      if(!out.items?.length)throw Error('价表没有明细，请检查模板')
      if(filters.ids||filters.client||filters.q||filters.until){
        const allowed=new Set(pageRows.map(r=>r.line_id))
        const selected=filters.ids?new Set(JSON.parse(filters.ids)):null
        if(out.items.some(row=>!allowed.has(row.values?.line_id)||(selected&&!selected.has(row.values?.line_id))))throw Error('价表含当前订单范围以外的商品行，请使用本页模板。')
      }
      setSheet({...out,input})
    })
  }
  function submit(){
    if(!canSave)return
    run(async()=>{
      const result=await post(endpoint,{action:'batch_sheet',version:sheet.version,rows:fresh.map(r=>r.values),
        confirmed,confirm_variance:variance,note:note.trim(),...(business.trim()?{business_type:business.trim()}:{})})
      window.dispatchEvent(new Event('invoice-changed'))
      setSheet(null)
      const after=await post(endpoint,sheet.input)
      if(!result.ok||result.version!==after.version||digest(items)!==digest(after.items)||after.items.some(r=>r.issues.length||!r.registered))
        throw Error('提交后无法核对全部明细，请刷新原单再检查，避免重复登记')
      if(onSaved){
        try{await onSaved()}catch{alert('核价已保存，清单暂未更新，请稍后核对，勿重复提交。')}
      }
      say('已新增并回查 '+fresh.length+' 行核价，已核记录保持不变。')
    })
  }
  return <details className="sd-section sb-assign">
    <summary>客户价表核对 · Excel / CSV 批量核价</summary>
    <p className="sub">下载本页模板，按客户确认的合同填写归属、供货和对下单价。{filters.ids||filters.client||filters.q||filters.until?'已限定查询范围，仅匹配本页商品。':'可在当前同步窗口跨页匹配。'}每批 1 至 50 行。订单编号、网店订单号和 SKU 请保留文本格式。同单同货号有多行时，须保留商品行 ID 和原单签名。</p>
    <div className="row"><Button onClick={template}>下载本页核价模板</Button>
      <label>上传客户价表<input type="file" accept=".xlsx,.csv" onChange={e=>{const file=e.target.files?.[0];e.target.value='';if(file)upload(file)}}/></label>
    </div>
    {notice&&<p role="alert" className="sd-error">{notice}</p>}
    {message&&<p role="status">{message}</p>}
    {sheet&&<>
      <p role="status">共 {items.length} 行 · 已核 {items.length-fresh.length} 行 · 未核 {fresh.length} 行 · 异常 {issues.length} 行</p>
      <Button onClick={()=>download(new Blob([priceCheckCsv(items)],{type:'text/csv;charset=utf-8'}),'客户价表核对结果.csv')}>导出核对结果</Button>
      <PriceChecks items={items}/>
      {issues.length>0?<p className="sd-error">本批未写入，请按提示核对后重新上传。已核价行需单独复核，不能批量覆盖。</p>:fresh.length>0&&<>
        <p>新增对下销售额 {money(fresh.reduce((total,{values:v})=>total+v.sale*v.qty,0))}。仅登记订单核价，不改客户价目、吉客云原单或应收。</p>
        <label>价表业务类型<input maxLength={120} value={business} onChange={e=>{changeBusiness(e.target.value);agree(false)}} placeholder="可选，按每行客户、品牌和平台匹配成本"/></label>
        <label>定价依据<input maxLength={200} value={note} onChange={e=>{record(e.target.value);agree(false)}} placeholder="合同编号或客户确认记录"/></label>
        {needCheck&&<label className="sd-ar-check"><input type="checkbox" checked={variance} onChange={e=>{accept(e.target.checked);agree(false)}}/>已逐行复核零价、原单金额缺失或差额，并在依据中说明</label>}
        <label className="sd-ar-check"><input type="checkbox" checked={confirmed} onChange={e=>agree(e.target.checked)}/>已核对客户、品牌、SKU、平台、数量和价格</label>
        <Button kind="primary" disabled={!canSave} onClick={submit}>确认新增核价 {fresh.length} 行</Button>
      </>}
    </>}
  </details>
}
