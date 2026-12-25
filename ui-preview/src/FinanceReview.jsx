import React,{useState} from 'react'
import {Button,Drawer,Tag,Tabs,money} from './ui.jsx'
import {api,post,useRead} from './liveApi.js'
import './financeReview.css'

const path='/api/finance-control'
const title='财务审批与月结'
const labels={
  '/api/sales-desk':'销售应收与退回','/api/collection-desk':'应收与回款','/api/credit':'客户授信',
  '/api/ads/advances':'垫款','/api/ads/repayments':'垫款回收','/api/ads/deposits':'客户预存',
  '/api/ads/deposit-applications':'预存抵扣','/api/ads/deposit-adjustments':'预存调整',
  '/api/trade/payments':'收付款','/api/trade/refunds':'退款','/api/trade/retail-price':'补录售价',
  '/api/trade/dispatch-reversals':'发货冲销','/api/ads/confirmations':'返点确认',
  '/api/reconcile/post-review':'千川日耗过账','/api/jobs/import':'批量导入'
}
const actions={receivable:'核定应收',receipt_return:'退回收款凭证',verify:'确认吉客云应收',
  recheck:'跨月应收复核',collect:'收款核销',split:'千川回款分账'}
const fields={
  client:'客户',brand:'品牌',order_no:'订单号',sku:'SKU',origin:'来源',bill:'应收单',company:'收款主体',
  available:'原流水剩余可退',amount:'本次金额',net:'销售净额',received:'已净收',balance:'未收余额',days:'账期（天）',issued:'起算日',
  ref:'流水或单号',original:'原收款流水',payer:'付款方',payee:'收款方',paid_on:'凭证日期',review_day:'复核日',
  source_id:'平台主体编号',expected_version:'制单时版本',policy_id:'政策编号',period:'政策期间',month:'账月',_funds_proof:'凭证索引',evidence:'凭证依据',note:'说明',reason:'事由',owner:'负责人',account_id:'广告账户',
  advance_ref:'垫款单号',date:'业务日',due:'到期日',received_on:'到账日',effective_on:'生效日',
  limit_cents:'授信额度',applied_on:'抵扣日',deposit_ref:'预存单号',target_type:'抵扣类型',target_ref:'抵扣对象',
  target:'抵扣对象',controller:'实控方',instruction:'分配依据',advertiser_id:'投放账户',day:'业务日期',
  cost_cents:'全域消耗',eligible_cents:'可计消耗',kind:'类别',text:'导入明细',account:'账户',company_id:'公司编号'
}
const currency=new Set(['available','amount','net','received','balance','limit_cents','cost_cents','eligible_cents'])
const stamp=raw=>new Date(raw.replace(' ','T')+'Z').toLocaleString('zh-CN',{timeZone:'Asia/Shanghai',hour12:false})
const kinds={rebate:'平台返点实结',customer_rebate:'对客返点实结',advance:'垫款',repay:'垫款回款',deposit:'客户预存',apply:'预存抵垫款',credit:'授信'}
function display(key,v){
  if(['kind','target_type'].includes(key)&&Object.hasOwn(kinds,v))return kinds[v]
  if(currency.has(key)&&Number.isSafeInteger(v))return money(v)
  return typeof v==='object'?JSON.stringify(v):String(v)
}
const monthEnd=month=>new Date(Date.UTC(+month.slice(0,4),+month.slice(5),0)).toISOString().slice(0,10)

function Payload({value}){
  const context=value._desk_context||{}
  const data={...context,...value}
  return <>
    {value.action==='receipt_return'&&<p>付款方为我方收款主体，收款方为原付款主体。请核对资金已按原路退回。</p>}
    {actions[value.action]&&<h3>{actions[value.action]}</h3>}
    <dl>{Object.entries(data).map(([key,v])=>
      ['_source_version','statement_hash','_actor','_desk_context','action','version','confirmed','item','line_id','lines'].includes(key)||v==null||v===''?null:
        <React.Fragment key={key}><dt>{fields[key]||key}</dt><dd>{display(key,v)}</dd></React.Fragment>)}
    </dl>
    {Array.isArray(data.lines)&&data.lines.map((line,i)=><p key={i}>{line.client} · {line.account} · {money(line.amount)}</p>)}
    {data.action==='recheck'&&<p>仅核实记录所示复核日的余额，过期需驳回重提。</p>}
    <p className="sub">审批只更新 ERP 台账，不发起转账、退款或外部写入。</p>
  </>
}

