import test from 'node:test'
import assert from 'node:assert/strict'
import {initializeAds,selectAdsDay,clients,accountsOn,companyAccounts,coverage,spend,pendingAccounts,ownershipPending,ownedSpend,nearestAssignment,comparableOverview,calc,manualTrial,shift,FIRST_DAY,LAST_DAY} from '../src/liveModel.js'
import {allIds,accountList,idsOf,fixedCompany,overviewCost,cost,growth,period,mtd} from '../src/liveReporting.js'

const id='9007199254740993'
const row=(amount,adv=id,co='5',name='甲',mismatch=false)=>[adv,'店铺 '+adv,co,name,amount,mismatch]
const feed=days=>({source:'qianchuan_agent',days})
const start='2026-07-01',end='2026-07-14'
function weeks(){
  return Object.fromEntries(Array.from({length:14},(_,i)=>[shift(start,i), [row(i<7?5000000:6000000)]]))
}
test('真实日报接口保持长 ID，区分同名客户，金额缺失不补零，空日没有假数据',()=>{
  initializeAds(feed({[start]:[row(0),row(null,'4','6')],'2026-07-02':[],[end]:[row(30)]}))
  assert.equal(FIRST_DAY,start)
  assert.equal(LAST_DAY,end)
  assert.equal(overviewCost(start),null)
  assert.equal(overviewCost(end),30)
  assert.equal(overviewCost('2026-07-02'),null)
  selectAdsDay(start)
  assert.equal(clients.length,2)
  assert.deepEqual(new Set(allIds),new Set([id,'4']))
  assert.equal(accountList.find(a=>a.id===id).client.id,'5')
  assert.equal(spend(id,start),0)
  assert.equal(spend('4',start),null)
  assert.equal(coverage(start).missing,1)
  selectAdsDay('2026-07-02')
  assert.deepEqual(allIds,[])
  assert.deepEqual(clients,[])
  assert.deepEqual(accountList,[])
  assert.equal(cost(allIds,start),null)
  assert.equal(cost(allIds,end),30)
  initializeAds(null,'2026-07-15')
  assert.equal(LAST_DAY,'2026-07-15')
  assert.equal(spend(id,start),null)
  assert.equal(overviewCost(end),null)
})
test('工作台按每日明确归属和正消耗去重，缺报保留已知小计',()=>{
  initializeAds(feed({[start]:[row(400,'8','9','历史')],[end]:[
    row(100),row(200,'2'),row(0,'3','6','乙'),row(1,'4','7',''),
    row(30,'5','8','冲突',true),row(null,'6','10','丙'),row(3,'7','11','甲')
  ]}))
  const c=coverage(end)
  assert.equal(c.activeCompanies,2)
  assert.equal(c.reportedCompanies,6)
  assert.equal(c.activeAccounts,5)
  assert.equal(c.unverified,2)
  assert.equal(c.knownSpend,334)
  assert.equal(c.absent,1)
  assert.equal(overviewCost(end),null)
  assert.equal(coverage(start).absent,0)
  initializeAds(feed({[start]:[row(null)],[end]:[row(0)]}))
  assert.equal(coverage(start).knownSpend,null)
  assert.equal(coverage(end).knownSpend,0)
  assert.equal(coverage(end).activeCompanies,0)
})
test('全域按当日快照统计，账户归属改变时不能转嫁历史金额或跨客户试算',()=>{
  const data=weeks()
  data[start]=[row(300,id,'1','旧企业'),row(800,'3')]
  initializeAds(feed(data))
  assert.equal(overviewCost(start),1100)
  assert.equal(cost(allIds,start),1100)
  assert.equal(spend(id,start),null)
  assert.equal(mtd([id],end),null)
  assert.equal(period([id],end).missing,true)
  selectAdsDay(start)
  assert.equal(spend(id,start),300)
  assert.equal(spend(id,end),null)
  assert.equal(accountList.find(a=>a.id===id).client.id,'1')
  assert.equal(overviewCost(end),6000000)
})
test('两期试算与手动输入同分，缺日报不计奖，归属有冲突的账户只显示消耗',()=>{
  const data=weeks()
  initializeAds(feed(data))
  const result=period(idsOf(clients[0]),end,null,'0.5')
  assert.equal(result.bonus,525000)
  assert.equal(result.profit,315000)
  assert.deepEqual(result,manualTrial('420000','350000',7,7,'0.5'))
  assert.equal(mtd([id],end),77000000)
  delete data[start]
  initializeAds(feed(data))
  assert.equal(period([id],end).bonus,null)
  assert.equal(mtd([id],end),null)
  data[start]=[row(5000000,id,'5','甲',true)]
  initializeAds(feed(data))
  assert.equal(coverage(start).mismatches,1)
  assert.equal(period([id],end).bonus,null)
  assert.equal(overviewCost(start),5000000)
  assert.equal(spend(id,start),null)
  assert.deepEqual(pendingAccounts(start),[{id,name:'店铺 '+id,cost:5000000}])
  data[start]=[row(0,id,'5','')]
  initializeAds(feed(data))
  assert.equal(coverage(start).unmapped,1)
  assert.equal(pendingAccounts(start)[0].cost,0)
  assert.equal(ownedSpend(id,start,'5'),null)
  assert.equal(period([id],end).bonus,null)
})
test('客户全户试算不遗漏消失账户，单户可以独立核对',()=>{
  const data=weeks()
  data[start].push(row(1000,'3'))
  initializeAds(feed(data))
  assert.equal(period(idsOf(clients[0]),end).missing,true)
  assert.equal(period([id],end).bonus,525000)
})
test('拒绝格式错误的响应且清空旧状态',()=>{
  for(const bad of [feed({'2026-02-29':[row(1)]}),feed({[end]:[row(30),row(5)]}),
    feed({[end]:[row(2**53)]}),feed({[end]:[row(-1)]}),feed({[end]:[row(true)]}),
    feed({[end]:[row(30,1)]}),feed({[end]:[row(33,id,'5','甲','false')]}),{source:'other',days:weeks()}]){
    initializeAds(feed(weeks()))
    assert.throws(()=>initializeAds(bad))
    assert.equal(overviewCost(start),null)
    assert.deepEqual(clients,[])
  }
})
test('2026 年算法不套用到其他年份，重叠日期拒绝试算',()=>{
  initializeAds(feed({'2027-01-01':[row(100)],'2027-01-02':[row(200)]}))
  assert.equal(calc([id],'2027-01-02','2027-01-02','2027-01-01','2027-01-01').bonus,null)
  initializeAds(feed(weeks()))
  assert.equal(calc([id],end,end,start,end).bonus,null)
})
test('零基数可按公式求已知增量，不生成增速奖、合计、利润或折扣情景',()=>{
  for(const n of [34,92,10046,10099,1611846]){
    initializeAds(feed({[start]:[row(0)],[end]:[row(n)]}))
    const auto=calc([id],end,end,start,start,'1')
    assert.equal(auto.growthBonus,null)
    assert.equal(auto.incrementBonus,Math.floor((n*15+500)/1000))
    assert.equal(auto.bonus,null)
    assert.equal(auto.profit,null)
    assert.equal(auto.deduction,Math.floor((n+50)/100))
    assert.equal(auto.zeroBase,true)
    assert.equal(auto.policyPending,true)
    assert.equal(auto.scenarios,undefined)
    assert.deepEqual(auto,manualTrial((n/100).toFixed(2),'0',1,1,'1'))
  }
})
test('同公司多种名称与跨公司合并都不得自动奖励',()=>{
  const rows=[row(150),row(350,'2','5','乙'),row(50,'3','8','甲')]
  initializeAds(feed({[start]:rows,[end]:rows}))
  assert.equal(coverage(end).mismatches,2)
  assert.equal(overviewCost(end),550)
  assert.equal(calc([id],end,end,start,start).bonus,null)
  assert.equal(calc(['3'],end,end,start,start).incrementBonus,0)
  assert.equal(calc(['3'],end,end,start,start).bonus,null)
  assert.match(calc([id,'3'],end,end,start,start).missingReason,/同一客户/)
})
test('已消失账户按截止日前最后归属核查，后续新户或转户不改变历史试算',()=>{
  const data=weeks()
  data['2026-06-28']=[row(100,'3')]
  data['2026-07-15']=[row(200),row(100,'3','8','乙'),row(90,'4')]
  initializeAds(feed(data))
  selectAdsDay(end)
  const result=period(idsOf(clients[0]),end)
  assert.equal(result.bonus,null)
  assert.match(result.missingReason,/客户日报缺报/)
  assert.equal(period([id],end).bonus,525000)
  data['2026-06-29']=[row(100,'3','8','乙')]
  initializeAds(feed(data))
  selectAdsDay(end)
  assert.equal(period(idsOf(clients[0]),end).bonus,525000)
})

