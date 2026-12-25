import React,{useState} from 'react'
import ArchiveLink from './ArchiveLink.jsx'
import {Button,Drawer,Tag,Tabs,money} from './ui.jsx'
import {api,post,useRead} from './liveApi.js'
import {canUseFinance,unifiedAdmin} from './moduleAccess.js'
import {useReminderClock} from './CollectionReminder.jsx'
import './collectionDesk.css'

const path='/api/collection-desk'
const assigneeRoles={admin:'管理员',operations:'运营',editor:'编辑',finance:'财务'}
const settlementLabels={unpaid:'未核销',partial:'部分核销',paid:'已核销',review:'待复核'}
const filters={all:'全部单据',open:'未收齐',late:'已逾期',near:'今日 / 近 3 天到期',free:'待认领',mine:'我认领的',follow:'到时提醒',pending:'待确认 / 复核',closed:'已结清'}
const ageBands={over90:'逾期超过 90 天',d61:'逾期 61–90 天',d31:'逾期 31–60 天',d8:'逾期 8–30 天',d1:'逾期 1–7 天',today:'今日到期',future:'尚未到期',unset:'未设账期'}
const reviewActions=['verify','recheck','collect','split']
const labels={sales_return:'关联凭证退回',sales_ar:'核定销售应收',claim:'我来认领',assign:'分配负责人',tags:'编辑标签',release:'释放认领',term:'设置账期',verify:'确认应收',recheck:'复核跨月应收',follow:'记录跟进',reminder:'设置提醒',cancel_reminder:'取消提醒',collect:'凭证核销',split:'保存分账'}
const states={unconfigured:'未接入',ready:'最近快照',stale:'快照超过 24 小时',error:'同步异常',restricted:'当前岗位仅查看内部应收'}
const yuan=v=>Number.isSafeInteger(v)?money(v):'—'
function cents(v){
  if(!/^[0-9]{1,12}(\.[0-9]{1,2})?$/.test(v||''))throw Error('请输入正数金额，最多两位小数')
  const [unit,decimal='']=v.split('.')
  const n=Number(unit)*100+Number(decimal.padEnd(2,'0'))
  if(n<=0||n>1e13)throw Error('金额超出范围')
  return n
}
function Pick({label,value,options,set}){
  return <select aria-label={label} value={value} onChange={e=>set(e.target.value)}>
    {value&&!Object.hasOwn(options,value)&&<option value={value}>{value}</option>}
    {Object.entries(options).map(([k,v])=><option value={k} key={k}>{v}</option>)}
  </select>
}
function Input({label,name,maxLength=100,...props}){
  return <label>{label}<input name={name} autoComplete="off" maxLength={maxLength} required {...props}/></label>
}
function Proof({today,row}){
  return <>
    <Input name="ref" label="收款流水号" maxLength={80}/>
    <Input name="evidence" label="凭证存档编号或位置" maxLength={180}/>
    <Input name="payer" label="实际付款主体"/>
    <Input name="payee" label="我方收款主体" defaultValue={row?.company||''} readOnly={!!row?.company} maxLength={120}/>
    {row&&<Input name="paid_on" label="到账日" type="date" defaultValue={today} min={row.issued} max={today}/>}
    {row&&<small>未收余额 {yuan(row.balance)}。本次核销不能超过该余额。</small>}
    <Input name="amount" label={row?'本次核销金额（元）':'实际到账总额（元）'} inputMode="decimal" placeholder="0.00"/>
  </>
}
function Confirm({children}){return <label className="cd-check"><input name="confirmed" type="checkbox" required/>{children}</label>}

const cleanTag=v=>v.normalize('NFKC').trim()
const sameTag=(a,b)=>cleanTag(a).toLowerCase()===cleanTag(b).toLowerCase()

function TagForm({row,catalog,commit,cancel,busy}){
  const [chosen,select]=useState(row.tags)
  const [draft,write]=useState('')
  const [error,fail]=useState('')
  const available=[...new Set([...row.tags,...catalog.map(t=>t.name),...chosen])]
  const change=(name,on)=>{
    if(on&&chosen.length>=8){fail('每笔应收最多使用 8 个标签');return}
    fail('')
    select(on?[...chosen,name]:chosen.filter(t=>t!==name))
  }
  const add=()=>{
    const name=cleanTag(draft)
    if(!name||[...name].length>16||/[、,;\p{C}]/u.test(name)){fail('请输入 1 至 16 字的标签，不含顿号、逗号或分号');return}
    if(chosen.some(t=>sameTag(t,name))){fail('已选此标签');return}
    if(chosen.length>=8){fail('每笔应收最多使用 8 个标签');return}
    const next=[...chosen,available.find(t=>sameTag(t,name))||name]
    write('');select(next);fail('')
    return next
  }
  const save=e=>{
    e.preventDefault()
    const tags=draft.trim()?add():chosen
    if(tags)commit('tags',{tags})
  }
  const unchanged=!draft.trim()&&chosen.length===row.tags.length&&chosen.every(t=>row.tags.includes(t))
  return <form className="cd-form cd-tag-form" onSubmit={save}>
    <h3>编辑标签 · {row.bill}</h3>
    <small>勾选已有标签或新建。保存后其他单据可复用，取消勾选只移除本单标签。</small>
    {!!available.length&&<div className="cd-tags-list">{available.map(t=>
      <label key={t}><input type="checkbox" checked={chosen.includes(t)}
        onChange={e=>change(t,e.target.checked)}/>{t}</label>)}</div>}
    <div className="cd-tag-add">
      <label>新标签<input value={draft} placeholder="输入标签名称，最多 16 字" autoComplete="off"
        onChange={e=>{write(e.target.value);fail('')}}
        onKeyDown={e=>{if(e.key==='Enter'&&!e.nativeEvent.isComposing){e.preventDefault();add()}}}/></label>
      <Button kind="soft" disabled={!draft.trim()||busy} onClick={add}>添加</Button>
    </div>
    {error&&<p role="alert">{error}</p>}
    <div className="row"><Button type="submit" kind="primary" disabled={busy||unchanged}>保存标签</Button>
      <Button disabled={busy} onClick={cancel}>取消</Button>
      <small>{chosen.length} / 8 个已选</small></div>
  </form>
}

