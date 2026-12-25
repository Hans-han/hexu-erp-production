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

const original=['标准推广非赠款消耗','公司名称','日期','全域推广赠款消耗（元）','账户 ID',
  '标准推广赠款消耗','凭证号','全域推广非赠款消耗']
const split=['94.99',acct.customer,day,'10',"'"+id,'5.01','QC-1','17270']
const sheet=(names=original,row=split,separator='\t')=>'\uFEFF'+names.join(separator)+'\r\n'+row.join(separator)

test('千川四个原始分项按表头乱序处理，分别以分加总全域和标准，保留明示的零',()=>{
  const r=run(sheet())
  assert.deepEqual(r.list[0].vals,[1728000,1000,1727000,10000,501,9499])
  assert.equal(r.pending[0].standard,'100.00')
  assert.equal(r.pending[0].cost_cents,1728000)
  const zero=run(sheet(original,split.map((v,i)=>[0,5].includes(i)?'0':v),','))
  assert.equal(zero.pending[0].standard,'0.00')
  const missing=run(sheet(original,split.map((v,i)=>i===0?'—':v)))
  assert.equal(missing.list[0].vals[3],null)
  assert.equal(missing.pending.length,0)
  assert.throws(()=>run(sheet().replace('94.99','99999999999.99')),/过大/)
})

test('同日两个总额可选，显式金额需独立核对并阻止分项不平的补录',()=>{
  const names=['全域推广消耗',...original,'标准推广消耗']
  const check=(full,std)=>run(sheet(names,[full,...split,std],','))
  assert.equal(check('"17,280.00"','100').issues,0)
  assert.deepEqual(check('','').list[0].vals,[1728000,1000,1727000,10000,501,9499])
  const mismatch=check('17280.01','99.99')
  assert.equal(mismatch.pending.length,0)
  assert.ok(mismatch.list[0].issues.includes('全域分项不平'))
  assert.ok(mismatch.list[0].issues.includes('标准分项不平'))
  assert.equal(check('0','100').pending.length,0)
  const oldHeader=['标准非赠款','客户','日期','全域赠款','账户ID','标准赠款','凭证号','全域非赠款']
  assert.deepEqual(run(sheet(oldHeader)).pending,check('17280','100').pending)
})

test('保留业务日期和账户校验，拒绝把昨日、截止时点、竞价及商务列当作同日分项',()=>{
  const extra=['昨日全域推广消耗','昨日标准推广消耗','今日截止11点标准推广消耗','总余额']
  assert.deepEqual(run(sheet([...original,...extra],[...split,'5','20','1','980'])).pending,run(sheet()).pending)
  for(const bad of ['昨日标准推广赠款消耗','昨日截止11点标准推广赠款消耗','竞价赠款消耗','商务赠款','本月标准推广赠款消耗']){
    assert.throws(()=>run(sheet().replace('标准推广赠款消耗',bad)),/标准赠款/)
  }
  for(const name of ['日期','账户 ID','公司名称','凭证号']){
    assert.throws(()=>run(sheet().replace(name,'其他')),/缺少/)
  }
  assert.throws(()=>run(sheet([...original,'标准赠款'],[...split,'5.01'])),/重复/)
  assert.throws(()=>run(sheet().replace(day,'2026-12-19')),/日期/)
  assert.throws(()=>run(sheet().replace(id,'1.9e17')),/完整数字/)
  assert.throws(()=>run(sheet()+'\t1'),/列数/)
  assert.equal(run(sheet().replace(acct.customer,'其他客户')).pending.length,0)
  assert.equal(run(sheet().replace('QC-1','')).pending.length,0)
  assert.equal(run(sheet(),[{...acct,latest:{...acct.latest,standard_split_issue:'sum_mismatch'}}]).pending.length,0)
})

test('标准推广独立投放也计入正消耗户数，全域小计保持原范围',()=>{
  const only={...acct,latest:{total_cents:0,standard_cents:460}}
  assert.deepEqual(totals([only]),{accounts:1,active:1,clients:1,unresolved:0,missing:0,subtotal:0})
  assert.equal(totals([{...only,latest:{...only.latest,standard_split_issue:'daily_mismatch'}}]).active,0)
})
