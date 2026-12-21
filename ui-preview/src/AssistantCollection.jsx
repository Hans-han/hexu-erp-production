import React,{useState} from 'react'
import {Button,money} from './ui.jsx'
import {useRead} from './liveApi.js'
import {hasModule} from './moduleAccess.js'
import './assistantCollection.css'

const path='/api/collection-desk'
const filters={all:'全部状态',open:'未收齐',mine:'我认领的',follow:'今天需跟进',late:'已逾期',near:'三天内到期',pending:'待确认或复核',free:'待认领',closed:'已结清'}
const sources={restricted:'仅显示内部应收',stale:'吉客云快照已超过 24 小时',error:'吉客云同步异常',unconfigured:'吉客云财务未接入',ready:'含吉客云快照'}
const yuan=value=>Number.isSafeInteger(value)?money(value):'—'

export function canReadCollection(session,split=false){
  const desk=hasModule(session,'assistant')&&hasModule(session,'collection')&&
    !session.ad_scoped&&session.desk_access?.includes(path)&&
    ['admin','finance','operations','editor'].includes(session.role)
  return !!desk&&(!split||!!session.agent_feed&&hasModule(session,'ads')&&
    (session.role==='admin'||session.role==='editor'&&session.localContext==='sample'))
}

// Only forward a short, explicit search term. Free-form conversation and prior
// answers never become URL parameters, prompts, or Feishu receipt contents.
export function collectionQuestion(text,day){
  const prompt=text.trim().replace(/^(?:请)?(?:帮我)?(?:查询|查一下|查看|查|看一下|看)?\s*/, '').replace(/[?？]$/,'')
  const match=prompt.match(/^(应收池|我的应收(?:池)?|逾期应收(?:池)?|(?:千川)?(?:回款)?分账(?:明细|记录)?)(?:[\s:：，,]+(.*))?$/)
  if(!match)return null
  const terms=(match[2]||'').trim().split(/\s+/)
  const split=match[1].includes('分账')
  if(split){
    let paid=''
    if(/^\d{4}-\d{2}-\d{2}$/.test(terms[0]))paid=terms.shift()
    else if(terms[0]==='今天'&&day){paid=day;terms.shift()}
    return {split,day:paid,q:terms.join(' ')}
  }
  const labels={'我的':'mine','逾期':'late','已逾期':'late','未收齐':'open','待认领':'free','今日跟进':'follow','待复核':'pending','已结清':'closed'}
  const filter=match[1].startsWith('我的')?'mine':match[1].startsWith('逾期')?'late':
    Object.hasOwn(labels,terms[0])?labels[terms.shift()]:'all'
  return {split,filter,q:terms.join(' ')}
}

export function collectionPath({split,q,day,filter},offset){
  const params=split?{view:'assistant_split',day}:{view:'assistant_pool',filter}
  return path+'?'+new URLSearchParams({...params,q,offset})
}

export default function AssistantCollection({initial,session,blocked}){
  const [draft,edit]=useState(initial),[active,apply]=useState(initial)
  const [offset,page]=useState(0),[warning,warn]=useState('')
  const {split}=initial,allowed=canReadCollection(session,split)
  const {loading,error,data,retry}=useRead(allowed?collectionPath(active,offset):'')
  if(!allowed)return <p className="ea-alert" role="alert">当前岗位未开通此项查询。</p>
  const dirty=active.q!==draft.q||active.filter!==draft.filter||active.day!==draft.day
  function submit(e){
    e.preventDefault()
    if(blocked(draft.q))return warn('请先去掉密钥，再输入查询条件。')
    warn('')
    if(!dirty&&!offset)retry()
    page(0)
    apply({...draft,q:draft.q.trim()})
    edit({...draft,q:draft.q.trim()})
  }
  const title=split?'千川分账明细':'应收池'
  const valid=data?.view===(split?'assistant_split':'assistant_pool')&&Array.isArray(data.rows)
  return <section className="ea-block ea-collection stack" aria-label={title+'只读结果'}>
    <div className="between"><h3>{title}</h3><small>仅在 ERP 内查阅</small></div>
    <form onSubmit={submit}>
      <label>{split?'客户、完整账户或流水号':'客户、单号、品牌或负责人'}
        <input value={draft.q} type="search" autoComplete="off" maxLength={120} onChange={e=>{warn('');edit({...draft,q:e.target.value})}}/></label>
      {split?<label>到账日（可留空）<input type="date" value={draft.day} onChange={e=>edit({...draft,day:e.target.value})}/></label>:
        <label>应收状态<select value={draft.filter} onChange={e=>edit({...draft,filter:e.target.value})}>
          {Object.entries(filters).map(([k,v])=><option key={k} value={k}>{v}</option>)}
        </select></label>}
      <Button type="submit" kind="primary" disabled={loading}>查询</Button>
    </form>
    {warning?<p role="alert" className="ea-alert">{warning}</p>:
      dirty?<small role="status">条件已修改，点击查询更新结果。</small>:
      loading?<p role="status">正在读取{title}…</p>:
      error||!valid?<p role="alert">未能读取{title}，请核对查询条件与岗位权限。<Button kind="link" onClick={retry}>重试</Button></p>:
      <>
        <div>
          <strong>{split?'分配合计':'可催收余额'} {yuan(data.amount)}</strong> · 全部匹配 {data.total} {split?'条':'笔'}
          {split?<p>按匹配账户的分配行统计。同一流水可分至多个账户。</p>:
            <p>{data.today} · {sources[data.source]||'请核对数据来源'} · 已逾期 {data.late} 笔，待核 {data.pending} 笔。待核及多收款不抵扣余额。</p>}
        </div>
        {!data.rows.length&&<small>{offset?'本页已无结果，请返回上一页。':'没有匹配记录。'}</small>}
        <ul>{data.rows.map((row,i)=><li key={i}>
          <div className="between"><b>{row.client||'未标明客户'}</b>
            <strong>{split?yuan(row.amount):row.active?yuan(row.outstanding):row.status}</strong></div>
          {split?<small>{row.paid_on} · 账户 {row.account} · 流水 {row.ref}</small>:
            <small>{row.origin} · {row.bill} {row.brand} · {row.owner||'未认领'}{row.due&&' · 到期 '+row.due}{row.active&&' · '+row.status}</small>}
        </li>)}</ul>
        {(offset>0||data.total>data.limit)&&<div className="between">
          <Button disabled={!offset} onClick={()=>page(Math.max(0,offset-data.limit))}>上一页</Button>
          <small>第 {Math.floor(offset/data.limit)+1} 页</small>
          <Button disabled={offset+data.limit>=data.total} onClick={()=>page(offset+data.limit)}>下一页</Button>
        </div>}
      </>}
  </section>
}
