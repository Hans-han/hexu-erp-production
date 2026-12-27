import React, {useState} from 'react'
import {IconChevronDown, IconSearch} from '@tabler/icons-react'
import {useRead} from './liveApi.js'
import {money, Button} from './ui.jsx'
import {beijingToday,brandWeeks,forBrandWeek,latestVerifiedBrandDay} from './brandWeeks.js'
import './localBrandSpend.css'

const stamp = day => day.slice(5).replace('-', '/')
const percentage = (cents,total) => cents==null || !total ? '—' : (100*cents/total).toFixed(1)+'%'
const sum = values => values.some(v=>v!=null) ? values.reduce((a,b)=>a+(b??0),0) : null
const shownMoney = value => value == null ? '暂无已核金额' : money(value)
function dayState(day,today,amount,account,evidence,showingAccounts) {
  if(day>today)return '未到日期'
  if(amount===0)return '已报零元'
  if(amount!=null)return day===today&&showingAccounts?'今日未结':account?.unknown?'部分已报':showingAccounts?'千川账户':evidence?.source==='excel'?'Excel 已核':'账户 ID 已核'
  if(showingAccounts&&account)return '金额待补'
  if(!showingAccounts&&evidence?.source==='account')return '品牌待核'
  return '未同步'
}

function breakdown(rows,index) {
  const groups = new Map()
  for (const {payer,brand,cents} of rows) {
    if (!groups.has(brand)) groups.set(brand, [])
    groups.get(brand).push({payer,amount:index===-1?sum(cents):cents[index],days:cents.filter(v=>v!=null).length})
  }
  const high = (a,b)=>(b.amount??-1)-(a.amount??-1)
  return [...groups].map(([brand,items])=>({
    brand, items:items.sort(high), amount:sum(items.map(row=>row.amount))
  })).sort(high)
}

