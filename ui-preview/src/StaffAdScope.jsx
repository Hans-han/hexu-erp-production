import React,{useState} from 'react'
import {Button} from './ui.jsx'
import {useRead} from './liveApi.js'

export const scopePath='/api/staff/ad-scope'

function target(data,member){
  return data.users.find(u=>u.id===member.user_id&&u.username===member.name&&u.role===member.role)
}

export function verifyScope(data,member,body,result){
  const saved=target(data,member)
  if(!result?.ok||!saved||saved.version!==body.expected_version+1||result.version!==saved.version||
      !!saved.restricted!==body.restricted||JSON.stringify(saved.grants)!==JSON.stringify(body.grants)){
    throw Error('授权回读不一致')
  }
}

function ScopeForm({member,user,accounts,save,cancel,busy,unified}){
  const [query,search]=useState('')
  const [restore,setRestore]=useState(false)
  const [error,fail]=useState('')
  const [unknown,stop]=useState(false)
  const [ack,confirm]=useState(false)
  // Missing key means no access. An empty array is reserved for an explicit
  // all-accounts grant (including accounts added to this client in future).
  const [selection,select]=useState(()=>new Map(user.grants.map(g=>[g.client,g.accounts])))
  const customers=new Map()
  for(const row of accounts){
    if(!customers.has(row.client))customers.set(row.client,[])
    customers.get(row.client).push(row)
  }
  const choices=[...selection]
  const all=choices.filter(([,ids])=>!ids.length).length
  const specific=choices.reduce((n,[,ids])=>n+ids.length,0)
  const term=query.trim().toLowerCase()
  const visible=[...customers].filter(([name,rows])=>name.toLowerCase().includes(term)||
    rows.some(r=>r.account_id.toLowerCase().includes(term)))
  const invalid=choices.some(([name,ids])=>!customers.has(name)||
    ids.some(id=>!customers.get(name).some(r=>r.account_id===id)))
  const apply=next=>{select(next);confirm(false);fail('')}
  const toggle=(client,id,checked)=>{
    const next=new Map(selection)
    if(id===null){
      if(checked)next.set(client,[])
      else next.delete(client)
    }else{
      const previous=selection.get(client)||[]
      const ids=checked?[...previous,id]:previous.filter(x=>x!==id)
      if(ids.length)next.set(client,ids)
      else next.delete(client)
    }
    apply(next)
  }
  const submit=async e=>{
    e.preventDefault()
    if(busy||unknown||!ack||(!restore&&invalid))return
    fail('')
    const reason=new FormData(e.currentTarget).get('reason').trim()
    if(!reason)return fail('请填写授权原因')
    const grants=restore?[]:choices.map(([client,accounts])=>({client,accounts}))
    try{
      await save(scopePath,{username:member.name,reason,restricted:!restore,grants,
        expected_version:user.version,staff_version:member.version})
    }catch(err){
      if(err.status===400||err.status===403)return fail(err.message)
      stop(true)
      fail(err.status===409?'授权或岗位已变化，请返回刷新后重新核对。':'未确认授权结果，请返回刷新并核对范围，切勿重复提交。')
    }
  }
  return <form className="staff-form" onSubmit={submit} autoComplete="off">
    <h3>广告范围 · {member.name}</h3>
    <fieldset disabled={busy}>
      <p className="staff-hint">限定后仅开放指定客户的广告数据，不再进入完整工作台。{member.role==='operations'&&'运营仍可在授权范围内核对日耗。'}保存将立即结束该员工的登录会话。</p>
      {!!user.restricted&&<label className="staff-ack"><input type="checkbox" checked={restore}
        onChange={e=>{setRestore(e.target.checked);confirm(false)}}/>{unified?'解除限定，授予全部管理员权限':'解除限定，恢复原岗位全部权限'}</label>}
      {restore&&unified&&<p className="staff-warning">该账号将可管理财务、开票和员工账号，并查看其他客户的数据。</p>}
      {!restore&&<>
        <div className="between"><strong>整户客户 {all} 家 · 单独账户 {specific} 个</strong>
          <Button kind="link" disabled={!selection.size} onClick={()=>apply(new Map())}>清空选择</Button></div>
        {invalid&&<p role="alert">原授权中有账户归属已变化。请清空选择，按当前客户重新分配。</p>}
        <label>查找客户或账户<input type="search" value={query} onChange={e=>search(e.target.value)}
          placeholder="输入客户名或部分账户 ID"/></label>
        <div className="staff-scope-list">
          {visible.map(([client,rows])=>{
            const ids=selection.get(client)
            const whole=ids?.length===0
            return <details key={client}>
              <summary>{client} · {whole?'整户':(ids?.length||0)+' / '+rows.length}</summary>
              <label className="staff-ack"><input type="checkbox" checked={whole}
                onChange={e=>toggle(client,null,e.target.checked)}/>整户授权，含未来新增账户</label>
              {rows.map(r=><label key={r.account_id} className="staff-ack">
                <input type="checkbox" checked={whole||!!ids?.includes(r.account_id)} disabled={whole}
                  onChange={e=>toggle(client,r.account_id,e.target.checked)}/>
                {r.account_id} · {r.product}</label>)}
            </details>
          })}
          {!visible.length&&<small>{term?'未找到客户或账户，已有选择保持不变。':'广告账本尚无已归属的客户账户，请先核对账户归属。'}</small>}
        </div>
        {!!selection.size&&<details><summary>核对全部已选范围</summary>{choices.map(([name,ids])=>
          <p key={name}>{name} · {ids.length?ids.join('、'):'整户，含未来新增账户'}</p>)}</details>}
      </>}
      <label>授权原因<input name="reason" required maxLength={200} placeholder="例如负责该客户本月的广告跟进"/></label>
      <label className="staff-ack"><input type="checkbox" required checked={ack} onChange={e=>confirm(e.target.checked)}/>
        {restore?(unified?'确认解除广告限定并授予全部管理员权限':'确认取消客户限制，恢复原岗位权限'):selection.size?'已核对全部选择，确认仅授权以上范围':'确认限定为无客户权限，员工将看不到任何账户'}</label>
      {error&&<p role="alert">{error}</p>}
      <div className="row">
        <Button type="submit" kind="primary" disabled={busy||unknown||(!restore&&invalid)}>
          {busy?'正在核对授权…':restore?(unified?'确认授予管理员权限':'确认恢复岗位'):'保存广告范围'}</Button>
        <Button onClick={cancel}>返回列表</Button>
      </div>
      {!!user.history.length&&<details><summary>最近授权记录</summary>{user.history.map(h=>
        <p key={h.version}>{h.changed_at} UTC · {h.actor} · {h.restricted?'限定 '+h.grants.length+' 家':'恢复岗位'} · {h.reason}</p>)}</details>}
    </fieldset>
  </form>
}

export default function StaffAdScope({member,...props}){
  const {data,loading,error}=useRead(scopePath)
  const user=data&&target(data,member)
  if(loading)return <p role="status">正在读取广告授权…</p>
  if(!user||!!user.restricted!==!!member.ad_scoped)return <>
    <p role="alert">{error||'账号或岗位已变化，请返回刷新。'}</p>
    <Button onClick={props.cancel}>返回列表</Button>
  </>
  return <ScopeForm {...{member,user,accounts:data.accounts,...props}}/>
}
