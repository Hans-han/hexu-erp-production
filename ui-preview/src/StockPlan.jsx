import React,{useState} from 'react'
import {api,post} from './liveApi.js'
import {Button,Tag,number} from './ui.jsx'
import {boundMeasure} from './groupChange.js'
import './stockPlan.css'

const path='/api/trade/stock-plan'
const stamp=value=>value?.replace('T',' ').slice(0,19)
const states={idle:'未预占',held:'临时预占',confirmed:'配额已确认'}
const sameLines=(rows,items)=>rows.length===items.length&&
  items.every(item=>rows.some(r=>r.sku===item.sku&&r.capacity===item.capacity))

export function StockPlan({group,stock}){
  const [status,setStatus]=useState(null)
  const [counts,setCounts]=useState({})
  const [review,setReview]=useState(null)
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  const [notice,setNotice]=useState('')
  const held=status?.state==='held', confirmed=status?.state==='confirmed'
  const items=group.items.map(({sku})=>({sku,capacity:Number(counts[sku])}))
  const invalid=items.some(({sku,capacity})=>!/^\d+$/.test(counts[sku])||capacity<1||capacity>100000000)
  const unbound=group.items.some(i=>!i.jackyun_binding)
  const code=group.code

  async function run(action){
    if(busy)return
    setBusy(true);setReview(null);setError('');setNotice('')
    const change=['hold','release','confirm'].includes(action)
    let saved
    try{
      if(action==='review'){
        const result=await post(path,{action,group_code:code,items})
        if(result.group_code!==code||!sameLines(result.items,items)||result.hold?.hold_id!==status.hold?.hold_id
           ||stamp(result.starts_at)!==stamp(group.starts_at)||stamp(result.ends_at)!==stamp(group.ends_at)
           ||result.client!==group.client||result.items.some(line=>!group.items.some(item=>
             item.sku===line.sku&&item.jackyun_binding?.quantityId===line.quantity_id))){
          setStatus(null)
          throw new Error('预占或团次已变化，请刷新后重新打开团次。')
        }
        setReview(result)
        return
      }
      if(change){
        const payload={action,group_code:code,confirmed:true}
        if(action!=='release')Object.assign(payload,{items,revision:review.revision})
        if(held)payload.hold_id=status.hold.hold_id
        saved=await post(path,payload)
      }
      const current=await api(path+'?'+new URLSearchParams({group_code:code}))
      if(current.group_code!==code||!Object.hasOwn(states,current.state)
          ||(current.state==='held'&&!current.hold?.hold_id))throw new Error('团次返回异常，请刷新核对。')
      if(change){
        const expected={hold:'held',release:'idle',confirm:'confirmed'}[action]
        if(current.state!==expected||saved?.group_code!==code||saved?.count!==items.length
            ||(action==='hold'&&saved.hold_id!==current.hold.hold_id)
            ||!sameLines(current.items,action==='release'?[]:items)){
          throw new Error('提交后的状态与计划不一致。')
        }
        setNotice({hold:'已核对预占数量，请再次核对库存后确认配额。',release:'已核对，预占已释放。',confirm:'已核对，ERP 配额已生效。'}[action])
      }
      setStatus(current)
      if(current.state!=='idle')setCounts(Object.fromEntries(current.items.map(r=>[r.sku,String(r.capacity)])))
    }catch(e){
      if(action!=='review')setStatus(null)
      setError(saved?'已提交，但未能核实结果。请重新读取，勿重复提交。':e.message)
    }finally{setBusy(false)}
  }
  return <section className="gs-stock-plan" aria-label="ERP 库存计划" aria-busy={busy}>
    <div className="between">
      <strong>ERP 库存计划</strong>
      {status&&<Tag tone={confirmed?'green':held?'amber':'gray'}>{states[status.state]}</Tag>}
      <Button disabled={busy} onClick={()=>run('status')}>{status||error?'重新读取计划':'库存预占与确认'}</Button>
    </div>
    {busy&&<p role="status">正在核对计划…</p>}
    {error&&<p role="alert" className="live-warn">{error}</p>}
    {notice&&<p role="status">{notice}</p>}
    {status&&<>
      <p className="sub">只占用 ERP 内的计划量，吉客云库存不变。{!confirmed&&!held&&'预占最长 15 分钟，到期或截团自动释放。'}</p>
      {held&&<p>预占到 {stamp(status.hold.expires)}（北京）。修改数量或档期前请先释放。</p>}
      {confirmed&&<p>已确认的配额不能直接撤销或改期。截团后未使用的部分自动释放。</p>}
      {unbound&&!confirmed&&<p role="alert" className="live-warn">团内有手工商品未绑定吉客云库存，暂不能整团预占。</p>}
      {group.items.map(item=>{
        const {sku}=item
        const row=review?.items.find(line=>line.sku===sku)
        const value=counts[sku]??''
        const unit=item.jackyun_binding?boundMeasure(stock,item):''
        return <div className="gs-stock-row" key={sku}>
          <div><b>{item.name}</b><div className="sub">{sku} · {item.warehouse} · {unit}</div></div>
          {held||confirmed?<strong>计划量 {value||'未设置'}</strong>:<label>计划量
            <input aria-label={sku+' 计划量'} type="text" inputMode="numeric" maxLength={9} value={value}
              disabled={busy||unbound} placeholder="正整数" onChange={e=>{
                setCounts({...counts,[sku]:e.target.value.trim()});setReview(null);setError('');setNotice('')
              }}/>
          </label>}
          {row&&<div className="gs-result">
            <div className="sub">吉客云可用 {number(row.snapshot_available)} · 其他团占用 {number(row.reserved_other)} · 尚未扣减订单 {number(row.unreflected)}</div>
            {row.overlap?.length>0&&<div className="sub">同期团号 {row.overlap.join('、')}</div>}
            {row.blocked_reason?<p role="alert">{row.blocked_reason}</p>:<>
              <strong>可分配 {number(row.available)} · 本团还需 {number(row.remaining)}</strong>
              {row.shortage>0&&<p role="alert">还缺 {number(row.shortage)}，请减少计划量后重试。</p>}
            </>}
          </div>}
        </div>
      })}
      {review&&<p className="sub">库存截至 {stamp(review.as_of)}（北京）{review.can_confirm?' · 数量充足':' · 目前不能确认'}</p>}
      {held&&review?.can_confirm&&<p>确认后将锁定整团配额、商品和档期，不能直接撤销。</p>}
      {!confirmed&&<div className="row">
        <Button disabled={busy||unbound||invalid} onClick={()=>run('review')}>核对计划库存</Button>
        {held&&<Button disabled={busy} onClick={()=>run('release')}>释放预占</Button>}
        {review?.can_confirm&&<Button kind="primary" disabled={busy||invalid||unbound}
          onClick={()=>run(held?'confirm':'hold')}>{held?'确认整团配额':'预占 15 分钟'}</Button>}
      </div>}
    </>}
  </section>
}
