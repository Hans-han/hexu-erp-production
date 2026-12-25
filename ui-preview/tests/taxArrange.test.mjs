import test from 'node:test'
import assert from 'node:assert/strict'
import {arrange,sourceSummary,priorLinks,itemKey,checkSources,readSources} from '../src/taxArrange.js'

const a={source:{line_id:'a'},sku:'001',invoice:{name:'商品甲'}}
const b={source:{line_id:'b'},sku:'002',invoice:{name:'商品乙'}}
const A=itemKey(a),B=itemKey(b)
const part=(values,choices=['a'],source='资料')=>({choices,values,source,issues:[],fields:values})
const base={seller:'',settings:{}}
const code='0012345678901234567'
test('资料次序打乱，按选中的商品行归集，冲突的值不按先后覆盖',()=>{
 const parts=[part({seller:'销方甲'},[]),part({code,rate:'13'}),part({unit:'支'}),part({rate:'9'},['b'])]
 const one=arrange([a,b],{base,parts})
 assert.deepEqual(one.draft,{seller:'销方甲',settings:{[A]:{code,unit:'支',rate:'13'},[B]:{rate:'9'}}})
 assert.equal(one.filled,5)
 assert.deepEqual(arrange([b,a],{base,parts:[...parts].reverse()}).draft,one.draft)
 for(const incoming of [[...parts,part({rate:'6'})],[part({rate:'6'}),...parts]]){
   const round={base,parts:incoming}
   const result=arrange([a,b],round)
   assert.equal(result.needs.length,1)
   assert.equal(result.draft.settings[A].rate,undefined)
   assert.equal(result.draft.settings[B].rate,'9')
   const confirmed=arrange([a,b],{...round,decisions:{[result.needs[0].id]:'13'}})
   assert.deepEqual(confirmed.draft,one.draft)
   assert.equal(confirmed.needs.length,0)
 }
})
test('第二次追加不覆盖人工值，明确选择归属后才填入，问题资料能单独忽略',()=>{
 const old={seller:'原销方',settings:{[A]:{unit:'瓶',rate:'13'}}}
 const parts=[part({unit:'盒',seller:'新销方'}),part({code},['b','a']),{...part({unit:'件'},[]),issues:['含税金额不符']}]
 const group={base:old,parts}
 const first=arrange([a,b],group)
 assert.deepEqual(first.draft,old)
 assert.equal(first.needs.length,4)
 const decisions=Object.fromEntries(first.needs.map(n=>[n.id,n.text.includes('归属')?'b':n.text.includes('销方')?'原销方':n.text.includes('单位')?'盒':'skip']))
 const result=arrange([a,b],{...group,decisions})
 assert.equal(result.needs.length,0)
 assert.equal(result.skipped,1)
 assert.deepEqual(result.draft,{seller:'原销方',settings:{[A]:{unit:'盒',rate:'13'},[B]:{code}}})
 assert.equal(old.settings[A].unit,'瓶')
 assert.throws(()=>arrange([b],{base,parts}))
})
test('上传资料限制与文本编码',async()=>{
 const file=new File(['SKU,税率\n001,0.13'],'明细.csv')
 const [item]=await readSources([file])
 assert.equal(Buffer.from(item.content,'base64').toString(),'SKU,税率\n001,0.13')
 for(const invalid of [[...Array(6).fill(file)],[{size:4*1024*1024,name:'x.xlsx'}],[{size:22,name:'x.exe'}]])assert.throws(()=>checkSources(invalid))
})

test('补交资料后可追溯每次来源，跨批核对流水只传标识，不传金额或编码',()=>{
 const p=part({rate:'13'},['a'],'粘贴第1行')
 p.fields={...p.fields,serial:'X42',sku:'001',amount:'123',code}
 const previous=arrange([a,b],{base,parts:[p]})
 assert.deepEqual(priorLinks(previous),[{serial:'X42',sku:'001'}])
 const round=arrange([a,b],{base:previous.draft,previous,parts:[part({rate:'6'},['a'],'粘贴第1行')]})
 assert.equal(round.sources.length,2)
 assert.match(round.needs[0].options[0][1],/粘贴 1/)
 assert.match(round.needs[0].options[1][1],/粘贴 2/)
 assert.equal(previous.sources.length,1)
 assert.deepEqual(sourceSummary(round.sources),[{name:'粘贴内容',count:2}])
 assert.ok(!JSON.stringify(sourceSummary(round.sources)).includes(code))
})

test('相同工作表的来源合并，冲突编码不影响填写单位和核对税率',()=>{
 const parts=[part({code,unit:'件'},['a'],'商品.csv · 第2行'),part({code:'1'.repeat(19),rate:'13'},['a'],'商品.csv · 第3行')]
 for(const input of [parts,[...parts].reverse()]){
   const result=arrange([a,b],{base,parts:input})
   assert.deepEqual(result.draft.settings[A],{code:'',unit:'件',rate:'13'})
   assert.deepEqual(result.needs,[])
   assert.deepEqual(sourceSummary(result.sources),[{name:'商品.csv',count:2}])
 }
})
