import React,{useState} from 'react'
import {Button,Tag,money,number} from './ui.jsx'
import {usesOrderCalendar} from './liveTrade.js'
import {useRead} from './liveApi.js'
import './salesPerformance.css'

const fields={owner:'销售负责人',brand:'品牌',client:'客户'}
const missing={owner:'未分配',brand:'品牌待核',client:'客户待核'}
const modes={pair:'销售 × 品牌',owner:'按销售',brand:'按品牌'}
const dimensions={pair:['owner','brand'],owner:['owner'],brand:['brand']}
const label=(item,k)=>item[k]||missing[k]
const GROUP_PAGE=20
const csvCell=v=>{
  const text=String(v??'').replace(/[\t\r\n]/g,' ')
  return '"'+(/^\s*[=+@-]/.test(text)?"'":'')+text.replaceAll('"','""')+'"'
}
const yuan=n=>n==null?'':(n/100).toFixed(2)
export function performanceCSV(data){
  const dims=dimensions[data.mode]
  const filter=Object.entries(data.filters).map(([field,key])=>
    fields[field]+' · '+(data.choices[field].find(v=>v.key===key)?.label||'已失效')).join(' / ')
  const cols=['下单日期',...dims.map(k=>fields[k]),'有效订单','吉客云已报商品额（元）','缺金额行','已核销售额（元）',
    '已确认退款（元）','净业绩（元）','待核行','未分配行','取消或取消中行','待处理售后行','筛选范围','同步时间','数据覆盖']
  const note=[data.window.personal?'仅本人已授权订单':'',data.window.state==='stale'?'同步过期':'',data.window.complete?'':'按已同步范围',
    data.window.unmatched?'未匹配 '+data.window.unmatched+' 行':''].filter(Boolean).join(' / ')
  const row=(r,total=false)=>[data.day,...dims.map((k,i)=>total?i===0?'合计':'':label(r,k)),
    r.orders,yuan(r.known_cents),r.missing_amounts,yuan(r.gross),yuan(r.refund),yuan(r.net),r.unpriced,
    r.unassigned,r.cancelled,r.pending,filter||'全部',data.window.observed_at,note]
  return '\uFEFF'+[cols,...data.groups.map(r=>row(r)),row(data.summary,true)]
    .map(cells=>cells.map(csvCell).join(',')).join('\r\n')
}
export function performanceFilename(name,fallback){
  const base=name.trim().replace(/\.csv$/i,'').replace(/[\\/<>:"|?*\u0000-\u001f]/g,'-')
    .replace(/^\.+|[. ]+$/g,'').slice(0,70)
  return (base||fallback)+'.csv'
}
function download(data,name){
  const url=URL.createObjectURL(new Blob([performanceCSV(data)],{type:'text/csv;charset=utf-8'}))
  const a=document.createElement('a')
  a.href=url
  a.download=performanceFilename(name,(data.file_prefix||'销售业绩')+'-'+data.day)
  a.click()
  setTimeout(()=>URL.revokeObjectURL(url),30000)
}

function Summary({s,personal,showPending}){
  return <div className="sp-metrics">
    <div><span>已核净业绩</span><strong>{money(s.net)}</strong>
      <small>已核销售 {money(s.gross)}　退款 {money(s.refund)}</small></div>
    <div><span>吉客云商品销售额{s.missing_amounts?' · 已报小计':''}</span><strong>{money(s.known_cents)}</strong>
      <small>{s.missing_amounts?s.missing_amounts+' 行金额缺失':'按下单日，含未核价商品'}</small></div>
    <div><span>有效订单</span><strong>{number(s.orders)} 单</strong><small>排除取消和取消中 {s.cancelled} 行</small></div>
    <div><span>待核商品</span><strong>{s.unpriced>0&&showPending?<button className="sp-pending" aria-label="查看待核明细" onClick={showPending}>{number(s.unpriced)} 行 <small>查看 ›</small></button>:number(s.unpriced)+' 行'}</strong><small>{!personal&&'未分配 '+s.unassigned+' 行　'}待处理售后 {s.pending} 行</small></div>
  </div>
}

function Pager({offset,size,total,change}){
  if(total<=size)return null
  return <div className="sp-pager">
    <Button disabled={!offset} onClick={()=>change(offset-size)}>上一页</Button>
    <span>第 {1+Math.floor(offset/size)} / {Math.ceil(total/size)} 页</span>
    <Button disabled={offset+size>=total} onClick={()=>change(offset+size)}>下一页</Button>
  </div>
}

function Ranking({data,inspect}){
  const [pos,jump]=useState(0)
  const rows=data.groups
  const offset=Math.min(pos,Math.max(0,Math.ceil(rows.length/GROUP_PAGE)-1)*GROUP_PAGE)
  const fieldsShown=dimensions[data.mode]
  const highest=rows[0]?.net
  return <>
    <div className="table-wrap"><table aria-label="销售业绩汇总"><thead><tr>
      {fieldsShown.map(k=><th key={k}>{fields[k]}</th>)}<th className="num">有效订单</th>
      <th className="num">吉客云商品额</th><th className="num">已核销售额</th><th className="num">确认退款</th>
      <th className="num">净业绩</th><th className="num">待核行</th><th/></tr></thead>
      <tbody>{rows.slice(offset,offset+GROUP_PAGE).map(r=><tr key={JSON.stringify(r.filters)}>
        {fieldsShown.map(k=><td key={k}>{label(r,k)}</td>)}
        <td className="num">{r.orders}</td>
        <td className="num">{money(r.known_cents)}{r.missing_amounts>0&&<small>缺 {r.missing_amounts} 行金额</small>}</td>
        <td className="num">{money(r.gross)}</td><td className="num">{money(r.refund)}</td>
        <td className="num sp-net"><strong>{money(r.net)}</strong>{highest>0&&r.net>0&&<i aria-hidden="true" style={{width:(100*r.net/highest)+'%'}}/>}</td>
        <td className="num">{r.unpriced}</td>
        <td className="num"><Button kind="link" onClick={()=>inspect(r.filters)}>查明细</Button></td>
      </tr>)}</tbody></table></div>
    <Pager offset={offset} total={rows.length} size={GROUP_PAGE} change={jump}/>
  </>
}

function Lines({data,jump,openDesk}){
  return <>
    <div className="table-wrap"><table aria-label="销售业绩明细"><thead><tr>
      <th>订单编号 / 网店订单号</th><th>商品 / SKU</th><th>销售 / 品牌</th><th>客户</th>
      <th className="num">吉客云商品额</th><th className="num">确认退款</th><th className="num">净业绩</th><th>状态</th>
    </tr></thead><tbody>{data.rows.map((r,i)=><tr key={i}>
      <td>{openDesk&&r.line_id?<Button kind="link" onClick={()=>openDesk('sales-desk',{order:{line_id:r.line_id},initial:'sale'})}>{r.order_no}</Button>:r.order_no}<small>{r.web_order_no||'—'}</small><small>{r.ordered_at}</small></td>
      <td>{r.display_name||r.goods_name||'—'} × {r.qty}<small>{r.sku}</small>{r.display_name&&r.display_name!==r.goods_name&&<small>原品名 {r.goods_name}</small>}</td>
      <td>{label(r,'owner')}<small>{label(r,'brand')}</small></td><td>{label(r,'client')}</td>
      <td className="num">{money(r.source_cents)}</td><td className="num">{money(r.refund)}</td>
      <td className="num"><strong>{money(r.net)}</strong></td>
      <td><Tag tone={r.void?'gray':r.net==null||r.pending?'amber':'green'}>{r.state}</Tag></td>
    </tr>)}</tbody></table></div>
    <Pager offset={data.offset} size={data.limit} total={data.detail_count??data.summary.lines} change={jump}/>
  </>
}

export default function SalesPerformance({session,openDesk,memory}){
  const personal=session?.role==='sales'
  const byOrder=usesOrderCalendar(session)
  const [calendar,choose]=useState(memory?.performance?.calendar||{period:'yesterday'})
  const [filters,filter]=useState(memory?.performance?.filters||{})
  const [mode,group]=useState(personal?'brand':memory?.performance?.mode||'pair')
  const [detail,drill]=useState(memory?.performance?.detail||null)
  const [offset,jump]=useState(memory?.performance?.offset||0)
  const [pending,showPending]=useState(memory?.performance?.pending||false)
  const [name,rename]=useState('')
  React.useLayoutEffect(()=>{
    if(memory)memory.performance={calendar,filters,mode,detail,offset,pending}
  },[memory,calendar,filters,mode,detail,offset,pending])
  const scope={...filters,...detail}
  const query=new URLSearchParams({view:'performance',...calendar,...scope,mode,offset,...(pending?{detail_status:'unpriced'}:{})})
  const {data:d,error,loading,stale,retry}=useRead('/api/sales-desk?'+query,{auto:true})
  function reset(){drill(null);jump(0);showPending(false)}
  function date(value){choose(value);filter({});reset()}
  function select(k,value){
    const next={...scope}
    if(value)next[k]=value
    else delete next[k]
    filter(next);reset()
  }
  const available=['ready','stale'].includes(d?.window?.state)
  const today=d?.today||session?.today
  return <section className="panel sp-panel" aria-label="销售业绩">
    <div className="between sp-top"><h2>{personal?'我的业绩':'销售业绩'}</h2><div className="row">
      <div className="seg">{[['yesterday','昨日'],['today',byOrder?'今日':'今日实时']].map(([key,text])=>
        <button key={key} type="button" aria-pressed={calendar.period===key} onClick={()=>date({period:key})}>{text}</button>)}</div>
      <input type="date" aria-label="业绩下单日期" value={calendar.day||d?.day||''} max={today}
        onChange={e=>{if(e.target.value&&(!today||e.target.value<=today))date({day:e.target.value})}}/>
    </div></div>
    {loading?<p role="status">正在按下单日汇总业绩…</p>:error||!d?.summary?
      <p role="alert" className="live-warn">{error||'业绩暂时无法读取。'}<Button kind="link" onClick={retry}>重试</Button></p>:
      !available?<p role="status" className="live-warn">{d.window?.state==='error'?'吉客云销售快照异常，请核对同步记录。':'尚未同步吉客云订单。'}</p>:<>
      <div className="sp-source"><span>{d.day} · {byOrder&&'按下单时间 · '}北京时间{personal?' · 仅本人已授权订单':''}</span>
        <span>{byOrder?'本地快照':'最近同步'} {d.window.observed_at}{!byOrder&&' · 每分钟自动检查'}</span></div>
      {(stale||d.window.state==='stale')&&<p role="status" className="live-warn">同步延迟，暂显示上次记录。</p>}
      {((!d.window.complete&&(!personal||d.day===d.today))||d.window.unmatched>0)&&<p role="status" className="sp-notice">
        {byOrder?'仅展示本地快照，下单时间覆盖 '+d.window.start+' 至 '+d.window.end+'。':
          d.day===d.today?'今日进度截至 '+d.window.end+'。':'仅展示已同步范围，修改时间覆盖 '+d.window.start+' 至 '+d.window.end+'。'}
        {d.window.day_reported===false&&' 所选日尚未完整采集，空白不能当成没有订单。'}
        {d.window.archive_verified===false&&' 历史归档尚未核齐。'}
        {d.window.excluded>0&&'同步范围排除 '+d.window.excluded+' 个删除或明细异常的订单。'}
        {d.window.unmatched>0&&d.window.unmatched+' 行已核价原单未复核，不计入业绩。'}
      </p>}
      <div className="sp-filters">
        {Object.entries(fields).filter(([k])=>!personal||k!=='owner').map(([k,text])=><label key={k}>{text}
          <select value={scope[k]||''} onChange={e=>select(k,e.target.value)}>
            <option value="">全部{text}</option>
            {scope[k]&&!d.choices[k].some(c=>c.key===scope[k])&&<option value={scope[k]}>当前筛选暂无记录</option>}
            {d.choices[k].map(c=><option key={c.key} value={c.key}>{c.label}</option>)}
          </select>
        </label>)}
        {Object.keys(scope).length>0&&<Button kind="link" onClick={()=>{filter({});reset()}}>清空筛选</Button>}
      </div>
      {!personal&&d.owner_coverage?.unassigned_lines>0&&<div className="sp-notice">
       <strong>负责人待核：{money(d.owner_coverage.unassigned_cents)} · {number(d.owner_coverage.unassigned_lines)} 行</strong>
       <p>这是没找到已核负责人归属的原单商品额，不是公司自营，也不计入任何个人排名。已归属商品额：{money(d.owner_coverage.assigned_cents)}。</p>
       {scope.owner!=='-'&&d.choices.owner.some(c=>c.key==='-')&&<Button kind="link" onClick={()=>select('owner','-')}>查看负责人待核订单</Button>}
      </div>}
      <Summary s={d.summary} personal={personal} showPending={()=>{drill(detail||{});jump(0);showPending(true)}}/>
      <div className="between sp-actions">
        {detail?<div className="row"><Button onClick={reset}>返回汇总</Button><strong>{pending?'待核明细':'订单明细'} · {d.detail_count??d.summary.lines} 行</strong>
          {pending&&<Button kind="link" onClick={()=>{jump(0);showPending(false)}}>查看全部明细</Button>}</div>:
          personal?<strong>按品牌汇总</strong>:<div className="seg">{Object.entries(modes).map(([key,text])=>
            <button key={key} type="button" aria-pressed={mode===key} onClick={()=>group(key)}>{text}</button>)}</div>}
        {d.summary.lines>0&&<div className="row">{!detail&&<Button kind="link" onClick={()=>drill({})}>查看全部明细</Button>}
          <input aria-label="业绩下载表名" maxLength={70} placeholder={(d.file_prefix||'销售业绩')+'-'+d.day} value={name} onChange={e=>rename(e.target.value)}/>
          <Button kind="soft" onClick={()=>download(d,name)}>下载汇总 CSV</Button>
        </div>}
      </div>
      {!d.summary.lines?<div className="empty">{Object.keys(scope).length?'当前筛选没有匹配的订单。':
        personal?'当日暂无本人可见订单，请核对同步时间、销售负责人和平台范围。':
        d.window.complete?'当日没有已同步订单。':'当前快照未覆盖该日订单，无法认定业绩为零。'}</div>:
        pending&&d.detail_count===0?<p className="empty">本组已无待核明细。</p>:detail?<Lines data={d} jump={jump} openDesk={openDesk}/>:<Ranking data={d} inspect={drill}/>}
      <details className="sp-notes"><summary>净业绩怎么算</summary>
        <p>按北京时间下单日归集。净业绩为核定对下销售额减去截至当前已确认的退款，含已批准的跨期售后。取消及取消中订单不计，未确认的退款暂不扣减。</p>
        <p>吉客云商品额取原单的商品销售金额，包含待核行，和已核销售额分开看。原单有变、缺少核价的明细不计入净业绩。金额缺失显示“—”。</p>
        <p>销售负责人、品牌与客户优先取 ERP 已确认的归属，缺失时取原单。订单按编号去重，同单涉及多个品牌时，各组订单数不能直接相加。</p>
      </details>
    </>}
  </section>
}
