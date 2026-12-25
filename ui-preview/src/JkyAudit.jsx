import React, {useEffect, useRef, useState} from 'react'
import {createRoot} from 'react-dom/client'
import {IconArrowRight, IconChevronRight, IconLock, IconCheck, IconX, IconZoom} from '@tabler/icons-react'
import './jkyAudit.css'

const sources = {direct:'吉客云直查', snapshot:'ERP 历史快照', demo:'模拟订单'}
const titles = {quote:'新增客户报价', retail:'调整商品零售价'}
const fields = [['supply','含税供货价','对应采购明细'], ['cost','核算成本价','已核算出库明细'], ['sale','对下销售价','销售单商品行']]
const has = value => value != null && String(value).trim() !== ''
const complete = row => has(row.order_no) && has(row.web_order_no) && fields.every(([k]) => has(row[k]))
const pending = row => !complete(row) || row.notes?.length > 0

// Do not turn a missing price into zero, round source prices, or cast long IDs to numbers.
function yuan(value) {
  if (!has(value)) return <span className="missing">待核</span>
  const [whole, frac=''] = String(value).split('.')
  return '¥' + whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',') + '.' + frac.padEnd(2,'0')
}
const amount = cents => yuan((Number(cents) / 100).toFixed(2))

const unsubscribed = {
  'erp.storage.goodsdocout.v2':'尚未开通销售出库明细，暂时无法核对出库成本。',
  'erp.goodssource.getbycol':'尚未开通供应商价目，暂时无法查看当前报价。',
  'erp.purch.get':'尚未开通采购单查询，暂时无法核对实际供货价。',
  'erp.stockquantity.get':'尚未开通库存查询，暂时无法核对仓库库存。',
  'erp-goods.pricelist.get':'尚未开通商品价目，暂时无法查看商品参考价。'
}
function noteText(text) {
  if (text==='供应商价目接口未订阅。') return unsubscribed['erp.goodssource.getbycol']
  if (text==='销售出库接口未订阅。') return unsubscribed['erp.storage.goodsdocout.v2']
  const method = /^应用未订阅查询接口\s+([\w.-]+)/.exec(text)?.[1]
  if (!method) return text
  return Object.hasOwn(unsubscribed,method) ? unsubscribed[method] : '吉客云尚未开通部分查询，相关数据待核。'
}
function Notes({items}) {
  const messages = [...new Set((items || []).map(noteText))]
  return messages.length ? <ul className="notes">{messages.map(t=><li key={t}>{t}</li>)}</ul> : null
}
function Pairs({items}) {
  return <dl>{items.map(([label,value])=><div key={label}><dt>{label}</dt><dd>{has(value) ? value : '未提供'}</dd></div>)}</dl>
}

// These are directly returned values. A reference price never fills a missing audited price.
function PriceOverview({row}) {
  const groups = row.price_groups?.filter(group=>group.items?.length) || []
  const legacy = [{title:'参考数据',items:[
    {label:'原单货品成本',value:row.cost_raw,note:'单价或整行成本的口径待核'},
    {label:'当前库存成本',value:row.stock_cost},
    {label:'供应商含税报价',value:row.supply_ref}
  ]}]
  const matched = [
    row.stock_matches>0 && (row.stock_matches+' 行库存'),
    row.price_matches>0 && (row.price_matches+' 条生效价目')
  ].filter(Boolean)
  return <div className="price-overview">
    <h3>价格全览</h3>
    <p>按来源展示原始金额。待核价格和参考价不计入利润。</p>
    {matched.length>0 && <p className="proof">规格、货号、条码及单位已匹配 {matched.join('、')}</p>}
    {(groups.length ? groups : legacy).map(({title,items},i)=>{
      const returned = items.filter(item=>has(item.value)).length
      return <details className="price-source" key={i} open={returned>0 || !groups.length}>
        <summary>{title}<small>{returned ? '已返回 '+returned+' / '+items.length+' 项' : '均未返回'}</small></summary>
        <dl>{items.map(({label,value,note},j)=>
          <div key={j}>
            <dt>{label}{note && <small>{noteText(note)}</small>}</dt>
            <dd>{has(value) ? yuan(value) : <span className="missing">未返回</span>}</dd>
          </div>
        )}</dl>
      </details>
    })}
  </div>
}