function Report({data, today, openAccounts}) {
  const {days,totals,rows,evidence,accountDaily}=data
  const [index,select]=useState(-1)
  const [query,update]=useState('')
  const term=query.trim().toLowerCase()
  const total=index===-1?sum(totals):totals[index]
  const showingAccounts=accountDaily.some(Boolean)
  const accountScope=(index===-1?accountDaily:[accountDaily[index]]).filter(Boolean)
  const chartValues=showingAccounts?accountDaily.map(r=>r?.account_cents??null):totals
  const max=Math.max(...chartValues,1)
  const adAmount=sum(accountScope.map(r=>r.account_cents))
  const accountUnassigned=sum(accountScope.map(r=>r.unassigned_cents))
  const accountCount=sum(accountScope.map(r=>r.accounts))??0
  const mappedCount=sum(accountScope.map(r=>r.mapped))??0
  const missingCount=sum(accountScope.map(r=>r.unknown))??0
  const seenDays=accountScope.filter(r=>r.account_cents!=null).length
  const groups=breakdown(rows,index)
  const visible=groups.filter(g=>g.amount!=null&&(!term||g.brand.toLowerCase().includes(term)||g.items.some(x=>x.payer.toLowerCase().includes(term))))
  const count=totals.filter(v=>v!=null).length
  const label=index===-1?'已核品牌 · '+count+' 天合计':days[index]+' 已核品牌日耗'
  const coverage=accountCount?mappedCount+' / '+accountCount+' 条账户日报':''
  const pendingShare=adAmount>0&&accountUnassigned!=null?(100*accountUnassigned/adAmount).toFixed(1)+'%':''
  const hasPending=accountCount>mappedCount
  const knownCount=accountCount-missingCount
  const decisionDate=days[index]
  const auditDate=decisionDate||days.findLast((_,i)=>accountDaily[i]?.accounts>accountDaily[i]?.mapped)
  const estimates=new Map()
  for (const [i, ev] of evidence.entries()) {
    if (!ev?.estimates || (index>=0 && index!==i)) continue
    for (const [brand,cents] of Object.entries(ev.estimates)) estimates.set(brand,(estimates.get(brand)||0)+cents)
  }
  return <>
    <div className="lb-metrics">
      {showingAccounts&&<section className="lb-account-card" aria-label="千川账户实际日耗">
        <div className="lb-account-summary" aria-live="polite">
          <div className="lb-account-figure"><small>{missingCount?'千川账户消耗 · 已报小计':'千川账户消耗'}</small>
            <strong>{adAmount==null?'暂无已报金额':money(adAmount)}</strong>
            <span>{index===-1?seenDays+' / 7 天已报金额':decisionDate}
              {(index===-1?accountDaily[days.indexOf(today)]!=null:days[index]===today&&accountScope.length>0)&&' · 含今日未结'}</span>
          </div>
          <div className="lb-account-coverage">
            <span className="lb-account-stat">已核品牌绑定 <b>{coverage||'暂无账户日报'}</b></span>
            <span className="lb-account-stat">待核占已报消耗 <b>{pendingShare||'不适用'}</b></span>
            {missingCount>0&&<span>{missingCount} 条缺金额，不按零计。</span>}
          </div>
        </div>
        {hasPending&&<details className="lb-account-action"><summary>核对待核账户</summary>
          {accountUnassigned>0&&accountUnassigned!==adAmount&&<p>已报金额中 {money(accountUnassigned)} 的品牌归属待核。</p>}
          <p>{knownCount>mappedCount?knownCount-mappedCount+' 条已报金额的账户日报未确认品牌。':''}本页没有逐户待核清单。按账户 ID 核对回款主体、品牌和绑定凭据。</p>
          {openAccounts&&auditDate&&<Button kind="link" onClick={()=>openAccounts(auditDate)}>查看 {auditDate} 投放账户</Button>}
          {accountScope.some(r=>r.mismatches)&&<p>包括回款主体变更或冲突的账户。</p>}
          {accountScope.some(r=>r.outside_term)&&<p>包括不在绑定有效期内的账户。</p>}
          {accountScope.some(r=>r.mapping_state==='legacy_unverified')&&<p>旧绑定没有生效日期和凭据，尚未计入。</p>}
          {accountScope.some(r=>r.mapping_state==='invalid')&&<p>账户归属文件未通过校验。</p>}
        </details>}
      </section>}
      <div className="lb-chart-heading"><b>{showingAccounts?'每日账户消耗':'每日已核品牌日耗'}</b>
        {index===-1?<small>选择日期查看明细</small>:<Button kind="link" onClick={()=>select(-1)}>返回全周</Button>}
      </div>
      <div className="lb-chart" aria-label={showingAccounts?"按日期查看千川账户日耗":"按日期筛选品牌日耗"}>
        {days.map((day,i)=>{
          const amount=chartValues[i]
          const status=dayState(day,today,amount,accountDaily[i],evidence[i],showingAccounts)
          const accessible=[day,status,...(amount!=null?[money(amount)]:[])].join(' · ')
          return <button type="button" key={day} data-day-state={status} aria-pressed={index===i}
            title={accessible} aria-label={accessible} onClick={()=>select(i===index?-1:i)}>
            {amount!=null?<i aria-hidden="true" style={{height:Math.max(1,Math.round(amount/max*54))+'px'}}/>:<em aria-hidden="true">—</em>}
            <span>{stamp(day)}</span><small>{status}</small>
          </button>
        })}
      </div>
    </div>
    <div className="lb-tools">
      <div className="lb-verified" aria-live="polite">
        <small>{label}</small><strong>{shownMoney(total)}</strong>
      </div>
      <label><IconSearch size={16}/><input type="search" value={query} onChange={e=>update(e.target.value)}
        aria-label="查找品牌或回款主体" placeholder="查找品牌或回款主体"/></label>
    </div>
    <div className="lb-line lb-head"><span>品牌 / 回款主体</span><span>已核消耗</span><span>占比</span></div>
    {visible.map(group=><details className="lb-group" key={group.brand}>
      <summary className="lb-line">
        <span><IconChevronDown size={15}/><b>{group.brand}</b><small>{group.items.length} 家</small></span>
        <b>{money(group.amount)}</b>
        <span>{percentage(group.amount,total)}</span>
      </summary>
      {group.items.map(r=><div key={r.payer} className="lb-line lb-payer">
        <span>{r.payer}{index===-1&&<small>{r.days} 天</small>}</span>
        <span>{money(r.amount)}</span><span>{percentage(r.amount,total)}</span>
      </div>)}
    </details>)}
    {!visible.length&&<p className="empty">{term?<>未找到匹配品牌。<Button kind="link" onClick={()=>update('')}>清空搜索</Button></>:'所选日期没有已核准的品牌日耗；空白不按零元计算。'}</p>}
    {estimates.size>0&&<details className="lb-estimates">
      <summary>按回款主体名称推算（待核，不计入品牌日耗）</summary>
      <p>同名不代表广告账户归属，不能作为结算依据。只列有准确同名记录的部分，其他账户不分配。</p>
      {[...estimates].sort((a,b)=>b[1]-a[1]).map(([brand, cents])=><div className="lb-estimate" key={brand}><span>{brand}</span><strong>{money(cents)}</strong></div>)}
    </details>}
    <p className="lb-caption">品牌占比按已核品牌合计计算，不叠加账户金额。同日优先用已核 Excel。</p>
  </>
}

