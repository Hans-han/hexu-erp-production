import {test} from 'node:test'
import assert from 'node:assert/strict'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'

const result=await build({
  entryPoints:[fileURLToPath(new URL('../src/AssistantCollection.jsx',import.meta.url))],
  platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'},
  plugins:[{name:'no-network',setup(b){
    b.onLoad({filter:/liveApi\.js$/},()=>({contents:`
      export function useRead(path){globalThis.path=path;return {data:globalThis.data}}
    `}))
  }}]
})
const mod={exports:{}},fixture={}
new Function('module','exports','require','globalThis',result.outputFiles[0].text)(
  mod,mod.exports,createRequire(import.meta.url),fixture)
const {default:Card,canReadCollection,collectionQuestion,collectionPath}=mod.exports
const session={role:'admin',agent_feed:true,desk_access:['/api/collection-desk']}
function render(initial,data,who=session){
  fixture.data=data
  return renderToStaticMarkup(React.createElement(Card,{session:who,initial,blocked:()=>false}))
}

test('识别应收池、认领、账龄及千川分账查询，其他问题继续走原助手',()=>{
  assert.deepEqual(collectionQuestion('查应收池 逾期 青禾'),{split:false,filter:'late',q:'青禾'})
  assert.deepEqual(collectionQuestion('我的应收'),{split:false,filter:'mine',q:''})
  assert.deepEqual(collectionQuestion('应收池：SIM-0003'),{split:false,filter:'all',q:'SIM-0003'})
  assert.deepEqual(collectionQuestion('查千川回款分账明细 2026-12-10 000022'),{split:true,day:'2026-12-10',q:'000022'})
  assert.deepEqual(collectionQuestion('分账 今天','2026-12-21'),{split:true,day:'2026-12-21',q:''})
  for(const text of ['应收 甲客户','库存 993','昨日广告消耗','删除分账明细','修改应收池'])assert.equal(collectionQuestion(text),null)
  assert.equal(collectionPath(collectionQuestion('应收池 A&B'),8),'/api/collection-desk?view=assistant_pool&filter=all&q=A%26B&offset=8')
})

test('没有可用模块、广告范围受限、未授权分账的岗位均不发请求',()=>{
  for(const who of [{...session,modules:['collection']},{...session,modules:['assistant']},
    {...session,role:'viewer'},{...session,role:'customer'},{...session,ad_scoped:true},{...session,desk_access:[]}]){
    assert.ok(!canReadCollection(who))
    assert.match(render(collectionQuestion('应收池'),{},who),/未开通/)
    assert.equal(fixture.path,'')
  }
  for(const role of ['operations','finance','editor']){
    const who={...session,role}
    assert.ok(canReadCollection(who))
    assert.match(render(collectionQuestion('分账明细'),{},who),/未开通/)
    assert.equal(fixture.path,'')
  }
  assert.ok(canReadCollection({...session,role:'editor',localContext:'sample'},true))
  assert.ok(!canReadCollection({...session,modules:['collection','assistant']},true))
})

test('只读卡片显示跨页合计、未确认金额与同步状态，不产生模型或飞书入口',()=>{
  const pool=render(collectionQuestion('我的应收'),{view:'assistant_pool',total:11,amount:10548,
    today:'2026-12-21',source:'stale',late:1,pending:1,offset:0,limit:8,rows:[
      {client:'某甲',origin:'ERP',bill:'AB-1',active:true,outstanding:202,owner:'小王',status:'已逾期',due:'2026-11-11'},
      {client:'某乙',origin:'吉客云',bill:'AB-2',active:false,status:'待确认',note:'不要展示'}]})
  assert.equal(fixture.path,'/api/collection-desk?view=assistant_pool&filter=mine&q=&offset=0')
  for(const copy of ['¥105.48','¥2.02','AB-1','小王','待确认','已超过 24 小时','下一页'])assert.ok(pool.includes(copy))
  assert.doesNotMatch(pool,/不要展示|分析本页|发到我的飞书|¥0.00/)
  const split=render(collectionQuestion('分账明细'),{view:'assistant_split',total:1,limit:8,amount:3200,rows:[
    {client:'某乙',account:'9007199254740993',ref:'B001',paid_on:'2026-12-19',amount:3200}]})
  for(const copy of ['分配合计','¥32.00','9007199254740993','B001','2026-12-19'])assert.ok(split.includes(copy))
  assert.doesNotMatch(split,/下一页|分析本页|发到我的飞书/)
  assert.match(render(collectionQuestion('应收池'),{view:'assistant_pool',total:0,limit:8,amount:null,rows:[]}),/没有匹配记录/)
})