function Evidence({row, onExit}) {
  const ref = useRef(null)
  useEffect(()=>{ ref.current.showModal() },[])
  return <dialog ref={ref} aria-labelledby="detail-title" onClose={onExit} onClick={e=>{
    if(e.target === ref.current && e.clientX < ref.current.getBoundingClientRect().left) ref.current.close()
  }}>
    <div className="split top"><h2 id="detail-title">核对依据</h2>
      <button aria-label="关闭" onClick={()=>ref.current.close()}><IconX size={20}/></button>
    </div>
    <div className="detail">
      <strong>{row.goods_name || row.sku || '商品待核'}</strong>
      <p>{[row.sku,row.spec,has(row.qty) && [row.qty,row.unit].filter(has).join(' ')].filter(Boolean).join(' · ')}</p>
      <Pairs items={[['吉客云订单号',row.order_no],['网店订单号',row.web_order_no]]}/>
      <details className="order-meta">
        <summary>订单与商品明细</summary>
        <Pairs items={[['网店单号来源',row.web_source],['网店子单号',row.sub_no],['出库单号',row.stockout_no],
          ...(has(row.warehouse_code) || has(row.warehouse_name) ? [['订单仓库',[row.warehouse_name,row.warehouse_code].filter(has).join(' · ')]] : []),
          ['下单时间',row.ordered_at],['订单状态',row.status],['货号',row.sku],['条码',row.barcode],['规格 ID',row.spec_id],['规格',row.spec],
          ['数量',has(row.qty) ? [row.qty, row.unit].filter(has).join(' ') : null]]}/>
      </details>
      {row.details && <details className="order-meta" open>
        <summary>吉客云商品资料 · {row.details.as_of}</summary>
        <Pairs items={[['订单状态',row.details.status_name],['货品类型',row.details.goods_type],
          ...(row.details.goods_type?.startsWith('组合装')?[['组合装名称',row.details.combo_name||'待核对'],['组合装货号',row.details.combo_sku]]:[]),
          ['品牌',row.details.source_brand],['货品分类',row.details.category],['交易品名',row.details.trade_goods_name],
          ['交易货号',row.details.trade_sku],['交易规格',row.details.trade_spec],['销售平台',row.details.source_platform||row.details.platform_code],
          ['订单仓库',row.details.warehouse_name],['库存仓库',row.details.inventory_warehouse_name]]}/>
      </details>}
      <h3>订单价格</h3>
      <dl className="order-prices">
        {fields.map(([k,label,origin])=><div key={k}>
          <dt>{label}<small>{origin}</small></dt>
          <dd>{yuan(row[k])}</dd>
        </div>)}
        <div><dt>商品销售金额</dt><dd>{yuan(row.total)}</dd></div>
      </dl>
      {row.amount_checked && <p className="proof"><IconCheck size={15}/> 销售单价 × 数量与销售金额一致</p>}
      <Notes items={row.notes}/>
      <PriceOverview row={row}/>
    </div>
  </dialog>
}
function Orders({data}) {
  const {rows,source,time,issues} = data
  const [query,setQuery] = useState('')
  const [only,setOnly] = useState(false)
  const [compare,setCompare] = useState(false)
  const morePrices = rows.some(row=>row.price_groups?.length)
  const columns = compare ? [['retail_price','零售价'],['brand_price','品牌价'],['sale','销售单价']] : fields
  const [selected,setSelected] = useState(null)
  const count = new Set(rows.map(r=>r.order_no).filter(has)).size
  const due = rows.filter(pending).length
  const shown = rows.filter(r=>(!only || pending(r)) && [r.order_no,r.web_order_no,r.goods_name,r.sku,r.barcode,r.sub_no,r.stockout_no,r.details?.combo_name,r.details?.combo_sku,r.details?.trade_goods_name]
    .some(v=>String(v ?? '').toLowerCase().includes(query.trim().toLowerCase())))
  return <>
    <div className="split heading">
      <h1>销售单核对</h1>
      <div className="meta"><span className={source==='direct'?'chip':'chip alt'}>{data.via==='official-console' ? '吉客云开放平台 · 人工复核' : source==='direct' && ['local-api','local-cli'].includes(data.via) ? '吉客云本机直连' : sources[source] || '来源待核'}</span> {time}</div>
    </div>
    {source==='snapshot' && <p className="warning">当前显示 ERP 已保存的订单。快照缺少的字段，需从吉客云原单核实。</p>}
    {source==='demo' && <p className="warning">以下均为模拟订单，仅供演练。</p>}
    {data.via==='official-console' && <p className="proof">本机快照 · 已按双单号核对。点商品行查看实付、品牌价、零售价和分仓库存。</p>}
    <Notes items={issues}/>
    <section aria-label="抽查结果">
      <div className="metrics">
        <div><span>抽查订单</span><strong>{count}<small>单 · {rows.length} 行</small></strong></div>
        <div><span>双号齐全</span><strong>{rows.filter(r=>has(r.order_no)&&has(r.web_order_no)).length}<small>/ {rows.length} 行</small></strong></div>
        <div><span>三价齐全</span><strong>{rows.filter(r=>fields.every(([k])=>has(r[k]))).length}<small>/ {rows.length} 行</small></strong></div>
        <div><span>需复核</span><strong className={due?'warn':''}>{due}<small>行</small></strong></div>
      </div>
      <div className="split tools">
        <label className="search"><IconZoom size={17}/><input type="search" aria-label="搜索订单号、商品、货号或条码" placeholder="搜索订单号、商品、货号或条码" value={query} onChange={e=>setQuery(e.target.value)}/></label>
        {morePrices && <div className="seg compare" role="group" aria-label="价格视图">
          <button aria-pressed={!compare} onClick={()=>setCompare(false)}>订单核价</button>
          <button aria-pressed={compare} onClick={()=>setCompare(true)}>对比价目</button>
        </div>}
        <label className="check"><input type="checkbox" checked={only} onChange={e=>setOnly(e.target.checked)}/>仅看需复核</label>
      </div>
      {shown.length ? <table aria-label="订单与三价">
        <thead><tr><th>吉客云订单号 <small>网店订单号</small></th><th>商品 / 货号</th>
          {columns.map(([k,label])=><th key={k}>{label}{k==='sale' && morePrices && <small>商品行实付</small>}</th>)}<th>核对依据</th></tr></thead>
        <tbody>{shown.map((r,i)=><tr key={i} onClick={()=>setSelected(r)}>
          <td><b>{r.order_no || '待核'}</b><small>{r.web_order_no || '网店单号待核'}</small></td>
          <td><div className="product" title={r.goods_name}>{r.goods_name || '商品待核'}</div>
            <small>{[r.sku,has(r.qty) && '× '+r.qty+(r.unit||'')].filter(Boolean).join('　')}</small></td>
          {columns.map(([k,label])=><td key={k} data-label={label}>{yuan(r[k])}
            {!compare && k==='cost' && has(r.finance_status) && Number(r.finance_status)<21 && <small>未核算</small>}
            {!compare && k==='supply' && !has(r.supply) && r.offer_count===0 && <small>无匹配报价</small>}
            {k==='sale' && has(r.paid) && <small>实付 {yuan(r.paid)}</small>}
          </td>)}
          <td><button className="inspect" aria-label={'查看依据 '+r.order_no+' '+(r.sku||'')} aria-haspopup="dialog">
            <span className={pending(r)?'warn':''}>{pending(r)?'需复核':'资料齐全'}</span><IconChevronRight size={16}/>
          </button></td>
        </tr>)}</tbody>
      </table> : <p className="empty">{!rows.length?'暂未取得订单明细':'没有符合条件的商品行'}</p>}
    </section>
    <p className="caption">对下销售价取自吉客云销售单的商品单价，折后结算金额另核。点击商品行查看价格全览与出库依据。</p>
    {selected && <Evidence row={selected} onExit={()=>setSelected(null)}/>}
  </>
}