export default function LocalBrandSpend({openAccounts}={}) {
  const {data,loading,error,retry}=useRead('/api/local-brand-spend')
  const [selected,select]=useState('')
  if (loading) return <p className="sub" role="status">正在核对品牌日耗…</p>
  if (error) return <p className="sub" role="alert">品牌日耗接口暂不可读取。<Button kind="link" onClick={retry}>重试</Button></p>
  const report=data?.state==='ready'?data:{days:[],totals:[],rows:[]}
  const today=beijingToday()
  const weeks=brandWeeks(report.days,today)
  const week=weeks.find(w=>w[0]===selected)??weeks[0]
  const weekly=forBrandWeek(report,week,today)
  const latestVerified=latestVerifiedBrandDay(report,today)
  const verifiedWeek=latestVerified&&weeks.find(w=>w.includes(latestVerified))
  const account=data?.account_source
  const accountMessage=account&&({
    not_imported:'未导入本机千川账户日报。未导入不代表实际消耗为零。',
    duplicate:'发现两份千川账户日报，来源重复。请核准后保留一份，不自动选用或相加。',
    invalid:'千川账户日报未通过读取或校验；金额暂不可确认。',
    out_of_range:'千川账户日报已取得，但当前报告范围没有账户记录。',
    ready:weekly.accountDaily.some(Boolean)?'':'千川账户日报已同步，但所选周未同步。'
  })[account.state]
  return <section className="panel local-brand" aria-label="千川品牌日耗">
    <div className="lb-title">
      <h2>品牌日耗</h2>
      <label>选择周次 <select value={week[0]} onChange={ev=>select(ev.target.value)} aria-label="选择品牌日耗周次">
        {weeks.map((w,i)=><option key={w[0]} value={w[0]}>{i===0?'本周 · ':i===1?'上周 · ':''}{w[0]} 至 {w.at(-1)}</option>)}
      </select></label>
    </div>
    {accountMessage&&<p role={['duplicate','invalid'].includes(account.state)?'alert':'status'} className={['duplicate','invalid'].includes(account.state)?'lb-week-gap':'lb-caption'}>{accountMessage}{account.state==='ready'&&account.last?' 最新日报：'+account.last+'。':''}</p>}
    {weekly.totals.every(v=>v==null)&&<p role="status" className="lb-week-gap">
      {weekly.accountDaily.some(Boolean)?'有千川账户日报，但没有可确认的品牌归属。':'所选周没有可确认的品牌日耗。'}{latestVerified?' 最近已核品牌日耗：'+latestVerified+'。':''}
      {verifiedWeek&&week[0]!==verifiedWeek[0]&&<Button kind="link" onClick={()=>select(verifiedWeek[0])}>跳到最近有已核品牌的一周</Button>}
    </p>}
    {data?.workbook_state==='invalid'&&<p className="lb-week-gap">品牌 Excel 未通过合计校验。已取得的千川账户金额仍独立保留。</p>}
    <Report key={week[0]} data={weekly} today={today} openAccounts={openAccounts}/>

  </section>
}
