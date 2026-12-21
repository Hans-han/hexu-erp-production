import test from 'node:test'
import assert from 'node:assert/strict'
import {workspaceSession,canVisit,hasModule} from '../src/moduleAccess.js'

const base={agent_feed:true,desk_access:['/api/sales-desk','/api/collection-desk','/api/report-delivery','/api/ad-monitor'],desk_writes:['/api/sales-desk']}
test('default or legacy session keeps existing permissions',()=>{
 for(const modules of [null,undefined]){
   const s={...base,modules}
   assert.equal(workspaceSession(s),s)
   assert.ok(canVisit(s,{page:'trade',view:'stock'}))
 }
})
test('sales-only session can reach orders without ads, inventory, finance or receivables',()=>{
 const session=workspaceSession({...base,modules:['sales']})
 assert.equal(session.agent_feed,false)
 assert.ok(canVisit(session,{page:'trade',view:'orders'}))
 assert.ok(canVisit(session,{desk:'sales-desk'}))
 for(const target of [{page:'trade',view:'stock'},{page:'finance'},{desk:'collection-desk'},{pick:'rebate'}]){
   assert.equal(canVisit(session,target),false)
 }
 assert.equal(hasModule(session,'assistant'),false)
})
test('inventory cannot open orders or submit sales changes; report subscriptions need ads',()=>{
 const session=workspaceSession({...base,modules:['trade','feishu']})
 assert.deepEqual(session.desk_access,[])
 assert.deepEqual(session.desk_writes,[])
 assert.ok(canVisit(session,{page:'trade',view:'stock'}))
 assert.equal(canVisit(session,{page:'trade',view:'orders'}),false)
})
test('module selection never enables a capability missing from the job',()=>{
 const session=workspaceSession({modules:['ads','sales'],desk_access:[],agent_feed:false})
 assert.equal(canVisit(session,{page:'ads'}),false)
 assert.equal(canVisit(session,{desk:'sales-desk'}),false)
 assert.ok(canVisit(session,{page:'home'}))
})

import {canUseFinance} from '../src/moduleAccess.js'
test('local full staff can open finance without administrator role',()=>{
 const user={localContext:'sample',role:'editor'}
 assert.ok(canUseFinance(user))
 assert.ok(!canUseFinance({...user,modules:['trade']}))
 assert.ok(!canUseFinance({...user,localContext:'reports'}))
 assert.ok(!canUseFinance({...user,role:'viewer'}))
})
