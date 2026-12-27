import test from 'node:test'
import assert from 'node:assert/strict'
import {applies,personalRecord,ruleTasks,sameRule,taskView} from '../src/localOrderFlow.js'

const row={order_no:'T1',key:'line-1',source_ref:'ref-1',status:'待审核',warehouse:'一仓',ordered_at:'2026-12-24 23:59:59',
  tracking_no:'PRIVATE-WAYBILL',web_order_no:'PRIVATE-ID',items:[{goods_name:'商品'}]}
const rule={id:'one',status:'待审核',warehouse:'一仓',order_from:'2026-12-23',order_to:'2026-12-24',action:'核对物流'}

test('rule preview uses the full predicate and generates at most one task per rule and order',()=>{
 const rows=[row,row,{...row,key:'2',status:'审核中'},{...row,key:'3',warehouse:'二仓'},{...row,key:'4',ordered_at:'2026-12-25 00:00:00'}]
 const tasks=ruleTasks(rule,rows,[],'2026-12-26','优先')
 assert.equal(tasks.length,1)
 assert.equal(tasks[0].feature,'运营待办')
 assert.equal(tasks[0].order_no,'T1')
 assert.equal(tasks[0].rule_id,'one')
 assert.equal(ruleTasks(rule,rows,[{...tasks[0],done:true}],'2026-12-26','紧急').length,0)
 assert.ok(sameRule(rule,{...rule,id:'another'}))
 assert.doesNotMatch(JSON.stringify(tasks),/PRIVATE/)
})

test('personal work list includes plans, tasks, completion and date filters',()=>{
 const plan=personalRecord('运营计划',row,{day:'2026-12-25',priority:'常规',title:'检查供货'})
 const next=personalRecord('运营待办',row,{day:'2026-12-26',priority:'紧急',title:'复核物流'})
 const done={...plan,done:true}
 const list=[next,plan,done]
 assert.deepEqual(taskView(list,'open','','2026-12-26'),[plan,next])
 assert.deepEqual(taskView(list,'late','','2026-12-26'),[plan])
 assert.deepEqual(taskView(list,'today','','2026-12-26'),[next])
 assert.deepEqual(taskView(list,'done','供货','2026-12-26'),[done])
 assert.equal(personalRecord('运营计划',null,{day:'2026-12-27'},plan).id,plan.id)
 assert.equal(personalRecord('运营计划',null,{day:'2026-12-27'},done).done,false)
})

test('shipping and review records are local and do not survive as verified when the source changes',()=>{
 const record=personalRecord('订单标发',row,{action:'标发预检完成',evidence:'本机-01'})
 assert.ok(applies(record,row))
 assert.equal(applies(record,{...row,source_ref:'ref-2'}),false)
 assert.doesNotMatch(JSON.stringify(record),/PRIVATE/)
 const changed=personalRecord('订单标发',{...row,source_ref:'ref-2'},{action:'标发待复核'},record)
 assert.equal(changed.evidence,undefined)
 assert.equal(changed.id,record.id)
})

test('a different first item does not reissue the same order task or suppress unrelated work',()=>{
 const day='2026-12-26'
 const first=ruleTasks(rule,[row],[],day,'常规')[0]
 const changed={...row,key:'line-2',source_ref:'new'}
 assert.equal(ruleTasks(rule,[changed],[{...first,done:true}],day,'常规').length,0)
 assert.equal(ruleTasks(rule,[row,changed],[],day,'常规').length,1)
 assert.equal(ruleTasks({...rule,id:'two'},[changed],[first],day,'常规').length,1)
 assert.equal(ruleTasks(rule,[{...changed,order_no:'T2'}],[first],day,'常规').length,1)
 const manual=personalRecord('运营计划',row,{day,priority:'常规',title:'核对订单'})
 assert.equal(ruleTasks(rule,[changed],[manual],day,'常规').length,1)
})
