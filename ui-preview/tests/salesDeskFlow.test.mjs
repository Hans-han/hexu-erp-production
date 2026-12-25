import assert from 'node:assert/strict'
import test from 'node:test'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {build} from 'esbuild'
import {statementRows,csvCell} from '../src/invoiceRows.js'

const result=await build({
  stdin:{contents:"export {default as Sales} from './SalesDesk.jsx'",resolveDir:fileURLToPath(new URL('../src/',import.meta.url))},
  platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'},
  plugins:[{name:'fixtures',setup(b){
    b.onLoad({filter:/liveApi\.js$/},()=>({contents:`
      export const useRead=url=>({data:url?globalThis.read(url):null})
      export const post=()=>{throw Error('unexpected write')}
      export const api=()=>{throw Error('unexpected read')}
    `}))
  }}]
})
const req=createRequire(import.meta.url)
const source={line_id:'A',order_no:'J001',web_order_no:'001789456',ordered_at:'2026-12-02 11:00:01',sku:'010',status:'9090',qty:3,
  goods_name:'原品名',source_client:'嘉禾商贸',source_brand:'测试品牌',sale_cents:18000}
const display={name:'客户品名',spec:'120g',barcode:'00123456',modified:true}
const item={line_id:'A',status:'none',invoice_need:'normal',qty:3,name:'原品名',net:15600,client:'嘉禾商贸',titles:[{id:3,title:'甲方',has_tax:true}]}
const record={...item,source,brand:'测试品牌',platform:'测试店',tickets:[],sale:5200,supply:2876,owner:'销售甲',invoice_request:null}
const ticket={kind:'普票',name:source.goods_name,title:{title:'甲方',tax:'913234567891234567'}}
const rows=[{...record,status:'ready',invoice:ticket,tax_verified:true},{...record,status:'ready',source:{...source,line_id:'B',order_no:'J002'},invoice:ticket,tax_verified:false}]
const pool={version:1,rows,limit:50,offset:0,total:2,counts:Object.fromEntries(['all','ready','blocked','handoff','issued','pending','returned']
  .map(name=>[name,{count:name==='ready'?2:0,total:name==='ready'?31200:0}]))}
