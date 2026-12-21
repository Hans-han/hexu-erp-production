import {test} from 'node:test'
import assert from 'node:assert/strict'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import {fileURLToPath} from 'node:url'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'

const result=await build({
 entryPoints:[fileURLToPath(new URL('../src/WechatIntake.jsx',import.meta.url))],
 platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'},
 plugins:[{name:'no-network',setup(b){
   b.onLoad({filter:/liveApi\.js$/},()=>({contents:`
    export function useRead(){return {data:globalThis.data}}
    export function post(){throw Error('unexpected POST')}
   `}))
 }}]
})
const mod={exports:{}},fixture={}
new Function('module','exports','require','globalThis',result.outputFiles[0].text)(
 mod,mod.exports,createRequire(import.meta.url),fixture)
const {default:Panel,canIntake,clipboardImages}=mod.exports
const session={localContext:'sample',username:'员工',desk_writes:['/api/sales-desk']}
function render(data={},props={}){
 fixture.data={providers:{deepseek:false,openai:false},entries:[],...data}
 return renderToStaticMarkup(React.createElement(Panel,{session,...props}))
}
test('微信收单只在有销售权限的本地账套出现',()=>{
 assert.ok(canIntake(session))
 assert.ok(canIntake({...session,localContext:'reports'}))
 assert.ok(!canIntake({...session,localContext:''}))
 assert.ok(!canIntake({...session,desk_writes:[]}))
 const html=render()
 assert.match(html,/填入演练示例/)
 assert.match(html,/添加微信截图/)
 assert.match(html,/aria-pressed="true">本机整理/)
 assert.match(html,/aria-pressed="false">DeepSeek/)
 assert.match(html,/aria-pressed="false">OpenAI/)
 assert.doesNotMatch(html,/type="password"/)
 assert.doesNotMatch(render({providers:{}},{session:{...session,localContext:'reports'}}),/填入演练示例|OpenAI|DeepSeek/)
})
test('助手粘贴只接收图片，台账保留原单号和核对提醒',()=>{
 const pic={type:'image/png'}
 assert.deepEqual(clipboardImages({clipboardData:{files:[{type:'text/plain'},pic]}}),[pic])
 const html=render({entries:[{id:1,source:'local',row:{party:'示例门店',order_no:'SIM-0003',name:'洁面乳',qty:'3',unit:'支'},issues:['缺地址']}]},{lookup:()=>{}})
 for(const text of ['示例门店','SIM-0003','3支','缺地址','全部导出 Excel','查对应销售单','关闭服务前请导出'])
   assert.ok(html.includes(text))
})

test('历史收单可按页查看、按卷导出并保留全量搜索入口',()=>{
 const html=render({total:5001,pages:51,parts:2,snapshot:5001,entries:[
  {id:5001,source:'local',row:{party:'示例门店',order_no:'SIM-0003',name:'洁面乳',qty:'3',unit:'支'},issues:[]}
 ]})
 for(const label of ['搜索全部收单','5001 行','第 1 / 51 页','下一页','选择导出卷','第 2 卷，共 2 卷','导出本卷 Excel'])
  assert.ok(html.includes(label),label)
 assert.doesNotMatch(html,/显示最近 100 行|全部导出 Excel/)
})
