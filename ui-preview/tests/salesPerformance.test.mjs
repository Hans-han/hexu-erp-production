import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import test from 'node:test'
import {fileURLToPath} from 'node:url'
import {build} from 'esbuild'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'

const code=await build({
  entryPoints:[fileURLToPath(new URL('../src/SalesPerformance.jsx',import.meta.url))],
  platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom','@tabler/icons-react'],
  loader:{'.css':'empty'},plugins:[{name:'local-response',setup(b){
    b.onResolve({filter:/liveApi\.js$/},()=>({path:'mock',namespace:'fixture'}))
    b.onLoad({filter:/.*/,namespace:'fixture'},()=>({contents:'export const useRead = read'}))
  }}]
})
const row={owner:'=1+1',brand:'测试品牌',client:'下游公司',orders:3,known_cents:12400,missing_amounts:1,
  gross:12000,refund:500,net:11500,unpriced:1,unassigned:0,cancelled:1,pending:0,lines:5,filters:{owner:'o',brand:'b'}}
const data={day:'2026-12-23',today:'2026-12-24',file_prefix:'分销日报',mode:'pair',filters:{client:'c'},
  summary:row,groups:[row],choices:{owner:[],brand:[],client:[{label:'下游公司',key:'c'}]},
  window:{complete:true,state:'ready',observed_at:'2026-12-24 10:00:12'}}
const require=createRequire(import.meta.url)
function load(data,mode='pair'){
  const mod={exports:{}}
  const read=(path,opts)=>{
    assert.equal(opts.auto,true)
    assert.equal(path,'/api/sales-desk?view=performance&period=yesterday&mode='+mode+'&offset=0')
    return {data}
  }
  new Function('module','exports','require','read',code.outputFiles[0].text)(mod,mod.exports,require,read)
  return mod.exports
}
test('昨日默认看每人每品牌，净业绩、已报商品额、未知金额、最近同步均可见',()=>{
  const page=renderToStaticMarkup(React.createElement(load(data).default))
  assert.match(page,/昨日.*今日实时.*2026-12-23.*最近同步 2026-12-24 10:00:12/)
  assert.match(page,/已核净业绩.*¥115\.00.*已核销售 ¥120\.00.*退款 ¥5\.00.*吉客云商品销售额.*¥124\.00.*1 行金额缺失/)
  assert.match(page,/分销日报-2026-12-23.*下载汇总 CSV.*销售业绩汇总.*测试品牌.*查明细/)
  assert.doesNotMatch(page,/供货|成本|毛利/)
  const empty=renderToStaticMarkup(React.createElement(load({...data,window:{state:'unavailable'}}).default))
  assert.match(empty,/尚未同步吉客云订单/)
  assert.doesNotMatch(empty,/¥0\.00|下载汇总 CSV/)
})
test('业绩下载采用完整分组与去重合计，防公式、路径和二次扩展名',()=>{
  const {performanceCSV,performanceFilename}=load(data)
  const text=performanceCSV({...data,groups:Array(31).fill(row)})
  assert.equal(text.split('\r\n').length,33)
  assert.ok(text.startsWith('\uFEFF"下单日期"'))
  assert.match(text,/"'=1\+1","测试品牌"/)
  assert.match(text,/"合计","","3","124\.00","1","120\.00","5\.00","115\.00".*客户 · 下游公司/)
  assert.doesNotMatch(text,/供货|成本|毛利|税号/)
  assert.equal(performanceFilename('销售团队.CSV','表'),'销售团队.csv')
  assert.equal(performanceFilename('','分销日报-2026-12-23'),'分销日报-2026-12-23.csv')
  assert.doesNotMatch(performanceFilename('../a:b\\c','表'),/[\\/:]/)
})

test('独立销售角色只见自己的品牌业绩，空态提示核对负责人和平台',()=>{
  const personal={...data,summary:{...row,lines:0},groups:[],mode:'brand',window:{...data.window,personal:true,complete:false}}
  const {default:View,performanceCSV}=load(personal,'brand')
  const html=renderToStaticMarkup(React.createElement(View,{session:{role:'sales'}}))
  assert.match(html,/我的业绩.*仅本人已授权订单.*按品牌汇总.*核对同步时间、销售负责人和平台范围/)
  assert.doesNotMatch(html,/全部销售负责人|>按销售<|未分配销售/)
  assert.match(performanceCSV(personal),/仅本人已授权订单/)
})