test('客户逐日归属覆盖转入和转出，月内明细、趋势、跳转一致，试算按日归属，不把转户前消耗转嫁',()=>{
  const day=shift(start,1)
  const trial={refStart:start,refEnd:start,start:day,end:day}
  // Same display name, distinct company IDs. The input may be newest first.
  initializeAds(feed({
    [day]:[row(12000),row(10000,'2','6'),row(5000,'3','6')],
    [start]:[row(10000),row(90000,'2'),row(5000,'3','6')]
  }))
  const a=idsOf(clients.find(c=>c.id==='5')), b=idsOf(clients.find(c=>c.id==='6'))
  assert.equal(cost(a,start),100000)
  assert.equal(cost(a,day),12000)
  assert.equal(growth(cost(a,day),cost(a,start)),-88)
  assert.equal(cost(b,start),5000)
  assert.equal(mtd(a,day),112000)
  assert.equal(mtd(b,day),20000)
  assert.equal(mtd(a,day)+mtd(b,day),mtd(allIds,day))
  for(const ids of [a,b]){
    const columns=companyAccounts(ids.companyId,[start,day])
    assert.equal(columns.length,2)
    const moved=columns.find(account=>account.id==='2')
    assert.deepEqual([...moved.byDay],ids===a?[[start,90000]]:[[day,10000]])
    const estimated=period(ids,day,trial)
    assert.equal(estimated.dailyOwnership,true)
    assert.deepEqual([estimated.refTotal,estimated.total],ids===a?[100000,12000]:[5000,15000])
    assert.equal(estimated.bonus,ids===a?null:300)
    assert.equal(period(ids,day,trial,null,{fixedOnly:true}).bonus,null)
  }
  assert.equal(mtd([id],day),22000)
  assert.equal(mtd(['2'],day),null)
  assert.equal(accountsOn(start).find(a=>a.id==='2').client.id,'5')
  assert.equal(accountsOn(start).find(a=>a.id==='2').cost,90000)
  assert.equal(accountsOn(day).find(a=>a.id==='2').client.id,'6')
  assert.equal(spend('2',day),10000)
  assert.equal(period([id],day,trial).missing,false)
  const fixedA=fixedCompany('5',day).ids, fixedB=fixedCompany('6',day).ids
  assert.equal(mtd(fixedA,day),22000)
  assert.equal(cost(fixedA,start),10000)
  assert.equal(cost(fixedB,start),null)
  assert.equal(cost(fixedB,day),15000)
  selectAdsDay(start)
  assert.equal(cost(fixedA,start),10000)
  assert.equal(cost(fixedB,start),null)
  assert.equal(cost(fixedB,day),15000)
  assert.equal(cost(idsOf(clients.find(c=>c.id==='5')),start),cost(a,start))
  assert.equal(spend('2',start),90000)
})
test('客户合计保留真实零值，已知账户缺报、空日或空金额不补零，新增账户不倒改历史',()=>{
  const second=shift(start,1), third=shift(start,2), fourth=shift(start,3)
  initializeAds(feed({
    [start]:[row(0)], [second]:[row(null),row(400,'2')],
    [third]:[row(300)], [fourth]:[row(500),row(0,'2')]
  }))
  const a=idsOf(clients[0])
  assert.equal(cost(a,start),0)
  assert.equal(cost(a,second),null)
  assert.equal(cost(a,third),null)
  assert.equal(cost(a,fourth),500)
  assert.equal(cost(a,end),null)
  assert.equal(mtd(a,fourth),null)
  assert.equal(cost([id],third),300)
})

