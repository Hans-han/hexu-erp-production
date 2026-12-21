import React, {useRef, useState} from 'react'
import {Button, money, Tag} from './ui.jsx'
import {post, useRead} from './liveApi.js'
import './platformFees.css'

const endpoint = '/api/sales-desk'
const columns = ['订单号','SKU','销售平台','扣费日','账单行流水号','实扣金额','凭证']

function cents(value, index) {
  const parts = /^([0-9]{1,12})(?:\.([0-9]{1,2}))?$/.exec(value.trim())
  if (!parts) throw new Error('第 '+index+' 行实扣金额请填非负元数，最多两位小数')
  return Number(parts[1])*100 + Number((parts[2] || '').padEnd(2, '0'))
}

export function statementEntries(text, limit) {
  const lines = text.replace(/^\uFEFF/, '').split(/\r\n?|\n/).filter(x => x.trim())
  if (lines[0]?.trim() === columns.join('\t')) lines.shift()
  if (!lines.length || lines.length > limit) throw new Error('每批请粘贴 1 至 '+limit+' 行明细')
  return lines.map((line, i) => {
    const fields = line.split('\t').map(value => value.trim())
    if (fields.length !== 7 || fields.includes('')) throw new Error('第 '+(i+1)+' 行需要 7 列完整数据，请从表格复制')
    const [order_no, sku, platform, fee_day, ref, amount, evidence] = fields
    return {order_no, sku, platform, fee_day, ref, actual:cents(amount, i+1), evidence}
  })
}

function rate(bps) {
  return bps == null ? '缺费率' : (bps/100).toFixed(2)+'%'
}

function difference(n) {
  if (n == null) return '—'
  if (!n) return <Tag tone="green">相符</Tag>
  return <strong className={n > 0 ? 'pf-over' : 'pf-under'}>{n>0 ? '+' : ''}{money(n)}</strong>
}

function Summary({summary:s}) {
  return <div className="pf-summary">
    <div><span>可比商品行 / 全部</span><b>{s.matched} / {s.count}</b></div>
    <div><span>可比预计</span><b>{money(s.expected)}</b></div>
    <div><span>可比实扣</span><b>{money(s.actual)}</b></div>
    <div><span>差额 · {s.different} 行有差异</span><b>{s.difference>0?'+':''}{money(s.difference)}</b></div>
  </div>
}

function FeeTable({rows, edit, preview=false}) {
  return <div className="table-wrap">
    <table className="pf-table">
      <thead><tr><th>订单 / 平台</th><th>商品行</th><th>销售额 / 费率</th><th>预计</th><th>实扣</th><th>差额</th><th>账单凭证</th>{edit&&<th>核对</th>}</tr></thead>
      <tbody>{rows.map(r=><tr key={r.line_id}>
        <td>{r.order_no}<small>{r.day} · {r.platform}</small><small>{r.client} · {r.brand}</small></td>
        <td>{r.goods} × {r.qty}<small>{r.sku}</small><small title={r.line_id}>行尾 {r.line_id.slice(-8)}</small></td>
        <td>{money(r.gross)}<small>{rate(r.bps)}</small></td>
        <td>{money(r.expected)}</td><td>{money(r.fee?.actual)}</td>
        <td>{r.drift ? <Tag tone="amber">需复核</Tag> : r.fee ? difference(r.difference) : '待登记'}</td>
        <td>{r.fee ? <details open={preview}>
          <summary>{r.fee.ref}</summary>
          <small>{r.fee.fee_day} · {r.fee.evidence}</small>
          {r.drift&&<small>原平台 {r.fee.basis.platform} · {rate(r.fee.basis.bps)} · 原预计 {money(r.fee.basis.expected)}</small>}
          {r.fee.reason&&<small>更正原因　{r.fee.reason}</small>}
          {!preview&&<small>{r.fee.actor} · 第 {r.fee.revision} 次登记</small>}
        </details> : '—'}{r.hold&&<small className="pf-over">{r.hold}</small>}</td>
        {edit&&<td>{!r.hold&&<Button kind="soft" onClick={()=>edit(r)}>{r.fee?'更正':'登记'}</Button>}</td>}
      </tr>)}</tbody>
    </table>
  </div>
}

