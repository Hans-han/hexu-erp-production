/* Synthetic JSDOM only. Run with node ui-preview/tests/localOperationsDOM.cjs. */
process.chdir(require('node:path').resolve(__dirname,'..'))
const assert=require('node:assert/strict'),esbuild=require('esbuild'),fs=require('fs'),Module=require('module')
const {JSDOM}=require('jsdom')
const {window}=new JSDOM('<html><body><div id="root"></div></body></html>',{url:'http://127.0.0.1:1234/'})
for(const k of ['document','window','navigator','HTMLElement','CustomEvent'])Object.defineProperty(global,k,{value:window[k],configurable:true})
const {document}=window
window.HTMLDialogElement.prototype.showModal=function(){this.open=true}
window.HTMLDialogElement.prototype.close=function(){this.open=false}
window.HTMLElement.prototype.scrollIntoView=()=>{}
global.IS_REACT_ACT_ENVIRONMENT=true
const react=require("react"),{createElement:h,act}=react,{createRoot}=require("react-dom/client")
const loader=Module._extensions['.js']
Module._extensions['.css']=()=>{}
Module._extensions['.jsx']=Module._extensions['.js']=(m,p)=>{
 if(!p.startsWith(process.cwd()+'/src/')&&!p.endsWith('static/order-reader.js'))return loader(m,p)
 m._compile(esbuild.transformSync(fs.readFileSync(p,'utf8'),{loader:'jsx',format:'cjs'}).code,p)
}