test('跨月转户按日归属比较，月累计只取当月，固定名单跨归属不显示金额',()=>{
  const prior=shift(start,-1)
  initializeAds(feed({
    [prior]:[row(300),row(100,'2'),row(10,'3','6')],
    [start]:[row(200),row(400,'2','6'),row(50,'3','6')]
  }))
  const a=idsOf(clients.find(c=>c.id==='5')), b=idsOf(clients.find(c=>c.id==='6'))
  assert.equal(growth(cost(a,start),cost(a,prior)),-50)
  assert.equal(mtd(a,start),200)
  assert.equal(mtd(b,start),450)
  assert.equal(cost(fixedCompany('5',start).ids,prior),300)
  assert.equal(cost(fixedCompany('6',start).ids,prior),null)
  assert.equal(cost(fixedCompany('5',prior).ids,start),null)
})

test('客户日报名单变动时按逐日已核验总额算消耗返点，不遗漏新账户或补缺额',()=>{
  const day='2026-12-23', refEnd='2026-12-16';
  const base=[15027876,20127667,29331197,22679664,23543217,22051030,17948961];
  const current=[38771768,22709816,25406110,34822203,26776142,29590339,24882735];
  const batches={};
  [...base,...current].forEach((cents,i)=>{
    const extra=i>=12?1100:0;
    batches[shift(day,i-13)]=[row(cents-extra),...(extra?[row(extra,'2')]:[])];
  });
  const query=()=>{
    initializeAds(feed(batches));
    return period(idsOf(clients[0]),day);
  };
  const result=query();
  assert.deepEqual([result.refTotal,result.total,result.growthBonus,result.incrementBonus,result.bonus],
                   [150709612,202959113,2029591,783743,2813334]);
  assert.equal(result.profit,null);
  assert.equal(result.dailyOwnership,true);
  batches[refEnd]=[row(null)];
  assert.equal(query().bonus,null);
  batches[refEnd]=[row(17948961,id,'5','甲',true)];
  assert.equal(query().bonus,null);
})