// Several bills may have unsubmitted forms, including collapsed rows.
function useEditing(active,setEditing){
  React.useLayoutEffect(()=>{
    if(!active)return
    setEditing(n=>n+1)
    return ()=>setEditing(n=>n-1)
  },[active,setEditing])
}

function Entry({focused,row:r,catalog,draft,access,dual,today,now,session,submit,busy,onSales,assignees,setEditing}){
  const [open,expand]=useState(!!focused)
  const [action,pick]=useState('')
  useEditing(!!action,setEditing)
  const [error,fail]=useState('')
  const allowed=access.sales&&session.desk_writes?.includes(path)
  const finance=allowed&&access.finance
  const canFollow=(r.active||r.tracking)&&r.owner&&(r.mine||session.role==='admin')
  const assign=allowed&&r.active&&session.role==='admin'&&Array.isArray(assignees)
  const candidates=assign?assignees.filter(a=>a.name!==r.owner):[]
  const quick=allowed?[
    ...(r.active&&!r.owner?['claim']:canFollow?['follow','reminder']:[]),
    ...(assign?['assign']:[]),
    ...(r.can_tag?['tags']:[])
  ]:[]
  const actions=allowed?[
    ...(finance&&r.origin==='吉客云'&&r.status==='待确认'&&!r.issue?['verify']:[]),
    ...(finance&&r.can_review?['recheck']:[]),
    ...(r.active&&!r.issue&&finance?r.needs_source_review?['term']:['collect','term']:[]),
    ...(canFollow?['release']:[])
  ]:[]
  const commit=async (verb,data={})=>{
    fail('')
    try{
      await submit({...data,item:r.item,version:r.version,action:verb})
      pick('')
    }catch(e){fail(e.message)}
  }
  const save=event=>{
    event.preventDefault()
    const data=Object.fromEntries(new FormData(event.currentTarget))
    try{
      if(data.amount)data.amount=cents(data.amount)
      if(data.confirmed)data.confirmed=true
      commit(action,data)
    }catch(e){fail(e.message)}
  }
  const choose=a=>{
    if(a==='claim'){commit(a);return}
    expand(true);pick(a);fail('')
  }
  const recovery=draft?.item===r.item&&r.mine?draft:null
  const stamped=r.active||r.tracking
  const due=stamped&&r.reminder_due
  const reminder=r.next_at?.replace('T',' ')||r.next_day
  const urgent=r.status==='已逾期'||(due&&r.next_day<today)
  const soon=due||r.status==='今日到期'
  return <article className={'cd-bill'+(urgent?' cd-urgent':soon?' cd-today':'')} aria-label={r.client+' · '+r.bill}>
    <div className="cd-top">
      <button type="button" className="cd-summary" aria-expanded={open} onClick={()=>expand(!open)}>
        <span><b>{r.client}</b> · {r.brand||'品牌待确认'}
          <small>{r.origin} · {r.bill} · {r.issued}</small>
          {r.origin==='销售对账'&&r.order_no&&<small>订单编号 {r.order_no} · 网店订单号 {r.web_order_no||'未提供'} · SKU {r.sku||'未提供'}</small>}
          {!!r.tags?.length&&<span className="cd-tag-strip">{r.tags.map(t=><span key={t}>{t}</span>)}</span>}
        </span>
        <span className="num"><b>{r.excess>0?'超收 '+yuan(r.excess):r.balance===null?'原单 '+yuan(r.amount):r.issue?'余额待复核':'未收 '+yuan(r.balance)}</b>
          <small>{settlementLabels[r.settlement]}{r.due?' · 到期 '+r.due:''}</small></span>
        <span className="cd-owner">
          <Tag tone={r.status==='已逾期'?'red':r.issue||soon||r.status==='待确认'||r.status==='多收待核'?'amber':r.active?'gray':'green'}>{r.status}</Tag>
          <small>{r.owner?(r.mine?'我 · ':'')+r.owner:r.active?'待认领':''}</small>
          {stamped&&r.next_day&&<small className={due?'cd-due':''}>{due?'已到提醒时间':'下次跟进'} {reminder}</small>}
        </span>
        <span className="cd-more">{open?'收起':'详情'}</span>
      </button>
      {allowed&&<div className="cd-quick">{quick.map(a=>
        <Button key={a} kind={a==='claim'?'primary':a==='follow'?'soft':'link'}
          disabled={busy||!!action} onClick={()=>choose(a)}>{a==='reminder'&&reminder?'调整提醒':labels[a]}</Button>)}</div>}
    </div>
    {r.needs_source_review&&r.balance>0&&<div className="cd-review">
      核销前请先在销售对账单复核历史原单
      {finance&&onSales&&<Button kind="link" disabled={busy} onClick={()=>onSales(r.item.slice(1))}>去销售对账</Button>}
    </div>}
    {(open||action)&&<div className="cd-body" hidden={!open}>
      {r.origin==='销售对账'&&<small>财务已按对账凭据核定未收。{(finance||session.role==='sales')&&onSales&&!r.needs_source_review&&<Button kind="link" disabled={busy} onClick={()=>onSales(r.item.slice(1),'sale')}>查看销售原单</Button>}</small>}
      {r.company&&<p>{r.company}{r.origin==='吉客云'&&access.source&&r.amount!==undefined&&<> · 原单 {yuan(r.amount)} · {r.writeoff||'未返回核销状态'}</>}</p>}
      <ArchiveLink order={r.order_no} party={r.client} batch={r.bill} kind="回款凭证">回款凭证</ArchiveLink>
      {r.principal!==null&&<p>{r.origin==='ERP'?'应收':'确认时未收'} {yuan(r.principal)}　已核销 {yuan(r.received)}
        {r.days!=null&&'　账期 '+r.days+' 天'}</p>}
      {!!r.returned&&<p>已收 {yuan(r.gross_received)} · 已退回 {yuan(r.returned)} · 净收 {yuan(r.received)}</p>}
      {r.returns?.map(p=><p key={p.ref}>退回 {p.ref} · 原收款 {p.original} · {p.paid_on} · {yuan(p.amount)} · {p.actor} · {p.evidence}</p>)}
      {r.issue&&<p className="cd-note">{r.issue}。不纳入未收汇总。{r.can_review&&'请财务核对历史单据，当日复核通过后方可核销。'}</p>}
      {r.reviewed&&<p className="cd-note">跨月原单已由财务按外部凭据复核，仅今日有效。</p>}
      {r.note&&<p>上次跟进 · {r.note}</p>}
      {!action?<div className="row">{actions.map(a=><Button key={a} kind="soft" onClick={()=>choose(a)}>{labels[a]}</Button>)}</div>:
       action==='tags'?<TagForm {...{row:r,catalog,commit,busy}} cancel={()=>choose('')}/>:
        <form onSubmit={save} className="cd-form" key={action}>
          <h3>{labels[action]} · {r.bill}</h3>
          {action==='assign'&&<>
            <p>当前负责人　{r.owner||'待认领'}</p>
            {candidates.length?<><label>新负责人<select name="assignee" required defaultValue="">
              <option value="">请选择员工账号</option>
              {candidates.map(a=><option key={a.id} value={a.name}>
                {a.display_name&&a.display_name+' · '}{a.name}（{assigneeRoles[a.role]||'员工'}{a.name.toLowerCase()==='preview'&&' · 共享账号'}）
              </option>)}
            </select></label>
            <Input name="note" label="分配原因" maxLength={180}/>
            <Confirm>确认交给所选员工跟进。保留标签和历史记录，清除原负责人的下次提醒。</Confirm></>:
            <p>没有其他可跟进的员工。请在「设置 → 员工账号」{unifiedAdmin(session)?'核对其他内部账号是否已启用、是否限定了广告范围。':'核对运营、编辑岗位和启用状态。'}</p>}
          </>}
          {action==='verify'&&<>
            <Input label="对应品牌" name="brand"/>
            <Input label="确认未收金额（元）" name="amount" inputMode="decimal"/>
          </>}
          {['verify','term'].includes(action)&&<>
            <Input label={'自 '+r.issued+' 起算账期（天）'} name="days" type="number" min="0" max="3650" defaultValue={r.days??''}/>
            <Input label="对账或账期依据" name="note" maxLength={180}/>
          </>}
          {action==='verify'&&<Confirm>已核实本单为应收，金额已扣除既有回款，且未重计 ERP 订单。仅加入内部催收。</Confirm>}
          {action==='recheck'&&<>
            <Input label="复核未收金额（元）" name="amount" inputMode="decimal"/>
            <Input label="当日原单及到账核对凭据" name="note" maxLength={180}/>
            <Confirm>已另行核实公司、客户、单号及历次到账。复核金额与当前未收余额一致，无重复收款。仅今日有效，不更改原单。</Confirm>
          </>}
          {action==='collect'&&<>
            <Proof today={today} row={r}/>
            <Confirm>已核实凭证、主体和金额，整笔流水仅用于本单。{r.origin==='ERP'?'核销生效后写入 ERP 收款台账。':'只核销内部催收记录，不回写吉客云。'}</Confirm>
          </>}
          {action==='follow'&&<>
            <Input name="note" label="跟进情况" defaultValue={recovery?.note||''} maxLength={240}/>
          </>}
          {(action==='follow'||action==='reminder')&&<>
            <Input type="datetime-local" name="next_at" label="提醒时间（北京时间）" step="60"
              defaultValue={action==='follow'&&recovery?.next_at||(!due&&r.next_at)||''}
              min={now||today+'T00:00'} required={action==='reminder'}/>
            <small>{action==='follow'?'留空表示本次跟进后不再提醒。':''}到时显示在 ERP 内，结清或转派后自动停止。</small>
            {action==='reminder'&&reminder&&<div>
              <Button kind="link" disabled={busy} onClick={()=>commit('cancel_reminder')}>取消提醒</Button>
            </div>}
          </>}
          {action==='release'&&<p>确认解除 {r.owner} 的跟进责任？保留历史记录和标签，清除下次跟进日期。</p>}
          <div className="row"><Button type="submit" kind="primary" disabled={busy||(action==='assign'&&!candidates.length)}>{busy?'提交中…':dual&&reviewActions.includes(action)?'提交财务复核':'确认提交'}</Button>
            <Button disabled={busy} onClick={()=>choose('')}>取消</Button></div>
        </form>}
      {r.events?.length>0&&<details><summary>跟进历史 · 最近 {r.events.length} 项</summary>
        {r.events.map((e,i)=><p key={i}>{e.day} · {e.actor} · {labels[e.kind]} {e.note} {e.days!==null&&e.days+' 天'} {e.next_day} {e.at_time}</p>)}
      </details>}
      {r.proofs?.map(p=><small key={p.ref}>{p.paid_on} · {p.payer} → {p.payee} · {yuan(p.amount)} · {p.ref} · {p.evidence} · {p.actor}</small>)}
    </div>}
    {error&&<p role="alert">{error}</p>}
  </article>
}