let account='abc',mode='',writes=0,release=null
const books=new Map()
function useLocalBook(key){
 assert.equal(key,'operations')
 const scope=account
 const [rows,setRows]=react.useState(()=>books.get(scope)||[])
 const [saving,setSaving]=react.useState(false)
 async function save(next){
   writes++
   setSaving(true)
   try{
     await Promise.resolve()
     if(mode==='save-fail')throw Error('本机账套版本冲突')
     if(mode==='pending')await new Promise(ok=>{release=ok})
     books.set(scope,structuredClone(next))
     setRows(next)
   }finally{setSaving(false)}
 }
 return {rows,save,saving,error:mode==='load-fail'?'账本不可用':'',loading:mode==='loading'}
}
const originalRequire=Module.prototype.require
Module.prototype.require=function(name){
 if(name==='./localBook.js')return {useLocalBook}
 return originalRequire.apply(this,arguments)
}
const Ops=require('../src/LocalOperations.jsx').default
const Review=require('../src/ReceiptReview.jsx').default
const quotePeriod={start:'2026-11-26',end:'2026-12-25',coverage_end:'2026-12-25 23:59:59',differences:1,conflicts:1}
Module.prototype.require=originalRequire
const root=createRoot(document.querySelector('#root'))
const $=s=>document.querySelector(s)
const button=text=>[...document.querySelectorAll('button')].find(el=>el.textContent.startsWith(text))
const click=async b=>{assert.ok(b);await act(async()=>b.click())}
const features=['平台订单','订单管理','自发货管理','订单规则','订单标发','运营计划','运营待办','售后订单','产品管理','绑定产品辅料管理','补货建议','全平台补货建议']
global.FormData=window.FormData
const navigations=[]
const render=async feature=>act(async()=>root.render(h(Ops,{feature,data:{preferenceScope:account},go:n=>navigations.push(n),openFeature:()=>{}})))
const calls=[]
global.fetch=async(path,options)=>{
 assert(options.method==='GET'&&options.credentials==='same-origin')
 const u=new URL(path,window.location.origin)
 if(u.pathname==='/api/local-transit-exceptions'){
   assert.equal(u.search,'?offset=0')
   calls.push('在途差异')
   const base={key:'key',source_ref:'a'.repeat(64),goods_name:'样品',sku:'A',qty:3,order_no:'ORD',web_order_no:'WEB',spec:'盒'}
   return {ok:true,status:200,json:async()=>({...quotePeriod,state:'ready',offset:0,total:2,rows:[
      {...base,line_id:'a',kind:'difference',sale:2100,offer:1700,reason:'成交单价不同'},
      {...base,line_id:'b',kind:'conflict',reason:'规格不同'}]})}
 }
 assert.equal(u.pathname,'/api/local-operations')
 const feature=u.searchParams.get('feature')
 assert(features.includes(feature))
 calls.push(feature)
 if(u.searchParams.get('material_refs'))return {ok:true,status:200,json:async()=>({refs:{'JKY-sample':'a'.repeat(64),'JKY-abc':(mode==='unit-change'?'c':'b').repeat(64)}})}
 const row={key:'JKY-sample',binding_ref:'a'.repeat(64),unit:'件',goods_name:'测试商品',sku:'S1',order_no:'TEST-JKY-ORDER',web_order_no:'PRIVATE-WEB',tracking_no:'PRIVATE-EXPRESS',recipient:'PRIVATE-RECIPIENT',qty:2,items:[{line_id:'abc',goods_name:'测试商品',qty:2,sku:'S1',sale_cents:200}],kind:feature==='售后订单'?'退款':'',warehouses:['一仓'],parts:[{warehouse:'一仓',available:2}],available:2,status:'待审核',suggested:5,created_at:'2020-10-01 00:00:00'}
 return {ok:true,status:200,json:async()=>({state:'ready',observed_at:'2026-12-24 12:00:00',rows:[row,{...row,key:'JKY-abc',sku:'S2',unit:'袋',binding_ref:'b'.repeat(64)}],total:2,summary:{},statuses:{'待审核':2},warehouses:['一仓']})}
}
;(async()=>{
 for(const feature of features){
   await render(feature)
   assert.ok($('table'),feature)
   assert.equal($('h2').textContent,feature)
   await click($('tbody td:last-child button'))
   assert.ok($('dialog'),feature)
   if(feature==='绑定产品辅料管理')await act(async()=>{
     const n=$('select[name="material"]')
     n.value="JKY-abc"
     n.dispatchEvent(new window.Event('change',{bubbles:true}))
   })
   if(feature==='订单标发')await click($('input[type=checkbox]'))
   if(feature.startsWith('运营'))await act(async()=>{
      $('input[name="day"]').value='2026-12-25'
      $('input[name="title"]').value=feature+'核对活动商品'
   })
   if(feature==='订单规则'){
     await click(button('返回列表'))
     await act(async()=>{
       const n=$('[aria-label="筛选状态"]')
       n.value='待审核';n.dispatchEvent(new window.Event('change',{bubbles:true}))
     })
     await click(button('保存筛选为规则'))
   }else await click($('dialog button[type="submit"]'))
   assert.equal($('dialog'),null,feature)
   const records=books.get('abc')
   const item=records?.find(it=>it.feature===feature)
   assert.ok(item,feature)
   if(item.qty!=null)assert.ok(typeof item.qty==='number'&&item.qty>0)
   assert.doesNotMatch(JSON.stringify(records),/PRIVATE/)
   if(feature==='订单标发')assert.equal(item.action,'标发待复核')
   if(feature==='绑定产品辅料管理'){
      assert.equal(item.sku,'S1')
      assert.match(item.material_name,/S2/)
      assert.equal(item.unit,'件')
      assert.equal(item.material_unit,'袋')
      assert.equal(item.source_ref,'a'.repeat(64))
      assert.equal(item.material_ref,'b'.repeat(64))
   }
   if(feature.startsWith('运营')){
      assert.equal(item.title,feature+'核对活动商品')
      assert.equal(item.goods_name,'测试商品')
      assert.equal(item.order_no,'TEST-JKY-ORDER')
   }
 }
 for(const checkMode of ['','unit-change']){
   mode=checkMode
   await render('补货建议')
   await click($('tbody td:last-child button'))
   if(mode){
     assert.match($('dialog').textContent,/商品或单位待复核/)
     assert.doesNotMatch($('dialog').textContent,/合计 5 袋/)
   }else assert.match($('dialog').textContent,/合计 5 袋/)
   await click(button('返回列表'))
 }
 mode=''
 assert.equal(window.sessionStorage.length,0)
 assert.equal(writes,12)
 account='xyz'
 await render('运营计划')
 assert.match($('.lop-drafts').textContent,/暂无本地记录/)
 account='abc'
 await render('运营计划')
 assert.match($('.lop-drafts').textContent,/运营计划核对活动商品/)
 assert.match($('.lop-drafts').textContent,/销售单 TEST-JKY-ORDER/)
 await click(button('查看销售单'))
 assert.deepEqual(navigations[0],{page:'trade',view:'orders',q:'TEST-JKY-ORDER'})
 await click(button('完成'))
 assert.ok(books.get(account).find(it=>it.feature==='运营待办').done)
 await click(button('恢复'))
 assert.equal(books.get(account).find(it=>it.feature==='运营待办').done,false)
 mode='loading'
 await render('运营计划')
 assert.ok(button('新增计划').disabled)
 mode='load-fail'
 await render('运营计划')
 assert.ok(button('新增计划').disabled)
 assert.match($('[role=alert]').textContent,/账本不可用/)
 await click($('tbody td:last-child button'))
 await click($('dialog button[type="submit"]'))
 assert.ok($('dialog'))
 assert.ok($('dialog fieldset').disabled)
 assert.equal(writes,14)
 await click(button('返回列表'))
 mode='save-fail'
 await render('运营计划')
 await click(button('新增计划'))
 $('input[name="day"]').value='2026-12-26'
 $('input[name="title"]').value='独立跟进'
 await click($('dialog button[type="submit"]'))
 assert.match($('dialog [role=alert]').textContent,/版本冲突/)
 assert.equal($('input[name="title"]').value,'独立跟进')
 assert.equal(books.get(account).length,12)
 mode='pending'
 await click($('dialog button[type="submit"]'))
 assert.ok($('dialog fieldset').disabled)
 await click($('dialog button[type="submit"]'))
 assert.equal(writes,16)
 await act(async()=>release())
 assert.equal($('dialog'),null)
 assert.equal(books.get(account).length,13)
 assert.equal(books.get(account)[0].title,'独立跟进')
 assert.equal(books.get(account)[0].order_no,undefined)
 mode=''
 await click(button('移除'))
 assert.equal(books.get(account).length,12)
 const renderReview=(extra={})=>act(async()=>root.render(h(Review,{period:quotePeriod,memory:{},transit:true,
  go:n=>navigations.push(n),tasks:true,stale:false,...extra})))
 await renderReview()
 assert.equal(document.querySelectorAll('article').length,2)
 assert.match($('article').textContent,/每件差额.*4[.]00/)
 assert.doesNotMatch($('article+article').textContent,/每件差额|¥/)
 await click(button('核价详情'))
 assert.deepEqual(navigations.at(-1).work.order.receiptReview.price,{sale:2100,offer:1700})
 await click($('article+article button'))
 assert.equal(navigations.at(-1).work.order.receiptReview.price,null)
 await renderReview({stale:true})
 assert.ok(button('加入核对待办').disabled)
 await renderReview()
 await click(button('加入核对待办'))
 assert.ok(button('已建待办').disabled)
 const task=books.get(account)[0]
 assert.equal(task.title,'核对在途报价 · 有价差')
 assert.equal(task.id,'quote-review-a')
 assert.ok(!JSON.stringify(task).includes('WEB'))
 await renderReview({period:{...quotePeriod,differences:2}})
 assert.equal($('article'),null)
 assert.ok($('[role=alert]'))
 await act(async()=>root.unmount())
 window.close()
 console.log('12 个功能页、账号隔离、异步写入、错误保护和草稿恢复验证通过，共 '+calls.length+' 次模拟 GET')
})().catch(e=>{console.error(e);process.exit(1)})
