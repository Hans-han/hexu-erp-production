import React, {useState, useEffect} from 'react'
import {api} from './liveApi.js'
import {Button, Tag, money} from './ui.jsx'
import {settlementURL, settlementPage, settlementFailures} from './settlementEvidence.js'

export default function SettlementEvidence({orderNo='', revision=0, locked=false}) {
  return <SettlementPanel key={orderNo} orderNo={orderNo} revision={revision} locked={locked}/>
}

function SettlementPanel({orderNo, revision, locked}) {
  const [draft,setDraft]=useState(orderNo)
  const [filter,change]=useState({order:orderNo,offset:0})
  const [response,receive]=useState(null)
  const {order,offset}=filter
  const current=response?.filter===filter && response.revision===revision ? response : null
  const page=current?.data
  useEffect(()=>{
    const controller=new AbortController()
    async function load() {
      try {
        const url=settlementURL(order,offset)
        const data=settlementPage(await api(url,{signal:controller.signal}),order,offset)
        if(!controller.signal.aborted) receive({filter,revision,data})
      } catch (error) {
        if(!controller.signal.aborted) receive({filter,revision,error:error?.status===403?
          '当前账号无权查看结算记录。':'未能核对结算记录，请检查单号或重新读取。'})
      }
    }
    load()
    return ()=>controller.abort()
  },[filter,revision,order,offset])

  return <section className="panel">
    <div className="panel-head fx-filters">
      <h2>销售结算单 <Tag>吉客云 · 只读</Tag></h2>
      {!locked&&<form className="fx-actions" onSubmit={e=>{e.preventDefault();change({order:draft.trim(),offset:0})}}>
        <input type="search" aria-label="吉客云销售单号" value={draft} maxLength={120}
          placeholder="完整吉客云销售单号" onChange={e=>setDraft(e.target.value)}/>
        <Button type="submit" kind="soft">查结算</Button>
        {order&&<Button onClick={()=>{setDraft('');change({order:'',offset:0})}}>清除筛选</Button>}
      </form>}
    </div>
    {!current&&<p className="fx-caption" role="status">正在读取结算记录…</p>}
    {current?.error&&<p className="fx-caption lf-warn" role="alert">{current.error}</p>}
    {page?.state==='unconfigured'&&<p className="fx-caption">暂无销售结算采集记录。可在吉客云按销售单号核对结算单、审核状态和财务单生成情况。</p>}
    {page?.sync_error&&<p className="fx-caption lf-warn" role="alert">{settlementFailures[page.sync_error]}{page.attempted_at&&' 最近尝试 '+page.attempted_at}</p>}
    {page?.state==='stale'&&<p role="alert" className="fx-caption lf-warn">下列为历史记录，请勿作为当期结算依据。</p>}
    {page?.start&&<>
      <p className="fx-caption">结算单创建时间 {page.start} 至 {page.end}（北京） · 含归档和未归档 · {order?'销售单 '+order:'全部'} · 匹配 {page.total} 张</p>
      {!!page.unlinked_total&&<p className="fx-caption">该区间有 {page.unlinked_total} 张结算单缺少销售单号，按单查询无法命中。</p>}
      {!page.rows.length?<p className="fx-caption">
        {offset?'数据已变化，请重新查询。':order?'未匹配到该销售单，请确认使用吉客云销售单号，网店单号不参与匹配。':'该区间没有返回结算记录。'}
        {!page.explicit_total&&'接口未提供完整总数。'}请在吉客云核对销售对账单、结算审核和财务单来源。未查到记录不能认定已结清。
      </p>:<>
        <div className="table-wrap"><table aria-label="吉客云销售结算单">
          <thead><tr><th>结算单号 / 创建时间</th><th>销售单号</th><th>审核状态 / 审核时间</th><th>结算时间 / 财务单生成时间</th><th className="num">整单结算金额</th></tr></thead>
          <tbody>{page.rows.map(row=><tr key={row.settle_no}>
            <td>{row.settle_no}<small>{row.created_at}</small></td>
            <td>{row.order_nos.join('、')||'未返回销售单号'}</td>
            <td>{row.status}<small>{row.audited_at||'—'}</small></td>
            <td>{row.settled_at||'—'}<small>{row.document_at||'—'}</small></td>
            <td className="num">{row.amount_cents===null?'金额或币种缺失':money(row.amount_cents)}</td>
          </tr>)}</tbody>
        </table></div>
        <p className="fx-caption">金额按整张结算单列示，多张销售单合并结算时请勿重复相加。结算单不自动计入应收、收款或核销。{!page.explicit_total&&'接口未提供完整总数。'}</p>
      </>}
      {(offset>0||page.next_offset!==null)&&<div className="fx-actions">
        <Button disabled={!offset} onClick={()=>change({order,offset:Math.max(0,offset-page.limit)})}>上一页</Button>
        <Button disabled={page.next_offset===null} onClick={()=>change({order,offset:page.next_offset})}>下一页</Button>
      </div>}
    </>}
  </section>
}
