// In-memory browser and API responses. This test never writes to the local ledger.
import assert from 'node:assert/strict'
import {registerHooks} from 'node:module'
import {readFileSync} from 'node:fs'
import {transformSync} from 'esbuild'
import {setTimeout as wait} from 'node:timers/promises'
import {act,createElement as h} from 'react'
import {JSDOM} from 'jsdom'

registerHooks({load(url,ctx,next){
 if(url.endsWith('.css'))return {format:'module',shortCircuit:true,source:''}
 if(!url.endsWith('.jsx'))return next(url,ctx)
 return {format:'module',shortCircuit:true,source:transformSync(readFileSync(new URL(url),'utf8'),{loader:'jsx',format:'esm'}).code}
}})
const dom=new JSDOM('<main></main>',{url:'https://example.invalid/',pretendToBeVisual:true})
const w=dom.window
for(const name of ['window','document','navigator','CustomEvent','Event','HTMLElement']){
 Object.defineProperty(globalThis,name,{value:w[name],configurable:true})
}
globalThis.IS_REACT_ACT_ENVIRONMENT=true
w.HTMLDialogElement.prototype.showModal=function(){this.open=true}
w.HTMLDialogElement.prototype.close=function(){this.open=false}
const {createRoot}=await import('react-dom/client')
const {bindSession}=await import('../src/liveApi.js')
const {WorkspaceContext}=await import('../src/ui.jsx')
const {default:Directory}=await import('../src/DistributionCustomers.jsx')
const q=sel=>document.querySelector(sel)
const qa=sel=>[...document.querySelectorAll(sel)]
const button=text=>qa('button').find(b=>b.textContent.trim()===text)
const click=async node=>{
 const b=typeof node==='string'?button(node):node
 assert.ok(b&&!b.disabled,'button unavailable '+node+' '+document.body.textContent.slice(-180))
 await act(async()=>{b.click();await wait(10)})
}
const input=async(selector,value)=>{
 const el=q(selector)
 assert.ok(el,selector)
 await act(async()=>{
   Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el),'value').set.call(el,value)
   el.dispatchEvent(new Event('input',{bubbles:true}))
 })
}
const select=async(selector,value)=>{
 const el=q(selector)
 assert.ok(el,selector)
 await act(async()=>{el.value=value;el.dispatchEvent(new Event('change',{bubbles:true}));await wait(20)})
}
const price='input[inputmode=decimal]'
const pack='input[type=checkbox]'
const product={id:'p',name:'护手霜',sku:'AA',spec:'20g',unit:'件',barcode:'0123',trade_sku:'CP2',trade_spec:'20g×2',trade_unit:'组',min_cents:1230,max_cents:1230,lines:1,packaging_review:true,suggestions:[
 {agreement_id:null,source:'history',source_spec:'20g',lines:3,cents:1230},
 {agreement_id:2,source:'history',source_spec:'另一包装',lines:5,cents:1400}
]}
const sample={order_no:'JK01',web_order_no:'W-456',web_sub_order_no:'SUB-001',line_id:'L1',day:'2026-01-05',sku:'AA',qty:1,product:'p',unit_cents:1230,state:'未维护'}
const group={channel:'分销',account:'青禾',order_type:'现货',id:'g1',version:1,orders:1,lines:1,missing_count:1,linked:0,priced:0,consistent:0,conflicts:0,uncovered:1,exceptions:1,can_manage:true,start:'2026-01-05',end:'2026-01-05',agreements:[],products:[product,{...product,id:'x',name:'缺单位',issue:'单位待补'}],samples:[]}
group.candidate={client:'客户甲新',code:'C02'}
group.known_codes=['C02']
group.known_clients=['客户甲新']
const second={...group,id:'g2',expiring:true,can_manage:false,uncovered:0,order_type:'代发',agreements:[{client:'客户乙',entity:'乙公司',start:'2026-01-01',end:'2026-12-31',id:7,prices:[],can_revoke:false}]}
const large={...group,lines:100,id:'g3',account:'丙店',renewal:13,uncovered:13,exceptions:13,expired:true,agreements:[
 {...second.agreements[0],id:8,start:'2024-01-01',end:'2024-12-31'}
]}
const fixtures=[large,group,second]
const rows=[{...sample,alert:'退款线索',group:'g1',goods_name:product.name},...Array.from({length:13},(_,i)=>({...sample,day:'2026-01-06',order_no:'JKX'+i,group:'g3',state:'有效期外',line_id:'X'+i}))]

