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
test('正式站管理员首次接入时才显示企业表单，使用本站重定向地址',()=>{
 const html=render('admin')
 assert.match(html,/https:\/\/erp.example.org\/auth\/employee\/feishu\/callback/)
 assert.match(html,/type="password"/)
 assert.match(html,/验证并接入本企业飞书/)
 for(const hidden of [render('admin',{managed:false}),render('admin',{},'sample'),render('viewer'),render('finance'),render('operations')])
  assert.doesNotMatch(hidden,/App Secret|name="appId"/)
})
test('已接入时显示企业、员工入口与本人订阅提示，隐藏密钥输入框',()=>{
 const html=render('admin',{configured:true,company:'测试企业'})
 assert.match(html,/测试企业 · 已接入/)
 assert.match(html,/https:\/\/erp.example.org\/#feishu</)
 assert.match(html,/默认全部关闭/)
 assert.doesNotMatch(html,/App Secret|name="appId"/)
})