test('转户有冲突时，双方客户、固定名单、月报和返点同时待核，原始金额完整且不会错记新归属',()=>{
  const second=shift(start,1),third=shift(start,2),fourth=shift(start,3)
  const stable=[row(400,'2'),row(600,'3','6','乙')]
  initializeAds(feed({
    [start]:[...stable,row(100)],
    [second]:[...stable,row(200,id,'6','乙',true)],
    [third]:stable,
    [fourth]:[...stable,row(300,id,'6','乙')]
  }))
  assert.equal(cost(allIds,second),1200)
  assert.equal(mtd(allIds,fourth),4600)
  assert.equal(comparableOverview(second,start),null)
  assert.equal(comparableOverview(third,second),null)
  assert.equal(comparableOverview(fourth,third),null)
  assert.deepEqual(pendingAccounts(second),[{id,name:'店铺 '+id,cost:200}])
  assert.equal(accountsOn(second).some(a=>a.id===id),false)
  assert.equal(nearestAssignment(second,'6',id).day,fourth)
  selectAdsDay(second)
  assert.deepEqual(accountList.map(a=>a.id),['2','3'])
  for(const client of clients){
    const ids=idsOf(client)
    assert.equal(ownershipPending(second,client.id),true)
    assert.equal(cost(ids,second),null)
    assert.equal(ownedSpend(id,second,client.id),null)
    assert.equal(companyAccounts(client.id,[second]).length,1)
    assert.equal(cost(fixedCompany(client.id,second).ids,start),null)
    assert.equal(mtd(ids,second),null)
    assert.equal(period(ids,second,{refStart:start,refEnd:start,start:second,end:second}).bonus,null)
  }
  selectAdsDay(fourth)
  const [a,b]=clients.map(idsOf)
  assert.equal(cost(a,third),null,'未确认的转户不能结束原账户缺报检查')
  assert.equal(cost(b,third),600,'未确认的转户不能污染新客户后续日期')
  assert.equal(cost(a,fourth),400)
  assert.equal(cost(b,fourth),900)
  assert.equal(ownedSpend(id,fourth,'6'),300)
  assert.equal(ownershipPending(fourth,'6'),false)
  assert.equal(comparableOverview(fourth,fourth),1300)
  assert.equal(mtd([id],fourth),null)
})

test('仅有归属待核账户时不产生假客户或强行补零，修订快照后恢复月报',()=>{
  const second=shift(start,1)
  const days={[start]:[row(25,id,'5','甲',true)],[second]:[row(75)]}
  initializeAds(feed(days))
  const client=idsOf(clients[0])
  assert.equal(mtd(client,second),null)
  assert.equal(mtd([id],second),null)
  assert.equal(comparableOverview(second,start),null)
  assert.deepEqual([...companyAccounts('5',[start,second])[0].byDay],[[second,75]])
  selectAdsDay(start)
  assert.deepEqual(clients,[])
  assert.equal(cost(allIds,start),25)
  assert.equal(spend(id,second),null)
  days[start]=[row(25)]
  initializeAds(feed(days))
  assert.equal(pendingAccounts(start).length,0)
  assert.equal(comparableOverview(second,start),25)
  assert.equal(mtd(idsOf(clients[0]),second),100)
})