function Queue({data,filters:values,set,clear,onSales,...rest}){
  const {age,client,brand,origin,filter,offset,tag,q,settlement}=values
  const {groups,source,total,rows,access,counts,tags}=data
  const items=(text,list)=>Object.fromEntries([['',text],...list.map(n=>[n,n])])
  const filtered=!!(age||client||brand||settlement||origin||tag||q||filter!=='all'||offset)
  const scoped=rest.session.role==='sales'
  const canTag=access.sales&&rest.session.desk_writes?.includes(path)
  const statesByBill=Object.fromEntries([['','全部核销状态'],...Object.entries(settlementLabels)
    .map(([key,label])=>[key,label+(data.settlement_counts?' · '+data.settlement_counts[key]:'')])])
  const shortcuts=access.sales?['all','free','mine','follow','closed']:['all','open','free','late','closed']
  const statuses=Object.fromEntries(Object.entries(filters).filter(([k])=>access.sales||!['mine','follow'].includes(k))
    .map(([k,v])=>[k,v+' · '+counts[k]]))
  return <>
    <div className="cd-queue-head">
      <div className="between"><h3>应收池</h3>
        <small>{canTag?'认领后可设置提醒。':'当前账号仅可查看。'}{access.sales&&(access.finance?'财务可查看所有到时提醒。':'跟进提醒只看本人。')}</small>
      </div>
      <div className="cd-counts" role="group" aria-label="应收快捷筛选">
        {shortcuts.map(k=><button type="button" key={k} aria-pressed={filter===k}
          className={['late','follow'].includes(k)&&counts[k]>0?'cd-priority':''}
          onClick={()=>set({filter:k})}><span>{filters[k]}</span> <b>{counts[k]}</b></button>)}
      </div>
    </div>
    <div className="cd-filter">
      <Pick label="客户范围" value={client} options={items('全部客户',data.clients)} set={client=>set({client,brand:''})}/>
      <Pick label="品牌范围" value={brand} options={items('全部品牌',data.brands)} set={brand=>set({brand})}/>
      <Pick label="核销状态" value={settlement} options={statesByBill} set={settlement=>set({settlement})}/>
      {!scoped&&<Pick label="应收来源" value={origin} options={items('全部来源',['ERP','吉客云','销售对账'])} set={origin=>set({origin})}/>}
      <Pick label="应收标签" value={tag} options={Object.fromEntries([['','全部标签'],...tags.map(t=>[t.name,t.name+' · '+t.count])])} set={tag=>set({tag})}/>
      <Pick label="催收状态" value={filter} options={statuses} set={filter=>set({filter})}/>
    </div>
    {age&&<div className="between cd-note"><b>{ageBands[age]} · 仅看已确认未收款</b>
      <Button kind="link" onClick={()=>set({age:''})}>取消账龄筛选</Button></div>}
    {!!data.aging?.length&&<details className="cd-groups">
      <summary>应收账龄 · 按来源查看未收金额和笔数</summary>
      <small>截至 {data.today}，按到期日计算，覆盖当前筛选的全部页。待确认、需复核及多收款不计入。点击区间查看单据。</small>
      <div className="table-wrap"><table><thead><tr><th>来源</th><th>到期情况</th><th>笔数</th><th>未收金额</th></tr></thead>
        <tbody>{data.aging.map(g=><tr key={g.origin+g.band}><td>{g.origin}</td>
          <td><Button kind="link" onClick={()=>set({origin:g.origin,age:g.band})}>{ageBands[g.band]}</Button></td>
          <td>{g.count}</td><td>{yuan(g.amount)}</td></tr>)}</tbody>
      </table></div></details>}
    <div className="between cd-meta">
      <span>当前 {total} 笔{data.pending>0&&' · '+data.pending+' 笔待确认或复核'}</span>
      <div className="row">
        {filter!=='late'&&counts.late>0&&<Button kind="link" className="cd-late" onClick={()=>set({filter:'late'})}>已逾期 {counts.late}</Button>}
        {filter!=='near'&&counts.near>0&&<Button kind="link" onClick={()=>set({filter:'near'})}>近 3 天到期 {counts.near}</Button>}
        {filter!=='pending'&&counts.pending>0&&<Button kind="link" onClick={()=>set({filter:'pending'})}>待确认 / 复核 {counts.pending}</Button>}
      </div>
    </div>
    {!scoped&&<details className="cd-source">
      <summary>吉客云销售财务单 · {states[source.state]} {source.observed_at} {source.count!=null&&' · '+source.count+' 笔'}
        {!!source.duplicates&&' · '+source.duplicates+' 个重复单号已隔离'}</summary>
      {source.start&&source.end&&<small>按创建时间同步 · {source.start} 至 {source.end}</small>}
      <small>吉客云销售财务单含收付两种方向。仅汇总已确认且可跟进的未收款，各来源分列。一张单据有多个标签也只统计一次。</small>
    </details>}
    {groups.length>0&&<details className="cd-groups"><summary>按客户和品牌汇总未收 · {groups.length} 组</summary>
      <div className="table-wrap"><table><thead><tr><th>客户 · 品牌</th><th>来源</th><th>笔数 / 逾期</th><th>未收</th></tr></thead>
        <tbody>{groups.map((g,i)=><tr key={i}><td><Button kind="link" onClick={()=>set({client:g.client,brand:g.brand,origin:g.origin,filter:'open'})}>{g.client} · {g.brand}</Button></td>
          <td>{g.origin}</td><td>{g.count} / {g.late}</td><td>{yuan(g.amount)}</td></tr>)}</tbody>
      </table></div></details>}
    <div>{rows.map(r=><Entry focused={q?.startsWith('应收单号=')&&rows.length===1} key={r.version} row={r} catalog={tags} access={data.access} today={data.today} now={data.now} dual={data.dual} onSales={onSales} assignees={data.assignees} {...rest}/>)}</div>
    {rows.length===0&&<div className="cd-note">
      {filtered?<p>当前范围没有匹配单据。<Button kind="link" onClick={clear}>查看全部应收</Button></p>:<>
        <h3>暂无应收单据，尚不能判断客户欠款</h3>
        {data.basis&&<p>{data.basis.lines==null?'暂未读到吉客云销售明细':
          '吉客云销售明细 '+data.basis.lines.toLocaleString('zh-CN')+' 行（截至 '+data.basis.end+'）'}
          {data.basis.state==='stale'&&' · 超过 24 小时未更新'}
          {data.basis.registered!=null&&' · ERP 历史累计核价 '+data.basis.registered+' 行'}</p>}
        <p>销售金额不会自动计为欠款。财务核对已完成订单和回款凭据后，登记未收金额与账期，销售即可认领跟进。</p>
        {!scoped&&onSales&&rest.session.desk_access?.includes('/api/sales-desk')&&
          <Button kind="link" onClick={()=>onSales()}>{access.finance&&canTag?'去销售对账':access.sales?'查看销售对账':'查看销售单'}</Button>}
      </>}
    </div>}
    {(offset>0||total>25)&&<div className="between"><Button disabled={offset===0} onClick={()=>set({offset:offset-25})}>上一页</Button>
      <small>第 {offset/25+1} 页 · 共 {total} 笔</small>
      <Button disabled={offset+25>=total} onClick={()=>set({offset:offset+25})}>下一页</Button></div>}
  </>
}

