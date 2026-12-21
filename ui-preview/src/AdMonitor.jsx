import QcMonthlyReview from './QcMonthlyReview.jsx'
import QcCheck from './QcCheck.jsx'
import MonitorBatch from './MonitorBatch.jsx'
import React,{useState} from 'react'
import {Button,Drawer,Tag,Tabs,money} from './ui.jsx'
import {post,useRead} from './liveApi.js'
import {splitColumns,splitWarnings,decimal,filteredRows,nextDay,subtotal,reportCSV,downloadCSV} from './adMonitorRows.js'
import {formatDays,monitorRunway} from './adRunway.js'
import {shift} from './rebateMath.js'
import {prioritizeAccounts} from './adPriority.js'
import AdPriorityButton from './AdPriorityButton.jsx'
import './adMonitor.css'

const endpoint='/api/ad-monitor'
const tabs=[['monitor','余额预警'],['week','上周周报'],['month','上月月报']]
const PAGE=12

function download(rows,summary,day){
  downloadCSV(reportCSV(rows,summary,day),'千川-'+summary.start+'至'+summary.end+'-'+summary.kind+'.csv')
}

function Evidence({item,action,day,cancel,success}){
  const balance=action==='balance'
  const official=!balance&&item.latest.grant_source==='方舟昨日全域'
  const version=balance?item.balance_version:item.split_version
  const [error,fail]=useState('')
  const [busy,wait]=useState(false)
  const [checks,confirm]=useState(false)
  const [values,set]=useState(balance?{balance:'',time:'',reference:''}:{
    grant:official?'':decimal(item.latest.grant_cents),standard:decimal(item.latest.standard_cents),reference:''})
  const field=k=>({value:values[k],onChange:e=>{set({...values,[k]:e.target.value});confirm(false);fail('')}})
  const source=balance?item.balance_reference:item.split_reference
  async function save(e){
    e.preventDefault()
    if(busy)return
    if(!checks)return confirm(true)
    wait(true);fail('')
    try{
      const result=await post(endpoint,{action,account_id:item.account_id,company_id:item.company_id,day,
        version,...values,...(balance?{}:{cost_cents:item.yesterday_cents})})
      if(!result.ok||result.version!==version+1||result.day!==day||result.account_id!==item.account_id)
        throw Error('提交状态不明确，请重新读取后核对。')
      success({day,version:result.version,action,id:item.account_id})
    }catch(e){fail(e.message);confirm(false)}
    finally{wait(false)}
  }
  return <form className="am-evidence" onSubmit={save}>
    <h3>{day} · {balance?'单户余额':'推广明细'}{version>0?' · 修订第 '+version+' 版':''}</h3>
    <p className="sub">{item.name} · {item.account_id}　{item.customer}</p>
    {source&&<p className="sub">上一版依据　{source}</p>}
    <fieldset disabled={busy}>
      {balance?<><label>单户可用余额（元）<input inputMode="decimal" required {...field('balance')}/></label>
        <label>当日实际采集时间（北京）<input type="time" required {...field('time')}/></label></>:
        <>{official?<div>方舟全域赠款<br/>{money(item.latest.grant_cents)}（只读）</div>:
          <label>全域赠款（元）<input inputMode="decimal" placeholder="未知留空" {...field('grant')}/></label>}
          <label>标准推广（元）<input required={official} inputMode="decimal" placeholder={official?'请填报表金额':'未知留空'} {...field('standard')}/></label></>}
      <label>方舟报表或凭证编号<input required maxLength={100} {...field('reference')}/></label>
    </fieldset>
    <small>{balance?'仅登记本账户，勿填共享钱包或客户总余额。':'全域非赠款按全域消耗 '+money(item.yesterday_cents)+' 减赠款计算。留空项将记为未知。'}
      仅供监控及报表，不更新钱包、不回写方舟。</small>
    {checks&&<p>请核对账户、日期和金额。{version>0?'本次修订会替代旧版展示，保留旧版记录。':''}</p>}
    {error&&<p role="alert" className="am-note">{error}</p>}
    <div className="row"><Button type="submit" disabled={busy} kind="primary">{busy?'保存中…':checks?'确认登记':'核对登记'}</Button>
      <Button disabled={busy} onClick={cancel}>取消</Button></div>
  </form>
}

