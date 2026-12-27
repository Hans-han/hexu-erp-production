import React,{useState} from 'react'
import {Button,Tag,number} from './ui.jsx'
import {actions,priority,isPlan,today,ruleTasks,taskView} from './localOrderFlow.js'

const choices=values=>values.map(v=><option key={v}>{v}</option>)
const due=(r,day)=>!r.done&&r.day<day
export function OrderFields({feature,row,match,stale}){
 const [review,select]=useState(match?.review||'待核对')
 const [confirm,setConfirm]=useState(false)
 const canPack=!stale&&row?.packing_hold===''&&row.logistics_evidence==='current'
 const history=row?.logistics_evidence==='historical'
 const hold=stale?'订单快照过期，需重新同步':row?.packing_hold||'缺少当前快照的物流凭据'
 const evidenceAt=history&&row.logistics_observed_at?'（'+row.logistics_observed_at.slice(0,16)+'）':''
 const packing=feature==='自发货管理'
 const mark=feature==='订单标发'
 const plan=isPlan(feature)
 const options=packing?['待核对发货方式',...(canPack?['自发货备货','备货完成']:[]),'转仓库核对']:actions
 if(mark)return <>
   {row.candidate?<><Tag tone="green">满足本地预检条件</Tag>
      <label>本机核对凭据编号<input required name="evidence" maxLength={80} pattern=".*\S.*" defaultValue={match?.evidence} placeholder="如仓库复核记录号，不填地址或电话"/></label></>:
     <p className="live-warn">{row.shipping_hold||'未满足标发条件'}{evidenceAt}，仅可保存待复核记录。</p>}
   <label className="row"><input required type="checkbox" checked={confirm} onChange={e=>setConfirm(e.target.checked)}/>已查看订单和运单，仅登记本地检查结果</label>
   <input type="hidden" name="action" value={row.candidate?'标发预检完成':'标发待复核'}/>
   <Button kind="primary" type="submit" disabled={!confirm}>{row.candidate?'保存本地预检凭据':'登记待复核'}</Button>
 </>
 return <>
   {packing&&!canPack&&<p className="live-warn" role="status">{hold}{evidenceAt}。请先核对发货方式或转仓库核对，暂不能登记备货。</p>}
   <label>{packing?'备货状态':'处理事项'}<select name="action" defaultValue={match?.action} disabled={!!match?.rule_id}>{choices(options)}</select></label>
   {match?.rule_id&&<input type="hidden" name="action" value={match.action}/>}
   {feature==='订单管理'&&<label>本机核对结果<select name="review" value={review} onChange={e=>select(e.target.value)}>{choices(['待核对','核对通过','发现差异'])}</select></label>}
   {plan&&<>
     <label>计划标题<input name="title" maxLength={80} defaultValue={match?.title||''} placeholder="留空使用处理事项"/></label>
     <div className="lop-plan-fields"><label>跟进日期<input type="date" name="day" required defaultValue={match?.day||today()}/></label>
       <label>优先级<select name="priority" defaultValue={match?.priority}>{choices(priority)}</select></label></div>
   </>}
   {feature!=='平台订单'&&<label>{review==='发现差异'?'差异说明（必填）':'核对备注'}<input name="note" maxLength={180} required={review==='发现差异'} defaultValue={match?.note} placeholder="不填写收件人、电话或地址"/></label>}
   <Button kind="primary" type="submit">{plan?'保存到运营待办':packing?'保存本地备货记录':'保存核对记录'}</Button>
 </>
}

export function RulePreview({rule,data,drafts,locked,generate,clear}){
 const [day,date]=useState(today),[level,rank]=useState('常规')
 const tasks=ruleTasks(rule,data.rows,drafts,day,level)
 return <div className="lop-preview">
   <div><strong>{rule.action} · 匹配 {number(data.total)} 单</strong>
     <p>只为本页未生成的订单创建待办。已完成或已存在的任务不会重复创建。</p></div>
   <div className="row">
    <label>跟进日期 <input type="date" value={day} onChange={e=>date(e.target.value)}/></label>
    <select aria-label="待办优先级" value={level} onChange={e=>rank(e.target.value)}>{choices(priority)}</select>
    <Button kind="primary" disabled={locked||!day||!tasks.length} onClick={()=>generate(tasks)}>生成本页 {tasks.length} 条待办</Button>
    <Button kind="link" onClick={clear}>退出试算</Button>
   </div>
 </div>
}

export function TaskList({rows,locked,record,drafts,edit,go}){
 const [mode,view]=useState('all'),[q,search]=useState(''),[size,show]=useState(10)
 const day=today(),items=taskView(rows,mode,q,day)
 return <>
  <div className="lop-task-toolbar">
   <div><b>我的跟进</b> · 未完成 {number(rows.filter(r=>!r.done).length)} · 逾期 {number(rows.filter(r=>due(r,day)).length)}</div>
   <div className="row">
    <input type="search" value={q} aria-label="搜索个人待办" placeholder="搜索标题、订单号或备注" onChange={e=>{search(e.target.value);show(10)}}/>
    <select aria-label="跟进进度" value={mode} onChange={e=>{view(e.target.value);show(10)}}>
     {Object.entries({all:'全部进度',open:'未完成',late:'已逾期',today:'今天跟进',done:'已完成'}).map(([k,v])=><option key={k} value={k}>{v}</option>)}
    </select>
   </div>
  </div>
  {!items.length&&<p className="sub">{!rows.length?'暂无本地记录。可新建计划，也可从下方订单安排跟进。':'没有匹配的跟进记录。'}</p>}
  {items.slice(0,size).map(d=><div className="between lop-part" key={d.id}>
    <div><Tag tone={d.done?'green':due(d,day)||d.priority==='紧急'?'amber':'gray'}>{d.done?'已完成':due(d,day)?'已逾期':d.priority}</Tag>{' '}
     <b>{d.title||d.action}</b><div className="sub">{[d.day,d.rule_id?'规则生成':d.feature,d.order_no&&'销售单 '+d.order_no,d.goods_name,d.note].filter(Boolean).join(' · ')}</div>
    </div>
    <div className="row">
      {d.order_no&&go&&<Button kind="link" onClick={()=>go({page:'trade',view:'orders',q:d.order_no})}>查看销售单</Button>}
      <Button kind="link" disabled={locked} onClick={()=>edit(d)}>编辑</Button>
      <Button kind="soft" disabled={locked} onClick={()=>record(drafts.map(v=>v.id===d.id?{...v,done:!d.done}:v))}>{d.done?'恢复':'完成'}</Button>
      <Button kind="link" disabled={locked} onClick={()=>record(drafts.filter(v=>v.id!==d.id))}>移除</Button>
    </div>
  </div>)}
  {items.length>size&&<Button kind="link" onClick={()=>show(size+10)}>再看 10 条</Button>}
 </>
}
