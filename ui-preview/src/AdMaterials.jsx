import React,{useMemo,useState} from 'react'
import {Button,Tag,money} from './ui.jsx'
import {accountsOn} from './liveModel.js'
import {useRead} from './liveApi.js'
import {beijingToday} from './brandWeeks.js'
import {materialDays,materialList,materialMatches} from './adMaterialRows.js'
import './adMaterials.css'

export const materialURL=day=>'/api/local-video-material-evidence?'+new URLSearchParams({day})

const shanghaiTime=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Shanghai',year:'numeric',month:'2-digit',
  day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'})

function captureLabel(raw){
  // No device-local interpretation of ambiguous timestamps.
  if(typeof raw!=='string'||!/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})$/.test(raw))return ''
  const ms=Date.parse(raw)
  return Number.isFinite(ms)?shanghaiTime.format(ms):''
}

// This comparison is intentionally separate from the accounting metrics in
// AdBoard. Its numerator is the complete library snapshot, never a table page.
function promotionWindow(data,today){
  const ref=data.promotion_reference
  if(!ref)return null
  const {accounts,standard_cents:standard,full_cents:full,total_cents:total}=ref
  const {live_cents:live,goods_cents:goods}=ref
  const from=captureLabel(ref.observed_from),to=captureLabel(ref.observed_to)
  const exportDay=from.slice(0,10)
  // A closed day may have been exported later. The server binds both
  // sources by report date. Never present the file creation date as that date.
  if(!exportDay||exportDay!==to.slice(0,10)||exportDay<data.day||exportDay>today||
     (data.day===today&&exportDay!==today))return null
  if(![accounts,standard,full,total,live,goods].every(v=>Number.isSafeInteger(v)&&v>=0)||
    !accounts||!total||standard+full!==total||live+goods!==full||accounts<data.accounts||
    data.first_cents-data.overlap_cents>total-data.quality_cents||
    Date.parse(ref.observed_from)>Date.parse(ref.observed_to))return null
  const base=BigInt(total)
  for(const key of ['first','quality']){
    const amount=data[key+'_cents']
    if(amount>total||!data[key+'_rows']||
      ref[key+'_bps']!==Number((BigInt(amount)*10000n+base/2n)/base))return null
  }
  return {ref,exportDay,from:from.slice(11),to:to.slice(11)}
}

function PromotionReference({data,window:{ref,exportDay,from,to}}){
  return <section className="am-reference" aria-label="同日参考占比">
    <header><b>同日参考占比</b><small>方舟视频素材库 · 命中 {data.accounts} 户</small></header>
    <div className="am-ratios">
      {[['first','首发素材'],['quality','千川优质']].map(([key,label])=>
        <div key={key}><small>{label}</small><strong>{(ref[key+'_bps']/100).toFixed(2)}%</strong>
          <span>{money(data[key+'_cents'])}</span></div>)}
      <div><small>推广总消耗 · 千川账户 {ref.accounts} 户</small><strong>{money(ref.total_cents)}</strong>
        <span>标准 {money(ref.standard_cents)} ＋ 全域 {money(ref.full_cents)}</span></div>
    </div>
    <small>{exportDay===data.day?'千川采集于':data.day+' 日报 · 导出于'} {exportDay} {from}–{to}（北京时间）。仅供参考，不入账，不计入全渠道核算。筛选只影响下方明细。</small>
  </section>
}

function MaterialTitle({name,id}){
  const [open,toggle]=useState(false)
  if(!name)return id
  return <>
    {name.length>20?<button type="button" className="am-name" title={name} aria-expanded={open}
      onClick={()=>toggle(!open)}>{name}</button>:<span className="am-name" title={name}>{name}</span>}
    <small>{id}</small>
  </>
}

function MaterialRows({items,metric}){
  const [q,search]=useState('')
  const [both,toggle]=useState(false)
  const [positive,paid]=useState(false)
  const [page,setPage]=useState(0)
  const results=useMemo(()=>materialMatches(items,metric,q,both,positive),[items,metric,q,both,positive])
  const size=8,total=results.length,current=Math.min(page,Math.max(0,Math.ceil(total/size)-1))
  const start=current*size,other=metric==='first'?'quality':'first'
  const label=metric==='first'?'首发':'千川优质',otherLabel=metric==='first'?'千川优质':'首发'
  return <>
    <div className="am-filters">
      <input type="search" value={q} aria-label="搜索方舟素材或账户" placeholder="视频名称、素材 ID、账户或客户"
        onChange={e=>{search(e.target.value);setPage(0)}}/>
      <label><input type="checkbox" checked={both} onChange={e=>{toggle(e.target.checked);setPage(0)}}/>仅看双标签</label>
      <label><input type="checkbox" checked={positive} onChange={e=>{paid(e.target.checked);setPage(0)}}/>仅看有消耗</label>
      <small role="status">匹配 {total} 条{total>0&&<> · 库内小计 <b>{money(results.reduce((sum,r)=>sum+r.cost_cents,0))}</b></>}</small>
    </div>
    {results.some(r=>r.members.length>1)&&<small>多账户素材只计一次。搜索其中一个账户时，仍显示该素材的全部消耗。</small>}
    {!total?<div className="am-note">
      {q||both||positive?<>没有符合当前筛选的素材。
        <Button kind="link" onClick={()=>{search('');toggle(false);paid(false);setPage(0)}}>清除筛选</Button></>:
        '这份快照没有命中'+label+'标签的记录，不能据此判断当日消耗为零。'}
    </div>:<>
      <div className="table-wrap"><table aria-label={'方舟'+label+'素材明细'}>
        <thead><tr><th>视频名称 / 素材 ID</th><th>投放账户</th><th>素材标签</th><th className="num">库内消耗</th></tr></thead>
        <tbody>{results.slice(start,start+size).map(r=>
          <tr key={r.key}>
            <td data-label="视频名称 / 素材 ID"><MaterialTitle name={r.name} id={r.material_id}/></td>
            <td data-label="投放账户">{r.members.length>1?
              <details><summary>多账户合计 · {r.members.length} 户</summary>
                {r.members.map(({id,account})=><small key={id}>{account?.name||'当日归属待核'} · {id}</small>)}
              </details>:<>{r.account?.name||'当日归属待核'}<small>{r.account_id}</small></>}</td>
            <td data-label="素材标签"><Tag tone="green">{label}</Tag>
              {r[other]===true?<Tag>{otherLabel}</Tag>:r[other]===null?<small>{otherLabel}待核</small>:null}</td>
            <td data-label="库内消耗" className="num"><b>{money(r.cost_cents)}</b></td>
          </tr>)}</tbody>
      </table></div>
      {total>size&&<nav className="row ax-pages" aria-label="方舟素材分页">
        <small>{start+1}–{Math.min(start+size,total)} / {total} 条</small>
        <Button kind="soft" disabled={!current} onClick={()=>setPage(current-1)}>上一页</Button>
        <Button kind="soft" disabled={start+size>=total} onClick={()=>setPage(current+1)}>下一页</Button>
      </nav>}
    </>}
  </>
}

