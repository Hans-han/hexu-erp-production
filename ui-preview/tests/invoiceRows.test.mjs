import test from 'node:test'
import assert from 'node:assert/strict'
import {statementRows,csvCell} from '../src/invoiceRows.js'

const line={source:{qty:4,order_no:'0112',line_id:'01',goods_name:'样品',ordered_at:'2026-12-01'},sku:'ABC',tickets:[],
 invoice_kind:'专票',invoice_qty:3,net:5100,supply_total:4000,invoice_status:'待申请'}
const request={title:{title:'甲',tax:'T12345678'},kind:'专票',name:'样品',amount:5100,out_qty:3,
 in_no:'0876',incoming:'样品',in_qty:5,in_amount:4000,in_diff_confirmed:true,in_diff_reason:'包装差',flags:[]}
function row(records){
 assert.equal(records.length,2)
 const [header,values]=records
 assert.equal(values.length,header.length)
 return Object.fromEntries(header.map((key,i)=>[key,values[i]]))
}
test('销售对账导出保留逐行票种，不泄露税号，排除暂停行',()=>{
 const rows=[{...line,hold:'已取消'},line]
 const r=row(statementRows(rows,false,()=> '已完成'))
 assert.equal(r.票种,'专票')
 assert.equal(r.三方核对状态,'待申请')
 assert.equal(r.售后净件数,3)
 assert.ok(!('税号' in r))
 assert.equal(statementRows(rows,true).length,1)
 assert.equal(row(statementRows([{...line,invoice_kind:''}],false,()=> '')).票种,'未选')
})
test('申请金额不充当实票，三方复核分列进销金额、品名和数量差异',()=>{
 const pending=row(statementRows([{...line,invoice:request,invoice_status:'待核对销项票'}],true))
 assert.equal(pending.供货总额,'40.00')
 assert.equal(pending.上游开票金额,'40.00')
 assert.equal(pending.进票数量差异已确认,'是')
 assert.equal(pending.差异说明,'包装差')
 assert.equal(pending.销票申请金额,'51.00')
 assert.equal(pending.实开金额,'')
 assert.equal(pending.实开品名,undefined)
 const issued={out_no:'0042',name:'样品',kind:'专票',amount:5100,qty:3,actor:'财务甲'}
 const checked=row(statementRows([{...line,invoice:{...request,issued},invoice_status:'已核差异'}],true))
 assert.equal(checked.台账品名,checked.上游品名)
 assert.equal(checked.台账品名,checked.实开品名)
 assert.equal(checked.实开金额,checked.退款后净额)
 assert.equal(checked.实票登记人,'财务甲')
 assert.equal(checked.三方核对状态,'已核差异')
})
test('导出时保护长票号、前导零与公式样式内容',()=>{
 assert.equal(csvCell('00123'),'"\'00123"')
 assert.equal(csvCell('12345678901234567890'),'"\'12345678901234567890"')
 assert.equal(csvCell(' =A1'),'"\' =A1"')
 assert.equal(csvCell('"样品"'),'"""样品"""')
})

test('行级核对与整票结果分列，整票合计跨期，导出可追溯应收明细',()=>{
 const g={side:'in',number:'IN-01',amount:8200,verified:true,actor:'财务甲'}
 const sample={...line,invoice:{...request,in_no:'in-01',issued:{out_no:'out-99'}},receivable:{bill:'AR-9'}}
 for(const invoices of [true,false]){
   const r=row(statementRows([sample],invoices,()=>'', [g]))
   assert.equal(r['进项整票行合计（跨期勿累加）'],'82.00')
   assert.equal(r.进项整票状态,'整票金额一致')
   assert.equal(r.进项复核人,'财务甲')
   assert.equal(r.销项整票状态,'待核对')
   assert.equal(r.应收明细号,'AR-9')
 }
})

