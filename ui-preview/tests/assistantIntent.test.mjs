import test from 'node:test'
import assert from 'node:assert/strict'
import {navigationIntent,timeRequest,adQuery,matchesSelection,isBusinessReview} from '../src/assistantIntent.js'
import {rankClients} from '../src/assistantAds.js'

const today='2026-12-27'
test('directory and navigation do not interpret writes or negative instructions as opens',()=>{
 assert.equal(navigationIntent('你能做什么？'),'list')
 assert.equal(navigationIntent('功能目录'),'list')
 assert.equal(navigationIntent('请帮我打开库存'),'suggest')
 for(const q of ['不要进入开票池','删除账号','打开今天的订单','去改成本价','打开并提交开票'])assert.equal(navigationIntent(q),'')
 assert.equal(isBusinessReview('昨天公司经营得怎么样'),true)
})
test('subscription times are validated before prefilling',()=>{
 assert.deepEqual(timeRequest('每天早上九点半发给我'),{time:'09:30',query:'发给我'})
 assert.equal(timeRequest('每日下午两点十五分 发我').time,'14:15')
 assert.equal(timeRequest('每天晚上十点').time,'22:00')
 assert.equal(timeRequest('每日09:45').time,'09:45')
 assert.equal(timeRequest('昨日广告日报'),null)
 for(const v of ['每天24:00','每天13:60','每天九点八十分','每天上午13点'])assert.throws(()=>timeRequest(v))
})
test('ad followups reuse scope, new topics do not silently carry it over',()=>{
 const q=adQuery('昨天千川客户「示例」消耗超过1.25万元，前五',today)
 assert.equal(q.day,'2026-12-26')
 assert.equal(q.cents,1250000)
 assert.equal(q.limit,5)
 const week=adQuery('跟上周同期对比',today,q)
 assert.equal(week.compare,true)
 assert.equal(adQuery('取消对比',today,week).compare,false)
 assert.equal(adQuery('这批下载Excel',today,q).exportReady,true)
 assert.equal(adQuery('导出',today,q).customer,'示例')
 const fresh=adQuery('今天千川消耗前十，首发和优质素材占比',today,q)
 assert.equal(fresh.day,today)
 assert.equal(fresh.cents,null)
 assert.equal(fresh.customer,'')
 assert.equal(fresh.tags,true)
 assert.equal(adQuery('昨日已完成订单',today,q),null)
 assert.equal(adQuery('下载这批订单',today,q),null)
 for(const q of ['千川前101','2026-02-29广告消耗','昨天今天广告消耗','前天广告消耗','今天广告消耗同比','近7天千川排行','广告消耗低于5000元'])assert.throws(()=>adQuery(q,today))
})
test('drill review needs a proof, row plan and bounded selection',()=>{
 const r={ref:'r',card:{kind:'brief',dim:'明细',proof:'v',rows:[[]]}}
 assert.ok(matchesSelection(r))
 for(const patch of [{proof:null},{invoice:true},{rows:[]},{rows:Array(51)},{dim:'品牌'}])assert.equal(matchesSelection({...r,card:{...r.card,...patch}}),false)
})
test('rank checks owner and both spend channels; no inference of missing tags',()=>{
 const rows=['A','B','C'].map(id=>({id,client:{id,name:id},cost:100}))
 const index=new Map(rows.map(({id})=>[id,{account_id:id,company_id:id,today:{company_id:id==='C'?'A':id,total_cents:100,standard_cents:50,promotion_cents:150,first_cents:id==='A'?30:null,quality_cents:15}}]))
 const q={limit:10,cents:null}
 const r=rankClients(rows,index,true,q)
 assert.equal(r.ranked.length,2)
 assert.equal(r.unverified.length,1)
 assert.equal(r.ranked[0].firstBps,2000)
 assert.equal(r.ranked[0].qualityBps,1000)
 assert.equal(r.ranked[1].firstBps,null)
 assert.equal(rankClients(rows,index,true,{...q,cents:150}).ranked.length,0)
})
