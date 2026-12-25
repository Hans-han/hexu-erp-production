// Run in ui-preview with jsdom 26 in NODE_PATH. No network or production data.
import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import {spawn} from 'node:child_process'
import {createInterface} from 'node:readline'
import {setTimeout as sleep} from 'node:timers/promises'
import {fileURLToPath} from 'node:url'
import {build} from 'esbuild'
import React from 'react'

const require=createRequire(import.meta.url)
const {JSDOM}=require('jsdom')
const {window:w}=new JSDOM('<main></main>',{url:'https://local.invalid/',pretendToBeVisual:true})
for(const name of ['window','document','navigator','CustomEvent','Event','HTMLElement','FormData']){
  Object.defineProperty(globalThis,name,{value:w[name],configurable:true})
}
const code=await build({
  stdin:{contents:"export {default as Desk} from './CollectionDesk.jsx';export {default as Banner} from './CollectionReminder.jsx';export {WorkspaceContext} from './ui.jsx';export {bindSession} from './liveApi.js'",
    resolveDir:fileURLToPath(new URL('../src/',import.meta.url))},
  platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'}
})
const mod={exports:{}}
new Function('module','exports','require',code.outputFiles[0].text)(mod,mod.exports,require)
const {Desk,Banner,bindSession,WorkspaceContext}=mod.exports
const {createRoot}=await import('react-dom/client')
const root=createRoot(document.querySelector('main'))

const py=spawn('python3',['-u','-B','-c',`
import datetime, json,sys
from unittest.mock import patch
from test_sales_scope import SalesScope,ID,API,DAY,query
f=SalesScope()
f.setUp()
try:
    for i,name in [(0,'second'),(1,'sellerB'),(3,'second')]:
        f.price(i,'平台'+str(i),name)
        live=f.client.call(query('line',line_id=ID[i]))
        f.client.call(API,dict(action='receivable',line_id=ID[i],bill='AR-0'+str(i),company='收款方',issued=DAY,
                               days=5,amount=6700,received=0,confirmed=True,evidence='仅限财务留档',version=live['version']))
    with patch('collection_desk._now',return_value=datetime.datetime(2026,11,8,9,29,59)) as clock:
        for line in sys.stdin:
            req=json.loads(line)
            if req.get('tick'):
                clock.return_value=datetime.datetime(2026,11,8,9,30)
                print('{}')
                continue
            assert req['path'].split('?')[0]=='/api/collection-desk'
            print(json.dumps(f.a.call(req['path'],req.get('body'))))
finally:
    f.doCleanups()
`],{cwd:fileURLToPath(new URL('../../',import.meta.url)),stdio:['pipe','pipe','inherit']})
const pending=[]
createInterface({input:py.stdout}).on('line',line=>pending.shift()?.(JSON.parse(line)))
const request=payload=>new Promise(resolve=>{
  pending.push(resolve)
  py.stdin.write(JSON.stringify(payload)+'\n')
})
const writes=[]
globalThis.fetch=async(path,opts)=>{
  assert.equal(opts.headers['X-CSRF-Token'],'test-only')
  const body=opts.body&&JSON.parse(opts.body)
  if(body)writes.push(body)
  return Response.json(await request({path,body}))
}
const session={username:'second',role:'sales',modules:['sales','collection'],desk_access:['/api/collection-desk'],desk_writes:['/api/collection-desk']}
const q=s=>document.querySelector(s)
const button=text=>[...document.querySelectorAll('button')].find(b=>b.textContent===text)
const until=async(check,description)=>{
  for(let i=0;i<180;i++){
    if(check())return
    await sleep(20)
  }
  assert.fail(description+' '+document.body.textContent.slice(0,330))
}
const choose=async(label,value)=>{
  const el=q('select[aria-label="'+label+'"]')
  el.value=value;el.dispatchEvent(new Event('change',{bubbles:true}))
  await sleep(30)
  await until(()=>q('select[aria-label="'+label+'"]')?.value===value,'选择 '+value)
}
const renderDesk=initial=>root.render(React.createElement(WorkspaceContext.Provider,{value:{back(){}}},
  React.createElement(Desk,{initial,session})))
try{
  bindSession('test-only')
  renderDesk()
  await until(()=>button('我来认领'),'读取应收清单')
  assert.equal(document.querySelectorAll('.cd-bill').length,2)
  assert.doesNotMatch(document.body.textContent,/公司1|WEB-0001|凭证核销|仅限财务留档/)
  await choose('客户范围','公司0')
  assert.ok(!document.body.textContent.includes('品牌3'))
  await choose('品牌范围','品牌0')
  await choose('核销状态','unpaid')
  assert.equal(document.querySelectorAll('.cd-bill').length,1)
  button('我来认领').click()
  await until(()=>button('设置提醒'),'完成认领')
  button('设置提醒').click()
  await until(()=>q('input[name="next_at"]'),'显示提醒时间')
  q('input[name="next_at"]').value='2026-11-08T09:30'
  button('确认提交').click()
  await until(()=>button('调整提醒'),'保存提醒')
  assert.equal(writes[1].next_at,'2026-11-08T09:30')
  let opened
  root.render(React.createElement(Banner,{session,openDesk:(...args)=>{opened=args}}))
  await sleep(170)
  assert.equal(button('查看跟进提醒'),undefined)
  await request({tick:true})
  await until(()=>button('查看跟进提醒'),'到提醒时刻自动核对应收')
  button('查看跟进提醒').click()
  assert.deepEqual(opened,['collection-desk',{initial:'follow'}])
  renderDesk(opened[1].initial)
  await until(()=>button('调整提醒'),'点击到期提醒直达本人的到时账单')
  assert.match(document.body.textContent,/已到提醒时间 2026-11-08 09:30/)
  button('调整提醒').click()
  await until(()=>button('取消提醒'),'调整提醒')
  button('取消提醒').click()
  await until(()=>!q('.cd-bill'),'取消提醒后从到时列表消失')
  assert.deepEqual(writes.map(x=>x.action),['claim','reminder','cancel_reminder'])
  console.log('PASS 真实 WSGI 临时账套与 React DOM · 双销售应收隔离、客户品牌组合筛选、未核销、认领、定时提醒、跳转和取消')
}finally{
  root.unmount()
  py.stdin.end()
  w.close()
}