const requests=[],posts=[]
const reply=(result,status=200)=>new Response(JSON.stringify(result),{status,headers:{'Content-Type':'application/json'}})
let stale=false
globalThis.fetch=async(path,opts)=>{
 requests.push(path)
 if(opts.method==='POST'){
  assert.equal(path,'/api/local-distribution')
  assert.equal(opts.headers['X-CSRF-Token'],'test')
  const body=JSON.parse(opts.body)
  posts.push(body)
  assert.equal(body.group,group.id)
  assert.equal(body.version,group.version)
  if(stale)return reply({error:'数据已变化'},409)
  if(body.action==='preview'){
   const matching=body.prices.filter(p=>p.packaging_confirmed&&p.cents===sample.unit_cents).length
   return reply({linked:1,priced:body.prices.length,consistent:matching,conflicts:body.prices.length-matching})
  }
  group.version++
  group.agreements=group.agreements.filter(a=>a.id!==body.id)
  if(body.action!=='revoke')group.agreements.push({...body,id:group.version,actor:'本人',can_revoke:true})
  return reply({ok:true})
 }
 const params=new URL(path,'https://example.invalid').searchParams
 const id=params.get('group')
 const fixture=fixtures.find(g=>g.id===id)
 if(params.get('orders')==='1'){
  const page=Number(params.get('page')),size=Number(params.get('size')),state=params.get('state'),query=params.get('q')
  assert.equal(size,12)
  const found=rows.filter(r=>(!id||r.group===id)&&(!state||state==='异常'||state===r.state)&&query.split(/\s+/).every(x=>[r.order_no,r.web_order_no].join(' ').includes(x)))
   .map(r=>({...r,...Object.fromEntries(['account','channel','order_type'].map(k=>[k,fixtures.find(f=>f.id===r.group)[k]]))}))
  return reply({total:found.length,states:['未维护','有效期外'],samples:found.slice((page-1)*size,page*size),page,size,version:fixture?.version})
 }
 if(id)return reply(fixture)
 assert.equal(path,'/api/local-distribution')
 return reply({start:'2026-01-01',end:'2026-01-31',excluded:8,excluded_missing:6,groups:[large,group,second].map(g=>({...g,products:[],samples:[]}))})
}

