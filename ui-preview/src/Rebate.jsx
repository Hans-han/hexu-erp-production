import React, {useEffect,useState} from 'react'
import {IconCalendarEvent, IconChevronDown, IconInfoCircle} from '@tabler/icons-react'
import {Button, Close, Modal, Tag, money, shortDate} from './ui.jsx'
import {defaults,period as report} from './reporting.js'
import {manualTrial, FIRST_DAY, LAST_DAY, shift} from './model.js'
import {useRead} from './liveApi.js'
import {product} from './contractTerms.js'
import './rebate.css'

const period = (a,b) => shortDate(a)+' – '+shortDate(b)
const labels = {refStart:'参照期开始',refEnd:'参照期结束',start:'激励期开始',end:'激励期结束'}

function RangeDialog({initial,day,onClose,apply}) {
  const [dates,change] = useState(initial)
  const {start,end,refStart,refEnd}=dates
  const error = Object.values(dates).some(d=>!d || d<FIRST_DAY || d>LAST_DAY)
    ? '请选择 '+FIRST_DAY+' 至 '+LAST_DAY+' 内的日期。'
    : start>end || refStart>refEnd ? '结束日期不能早于开始日期。'
    : refEnd>=start ? '参照期应在激励期之前，两个周期不能重叠。' : ''
  return <Modal title="调整核算周期" onClose={onClose} className="rb-modal">
    <form className="panel-body" onSubmit={e=>{e.preventDefault(); if(!error)apply(dates)}}>
      <div className="between"><h2>调整核算周期</h2><Close onClick={onClose}/></div>
      <div className="rb-inputs">{Object.entries(labels).map(([key,label])=>
        <label key={key}>{label}<input type="date" value={dates[key]} min={FIRST_DAY} max={LAST_DAY}
          required onChange={e=>change({...dates,[key]:e.target.value})}/></label>)}</div>
      <p className={error?'rb-warn':'sub'} role="status">{error || '按自然日计算，包含起止日。修改后会同步更新截止日期。'}</p>
      <div className="between rb-actions">
        <Button kind="link" onClick={()=>change(defaults(day<shift(FIRST_DAY,13)?shift(FIRST_DAY,13):day))}>恢复两周对比</Button>
        <div className="row"><Button onClick={onClose}>取消</Button><Button type="submit" disabled={!!error} kind="primary">应用周期</Button></div>
      </div>
    </form>
  </Modal>
}

