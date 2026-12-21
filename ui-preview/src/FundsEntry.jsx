import React,{useEffect,useState} from 'react'
import {api,post} from './liveApi.js'
import {Button,Tag,money} from './ui.jsx'

const endpoint='/api/finance-control'
const kinds={advance:'垫款',repay:'垫款回款',deposit:'客户预存',apply:'预存抵垫款',credit:'授信'}
const refs={advance:'垫款单号',repay:'银行流水号',deposit:'银行流水号',apply:'分配单号'}

function Form({clients,day,scope,today,through,done}){
  const [kind,choose]=useState('advance')
  const [form,set]=useState({day,client:scope})
  const [busy,wait]=useState(false)
  const [error,warn]=useState('')
  const [confirm,check]=useState(false)
  const active=clients.find(c=>c.client===form.client)
  function change(key,value){
    check(false)
    warn('')
    set(f=>key==='client'?{day:f.day,client:value}:{...f,[key]:value})
  }
  function field(key,label,props={}){
    return <label>{label}<input maxLength={160} {...props} required value={form[key]||''} onChange={e=>change(key,e.target.value)}/></label>
  }
  const valid=/^\d{1,11}(\.\d{1,2})?$/.test(form.amount||'')
  const [yuan,fen='']=(form.amount||'').split('.')
  const amount=valid?Number(yuan)*100+Number(fen.padEnd(2,'0')):null
  async function submit(e){
    e.preventDefault()
    if(!active||!confirm||busy||!valid)return
    wait(true)
    try{
      const result=await post(endpoint,{...form,amount,action:'funds',kind,confirmed:true,
        ...(kind==='credit'?{expected_version:active.version}:{})})
      if(!Number.isSafeInteger(result?.pending_approval))throw Error('请核对审批队列，避免重复提交')
      done(result.pending_approval)
    }catch(err){warn(err.message);check(false);wait(false)}
  }
  return <form onSubmit={submit} className="hx-funds">
    <fieldset disabled={busy}>
      <label>资金用途<select value={kind} onChange={e=>{choose(e.target.value);change('client',form.client)}}>
        {Object.entries(kinds).map(([k,v])=><option value={k} key={k}>{v}</option>)}
      </select></label>
      <label>入账客户<select required value={active?.client||''} onChange={e=>change('client',e.target.value)} disabled={!!scope}>
        <option value="">请选择客户</option>
        {clients.filter(c=>!scope||c.client===scope).map(c=><option key={c.client}>{c.client}</option>)}
      </select></label>
      {field('day',kind==='credit'?'授信生效日':'业务日期',{type:'date',max:today})}
      {field('amount',kind==='credit'?'授信额度（元）':'本次金额（元）',{inputMode:'decimal',placeholder:'精确到分'})}
      {refs[kind]&&field('ref',refs[kind])}
      {kind==='credit'&&field('reason','授信依据')}
      {kind==='advance'&&field('due','约定到期日',{type:'date',min:form.day})}
      {kind==='advance'&&field('owner','跟进人')}
      {kind==='repay'&&field('advance_ref','对应垫款单号')}
      {kind==='apply'&&field('target','抵扣的垫款单号')}
      {kind==='apply'&&field('deposit_ref','原预存流水号')}
      {['advance','deposit'].includes(kind)&&!!active?.accounts.length&&<label>指定广告账户<select value={form.account_id||''} onChange={e=>change('account_id',e.target.value)}>
        <option value="">不指定账户</option>
        {active.accounts.map(a=><option key={a}>{a}</option>)}
      </select></label>}
      {field('proof','凭证索引',{placeholder:'回单或审批文件编号'})}
    </fieldset>
    {active?.source_id&&<p className="sub">客户来自已核实的千川报表，复核通过后同时建立客户档案。不会创建广告账户。</p>}
    {scope&&!active&&<p role="alert">当前客户尚未建档，请核实主体或清除客户范围。</p>}
    {form.day<=through&&<p role="alert">已关账至 {through}，请选择开放账期。</p>}
    {form.amount&&!valid&&<p role="alert">请填写最多两位小数的非负金额。</p>}
    <div className="row">
      <label className="row"><input type="checkbox" checked={confirm} disabled={busy||!active||!valid} onChange={e=>check(e.target.checked)}/>
        已核对原始凭证及客户 · {kinds[kind]} {money(amount)}</label>
      <Button type="submit" kind="primary" disabled={!active||!confirm||busy||!valid||form.day<=through}>提交资金复核</Button>
    </div>
    {error&&<p role="alert">{error}</p>}
  </form>
}

export function FundsEntry({day,scope,session,revision}){
  const [open,toggle]=useState(false)
  const [data,show]=useState(null)
  const [notice,say]=useState('')
  useEffect(()=>{
    if(!open){show(null);return}
    const c=new AbortController()
    show(null)
    api(endpoint+'?view=funds',{signal:c.signal}).then(r=>{
      if(!Array.isArray(r?.clients))throw Error()
      if(!c.signal.aborted)show(r)
    }).catch(()=>{if(!c.signal.aborted)show({error:true})})
    return ()=>c.abort()
  },[open,revision])
  return <section className="panel">
    <div className="panel-head fx-filters">
      <h2>客户资金登记 <Tag>双人复核</Tag></h2>
      <Button kind="soft" aria-expanded={open} onClick={()=>{say('');show(null);toggle(!open)}}>{open?'收起登记':'登记资金'}</Button>
    </div>
    {notice&&<p className="fx-caption" role="status">{notice}</p>}
    {open&&<>
      <p className="fx-caption">仅凭已核实的银行流水或授信依据登记，复核通过后更新 ERP 台账。此处不转账，也不向平台充值。</p>
      {!data?<p className="fx-caption">正在核实登记权限…</p>:data.error?<p className="fx-caption" role="alert">暂时无法读取资料，请收起重试。</p>:
       !data.reviewer||!data.dual?<p className="fx-caption">请先配置两名在职财务或管理员，并由管理员启用双人复核。</p>:
       !data.clients.length?<p className="fx-caption">尚无已核实的客户。请由管理员按千川报表核对主体。</p>:
       <Form {...{day,scope}} today={session.today} through={data.through} clients={data.clients} done={id=>{
         say('已提交复核 #'+id+'，请另一位财务或管理员核对。当前台账尚未变动。')
         show(null);toggle(false)
         window.dispatchEvent(new Event('hexu:receivables'))
       }}/>}
    </>}
  </section>
}
