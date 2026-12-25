import test from 'node:test'
import assert from 'node:assert/strict'
import {applyPatch,blankPatch,incomplete} from '../src/taxFill.js'

test('50 款共用一组税率和单位，100 个空格可同时补齐，也可撤销',()=>{
 const groups=Array.from({length:50},(_,i)=>({key:'sku-'+i}))
 const base=Object.freeze({})
 const patch=blankPatch(groups,base,{rate:'13',unit:' 件 '})
 assert.equal(patch.length,50)
 const applied=applyPatch(base,patch)
 assert.equal(Object.values(applied).length,50)
 for(const {key} of groups){
   assert.deepEqual(applied[key],{rate:'13',unit:'件'})
   assert.equal(incomplete(applied[key]),false)
 }
 const undone=applyPatch(applied,patch,true)
 assert.deepEqual(undone,base)
 for(const {key} of groups){
   assert.equal(incomplete(undone[key]),true)
   assert.equal(applied[key].unit,'件')
 }
})

test('只填选定字段，保留不同的税率、单位、规格、编码和后续修改',()=>{
 const groups=[{key:'a'},{key:'b'},{key:'c'}]
 const before={a:{rate:'9',unit:'  ',spec:'30ml'},b:{unit:'支',code:'1000000000000000001'},c:{rate:'6',unit:'盒'}}
 const rateOnly=blankPatch(groups,before,{rate:'13'})
 assert.deepEqual(rateOnly.map(p=>p.key),['b'])
 const rates=applyPatch(before,rateOnly)
 const units=blankPatch(groups,rates,{unit:'件'})
 assert.deepEqual(units.map(p=>p.key),['a'])
 const filled=applyPatch(rates,units)
 assert.deepEqual(filled,{a:{...before.a,unit:'件'},b:{...before.b,rate:'13'},c:before.c})
 assert.deepEqual(applyPatch(applyPatch(filled,units,true),rateOnly,true),before)
 const edited={...filled,b:{...filled.b,rate:'6'}}
 assert.deepEqual(applyPatch(edited,rateOnly,true),edited)
})

test('不应用未选择的值、无效税率及格式错误的批量单位',()=>{
 for(const choice of [{},{unit:'  '},{rate:'0'},{unit:'=1+1'},{unit:'多'.repeat(21)}]){
   assert.deepEqual(blankPatch([{key:'a'}],{},choice),[])
 }
})