function Confirm({busy,submit,decision=false,label,button,gaps=false}){
  return <form className="fr-form" onSubmit={event=>{
    event.preventDefault()
    const form=new FormData(event.currentTarget)
    const reason=String(form.get('reason')).trim()
    if(reason)submit({reason,...(decision?{action:form.get('decision')}:{}),...(gaps?{accept_gaps:true}:{})})
  }}>
    {decision&&<label>审批意见<select name="decision" required disabled={busy} defaultValue="">
      <option disabled value="">请选择</option><option value="approve">通过并入账</option><option value="reject">驳回重提</option></select></label>}
    <label>操作原因<input name="reason" required pattern=".*\S.*" maxLength={200} disabled={busy} placeholder="请填写实际核对依据或驳回原因"/></label>
    {gaps&&<label className="fr-check"><input type="checkbox" required disabled={busy}/>已核实缺报日期，了解关账后不能补录。</label>}
    <label className="fr-check"><input type="checkbox" required disabled={busy}/>{label}</label>
    <Button type="submit" kind="primary" disabled={busy}>{busy?'正在核验…':button}</Button>
  </form>
}

function Detail({row,canWrite,session,busy,act,reload}){
  const req=useRead(path+'?id='+row.id)
  if(req.error)return <p role="alert">{req.error}<Button onClick={req.retry}>重试</Button></p>
  if(!req.data)return <p role="status">正在核对申请…</p>
  if(req.data.state!==row.state||req.data.version!==row.version)return <p role="alert">审批状态已变化。<Button onClick={reload}>查看最新列表</Button></p>
  const mine=session.username===row.maker
  return <>
    <Payload value={req.data.payload}/>
    {row.state==='pending'&&(
      mine?<p>这是你提交的申请，须由另一位有权限的员工复核。</p>:
        canWrite?<Confirm busy={busy} decision label="已核对上述单据、金额和操作意见" button="确认审批"
          submit={form=>act({...form,id:row.id,version:row.version})}/>:<p>当前岗位仅可查阅。</p>)}
  </>
}

function Queue({rows,history,selected,select,...rest}){
  return <>
    {history&&<p className="sub">最近 50 条记录 · 北京时间</p>}
    {!rows.length&&<p>{history?'尚无审批记录。':'暂无待审批申请。'}</p>}
    {rows.map(row=><article className="fr-card" key={row.id}>
      <div className="between">
        <strong>#{row.id} · {labels[row.path]||row.path}</strong>
        <Button kind="soft" aria-expanded={selected===row.id} disabled={rest.busy}
          onClick={()=>select(selected===row.id?null:row.id)}>{selected===row.id?'收起':'核对明细'}</Button>
      </div>
      <p>{row.maker} · 提交于 {stamp(row.created)}</p>
      {history&&<p><Tag tone={row.state==='approved'?'green':'amber'}>{row.state==='approved'?'已通过':'已驳回'}</Tag> {row.checker} · {stamp(row.checked)} · {row.reason}</p>}
      {selected===row.id&&<Detail row={row} {...rest}/>}
    </article>)}
  </>
}

function Month({data,admin,busy,act}){
  const latest=new Date(Date.parse(data.today.slice(0,7)+'-01T00:00:00Z')-86400000).toISOString().slice(0,7)
  const [month,select]=useState(latest)
  const [reading,wait]=useState(false)
  const [error,fail]=useState('')
  const [result,show]=useState(null)
  const locked=month<=data.closed_through.slice(0,7)
  const check=async event=>{
    event.preventDefault()
    fail('');show(null);wait(true)
    try{show(await api(path+'?through='+monthEnd(month)))}catch(e){fail(e.message)}finally{wait(false)}
  }
  const p=result?.preflight,d=p?.desk
  const blocked=p&&(result.pending.length>0||p.pending_review.length>0||d?.blocked)
  return <>
    <p>按北京自然月检查 ERP 已入账记录。首次关闭会锁定所选月末及此前全部期间。未同步至 ERP 的外部流水须另行核对。</p>
    <form className="row" onSubmit={check}>
      <label>关账截至月 <input required disabled={busy||reading} type="month" min="2000-01" max={latest} value={month}
        onChange={e=>{select(e.target.value);show(null);fail('')}}/></label>
      <Button type="submit" disabled={busy||reading||locked||!/^\d{4}-(0[1-9]|1[012])$/.test(month)||month>latest}>{reading?'检查中…':'检查月结'}</Button>
    </form>
    {locked&&month&&<p>该月已关账。</p>}
    {error&&<p role="alert">{error}</p>}
    {p&&<article className="fr-card">
      <h3>截至 {p.through} <Tag tone={blocked?'red':p.missing_days?'amber':'green'}>{blocked?'需先处理':p.missing_days?'有缺报':'已检查'}</Tag></h3>
      <dl>
        <dt>全账套待审批</dt><dd>{result.pending.length} 单</dd>
        {d&&<>
          <dt>销售记录</dt><dd>{d.lines} 行 · 其中 {d.blocked_sales} 行需复核</dd>
          <dt>未核对整票</dt><dd>{d.unverified_invoices} 张</dd>
          <dt>跨期调整待处理</dt><dd>{d.pending_adjustments} 行</dd>
          <dt>应收与凭证</dt><dd>吉客云核定 {d.verified} 笔 · 收退及分账凭证 {d.proofs} 笔</dd>
          <dt>广告资金与授信</dt><dd>{d.funds} 条台账记录</dd>
        </>}
        <dt>广告台账</dt><dd>{p.account_count} 户 · {p.missing_days} 个账户日缺报</dd>
        <dt>千川日耗待复核</dt><dd>{p.pending_review.length} 条</dd>
      </dl>
      {d?.issues.map((r,i)=><p key={i}>{r.order} {r.sku} · {r.reason}</p>)}
      {p.pending_review.length>0&&<details><summary>待复核日耗</summary>{p.pending_review.map(r=><p key={r.advertiser_id+r.day}>{r.day} · {r.advertiser_id} · 平台 {money(r.cost_cents)} · 台账 {money(r.ledger_cents)}</p>)}</details>}
      {p.closed_review.length>0&&<p>另有 {p.closed_review.length} 条既往已关闭期间差异，请单独核对。</p>}
      {p.missing_days>0&&<details><summary>缺报不代表零消耗，查看缺报账户</summary>{p.missing_accounts.map(a=><p key={a.account_id}>{a.client} · {a.account_id} · 自 {a.first_missing} 起共缺 {a.missing_days} 天</p>)}</details>}
      {blocked?<p role="alert">请先处理待审批和未完成的复核，再检查月结。</p>:!admin?<p>仅管理员可关账。</p>:
       <Confirm busy={busy} gaps={!!p.missing_days} label={'已核对完整性，确认关账至 '+p.through+'，关闭后不能回退。'} button="确认关账"
         submit={form=>act({...form,action:'close',through:p.through,preflight_hash:p.preflight_hash})}/>}
    </article>}
  </>
}

