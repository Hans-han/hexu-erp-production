import assert from 'node:assert/strict'
import test from 'node:test'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'
import {JSDOM} from 'jsdom'
import {build} from 'esbuild'
import React,{act} from 'react'
import {boardMetrics,fullHistory,rankedSpend,incompleteRoster} from '../src/adBoard.js'
import {shift} from '../src/rebateMath.js'

const day='2026-12-24'
const account={id:'101',client:{id:'11'}}
const details={company_id:'11',total_cents:10000,standard_cents:2000,grant_cents:4000,non_grant_cents:6000,
  standard_grant_cents:500,standard_non_grant_cents:1500,promotion_cents:12000,
  first_cents:9000,quality_cents:6000,overlap_cents:4000,bid_cents:999999}
const monitor={company_id:'11',account_id:'101',today:details,latest:{...details,first_cents:0}}

test('看板逐户核对归属和全域金额，按当日推广总额计算两项独立占比',()=>{
  const index=new Map([['101',monitor],['202',{...monitor,account_id:'202'}]])
  const read=(today=true)=>boardMetrics([account],day,index,today,()=>10000)
  const metrics=read()
  assert.equal(metrics.full,10000)
  assert.equal(metrics.amount,12000)
  assert.equal(metrics.paid,7500)
  assert.equal(metrics.grant,4500)
  assert.equal(metrics.split.firstBps,7500)
  assert.equal(metrics.split.qualityBps,5000)
  assert.equal(read(false).first,0)
  for(const changes of [{owner_mismatch:true},{company_id:'22'},{total_cents:10001},
    {standard_split_issue:'sum_mismatch'},{promotion_cents:11999}]){
    index.set('101',{...monitor,today:{...details,...changes}})
    assert.equal(read().amount,null)
    assert.equal(read().first,null)
  }
  index.set('101',{...monitor,today:{...details,standard_grant_cents:null}})
  assert.equal(read().amount,12000)
  assert.equal(read().grant,null)
  assert.equal(read().paid,null)
  index.set('101',{...monitor,today:null})
  assert.equal(read().amount,null)
  assert.equal(read().full,10000)
})

test('固定筛选账户跨期对比，缺失不补零，排行只列已核且有消耗的前五名',()=>{
  const rows=[account,{id:'202',client:{id:'22'}}]
  const data=fullHistory(rows,day,7,(id,d)=>id==='202'&&d===shift(day,-1)?null:d===day?0:10)
  assert.equal(data[6].date,day)
  assert.equal(data[6].priorDate,'2026-12-17')
  assert.equal(data[6].current,0)
  assert.equal(data[5].current,null)
  assert.equal(data[5].prior,20)
  const groups=[1,2,8,9,0,null,3,4,5].map(first=>({metrics:{first}}))
  assert.deepEqual(rankedSpend(groups,'first').map(g=>g.metrics.first),[9,8,5,4,3])
  assert.equal(groups.length,9)
})

