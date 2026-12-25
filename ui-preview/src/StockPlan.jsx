import React,{useEffect,useState} from 'react'
import {useRead,post} from './liveApi.js'
import {Button,Tag,number} from './ui.jsx'
import {boundMeasure} from './groupChange.js'
import './stockPlan.css'

const path='/api/trade/stock-plan'
const stamp=value=>value?.replace('T',' ').slice(0,19)
const states={idle:'未预占',held:'临时预占',confirmed:'配额已确认'}
const sameLines=(rows,items)=>rows.length===items.length&&
  items.every(item=>rows.some(r=>r.sku===item.sku&&r.capacity===item.capacity))

export function StockPlan({group,stock}){
  const [opened,open]=useState(false)
  const [draft,setDraft]=useState({})
  const [editing,setEditing]=useState(false)
  const [receipt,setReceipt]=useState(null)
  const [review,setReview]=useState(null)
  const [error,setError]=useState('')
  const [busy,setBusy]=useState(false)
  const [notice,setNotice]=useState(null)
  const code=group.code
  const request=useRead(opened?path+'?'+new URLSearchParams({group_code:code}):'',{
    auto:true,paused:busy||!!review||editing,
    validate(current){
      if(current.group_code!==code||!Object.hasOwn(states,current.state)||!Array.isArray(current.items)
          ||(current.state==='held'&&!current.hold?.hold_id))throw new Error('团次状态异常。')
      return current
    }
  })
  const status=request.data
  const held=status?.state==='held', confirmed=status?.state==='confirmed'
  const counts=held||confirmed?Object.fromEntries(status.items.map(r=>[r.sku,String(r.capacity)])):draft
  const items=group.items.map(({sku})=>({sku,capacity:Number(counts[sku])}))
  const invalid=items.some(({sku,capacity})=>!/^\d+$/.test(counts[sku])||capacity<1||capacity>100000000)
  const unbound=group.items.some(i=>!i.jackyun_binding)
  // Reconcile a submitted change only against its first fresh read, never a later tick.
  useEffect(()=>{
    if(!receipt||!status)return
    const {action,saved,items}=receipt
    const expected={hold:'held',release:'idle',confirm:'confirmed'}[action]
    if(status.state!==expected||saved?.group_code!==code||saved?.count!==items.length
        ||(action==='hold'&&saved.hold_id!==status.hold.hold_id)
        ||!sameLines(status.items,action==='release'?[]:items)){
      setError('提交后的状态与计划不一致，请核对当前记录，勿重复提交。')
    }else{
      const message={hold:'已核对预占数量，请再次核对库存后确认配额。',release:'已核对，预占已释放。',confirm:'已核对，ERP 配额已生效。'}[action]
      setNotice({status,message})
    }
    setReceipt(null)
  },[receipt,status,code])

  async function run(action){
    if(busy||receipt||request.stale||!status)return
    setBusy(true);setReview(null);setError('');setNotice(null)
    try{
      if(action==='review'){
        const result=await post(path,{action,group_code:code,items})
        if(result.group_code!==code||!sameLines(result.items,items)||result.hold?.hold_id!==status.hold?.hold_id
           ||stamp(result.starts_at)!==stamp(group.starts_at)||stamp(result.ends_at)!==stamp(group.ends_at)
           ||result.client!==group.client||result.items.some(line=>!group.items.some(item=>
             item.sku===line.sku&&item.jackyun_binding?.quantityId===line.quantity_id))){
          request.retry()
          throw new Error('预占或团次已变化，请核对后重新打开团次。')
        }
        setReview(result)
        return
      }
      const payload={action,group_code:code,confirmed:true}
      if(action!=='release')Object.assign(payload,{items,revision:review.revision})
      if(held)payload.hold_id=status.hold.hold_id
      const saved=await post(path,payload)
      setDraft(counts)
      setEditing(false)
      request.retry()
      setReceipt({action,saved,items})
    }catch(e){
      if(action!=='review'||e.status===409)request.retry()
      setError(e.message)
    }finally{setBusy(false)}
  }
  return <section className="gs-stock-plan" aria-label="ERP 库存计划" aria-busy={busy}>
    <div className="between">
      <strong>ERP 库存计划</strong>
      {status&&<Tag tone={confirmed?'green':held?'amber':'gray'}>{states[status.state]}</Tag>}
      {!opened&&<Button onClick={()=>open(true)}>库存预占与确认</Button>}
    </div>
    {(busy||request.loading)&&<p role="status">正在核对计划…</p>}
    {(request.error||request.stale)&&<p role="alert" className="live-warn">
      {receipt?'已提交，但未能核实结果，勿重复提交。':'暂时无法核对库存计划。'}
      <Button kind="link" onClick={request.retry}>重试读取</Button>
    </p>}
    {error&&<p role="alert" className="live-warn">{error}</p>}
    {notice&&notice.status===status&&<p role="status">{notice.message}</p>}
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
                setDraft({...counts,[sku]:e.target.value.trim()});setEditing(true);setReview(null);setError('');setNotice(null)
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
      {!confirmed&&!receipt&&!request.stale&&<div className="row">
        <Button disabled={busy||unbound||invalid} onClick={()=>run('review')}>核对计划库存</Button>
        {held&&<Button disabled={busy} onClick={()=>run('release')}>释放预占</Button>}
        {review?.can_confirm&&<Button kind="primary" disabled={busy||invalid||unbound}
          onClick={()=>run(held?'confirm':'hold')}>{held?'确认整团配额':'预占 15 分钟'}</Button>}
      </div>}
    </>}
  </section>
}
