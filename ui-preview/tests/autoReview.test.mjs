import test from 'node:test'
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'
import {build} from 'esbuild'
import {JSDOM} from 'jsdom'
import React,{act} from 'react'

const dom=new JSDOM('<main></main>',{url:'http://localhost/',pretendToBeVisual:true})
const {window}=dom
window.HTMLDialogElement.prototype.showModal=function(){this.open=true}
window.HTMLDialogElement.prototype.close=function(){this.open=false}
Object.assign(globalThis,{window,document:window.document,Event:window.Event,IS_REACT_ACT_ENVIRONMENT:true})
const {createRoot}=await import('react-dom/client')
const bundle=await build({
  stdin:{contents:"export {default} from './AutoReview.jsx'; export {bindSession} from './liveApi.js'",
    resolveDir:fileURLToPath(new URL('../src/',import.meta.url))},
  bundle:true,write:false,platform:'node',format:'cjs',external:['react','react-dom','@tabler/icons-react'],loader:{'.css':'empty'}
})
const mod={exports:{}}
new Function('module','exports','require',bundle.outputFiles[0].text)(mod,mod.exports,createRequire(import.meta.url))
const {default:AutoReview,bindSession}=mod.exports
const order={order_no:'JKY001',web_order_no:'0000123',ordered_at:'2026-12-25 12:22:00',lines:1,goods_name:'商品甲',
  state:'exception',reasons:['待核实'],version:'2',progress:'pending',owner:'负责人甲',account:'销售甲'}
const ready={...order,reasons:[],state:'ready',matched:true,sendable:true}
const getButton=name=>Array.from(document.querySelectorAll('button')).find(b=>b.textContent.trim()===name)
const click=name=>act(async()=>{
  const b=getButton(name)
  assert.ok(b && !b.disabled,name)
  b.click()
})
const check=name=>act(async()=>document.querySelector('input[aria-label="'+name+'"]').click())

async function setup(t,patch={},props={}) {
  const writes=[],reads=[],routes=[],memory={}
  const root=createRoot(document.querySelector('main'))
  const original=globalThis.fetch
  t.after(async()=>{await act(async()=>root.unmount());globalThis.fetch=original;bindSession('')})
  const data={admin:true,range_orders:4,range_lines:4,stats:{orders:2,matched:1,lines:2,sendable:1,assigned:1,unassigned:0,exception:1},
    metrics:[{label:'双单号',count:1,total:2,unit:'单'}],revision:'r1',reasons:[{label:'待核实',count:1}],
    offset:0,size:20,total:1,rows:[order],...patch}
  bindSession('ephemeral')
  globalThis.fetch=async(path,opts)=>{
    const url=new URL(path,window.location.href)
    assert.equal(url.pathname,'/api/local/auto-review')
    if(opts.method==='POST'){
      assert.equal(opts.headers['X-CSRF-Token'],'ephemeral')
      writes.push(JSON.parse(opts.body))
      return data.conflict ? Response.json({error:'版本已变化'},{status:409}) : Response.json({ok:true,message:'已更新'})
    }
    reads.push(Object.fromEntries(url.searchParams))
    return Response.json(data)
  }
  await act(async()=>root.render(React.createElement(AutoReview,{go:r=>routes.push(r),memory,...props})))
  return {data,writes,reads,routes,memory}
}

test('管理员按异常原因筛选后定位对应下单日，复检与分配只提交一次', async t=>{
  const {writes,reads,routes,memory}=await setup(t,{}, {initialFilter:'assigned',initialQuery:'JKY'})
  assert.match(document.body.textContent,/50%/)
  assert.equal(reads[0].filter,'assigned')
  await click('待核实')
  assert.equal(reads.at(-1).reason,'待核实')
  assert.equal(memory.autoReview.q,'JKY')
  await click('JKY001')
  assert.deepEqual(routes,[{page:'trade',view:'orders',q:'JKY001',tradeUntil:'2026-12-25'}])
  await click('重新校对并分配')
  assert.deepEqual(writes,[{action:'run'}])
  assert.equal(reads.at(-1).reason,'待核实')
})