test('看板联动筛选、排行、预警及明细，管理员按客户核对同日毛利',async()=>{
  const src=fileURLToPath(new URL('../src/',import.meta.url))
  const bundle=await build({
    stdin:{contents:"export {Ads} from './Ads.jsx';export {initializeAds,selectAdsDay} from './liveModel.js'",resolveDir:src},
    platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom','@tabler/icons-react','chart.js'],
    loader:{'.css':'empty'},
    plugins:[{name:'isolated-ad-read',setup(b){
      b.onResolve({filter:/^\.\/(model\.js|reporting\.js|Overview\.jsx)$/},({path})=>
        ({path:src+({'./model.js':'liveModel.js','./reporting.js':'liveReporting.js','./Overview.jsx':'LiveOverview.jsx'})[path]}))
      b.onLoad({filter:/liveApi\.js$/},()=>({contents:`
        export const useRead=url=>({data:url?globalThis.readBoard(url):null,retry:()=>{}})
        export const post=()=>{throw Error('unexpected write')}
        export const api=()=>{throw Error('unexpected read')}`}))
    }}]
  })
  const mod={exports:{}}
  new Function('module','exports','require',bundle.outputFiles[0].text)(mod,mod.exports,createRequire(import.meta.url))
  const {Ads,initializeAds,selectAdsDay}=mod.exports
  const dom=new JSDOM('<main></main>',{pretendToBeVisual:true})
  const w=dom.window
  const old={window:globalThis.window,document:globalThis.document,IS_REACT_ACT_ENVIRONMENT:globalThis.IS_REACT_ACT_ENVIRONMENT,
    readBoard:globalThis.readBoard}
  const business={day:'2026-12-23',company_id:'11',margin:12345,net:34000,paid:7500,accounts:{101:7500},orders:1,lines:1}
  let comparisons=0,feed='full',evidenceReads=0,priorLibrary=false
  const materialDay=shift(day,-1)
  const video={account_id:'101',material_id:'900000000000000007',first:true,quality:null,cost_cents:200}
  const library={state:'ready',day:materialDay,scope:'fangzhou_video_library',accounts:3,available_days:[materialDay],
    first_rows:10,quality_rows:2,first_cents:2100,quality_cents:350,overlap_cents:300,
    rows:[...Array.from({length:9},(_,i)=>({...video,material_id:String(i+1)})),
      {...video,quality:true,cost_cents:300},{...video,account_id:'202,303',first:false,quality:true,name:'方舟素材长视频标题仅供演示以查看点击展开和截断的显示效果',cost_cents:50}]}
  Object.assign(globalThis,{window:w,document:w.document,IS_REACT_ACT_ENVIRONMENT:true,readBoard:url=>{
    if(url.startsWith('/api/local-video-material-evidence?')){
      evidenceReads++
      if(priorLibrary){
        if(url==='/api/local-video-material-evidence?day='+materialDay)return library
        assert.equal(url,'/api/local-video-material-evidence?day='+day)
        return {day,state:'missing',available_days:[materialDay]}
      }
      assert.equal(url,'/api/local-video-material-evidence?day='+day)
      return {state:'ready',day,scope:'fangzhou_video_library',first_cents:76011,quality_cents:33307,first_rows:61,quality_rows:35,accounts:5}
    }
    if(url.startsWith('/api/ad-monitor?kind=business')){
      comparisons++
      if(url.endsWith('company_id=22'))return null
      assert.equal(url,'/api/ad-monitor?kind=business&day=2026-12-23&company_id=11')
      return business
    }
    assert.equal(url,'/api/ad-monitor?kind=monitor&day='+day)
    if(feed==='absent')return null
    if(feed==='one detail')return {day,today:day,summary:{kind:'monitor',start:shift(day,-7),end:shift(day,-1)},rows:[monitor]}
    if(feed==='full channel only')return {day,today:day,summary:{kind:'monitor',start:shift(day,-7),end:shift(day,-1)},rows:[{...monitor,today:{...details,standard_cents:null,full_first_cents:2400,full_quality_cents:1500}}]}
    return {day,today:day,summary:{kind:'monitor',start:shift(day,-7),end:shift(day,-1)},
      rows:[{...monitor,total_cents:70000,yesterday_cents:10000,previous_cents:10000,
        alert:true,balance_source:'千川账户余额接口',balance_cents:1000,fresh:true},
        {...monitor,account_id:'202',company_id:'22',today:{...details,company_id:'22'}},
        {...monitor,account_id:'303',company_id:'33',name:'范围外账户'}]}
  }})
  const {createRoot}=await import('react-dom/client')
  const root=createRoot(w.document.querySelector('main'))
  const query=s=>w.document.querySelector(s)
  const all=s=>[...w.document.querySelectorAll(s)]
  const click=el=>act(async()=>el.click())
  let opened,route,selected
  function Demo({watch=true,role='viewer',local=false,scope={}}){
    const [directory,set]=React.useState({q:'',activeOnly:false,open:[]})
    const [date,pick]=React.useState(day)
    selectAdsDay(date)
    return React.createElement(Ads,{session:{today:day,role,...scope,localContext:local?'acceptance':undefined,desk_access:watch?['/api/ad-monitor','/api/sales-desk']:[]},route:{page:'ads'},
      day:date,setDay:v=>{selected=v;pick(v)},directory,update:patch=>set(prev=>({...prev,...patch})),
      go:next=>{route=next},openDesk:(key,context)=>{opened={key,context}}})
  }
  try{
    const dates=Array.from({length:30},(_,i)=>shift(day,-i))
    initializeAds({source:'qianchuan_agent',days:Object.fromEntries(dates.map(date=>[date,[
      ['101','账户甲','11','客户甲',10000,false],['202','账户乙','22','客户乙',10000,false]]]))})
    await act(async()=>root.render(React.createElement(Demo)))
    assert.equal(all('.ax-list tbody tr').length,2)
    assert.equal(all('.ab-bars button').length,7)
    assert.match(query('.ab-metrics').textContent,/推广总消耗¥240\.00/)
    assert.doesNotMatch(query('main').textContent,/范围外账户/)
    assert.equal(query('.balance-notice'),null)
    assert.match(query('.ax-balance-summary').textContent,/余额预警 1 户 · 待核 1 户/)
    assert.equal(all('.ax-balance-dot').length,1)
    assert.match(query('.ax-balance-dot').closest('tr').textContent,/客户甲/)
    assert.match(query('.ax-balance-dot').getAttribute('aria-label'),/1 个已核账户余额不足 2 天/)
    await click(query('.ax-low-link'))
    assert.deepEqual(opened.context.scopeIds,['101'])
    assert.equal(opened.context.status,'low')
    assert.deepEqual(opened.context.scopeOwners,[['101','11']])
    await click(all('.ab-metrics button')[1])
    assert.match(query('.ab-matrix').textContent,/标准¥40\.00¥10\.00¥30\.00.*全域¥200\.00¥80\.00¥120\.00.*合计¥240\.00¥90\.00¥150\.00/)
    await click(all('.ab-metrics button')[4])
    assert.match(query('.ab-breakdown').textContent,/首发素材¥180\.00 75\.00%/)
    const picker=query('select[aria-label="筛选广告客户"]')
    await act(async()=>{picker.value='22';picker.dispatchEvent(new w.Event('change',{bubbles:true}))})
    assert.equal(all('.ax-balance-dot').length,0)
    assert.match(query('.ax-balance-summary').textContent,/待核 1 户/)
    await act(async()=>{picker.value='';picker.dispatchEvent(new w.Event('change',{bubbles:true}))})
    await click(query('.ab-ranking button'))
    assert.equal(query('select[aria-label="筛选广告客户"]').value,'11')
    assert.equal(all('.ax-list tbody tr').length,1)
    assert.match(query('.ab-metrics').textContent,/推广总消耗¥120\.00/)
    await click(query('.page-heading .btn-soft'))
    assert.deepEqual(opened.context.scopeIds,['101'])
    assert.equal(opened.context.companyId,'11')
    assert.equal(opened.context.client,'客户甲')
    assert.deepEqual(opened.context.scopeOwners,[['101','11']])
    await click(query('.ab-ranking button'))
    assert.equal(route.account,'101')
    await click(all('.ab-metrics button')[0])
    await click(all('.ab-chart .seg button')[2])
    assert.equal(all('.ab-bars button').length,30)
    await click(all('.ab-bars button')[28])
    assert.equal(selected,'2026-12-23')
    assert.match(query('.ab-metrics').textContent,/首发素材¥0\.00/)
    assert.equal(comparisons,0)
    assert.equal(query('.ab-finance'),null)
    await act(async()=>root.render(React.createElement(Demo,{role:'admin'})))
    assert.match(query('.ab-finance').textContent,/销售净额¥340\.00.*毛利¥123\.45.*非赠款消耗¥75\.00.*1\.65 倍/)
    business.accounts['101']=1
    await act(async()=>root.render(React.createElement(Demo,{role:'admin'})))
    assert.match(query('.ab-finance').textContent,/账户或消耗已更新/)
    assert.doesNotMatch(query('.ab-finance').textContent,/123\.45/)
    await act(async()=>root.render(React.createElement(Demo,{role:'sales'})))
    assert.equal(query('.ab-finance'),null)
    await act(async()=>root.render(React.createElement(Demo,{watch:false})))
    assert.equal(query('.ab-metrics'),null)
    assert.equal(query('.ab-low'),null)
    assert.equal(all('.ab-ranking button').length,1)
    await act(async()=>root.render(React.createElement(Demo,{key:'coverage'})))
    feed='one detail'
    await act(async()=>root.render(React.createElement(Demo,{key:'partial'})))
    assert.match(query('.ab-metrics').textContent,/推广总消耗¥120\.00（已核小计）仅 1 \/ 2 户已核/)
    feed='full channel only'
    await act(async()=>root.render(React.createElement(Demo,{key:'component'})))
    assert.equal(all('.ab-metrics button').length,3)
    assert.match(query('.ab-verified-components').textContent,/全域赠款 ¥40\.00.*1 \/ 2 户已核/)
    assert.match(query('.ab-metrics').textContent,/首发素材未取得.*优质素材未取得/)
    assert.doesNotMatch(query('.ab-metrics').textContent,/全域首发|全域优质/)
    await click(all('.ab-metrics button')[1])
    assert.match(query('.ab-breakdown').textContent,/仅全域 ¥24\.00.*1 \/ 2 户已核/)
    assert.match(query('.ab-breakdown').textContent,/仅全域 ¥15\.00.*1 \/ 2 户已核/)
    feed='absent'
    await act(async()=>root.render(React.createElement(Demo,{key:'absent'})))
    assert.equal(all('.ab-metrics button').length,3)
    assert.match(query('.ab-metrics').textContent,/全域推广¥200\.00/)
    assert.equal(query('.ab-coverage'),null)
    assert.match(query('.ab-metrics').textContent,/首发素材未取得.*优质素材未取得/)
    await click(all('.ab-metrics button')[1])
    assert.match(query('.ab-chart').textContent,/不计算占比/)
    await act(async()=>root.render(React.createElement(Demo,{key:'local-sales',role:'sales',local:true})))
    for(const scope of [{ad_scoped:true},{modules:[]},{full_suite:true}]){
      await act(async()=>root.render(React.createElement(Demo,{key:JSON.stringify(scope),role:'admin',local:true,scope})))
    }
    assert.equal(evidenceReads,0)
    await act(async()=>root.render(React.createElement(Demo,{key:'local-admin',role:'admin',local:true})))
    assert.ok(evidenceReads>0)
    assert.doesNotMatch(query('.ab-metrics').textContent,/方舟素材库小计/)
    await click(all('.ab-metrics button')[1])
    assert.match(query('.ab-chart').textContent,/方舟素材库小计（非 2 户全量） ¥760\.11/)
    assert.doesNotMatch(query('.ab-chart').textContent,/¥333\.07/)
    await click(all('.ab-metrics button')[2])
    assert.match(query('.ab-chart').textContent,/方舟素材库小计（非 2 户全量） ¥333\.07/)
    assert.deepEqual(all('.ab-metrics strong').map(el=>el.textContent),['¥200.00','未取得','未取得'])
    assert.match(query('.am-list').textContent,/素材明细缺失/)
    priorLibrary=true
    await act(async()=>root.render(React.createElement(Demo,{key:'recent-library',role:'admin',local:true})))
    assert.equal(query('.am-list'),null)
    await click(all('.ab-metrics button')[1])
    assert.match(query('.am-list').textContent,/查看最近记录 2026-12-23/)
    assert.match(query('.am-list').textContent,/当日尚未取得/)
    await click(query('.am-header button'))
    assert.equal(all('.am-list tbody tr').length,8)
    assert.match(query('.am-list tbody').textContent,/900000000000000007账户甲/)
    assert.match(query('.am-list tbody').textContent,/优质待核/)
    assert.doesNotMatch(query('.am-list tbody').textContent,/账户乙/)
    await click(all('.am-list nav button')[1])
    assert.equal(all('.am-list tbody tr').length,2)
    await click(all('.ab-metrics button')[2])
    assert.equal(all('.am-list tbody tr').length,2)
    assert.match(query('.am-list').textContent,/回到看板日 2026-12-24/)
    assert.match(query('.am-list tbody').textContent,/账户乙/)
    assert.match(query('.am-list tbody').textContent,/多账户合计 · 2 户/)
    assert.match(query('.am-list').textContent,/千川优质.*AD 优质/)
    assert.match(query('.am-list').textContent,/库内小计 ¥3\.50/)
    assert.match(query('.am-list .am-name').getAttribute('title'),/方舟素材长视频标题/)
    await click(query('.am-list .am-name'))
    assert.equal(query('.am-list .am-name').getAttribute('aria-expanded'),'true')
    await click(query('.am-list summary'))
    assert.equal(query('.am-list details').open,true)
    await click(query('.am-list input[type=checkbox]'))
    assert.equal(all('.am-list tbody tr').length,1)
    assert.doesNotMatch(query('.am-list tbody').textContent,/账户乙/)
    assert.deepEqual(all('.ab-metrics strong').map(el=>el.textContent),['¥200.00','未取得','未取得'])
    await click(query('.am-header button'))
    assert.equal(query('.am-list table'),null)
    const priorReads=evidenceReads
    const localPicker=query('select[aria-label="筛选广告客户"]')
    await act(async()=>{localPicker.value='22';localPicker.dispatchEvent(new w.Event('change',{bubbles:true}))})
    assert.equal(evidenceReads,priorReads)
    assert.equal(query('.am-list'),null)
    assert.doesNotMatch(query('.ab-chart').textContent,/方舟素材库小计/)
    initializeAds({source:'qianchuan_agent',days:{[materialDay]:[
      ['101','历史名称','22','客户乙',10000,false]
    ]}})
    await act(async()=>root.render(React.createElement(Demo,{key:'no-ad-report',role:'admin',local:true})))
    assert.equal(query('.ab-metrics'),null)
    await click(query('.am-header button'))
    assert.match(query('.am-list tbody').textContent,/历史名称/)
    assert.doesNotMatch(query('.am-list tbody').textContent,/账户甲/)
  }finally{
    await act(async()=>root.unmount())
    dom.window.close()
    Object.assign(globalThis,old)
  }
})

