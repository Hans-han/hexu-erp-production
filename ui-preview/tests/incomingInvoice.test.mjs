import test from 'node:test'
import assert from 'node:assert/strict'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'

async function load(name){
 const result=await build({entryPoints:[fileURLToPath(new URL('../src/'+name+'.jsx',import.meta.url))],
   platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'}})
 const mod={exports:{}}
 new Function('module','exports','require',result.outputFiles[0].text)(mod,mod.exports,createRequire(import.meta.url))
 return mod.exports
}
const {default:IncomingInvoice,checkIncoming}=await load('IncomingInvoice')
const {default:InvoiceCheck}=await load('InvoiceCheck')
const row={order_no:'001',line_id:'a',status:'9090',goods_name:'杏仁饼',qty:3}
const line={source:row,client:'甲',sku:'01',invoice_need:'none',invoice_qty:3}
const totals={supply_total:3600,net:4500}
const data={rights:{finance:true},line,totals,titles:[{id:1,title:'甲客户',tax:'11111111'}]}
const form={supplier:'甲供货厂',in_no:'001-A',incoming:row.goods_name,in_qty:'3',in_amount:'36.00',
 receipt_qty:'',receipt_ref:'',reason:'',in_diff_reason:'',in_diff_confirmed:false,confirmed:true,correction_reason:''}
const saved={supplier:form.supplier,in_no:'001-A',incoming:'杏仁酥饼',in_qty:2,in_amount:3600,
 receipt_qty:3,receipt_ref:'RK-001',reason:'同一货号和规格',in_diff_confirmed:true,
 in_diff_reason:'整箱折算',confirmed:true,actor:'财务甲',day:'2026-01-01'}
function value(raw){
 if(!raw)return null
 if(!/^\d{1,12}(\.\d{1,2})?$/.test(raw))throw Error('金额格式')
 return Math.round(+raw*100)
}
const check=(changes={},overrides={})=>checkIncoming({...form,...changes},{...line,...overrides},totals,value)
function render(component,overrides={},more={}){
 return renderToStaticMarkup(React.createElement(component,{row,edit:true,save(){},value,openNames(){},openIncoming(){},
    data:{...data,line:{...line,...overrides},...more}}))
}

test('核价前仅暂存票面，可留空金额或数量，不复制确认状态',()=>{
 const draft=changes=>checkIncoming({...form,...changes},line,null,value,true)
 const entry=draft({in_qty:'',in_amount:'',incoming:'缩写'}).entry
 assert.deepEqual(entry,{supplier:form.supplier,in_no:form.in_no,incoming:'缩写',reason:form.reason})
 assert.equal(draft({in_qty:'2',in_amount:'31.20'}).entry.in_amount,3120)
 for(const bad of [{in_no:''},{incoming:''},{supplier:''},{in_qty:'0'},{in_amount:'??'}])
   assert.equal(draft(bad).entry,null)
 const html=render(IncomingInvoice,{}, {incoming_draft:entry})
 assert.match(html,/进项草稿/)
 assert.match(html,/金额待填/)
 assert.doesNotMatch(html,/NaN|checked=""/)
})

test('无需销项可独立保存供方票，保留票号前导零、分和原名',()=>{
 const html=render(IncomingInvoice)
 assert.match(html,/下游无需开票/)
 assert.match(html,/保存进项票/)
 assert.match(html,/核对四方品名/)
 assert.doesNotMatch(html,/新增客户抬头|下游发票品名|申请票种/)
 assert.deepEqual(check().entry,{supplier:'甲供货厂',in_no:'001-A',incoming:'杏仁饼',in_qty:3,in_amount:3600,reason:'',confirmed:true})
 assert.equal(render(IncomingInvoice,{}, {rights:{finance:false}}),'')
})
test('异名要有依据，映射要求供方及品名同时一致，金额按分校验',()=>{
 const aliases={incoming:'杏仁酥饼',reason:'同一货号和规格'}
 assert.equal(check({incoming:aliases.incoming}).entry,null)
 assert.equal(check(aliases).entry.reason,aliases.reason)
 const name_map={incoming:aliases.incoming,supplier:form.supplier}
 assert.equal(check(aliases,{name_map}).entry.incoming,aliases.incoming)
 assert.equal(check({...aliases,supplier:'乙'},{name_map}).entry,null)
 assert.equal(check({},{name_map}).entry,null)
 for(const invalid of [{in_amount:'36.01'},{in_amount:'36.000'},{in_no:'票号'},{in_qty:'0'},
   {in_qty:'-3'},{in_qty:'3.2'},{confirmed:false},{supplier:' '},{incoming:''}]){
   assert.equal(check(invalid).entry,null)
 }
})
test('票面与原单或实收不同须核实，同量时清除差异，实收零件必须配收货凭证',()=>{
 const confirm={in_diff_confirmed:true,in_diff_reason:'折合'}
 for(const diff of [{in_qty:'2'},{receipt_qty:'0',receipt_ref:'RK-001'}]){
  assert.equal(check(diff).diff,true)
  assert.equal(check(diff).entry,null)
  assert.equal(check({...diff,in_diff_confirmed:true}).entry,null)
  assert.equal(check({...diff,...confirm}).entry.in_diff_confirmed,true)
 }
 assert.equal(check({receipt_qty:'0',receipt_ref:'RK-001',...confirm}).entry.receipt_qty,0)
 assert.equal(check({receipt_qty:'0',...confirm}).entry,null)
 assert.equal(check({receipt_ref:'RK-001'}).entry,null)
 assert.ok(!('in_diff_reason' in check(confirm).entry))
})
test('更正要保留依据和历史，已关账或已核整票等锁定情形只读',()=>{
 const overrides={incoming_invoice:{...saved,history:[{...saved,in_no:'OLD-1'}]}}
 assert.equal(check({},overrides).entry,null)
 assert.equal(check({correction_reason:'重核票面'},overrides).entry.correction_reason,'重核票面')
 const html=render(IncomingInvoice,overrides)
 for(const key of ['更正进项票','异名已核对','整箱折算','OLD-1'])assert.ok(html.includes(key))
 for(const lock of [{closed:true},{hold:'复核'},{invoice:{}},{invoice_history:[{issued:{}}]},
      {source:{...row,status:'1234'}}]){
  assert.doesNotMatch(render(IncomingInvoice,{...overrides,...lock}),/更正进项票|保存进项票/)
 }
 const invoice_groups=[{side:'in',number:saved.in_no,verified:true,count:1,orders:['001'],amount:3600}]
 const verified=render(IncomingInvoice,overrides,{invoice_groups})
 assert.match(verified,/整票已核对/)
 assert.doesNotMatch(verified,/更正进项票/)
})
test('无需开票时没有销项表单。改为普票后沿用异名进项，允许按原单名称申请',()=>{
 const none=render(InvoiceCheck,{incoming_invoice:saved})
 assert.match(none,/调整「下游开票需求」/)
 assert.doesNotMatch(none,/财务确认，加入待开票|审核通过，加入待开票|新增客户抬头|上游发票号码<input/)
 const normal={invoice_need:'normal',invoice_kind:'普票'}
 const html=render(InvoiceCheck,{...normal,incoming_invoice:saved})
 for(const key of ['本次沿用已登记进项','申请品名</small><strong>杏仁饼','杏仁酥饼','同一货号和规格','整箱折算','RK-001'])assert.ok(html.includes(key))
 assert.doesNotMatch(html,/上游发票号码<input|数量差异原因<input|发票品名与台账不一致/)
 assert.match(render(InvoiceCheck,normal),/上游发票号码<input/)
})
test('专票缺税号时展开补录，直核与审核销售申请分别提示去向',()=>{
 const special={invoice_need:'special',invoice_kind:'专票'}
 const html=render(InvoiceCheck,special,{titles:[{id:1,title:'甲客户',tax:''}]})
 assert.match(html,/<details open=""><summary>专票需补充税号/)
 assert.match(html,/value="甲客户"/)
 assert.match(html,/财务确认，加入待开票/)
 const pending=render(InvoiceCheck,{...special,invoice_request:{kind:'专票',title_id:1,status:'pending',title:'甲客户'}})
 assert.match(pending,/审核通过，加入待开票/)
 assert.doesNotMatch(pending,/财务确认，加入待开票/)
})
test('四方品名保留现有进项，隐藏其他供方的预填项，实际销票单独录入',()=>{
 const product={sku:line.sku,name:row.goods_name}
 const alias_options={products:[product],exact:[line.sku],templates:[
   {id:1,product,supplier:'其他供方',incoming:'其他品名',ledger:'错误台账',outgoing:'错误销项'}]}
 const normal={invoice_need:'normal',invoice_kind:'普票',incoming_invoice:saved}
 const html=render(InvoiceCheck,normal,{alias_options})
 assert.match(html,/供方和进项品名取自已登记的进项发票/)
 assert.doesNotMatch(html,/其他供方|其他品名|错误销项/)
 const invoice={...saved,title:data.titles[0],kind:'普票',name:row.goods_name,out_qty:3,amount:4500}
 const approved=render(InvoiceCheck,{...normal,invoice})
 assert.doesNotMatch(approved,/下游发票号码<input/)
 assert.match(approved,/交接流水号/)
 assert.match(render(InvoiceCheck,{...normal,invoice:{...invoice,handoff:{reference:'R1'}}}),/下游发票号码<input[^>]*value=""/)
 assert.match(render(IncomingInvoice,{invoice_need:'normal',invoice}),/001-A/)
})

test('已登记进项或待审申请锁定核价，退回后无进项的订单恢复编辑',async()=>{
 const {Line}=await load('SalesDesk')
 const htmlFor=patch=>renderToStaticMarkup(React.createElement(Line,{
   row:{...row,ordered_at:'2026-12-01',sale_cents:4500,sku:'01'},
   data:{...data,rules:[],rates:[],contracts:[],cost_rules:[],
     line:{...line,tickets:[],sale:1500,supply:1200,...patch}}}))
 for(const [patch,reason] of [[{incoming_invoice:saved},'已登记进项发票'],[{invoice_request:{status:'pending'}},'开票申请待审核']]){
   const html=htmlFor(patch)
   assert.match(html,/<fieldset class="sd-grid" disabled/)
   assert.ok(html.includes(reason))
   assert.doesNotMatch(html,/保存订单核价/)
 }
 assert.match(htmlFor({invoice_request:{status:'returned'}}),/保存订单核价/)
})
