import React,{useState} from 'react'
import {post} from './liveApi.js'
import {Button,money,number} from './ui.jsx'

export default function SalesOwnerReview({review,go,onSaved}){
 const [show,open]=useState(false)
 const [picked,pick]=useState(null), [owner,choose]=useState(''), [evidence,write]=useState('')
 const [confirm,check]=useState(false), [busy,wait]=useState(false), [error,fail]=useState('')
 if(!review)return null
 const current=review.rows?.find(r=>r.line_id===picked)
 const canChoose=review.owners?.length>0
 async function save(e){
  e.preventDefault()
  if(busy||!current||!confirm||!owner||!evidence.trim())return
  wait(true);fail('')
  try{
   const reply=await post('/api/local-owner-review',{
    line_id:current.line_id,token:current.token,revision:current.revision,owner,evidence:evidence.trim(),confirmed:true
   })
   if(!reply?.ok||reply.owner!==owner)throw Error('未确认保存，请先刷新核对。')
   pick(null);onSaved('已确认 '+current.order_no+' 的当前商品行归属：'+reply.owner)
  }catch(e){fail(e.message||'确认未完成，请刷新后核对。')}
  finally{wait(false)}
 }
 return <section className="ls-owner-drill ls-owner-review" aria-label="销售负责人核对">
  <header className="between"><div><h3>待核销售负责人 · {number(review.count)} 行</h3>
   <p className="sub">只统计当前筛选的已完成商品行。采用吉客云明确销售员或已核准凭据，不按客户、店铺猜人。确认仅供本机经营归因，不改变员工可见订单、原单或财务凭证。</p>
  </div><Button kind="soft" aria-expanded={show} onClick={()=>open(!show)}>{show?'收起待分配明细':'核对未分配订单'}</Button></header>
  {show&&<div className="ls-owner-drill-content">
   {!review.count?<p>当前筛选没有待确认的已完成商品行。</p>:<>
    {!canChoose&&<p className="ls-warn">暂无启用的销售负责人。请先在「账号管理」绑定销售负责人。</p>}
    <p className="sub">先展示 {number(review.rows?.length||0)} 行；原单变更的旧确认优先，其余按已知金额从高到低。每次只确认一个商品行。</p>
    <div className="table-wrap"><table aria-label="待分配商品行"><thead><tr><th>吉客云销售单</th><th>下单日 / 商品</th><th>已知金额</th><th>归属状态</th><th>操作</th></tr></thead>
     <tbody>{review.rows.map(r=><tr key={r.line_id}><th scope="row">
       <Button kind="link" disabled={busy} onClick={()=>go({page:'trade',view:'orders',q:r.order_no})}>{r.order_no}</Button>
      </th><td>{r.day||'缺下单日'} · {r.goods_name}<small>{r.sku}</small></td><td>{r.amount==null?'缺金额':money(r.amount)}</td>
      <td>{r.stale?'旧确认待复核':'未分配'}{r.stale&&<small>{[r.prior,r.prior_actor].filter(Boolean).join(' · ')}</small>}</td>
      <td><Button kind="link" disabled={!canChoose||busy} onClick={()=>{pick(r.line_id);choose('');write('');check(false);fail('')}}>确认负责人</Button></td></tr>)}</tbody>
    </table></div>
    {current&&<form onSubmit={save} className="ls-bar" aria-label="确认当前商品行负责人">
     <strong>{current.order_no} · {current.goods_name}</strong>
     <label>订单销售负责人<select required disabled={busy} value={owner} onChange={e=>{choose(e.target.value);check(false)}}><option value="">请选择</option>{review.owners.map(v=><option key={v}>{v}</option>)}</select></label>
     <label>确认依据<input required value={evidence} maxLength={180} onChange={e=>{write(e.target.value);check(false)}} placeholder="如销售交接单号或有据的分配记录"/></label>
     <label><span><input type="checkbox" checked={confirm} onChange={e=>check(e.target.checked)}/> 我已核对原单及负责人证据</span></label>
     <Button type="submit" kind="primary" disabled={busy||!confirm||!owner||!evidence.trim()}>保存本行归属</Button>
    </form>}
    {error&&<p role="alert">{error}</p>}
   </>}
  </div>}
 </section>
}
