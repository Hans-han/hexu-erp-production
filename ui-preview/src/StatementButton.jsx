import React,{useState} from 'react'
import {api,post,useRead} from './liveApi.js'
import {Button,Drawer,Tag,money} from './ui.jsx'

const url='/api/agency-statements'
const key=args=>url+'?'+new URLSearchParams(args)
const caption={customer:'客户核对版',internal:'内部财务版'}
function Receipt({policy:p,doc,onSubmit,busy}){
  const [amount,set]=useState('')
  const customer=p.layer==='customer', side=customer?'对客':'平台'
  const [yuan,fen='']=amount.split('.')
  const cents=/^\d{1,11}(\.\d{1,2})?$/.test(amount)?Number(yuan)*100+Number(fen.padEnd(2,'0')):null
  const submit=e=>{
    e.preventDefault()
    if(cents===null||busy)return
    const form=new FormData(e.currentTarget)
    onSubmit({kind:customer?'customer_rebate':'rebate',action:'funds',month:doc.statement.month,client:doc.statement.client,
      amount:cents,day:p.period_end,policy_id:p.policy_id,period:p.period,expected_version:p.version,
      statement_hash:doc.digest,reason:form.get('reason'),proof:form.get('proof'),confirmed:true})
  }
  return <details>
    <summary>{p.version?'更正':'登记'}{side}实结</summary>
    <form className="fr-form" onSubmit={submit}>
      <label>实结金额（元）<input required inputMode="decimal" value={amount} onChange={e=>set(e.target.value)}/></label>
      <label>{side}结算凭证索引<input required name="proof" maxLength={160}/></label>
      <label>登记或更正原因<input required name="reason" maxLength={160}/></label>
      <label className="fr-check" key={amount}><input type="checkbox" required/>已核对 {p.policy_id} 的{side}结算凭证和金额 {money(cents)}</label>
      <Button type="submit" disabled={busy||cents===null||cents===p.actual}>提交实结复核</Button>
    </form>
  </details>
}

