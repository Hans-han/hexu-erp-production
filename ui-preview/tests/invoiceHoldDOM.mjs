// Exercise the actual finance panel without submitting invoices or connecting to a service.
import assert from 'node:assert/strict'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {fileURLToPath} from 'node:url'
import {createServer} from 'vite'
import {JSDOM} from 'jsdom'

const server=await createServer({root:fileURLToPath(new URL('..',import.meta.url)),optimizeDeps:{noDiscovery:true,include:[]},server:{middlewareMode:true,ws:false,hmr:false},appType:'custom'})
try{
 const {default:InvoiceCheck}=await server.ssrLoadModule('/src/InvoiceCheck.jsx')
 const hold='平台售后未同步，不能用未确认的净额申请或交接开票'
 const row={order_no:'TEST',goods_name:'模拟商品',status:'9090',qty:1}
 const title={id:1,title:'模拟购方',tax:'SIM0001'}
 const invoice={title,kind:'专票',name:row.goods_name,amount:7800,out_qty:1,in_no:'SIM-IN',in_amount:4800,in_qty:1}
 function panel(line,issue=hold){
  const data={line:{invoice_qty:1,invoice_kind:'专票',client:title.title,...line},
   rights:{finance:true},titles:[title],totals:{net:7800,supply_total:4800},
   live:{row:{...row,platform_invoice_hold:issue}}}
  const html=renderToStaticMarkup(React.createElement(InvoiceCheck,{data,row,save:()=>{},value:Number}))
  return JSDOM.fragment(html).textContent
 }
 const pending=panel({invoice_request:{kind:'专票',status:'pending',title_id:1,title:title.title}})
 assert.ok(pending.includes(hold))
 assert.doesNotMatch(pending,/通过审核|待财务审核/)
 const blocked=panel({platform_invoice_hold:hold,invoice:{...invoice,flags:[hold],review:true}},'')
 assert.equal(blocked.split(hold).length,2)
 assert.doesNotMatch(blocked,/登记财务交接|复核原票/)
 assert.match(blocked,/撤回未开申请/)
 assert.match(panel({invoice},''),/登记财务交接/)
 const recording=panel({invoice:{...invoice,handoff:{reference:'SIM-HANDOFF'}}})
 assert.match(recording,/收到下游实票后/)
 assert.ok(!recording.includes(hold))
 assert.match(panel({invoice_need:'none'}),/无需开票/)
 console.log('PASS 售后未核实、恢复交接、实票回录和免票的按钮与提示')
}finally{await server.close()}