function render({role='admin',initial='sale',order=source,stage,canWrite=true,line=record,onCollection,promoGiftNote=false}={}){
  const session={username:'test',role,today:'2026-12-02',desk_writes:canWrite?['/api/sales-desk']:[]}
  const mod={exports:{}},requests=[]
  function read(url){
    const params=new URL(url,'https://example.invalid').searchParams
    const view=params.get('view')
    requests.push([view,params.get('status')])
    if(view==='order_notes')return {order_no:source.order_no,total:0,rows:[]}
    if(view==='invoice_pool')return pool
    if(view==='invoice_meta')return {version:1,items:[item],unpriced:[]}
    const shared={rights:{edit:canWrite,source:true,finance:role==='admin'},version:1,display,promo_gift_note:promoGiftNote,live:{row:promoGiftNote?{...source,trade_goods_name:'主品原单名称',trade_spec:'颜色:共到手45ml+眼油1g;尺码:如图'}:source},rules:[],rates:[],platforms:[],plans:[]}
    if(view==='source')return {...shared,snapshot:{state:'ready',total:1,offset:0,limit:50,start:'2026-11-20',end:'2026-12-02',rows:[source]}}
    if(view==='line')return {...shared,line,totals:{gross:15600,refund:0,net:15600}}
    throw Error('unexpected view '+url)
  }
  new Function('module','exports','require','document','globalThis',result.outputFiles[0].text)(
    mod,mod.exports,s=>s==='react-dom'?{...req(s),createPortal:x=>x}:req(s),{body:{}},{read})
  const html=renderToStaticMarkup(React.createElement(mod.exports.Sales,{session,initial,order,stage,onCollection}))
  return {html,requests}
}
const tabs=html=>html.match(/<nav[^>]*aria-label="商品行业务".*?<\/nav>/s)?.[0]
test('销售单的四项业务与核价进项使用独立导航，保留双号和原始名称',()=>{
  const {html}=render()
  assert.match(tabs(html),/销售单.*财务开票.*应收确认.*售后工单/)
  assert.doesNotMatch(tabs(html),/核价|进项/)
  for(const text of ['客户品名','原品名','001789456','J001','156.00'])assert.ok(html.includes(text),text)
  const incoming=render({initial:'incoming',line:null}).html
  assert.match(tabs(incoming),/核价与成本.*进项与品名/)
  assert.doesNotMatch(tabs(incoming),/售后工单|应收确认|财务开票/)
  assert.match(incoming,/进项商品资料.*客户品名.*120g.*00123456.*010/s)
  assert.match(incoming,/暂存上游进项票/)
  const price=render({initial:'price',line:null}).html
  assert.match(price,/供货参考价/)
  assert.match(price,/value="嘉禾商贸"/)
})
test('销售角色即使收到旧路由、锁单或只读数据，也不会进入成本组件',()=>{
  for(const initial of ['sale','price','incoming','notes','after','invoice','receivable']){
    for(const patch of [{},{closed:true},{hold:'需复核'}]){
      const {html,requests}=render({role:'sales',initial,line:{...record,...patch}})
      assert.match(tabs(html),/销售单.*开票申请.*应收确认.*售后工单/)
      assert.doesNotMatch(html,/供货|费率|成本|毛利|核价与进项|开票池|28\.76|试算|批量核价/)
      assert.ok(requests.every(([view])=>['line','order_notes','invoice_meta'].includes(view)))
    }
  }
  assert.doesNotMatch(render({role:'sales',canWrite:false,initial:'price',line:null}).html,/试算|供货|成本/)
  assert.doesNotMatch(render({role:'sales',initial:'after'}).html,/<option[^>]*>已确认/)
})
test('销售只对已确认有单号且有本人应收权限的记录提供跟进入口',()=>{
  const props={role:'sales',initial:'receivable',line:{...record,receivable_confirmed:true,receivable_bill:'AR001'}}
  assert.match(render({...props,onCollection:()=>{}}).html,/本人应收跟进/)
  assert.doesNotMatch(render(props).html,/本人应收跟进/)
  assert.doesNotMatch(render({...props,onCollection:()=>{},line:record}).html,/本人应收跟进/)
})
test('批量开票直达已审核清单，未核进项无法勾选，开票池保留跳转',()=>{
  const {html,requests}=render({order:null,initial:'bulk',stage:'all'})
  assert.deepEqual(requests,[['invoice_pool','ready']])
  assert.match(html,/批量开票筛选与处理/)
  assert.doesNotMatch(html,/io-cards|开票品名校对|内部交接 Excel/)
  assert.match(html,/导出税局开票表/)
  assert.match(html,/选择 J001/)
  assert.doesNotMatch(html,/选择 J002/)
  assert.match(html,/核对进项/)
  const other=render({order:null,initial:'pool',stage:'ready'}).html
  assert.match(other,/前往批量开票/)
  assert.doesNotMatch(other,/导出税局开票表/)
  const limited=render({role:'sales',order:null,initial:'bulk'})
  assert.deepEqual(limited.requests,[['source',null]])
  assert.doesNotMatch(limited.html,/批量开票|成本|毛利|供货/)
})
test('对账 CSV 显示最新维护资料，保留吉客云原始名称和台账名',()=>{
  const [fields,row]=statementRows([{...record,display,name_map:{ledger:'台账品名',product:{}}}],false,()=> '已完成')
  assert.equal(row.length,fields.length)
  for(const [col,val] of [['商品',display.name],['原单品名',source.goods_name],['内部台账品名','台账品名'],['网店订单号',source.web_order_no],['规格','120g'],['条码',display.barcode]])
    assert.equal(row[fields.indexOf(col)],val)
  assert.equal(csvCell(row[fields.indexOf('条码')]),'"\'00123456"')
})

test('促销组合在原单分列主品和赠品说明，不改原文或金额',()=>{
 const html=render({promoGiftNote:true,initial:'price',line:null}).html
 assert.match(html,/主品（交易品名）.*主品原单名称/)
 assert.match(html,/赠品／到手说明.*共到手45ml\+眼油1g/)
 assert.match(html,/商品销售金额 ¥180\.00/)
})
