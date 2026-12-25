import {test} from 'node:test'
import assert from 'node:assert/strict'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'

const result=await build({
  stdin:{contents:"import React from 'react';import {Overview as Page} from './LiveOverview.jsx';import {useHomeBalances} from './WorkQueue.jsx'; import Daily from './DailyChecks.jsx'; export function Overview(props){const balances=useHomeBalances(props.session,true);return React.createElement(React.Fragment,null,React.createElement(Daily,{...props,full:true,feishu:true,balances}),React.createElement(Page,{...props,balances}))} export {initializeAds} from './liveModel.js'",
    resolveDir:fileURLToPath(new URL('../src/',import.meta.url))},
  platform:'node',format:'cjs',bundle:true,write:false,jsx:'automatic',
  external:['react','react-dom','@tabler/icons-react','chart.js'],loader:{'.css':'empty'},
  plugins:[{name:'live-without-network',setup(b){
    b.onResolve({filter:/^\.\/(model|reporting)\.js$/},args=>({
      path:fileURLToPath(new URL(args.path==='./model.js'?'../src/liveModel.js':'../src/liveReporting.js',import.meta.url))
    }))
    b.onLoad({filter:/liveApi\.js$/},()=>({contents:'export function useRead(path){globalThis.paths.push(path);return {data:path?.includes("collection-desk")?globalThis.cash:globalThis.orders}}'}))
  }}]
})
const mod={exports:{}},fixture={}
new Function('module','exports','require','globalThis',result.outputFiles[0].text)(
  mod,mod.exports,createRequire(import.meta.url),fixture)
const day='2026-07-01'
const cash={access:{finance:true},today:day,source:{state:'stale'},groups:[
  {origin:'销售对账',balance:12000,late_count:1,late_amount:345,open:2,pending:1,excess:0},
  {origin:'ERP',balance:null,late_count:0,late_amount:null,open:0,pending:1,excess:0}
]}
function render(user={},balances=cash){
  fixture.paths=[]
  fixture.orders={state:'ready',order_count:123,day_order_count:4,total:220}
  fixture.cash=balances
  mod.exports.initializeAds({source:'qianchuan_agent',days:{[day]:[
    ['1','店铺','2','公司',100,false],['2','二店','2','公司',null,false],['3','三店','3','乙',0,false]
  ]}})
  const session={role:'admin',username:'u',desk_access:['/api/collection-desk'],today:day,...user}
  return renderToStaticMarkup(React.createElement(mod.exports.Overview,{
    session,day,tradeDay:day,go(){},inventory:{},openDesk(){},onFeishu(){}
  })).replace(/<[^>]+>/g,'')
}
test('工作台区分客户数、投放数、当日与累计订单，财务按来源核对应收和逾期',()=>{
  const page=render({role:'finance'})
  assert.match(page,/当日投放客户至少 1 家日报覆盖 2 家/)
  assert.match(page,/已报部分 ¥1.00/)
  assert.match(page,/123 单下单截至 2026-07-01 · 当日下单 4 单/)
  assert.match(page,/销售对账¥120.00 · 2 笔¥3.45 · 1 笔/)
  assert.match(page,/ERP——1 笔/)
  assert.match(page,/财务单已过期/)
})
test('无财务或应收权限、共享预览均不请求应收，接口未确认权限时不显示金额',()=>{
  for (const override of [{role:'editor'},{desk_access:[]},{modules:['finance']},{modules:['collection']},{username:'preview'}]) {
    assert.doesNotMatch(render(override),/应收与逾期|¥120.00/)
    assert.ok(!fixture.paths.some(p=>p.includes('collection-desk')))
  }
  const denied=render({},{...cash,access:{finance:false}})
  assert.match(denied,/应收概况暂不可用/)
  assert.doesNotMatch(denied,/¥120.00/)
})

test('统一管理员模式下共享账号保留应收金额，工作台提前提示飞书需个人账号',()=>{
  const shared=render({username:'preview',unified_admin:true})
  assert.match(shared,/飞书日报 · 需个人账号/)
  assert.doesNotMatch(shared,/订阅飞书日报/)
  assert.match(shared,/销售对账¥120.00/)
  assert.match(render({username:'employee',unified_admin:true}),/订阅飞书日报/)
  assert.match(render({username:'preview',role:'viewer'}),/订阅飞书日报/)
})