function Candidates({data,open,query,set}){
  const {rows,total,offset,source,warning}=data
  return <section className="stack" aria-label="销售待核回款">
    <div className="cd-note">
      <b>待核回款 · {total} 个商品行</b>
      <p>仅列已完成且已核价的销售行。净额已扣除已确认的退款，不能直接当作欠款。请核对到账凭据，确认未收后销售才能认领。</p>
      <small>吉客云财务单 · {states[source.state]} {source.observed_at} {source.state==='unconfigured'&&' · 请另查外部回款及重复单据'}</small>
    </div>
    {(query.client||query.brand)&&<div className="row">
      <span>当前范围 · {[query.client,query.brand].filter(Boolean).join(' / ')}</span>
      <Button kind="link" onClick={()=>set({client:'',brand:''})}>查看全部客户和品牌</Button>
    </div>}
    {warning?<p role="alert">{warning}</p>:!rows.length?<p>当前范围没有符合条件的待核商品行。</p>:
      <div>{rows.map(r=><article key={r.line_id} className="cd-candidate">
        <div>
          <Button kind="link" onClick={()=>set({client:r.client,brand:r.brand})}>{r.client} · {r.brand}</Button>
          <p>订单编号 {r.order_no} · {r.ordered_on}</p>
          <small>网店订单号 {r.web_order_no||'未提供'}</small>
          <small>{r.sku} {r.goods_name}</small>
        </div>
        <div>
          <b>{r.status}</b>
          <p>销售净额 {yuan(r.net)}</p>
          {r.refund>0&&<small>已扣退款 {yuan(r.refund)}</small>}
          {r.received!=null&&<small>已核销 {yuan(r.received)}</small>}
        </div>
        <Button kind="soft" onClick={()=>open(r.line_id,'receivable')}>核对应收</Button>
      </article>)}</div>}
    {(offset>0||total>25)&&<div className="between">
      <Button disabled={!offset} onClick={()=>set({offset:offset-25})}>上一页</Button>
      <small>第 {offset/25+1} 页 · 共 {total} 行</small>
      <Button disabled={offset+25>=total} onClick={()=>set({offset:offset+25})}>下一页</Button>
    </div>}
  </section>
}

