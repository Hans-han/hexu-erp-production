import test from 'node:test'
import assert from 'node:assert/strict'
import { decimal,scopeReport,filteredRows,nextDay,subtotal,reportCSV,splitWarnings,monthlyCSV } from '../src/adMonitorRows.js'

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
  assert.match(report,/12-09 全域分项不完整/)
  assert.match(report,/12-13 全域赠款与非赠款之和不等于源表总额/)
})

import {spendSplit,directorySpend,spendSummary,selectedDetails,percent} from '../src/adMonitorRows.js'
const promo={total_cents:100,grant_cents:0,non_grant_cents:100,
   standard_cents:80,standard_grant_cents:20,standard_non_grant_cents:60,
   promotion_cents:180,first_cents:36,quality_cents:90,
   bid_cents:987,bid_grant_cents:321,bid_non_grant_cents:666}
test('标准与全域分开，拒绝用竞价或错误日期的消耗补齐',()=>{
 const row={company_id:'9',latest:{...promo}}
 assert.deepEqual(spendSplit([row,{}],true),{grant:0,paid:100,count:1})
 assert.deepEqual(spendSplit([row],true,true),{grant:20,paid:60,count:1})
 assert.deepEqual(spendSplit([row]),{grant:null,paid:null,count:0})
 const map={get:id=>({...row,account_id:id})}
 const check=(accounts,map,company,amount,isToday=false)=>directorySpend(accounts,map,company,amount,isToday,()=>100)
 const accounts=[{id:'a'},{id:'b'}]
 assert.equal(check(accounts,map,'9',200).full.paid,200)
 assert.equal(check(accounts,map,'9',200).standard.total,160)
 assert.equal(check(accounts,map,'9',99),null)
 assert.equal(check(accounts,map,'7',200),null)
 assert.equal(check(accounts,map,'9',200,true),null)
 assert.equal(selectedDetails(row,true),undefined)
 row.today={...promo,company_id:'9',standard_cents:13,standard_grant_cents:1,standard_non_grant_cents:12,promotion_cents:113}
 assert.equal(check(accounts,map,'9',200,true).standard.total,26)
 row.latest.grant_cents=1
 assert.equal(check(accounts,map,'9',200).full.grant,null)
 assert.equal(spendSplit([row],true).count,0)
 delete row.latest.standard_grant_cents
 assert.equal(spendSplit([row],true,true).count,0)
})
test('素材比例用金额加权，不平均账户比例，缺失不当作零',()=>{
 const small={...promo,standard_cents:0,total_cents:20,promotion_cents:20,first_cents:4,quality_cents:20}
 const data=spendSummary([promo,small])
 assert.equal(data.amount,200)
 assert.equal(percent(data.firstBps),'20.00%')
 assert.equal(percent(data.qualityBps),'55.00%')
 assert.equal(spendSummary([promo,{}]).qualityBps,null)
 assert.equal(spendSummary([{...small,total_cents:0,promotion_cents:0}]).firstBps,null)
 const csv=reportCSV([{...one,latest:{...promo,first_bps:2000,quality_bps:5000}}],monitor,'2026-12-14')
 assert.match(csv,/昨日首发占比/)
 assert.match(csv,/20.00%/)
 assert.match(csv,/50.00%/)
 assert.doesNotMatch(csv,/竞价合计|竞价赠款/)
})

test('广告清单带归属进周月报。转户、同名不同企业、换户整期、归属冲突均隔离，导出与小计一致',()=>{
 const ok={...one,company_id:'10',known_cents:2000}
 const changed={...two,company_id:'10',known_cents:9000}
 const before={...one,account_id:'301',company_id:'12',known_cents:4000}
 const mismatch={...one,account_id:'401',company_id:'10',mismatch:true}
 const source=[ok,changed,before,mismatch]
 const scopeIds=source.map(r=>r.account_id)
 const scopeOwners=scopeIds.map(id=>[id,'10'])
 const selected=scopeReport(source,{scopeIds,scopeOwners,companyId:'10',client:'甲企业'})
 assert.deepEqual(selected,{rows:[ok],excluded:3,unmatched:0})
 assert.equal(subtotal(selected.rows,'known_cents'),2000)
 for(const kind of ['week','month','monitor']){
    const csv=reportCSV(selected.rows,{...monitor,kind},monitor.end)
    assert.match(csv,/20\.00/)
    assert.doesNotMatch(csv,/90\.00|40\.00/)
 }
 assert.deepEqual(scopeReport(source,{companyId:'10'}).rows,[ok])
 assert.deepEqual(scopeReport(source,{scopeIds,scopeOwners}).rows,[ok])
 assert.deepEqual(scopeReport(source,{}).rows,source)
 assert.deepEqual(scopeReport(source,{scopeIds:[],scopeOwners:[]}).rows,[])
 assert.equal(scopeReport(source,{scopeIds:['unknown']}).unmatched,1)
})

test('同一客户两户全域金额一高一低不能相抵，列表逐户对账',()=>{
 const accounts=[{id:'a'},{id:'b'}]
 const map=new Map(accounts.map(({id},i)=>[id,{account_id:id,company_id:'9',latest:{
  ...promo,total_cents:i?19000:11000,standard_cents:5000,promotion_cents:i?24000:16000
 }}]))
 assert.equal(directorySpend(accounts,map,'9',30000,false,id=>id==='a'?10000:20000),null)
 assert.equal(directorySpend(accounts,map,'9',30000,false,id=>id==='a'?11000:19000).amount,40000)
})

test('缺日报不静默缩小素材占比分母，标签交集须符合两类金额范围',()=>{
 const x={...promo,overlap_cents:10}
 const incomplete=spendSummary([x,{}])
 assert.equal(incomplete.coverage,1)
 for(const k of ['amount','firstBps','qualityBps','first','overlap'])assert.equal(incomplete[k],null)
 assert.equal(spendSummary([x,x]).overlap,20)
 assert.equal(spendSummary([{...x,overlap_cents:37}]).overlap,null)
 assert.equal(spendSummary([{...x,first_cents:175,overlap_cents:40}]).overlap,null)
})

test('待核日月表明确标记，不以已报或零值导出，账户来源表单列待核日期与金额',()=>{
  const days=['2026-12-01','2026-12-02']
  const csv=monthlyCSV('甲企业','每日归属',days,[{id:aid,name:'账户'}],
    (_,d)=>d===days[0]?null:100,d=>d===days[0]?null:100,null,d=>d===days[0])
  const [,first,second,foot]=csv.split('\r\n')
  assert.match(first,/"","","归属待核"$/)
  assert.match(second,/"1.00","1.00","已报"$/)
  assert.match(foot,/"","","存在归属待核日期，暂不汇总"$/)
  const conflict={...one,mismatch:true,pending_days:days,pending_cents:201}
  assert.deepEqual(filteredRows([conflict],'甲企业','','',''),[])
  assert.deepEqual(filteredRows([conflict],'','','甲企业',''),[])
  const source=reportCSV([conflict],monitor,'2026-12-14')
  assert.match(source,/"归属待核","存在冲突","2026-12-01 2026-12-02","2.01"/)
  assert.doesNotMatch(source,/甲企业/)
})
