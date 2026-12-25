// Render the actual sales list and drawers. All responses stay in memory.
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'
import {setTimeout as wait} from 'node:timers/promises'
import test from 'node:test'
import {JSDOM} from 'jsdom'
import React,{act} from 'react'
import {build} from 'esbuild'

const {window:w}=new JSDOM('<main></main>',{url:'https://example.invalid/',pretendToBeVisual:true})
for(const name of ['window','document','navigator','CustomEvent','Event','HTMLElement']){
  Object.defineProperty(globalThis,name,{value:w[name],configurable:true})
}
globalThis.IS_REACT_ACT_ENVIRONMENT=true
w.HTMLDialogElement.prototype.showModal=function(){this.open=true}
w.HTMLDialogElement.prototype.close=function(){this.open=false}
w.HTMLElement.prototype.scrollIntoView=function(){}
const {createRoot}=await import('react-dom/client')
const compiled=await build({
  stdin:{contents:"export {LiveTrade} from './LiveTrade.jsx'; export {bindSession} from './liveApi.js'",
    resolveDir:fileURLToPath(new URL('../src/',import.meta.url))},
  platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'}
})
const mod={exports:{}}
new Function('module','exports','require',compiled.outputFiles[0].text)(mod,mod.exports,createRequire(import.meta.url))
const {LiveTrade,bindSession}=mod.exports
bindSession('fixture')
const day='2026-12-24',path='/api/sales-desk'
const goods={order_no:'JK-001',line_id:'L1',web_order_no:'000057',web_sub_order_no:'000057-02',
  ordered_at:day+' 10:35:00',sku:'A-1',goods_name:'茶杯',unit:'只',status:'9090',status_name:'交易完成',
  qty:2,goods_type:'组合装子件',combo_name:'双杯礼盒',combo_sku:'BOX-1',spec:'230ml',category:'杯具',
  warehouse_name:'江南发货仓',warehouse_code:'001',inventory_warehouse_name:'市区库存仓',
  trade_goods_name:'礼盒',trade_spec:'两只装',trade_unit:'套',trade_sku:'BOX-1',source_client:'甲客户',
  source_brand:'品牌甲',source_platform:'商城',source_sale_unit_cents:2300,source_customer_unit_cents:2800,
  sale_cents:4600,amount_cents:5600,allocated_cents:4500,review_issues:['商品单位与交易单位不一致']}
const hint={client:'甲客户',platform:'商城',brand:'品牌甲',sku:'A-1',sale:2300,supply:1250,
  sources:{sale:'吉客云销售单价',supply:'基础价'},signature:'prefill',missing:[],
  conflicts:goods.review_issues,review_issues:goods.review_issues,variance_issues:goods.review_issues}
const q=selector=>document.querySelector(selector)
const button=label=>[...document.querySelectorAll('button')].find(b=>b.textContent===label)
const click=async node=>act(async()=>{node.click()})
const field=label=>[...document.querySelectorAll('dialog label')].find(el=>el.firstChild.textContent===label).querySelector('input')
async function fill(input,value){
  await act(async()=>{
    Object.getOwnPropertyDescriptor(w.HTMLInputElement.prototype,'value').set.call(input,value)
    input.dispatchEvent(new Event('input',{bubbles:true}))
  })
}