export default function PlatformFees({canWrite}) {
  const [filters,setFilters] = useState({})
  const [offset,setOffset] = useState(0)
  const [editing,setEditing] = useState(null)
  const [draft,setDraft] = useState({})
  const [check,setCheck] = useState(null)
  const [busy,setBusy] = useState(false)
  const [message,setMessage] = useState('')
  const [error,setError] = useState('')
  const editor = useRef(null)
  const params = new URLSearchParams({view:'platform_fees', ...filters, offset})
  const {data, loading, retry, error:readError} = useRead(endpoint+'?'+params)
  function reset() {
    setEditing(null)
    setCheck(null)
    setDraft({})
    setMessage('')
    setError('')
  }
  function change(key,value) {
    setDraft({...draft, [key]:value})
    setCheck(null)
    setError('')
  }
  function edit(row) {
    reset()
    setEditing(row)
    setDraft(row.fee ? {amount:(row.fee.actual/100).toFixed(2), ref:row.fee.ref,
      fee_day:row.fee.fee_day, evidence:row.fee.evidence} : {fee_day:data.today})
    requestAnimationFrame(()=>editor.current?.scrollIntoView({block:'nearest'}))
  }
  function search(e) {
    e.preventDefault()
    const values = Object.fromEntries(new FormData(e.currentTarget))
    if (!values.start || !values.end || values.start > values.end) {
      setError('请检查下单日期范围')
      return
    }
    reset()
    setFilters(values)
    setOffset(0)
    retry()
  }
  function page(to) {
    reset()
    setOffset(to)
  }
  async function reconcile(save) {
    if (busy || !data) return
    setBusy(true)
    setError('')
    setMessage('')
    try {
      const entries = editing.batch ? statementEntries(draft.text||'', data.batch_limit) : [{
        line_id:editing.line_id, order_no:editing.order_no, sku:editing.sku, platform:editing.platform,
        fee_day:draft.fee_day, ref:draft.ref, actual:cents(draft.amount||'',1), evidence:draft.evidence,
        ...(editing.fee ? {prior_id:editing.fee.id, reason:draft.reason} : {})
      }]
      const result = await post(endpoint, {action:'platform_fees', mode:save?'save':'preview',
        start:data.start, end:data.end, version:data.version, entries,
        ...(save ? {confirmed:true, fingerprint:check.fingerprint} : {})})
      if (save) {
        reset()
        setMessage('已保存 '+result.saved+' 行实扣，差额 '+money(result.summary.difference)+'。应收金额保持不变。')
        setOffset(0)
        retry()
      } else setCheck(result)
    } catch (err) {
      setError(err.message)
      setCheck(null)
    } finally { setBusy(false) }
  }
  const locked = busy || Boolean(editing)
  return <section className="sd-section platform-fees">
    <div className="row between"><strong>平台手续费核对</strong>
      <Button disabled={busy||loading} onClick={()=>{reset();retry()}}>刷新</Button>
    </div>
    <small>差额 = 实扣 − 预计。按销售额和订单保存的费率计算预计手续费，仅用于对账，不修改应收和利润。</small>
    <form className="pf-filters" key={JSON.stringify(filters)+(data?.today||'')} onSubmit={search}>
      <label>下单起日<input name="start" type="date" required defaultValue={filters.start||data?.start} disabled={locked}/></label>
      <label>下单止日<input name="end" type="date" required defaultValue={filters.end||data?.end} disabled={locked}/></label>
      <label>订单 / 商品 / 平台 / 流水号<input name="q" maxLength={120} defaultValue={filters.q} disabled={locked}/></label>
      <label>状态<select name="status" defaultValue={filters.status||''} disabled={locked}>
        <option value="">全部</option><option value="pending">待登记</option>
        <option value="diff">有差额</option><option value="match">相符</option><option value="drift">需复核</option>
      </select></label>
      <Button type="submit" disabled={locked||loading}>查询</Button>
    </form>
    {message&&<div className="sd-hint" role="status">{message}</div>}
    {readError&&<div role="alert" className="sd-error">{readError}，请核对日期范围后重试</div>}
    {loading&&<div role="status">正在核对平台账单…</div>}
    {data&&<>
      <Summary summary={data.summary}/>
      <div className="row between">
        <small>待登记 {data.summary.pending} 行 · 缺费率 {data.summary.unknown} 行 · 定价变化需复核 {data.summary.drift} 行。仅汇总已登记且定价一致的商品行。</small>
        {canWrite&&!editing&&<Button kind="primary" onClick={()=>edit({batch:true})}>粘贴账单</Button>}
      </div>
      {editing&&<fieldset ref={editor} className="sd-section" disabled={busy}>
        {editing.batch ? <>
          <strong>批量核对 · 每批最多 {data.batch_limit} 行</strong>
          <small>从表格复制以下 7 列，以制表符分隔。按当前下单日期范围查找，忽略关键词和状态筛选。同一平台的每条账单明细应有独立流水号。</small>
          <label>{columns.join('　')}
            <textarea rows={5} placeholder={'示例单001\tSKU001\t示例平台\t2026-12-01\t流水001\t1.23\t结算单第1页'} value={draft.text||''} onChange={e=>change('text',e.target.value)}/>
          </label>
        </> : <>
          <strong>{editing.fee?'更正':'登记'}实扣 · {editing.order_no} · {editing.platform} · {editing.goods} / {editing.sku}</strong>
          <small>销售额 {money(editing.gross)} × {rate(editing.bps)} · 预计 {money(editing.expected)}</small>
          <div className="sd-grid">
            <label>扣费日<input type="date" min={editing.day} max={data.today} value={draft.fee_day} onChange={e=>change('fee_day',e.target.value)}/></label>
            <label>实扣金额（元）<input inputMode="decimal" placeholder="0.00" value={draft.amount||''} onChange={e=>change('amount',e.target.value)}/></label>
            <label>账单行流水号<input maxLength={80} value={draft.ref||''} onChange={e=>change('ref',e.target.value)}/></label>
            <label>凭证或归档位置<input maxLength={240} value={draft.evidence||''} onChange={e=>change('evidence',e.target.value)}/></label>
            {editing.fee&&<label className="sd-wide">更正原因<input maxLength={240} value={draft.reason||''} onChange={e=>change('reason',e.target.value)}/></label>}
          </div>
        </>}
        {check&&<>
          <strong>待确认明细</strong>
          <Summary summary={check.summary}/>
          <FeeTable rows={check.rows} preview/>
        </>}
        {error&&<div className="sd-error" role="alert">{error}</div>}
        <div className="row">
          <Button kind="primary" onClick={()=>reconcile(Boolean(check))}>{busy?'处理中…':check?'确认保存 '+check.rows.length+' 行':'预览核对结果'}</Button>
          <Button onClick={reset}>取消</Button>
        </div>
      </fieldset>}
      {!editing&&error&&<div className="sd-error" role="alert">{error}</div>}
      {data.rows.length ? <FeeTable rows={data.rows} edit={canWrite&&!locked?edit:null}/> :
        <div className="sd-hint">当前筛选没有已保存的销售商品行，请检查下单日期与筛选条件。</div>}
      {data.summary.count>data.limit&&<div className="row">
        <Button disabled={locked||!offset} onClick={()=>page(offset-data.limit)}>上一页</Button>
        第 {1+offset/data.limit} 页，共 {data.summary.count} 行
        <Button disabled={locked||offset+data.limit>=data.summary.count} onClick={()=>page(offset+data.limit)}>下一页</Button>
      </div>}
    </>}
  </section>
}
