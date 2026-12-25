import {test} from 'node:test'
import assert from 'node:assert/strict'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {dailyTimes,validSchedule,sameSchedule,saveSchedule,setupReason} from '../src/feishuSchedule.js'

const sample={enabled:true,binding:'example',revision:5,day:true,week:false,month:true,daily_time:'11:45'}
const personal={bound:true,enabled:true,eligible:true,name:'王＊',can_send:true,stage:'bound'}
const result=await build({
  entryPoints:[fileURLToPath(new URL('../src/EmployeeFeishu.jsx',import.meta.url))],
  platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'},
  plugins:[{name:'no-network',setup(b){
    b.onLoad({filter:/liveApi\.js$/},()=>({contents:`
      export function useRead(){return {data:globalThis.data}}
      export function post(){throw Error('unexpected post')}
      export function api(){throw Error('unexpected GET')}
    `}))
  }}]
})
const mod={exports:{}},fixture={data:sample}
new Function('module','exports','require','globalThis','window','location',result.outputFiles[0].text)(
  mod,mod.exports,createRequire(import.meta.url),fixture,{isSecureContext:true},{origin:'https://example.org'})
const render=(info,data=sample)=>{
  fixture.data=data
  const perms=['/api/report-delivery']
  return renderToStaticMarkup(React.createElement(mod.exports.FeishuSettings,{
    session:{desk_access:perms,desk_writes:perms},username:'employee1',link:{info,deadline:Date.now()+300000}
  }))
}
test('日报时段按北京时间每 15 分钟，旧服务仅保留默认时间',()=>{
  assert.equal(dailyTimes[0],'09:30')
  assert.equal(dailyTimes.at(-1),'23:45')
  assert.equal(dailyTimes.length,58)
  for(const t of ['08:00','09:15','11:37','24:00',null])assert.equal(validSchedule({...sample,daily_time:t}),false)
  const {daily_time,...legacy}=sample
  assert.ok(validSchedule(legacy))
  assert.ok(!Object.hasOwn(saveSchedule(legacy),'daily_time'))
  assert.match(render(personal,legacy),/每天 09:30 起收昨日消耗/)
  assert.doesNotMatch(render(personal,legacy),/开始推送时间/)
})
test('变更时间或停订时保留周月配置，回读须匹配绑定、时间和版本',()=>{
  assert.deepEqual(saveSchedule({...sample,day:false}),{day:false,week:false,month:true,daily_time:'11:45',confirm:true,binding:'example',revision:5})
  assert.ok(sameSchedule(sample,sample))
  for(const change of [{revision:4},{daily_time:'10:30'},{binding:'other'},{day:false},{month:false},{week:true}]){
    assert.ok(!sameSchedule({...sample,...change},sample))
  }
  const page=render(personal)
  assert.match(page,/停订消耗日报/)
  assert.match(page,/每天 11:45 起收昨日消耗/)
  assert.match(page,/全部千川账户/)
  assert.match(page,/开始推送时间/)
})
test('共享账号、企业未接入或无广告权限时不给错误的订阅按钮',()=>{
  assert.match(render({enabled:false,eligible:false}),/共享账号不能绑定/)
  assert.doesNotMatch(render({enabled:false,eligible:false}),/扫码绑定飞书/)
  assert.match(render({...personal,setup:{reports:false}}),/尚未开启千川定时推送/)
  assert.doesNotMatch(render({...personal,setup:{ads:false}}),/确认保存个人订阅/)
  assert.match(setupReason({...personal,setup:{site:false}},true),/正式 ERP 网址/)
  assert.match(setupReason({...personal,setup:{bot:false}},true),/应用机器人/)
})
test('仅为当前站点呈现飞书扫码图，页面不显示绑定链接或核对值',()=>{
  const state={bound:false,eligible:true,enabled:true,stage:'waiting'}
  const link='/auth/employee/feishu/start?ticket='+'X'.repeat(43)
  const page=render({...state,url:'https://example.org'+link})
  assert.match(page,/飞书个人绑定二维码/)
  assert.doesNotMatch(page,/ticket=/)
  assert.doesNotMatch(render({...state,url:'https://other.example.org'+link}),/飞书个人绑定二维码/)
  assert.match(render(state),/重新生成二维码/)
  const confirmation=render({...state,stage:'confirm',name:'李＊',confirmation:'private-value'})
  assert.match(confirmation,/确认绑定/)
  assert.doesNotMatch(confirmation,/private-value/)
})

test('低余额预警需单独确认，旧服务与仅汇总权限不展示开关',()=>{
  const ready={...sample,low_balance:false,low_balance_available:true}
  const selected={...ready,low_balance:true}
  assert.doesNotMatch(render(personal,sample),/接收千川低余额预警/)
  assert.doesNotMatch(render(personal,{...ready,low_balance_available:false}),/接收千川低余额预警/)
  assert.match(render(personal,ready),/接收千川低余额预警/)
  assert.match(render(personal,ready),/每户每天最多一次/)
  assert.match(render(personal,{...selected,low_balance_available:false}),/预警暂停/)
  assert.equal(saveSchedule(selected).low_balance,true)
  assert.equal(saveSchedule(ready).low_balance,false)
  assert.equal(validSchedule({...ready,low_balance:1}),false)
  assert.equal(sameSchedule(ready,selected),false)
  assert.equal(sameSchedule(sample,ready),false)
})

test('日报 Excel 明细只为有权限且开通日报的个人显示，不默认勾选',()=>{
  const ready={...sample,excel_available:true,excel:false}
  const selected={...ready,excel:true}
  const choice=/随日报发送 Excel 明细/
  for(const data of [sample,{...ready,day:false},{...ready,excel_available:false}]){
    assert.doesNotMatch(render(personal,data),choice)
  }
  assert.match(render(personal,ready),choice)
  assert.match(render(personal,ready),/仅私聊发给本人。.*客户.*账户明细.*妥善保管/)
  assert.doesNotMatch(render(personal,ready),/aria-describedby="ea-excel-privacy"[^>]*checked/)
  assert.match(render(personal,selected),/aria-describedby="ea-excel-privacy"[^>]*checked/)
  assert.equal(validSchedule({...ready,excel:1}),false)
  assert.equal(validSchedule({...ready,excel_available:'true'}),false)
  assert.equal(sameSchedule(ready,selected),false)
  assert.equal(sameSchedule(ready,{...ready,excel_available:false}),false)
})

test('停订日报同步停发 Excel，其他订阅和时间不变，明细权限变化时只允许退订',()=>{
  const selected={...sample,excel:true,excel_available:true,low_balance:true}
  const paused={...selected,excel_available:false}
  assert.deepEqual(saveSchedule(selected),{...saveSchedule(sample),excel:true,low_balance:true})
  assert.deepEqual(saveSchedule({...selected,day:false}),{...saveSchedule(sample),day:false,excel:false,low_balance:true})
  assert.equal(saveSchedule({...selected,excel:false}).day,true)
  assert.equal(saveSchedule({...sample,excel_available:true}).excel,false)
  assert.equal('excel' in saveSchedule(sample),false)
  assert.equal('excel' in saveSchedule(paused),false)
  assert.equal(saveSchedule({...paused,excel:false}).excel,false)
  const page=render(personal,paused)
  assert.doesNotMatch(page,/随日报发送 Excel 明细/)
  assert.match(page,/停订 Excel 明细/)
})