function AccountDetail({row,monitor,report,editable,onCollection,success}){
  const [action,set]=useState('')
  const d=monitor?row.latest:row
  const warning=splitWarnings(row,monitor,report.summary.end)
  return <div className="am-detail">
    <h3>{monitor?report.summary.end+' 当日':'本期'}推广明细</h3>
    {warning&&<p className="am-note">{warning}。已保留全域日耗，未采用这些分项。请按对应日期核对方舟报表。</p>}
    <dl>{splitColumns.map(([key,title])=><div key={key}><dt>{title}</dt>
      <dd>{key.endsWith('_mf')&&d[key]!=null?'¥'+decimal(d[key],5):money(d[key])}</dd></div>)}</dl>
    <p className="sub">标准推广、全域、竞价和商务流水各按原口径核对，请勿相加。全域拆分只用方舟昨日全域明细或经核对的补录。竞价或商务赠款不能替代。</p>
    {monitor&&<>
      {d.grant_source&&<p>全域拆分来源　{d.grant_source}</p>}
      {d.bid_balance_cents!=null&&<p>方舟账户竞价可用　{money(d.bid_balance_cents)}。该字段未确认是否含共享资金，仅作参考，不参与单户预警。</p>}
      {d.monitor_observed_at&&<p className="sub">方舟采集时间　{d.monitor_observed_at.slice(0,19).replace('T',' ')}（北京）</p>}
      <p>{report.summary.end} 消耗 {money(row.yesterday_cents)}　{shift(report.summary.end,-1)} 消耗 {money(row.previous_cents)}　两日预警线 {money(row.threshold_cents)}</p>
      {row.observed_at?<p>余额来源　{row.balance_source} · {row.observed_at}（北京）</p>:<p>缺少当天可核实的单户余额，未使用共享钱包。</p>}
    </>}
    {row.missing.length>0&&<p className="am-note">缺少全域日耗　{row.missing.join('、')}</p>}
    {row.obsolete&&<p className="am-note">原补录依据与最新日报有出入，已暂停采用。请按对应日期重新核对。</p>}
    {(row.changed||row.mismatch)&&<p className="am-note">存在归属变更或商务流水冲突，请按日核对，勿直接归集为单一客户。</p>}
    {action?<Evidence item={row} action={action} day={action==='balance'?report.day:report.summary.end}
      cancel={()=>set('')} success={success}/>:<div className="row">
      {monitor&&editable&&row.editable_balance&&<Button kind="soft" onClick={()=>set('balance')}>登记单户余额</Button>}
      {monitor&&editable&&row.editable_split&&<Button kind="soft" onClick={()=>set('split')}>登记推广明细</Button>}
      {onCollection&&<Button onClick={()=>onCollection(row.account_id,report.summary.end,row.customer)}>核对回款</Button>}
    </div>}
  </div>
}

function Table({rows,monitor,report,editable,onCollection,success}){
  const [opened,open]=useState('')
  const current=report.day===report.today
  const end=report.summary.end, previous=shift(report.summary.end,-1)
  const endTitle=current?'昨日消耗':end.slice(5)+' 消耗'
  const previousTitle=current?'前天':previous.slice(5)
  return <table className="am-table">
    <thead><tr><th>账户 / 客户</th><th>{monitor?endTitle:'全域已报小计'}</th>
      <th>{monitor?'消耗差额':'全域赠款'}</th><th>{monitor?'七日日均':'竞价赠款'}</th>
      <th>{monitor?'单户余额':'标准推广'}</th><th>{monitor?'状态':'全域已报'}</th></tr></thead>
    <tbody>{rows.map(r=>{
      const active=opened===r.account_id
      return <React.Fragment key={r.account_id}><tr className="am-record">
        <td><button type="button" aria-expanded={active} className="am-open" onClick={()=>open(active?'':r.account_id)}>
          <strong>{active?'▾ ':'▸ '}{r.name||'查看账户'}</strong>
          <small>{r.account_id} · {r.changed?'期间归属变更':r.customer}</small>
          {r.mismatch&&<Tag tone="amber">归属冲突</Tag>}
          {splitWarnings(r,monitor,report.summary.end)&&<Tag tone="amber">全域分项异常</Tag>}
        </button></td>
        <td data-label={monitor?endTitle:'全域已报小计'}>{money(monitor?r.yesterday_cents:r.known_cents)}
          {monitor&&<small className="am-reference">{previousTitle} {money(r.previous_cents)}</small>}</td>
        <td data-label={monitor?'消耗差额':'全域赠款'}>{monitor&&r.diff_cents>0?'+':''}{money(monitor?r.diff_cents:r.grant_cents)}</td>
        <td data-label={monitor?'七日日均':'竞价赠款'}>{money(monitor?r.avg_cents:r.bid_grant_cents)}</td>
        <td data-label={monitor?'单户余额':'标准推广'}>{money(monitor?r.balance_cents:r.standard_cents)}
          {monitor&&r.latest.bid_balance_cents!=null&&<small className="am-reference">竞价参考 {money(r.latest.bid_balance_cents)}</small>}</td>
        <td data-label={monitor?'状态':'全域已报'}>{monitor?
          <><Tag tone={r.alert?'red':r.alert===null?'amber':'green'}>{r.status}</Tag>
            <small className="am-reference">可用天数 {formatDays(monitorRunway(r).days)}</small></>:
          <Tag tone={r.missing.length?'amber':'green'}>{r.reported_days}/{report.summary.days} 天</Tag>}</td>
      </tr>
      {active&&<tr><td colSpan={6} className="am-expand"><AccountDetail {...{row:r,monitor,report,editable,onCollection,success}}/></td></tr>}
      </React.Fragment>
    })}</tbody>
  </table>
}

