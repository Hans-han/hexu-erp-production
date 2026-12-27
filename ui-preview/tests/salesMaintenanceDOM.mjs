// Isolated local maintenance UI; no external services or data writes.
import assert from 'node:assert/strict'
import {setTimeout as wait} from 'node:timers/promises'
import React,{act} from 'react'
import {JSDOM} from 'jsdom'
import {createServer} from 'vite'

const sim=new JSDOM('<main></main>',{url:'http://localhost/',pretendToBeVisual:true})
for(const key of ['window','document','navigator','CustomEvent','Event','HTMLElement'])
 Object.defineProperty(globalThis,key,{value:sim.window[key],configurable:true})
globalThis.IS_REACT_ACT_ENVIRONMENT=true
const {createRoot}=await import('react-dom/client')
const vite=await createServer({server:{middlewareMode:true,ws:false,hmr:false},appType:'custom'})
const el=document.querySelector('main')
const root=createRoot(el)
const row={
 line_id:'test-row',order_no:'J0001',goods_name:'模拟商品',sku:'SKU11',display:{name:'模拟商品',spec:'100ml',barcode:'1234'},
 maintenance_source:{client:'测试下游公司',client_source:'jackyun',brand:'真实测试牌',brand_source:'吉客云货品档案',platform:'测试平台'}
}
let admin=false, lastProfile=null, jump=null
try{
 const {bindSession}=await vite.ssrLoadModule('/src/liveApi.js')
 const {default:SalesMaintenance}=await vite.ssrLoadModule('/src/SalesMaintenance.jsx')
 bindSession('offline')
 globalThis.fetch=async(path,opts)=>{
   assert.equal(opts.method,'GET')
   const url=new URL(path,'http://localhost')
   assert.equal(url.pathname,'/api/sales-desk')
   assert.equal(url.searchParams.get('view'),'maintenance')
   lastProfile=url.searchParams.get('profile')
   const rows=admin?[{...row,maintenance_source:{...row.maintenance_source,
     cost:{cost_cents:4321,cost_source:'管理员本地补录',cost_state:'manual',can_override:true}}}]:[row]
   return Response.json({can_view_cost:admin,filenames:{},defaults:{},recent:[],
     snapshot:{state:'ready',total:1,rows,clients:['测试下游公司'],limit:50}})
 }
 const props={openDesk:(...args)=>{jump=args}}
 await act(async()=>root.render(React.createElement(SalesMaintenance,props)))
 await act(async()=>wait(50))
 assert.equal(lastProfile,'')
 for(const word of ['测试下游公司','真实测试牌','测试平台','吉客云货品档案'])
  assert.match(el.textContent,new RegExp(word))
 assert.doesNotMatch(el.textContent,/出库成本单价|复核成本|去原单补录成本|43\.21/)
 await act(async()=>el.querySelector('button[aria-pressed="false"]').click())
 await act(async()=>wait(50))
 assert.equal(lastProfile,'known')
 admin=true
 await act(async()=>root.render(React.createElement(SalesMaintenance,{...props,key:'admin'})))
 await act(async()=>wait(50))
 assert.match(el.textContent,/出库成本单价/)
 assert.match(el.textContent,/43\.21/)
 const review=[...el.querySelectorAll('table[aria-label="商品资料维护"] tbody button')].find(b=>b.textContent==='复核成本')
 assert.ok(review,'已补录成本的商品应提供原单复核入口')
 assert.match(review.closest('td').textContent,/43\.21.*管理员本地补录/)
 await act(async()=>review.click())
 assert.equal(jump[0],'sales-desk')
 assert.equal(jump[1].order.line_id,row.line_id)
 assert.equal(jump[1].initial,'sale')
 console.log('资料维护入口：来源、筛选、成本隔离、原单跳转通过。')
}finally{
 await act(()=>root.unmount())
 await vite.close()
 sim.window.close()
}