test('销售只跟进本人队列，进度回执携带版本，不展示主管操作',async t=>{
  const {writes,data}=await setup(t,{admin:false})
  assert.ok(!getButton('重新校对并分配') && !getButton('送财务审核'))
  assert.doesNotMatch(document.body.textContent,/匹配率|账号管理/)
  data.rows=[{...order,version:'3',progress:'doing'}]
  await click('开始跟进')
  data.rows=[{...order,version:'4',progress:'review'}]
  await click('提交复核')
  assert.deepEqual(writes,[{action:'progress',order_no:'JKY001',version:'2',progress:'doing'},
    {action:'progress',order_no:'JKY001',version:'3',progress:'review'}])
  assert.ok(!getButton('提交复核'))
})

test('异常不能勾选，整单超批次上限不能追加，确认后只提交本次所选',async t=>{
  const {writes}=await setup(t,{rows:[{...ready,lines:49},{...ready,order_no:'JKY002',lines:2},{...order,order_no:'JKY003'}]})
  assert.equal(document.querySelectorAll('input[type=checkbox]').length,2)
  await check('选择 JKY001')
  assert.equal(document.querySelector('[aria-label="选择 JKY002"]').disabled,true)
  await click('送财务审核')
  await click('取消')
  assert.equal(writes.length,0)
  await click('送财务审核')
  await click('确认送审')
  assert.deepEqual(writes,[{action:'submit',orders:['JKY001'],revision:'r1',confirm:true}])
  assert.ok(!document.querySelector('dialog'))
  assert.equal(document.querySelector('[aria-label="选择 JKY001"]').checked,false)
})

test('版本冲突后重新预检，清除勾选且不重复送审',async t=>{
  const {writes,reads}=await setup(t,{rows:[ready],conflict:true})
  await check('选择 JKY001')
  await click('送财务审核')
  await click('确认送审')
  assert.match(document.querySelector('[role=alert]').textContent,/版本已变化/)
  assert.equal(writes.length,1)
  assert.equal(reads.length,2)
  assert.equal(getButton('送财务审核').disabled,true)
})

test('过期快照无送审入口，零分母不显示虚假匹配率',async t=>{
  await setup(t,{rows:[ready],stale:true,metrics:[],stats:{orders:0,matched:0}})
  assert.doesNotMatch(document.body.textContent,/%/)
  assert.ok(!getButton('送财务审核'))
  assert.match(document.querySelector('[role=alert]').textContent,/送审已暂停/)
})

test('含免票商品的订单按实际申请行数限制 50 行，切换页面后不保留勾选',async t=>{
  const {reads,writes}=await setup(t,{rows:[{...ready,lines:51,billable_lines:48},{...ready,order_no:'JKY002',lines:2,billable_lines:2}],total:40})
  await check('选择 JKY001')
  await check('选择 JKY002')
  await click('送财务审核')
  assert.match(document.querySelector('dialog').textContent,/共 50 行/)
  await click('取消')
  await click('下一页')
  assert.equal(reads.at(-1).offset,'20')
  assert.equal(getButton('送财务审核').disabled,true)
  assert.equal(writes.length,0)
})

test('主管退回待复核单只改变跟进状态，账号设置和证据入口可达',async t=>{
  const {writes,routes}=await setup(t,{rows:[{...order,progress:'review'}]},{initialFilter:'review'})
  await click('退回跟进')
  assert.deepEqual(writes,[{action:'progress',order_no:'JKY001',version:'2',progress:'doing'}])
  await click('分销客户关系')
  await click('异常工作台')
  assert.deepEqual(routes,[{page:'distribution'},{page:'exceptions'}])
})

const clusters={groups:8,orders:90,top_orders:60,top:Array.from({length:5},(_,i)=>({id:'c'+i,label:'店铺'+i,orders:12}))}
test('待分配渠道线索默认折叠，点击只筛选，分页保留、切换状态清除',async t=>{
  const {writes,reads}=await setup(t,{clusters,total:30,metrics:[{label:'待核入库候选',count:20,total:30,unit:'单'}],
    corroborated_orders:18},{initialFilter:'unassigned'})
  const panel=document.querySelector('.ar-channels')
  assert.equal(panel.open,false)
  assert.match(document.body.textContent,/18 单金额也相符/)
  await act(async()=>panel.querySelector('summary').click())
  await click('店铺0 12 单')
  assert.equal(reads.at(-1).cluster,'c0')
  await click('下一页')
  assert.equal(reads.at(-1).cluster,'c0')
  await act(async()=>document.querySelector('nav[aria-label="处理状态"] button').click())
  assert.equal(reads.at(-1).filter,'all')
  assert.ok(!('cluster' in reads.at(-1)))
  assert.equal(document.querySelector('.ar-channels'),null)
  assert.equal(writes.length,0)
})

