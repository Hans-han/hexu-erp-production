import {test} from 'node:test'
import assert from 'node:assert/strict'
import {assignmentCsv,proposals,assignmentConflict} from '../src/salesAssignments.js'

const row={line_id:'a',order_no:'12345678901234567',sku:'003',goods_name:'A',ordered_at:'2026-12-01'}
const tsv=(r,client='甲',brand='牌')=>[r.order_no,r.sku,client,brand,'渠道'].join('\t')
test('归属清单按文本保留编号，只导出缺项，预填不改原始行',()=>{
  const before={...row}
  const csv=assignmentCsv([row,{...row,order_no:'X',block:'已核价'}])
  assert.ok(csv.includes("'003")&&csv.includes("'12345678901234567")&&!csv.includes('X'))
  assert.equal(proposals([row],tsv(row)).get('a').brand,'牌')
  assert.equal(proposals([row],tsv({...row,sku:"'003"})).get('a').platform,'渠道')
  assert.deepEqual(row,before)
})
test('归属预填拒绝重复货号、跨页行和同订单、同商品的归属冲突',()=>{
  const other={...row,line_id:'b',sku:'X'}
  const more={...other,sku:row.sku,order_no:'other'}
  assert.throws(()=>proposals([row,{...row}],tsv(row)),/多行/)
  assert.throws(()=>proposals([row],tsv(other)),/不在本页/)
  assert.throws(()=>proposals([row],[tsv(row),tsv(row)].join('\n')),/重复/)
  assert.throws(()=>proposals([row,other],[tsv(row),tsv(other,'乙')].join('\n')),/客户或平台/)
  assert.throws(()=>proposals([row,more],[tsv(row),tsv(more,'乙','B')].join('\n')),/品牌/)
  assert.throws(()=>proposals([{...row,platform:'门店'}],tsv(row)),/平台/)
  assert.throws(()=>proposals([{...row,block:'已关账'}],tsv(row)),/不在本页/)
})

test('带签名 CSV 可区分重复货号，保留逗号、引号和前导零，拒绝移行和公式',()=>{
 const a={...row,source_signature:'source-A'}
 const b={...row,line_id:'b',source_signature:'source-B'}
 const csv=assignmentCsv([a,b]).replaceAll('"","",""','"甲,乙","正""装","渠道"')
 const parsed=proposals([a,b],csv)
 assert.equal(parsed.size,2)
 assert.deepEqual(parsed.get('a'),{client:'甲,乙',brand:'正"装',platform:'渠道'})
 assert.throws(()=>proposals([a,b],csv.replace('source-A','source-B')),/签名/)
 assert.throws(()=>proposals([a,b],csv.replace("'003",'0030')),/货号/)
 assert.throws(()=>proposals([a,b],csv.replace('甲,乙','=1+1')),/公式/)
 assert.throws(()=>proposals([a,b],csv.slice(0,-1)),/引号/)
 assert.throws(()=>proposals([a,b],csv.replace('甲,乙','甲\u200B')),/每列/)
 assert.throws(()=>proposals([a,b],csv.repeat(60)),/50 行/)
})

test('同一合单内不同的网店订单能分属两家客户，双号相同仍校验客户',()=>{
 const a={...row,web_order_no:'0001'},b={...row,sku:'004',line_id:'b',web_order_no:'0002'}
 const assigned=proposals([a,b],[tsv(a),tsv(b,'乙')].join('\n'))
 const check=other=>assignmentConflict([a,other].map(row=>({row,body:assigned.get(row.line_id)})))
 assert.equal(assigned.size,2)
 assert.equal(check(b),'')
 assert.match(check({...b,web_order_no:'0001'}),/冲突/)
})
