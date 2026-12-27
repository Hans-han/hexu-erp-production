import test from 'node:test'
import assert from 'node:assert/strict'
import {materialDays,materialList,materialMatches} from '../src/adMaterialRows.js'

const day='2026-12-24'
const account={id:'123456789123456789',name:'旗舰店',client:{name:'品牌A'}}
const row={account_id:account.id,material_id:'987654321987654321',first:true,quality:null,cost_cents:33}
const ready={day,state:'ready',scope:'fangzhou_video_library',accounts:2,first_rows:2,quality_rows:2,
  first_cents:83,quality_cents:50,overlap_cents:50,rows:[
    row,{...row,material_id:'2',first:false,quality:true,cost_cents:0},
    {...row,account_id:'77',quality:true,cost_cents:50},
  ]}

test('方舟按账户和素材精确区分，双标签各命中一次，未确认标签不算命中，零消耗记录保留',()=>{
  const items=materialList(ready,day,[account])
  assert.deepEqual(materialMatches(items,'first','',false).map(r=>r.cost_cents),[50,33])
  assert.deepEqual(materialMatches(items,'quality','',false).map(r=>r.cost_cents),[50,0])
  for(const tag of ['first','quality'])assert.deepEqual(materialMatches(items,tag,'',true).map(r=>r.account_id),['77'])
  assert.equal(items[0].account,undefined)
  assert.equal(items[1].quality,null)
  for(const term of [' 旗舰 ','品牌a',account.id])assert.equal(materialMatches(items,'first',term,false).length,1)
  assert.equal(materialMatches(items,'first',row.material_id,false).length,2)
  assert.equal(materialList(ready,day,[{...account,mismatch:true}])[1].account,undefined)
})

test('有消耗筛选可与双标签、搜索叠加，关闭后零消耗记录仍保留',()=>{
  const items=materialList(ready,day,[account])
  assert.deepEqual(materialMatches(items,'quality','',false,true).map(r=>r.cost_cents),[50])
  assert.equal(materialMatches(items,'quality','旗舰店',false,true).length,0)
  assert.deepEqual(materialMatches(items,'first','77',true,true).map(r=>r.cost_cents),[50])
  assert.equal(materialMatches(items,'quality','旗舰店',false,false).length,1)
})

test('方舟跨日、错误来源、重复明细和小计矛盾均不展示',()=>{
  const changes=[{state:'missing'},{day:'2026-12-23'},{scope:'other'},{rows:undefined},{first_rows:4},
    {quality_cents:45},{accounts:1},{overlap_rows:0},{overlap_cents:0},{rows:[...ready.rows,row]},...[
      {cost_cents:null},{first:1},{quality:'false'},{material_id:123},{account_id:''}
    ].map(patch=>({rows:[{...row,...patch},...ready.rows.slice(1)]}))]
  for(const patch of changes)assert.equal(materialList({...ready,...patch},day,[account]),null)
})

test('看板日缺素材时，仅接收本次请求返回的有效可用日期，最近日期优先',()=>{
  const response={day,state:'missing',available_days:['2026-12-21','2026-02-30','2026-12-23',null,'2026-12-21']}
  assert.deepEqual(materialDays(response,day),['2026-12-23','2026-12-21'])
  assert.deepEqual(materialDays(response,'2026-12-25'),[])
  assert.deepEqual(materialDays({...response,state:'invalid'},day),[])
})

test('多账户合计只计一次，搜索任意成员可命中，不能将合计归给单个账户',()=>{
  const joint={...row,account_id:'111,222',quality:true,cost_cents:80}
  const extra={...row,account_id:'111',material_id:'12',quality:false,cost_cents:10}
  const snapshot={...ready,first_rows:2,first_cents:90,quality_rows:1,quality_cents:80,
    overlap_rows:1,overlap_cents:80,rows:[joint,extra]}
  const items=materialList(snapshot,day,[{...account,id:'111'},{id:'222',name:'分店',client:{name:'第二品牌'}}])
  assert.equal(items.length,2)
  assert.equal(items[0].account,undefined)
  assert.deepEqual(items[0].members.map(x=>x.id),['111','222'])
  for(const term of ['111','222','旗舰','分店','品牌a','第二品牌'])assert.deepEqual(
    materialMatches(items,'quality',term,false).map(r=>r.cost_cents),[80])
  assert.equal(materialMatches(items,'first','',false).reduce((sum,r)=>sum+r.cost_cents,0),90)
  for(const account_id of ['111,,222','111,111','111,222,','111, 222']){
    assert.equal(materialList({...snapshot,rows:[{...joint,account_id},extra]},day,[]),null)
  }
  assert.equal(materialList({...snapshot,rows:[joint,{...extra,material_id:joint.material_id}]},day,[]),null)
  assert.equal(materialList({...snapshot,accounts:3},day,[]),null)
})

test('可选视频名可搜索，不丢失原素材 ID，拒绝多行或超长名称',()=>{
  const video=name=>materialList({...ready,rows:[{...row,name},...ready.rows.slice(1)]},day,[account])
  const named=video('展会 Alpha')
  assert.equal(materialMatches(named,'first','alpha',false)[0].material_id,row.material_id)
  assert.equal(materialMatches(named,'first','展会',false).length,1)
  assert.equal(materialMatches(named,'quality','展会',false).length,0)
  assert.ok(video('美'.repeat(240)))
  for(const name of [null,'','  ','甲\n乙','美'.repeat(241)])assert.equal(video(name),null)
})