export default function AdMaterials({fetched,day,metric,rows,dedicated,today=beijingToday()}){
  const [selected,select]=useState('')
  const days=materialDays(fetched.stale?null:fetched.data,day).filter(d=>!dedicated||d<=today)
  // A missing day stays selected until the reader explicitly requests history.
  const date=days.includes(selected)?selected:day
  const other=useRead(date!==day?materialURL(date):'')
  const {data,loading,error,stale,retry}=date===day?fetched:other
  // Resolve ownership on the library date only, even after an account transfer.
  const items=useMemo(()=>materialList(data,date,date===day&&rows?.length?rows:accountsOn(date)),[data,day,date,rows])
  const latest=days[0]
  const captured=captureLabel(data?.captured_at)
  const current=date===today
  const missing=data?.state==='missing'&&data.day===date
  const detail=metric==='first'?'首发素材':'千川优质素材'
  const issue=loading?'正在读取方舟视频素材库…':error||stale?'素材库读取失败，请重试。':
    missing?(dedicated&&current?'今天（'+date+'）尚未取得素材库记录，消耗待核。':'当日尚未取得素材库记录，消耗待核。'):
    !items?'素材明细缺失或与库内小计不符，暂不展示。':''
  const comparison=!issue&&promotionWindow(data,today)
  return <section className="am-list" aria-label="方舟视频素材库">
    <div className="am-header">
      <h3>方舟 · {detail}</h3>
      {days.some(d=>d!==day)?<select aria-label="方舟素材日期" value={date} onChange={e=>select(e.target.value)}>
        {[...new Set([day,...days])].sort().reverse().map(d=><option value={d} key={d}>{d}{d===day?(dedicated?' · 今天':' · 看板日'):''}</option>)}
      </select>:<b>{date}{dedicated&&current?' · 今天':''}</b>}
      {date!==day?<Button kind="link" onClick={()=>select('')}>{dedicated?'回到今天':'回到看板日'} {day}</Button>:
        latest&&latest!==day&&<Button kind="soft" onClick={()=>select(latest)}>查看最近记录 {latest}</Button>}
    </div>
    {!issue&&(current||captured)&&<small role="status">
      {current&&<b>今日快照 · 非全天数据</b>}
      {captured&&<>{current?' · ':''}{data.capture_source==='file_mtime'?'快照文件更新于':'素材库采集于'} <time dateTime={data.captured_at}>{captured}</time>（北京时间）</>}
    </small>}
    {comparison&&<PromotionReference data={data} window={comparison}/>}
    {!issue&&data.overlap_rows>0&&<small className="am-overlap">同时命中两类的素材共 {data.overlap_rows} 条，消耗 {money(data.overlap_cents)}，两类小计请勿相加。</small>}
    <small>优质按「千川优质」筛选，仅有「AD 优质」标签的素材不计入优质。{!comparison&&'双标签分别显示，库内消耗不计入推广占比。'}</small>
    {issue?<div className="am-note" role="status">{issue}
       {(error||stale)&&<Button kind="link" onClick={retry}>重试</Button>}</div>:
       <MaterialRows key={date+metric} {...{items,metric}}/>}
  </section>
}

// A video-library snapshot can exist even if the matching daily ad report is absent.
export function StandaloneMaterials({day,dedicated=false,today,initialMetric='first'}){
  const [metric,choose]=useState(initialMetric)
  const fetched=useRead(materialURL(day))
  return <section className="panel ad-root">
    <div className="panel-head">
      <h2>方舟视频素材库</h2>
      <div className="seg" role="group" aria-label="筛选素材标签">
        {['first','quality'].map(key=><button type="button" key={key} aria-pressed={key===metric}
          onClick={()=>choose(key)}>{key==='first'?'首发素材':'千川优质素材'}</button>)}
      </div>
    </div>
    <AdMaterials key={day} {...{fetched,day,metric,dedicated,today}} rows={[]}/>
  </section>
}