function Panel({session,close}){
  const [tab,pick]=useState('pending')
  const [busy,wait]=useState(false)
  const [selected,select]=useState(null)
  const request=useRead(path,{auto:true,paused:busy||selected!==null||tab==='month'||tab==='enable'})
  const {data}=request
  const [notice,inform]=useState('')
  const [error,fail]=useState('')
  const canWrite=session.desk_writes?.includes('/api/collection-desk')
  const admin=canWrite&&session.role==='admin'
  const act=async body=>{
    if(busy||!canWrite)return
    wait(true);inform('');fail('')
    try{
      await post(path,body)
      // Never treat POST acceptance as proof that the decision persisted.
      const saved=await api(body.id?path+'?id='+body.id:path)
      const expected=body.action==='approve'?'approved':'rejected'
      if(body.id?saved.state!==expected||saved.version!==body.version:
          body.action==='enable'?!saved.dual:saved.closed_through!==body.through)throw Error('回读结果不一致，请核对审批历史。')
      if(body.action==='enable')pick('pending')
      inform(body.id?'#'+body.id+(expected==='approved'?' 已通过，已回读确认。':' 已驳回，未入账。'):
        body.action==='enable'?'已开启双人审批。':'已关账至 '+saved.closed_through)
      window.dispatchEvent(new Event('hexu:receivables'))
    }catch(e){fail(e.message+'。请重新核对当前状态，避免重复提交。')}
    finally{wait(false);select(null);request.retry()}
  }
  return <Drawer title={title} className="fr-drawer" subtitle="本账套全部客户 · 北京时间" onClose={()=>{if(!busy)close()}}>
    <div className="stack">
      {notice&&<p role="status">{notice}</p>}
      {error&&<p role="alert">{error}</p>}
      {request.error&&<p role="alert">{request.error} <Button onClick={request.retry}>重试</Button></p>}
      {request.loading&&<p role="status">正在核对财务设置…</p>}
      {data&&<>
        <div className="between"><span>双人审批 <Tag tone={data.dual?'green':'gray'}>{data.dual?'已开启':'未开启'}</Tag> · {data.closed_through?'已关账至 '+data.closed_through:'尚未关账'}</span></div>
        <Tabs label="审批与月结" value={tab} onChange={v=>{if(!busy){select(null);pick(v);inform('');fail('')}}} options={[
          ['pending','待审批 '+data.pending.length],['history','审批记录'],['month','月结检查'],...(!data.dual&&admin?[['enable','开启双人审批']]:[])]}/>
        {tab==='month'?<Month {...{data,admin,busy,act}}/>:
          tab==='enable'&&!data.dual&&admin?<article className="fr-card">
            <p>开启后，核定应收、收款核销、凭证退回及受控资金业务须由另一位有权限的员工复核。千川分账须由另一位管理员复核。此设置影响整个账套，不能从这里关闭。</p>
            <Confirm busy={busy} label="已确认有另一位可复核的个人账号" button="确认开启双人审批" submit={form=>act({...form,action:'enable'})}/>
          </article>:<Queue key={tab} reload={()=>{select(null);request.retry()}} selected={selected} select={select} rows={tab==='history'?data.history:data.pending} history={tab==='history'} {...{canWrite,session,busy,act}}/>}
      </>}
    </div>
  </Drawer>
}

export function FinanceReview({session}){
  const [open,setOpen]=useState(false)
  return <><Button onClick={()=>setOpen(true)}>{title}</Button>{open&&<Panel session={session} close={()=>setOpen(false)}/>}</>
}