function Sheet({client,month,write,today}){
  const [revision,choose]=useState('')
  const [busy,wait]=useState(false)
  const [err,fail]=useState('')
  const [notice,say]=useState('')
  const [editing,pause]=useState(false)
  const req=useRead(key({client,month,...(revision?{revision}:{})}),{auto:!revision,paused:busy||editing})
  const doc=req.data,s=doc?.statement
  async function act(work){
    if(busy)return
    wait(true);fail('');say('')
    try{await work()}catch(e){fail(e.message+'。请重新核对版本和记录。')}finally{wait(false)}
  }
  if(req.loading)return <p role="status">正在核对账单…</p>
  if(!s||s.client!==client||s.month!==month||String(doc.revision||'')!==revision)
    return <p role="alert">未能读取所选账单。<Button onClick={req.retry}>重试</Button></p>
  const archive=()=>act(async()=>{
    const stored=await post(url,{client,month,digest:doc.digest,expected_revision:doc.latest_revision})
    const read=await api(key({client,month,revision:stored.revision}))
    if(read.digest!==doc.digest||read.revision!==stored.revision)throw Error('版本核对失败')
    choose(String(stored.revision))
    say('已回读核对存档 V'+stored.revision)
  })
  const receipt=data=>act(async()=>{
    const result=await post('/api/finance-control',data)
    const saved=await api('/api/finance-control?id='+result.pending_approval)
    if(saved.state!=='pending'||saved.payload.kind!==data.kind||saved.payload.policy_id!==data.policy_id||
       saved.payload.period!==data.period||saved.payload.client!==data.client||saved.payload.amount!==data.amount)throw Error('送审回读失败')
    say('已提交 #'+result.pending_approval+'，由另一位财务或管理员复核后计入实结。')
  })
  const download=kind=>act(async()=>{
    const file=await api(key({client,month,revision,download:kind}))
    const binary=Uint8Array.from(atob(file.content),c=>c.charCodeAt(0))
    if(binary[0]!==80||binary[1]!==75||!file.filename.endsWith('.xlsx'))throw Error('文件不完整')
    const a=document.createElement('a')
    a.download=file.filename
    a.href=URL.createObjectURL(new Blob([binary],{type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}))
    a.click()
    setTimeout(()=>URL.revokeObjectURL(a.href),30000)
  })
  const d=s.deposits,a=s.advances
  return <div className="stack" onToggleCapture={e=>pause(!!e.currentTarget.querySelector('details[open] form'))}>
    <div className="row">
      <label>账单版本 <select disabled={busy} value={revision} onChange={e=>{pause(false);choose(e.target.value);say('');fail('')}}>
        <option value="">当前预览</option>
        {doc.history.map(r=><option value={r.revision} key={r.revision}>V{r.revision} · {r.created_at.slice(0,10)}</option>)}
      </select></label>
    </div>
    {notice&&<p role="status">{notice}</p>}
    {err&&<p role="alert">{err}</p>}
    <article className="fr-card">
      <h3>{client} · {s.start} 至 {s.end}</h3>
      <p className="sub">仅汇总 ERP 已登记的账本和有效政策。千川原始消耗另在客户页核对，未入账的日报不会自动转成实结。</p>
      {s.warnings.map(w=><p key={w}><Tag tone="amber">{w}</Tag></p>)}
      <dl>
        <dt>消耗已报 / 应报</dt><dd>{s.spend.posted} / {s.spend.expected} 个账户日</dd>
        <dt>整期消耗</dt><dd>{money(s.spend.amount)}</dd>
        <dt>预存期初 / 到账</dt><dd>{money(d.opening)} / {money(d.receipts)}</dd>
        <dt>抵扣 / 冲正 / 退款</dt><dd>{money(d.applied)} / {money(d.reversed)} / {money(d.refunded)}</dd>
        <dt>期末预存</dt><dd>{money(d.closing)}</dd>
        <dt>期初垫款 / 新增</dt><dd>{money(a.opening)} / {money(a.principal)}</dd>
        <dt>本期净回款</dt><dd>{money(a.repaid)}</dd>
        <dt>期末未回垫款</dt><dd>{money(a.closing)}</dd>
        <dt>平台返点实结</dt><dd>{money(s.rebates.agency.amount)}</dd>
        <dt>对客返点实结</dt><dd>{money(s.rebates.customer.amount)}</dd>
        <dt>返点实结差额</dt><dd><strong>{money(doc.settled_spread?.amount)}</strong></dd>
        <dt>有效试算利润</dt><dd>{money(s.profit)} · {s.included} 份试算</dd>
      </dl>
      <p className="sub">实结差额按结算日归月，用平台实结减去对客实结，尚未扣除运营等其他成本。试算仅供参考。</p>
      {doc.settled_spread?.issues?.length>0&&<p className="sub">差额待核，{doc.settled_spread.issues.join('、')}。</p>}
      {!!s.snapshots?.length&&<details><summary>核对利润试算范围</summary>
        {s.snapshots.map(r=><p key={r.id}>#{r.id} · {r.start} 至 {r.end} · {money(r.profit)} · {r.status}</p>)}
      </details>}
      {!s.rebates.rows.length&&<p>未匹配已登记的结算政策。缺少实结凭证的金额保留为空。</p>}
    </article>
    {s.rebates.rows.map(p=><article key={p.policy_id+p.period} className="fr-card">
      <h3>{p.name} · {p.layer==='customer'?'对客':'平台'} <Tag>{p.status}</Tag></h3>
      <p>{p.policy_id} · {p.period_start} 至 {p.period_end}</p>
      <p>政策预估 {money(p.estimated)} · 实结 {money(p.actual)} · 差额 {money(p.difference)}</p>
      {!revision&&write&&['agency','customer'].includes(p.layer)&&['计入','待实结'].includes(p.status)&&p.period_end<today&&
        <Receipt key={doc.digest} policy={p} doc={doc} onSubmit={receipt} busy={busy}/>}
    </article>)}
    <div className="row">
      {!revision&&write&&<Button kind="primary" onClick={archive} disabled={busy}>按当前版本存档</Button>}
      {revision&&Object.entries(caption).map(([kind,label])=>
        <Button key={kind} disabled={busy} onClick={()=>download(kind)}>下载{label}</Button>)}
    </div>
    <p className="sub">存档保留当时的差异和缺项，不执行关账。客户版隐去平台政策与凭证，内部版请勿外发。</p>
  </div>
}

function Panel({scope,day,session,close}){
  const [month,set]=useState(day.slice(0,7))
  const [client,pick]=useState(scope||'')
  const {data,error,loading,retry}=useRead(url,{auto:true,paused:!!client})
  const clients=data?.clients||[]
  return <Drawer title="客户月度对账单" onClose={close} className="fr-drawer">
    {loading?<p>正在读取客户…</p>:error?<p>客户读取失败。<Button onClick={retry}>重试</Button></p>:
      <div className="stack">
        <div className="row">
          <label>对账客户 <select value={clients.includes(client)?client:''} disabled={!!scope} onChange={e=>pick(e.target.value)}>
            <option value="">请选择客户</option>{clients.filter(c=>!scope||c===scope).map(c=><option key={c}>{c}</option>)}
          </select></label>
          <label>对账月份 <input type="month" min="2000-01" max={data.current} value={month} onChange={e=>set(e.target.value)}/></label>
        </div>
        {(!clients.length||scope&&!clients.includes(scope))&&<p>此范围还没有广告资金台账客户，请先核实客户及原始凭证。</p>}
        {clients.includes(client)&&month&&month<=data.current&&<Sheet key={JSON.stringify([client,month])} {...{client,month}}
          today={session.today} write={session.desk_writes?.includes('/api/collection-desk')}/>}
      </div>}
  </Drawer>
}

export function StatementButton(props){
  const [open,set]=useState(false)
  return <><Button onClick={()=>set(true)}>客户月度对账单</Button>{open&&<Panel {...props} close={()=>set(false)}/>}</>
}