test('导出原票票面、冲减净额及交接凭据，不将红字叠加到销售额',()=>{
 const invoice={...request,issued:{amount:5100,qty:3,out_no:'OUT-1'},effective:{amount:3700,qty:3},
   credits:[{credit_no:'RD-1',amount:1400,qty:0}],handoff:{reference:'H-1'}}
 const sample={...line,invoice,net:3700,invoice_history:[{day:'2026-12-01',amount:5100,issued:{out_no:'OLD-1'}}]}
 const r=row(statementRows([sample],true,()=>'', [{side:'credit',number:'RD-1',verified:true}]))
 assert.equal(r.实开金额,'51.00')
 assert.equal(r.冲减后销项净额,'37.00')
 assert.equal(r.红字票整票核对,'RD-1 整票金额一致')
 assert.equal(r.外部交接流水,'H-1')
 assert.match(r['历史申请及原票（不累加）'],/OLD-1/)
 assert.ok(!('外部交接流水' in row(statementRows([sample],false,()=>''))))
})

test('销售对账单按凭证列示净收、超收和负责人，待复核的未收留空',()=>{
 const collection={status:'需复核',owner:'员工乙',gross_received:5200,returned:100,received:5100,
  balance:null,excess:300,due:'2026-12-01',issue:'退款后需复核'}
 const r=row(statementRows([{...line,collection}],false,()=>''))
 assert.deepEqual([r.催收负责人,r.已收金额,r.凭证退回,r.净收金额,r.未收金额,r.超收金额,r.应收状态],
    ['员工乙','52.00','1.00','51.00','','3.00','需复核'])
 const empty=row(statementRows([line],false,()=>''))
 assert.deepEqual([empty.应收状态,empty.已收金额,empty.未收金额],['未核定','',''])
})

test('CSV 区分原单、实收、票面，记录整票差异的原因和确认人',()=>{
 const invoice={...request,in_amount:3900,receipt_qty:0,receipt_ref:'0001',
   in_face:{amount:8100,actor:'财务甲',reason:'组合拆分',day:'2026-12-01'}}
 for(const invoices of [true,false]){
   const r=row(statementRows([{...line,invoice}],invoices,()=>''))
   assert.deepEqual([r.实际收货件数,r.上游开票数量,r.收货凭证号,r.进项行金额差额],[0,5,'0001','-1.00'])
   assert.deepEqual([r['差异票面总额（整票勿累加）'],r.整票金额差异说明,r.差异核对人,r.差异核对日期],
     ['81.00','组合拆分','财务甲','2026-12-01'])
 }
})

test('无需开票行的 CSV 保留独立进项、收货及整票依据，开票复核表只收录销项申请',()=>{
 const receipt={supplier:'甲厂',incoming:'供方另名',in_no:'0007',in_qty:3,in_amount:4000,
    in_diff_confirmed:true,in_diff_reason:'同规格分装',receipt_qty:4,receipt_ref:'0006',
    reason:'凭条码核实',actor:'登记人甲',day:'2026-12-01',correction_reason:'更正收货单号'}
 const g={side:'in',number:'0007',amount:9000,verified:true,actor:'复核人乙'}
 const sample={...line,invoice_kind:'',invoice_need:'none',invoice_status:'无需开票',incoming_invoice:receipt}
 const r=row(statementRows([sample],false,()=>'', [g]))
 assert.equal(r.票种,'无需开票')
 assert.deepEqual([r.进项票号,r.上游供应商,r.进项票品名,r.上游开票数量,r.上游开票金额],['0007','甲厂','供方另名',3,'40.00'])
 assert.deepEqual([r.实际收货件数,r.收货凭证号,r.进项数量差异说明,r.进项行金额差额],[4,'0006','同规格分装','0.00'])
 assert.deepEqual([r.进项登记人,r.进项登记日期,r.进项品名核对依据,r.进项更正原因],
   ['登记人甲','2026-12-01','凭条码核实','更正收货单号'])
 assert.deepEqual([r['进项整票行合计（跨期勿累加）'],r.进项整票状态,r.进项复核人],['90.00','整票金额一致','复核人乙'])
 assert.equal(statementRows([sample],true).length,1)
 const reviewed=row(statementRows([{...line,incoming_invoice:receipt,invoice:{...request,...receipt,actor:'审核人丙'}}],true))
 assert.deepEqual([reviewed.进项票号,reviewed.上游供应商,reviewed.进项登记人,reviewed.申请人,reviewed.差异核对人],
   ['0007','甲厂','登记人甲','审核人丙','登记人甲'])
})