function Split({data,client,account,clear,setDay,submit,busy,canWrite,pageHistory,setEditing}){
  const [dirty,markDirty]=useState(false)
  useEditing(dirty,setEditing)
  const {accounts,history,access,date,days}=data
  const [lines,change]=useState([{id:account||'',v:''}])
  const [error,fail]=useState('')
  const label=r=>r.account+' · '+r.client+' · '+r.name
  const targets=accounts.filter(r=>(!account||r.account===account)&&(!client||r.client===client))
  const enabled=access.split&&canWrite
  const mapping=new Map(accounts.map(r=>[r.account,r]))
  const update=(index,p)=>change(lines.map((l,i)=>i===index?{...l,...p}:l))
  const save=async event=>{
    event.preventDefault()
    const form=Object.fromEntries(new FormData(event.currentTarget))
    fail('')
    try{
      const payload=lines.map(l=>{
        const target=mapping.get(l.id)
        if(!target)throw Error('请选择当天有效的千川账户')
        return {account:l.id,company_id:target.company_id,client:target.client,amount:cents(l.v)}
      })
      if(account&&!payload.some(l=>l.account===account))throw Error('分配明细未包含所选账户，请核对或清除筛选')
      if(client&&!payload.some(l=>l.client===client))throw Error('未包含所选客户，请核对或清除筛选')
      const amount=cents(form.amount)
      if(payload.reduce((s,l)=>s+l.amount,0)!==amount)throw Error('分配合计必须等于实际到账总额')
      await submit({...form,action:'split',paid_on:date,confirmed:!!form.confirmed,lines:payload,amount})
    }catch(e){fail(e.message)}
  }
  const allocated=lines.reduce((s,l)=>{try{return s+cents(l.v)}catch{return NaN}},0)
  return <>
    <div className="row"><span>到账日</span><Pick label="到账日" value={date} options={Object.fromEntries([date,...days].map(d=>[d,d]))} set={setDay}/>
      {(account||client)&&<Button kind="link" onClick={clear}>清除筛选</Button>}</div>
    <p className="cd-note">按到账日千川归属登记。实际付款方可与消耗主体不同。保留微信分配依据，分账不会充值、修改钱包余额或核销分销订单。</p>
    {(account||client)&&<p>当前范围 · {client} {account}</p>}
    {!days.includes(date)?<p role="status">{date} 暂无千川账户归属资料，请核实银行实际到账日。
      {days.find(d=>d<date)&&<Button kind="link" onClick={()=>setDay(days.find(d=>d<date))}>查看最近有记录的日期 {days.find(d=>d<date)}</Button>}</p>:
      !targets.length?<p>未找到符合条件的当日账户。请核对到账日及所选范围。</p>:<>
      <details><summary>当日可核对账户 · {targets.length} 个</summary>
        <div className="cd-list">{targets.map(a=><p key={a.account}>{label(a)}</p>)}</div>
      </details>
      {enabled&&<form className="cd-form" onChangeCapture={()=>markDirty(true)} onSubmit={save}>
        <Input label="实控方或客户组" name="controller"/>
        <Input label="分配通知依据（微信日期、存档号）" name="instruction" maxLength={180}/>
        <Proof today={data.today}/>
        <h3>按通知分配至千川账户</h3>
        {lines.map((l,i)=><div key={i} className="cd-line">
          <select required aria-label={'分配账户 '+(i+1)} value={l.id} onChange={e=>update(i,{id:e.target.value})}>
            <option value="">请选择当日千川账户</option>
            {(i===0?targets:accounts).map(a=><option key={a.account} value={a.account}>{label(a)}</option>)}
          </select>
          <input aria-label={'分配金额 '+(i+1)} placeholder="金额（元）" inputMode="decimal" required value={l.v} onChange={e=>update(i,{v:e.target.value})}/>
          {i>0&&<Button kind="link" onClick={()=>change(lines.filter((_,k)=>k!==i))}>移除</Button>}
        </div>)}
        <div className="between"><Button disabled={lines.length>=Math.min(25,accounts.length)} onClick={()=>{markDirty(true);change([...lines,{id:'',v:''}])}}>添加账户</Button>
          <b>分配合计 {yuan(allocated)}</b></div>
        <Confirm>已核对收款流水、付款主体、通知依据和全部分配金额。</Confirm>
        {error&&<p role="alert">{error}</p>}
        <Button type="submit" disabled={busy} kind="primary">{busy?'登记中…':data.dual?'提交分账复核':'保存分账'}</Button>
      </form>}
    </>}
    {access.split?<section>
      <div className="between"><h3>分账记录 · {data.total??history.length} 笔</h3>
        <label><input type="checkbox" checked={!!data.history_day} disabled={busy}
          onChange={e=>pageHistory(0,e.target.checked?date:'')}/>仅看 {date} 到账</label>
      </div>
      {history.map(p=><details className="cd-item" key={p.ref}>
        <summary>{p.paid_on} · {p.payer} → {p.payee} · {yuan(p.amount)} · {p.ref}</summary>
        <p>{p.controller} · 凭证 {p.evidence} · 依据 {p.instruction} · 经办 {p.actor}</p>
        {p.lines.map(r=><p key={r.account}>{r.account} · {r.client}　{yuan(r.amount)}</p>)}
      </details>)}
      {!history.length&&<small>尚无匹配的内部回款分账凭证。</small>}
      {(data.offset>0||data.total>50)&&<div className="between">
        <Button disabled={busy||!data.offset} onClick={()=>pageHistory(Math.max(0,data.offset-50))}>上一页</Button>
        <small>第 {Math.floor(data.offset/50)+1} 页 · 共 {Math.ceil(data.total/50)} 页</small>
        <Button disabled={busy||data.offset+50>=data.total} onClick={()=>pageHistory(data.offset+50)}>下一页</Button>
      </div>}
    </section>:<p>仅已获千川权限的管理员可登记回款及查看凭证。</p>}
  </>
}