function Results({data,session,client,account,clear,onCollection,retry,saved,changeDay,adPriority,setAdPriority}){
  const [q,query]=useState('')
  const [status,filter]=useState('')
  const [page,go]=useState(0)
  const s=data.summary
  const monitor=s.kind==='monitor'
  const editable=data.editable&&session.desk_writes?.includes(endpoint)
  const all=filteredRows(data.rows,client,account,q,'')
  const filtered=filteredRows(all,'','','',status)
  const rows=monitor&&adPriority?prioritizeAccounts(filtered,r=>({
    spend:r.yesterday_cents, balance:monitorRunway(r).balance
  })):filtered
  const offset=Math.min(page,Math.max(0,Math.ceil(rows.length/PAGE)-1))
  const verified=saved&&data.rows.find(r=>r.account_id===saved.id)?.[saved.action+'_version']===saved.version
  const missing=rows.filter(r=>r.missing.length).length
  const issues=rows.filter(r=>splitWarnings(r,monitor,s.end)).length
  const low=all.filter(r=>r.alert).length
  const unknown=all.filter(r=>r.alert===null).length
  const latest=monitor&&data.latest&&data.latest<s.end
  return <>
    <div className="between">
      <strong>{s.start} 至 {s.end} · {monitor?'前七个自然日':s.kind==='week'?'上周一至周日':'上一自然月'}</strong>
      <Button onClick={retry}>重新读取</Button>
    </div>
    {saved?.action==='batch'&&<p role="status" className="am-positive">{saved.day} · 已回查 {saved.count} 户方舟资料</p>}
    {saved&&saved.action!=='batch'&&<p role="status" className={verified?'am-positive':'am-note'}>{verified?'已核对登记版本':'已提交，请核对当前记录，勿重复提交'} · {saved.day} · {saved.id}</p>}
    {monitor?<p className="sub">消耗差额 = {s.end} 全域 − {shift(s.end,-1)} 全域。单户余额严格低于七日日均的两倍时预警，使用未四舍五入的日均值。缺报、归属异常或今日余额超过 4 小时不判定。</p>:
      <p className="sub">以下合计与导出仅含当前筛选。飞书订阅在周一和每月 1 日按完整授权范围汇总，不带个人筛选。报表按期内出现的账户核对，缺报金额不计为零。</p>}
    {(s.missing_days.length>0||latest)&&<div className="am-note">
      {s.reported_days} / {s.days} 天有日报。{data.latest?'最近已报 '+data.latest+'。':'暂无已结束的日报。'}
      {latest&&<Button kind="link" onClick={()=>changeDay(nextDay(data.latest))}>按最近日报查看</Button>}
      <details><summary>查看缺报日期</summary>{s.missing_days.join('、')}</details>
    </div>}
    <div className="between">
      <div className="row"><Tag tone="green">{client||account?'当前范围':'全部已授权账户'}</Tag> {client} {account}
        {(client||account)&&<Button kind="link" onClick={clear}>查看全部授权账户</Button>}</div>
      {client&&<small>客户视图排除期间变更归属的账户。</small>}
    </div>
    <div className="row am-tools">
      <input type="search" aria-label="筛选监控账户" placeholder="搜索客户、账户名或 ID" value={q} onChange={e=>{query(e.target.value);go(0)}}/>
      {monitor&&<select aria-label="预警筛选" value={status} onChange={e=>{filter(e.target.value);go(0)}}>
        <option value="">全部状态（{all.length}）</option><option value="low">不足两日（{low}）</option>
        <option value="pending">无法判定（{unknown}）</option><option value="ok">未触发（{all.length-low-unknown}）</option>
      </select>}
      {monitor&&<AdPriorityButton active={adPriority} date={s.end} onChange={active=>{go(0);setAdPriority(active)}}/>}
      <Button kind="soft" disabled={!rows.length} onClick={()=>download(rows,s,data.day)}>导出筛选结果</Button>
    </div>
    {monitor&&<QcMonthlyReview upload={editable}/>}
    {monitor&&<QcCheck key={JSON.stringify([q,status])} report={data} rows={rows} editable={editable} refresh={retry}/>}
    {monitor&&editable&&rows.length>0&&<MonitorBatch key={q+':'+status} report={data} rows={rows} refresh={retry}/>}
    {monitor&&rows.length>0&&rows.every(r=>r.alert===null)&&<div role="status" className="am-note">当前范围没有可判定的账户。请核对单户余额、日报覆盖和归属，不能据此判断余额充足。</div>}
    <div className="am-stats">
      <div><small>筛选账户</small><strong>{rows.length} 户</strong></div>
      <div><small>全域已报小计</small><strong>{money(subtotal(rows,'known_cents'))}</strong></div>
      {monitor?<><div><small>{data.day===data.today?'不足两日':'历史不足两日'}</small>
        <strong>{rows.some(r=>r.alert!==null)?rows.filter(r=>r.alert).length+' 户':'无法判定'}</strong></div>
        <div><small>无法判定</small><strong>{rows.filter(r=>r.alert===null).length} 户</strong></div></>:
        <><div><small>完整全域合计</small><strong>{missing?'缺报':money(subtotal(rows,'total_cents'))}</strong></div>
          <div><small>全域缺报账户</small><strong>{missing} 户</strong></div></>}
    </div>
    {issues>0&&<p className="am-note">所选 {issues} 户出现方舟全域分项不一致或不完整。异常分项已排除，点击账户查看具体原因。</p>}
    <p className="sub">点击账户展开推广明细。— 表示缺少已核实的来源。{monitor&&data.day!==data.today?'当前为历史回看，使用观察日的单户快照。':''}</p>
    {!rows.length?<p className="empty">此范围暂无匹配的账户，请调整日期或筛选。</p>:<>
      <Table key={offset+'/'+q+'/'+status} rows={rows.slice(offset*PAGE,(offset+1)*PAGE)} {...{monitor,editable,report:data,onCollection,success:savedChange=>retry(savedChange)}}/>
      <div className="between"><small>第 {offset+1} 页，共 {Math.ceil(rows.length/PAGE)} 页</small>
        <div className="row"><Button disabled={!offset} onClick={()=>go(offset-1)}>上一页</Button>
        <Button disabled={(offset+1)*PAGE>=rows.length} onClick={()=>go(offset+1)}>下一页</Button></div></div>
    </>}
  </>
}