test('销售不显示渠道线索或供货凭证说明',async t=>{
  await setup(t,{clusters,admin:false,corroborated_orders:18},{initialFilter:'unassigned'})
  assert.doesNotMatch(document.body.textContent,/渠道线索|店铺0|供货单价/)
})

const coverage={
  stats:{orders:9,matched:0,lines:11,sendable:0,assigned:0,unassigned:9,exception:9},
  owner_summary:{unbound:[{owner:'销售待绑甲',orders:1}],candidates:2,suggestions:[{owner:'销售候选乙',orders:2}],
    channels:[{label:'渠道样例丙',orders:8,customers:4,prior_owners:1}]},
  supplement:{checked:9,observed:'2026-12-27 12:00:00',batches:3,crm_checked:7,crm_added:0,sales_candidates:1,
    purchase_refs:2,receipts:3,uncosted:1},
  customer_evidence:{candidates:8,groups:3,top_orders:8,confirmed_entities:1,code_hints:2,alias_only:5,conflicts:1,added:0}
}
test('主管可展开吉客云补采与客户编号复核摘要，切换待分配才展示绑定线索',async t=>{
  const {routes,writes}=await setup(t,coverage)
  const panels=document.querySelectorAll('.ar-evidence')
  assert.equal(panels.length,2)
  assert.ok(Array.from(panels).every(p=>!p.open))
  await act(async()=>panels[0].querySelector('summary').click())
  assert.match(panels[0].textContent,/吉客云补采结果截至 2026-12-27/)
  assert.match(panels[0].textContent,/销售单 API 查询批次3 批/)
  assert.match(panels[0].textContent,/档案补齐编号0 单/)
  assert.match(panels[1].textContent,/8 单可分为 3 组 · 前 3 组覆盖 8 单/)
  assert.doesNotMatch(document.body.textContent,/销售待绑甲/)
  await click('待分配 9')
  const owners=document.querySelector('.ar-owners')
  assert.equal(owners.open,false)
  await act(async()=>owners.querySelector('summary').click())
  assert.match(owners.textContent,/销售待绑甲 · 1 单/)
  assert.match(owners.textContent,/销售候选乙 · 2 单/)
  assert.match(owners.textContent,/渠道样例丙8 单4 个客户编号 · 历史销售 1 人/)
  assert.match(owners.textContent,/不会自动派单或授权/)
  await click('账号管理')
  assert.deepEqual(routes,[{page:'staff'}])
  assert.deepEqual(writes,[])
})

test('补采字段未取得时隐藏，实测为零仍展示',async t=>{
  await setup(t,{supplement:{checked:0,uncosted:null},customer_evidence:{}})
  assert.equal(document.querySelectorAll('.ar-evidence').length,1)
  assert.match(document.body.textContent,/原单身份已核0 单/)
  assert.doesNotMatch(document.body.textContent,/查询批次|客户编号复核|原表未核算|原单有业务员|待续查|档案冲突|尚未取回/)
})

test('即使意外附带主管数据，销售也看不到负责人、补采及客户归属线索',async t=>{
  await setup(t,{...coverage,admin:false,supplement:{...coverage.supplement,crm_pending:1,receipt_pending:1,direct_sellers:2,crm_conflicts:0}},{initialFilter:'unassigned'})
  assert.doesNotMatch(document.body.textContent,/销售待绑甲|销售候选乙|渠道样例丙|吉客云补采结果|客户编号复核|供货|负责人甲|待续查|原表未核算|业务员|档案冲突|尚未取回/)
})