const reset={settlement:'',age:'',tag:'',client:'',brand:'',origin:'',q:'',filter:'all',offset:0}
export default function CollectionDesk(props){
  // A new customer, account or session must never reuse another form's amounts or recipients.
  return <CollectionPanel key={JSON.stringify([props.session.username,props.client,props.account,props.initial,props.initialBill,props.initialDay])} {...props}/>
}
function CollectionPanel({session,account='',client='',initial,initialBill='',initialDay='',onSales,close}){
  const allowCandidates=onSales&&canUseFinance(session)&&session.desk_writes?.includes('/api/sales-desk')&&['admin','finance'].includes(session.role)
  const [tab,switchTab]=useState(initial==='split'||account?'split':initial==='candidates'&&allowCandidates?'candidates':'queue')
  const lateOrigin=['ERP','吉客云','销售对账'].find(k=>initial==='late:'+k)
  const [values,filter]=useState({...reset,client:client||'',q:initialBill||'',
    ...(Object.hasOwn(settlementLabels,initial)?{settlement:initial}:{}),
    ...(lateOrigin?{filter:'late',origin:lateOrigin}:['open','late','free','mine','follow','pending'].includes(initial)?{filter:initial}:{})})
  const [acct,choose]=useState(account||'')
  const [day,selectDay]=useState(initialDay)
  const [history,showHistory]=useState({offset:0,history_day:initialDay})
  const pageHistory=(offset,history_day=history.history_day)=>showHistory({offset,history_day})
  const setDay=next=>{if(!busy){selectDay(next);pageHistory(0,history.history_day?next:'')}}
  const [q,search]=useState(initialBill||'')
  const [busy,wait]=useState(false)
  const [notice,inform]=useState('')
  const [draft,preserve]=useState(null)
  const split=tab==='split'
  const canReview=allowCandidates
  const candidates=tab==='candidates'&&canReview
  const [scope,setScope]=useState({view:'candidates',q:'',client,brand:'',offset:0})
  const [term,changeTerm]=useState('')
  const narrow=patch=>setScope(prev=>({...prev,offset:0,...patch}))
  const query=candidates?scope:split?{view:'split',date:day,account:acct,client:values.client,...history}:values
  const url=path+'?'+new URLSearchParams(query)
  const [editing,setEditing]=useState(0)
  const {data:loaded,loading,error,retry}=useRead(url,{auto:true,paused:busy||editing>0})
  // Keep the page and unrelated drafts in place while re-reading the saved bill.
  const [receipt,refresh]=useState(null)
  const data=loaded&&loaded===receipt?.base?receipt.current:loaded
  useReminderClock(data?.seconds_to_next,retry,busy||editing>0||split||candidates)
  const mayNavigate=()=>!busy&&(!editing||window.confirm('回款记录正在编辑，确定离开吗？'))
  const update=p=>{
    if(!mayNavigate())return
    if('client' in p&&p.client!==values.client){choose('');pageHistory(0)}
    inform('');filter({...values,offset:0,...p})
  }
  const clear=()=>{if(!mayNavigate())return;search('');filter(reset);inform('');choose('');pageHistory(0,'')}
  const canWrite=session.desk_writes?.includes(path)
  const submit=async body=>{
    if(busy||!canWrite)throw Error('当前无法提交')
    wait(true);inform('')
    try{
      const review=data.dual&&reviewActions.includes(body.action)
      const result=await post(path,review?{...body,submit_for_review:true}:body)
      if(review&&Number.isSafeInteger(result.pending_approval)){
        inform((result.duplicate?'已在队列中':'已送审')+' · #'+result.pending_approval+'，尚未入账。请另一位'+(split?'管理员':'财务或管理员')+'在「财务审批与月结」复核。')
        if(split)retry()
        return
      }
      if(!result.ok)throw Error('未确认提交结果，请重新读取核对')
      if(['collect','verify','recheck','term','claim','assign','release','follow','reminder','cancel_reminder'].includes(body.action))window.dispatchEvent(new Event('hexu:receivables'))
      if(body.action==='follow'&&draft?.item===body.item)preserve(null)
      inform(result.message)
      if(split){if(history.offset)pageHistory(0);else retry();return}
      try{
        const current=await api(url)
        if(values.offset&&current.total<=values.offset){
          filter({...values,offset:Math.max(0,values.offset-25)})
        }else refresh({base:loaded,current})
      }catch{retry()}
    }catch(e){
      if(!split&&(e.status===409||e.status===403)){
        if(e.status===409&&body.action==='follow'){
          const r=data.rows.find(row=>row.item===body.item)
          preserve({item:r.item,bill:r.bill,note:body.note,next_at:body.next_at})
        }
        if(e.status===403)preserve(null)
        inform(e.message+'。将重新读取，请核对最新负责人。')
        retry()
      }else throw e
    }finally{wait(false)}
  }
  return <Drawer className="cd-drawer" canLeave={mayNavigate} title="应收与回款" subtitle="按客户、品牌和账期跟进 · 仅在 ERP 内登记" onClose={close}>
    <div className="stack">
      <Tabs label="回款功能" value={tab} onChange={v=>{if(tab!==v&&mayNavigate()){inform('');switchTab(v)}}}
        options={[['queue','应收催收'],...(canReview?[['candidates','待核回款']]:[]),...((session.agent_feed||session.role==='admin'||split)?[['split','千川回款分账']]:[])]}/>
      {candidates?<form className="row" onSubmit={e=>{e.preventDefault();narrow({q:term.trim()})}}>
        <input type="search" aria-label="搜索待核回款" value={term} onChange={e=>changeTerm(e.target.value)} maxLength={120} placeholder="客户、品牌、单号、SKU 或商品名称"/>
        <Button type="submit" kind="primary">查询</Button>
        <Button onClick={()=>{changeTerm('');narrow({q:'',client:'',brand:''})}}>清除筛选</Button>
      </form>:!split&&<form className="row" onSubmit={e=>{e.preventDefault();update({q:q.trim()})}}>
        <input type="search" aria-label="搜索应收" value={q} onChange={e=>search(e.target.value)} maxLength={120} placeholder="客户、品牌、单号、SKU、标签或负责人" disabled={busy}/>
        <Button type="submit" kind="primary" disabled={busy}>查询</Button><Button onClick={clear} disabled={busy}>清除筛选</Button>
      </form>}
      {notice&&<p className="cd-note" role="status">{notice}</p>}
      {!split&&!candidates&&draft&&data?.access.sales&&canWrite&&<section className="cd-draft">
        <div className="between"><b>未提交的跟进草稿 · {draft.bill}</b>
          <Button kind="link" disabled={busy} onClick={()=>preserve(null)}>丢弃草稿</Button></div>
        <textarea aria-label="未提交的跟进草稿" readOnly value={draft.note}/>
        {draft.next_at&&<span>原计划提醒 {draft.next_at.replace('T',' ')}</span>}
        <small>草稿仅保留在本窗口。若仍由你跟进，重新打开本单“记录跟进”可复查后提交。</small>
      </section>}
      {loading&&<p role="status">正在读取…</p>}
      {error&&<p role="alert">{error}<Button kind="link" onClick={retry}>重试</Button></p>}
      {data&&<>
        {data.dual&&<p className="cd-note">双人审批已开启。确认应收、凭证核销、跨月复核与分账须由另一位有权限的员工复核后生效。</p>}
        {candidates?<Candidates data={data} open={onSales} query={scope} set={narrow}/>:split?<Split key={JSON.stringify([day,acct,values.client])} {...{data,account:acct,client:values.client,clear,setDay,submit,busy,canWrite,pageHistory,setEditing}}/>:
          <fieldset className="stack cd-pool" disabled={busy}>
            <Queue {...{data,session,filters:values,set:update,clear,submit,busy,onSales,draft,setEditing}}/>
          </fieldset>}
      </>}
    </div>
  </Drawer>
}
