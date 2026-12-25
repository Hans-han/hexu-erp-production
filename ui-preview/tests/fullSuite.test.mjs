import {test} from 'node:test'
import assert from 'node:assert/strict'
import {canVisit,workspaceSession} from '../src/moduleAccess.js'
const desks=['/api/sales-desk','/api/collection-desk','/api/ad-monitor']
const base={full_suite:true,desk_access:desks,desk_writes:desks,agent_feed:true}
const admin={...base,role:'admin'}
const ads=workspaceSession({...base,role:'viewer',modules:['ads']})
const sales=workspaceSession({...base,role:'sales',modules:['sales','my_clients','my_products','repurchase','crosscheck','my_quotes','sales_follow','order_assistant'],realAgent:true})
test('正式账套套件保留管理员、广告和销售的权限边界',()=>{
 for(const r of [{page:'suite'},{page:'trade',view:'wms'},{page:'staff'},{page:'finance'}]){
  assert.ok(canVisit(admin,r))
  assert.ok(!canVisit(ads,r)&&!canVisit(sales,r))
 }
 for(const page of ['my_clients','my_products','repurchase','crosscheck','my_quotes','sales_follow','helper']){
  assert.ok(canVisit(sales,{page}))
  assert.ok(!canVisit(ads,{page}))
 }
 assert.ok(canVisit(ads,{page:'ads'})&&!canVisit(sales,{page:'ads'}))
 assert.ok(!canVisit({...sales,modules:['sales']},{page:'my_clients'}))
 assert.ok(!canVisit({...admin,full_suite:false},{page:'suite'}))
})
