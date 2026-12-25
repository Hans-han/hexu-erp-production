// Optional JSDOM test. All requests are dispatched to a private temporary SQLite file.
import assert from 'node:assert/strict'
import {createRequire,registerHooks} from 'node:module'
import {readFileSync,mkdtempSync,rmSync} from 'node:fs'
import {tmpdir} from 'node:os'
import {join} from 'node:path'
import {execFileSync} from 'node:child_process'
import {setTimeout as wait} from 'node:timers/promises'
import {transformSync} from 'esbuild'
import React,{act,createElement as h} from 'react'
const {JSDOM}=createRequire(import.meta.url)('jsdom')
registerHooks({load(url,ctx,next){
 if(url.endsWith('.css'))return {format:'module',shortCircuit:true,source:''}
 if(url.endsWith('.jsx'))return {format:'module',shortCircuit:true,source:transformSync(readFileSync(new URL(url),'utf8'),{loader:'jsx',format:'esm'}).code}
 return next(url,ctx)
}})
const {window:w}=new JSDOM('<main></main>',{url:'http://127.0.0.1:8100/#archive',pretendToBeVisual:true})
for(const key of ['window','document','navigator','Event','HTMLElement','location','FileReader']){
 Object.defineProperty(globalThis,key,{value:w[key],configurable:true})
}
w.HTMLDialogElement.prototype.showModal=function(){this.open=true}
w.HTMLDialogElement.prototype.close=function(){this.open=false}
w.confirm=()=>false
globalThis.IS_REACT_ACT_ENVIRONMENT=true
const {createRoot}=await import('react-dom/client')
const {default:Archive}=await import('../src/LocalArchive.jsx')
const {bindSession}=await import('../src/liveApi.js')
bindSession('temporary')
const dir=mkdtempSync(join(tmpdir(),'hx-archive-dom-'))
const fromPython=payload=>JSON.parse(execFileSync('python3',['-B','-c',`
import sys,json
from pathlib import Path
from local_archive import handle
try:
 print(json.dumps(handle(Path(sys.argv[1]),'tester',json.load(sys.stdin))))
except ValueError as exc:
 print(json.dumps({'error':str(exc)}))
`,dir],{input:JSON.stringify(payload),cwd:new URL('../../',import.meta.url)}))
const requests=[]
globalThis.fetch=async(path,opts)=>{
 requests.push(path)
 assert.equal(opts.headers['X-CSRF-Token'],'temporary')
 const result=fromPython(JSON.parse(opts.body))
 return Response.json(result,{status:result.error?400:200})
}
const guard={current:null}
const q=selector=>document.querySelector(selector)
const root=createRoot(q('main'))
const label=name=>[...document.querySelectorAll('label')].find(l=>l.textContent.startsWith(name))?.querySelector('input,textarea,select')
const button=name=>[...document.querySelectorAll('button')].find(b=>b.getAttribute('aria-label')===name||b.textContent.trim()===name)
const click=name=>act(async()=>{
 const b=typeof name==='string'?button(name):name
 assert.ok(b,name+' '+q('[role=alert]')?.textContent)
 b.click();await wait(15)
})
const fill=(el,value)=>act(async()=>{
 const input=typeof el==='string'?label(el):el
 Object.getOwnPropertyDescriptor(Object.getPrototypeOf(input),'value').set.call(input,value)
 input.dispatchEvent(new Event(input.tagName==='SELECT'?'change':'input',{bubbles:true}))
})
const file=(text,name='样本.txt')=>new w.File([text],name,{type:'text/plain'})
const attach=(...files)=>act(async()=>{
 const picker=q('dialog input[type=file]')
 Object.defineProperty(picker,'files',{value:files,configurable:true})
 picker.dispatchEvent(new Event('change',{bubbles:true}))
})
try{
 await act(async()=>root.render(h(Archive,{guard,initial:{order:'SO-12',party:'样本客户',invoice:'F-1'}})))
 await click('新增资料')
 assert.equal(label('订单号').value,'SO-12')
 assert.equal(label('发票号').value,'F-1')
 assert.equal(label('客户 / 供应商').value,'样本客户')
 await fill('资料名称','销售回单')
 await fill('分类','回款凭证')
 await fill('订单号','SO-12，SO-123,SO-12')
 assert.equal(guard.current(),false)
 await click('保存为待补')
 assert.match(q('dialog').textContent,/SO-12、SO-123/)
 await click('补充附件')
 await attach(file('原文 <script>'))
 await click('保存资料')
 await click('预览 V1')
 assert.equal(q('.la-preview pre').textContent,'原文 <script>')
 await click('返回详情')
 await click('编辑资料')
 await attach(file('第二版本','更新.txt'))
 await click('保存资料')
 assert.match(q('.la-history').textContent,/上传原件|更新原件/)
 await click('预览 V1')
 assert.equal(q('.la-preview pre').textContent,'原文 <script>')
 await click('返回详情')
 await click('预览 V2')
 assert.equal(q('.la-preview pre').textContent,'第二版本')
 await click('返回详情')
 await click('归档')
 await click('已归档 1')
 await click(q('.la-item'))
 await click('还原')
 await click('全部资料 1')
 await fill(q('input[type=search]'),'样本客户 so-123')
 assert.match(q('.la-refs').textContent,/SO-123 等/)
 await fill(q('input[type=search]'),'F-1')
 assert.match(q('.la-refs').textContent,/F-1 等/)
 await click('清除筛选')
 await act(async()=>{
  const ev=new Event('drop',{bubbles:true,cancelable:true})
  Object.defineProperty(ev,'dataTransfer',{value:{files:[file('合同 A','新合同.txt'),file('合同 B','合同补充.txt')]}})
  q('.la-page').dispatchEvent(ev)
 })
 assert.equal(label('订单号').value,'')
 assert.equal(label('客户 / 供应商').value,'')
 await fill('订单号','SO-12')
 await fill('分类','合同')
 await click('保存 2 份')
 for(let i=0;i<50&&q('dialog');i++)await act(async()=>{await wait(20)})
 assert.equal(document.querySelectorAll('.la-item').length,3)
 await fill(q('input[type=search]'),'新合同 SO-12')
 assert.equal(document.querySelectorAll('.la-item').length,1)
 assert.match(q('.la-item').textContent,/新合同/)
 await fill(q('select[aria-label="按分类筛选"]'),'回款凭证')
 assert.equal(q('.la-item'),null)
 await click('清除筛选')
 await click('新增资料')
 const book=execFileSync('python3',['-B','-c',`import jobs,sys;sys.stdout.buffer.write(jobs.xlsx(['订单','金额'],[['SO-12','120.50']]))`],{cwd:new URL('../../',import.meta.url)})
 await attach(file(book,'工作表.xlsx'),file('文件头损坏','错误.pdf'))
 await click('保存 2 份')
 for(let i=0;i<50&&!q('dialog [role=alert]');i++)await act(async()=>{await wait(20)})
 assert.match(q('dialog [role=alert]').textContent,/已保存 1 份/)
 assert.equal(q('.la-files li span').textContent,'错误.pdf')
 await click('移除 错误.pdf')
 await attach(file('正确的文件','正确.txt'))
 await click('保存资料')
 for(let i=0;i<50&&q('dialog');i++)await act(async()=>{await wait(20)})
 assert.equal(document.querySelectorAll('.la-item').length,5)
 await fill(q('input[type=search]'),'工作表')
 assert.equal(document.querySelectorAll('.la-item').length,1)
 await click(q('.la-item'))
 await click('预览 V1')
 assert.match(q('.la-preview table').textContent,/SO-12.*120.50/)
 assert.ok(requests.length>10&&requests.every(path=>path==='/api/local-archive'))
 assert.equal(w.localStorage.length+w.sessionStorage.length,0)
 console.log('通过 · 本机资料空间真实 SQLite、待补、订单与票号、补件、旧版预览、归档/还原、拖入多文件、组合搜索、部分失败重试、Excel 预览，无外部请求')
}finally{
 await act(async()=>root.unmount())
 w.close()
 rmSync(dir,{recursive:true,force:true})
}