function Rehearsal({data, kind, setKind}) {
  const sample = data.examples[kind]
  const quote = kind==='quote'
  const [price,setPrice] = useState('')
  const [start,setStart] = useState(data.tomorrow)
  const [end,setEnd] = useState(data.end)
  const [preview,setPreview] = useState(null)
  const [result,setResult] = useState(null)
  const [error,setError] = useState('')
  const [busy,setBusy] = useState(false)
  const lock = useRef(false)
  useEffect(()=>{
    if (!preview?.expires_at) return
    const timeout = setTimeout(()=>{
      if (lock.current) return
      setPreview(null)
      setError('预览已过期，请重新生成。')
    },Math.max(0,preview.expires_at*1000 - Date.now()))
    return ()=>clearTimeout(timeout)
  },[preview])
  const clear = ()=>{setPreview(null);setResult(null);setError('')}
  const edit = setter => e=>{setter(e.target.value);clear()}
  async function run(action) {
    if (lock.current) return
    lock.current = true
    setBusy(true)
    setError('')
    try {
      if (action==='preview') {
        clear()
        const match = /^(\d{1,12})(?:\.(\d{1,2}))?$/.exec(price.trim())
        if (!match) throw Error('请输入有效金额，最多保留两位小数。')
        const target = Number(match[1])*100 + Number((match[2]||'').padEnd(2,'0'))
        if (target<=0) throw Error('新价格须大于零。')
        if (!quote && target%100) throw Error('零售价仅支持整元。')
        if (quote && (!start || !end || start<data.tomorrow || end<start)) throw Error('请核对报价起止日期。')
        setPreview(await window.auditCall('preview',{kind,target_cents:target,start:quote?start:'',end:quote?end:''}))
      } else if (preview && !result) {
        const done = await window.auditCall('simulate',{token:preview.token})
        setResult(done)
        setPreview(null)
      }
    } catch(e) {
      setPreview(null)
      setError(e.message || '操作未完成，请重新预览。')
    } finally {
      lock.current=false
      setBusy(false)
    }
  }
  const change = result || preview
  return <>
    <div className="split heading"><h1>回写预演</h1><span className="chip alt">虚构商品与客户</span></div>
    <div className="notice"><IconLock size={16}/>仅在本机模拟，不向吉客云发送请求，不修改历史订单。</div>
    <div className="trial">
      <section>
        <div className="seg">{Object.entries(titles).map(([k,label])=>
          <button key={k} disabled={busy} aria-pressed={kind===k} onClick={()=>setKind(k)}>{label}</button>)}</div>
        <Pairs items={[['货号',sample.goodsNo],['条码',sample.skuBarcode],
          ...(quote?[['客户编号',sample.customerCode]]:[]),['计价单位',[sample.currencyCode,sample.unitName].join(' / ')],
          [quote?'参考报价':'原零售价',amount(sample.before_cents)]]}/>
        <form onSubmit={e=>{e.preventDefault();run('preview')}}>
          <fieldset disabled={busy}>
            <label>{quote?'新报价（元）':'新零售价（元）'}
              <input inputMode="decimal" value={price} placeholder={quote?'最多两位小数':'仅支持整元'} required onChange={edit(setPrice)}/>
            </label>
            {quote && <div className="dates">
              <label>生效日期<input type="date" value={start} min={data.tomorrow} required onChange={edit(setStart)}/></label>
              <label>截止日期<input type="date" value={end} min={start || data.tomorrow} required onChange={edit(setEnd)}/></label>
            </div>}
            {error && <p role="alert">{error}</p>}
            <button className={preview?'outline':'primary'} type="submit">{busy?'处理中…':'生成预览'}</button>
          </fieldset>
        </form>
      </section>
      <section aria-live="polite">
        <h2>{result?'模拟回读结果':'变更预览'}</h2>
        <p>{quote?'按客户、规格及有效期新增报价。':'仅调整对应规格的零售价。'}</p>
        {change ? <>
          <div className="change"><b>{amount(change.before_cents)}</b><IconArrowRight size={19}/>
            <strong>{amount(result ? change.after_cents : change.target_cents)}</strong></div>
          {result ? <div className="notice" role="status"><IconCheck size={18}/>{result.message || '本地模拟完成'}</div>
            : <>
              <p>{preview.message}{preview.expires_at && ' 预览有效期 90 秒。'}</p>
              <button className="primary" type="button" disabled={busy} onClick={()=>run('simulate')}>确认模拟回写</button>
              <details><summary>查看模拟请求</summary><code>{preview.method}</code>
                <pre>{JSON.stringify(preview.request,null,2)}</pre></details>
            </>}
        </> : <p className="empty">输入新价格并生成预览，即可对比价格变化。</p>}
      </section>
    </div>
  </>
}

