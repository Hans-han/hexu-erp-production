import test from 'node:test'
import assert from 'node:assert/strict'
import { decimal,filteredRows,nextDay,subtotal,reportCSV,splitWarnings,monthlyCSV } from '../src/adMonitorRows.js'

const aid='119000000000000003'
test('月度导出使用页面完整口径，缺报不补零、保留真实零值并防止表格公式执行',()=>{
  const days=['2026-12-01','2026-12-02','2026-12-03']
  const csv=monthlyCSV('=甲','每日归属',days,[{id:aid,name:'+店铺'}],
    (_,d)=>d===days[0]?null:0,d=>d===days[2]?0:null,null)
  const lines=csv.split('\r\n')
  assert.equal(lines.length,5)
  assert.ok(lines[0].includes("'+店铺 · "+aid))
  assert.ok(lines[1].includes("'=甲"))
  assert.ok(lines[1].endsWith('"","","缺报或归属变化"'))
  assert.ok(lines[2].endsWith('"0.00","","缺报或归属变化"'))
  assert.ok(lines[3].endsWith('"0.00","0.00","已报"'))
  assert.ok(lines[4].endsWith('"","","覆盖不完整，未按零补齐"'))
})
const one={customer:'甲企业',account_id:aid,name:'店铺 A',changed:false,alert:true,known_cents:1001,
  total_cents:null,missing:['2026-12-08'],reported_days:6,latest:{bill_grant_mf:23456,grant_cents:null},
  status:'缺日报',diff_cents:-2,reference:'内部凭证',balance_reference:'内部凭证'}
const two={...one,account_id:'204',changed:true,alert:null,known_cents:null}
const three={...one,account_id:'301',customer:'乙企业',alert:false,known_cents:0}
const rows=[one,two,three]
const monitor={start:'2026-12-07',end:'2026-12-13',kind:'monitor'}

test('账户、客户、历史归属和查询词同时生效，未匹配时不扩大范围',()=>{
  assert.deepEqual(filteredRows(rows,'甲企业','','',''),[one])
  assert.deepEqual(filteredRows(rows,'甲企业','204','',''),[])
  assert.deepEqual(filteredRows(rows,'甲企业',aid,' a ','low'),[one])
  assert.deepEqual(filteredRows(rows,'乙企业',aid,'',''),[])
  assert.deepEqual(filteredRows(rows,'','','204','pending'),[two])
  assert.deepEqual(filteredRows(rows,'','','乙','ok'),[three])
  assert.deepEqual(filteredRows(rows,'','','00003','low'),[one])
})

test('分、千分之一分、缺报和零消耗分别保留',()=>{
  assert.equal(decimal(-2),'-0.02')
  assert.equal(decimal(1,5),'0.00001')
  assert.equal(decimal(23456,5),'0.23456')
  assert.equal(decimal(null),'')
  assert.equal(decimal(0),'0.00')
  assert.equal(subtotal(rows,'known_cents'),1001)
  assert.equal(subtotal([three],'known_cents'),0)
  assert.equal(subtotal(rows,'total_cents'),null)
  assert.equal(subtotal([],'total_cents'),null)
  assert.equal(nextDay('2024-02-28'),'2024-02-29')
  assert.equal(nextDay('2026-12-31'),'2027-01-01')
})

test('监控导出保留长账户号，阻止单元格公式、换行注入和内部凭证泄漏',()=>{
  const csv=reportCSV([{...one,name:' =1+1',customer:'@客户"\n名称'}],monitor,'2026-12-14')
  assert.ok(csv.includes("'"+aid))
  assert.ok(csv.includes("' =1+1"))
  assert.ok(csv.includes("'@客户"+'"" 名称'))
  assert.ok(csv.includes('"0.23456"'))
  assert.ok(csv.includes('"昨日商务流水赠款"'))
  assert.ok(csv.includes('"2026-12-08"'))
  assert.equal(csv.split('\n').length,2)
  assert.ok(!csv.includes('内部凭证'))
})

test('周月报导出使用整个周期的金额，不使用末日或当日余额',()=>{
  for (const kind of ['week','month']) {
    const csv=reportCSV([{...one,grant_cents:172,bill_grant_mf:null}],{...monitor,kind},'2026-12-14')
    assert.ok(csv.includes('"期间全域赠款"'))
    assert.ok(csv.includes('"1.72"'))
    assert.ok(!csv.includes('0.23456'))
    assert.ok(!csv.includes('单户余额'))
    assert.ok(!csv.includes('昨日'))
  }
})

test('全域分项不平与漏采分开，周报保留本期所有异常日期',()=>{
  const row={...one,split_issues:{'2026-12-09':'incomplete','2026-12-13':'sum_mismatch'}}
  assert.ok(!splitWarnings(row,true,monitor.end).includes('12-09'))
  assert.match(splitWarnings(row,true,monitor.end),/非赠款之和不等于源表总额/)
  const report=reportCSV([row],{...monitor,kind:'week'},'2026-12-14')
  assert.match(report,/12-09 方舟昨日全域分项不完整/)
  assert.match(report,/12-13 方舟昨日全域赠款与非赠款之和不等于源表总额/)
})