bindSession('test')
const root=createRoot(q('main'))
const guard={current:null}
const renderAs=username=>root.render(h(WorkspaceContext.Provider,{value:{guard}},h(Directory,{session:{role:'sales',username}})))
try{
 await act(async()=>renderAs('sales-a'))
 assert.deepEqual(requests,['/api/local-distribution'])
 assert.match(q('.dc-index').textContent,/另有 8 行.*缺客户编号 6 行/)
 assert.equal(qa('.dc-shop').length,2)
 assert.match(q('.dc-shop').textContent,/青禾/)
 assert.ok(button('待续签 2')&&button('已过期 1')&&button('已维护 0'))
 await click('已过期 1')
 assert.equal(qa('.dc-shop').length,1)
 assert.match(q('.dc-shop').textContent,/丙店/)
 await click('清空筛选')
 await click('异常订单 · 15 行')
 assert.equal(qa('.dc-orders article').length,12)
 assert.match(q('.dc-orders article').textContent,/退款线索/)
 assert.match(q('.dc-orders article').textContent,/网店子订单号.*SUB-001.*明细 ID 尾号.*L1/)
 await click(q('.dc-orders nav button:last-child'))
 assert.equal(qa('.dc-orders article').length,2)
 assert.match(requests.at(-1),/page=2/)
 await click(q('.dc-orders nav:last-of-type button'))
 await select('.dc-orders select','未维护')
 assert.equal(qa('.dc-orders article').length,1)
 await click(q('.dc-orders article button'))
 assert.match(q('dialog').textContent,/已定位.*JK01/)
 assert.equal(q('dialog h2').textContent,'青禾')
 await click(q('dialog button[aria-label=关闭]'))
 await click('返回店铺档案')
 await click('异常订单 · 15 行')
 assert.equal(q('.dc-orders select').value,'未维护')
 await click('返回店铺档案')
 await input('.dc-find input','青禾')
 const wanted=requests.length
 await click(q('.dc-shop'))
 assert.ok(button('带入候选')&&!button('填入编号'))
 assert.match(q('.dc-original').textContent,/已有客户编号 C02.*已有归属 客户甲新/)
 assert.deepEqual(requests.slice(wanted),['/api/local-distribution?group=g1'])
 assert.equal(qa(price).length,1)
 assert.equal(q(price).value,'')
 assert.equal(qa(pack).length,1)
 assert.ok(q(pack).disabled&&!q(pack).checked)
 assert.match(q('dialog').textContent,/包装待复核/)
 await click('包装复核 0/1 组')
 assert.match(q('dialog').textContent,/每组核实一次/)
 assert.ok(!q(pack).checked)
 await click('全部商品')
 assert.match(q('dialog').textContent,/CP2/)
 await click('查看订单明细')
 await input('.dc-orders input','JK01 W-456')
 await act(async()=>{await wait(260)})
 assert.match(requests.at(-1),/group=g1&orders=1.*q=JK01\+W-456/)
 assert.equal(qa('.dc-orders article').length,1)
 await click('返回关系维护')
 await click('查看订单明细')
 assert.equal(q('.dc-orders input').value,'JK01 W-456')
 await click('返回关系维护')
 await input('[name=client]','客户甲')
 await click('同客户名称')
 await click('代发 · 1 行')
 await click('继续填写')
 assert.equal(q('[name=entity]').value,'客户甲')
 await input('[name=reference]','合同甲')
 await input('[name=start]','2026-01-01')
 await input('[name=end]','2026-02-01')
 await click('试算')
 assert.deepEqual(posts.map(x=>x.action),['preview'])
 assert.deepEqual(posts[0].prices,[])
 assert.equal(group.agreements.length,0)
 await input(price,'1.111')
 assert.ok(button('试算').disabled)
 assert.ok(!button('确认关联'))
 await input(price,'12.30')
 await click('试算')
 assert.deepEqual(posts.at(-1).prices,[{product:'p',cents:1230,packaging_confirmed:false}])
 await click(q(pack))
 assert.ok(!button('确认关联'))
 assert.ok(q(pack).checked)
 assert.ok(button('包装复核 1/1 组'))
 await input('[name=entity]','甲公司')
 assert.ok(button('试算').disabled)
 await click('保留原资料')
 assert.equal(q('[name=entity]').value,'客户甲')
 assert.equal(q(price).value,'12.30')
 assert.ok(q(pack).checked)
 await input('[name=client]','客户甲新')
 assert.ok(button('试算').disabled)
 assert.ok(!button('确认关联'))
 const unload=new w.Event('beforeunload',{cancelable:true})
 w.dispatchEvent(unload)
 assert.ok(unload.defaultPrevented)
 w.confirm=()=>false
 assert.equal(guard.current(),false)
 await click('切换并清空')
 for(const k of ['entity','code','reference','start','end'])assert.equal(q('[name='+k+']').value,'')
 assert.equal(q(price).value,'')
 assert.ok(!q(pack).checked)
 for(const v of ['C','C0','C01'])await input('[name=code]',v)
 assert.ok(!button('保留原资料'))
 await input('[name=entity]','甲公司')
 await input('[name=reference]','合同甲')
 await input('[name=start]','2026-01-01')
 await input('[name=end]','2026-02-01')
 assert.match(q('.dc-offer').textContent,/历史实售价/)
 await click('核实后填入')
 assert.equal(q(price).value,'12.30')
 assert.ok(!q(pack).checked)
 await click(q(pack))
 await click('带入候选')
 assert.ok(button('试算').disabled)
 await click('保留原资料')
 assert.equal(q('[name=code]').value,'C01')
 assert.ok(q(pack).checked)
 await input('[name=code]','C02')
 assert.ok(button('试算').disabled)
 await input('[name=code]','C01')
 assert.ok(q(pack).checked)
 await click('试算')
 assert.deepEqual(posts.at(-1).prices,[{product:'p',cents:1230,packaging_confirmed:true}])
 const suggestion={agreement_id:2,source:'agreement',source_product:'p',source_spec:'20g×2',lines:5,cents:1230}
 group.products.push({...product,id:'p2',trade_spec:'两瓶装',suggestions:[suggestion]},
  {...product,id:'p3',trade_spec:'20ml',measurement_warning:'原始计量单位有冲突',suggestions:[suggestion]},
  {...product,id:'p4',trade_spec:'30ml',unit_issue:true,suggestions:[suggestion]})
 await click('确认关联')
 assert.equal(posts.at(-1).action,'confirm')
 assert.equal(q('.dc-find input').value,'青禾')
 await click('快速续签')
 assert.match(q('.dc-form h3').textContent,/新增有效期/)
 for(const [k,v] of Object.entries({client:'客户甲新',code:'C01',entity:'甲公司',start:'2026-02-02'})){
   assert.equal(q('[name='+k+']').value,v)
   assert.ok(q('[name='+k+']').readOnly)
 }
 assert.equal(q('[name=reference]').value,'')
 assert.equal(q('[name=end]').value,'')
 assert.equal(q(price).value,'')
 assert.ok(!q(pack).checked&&!q('.dc-offer')&&!button('带入候选')&&!button('填入编号'))
 assert.ok(button('试算').disabled)
 await input('[name=end]','2026-04-30')
 assert.ok(button('试算').disabled)
 await input('[name=reference]','合同乙')
 await input('[name=end]','2100-01-01')
 assert.ok(button('试算').disabled)
 await input('[name=end]','2026-01-30')
 assert.ok(button('试算').disabled)
 await input('[name=end]','2026-04-30')
 await click('试算')
 assert.match(q('.dc-review').textContent,/全组所有有效期合计/)
 assert.deepEqual(posts.at(-1).prices,[])
 assert.equal(posts.at(-1).id,undefined)
 await click('返回记录')
 await click('放弃修改')
 await click('新增有效期')
 await input('[name=start]','2026-02-01')
 await input('[name=end]','2026-02-28')
 assert.ok(button('试算').disabled)
 await click('返回记录')
 await click('继续填写')
 assert.equal(q('[name=start]').value,'2026-02-01')
 await click('返回记录')
 await click('放弃修改')
 await click('修改关系与价格')
 await click('填入编号')
 assert.ok(button('试算').disabled)
 await click('保留原资料')
 assert.equal(q('[name=code]').value,'C01')
 assert.match(q('dialog').textContent,/同协议其他规格/)
 assert.match(q('dialog').textContent,/原始计量单位有冲突/)
 assert.match(q('dialog').textContent,/商品与平台计量单位不一致/)
 assert.equal(qa('.dc-offer').length,2)
 await input('[name=reference]','合同变更')
 assert.equal(qa('.dc-offer').length,0)
 await input('[name=reference]','合同甲')
 await input(price,'17.00')
 assert.doesNotMatch(q('dialog').textContent,/同协议其他规格/)
 await click('返回记录')
 await click('继续填写')
 assert.equal(q(price).value,'17.00')
 await click('返回记录')
 await click('放弃修改')
 await click('修改关系与价格')
 assert.equal(q(price).value,'12.30')
 assert.ok(q(pack).checked)
 await input('[name=client]','乙客户')
 await click('保留原资料')
 assert.equal(q('[name=code]').value,'C01')
 await input('[name=entity]','其他主体')
 await click('切换并清空')
 assert.equal(q(price).value,'')
 assert.equal(q('[name=reference]').value,'')
 assert.ok(!q(pack).checked)
 await input('[name=entity]','甲公司')
 await input('[name=reference]','合同甲')
 await input('[name=start]','2026-01-01')
 await input('[name=end]','2026-02-01')
 await input(price,'12.30')
 await click(q(pack))
 await input(price,'')
 assert.ok(!q(pack).checked&&q(pack).disabled)
 await input(price,'15')
 await click('试算')
 assert.equal(posts.at(-1).id,2)
 await click('确认修改')
 assert.equal(posts.at(-1).action,'amend')
 assert.equal(group.agreements[0].prices[0].cents,1500)
 assert.equal(group.agreements[0].prices[0].packaging_confirmed,false)
 await click('代发 · 1 行')
 assert.ok(!button('修改关系与价格')&&!button('撤销关系')&&!button('新增有效期')&&!button('快速续签')&&!button('填入编号'))
 assert.match(q('dialog').textContent,/主管统一维护/)
 assert.doesNotMatch(q('dialog').textContent,/依据|确认人/)
 await click('现货 · 1 行')
 await click('撤销关系')
 assert.ok(button('确认撤销').disabled)
 await input('.dc-form input','客户更换')
 stale=true
 await click('确认撤销')
 assert.match(q('dialog [role=alert]').textContent,/数据已变化/)
 assert.ok(!button('确认撤销'))
 stale=false
 await click('重新加载')
 await click('放弃修改')
 await click('撤销关系')
 await input('.dc-form input','客户更换')
 await click('确认撤销')
 assert.equal(posts.at(-1).reason,'客户更换')
 assert.equal(posts.at(-1).id,3)
 assert.equal(group.agreements.length,0)
 assert.equal(q('[name=client]').value,'')
 await click('代发 · 1 行')
 group.today='2028-03-05'
 group.candidate=null
 group.known_codes=['C01','C02']
 const prior={id:11,can_revoke:true,client:'客户丙',entity:'丙公司',code:'C01',start:'2027-01-01',end:'2028-02-28',prices:[],reference:'丙1'}
 const next={...prior,id:12,client:'客户丁',start:'2028-04-01',end:'2099-12-31'}
 group.agreements=[next,prior]
 await click('现货 · 1 行')
 await click('快速续签')
 assert.equal(q('[name=start]').value,'2028-02-29')
 assert.equal(q('[name=end]').max,'2028-03-31')
 await input('[name=end]','2028-04-01')
 await input('[name=reference]','丙2')
 assert.ok(button('试算').disabled)
 await input('[name=end]','2028-03-31')
 await click('试算')
 await click('确认续签')
 assert.equal(posts.at(-1).action,'confirm')
 assert.equal(posts.at(-1).id,undefined)
 assert.equal(group.agreements.length,3)
 assert.deepEqual(group.agreements.slice(0,2),[next,prior])
 assert.equal(group.agreements.at(-1).reference,'丙2')
 assert.ok(!button('快速续签'))
 await click('新增有效期')
 assert.ok(!button('填入编号')&&!button('带入候选'))
 assert.equal(q('[name=code]').value,'')
 await act(async()=>renderAs('sales-b'))
 assert.equal(q('dialog'),null)
 assert.equal(guard.current,null)
 assert.equal(q('.dc-find input').value,'')
 group.agreements=[]
 group.prefill={client:'原单企业',code:'',entity:'',lines:1,coded:0}
 const jump=initialShop=>root.render(h(WorkspaceContext.Provider,{value:{guard}},
  h(Directory,{session:{role:'sales',username:'sales-b'},initialShop})))
 await act(async()=>{jump(group.id);await wait(10)})
 assert.equal(q('[name=client]').value,'原单企业')
 assert.equal(q('[name=entity]').value,'')
 assert.ok(!dom.window.location.href.includes(group.id))
 await act(async()=>{jump('not-authorized');await wait(10)})
 assert.ok(!requests.some(url=>url.includes('not-authorized')))
 console.log('PASS distribution customers · lazy orders, expiry filters, exception lookup, restricted sales, change guards, suggestion safety, preview, amend, stale, revoke, session reset')
}finally{
 await act(async()=>root.unmount())
 dom.window.close()
}