const groupLinks=Array.from({length:6},(_,i)=>({id:'opaque'+i,orders:7-i,label:'脱敏渠道组'+i,code_hint:i===2}))
test('客户编号复核最多列出五个分销组，可按组转到客户维护，不保存任何变更',async t=>{
  const {routes,writes}=await setup(t,{updated_at:'2026-12-27 13:40:00',
    customer_evidence:{...coverage.customer_evidence,groups:6,top:groupLinks},
    supplement:{...coverage.supplement,crm_accounts:7,receipt_docs:11,priced_receipts:2,
      receipt_unpriced:1,verified_supply:0,masked:2}})
  const panels=document.querySelectorAll('.ar-evidence')
  assert.match(document.body.textContent,/上次复检 2026-12-27/)
  assert.match(panels[0].textContent,/查询客户账号7 个/)
  assert.match(panels[0].textContent,/查回入库单11 份/)
  assert.match(panels[0].textContent,/供货凭证通过0 单/)
  assert.match(panels[0].textContent,/入库单价仅供核对/)
  await act(async()=>panels[1].querySelector('summary').click())
  const groups=panels[1].querySelectorAll('button')
  assert.equal(groups.length,5)
  assert.match(groups[2].textContent,/有编号线索/)
  assert.doesNotMatch(document.body.textContent,/opaque|脱敏渠道组5/)
  await act(async()=>groups[2].click())
  assert.deepEqual(routes,[{page:'distribution',initialShop:'opaque2'}])
  assert.deepEqual(writes,[])
})
test('销售无法通过组线索跳入客户维护',async t=>{
  await setup(t,{admin:false,customer_evidence:{...coverage.customer_evidence,top:groupLinks}})
  assert.doesNotMatch(document.body.textContent,/脱敏渠道组|有编号线索/)
  assert.equal(document.querySelector('[aria-label="前往分销客户维护"]'),null)
})

test('补采摘要区分原单与线索，未完成的两类查询只显示一次提示',async t=>{
  await setup(t,{supplement:{...coverage.supplement,crm_pending:5,receipt_pending:7,direct_sellers:3,crm_conflicts:0}})
  const panel=document.querySelector('.ar-evidence')
  assert.equal(panel.open,false)
  assert.match(panel.querySelector('summary').textContent,/部分资料尚未取回，未计入已核/)
  assert.equal(panel.textContent.match(/尚未取回/g).length,1)
  assert.match(panel.textContent,/待续查客户账号5 个/)
  assert.match(panel.textContent,/待续查入库单7 份/)
  assert.match(panel.textContent,/额外销售线索1 单/)
  assert.match(panel.textContent,/原单有业务员3 单/)
  assert.match(panel.textContent,/原表未核算1 单/)
  assert.match(panel.textContent,/客户档案冲突0 单/)
  const names=Array.from(panel.querySelectorAll('dt'),e=>e.textContent)
  assert.equal(new Set(names).size,names.length)
})

test('补采待续查明确为零时保留计数，隐藏缺失提示',async t=>{
  await setup(t,{supplement:{crm_pending:0,receipt_pending:0}})
  assert.match(document.body.textContent,/待续查客户账号0 个待续查入库单0 份/)
  assert.doesNotMatch(document.body.textContent,/尚未取回/)
})

const withProof={...order,receipts:[{receipt_no:'RK002',purchase_no:'',qty:1,unit:'件',sku:'090',taxed_cents:1540}]}

test('管理员可按入库金额线索查看订单，入库单价与采购单号分开显示',async t=>{
  const {reads,writes}=await setup(t,{rows:[withProof],supplement:{checked:1},reasons:[{label:'入库有价待核采购单',count:1}]})
  assert.match(document.body.textContent,/RK002/)
  assert.match(document.body.textContent,/入库含税单价 ¥15[.]40/)
  assert.match(document.body.textContent,/来源未列采购单号/)
  await click('查看入库有价的 1 单')
  assert.equal(reads.at(-1).reason,'入库有价待核采购单')
  assert.equal(writes.length,0)
})

test('销售视图禁止展示入库凭证与业务员提示',async t=>{
  await setup(t,{admin:false,rows:[{...withProof,owner_hint:'候选姓名'}]})
  assert.doesNotMatch(document.body.textContent,/RK002|入库含税单价|候选姓名/)
})