export function Rebate({ids,day,setDay,pct:override,setPct,range,setRange,contractClient}) {
  const [editing,setEditing]=useState(false)
  const selected=range || defaults(day)
  const {start,end,refStart,refEnd}=selected
  const basis=report(ids,day,selected)
  const path=contractClient&&!basis.missing&&!basis.dailyOwnership?'/api/rebate-contracts?'+new URLSearchParams({
    client:contractClient.name,company_id:contractClient.id,product,accounts:ids.join(','),start,end}):''
  const terms=useRead(path,{auto:true,paused:editing})
  useEffect(()=>{
    if(!path)return
    window.addEventListener('hexu:contract-change',terms.retry)
    return ()=>window.removeEventListener('hexu:contract-change',terms.retry)
  },[path,terms.retry])
  const bps=terms.data?.customer_bps
  const matched=terms.data?.matched===true&&Number.isInteger(bps)&&bps>=0&&bps<=10000&&!!terms.data.source
  const source=!path?'':terms.loading?'正在核对合同…':matched?terms.data.source:
    terms.data?.issue||'未能读取合同，请重新核对。'
  const pct=override??(matched?(bps/100).toFixed(2):'')
  const auto=pct===''?basis:report(ids,day,selected,pct)
  const [manual, choose] = useState(null)
  const scope = JSON.stringify([ids, day, selected])
  const custom = manual !== null && manual.scope === scope
  const toYuan = (cents) => cents == null ? '' : (cents / 100).toFixed(2)
  const enterManual = () =>
    choose({
      scope,
      now: toYuan(auto.total),
      prior: toYuan(auto.refTotal),
      pct,
    })
  const activePct = custom ? manual.pct : pct
  const r = custom
    ? manualTrial(manual.now, manual.prior, auto.days, auto.refDays, activePct)
    : auto
  const changePct = (next) => {
    if (custom) choose((m) => (m && m.scope === scope ? { ...m, pct: next } : m))
    else setPct(next)
  }
  const delta=r.growth==null?null:r.growth.toFixed(2)+'%'
  const warn=r.invalidPct
  const lines=[
    ['参照期',period(refStart,refEnd),r.refDays,r.refTotal,r.refAvg],
    ['激励期',period(start,end),r.days,r.total,r.avg],
  ]
  return <section className="panel rb" aria-label="返点试算">
    <div className="panel-head">
      <div className="row"><Tag tone="green">2026 年算法</Tag><small>试算不入账</small>{!custom&&<Button kind="link" onClick={enterManual}>手动试算</Button>}</div>
      <div className="row"><small>{range?'自选周期':'近 7 天对比前 7 天'}</small>
        {range&&<Button kind="link" onClick={()=>{setRange(null);choose(null)}}>恢复近 7 天</Button>}
        <Button onClick={()=>setEditing(true)}><IconCalendarEvent size={16}/>调整周期</Button>
      </div>
    </div>
    <div className="rb-body">
      {custom&&<div className="manual-block"><div className="between"><b>手动试算 · 仅本次有效</b><Button kind="link" onClick={()=>choose(null)}>恢复自动核算</Button></div>
       <div className="rb-inputs">{[['prior','参照期'],['now','激励期']].map(([k,l])=><label key={k}>{l}总消耗（元）<input type="text" inputMode="decimal" placeholder="输入金额" maxLength={16} value={manual[k]} onChange={e=>choose({...manual,[k]:e.target.value})}/></label>)}</div>
       <small>本次修改的消耗和扣点只用于试算。调整周期、切换账户或离开本页会恢复原值。</small></div>}
      {r.dailyOwnership&&!r.missing&&<p className="sub">按每日实际归属的账户计算，仅含增速和增量。素材返点与对客扣点未自动计入。</p>}
      {path&&!custom&&<div className="row">
        <small role="status" className={matched?'':'rb-warn'}>
          {override!=null?(override===''?'已清除扣点 · ':'手填试算 · '):''}{source}
          {matched?' · '+(bps/100).toFixed(2)+'%':''}
        </small>
        {matched&&override!=null&&<Button kind="link" onClick={()=>setPct(undefined)}>恢复合同费率</Button>}
        {terms.error&&<Button kind="link" onClick={terms.retry}>重试</Button>}
      </div>}
      <div className="rb-result">
        <div className="rb-total">
          <span>平台返点合计</span>
          <strong>{r.missing?(custom?'请检查金额':'未取得'):r.zeroBase?'两种试算':money(r.bonus)}</strong>
          <small>{r.missing?'缺报不补零':r.zeroBase?'参照期消耗为零':'增速返点与增量返点之和'}</small>
        </div>
        <div className="rb-field">
          <label htmlFor="rb-pct">对客扣点<span>（选填）</span></label>
          <div className="row">
            <div className="rb-pct"><input id="rb-pct" type="text" inputMode="decimal" placeholder="如 0.5" maxLength="14"
              aria-invalid={warn} value={activePct ?? ''} onChange={e=>changePct(e.target.value)}/><span>%</span></div>
            {activePct!=='' && activePct!=null && <Button kind="link" aria-label="清除扣点" onClick={()=>changePct('')}>清除</Button>}
          </div>
          <small className={warn?'rb-warn':''}>{warn?'请输入 0 到 100 之间的百分数':r.deduction==null?'按激励期消耗计算':'返给客户 '+money(r.deduction)}</small>
        </div>
        <div className="rb-profit" aria-live="polite">
          <span>扣点后试算利润</span>
          <strong>{money(r.profit)}</strong>
          <small>{r.missing?(custom?'请补全金额':'请调整核算周期'):r.zeroBase?'见下方并列试算':r.deduction==null?'未扣对客返点':'平台返点扣除对客返点'}</small>
        </div>
      </div>
      {r.missing&&custom&&<p className="rb-alert">请填写两期非负金额，最多 10 位整数和 2 位小数。</p>}
      {r.missing && !custom && <div className="rb-alert" role="status">{r.missingReason||'当前周期缺少日报，未按零消耗处理。'}
        <Button kind="link" onClick={()=>{setDay(LAST_DAY);setRange(null)}}>使用最近 14 天</Button>
      </div>}
      {r.zeroBase && <div className="rb-scenarios">
        <p className="rb-warn">参照期为零，增速没有计算基数。两种方案均按七折试算，扣点照常扣除。</p>
        <div className="rb-compare">{r.scenarios.map((s,i)=><div key={i}>
          <h3>{i?'计满增速奖励':'不计增速奖励'}</h3>
          <p>平台返点 <strong>{money(s.bonus)}</strong></p>
          <small>增速 {money(s.growthBonus)} · 增量 {money(s.incrementBonus)}</small>
          <p>试算利润 <strong>{money(s.profit)}</strong></p>
        </div>)}</div>
      </div>}
      {!r.missing && !r.zeroBase && <div>
        <div className="rb-line"><div>增速返点<small>日均增速 {delta}，实际奖励率 {Math.max(0,Math.min(1,r.growth/15)).toFixed(4)}%</small></div><strong>{money(r.growthBonus)}</strong></div>
        <div className="rb-line"><div>增量返点<small>日均消耗差额 × {r.days} 天 × 1.5%，负增量按零计</small></div><strong>{money(r.incrementBonus)}</strong></div>
      </div>}
      <div className="rb-compare">{lines.map(([label,date,n,amount,avg])=>
        <div key={label}><div className="between"><b>{label} · {n} 天</b><small>{date}</small></div>
          <div className="between"><span>消耗 <b>{money(amount)}</b></span><small>日均 {money(avg)}</small></div>
        </div>)}</div>
      <details className="rb-rules">
        <summary><IconInfoCircle size={16}/>查看计算规则<IconChevronDown size={15}/></summary>
        <p>按所选账户合并消耗后，分别计算两个周期的日均消耗。各项奖励独立四舍五入到分。</p>
        <p>增速返点 = 激励期总消耗 × 1% × 达成比例。达成比例按日均增速 ÷ 15% 计算，最低为零，最高为 100%。</p>
        <p>增量返点 = 两期日均消耗的正差额 × 激励期天数 × 1.5%。不含素材返点。</p>
        <p>对客返点 = 激励期总消耗 × 对客扣点。未填扣点时只显示平台奖励，明确填写 0 时不扣减。</p>
      </details>
    </div>
    {editing && <RangeDialog initial={selected} day={day} onClose={()=>setEditing(false)} apply={value=>{
      setDay(value.end);setRange(value.start===shift(value.end,-6)&&value.refStart===shift(value.end,-13)&&value.refEnd===shift(value.end,-7)?null:value);choose(null);setEditing(false)
    }}/>}
  </section>
}