function App() {
  const [data,setData] = useState(null)
  const [error,setError] = useState('')
  const [preview,setPreview] = useState(false)
  const [kind,setKind] = useState('quote')
  useEffect(()=>{
    if (typeof window.auditCall !== 'function') {
      setError('请从本地验收入口打开此页面。')
      return
    }
    window.auditCall('read',{}).then(setData).catch(e=>setError(e.message || '读取失败，请重新打开验收页。'))
  },[])
  return <>
    <header><div className="wrap">
      <strong><span className="brand-mark" aria-hidden="true"><i/><i/><i/></span>禾序 <small>ERP</small></strong>
      <nav aria-label="本地验收">
        <button aria-pressed={!preview} onClick={()=>setPreview(false)}>订单核对</button>
        <button aria-pressed={preview} onClick={()=>setPreview(true)}>回写预演</button>
      </nav>
      <span className="local"><IconLock size={15}/>本机验收</span>
    </div></header>
    <main className="wrap">
      {error ? <p role="alert">{error}</p> : !data ? <p role="status">正在读取本地数据…</p> :
        preview ? <Rehearsal key={kind} data={data} kind={kind} setKind={setKind}/> : <Orders data={data}/>}
    </main>
  </>
}

createRoot(document.getElementById('root')).render(<App/>)