export default function AdMonitor({session,account='',client='',day,close,onCollection,adPriority,setAdPriority}){
  const [kind,choose]=useState('monitor')
  const [scoped,keep]=useState(true)
  const [selected,change]=useState(day||session.today)
  const [saved,note]=useState(null)
  const result=useRead(selected?endpoint+'?'+new URLSearchParams({kind,day:selected}):'')
  const changeDay=d=>{note(null);change(d)}
  const retry=value=>{
    note(value?.action?value:null)
    if(value?.action==='balance'||value?.action==='batch') window.dispatchEvent(new Event('hexu:ad-balance'))
    result.retry()
  }
  return <Drawer title="千川账户监控" subtitle="按千川账户核对 · 北京时间" onClose={close} className="ad-monitor">
    <div className="stack">
      <Tabs options={tabs} value={kind} label="监控与报表" onChange={v=>{note(null);choose(v)}}/>
      <div className="row"><label>观察日 <input type="date" min="2000-01-01" max={session.today}
        value={selected} onChange={e=>changeDay(e.target.value)}/></label>
        {selected!==session.today&&<Button kind="link" onClick={()=>changeDay(session.today)}>回到今天</Button>}
      </div>
      {!selected?<p>请选择观察日。</p>:result.loading?<p role="status">正在核对日报…</p>:
        result.error||!Array.isArray(result.data?.rows)?<div role="alert">{result.error||'暂时无法读取日报'} <Button onClick={result.retry}>重试</Button></div>:
        <Results key={selected+kind+scoped} data={result.data} client={scoped?client:''} account={scoped?account:''} clear={()=>keep(false)}
          {...{session,onCollection,retry,saved,changeDay,adPriority,setAdPriority}}/>}
    </div>
  </Drawer>
}
