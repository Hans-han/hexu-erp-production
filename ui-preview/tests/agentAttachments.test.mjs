import assert from 'node:assert/strict'
import {test} from 'node:test'
import {createRequire} from 'node:module'
import {setTimeout as wait} from 'node:timers/promises'
import {fileURLToPath} from 'node:url'
import {build} from 'esbuild'
import React from 'react'

const require=createRequire(import.meta.url)
const {JSDOM}=require('jsdom')
const {window:w}=new JSDOM('<main></main>',{url:'http://localhost:8888/',pretendToBeVisual:true})
for(const name of ['window','document','navigator','CustomEvent','Event','HTMLElement','FormData'])
 Object.defineProperty(globalThis,name,{value:w[name],configurable:true})
const code=await build({
 stdin:{contents:"export {default as AgentPilot} from './AgentPilot.jsx';export {bindSession} from './liveApi.js'",
   resolveDir:fileURLToPath(new URL('../src/',import.meta.url))},
 platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'}
})
const mod={exports:{}}
new Function('module','exports','require',code.outputFiles[0].text)(mod,mod.exports,require)
const {AgentPilot,bindSession}=mod.exports
const {createRoot}=await import('react-dom/client')
const root=createRoot(document.querySelector('main'))
const button=label=>[...document.querySelectorAll('button')].find(b=>b.textContent===label)
const show=(role)=>root.render(React.createElement(AgentPilot,{key:role,live:true,role}))
const stubImage='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+6d7sAAAAASUVORK5CYII='
let configured=false
const calls=[]
globalThis.fetch=async(url,opts)=>{
 const body=JSON.parse(opts.body)
 calls.push({url,body,csrf:opts.headers['X-CSRF-Token']})
 if(url==='/api/agent/file'){
  if(body.filename.endsWith('.png'))return Response.json({answer:'本机图片预览',image:{width:1,height:1,mime:'image/png',base64:stubImage},
   card:{title:'本机图片识别',columns:['文字'],rows:[['截图样本']]}})
  return Response.json({answer:'已在本机处理 2 行',card:{title:'试点工作簿',columns:['商品','数量'],rows:[['手套',2],['帽子',4]]}})
 }
 assert.equal(url,'/api/agent/key')
 switch(body.action){
  case 'save':configured=true;break
  case 'remove':configured=false;break
 }
 return Response.json({configured,source:'configured',verified:body.action==='test'})
}
async function until(check,label){
 for(let i=0;i<100;i++){
  if(check())return
  await wait(16)
 }
 assert.fail('未出现 '+label)
}
function pickFile(filename,size=4){
 const input=document.querySelector('input[type=file]')
 assert.ok(input)
 Object.defineProperty(input,'files',{configurable:true,value:[{name:filename,size,arrayBuffer:async()=>new Uint8Array([1,2,3,4]).buffer}]})
 input.dispatchEvent(new Event('change',{bubbles:true}))
}

test('员工只可本机处理文件，管理员密钥表单不回显且使用已有会话 CSRF',async()=>{
 try{
  bindSession('fixture-csrf')
  show('sales')
  await until(()=>document.querySelector('input[type=file]'),'附件入口')
  assert.equal(button('模型密钥 · 管理员'),undefined)
  pickFile('过大.xlsx',2*1024*1024+1)
  await until(()=>document.querySelector('[role=alert]')?.textContent.includes('2 MiB'),'大小校验')
  assert.equal(calls.length,0)

  pickFile('示例.xlsx')
  await until(()=>button('处理附件'),'Excel 已选择')
  button('处理附件').click()
  await until(()=>document.querySelector('table[aria-label="试点工作簿"]'),'Excel 内联预览')
  assert.deepEqual(calls[0],{url:'/api/agent/file',body:{filename:'示例.xlsx',base64:'AQIDBA=='},csrf:'fixture-csrf'})
  assert.match(document.querySelector('table').textContent,/手套.*2.*帽子.*4/)

  pickFile('示例.png')
  await until(()=>button('处理附件'),'图片已选择')
  button('处理附件').click()
  await until(()=>document.querySelector('img[alt="上传图片预览"]'),'图片内联预览')
  assert.equal(document.querySelector('img').getAttribute('src'),'data:image/png;base64,'+stubImage)
  assert.ok(document.querySelector('table[aria-label="本机图片识别"]'))

  show('admin')
  await until(()=>button('模型密钥 · 管理员'),'管理员密钥入口')
  button('模型密钥 · 管理员').click()
  await until(()=>document.querySelector('input[type=password]'),'管理员密钥表单')
  await until(()=>!button('保存密钥').disabled,'状态返回')
  const secret='test-secret-not-a-real-api-key'
  document.querySelector('input[type=password]').value=secret
  button('保存密钥').click()
  await until(()=>document.querySelector('[role=status]')?.textContent.includes('已保存'),'保存结果')
  assert.equal(document.querySelector('input[type=password]').value,'')
  assert.doesNotMatch(document.body.textContent,new RegExp(secret))
  button('测试连接').click()
  await until(()=>document.querySelector('[role=status]')?.textContent.includes('测试通过'),'测试结果')
  button('移除密钥').click()
  await until(()=>button('确认停用'),'移除确认')
  button('确认停用').click()
  await until(()=>document.querySelector('[role=status]')?.textContent.includes('已停用'),'移除结果')
  assert.deepEqual(calls.filter(c=>c.url==='/api/agent/key').map(c=>c.body),[
   {action:'status'},{action:'save',key:secret},{action:'test'},{action:'remove'}
  ])
  assert.ok(calls.every(c=>c.csrf==='fixture-csrf'))
 }finally{
  root.unmount();w.close()
 }
})
