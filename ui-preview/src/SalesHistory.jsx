import React, {useState} from 'react'
import {Button, Drawer, Tag, money, number} from './ui.jsx'
import {useRead} from './liveApi.js'
import {orderRow,usesOrderCalendar} from './liveTrade.js'
import {statuses} from '../../static/order-reader.js'
import SettlementEvidence from './SettlementEvidence.jsx'

const label = {
  excluded:'该单最近一次同步标为删除或明细不完整，已隐藏旧版本。',
  missing:'已归档区间未匹配到该销售单，请核实单号及采集范围。',
  ambiguous:'同一单号对应多个订单，无法唯一定位，请在吉客云核对。'
}

function HistoryPage({order,calendar}) {
  const [offset,jump]=useState(0)
  const {data:d,loading,error,retry}=useRead('/api/trade/orders?'+new URLSearchParams({
    source:'jackyun',view:'history',order_no:order,offset
  }),{auto:true,interval:300000})
  if(loading)return <p role="status">正在查找历史销售明细…</p>
  const basic=d?.source==='jackyun'&&d?.view==='history'&&d?.order_no===order&&d?.offset===offset
  if(basic&&d.state==='unconfigured')return <p className="sub">尚未采集历史销售单，当前订单页只显示{calendar?'本地下单范围内的订单':'最近同步窗口'}。下方可单独查结算。</p>
  const proof=basic&&['ready','stale'].includes(d.state)&&Number.isInteger(d.gap_count)&&Array.isArray(d.gaps)
  const valid=proof&&(Object.hasOwn(label,d.match)||(d.match==='found'&&Array.isArray(d.rows)&&
    Number.isSafeInteger(d.total)&&d.total>0&&d.limit>0&&d.rows.length===Math.max(0,Math.min(d.limit,d.total-offset))&&
    d.rows.every(row=>row.order_no===order)&&d.next_offset===(offset+d.limit<d.total?offset+d.limit:null)))
  if(!valid)return <p className="live-warn" role="alert">{error||'历史记录未通过核验。'}<Button kind="link" onClick={retry}>重试</Button></p>
  return <div className="stack">
    <p className="sub">修改时间范围 {d.start} 至 {d.end}（北京）{d.state==='stale'&&' · 历史资料，未覆盖最新修改'}</p>
    {d.gap_count>0&&<details className="live-warn">
      <summary>有 {d.gap_count} 段未覆盖{d.pending?'，正在等待补采':''}。点击查看最近的缺口</summary>
      {d.gaps.map(g=><p key={g.start}>{g.start} 至 {g.end}</p>)}
    </details>}
    {d.modified_at&&<p>已采到的最近修改 {d.modified_at}</p>}
    {d.match!=='found'?<p>{label[d.match]}</p>:<>
      <h3>{order} · 共 {number(d.total)} 行 <Tag>只读</Tag></h3>
      {d.rows.map(row=>{
        const r=orderRow(row)
        return <div className="panel" key={row.line_id}>
          <strong>{r.goods_name||r.sku}</strong> {r.gift===1&&<Tag>赠品</Tag>}
          <p className="sub">{r.sku||'未提供货号'} · {r.ordered_at} 下单 · {statuses.get(r.status)||'状态码 '+r.status}</p>
          <p>数量 {number(r.qty)} · 销售金额 {money(r.sale_cents)} · 分摊后 {money(r.allocated_cents)}</p>
        </div>
      })}
      {(offset>0||d.next_offset!==null)&&<div className="row">
        <Button disabled={!offset} onClick={()=>jump(Math.max(0,offset-d.limit))}>上一页</Button>
        <Button disabled={d.next_offset===null} onClick={()=>jump(d.next_offset)}>下一页</Button>
      </div>}
    </>}
  </div>
}

export default function SalesHistory({initial='',close,session}) {
  const calendar=usesOrderCalendar(session)
  const [draft,setDraft]=useState(initial)
  const [order,setOrder]=useState(initial)
  const [revision,refresh]=useState(0)
  return <Drawer title="历史销售与结算" subtitle="按完整吉客云销售单号核对" onClose={close}
      footer={<Button onClick={close}>返回销售单</Button>}>
    <div className="stack">
      <form className="row" onSubmit={e=>{e.preventDefault();setOrder(draft.trim());refresh(n=>n+1)}}>
        <input type="search" aria-label="历史销售单号" required maxLength={120} placeholder="输入完整吉客云销售单号"
          value={draft} onChange={e=>setDraft(e.target.value)}/>
        <Button type="submit" kind="primary" disabled={!draft.trim()}>核对本单</Button>
      </form>
      <p className="sub">{calendar?'本地订单按下单时间采集。这里单独查询历史档案，不受订单页截止日限制。':'按修改时间归档，显示已采集的最近版本，不受订单页截止日限制。'}记录仅供追溯，不用于入账。</p>
      {order&&draft.trim()===order&&<>
        <HistoryPage calendar={calendar} key={revision} order={order}/>
        <SettlementEvidence orderNo={order} revision={revision} locked/>
      </>}
    </div>
  </Drawer>
}
