import test from 'node:test'
import assert from 'node:assert/strict'
import {catalogue,filterRows} from '../src/structureModel.js'
import {canVisit} from '../src/moduleAccess.js'
import {pageFromHash,pageURL,isWorkspacePage} from '../src/workspacePages.js'
import {features,publishedFeatures} from '../src/localModules.js'
const desk_access=['/api/sales-desk','/api/collection-desk','/api/ad-monitor']
const local={localContext:'acceptance',username:'localadmin',role:'admin',agent_feed:true,desk_access,desk_writes:desk_access}
test('structure is addressable only by local unrestricted administrator',()=>{
 const route={page:'structure'}
 assert.equal(pageURL(route),'/#structure')
 assert.equal(pageFromHash('#structure'),'structure')
 assert.ok(isWorkspacePage(route.page)&&canVisit(local,route))
 for(const override of [{role:'sales'},{ad_scoped:true},{agent_feed:false},{modules:['sales']},{full_suite:true},{username:'preview'},{localContext:'sample'},{ai_reader:true}]){
   const session={...local,...override}
   assert.equal(canVisit(session,route),false)
   assert.deepEqual(catalogue(session),[])
 }
})
test('directory distinguishes all published, merged, inactive and deferred entries',()=>{
 const all=catalogue(local)
 assert.equal(all.filter(r=>r.id).length,features.length)
 assert.equal(all.filter(r=>r.status==='可进入').length,publishedFeatures.length)
 assert.equal(all.filter(r=>r.merged).length,8)
 assert.equal(filterRows(all,'未独立开放').length,0)
 assert.equal(publishedFeatures.length,24)
 assert.equal(publishedFeatures.filter(f=>f.section==='operations').length,12)
 for(const f of features.filter(f=>f.section==='operations'))assert.deepEqual(all.find(r=>r.id===f.id).route,{page:'suite',view:f.id})
 assert.equal(filterRows(all,'未独立开放').some(r=>r.route),false)
 assert.ok(all.every(r=>!r.route||canVisit(local,r.route)))
 assert.equal(all.find(r=>r.id==='results').route.page,'trade')
 assert.equal(all.find(r=>r.id==='dashboard').route.view,'analysis')
 assert.equal(filterRows(all,'批量开票')[0].route.work.initial,'bulk')
 for(const list of [catalogue(local,['analysis']),catalogue(local,[],false)]){
  for(const id of ['analysis','dashboard'])assert.equal(list.find(r=>r.id===id).route,null)
 }
})
