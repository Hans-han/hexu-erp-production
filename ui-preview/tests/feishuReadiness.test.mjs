import {test} from 'node:test'
import assert from 'node:assert/strict'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
const result=await build({
 entryPoints:[fileURLToPath(new URL('../src/FeishuReadiness.jsx',import.meta.url))],
 platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'},
 plugins:[{name:'no-network',setup(b){
   b.onLoad({filter:/liveApi\.js$/},()=>({contents:`
    export function useRead(){return {data:{setup:globalThis.setup}}}
    export function post(){throw Error('unexpected POST')}
   `}))
 }}]
})
const mod={exports:{}},fixture={}
new Function('module','exports','require','globalThis','location',result.outputFiles[0].text)(
 mod,mod.exports,createRequire(import.meta.url),fixture,{origin:'https://erp.example.org'})
function render(role,flags={},localContext=''){
 fixture.setup={managed:true,personal:true,configured:false,...flags}
 return renderToStaticMarkup(React.createElement(mod.exports.default,{session:{role,localContext}}))
}
const {registrationStep,RegistrationStatus,ProviderChecks}=mod.exports
const url='https://open.feishu.cn/page/cli?user_code=test-only&from=sdk&tp=sdk&source=python-sdk%2Ferp&name=ERP+%E6%B6%88%E6%81%AF&createOnly=true&addons=test_123'
const poll={stage:'waiting',id:'opaque-id',expires_in:120,interval:5}
const show=job=>renderToStaticMarkup(React.createElement(RegistrationStatus,{job}))

test('个人管理员可扫码或手动接入，无需填名称，忽略旧的预填名称',()=>{
 const html=render('admin',{company:'测试企业'})
 assert.match(html,/扫码配置机器人/)
 assert.match(html,/已有应用，手动接入/)
 assert.doesNotMatch(html,/name="company"|测试企业|企业全称|上述企业/)
 assert.match(html,/自动读取组织名称/)
 assert.match(html,/type="checkbox"[^>]*required/)
 assert.doesNotMatch(html,/type="password"|App Secret|name="appId"|检测飞书权限/)
 for(const hidden of [render('admin',{personal:false}),render('admin',{managed:false}),render('admin',{},'sample'),render('viewer'),render('finance'),render('operations')])
  assert.doesNotMatch(hidden,/扫码配置机器人|手动接入|App Secret|name="appId"|检测飞书权限/)
})
test('仅本地生成官方二维码，页面无明文授权地址、远程图片或授权参数',()=>{
 const job=registrationStep(null,{...poll,url,client_secret:'never',device_code:'never'})
 const html=show(job)
 assert.match(html,/aria-label="飞书机器人配置二维码"/)
 assert.match(html,/核对账号和权限/)
 assert.match(html,/<path d="M/)
 assert.doesNotMatch(html,/<img|href=|test-only|open\.feishu\.cn|never|opaque-id/)
 assert.doesNotMatch(JSON.stringify(job),/test-only|never|open\.feishu\.cn/)
 for(const invalid of [null,'',url.replace('https:','http:'),url.replace('.cn/','.cn.invalid/'),
   url.replace('page/cli','redirect'),url+'&user_code=other',url+'&device_code=private',url+'#fragment'])
   assert.throws(()=>registrationStep(null,{...poll,url:invalid}),/无法核对/)
})
test('同一任务轮询保留原二维码，响应调低频率，不自动延长扫码有效期',()=>{
 const initial=registrationStep(null,{...poll,url},5000)
 const next=registrationStep(initial,{...poll,url:url.replace('test-only','new-code'),interval:10},10000)
 assert.equal(next.interval,10000)
 assert.equal(next.deadline,initial.deadline)
 assert.equal(next.code,initial.code)
 assert.throws(()=>registrationStep(initial,{...poll,id:'another'}))
 assert.throws(()=>registrationStep(initial,{stage:'unknown'}))
 assert.equal(registrationStep(initial,{...poll,expires_in:0}).stage,'expired')
})
test('扫码核验时隐藏二维码，待审批保留授权，结束后清空任务',()=>{
 const job=registrationStep(null,{...poll,url})
 const scanned=registrationStep(job,{...poll,scanned:true,expires_in:900})
 assert.doesNotMatch(show(scanned),/<svg/)
 assert.match(show(scanned),/正在验证应用与机器人/)
 const blocked=registrationStep(scanned,{...poll,stage:'blocked',message:'请审批机器人'})
 assert.equal(blocked.id,job.id)
 assert.doesNotMatch(show(blocked),/<svg/)
 assert.match(show(blocked),/请审批机器人/)
 assert.match(show(blocked),/im:message:send_as_bot/)
 for(const stage of ['failed','expired','cancelled','complete']){
   const terminal=registrationStep(blocked,{...poll,stage,url})
   assert.equal(terminal.stage,stage)
   assert.equal(terminal.id,undefined)
   assert.equal(terminal.code,undefined)
 }
})
test('已接入时显示企业、员工入口与本人订阅提示，隐藏密钥输入框',()=>{
 const html=render('admin',{configured:true,company:'测试企业'})
 assert.match(html,/测试企业 · 已接入/)
 assert.match(html,/https:\/\/erp.example.org\/auth\/employee\/feishu\/callback/)
 assert.match(html,/https:\/\/erp.example.org\/#feishu</)
 assert.match(html,/默认全部关闭/)
 assert.match(html,/检测飞书权限/)
 assert.match(html,/不发送测试消息/)
 assert.doesNotMatch(html,/App Secret|name="appId"|扫码配置机器人|手动接入|name="company"/)
 assert.match(render('admin',{configured:true,company:'用户123的组织'}),/用户123的组织 · 已接入/)
 assert.match(render('admin',{configured:true,company:''}),/飞书应用 · 已接入/)
 assert.doesNotMatch(render('admin',{managed:false,configured:true}),/检测飞书权限/)
})
test('发消息与重定向地址分开检测，未知状态不能当作已授权',()=>{
 const panel=checks=>renderToStaticMarkup(React.createElement(ProviderChecks,{checks}))
 assert.match(panel({send:false,redirect:false}),/缺少权限.*未添加/)
 assert.match(panel({send:true,redirect:null}),/已核对.*未核实/)
 assert.match(panel({send:null,redirect:true}),/未核实.*已核对/)
 assert.doesNotMatch(panel({send:'false',redirect:0}),/已核对/)
 assert.match(panel({send:true,redirect:true,upload:false}),/Excel 文件上传.*缺少权限.*im:resource/)
 assert.match(panel({upload:true}),/Excel 文件上传.*已核对/)
 assert.doesNotMatch(panel({upload:true}),/im:resource/)
})