async function mount(t,role,view,query='',override={}){
  const details={...goods,...override}
  const calls=[],writes=[],root=createRoot(q('main'))
  t.after(()=>act(async()=>root.unmount()))
  const session={role,today:day,desk_access:[path],desk_writes:[path]}
  globalThis.fetch=async (url,opts)=>{
    if(opts.method==='POST'){
      writes.push(JSON.parse(opts.body))
      return Response.json({ok:true})
    }
    const params=Object.fromEntries(new URL(url,w.location).searchParams)
    if(params.view==='line')return Response.json({rights:{edit:true,source:true,finance:true},version:1,
      live:{row:details,signature:'source'},rules:[],rates:[],suggestion:hint,variance_issues:hint.variance_issues})
    if(params.view==='invoice_meta')return Response.json({items:[],version:1,
      unpriced:JSON.parse(params.ids).map(line_id=>({line_id,status:'unpriced',invoice_need:'pending'}))})
    calls.push(params)
    const offset=Number(params.offset),review=params.pricing==='review'||params.review==='needed'
    const row={...details,suggestion:hint}
    const rows=review?[row,{...row,order_no:'JK-002',line_id:'L2'}]:[{...row,status_name:'',review_issues:[]}]
    return Response.json({snapshot:{...params,offset,state:'ready',limit:1,total:rows.length,order_count:rows.length,
      next_offset:offset+1<rows.length?offset+1:null,rows:rows.slice(offset,offset+1)}})
  }
  await act(async()=>root.render(React.createElement(LiveTrade,{route:{view,q:query},day,session})))
  return {calls,writes}
}
test('财务核价默认跨页复核，切换范围回到首页并保留批量入口的边界',async t=>{
  const {calls,writes}=await mount(t,'finance','pricing')
  assert.equal(calls[0].pricing,'review')
  assert.equal(calls[0].review,undefined)
  assert.match(q('.sales-count').textContent,/待复核 2 单/)
  assert.doesNotMatch(q('.sales-list').textContent,/批量核价|跨页分组核价/)
  assert.match(q('.sw-price').textContent,/商品单位与交易单位不一致/)
  await click(button('下一页'))
  assert.equal(calls.at(-1).pricing,'review')
  assert.match(q('.sw-price').textContent,/JK-002/)
  await click(button('只看待核价'))
  assert.equal(calls.at(-1).offset,'0')
  assert.equal(calls.at(-1).pricing,'pending')
  assert.match(q('.sales-list').textContent,/批量核价/)
  await click(button('全部订单'))
  assert.equal(calls.at(-1).pricing,undefined)
  assert.match(q('.sw-price').textContent,/已完成/)
  assert.deepEqual(writes,[])
})
test('按双号进入核价先查全量，组合装只预填，可逐行复核并保留两份签名',async t=>{
  const {calls,writes}=await mount(t,'finance','pricing','JK-001 000057')
  assert.equal(calls[0].pricing,undefined)
  await click(button('待复核'))
  assert.equal(calls.at(-1).q,'JK-001 000057')
  for(const value of ['JK-001','000057','交易完成','组合装子件','双杯礼盒','230ml','江南发货仓'])
    assert.ok(q('.sw-price').textContent.includes(value),value)
  await click(button('去核价'))
  for(let i=0;i<100&&!q('dialog .os-facts');i++)await act(()=>wait(10))
  for(const value of ['000057-02','市区库存仓','BOX-1','交易规格','两只装','¥23.00','¥28.00'])
    assert.ok(q('dialog .os-facts').textContent.includes(value),value)
  const facts=q('dialog .os-facts')
  assert.match(facts.textContent,/发货仓库江南发货仓 · 001/)
  assert.match(facts.textContent,/库存仓库市区库存仓/)
  assert.doesNotMatch(facts.textContent,/货品类型|货品分类|吉客云原始品牌|货品单位/)
  assert.match(facts.textContent,/交易单位套/)
  assert.equal(field('销售价').value,'23.00')
  assert.equal(field('供货参考价').value,'12.50')
  const guide=q('dialog [aria-label="金额核对参考"]')
  assert.match(guide.children[0].textContent,/供货核价参考 · 供货价 × 2 = ¥25.00/)
  assert.match(guide.children[1].textContent,/销售核价参考 · 销售价 × 2 = ¥46.00/)
  assert.match(guide.children[1].textContent,/未确认应收/)
  assert.equal(q('.sd-original').open,true)
  const box=q('dialog .sd-ar-check input')
  assert.match(box.parentElement.textContent,/商品单位与交易单位不一致/)
  await click(box)
  await fill(field('备注'),'只核子件')
  assert.equal(box.checked,false)
  await click(box)
  assert.deepEqual(writes,[])
  await click(button('保存订单核价'))
  assert.equal(writes.length,1)
  const {action,line_id,sale,supply,note,confirm_variance,signature,prefill_signature}=writes[0]
  assert.deepEqual([action,line_id,sale,supply,note,confirm_variance,signature,prefill_signature],
    ['line','L1',2300,1250,'只核子件',true,'source','prefill'])
})
test('销售只查原单异常，保留双号和缺漏原因，不显示财务建议价或下载错误范围',async t=>{
  const {calls,writes}=await mount(t,'sales','orders')
  assert.equal(calls[0].review,undefined)
  assert.match(q('main').textContent,/下载订单表/)
  await click(button('待复核'))
  assert.equal(calls.at(-1).review,'needed')
  assert.equal(calls.at(-1).pricing,undefined)
  await click(q('button.os-review'))
  assert.match(q('dialog').textContent,/商品单位与交易单位不一致/)
  assert.match(q('dialog').textContent,/000057-02/)
  assert.doesNotMatch(document.body.textContent,/下载订单表|供货|采购价|成本|毛利|核价与进项|12\.50/)
  assert.deepEqual(writes,[])
})
test('展开吉客云原单：相同仓库合并并保留编码，不混淆相同金额的口径',async t=>{
  const {writes}=await mount(t,'finance','pricing','JK-001 000057',{
    warehouse_name:'江南仓',inventory_warehouse_name:'江南仓',
    trade_goods_name:'茶杯',trade_sku:'A-1',trade_spec:'230ml',trade_unit:'只',
    source_customer_unit_cents:2300,allocated_cents:4600,amount_cents:4600,barcode:'',combo_name:'',combo_sku:''
  })
  await click(button('待复核'))
  await click(button('去核价'))
  for(let i=0;i<100&&!q('dialog .os-facts');i++)await act(()=>wait(10))
  const panel=q('dialog .sd-original')
  const facts=Object.fromEntries([...panel.querySelectorAll('.os-facts div')].map(el=>[el.querySelector('dt').textContent,el.querySelector('dd').textContent]))
  assert.equal(facts['仓库'],'江南仓 · 001')
  for(const name of ['发货仓库','库存仓库','仓库编码','交易品名','交易货号','交易规格','交易单位','货品类型','货品分类','吉客云原始品牌'])
    assert.equal(facts[name],undefined,name)
  assert.equal(facts['原单销售单价'],'¥23.00')
  assert.equal(facts['终端单价'],'¥23.00')
  assert.equal(facts['分摊后金额'],'¥46.00')
  assert.equal(facts['终端金额'],'¥46.00')
  assert.match(panel.querySelector('summary').textContent,/商品销售金额 ¥46.00/)
  assert.doesNotMatch(panel.textContent,/未提供/)
  assert.deepEqual(writes,[])
})
test.after(()=>w.close())
