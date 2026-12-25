import test from 'node:test'
import assert from 'node:assert/strict'
import {taxSelection,taxEntries,templateIssue,encodeTemplate,checkTaxFile} from '../src/taxExportModel.js'

const row=(id='line-a',sku='010',name='商品甲')=>({
 source:{line_id:id,order_no:'SIM-A'},sku,tax_verified:true,status:'ready',net:101,
 invoice:{title:{title:'模拟企业',tax:'A'.repeat(18)},kind:'普票',amount:101,out_qty:3,name,
  incoming:'供方缩写',in_no:'SUP-001'},supply_total:7
})
const settings={code:'0012345678901234567',rate:'13',unit:'件',spec:'20 ml'}
test('只合并同一 SKU 和开票品名的输入，保持申请顺序且每行独立，不传上游或客户数据',()=>{
 const rows=[row(),row('line-b','011'),row('line-c'),row('line-d','010','商品乙')]
 const {groups,total,issues}=taxSelection(rows)
 assert.deepEqual(issues,[])
 assert.equal(total,404)
 assert.deepEqual(groups.map(g=>g.count),[2,1,1])
 const entries=taxEntries(rows,Object.fromEntries(groups.map(g=>[g.key,settings])))
 assert.deepEqual(entries,rows.map(r=>({line_id:r.source.line_id,...settings})))
})
test('未核对、非待开、状态变更、税号缺失和金额异常时禁止导出',()=>{
 const r=row()
 for(const changed of [
  {tax_verified:false},{status:'handoff'},{closed:true},{pending:1},{net:99},
  {invoice:{...r.invoice,title:{title:'个人',tax:''}}},
  {invoice:{...r.invoice,issued:{out_no:'x'}}},
  {invoice:{...r.invoice,kind:'红票'}},
  {invoice:{...r.invoice,amount:1.5},net:1.5},
  {invoice:{...r.invoice,out_qty:0}}
 ])assert.ok(taxSelection([{...r,...changed}]).issues.length)
 for(const rows of [[],[r,r],Array.from({length:51},(_,i)=>row('line-'+i))])
   assert.ok(taxSelection(rows).issues.length)
})
test('编码保留前导零，不推断税率和单位',()=>{
 const rows=[row()],key=taxSelection(rows).groups[0].key
 for(const code of ['',undefined,'  '])assert.equal(taxEntries(rows,{[key]:{...settings,code}})[0].code,'')
 for(const patch of [{code:'9'.repeat(19)},{rate:''},{rate:'0'},{rate:'1'},{rate:'3'},{rate:'0.13'},{rate:13},{code:'1234567'},{code:'0'.repeat(19)},{code:'1'.repeat(20)},{unit:' '},{spec:'s'.repeat(41)}])
  assert.throws(()=>taxEntries(rows,{[key]:{...settings,...patch}}))
 const inexact={...settings,unit:' 件 ',code:' '+settings.code+' '}
 assert.deepEqual(taxEntries(rows,{[key]:inexact}),[{...settings,line_id:'line-a'}])
})
test('阻止内部交接表、回录表、非工作簿和超大文件进入模板解析',async()=>{
 const bytes=[80,75,3,4,1,2,3,4]
 const good={name:'模板.xlsx',size:bytes.length,arrayBuffer:async()=>new Uint8Array(bytes).buffer}
 assert.equal(await encodeTemplate(good),Buffer.from(bytes).toString('base64'))
 for(const patch of [{size:0},{size:3145729},{name:'模板.xlsm'},{name:'财务待开票明细_2026.xlsx'},{name:'实票批量回录模板.xlsx'}])
  assert.ok(templateIssue({...good,...patch}))
 await assert.rejects(encodeTemplate({...good,arrayBuffer:async()=>new Uint8Array([80,75,0,0]).buffer}))
})
test('核对版本、文件用途、金额和行数，20 位流水号保持文本且唯一',()=>{
 const receipt={ok:true,draft:false,missing_codes:0,mode:'reference',serials:['0'.repeat(20),'1'.repeat(20)],filename:'参考.xlsx',content:'UEsDBA==',count:2,total_cents:102,version:17}
 const expected={mode:'reference',count:2,total:102,version:17,missingCodes:0}
 assert.equal(checkTaxFile(receipt,expected).size,4)
 const draft={...receipt,draft:true,missing_codes:1}
 assert.equal(checkTaxFile(draft,{...expected,missingCodes:1}).size,4)
 for(const extra of [{draft:true},{draft:undefined},{missing_codes:1},{missing_codes:undefined},{ok:false},{mode:'template'},{filename:'..//test.xlsx'},{filename:'test.xlsm'},{content:'YWJj'},{count:1},{total_cents:103},{version:18},
    {serials:['1'.repeat(20),'1'.repeat(20)]},{serials:[1,2]},{serials:['3'.repeat(20)]}])
  assert.throws(()=>checkTaxFile({...receipt,...extra},expected))
})