test('客户全量口径疑有整户消失时，不能用单个已报户的消耗和占比充当全部账户',()=>{
  const c={accounts:[account],matches:[account],full:{today:null}}
  const missing=incompleteRoster(c,day,()=>10000)
  assert.equal(missing,true)
  const metrics=boardMetrics([account],day,new Map([['101',monitor]]),true,()=>10000,missing)
  for(const key of ['full','amount','first','grant','paid'])assert.equal(metrics[key],null)
  assert.equal(metrics.split.firstBps,null)
  assert.equal(incompleteRoster({...c,accounts:[account,{id:'102'}]},day,()=>10000),false)
})

test('全域素材独立验证：过大金额、负数及归属不符不汇总；标准不符不抹掉全域已核金额',()=>{
 const read=changes=>boardMetrics([account],day,new Map([['101',{
  ...monitor,today:{...details,standard_split_issue:'sum_mismatch',full_first_cents:2400,full_quality_cents:1500,...changes}
 }]]),true,()=>10000)
 const valid=read({})
 assert.deepEqual(valid.evidence.fullFirst,{known:1,subtotal:2400})
 assert.deepEqual(valid.evidence.fullQuality,{known:1,subtotal:1500})
 assert.equal(valid.first,null)
 assert.equal(valid.split.firstBps,null)
 assert.equal(read({full_first_cents:10001}).evidence.fullFirst.known,0)
 assert.equal(read({full_first_cents:-1}).evidence.fullFirst.known,0)
 assert.equal(read({company_id:'22'}).evidence.fullFirst.known,0)
})

test('全域素材零只认有真实消耗且素材金额确认为零的账户',()=>{
  const second={id:'202',client:{id:'22'}}
  const report=(a,fields)=>({account_id:a.id,today:{company_id:a.client.id,...fields}})
  const zeroSpend=report(account,{total_cents:0,full_first_cents:0,full_quality_cents:0})
  const read=id=>id==='101'?0:10000
  const metrics=boardMetrics([account,second],day,new Map([['101',zeroSpend]]),true,read)
  assert.deepEqual(metrics.evidence.fullFirst,{known:0,subtotal:null})
  assert.equal(metrics.fullExpected,1)
  const realZero=report(second,{total_cents:10000,full_first_cents:0,full_quality_cents:0})
  const verified=boardMetrics([account,second],day,new Map([['101',zeroSpend],['202',realZero]]),true,read)
  assert.deepEqual(verified.evidence.fullFirst,{known:1,subtotal:0})
  assert.equal(verified.first,null)
})
