import test from 'node:test'
import assert from 'node:assert/strict'
import {compare,differences} from '../src/nameReview.js'
const product={name:'乳液',sku:'JKY:2:3',owner:'工厂',code:'001',spec:'30ml'}
const row={name:'乳液',sku:'001',owner:'工厂',spec:'30ml',row:3,options:[]}
test('review flags missing, stale, spec and identity differences',()=>{
 assert.equal(compare(row,product),'')
 assert.match(compare(row,null),/无候选/)
 for(const [change,label] of [[{spec:'90ml'},'规格'],[{owner:'乙'},'货主'],[{sku:'009'},'SKU'],[{name:'亮白乳液'},'品名'],[{stale:true},'历史']])
   assert.ok(compare({...row,...change},product).includes(label))
})
test('all differences include unmapped and reviewed items, exact matches omitted',()=>{
 const csv=differences([{row,product,issue:''},{row,issue:'无候选'},{row:{...row,row:29},product,issue:'规格差异',saved:true}],'工厂')
 assert.equal(csv.split('\r\n').length,3)
 assert.match(csv,/待审核/)
 assert.match(csv,/已保存/)
 assert.match(csv,/29/)
})

import {changeSelection} from '../src/nameReview.js'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {fileURLToPath} from 'node:url'

test('review selection never transfers to a replacement product',()=>{
 const checked=changeSelection({sku:'a'},{checked:true})
 assert.equal(checked.checked,true)
 assert.deepEqual(changeSelection(checked,{sku:'b'}),{sku:'b',checked:false,saved:false})
})
test('offline React markup shows upload template, warnings and explicit review',async()=>{
 const result=await build({entryPoints:[fileURLToPath(new URL('../src/NameReview.jsx',import.meta.url))],
    platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'}})
 const mod={exports:{}}
 new Function('module','exports','require',result.outputFiles[0].text)(mod,mod.exports,createRequire(import.meta.url))
 const html=renderToStaticMarkup(React.createElement(mod.exports.default))
 assert.match(html,/选择表格/)
 assert.match(html,/维护映射/)
 const line=renderToStaticMarkup(React.createElement(mod.exports.ReviewRow,
   {item:{row,product,issue:'规格冲突',checked:false,saved:false},products:[product],change:()=>{}}))
 assert.match(line,/nr-diff/)
 assert.match(line,/规格冲突/)
 assert.match(line,/已核对品名/)
 assert.doesNotMatch(line,/checked=""/)
})

import {reviewItem,mappingSuggestions} from '../src/nameReview.js'
test('双列只对可唯一确认的行开放批量选择，表内简称可与目标不同',()=>{
 const paired={...row,name:'产品1',stock_name:'乳液30ml',bulk_ok:true,exact_sku:product.sku,issue:''}
 const stock=new Map([[product.sku,product]])
 const item=reviewItem(paired,stock)
 assert.equal(item.bulk,true)
 assert.equal(item.issue,'')
 assert.equal(item.checked,false)
 assert.equal(reviewItem(paired,stock,{sku:product.sku}).bulk,false)
 assert.equal(reviewItem({...paired,unchanged:true},stock).saved,true)
 assert.equal(reviewItem({...paired,issue:'历史商品已变化'},stock).bulk,false)
 const same=reviewItem({...paired,exact_sku:undefined,bulk_ok:false,options:[{sku:product.sku}],issue:'同名'},stock)
 assert.equal(same.product,undefined)
 assert.equal(same.bulk,false)
 assert.match(differences([same],'甲'),/乳液30ml/)
})
test('停用和历史预选要重新核对，另找商品也不能绕过规格冲突',()=>{
 const stock=new Map([[product.sku,product]])
 const paired={...row,stock_name:'乳液',history_sku:product.sku,issue:'请复核'}
 const prev=reviewItem(paired,stock)
 assert.equal(prev.product,product)
 assert.ok(!prev.checked&&!prev.bulk&&!prev.saved)
 const inactive=reviewItem({...paired,inactive:true,bulk_ok:true,issue:'',exact_sku:product.sku},stock)
 assert.match(inactive.issue,/已停用/)
 assert.ok(!inactive.checked&&!inactive.bulk)
 const selection={sku:product.sku,checked:true}
 const measures={[product.sku]:['30ml']}
 const invalid=reviewItem({...row,measures:['90ml']},stock,selection,measures)
 assert.ok(invalid.blocked&&!invalid.checked)
 assert.ok(reviewItem({...row,measures:['30ml']},stock,selection,measures).checked)
})
test('已审建议按库存 SKU 限定，多供应商保留选择，同供方同品名去重',()=>{
 const a={sku:product.sku,incoming:'甲原名',supplier:'甲'}
 const b={...a,supplier:'乙'}
 const c={...a,sku:'JKY:7:8'}
 const options={imports:[a,{...a},b,c]}
 assert.deepEqual(mappingSuggestions(options,product.sku),[a,b])
 assert.deepEqual(mappingSuggestions(options,''),[])
})
