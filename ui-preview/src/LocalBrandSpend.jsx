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

function Report({data, today}) {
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
  const accountDays=evidence.filter(item=>item?.source==='account')
  const estimates=new Map()
  for (const [i, ev] of evidence.entries()) {
    if (!ev?.estimates || (index>=0 && index!==i)) continue
    for (const [brand,cents] of Object.entries(ev.estimates)) estimates.set(brand,(estimates.get(brand)||0)+cents)
  }
  return <>
    {showingAccounts&&<section className="lb-account-card" aria-label="千川账户实际日耗">
      <div className="lb-account-summary">
       <div><small>{missingCount?'千川账户已知消耗小计':'千川账户已报消耗'}</small><strong>{shownMoney(adAmount)}</strong>
        <span>{index===-1?seenDays+' / '+days.length+' 天有金额':days[index]}{index>=0&&days[index]===today&&' · 今日未结'}</span></div>
       <div><small>账户 ID 归属待核金额</small><strong>{shownMoney(accountUnassigned)}</strong>
        <span>{mappedCount} / {accountCount} 条账户日报有已核品牌绑定</span></div>
      </div>
      <p>以上按千川账户原始日报独立展示。待核金额是账户已报消耗的一部分，不是额外费用；账户金额也不与下面的已核品牌金额相加。{missingCount?missingCount+' 条缺金额，未按零处理。':''}{accountScope.some(r=>r.mismatches)?'存在账户回款主体变更或重叠绑定，相关金额待核。':''}{accountScope.some(r=>r.outside_term)?'部分账户不在已核归属有效期内。':''}{accountScope.some(r=>r.mapping_state==='legacy_unverified')?'旧绑定缺生效日期与凭据，不能计为已核品牌。':''}{accountScope.some(r=>r.mapping_state==='invalid')?'账户归属文件未通过校验。':''}{index===-1&&accountDaily[days.indexOf(today)]&&'含今日未结快照，最终金额以日结为准。'}</p>
    </section>}
    <div className="lb-metrics">
      <div aria-live="polite">
        <small>{label}</small>
        <strong>{shownMoney(total)}</strong>
        <span>{index===-1?'点击日期查看当天明细':
          <Button kind="link" onClick={()=>select(-1)}>查看全部已报日期</Button>}</span>
      </div>
      <div className="lb-chart" aria-label={showingAccounts?"按日期查看千川账户日耗":"按日期筛选品牌日耗"}>
        {days.map((day,i)=>{
          const amount=chartValues[i]
          const status=day>today?'未到日期':amount==null?(showingAccounts?'暂无账户金额':'暂无已核品牌数据'):money(amount)
          const source=showingAccounts?(amount!=null?(day===today?'今日未结':accountDaily[i]?.unknown?'千川小计':'千川账户'):''):evidence[i]?.source==='excel'?'Excel 已核':evidence[i]?.mapped?'账户 ID 已核':''
          return <button type="button" key={day} data-missing={amount==null} aria-pressed={index===i}
            title={day+' · '+status} aria-label={day+' · '+status} onClick={()=>select(i===index?-1:i)}>
            {amount!=null?<i style={{height:Math.max(1,Math.round(amount/max*54))+'px'}}/>:<em>—</em>}
            <span>{stamp(day)}</span>{source&&<small>{source}</small>}
          </button>
        })}
      </div>
    </div>
    <div className="lb-tools">
      <span>{groups.length} 个品牌 · {rows.length} 个主体记录</span>
      <label><IconSearch size={16}/><input type="search" value={query} onChange={e=>update(e.target.value)}
        aria-label="查找品牌或回款主体" placeholder="查找品牌或回款主体"/></label>
    </div>
    <div className="lb-line lb-head"><span>品牌 / 回款主体</span><span>已报消耗</span><span>占比</span></div>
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
    {accountDays.length>0&&<p className="lb-caption">千川账户快照已到货，但品牌归属不一定已核。未核金额不进入上方合计。{accountDays.some(x=>x.accounts>x.mapped)&&'部分账户尚无已核的品牌映射。'}</p>}
    {estimates.size>0&&<details className="lb-estimates">
      <summary>按回款主体名称推算（待核，不计入品牌日耗）</summary>
      <p>同名不代表广告账户归属，不能作为结算依据。只列有准确同名记录的部分，其他账户不分配。</p>
      {[...estimates].sort((a,b)=>b[1]-a[1]).map(([brand, cents])=><div className="lb-estimate" key={brand}><span>{brand}</span><strong>{money(cents)}</strong></div>)}
    </details>}
    <p className="lb-caption">占比仅按所选日期已核品牌金额计算。同一天优先用已校验的 Excel 原表，不重复计入账户快照。</p>
  </>
}

export default function LocalBrandSpend() {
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
    ready:weekly.accountDaily.some(Boolean)?'千川账户日报已取得。':'千川账户日报已取得，但所选周未报。'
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
    <Report key={week[0]} data={weekly} today={today}/>
    <p className="lb-caption">{report.days.length?'最新来源记录日期：'+report.days.at(-1)+'（不代表所有账户及品牌已核）。':'本机尚未导入品牌日耗。'}</p>
  </section>
}
