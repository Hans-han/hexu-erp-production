import test from 'node:test'
import assert from 'node:assert/strict'
import {checkRows,readSheet,template,totals,exportDiff} from '../src/qcCheck.js'
const day='2026-12-20',id='190000000000987650'
const acct={account_id:id,company_id:'34',customer:'山野研究所',latest:{total_cents:1728000,owner_mismatch:false},editable_split:true,split_version:0}
const src=[day,"'"+id,acct.customer,'17280','10','17270','100','5','95','QC-1']
const run=(raw,accounts=[acct])=>checkRows(day,accounts,readSheet(raw,day))

test('同日按公司去重，归属冲突和零消耗不计入投放客户，保留缺报',()=>{
  const entries=[acct,{...acct,account_id:'2'},{...acct,account_id:'3',company_id:'99',latest:{total_cents:0}},
    {...acct,account_id:'4',company_id:'66',latest:{total_cents:100,owner_mismatch:true}},{...acct,account_id:'5',latest:{}}]
  assert.deepEqual(totals(entries),{accounts:4,active:3,clients:1,unresolved:1,missing:1,subtotal:3456100})
  assert.equal(totals(entries.slice(-1)).subtotal,null)
  assert.throws(()=>run(src.join(','),[acct,acct]),/重复/)
})

test('模板和财务按元粘贴可互换，已回查行不重复补录',()=>{
  assert.equal(run(template(day,[acct])).pending.length,0)
  const raw=src.join('\t')
  const r=run(raw)
  assert.equal(r.delta,0)
  assert.deepEqual(r.pending,[{account_id:id,company_id:'34',customer:'山野研究所',action:'check_split',
    standard:'100.00',standard_grant:'5.00',standard_non_grant:'95.00',cost_cents:1728000,grant:'10.00',
    non_grant:'17270.00',version:0,day,reference:'QC-1'}])
  const latest={...acct.latest,grant_cents:1000,non_grant_cents:1727000,standard_cents:10000,standard_grant_cents:500,standard_non_grant_cents:9500}
  const ok=run(raw,[{...acct,latest}])
  assert.equal(ok.list[0].status,'一致');assert.equal(ok.pending.length,0)
  assert.equal(run(raw,[{...acct,editable_split:false}]).pending.length,0)
  assert.equal(run(raw,[{...acct,latest:{...latest,grant_cents:5}}]).issues,1)
})

test('长账户、日期、千位分隔符、公式和金额边界',()=>{
  const raw=src.join(',').replace('17280','"17,280.00"').replace('QC-1','=A1')
  assert.equal(run(raw).pending[0].account_id,id)
  assert.match(exportDiff(day,run(raw).list),/'=A1/)
  assert.throws(()=>run(raw.replace(id,'1.90e+18')),/完整数字/)
  assert.throws(()=>run(raw.replace(day,'2026-12-21')),/日期/)
  assert.throws(()=>run(raw.replace('17270','17270.009')),/非负/)
  assert.throws(()=>run(raw.replace('17270','-1')),/非负/)
  assert.throws(()=>run(raw.replace('17,280.00"','17,280.00')),/引号/)
})

test('非同户、重复、未报、错赠款拆分、归属冲突不得混进可补录行',()=>{
  const raw=src.join(',')
  const cases=[raw+'\n'+raw,raw.replace(id,'990'),raw.replace('17270','17271'),
    raw.replace(',5,',',6,'),raw.replace(',10,',',,'),raw.replace('QC-1',''),raw.replace(acct.customer,'错误归属')]
  for(const value of cases){
    const r=run(value)
    assert.equal(r.pending.length,0);assert.ok(r.issues)
  }
  for(const latest of [{},{total_cents:null},{...acct.latest,owner_mismatch:true},{...acct.latest,obsolete:true}]){
    const r=run(raw,[{...acct,latest}]);assert.equal(r.pending.length,0);assert.equal(r.issues,1)
  }
  assert.equal(run(cases[0]).delta,null)
  assert.equal(run(raw.replace('17280','17281')).delta,100)
  assert.equal(run(raw.replace('17280','17279')).delta,-100)
})
