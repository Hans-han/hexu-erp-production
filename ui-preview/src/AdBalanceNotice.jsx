import React from 'react'
import {IconAlertTriangle,IconWallet} from '@tabler/icons-react'
import {Button} from './ui.jsx'
import './adBalanceNotice.css'

export default function AdBalanceNotice({runways,day,historical=false,loading=false,onRetry,onView,onFilter}){
 const known=Array.isArray(runways)
 const low=known?runways.filter(r=>r?.alert===true).length:0
 const cleared=known?runways.filter(r=>r?.alert===false).length:0
 const pending=known?runways.length-low-cleared:0
 const empty=known&&!runways.length
 const tone=low?'urgent':pending||!known||empty?'pending':'normal'
 return <section className="balance-notice" data-tone={tone} aria-label={historical?'历史余额预警':'余额预警'}>
   <div className="balance-notice__lead">
    <span className="balance-notice__icon" aria-hidden="true">{low||pending?<IconAlertTriangle size={22}/>:<IconWallet size={22}/>}</span>
    <div>
     <h2>{historical?'历史余额预警':'余额预警'} {day&&<small>{day} · 北京时间</small>}</h2>
     <p role="status">{loading?'正在核对单户余额与近七日消耗…':
       !known?'暂时无法核实余额状态。':empty?'此范围没有可核对的账户。':
       low?low+' 户余额不足 2 天，优先核对或补充余额。':
       !cleared?'当前范围无可判定的账户，不能判断余额是否充足。':
       pending?'已核实的账户未触发预警，其他账户仍待核。':'当前所选账户均未触发预警。'}</p>
    </div>
    {onView&&<Button className={low?'ab-low':''} kind={low?'primary':'soft'} onClick={onView}>{low?'查看预警账户':'打开余额预警'}</Button>}
    {!known&&!loading&&onRetry&&<Button kind="soft" onClick={onRetry}>重试读取</Button>}
   </div>
   {known&&!empty&&<div className="balance-notice__metrics">
    {[['low','不足 2 天',low],['pending','待核',pending],['ok','未触发',cleared]].map(([key,label,count])=>
      <div className="balance-notice__metric" key={key} data-state={key}>
       {count>0&&onFilter?<button type="button" onClick={()=>onFilter(key)}>{label} <b>{count} 户</b></button>:
         <span>{label} <b>{((key==='low'||key==='ok')&&!low&&!cleared)?'—':count+' 户'}</b></span>}
      </div>)}
   </div>}
   <small className="balance-notice__basis">仅用已核实的单户余额和完整的前 7 日全域消耗；余额低于日均的 2 倍才预警。不把竞价参考或共享钱包算入单户余额；今日余额超过 4 小时、缺报或归属冲突均待核。</small>
 </section>
}
