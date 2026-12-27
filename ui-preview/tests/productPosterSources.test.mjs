import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import test from 'node:test'
import {fileURLToPath} from 'node:url'
import {build} from 'esbuild'
import React, {act} from 'react'
import {JSDOM} from 'jsdom'

const dom=new JSDOM('<div id="app"></div>',{url:'https://erp.example.test/'})
globalThis.window=dom.window
globalThis.document=dom.window.document
globalThis.IS_REACT_ACT_ENVIRONMENT=true
const {createRoot}=await import('react-dom/client')
const bundle=await build({
  stdin:{contents:"export {posterExcerpt,Posters} from './ProductLibrary.jsx'; export {bindSession} from './liveApi.js'",resolveDir:fileURLToPath(new URL('../src/',import.meta.url))},
  platform:'node',format:'cjs',bundle:true,write:false,
  external:['react','react-dom'],loader:{'.css':'empty'}
})
const mod={exports:{}}
new Function('module','exports','require',bundle.outputFiles[0].text)(mod,mod.exports,createRequire(import.meta.url))
const {posterExcerpt,Posters,bindSession}=mod.exports
bindSession('synthetic-test-session')
const deck={id:11,root_id:10,version:2,kind:'pptx',title:'品牌提供的演示文稿',content:'第 1 页\n参考文案\n'+ '页'.repeat(171)}
const oldDeck={...deck,id:10,version:1,content:'旧规格'}
const link={id:20,root_id:20,version:1,kind:'link',title:'品牌网页',content:'带独立来源的网页摘录'}
const blankLink={...link,id:21,root_id:21,title:'仅链接',content:''}
const deckImage={id:12,root_id:12,version:1,kind:'image',title:'新版品牌图',deck_id:11}
const oldImage={...deckImage,id:13,root_id:13,title:'旧版品牌图',deck_id:10}
const linkImage={...deckImage,id:22,root_id:22,title:'网页配图',deck_id:null,page_id:20}
const detail={product:{sku:'SKU-01',brand:'品牌甲',name:'样品'},sources:[deck,oldDeck,link,blankLink,deckImage,oldImage,linkImage],drafts:[]}

function byLabel(container,text,tag){
  return Array.from(container.querySelectorAll('label')).find(e=>e.firstChild?.textContent===text)?.querySelector(tag)
}
function btn(container,text){return Array.from(container.querySelectorAll('button')).find(e=>e.textContent===text)}
async function click(el){await act(async()=>el.click())}
async function select(el,value){await act(async()=>{el.value=value;el.dispatchEvent(new dom.window.Event('change',{bubbles:true}))})}

test('过长正文不截断、选区按原文录入、兼容网页换行',()=>{
  assert.ok(posterExcerpt(deck.content,0,0).error)
  assert.deepEqual(posterExcerpt(deck.content,6,10),{excerpt:'参考文案'})
  assert.deepEqual(posterExcerpt('甲\r\n乙',2,3),{excerpt:'乙'})
  assert.ok(posterExcerpt(' ',0,0).error)
})

test('在商品海报明确选择 PPT 或网页原文，绑定准确版本，仅预览后可存草稿',async()=>{
  const fields=[]
  const output=[]
  const originalFetch=globalThis.fetch
  globalThis.fetch=async(p)=>{
    assert.equal(p,'/api/products/asset?id=12')
    return new Response(JSON.stringify({mime:'image/png',base64:'AA==',filename:'brand.png'}),{
      headers:{'Content-Type':'application/json'}
    })
  }
  globalThis.createImageBitmap=async()=>({width:100,height:100})
  dom.window.HTMLCanvasElement.prototype.getContext=()=>({
    measureText:t=>({width:t.length*24}),fillRect(){},beginPath(){},moveTo(){},lineTo(){},stroke(){},drawImage(){},
    fillText:t=>output.push(t)
  })
  dom.window.HTMLCanvasElement.prototype.toDataURL=()=> 'data:image/png;base64,AA=='
  const app=document.getElementById('app')
  const root=createRoot(app)
  let changed=0
  try{
    await act(async()=>root.render(React.createElement(Posters,{
      detail,edit:true,busy:false,onDraftChange:()=>changed++,save:(kind,make)=>fields.push({kind,...make()})
    })))
    const source=byLabel(app,'引用资料','select'), image=byLabel(app,'商品图','select'), copy=byLabel(app,'宣传文案','textarea')
    assert.equal(source.querySelector('option[value="10"]'),null)
    await select(source,'11')
    assert.equal(copy.value,'')
    assert.equal(image.querySelector('optgroup[label="该资料附带的图"] option').value,'12')
    assert.equal([...image.options].find(o=>o.value==='13')?.parentElement.label,'其他商品图',image.outerHTML)
    await click(btn(app,'把所选原文填入文案'))
    assert.match(app.querySelector('[role="alert"]').textContent,/160 字以内/)
    const raw=byLabel(app,'资料原文','textarea')
    raw.setSelectionRange(6,10)
    await click(btn(app,'把所选原文填入文案'))
    assert.equal(copy.value,'参考文案')
    assert.equal(btn(app,'保存为新版本').disabled,true)
    await select(image,'12')
    await click(btn(app,'生成预览'))
    assert.ok(output.includes('参考文案'),JSON.stringify({output,alert:app.querySelector('[role=alert]')?.textContent}))
    assert.ok(app.querySelector('img[alt="商品海报预览"]'))
    await click(btn(app,'保存为新版本'))
    assert.deepEqual(fields,[{kind:'drafts',title:'样品',copy:'参考文案',theme:'forest',layout:'editorial',image_id:'12',source_id:'11'}])
    await select(source,'21')
    assert.match(app.textContent,/此链接尚无正文摘录/)
    assert.equal(copy.value,'参考文案')
    assert.equal(btn(app,'保存为新版本').disabled,true)
    await click(btn(app,'生成预览'))
    assert.match(app.querySelector('[role="alert"]').textContent,/上一份资料的摘录/)
    await select(source,'20')
    assert.equal(image.querySelector('optgroup[label="该资料附带的图"] option').value,'22')
    await click(btn(app,'用所选原文替换文案'))
    assert.equal(copy.value,'带独立来源的网页摘录')
    assert.ok(changed>=5)
    await act(async()=>root.render(React.createElement(Posters,{detail,edit:false,busy:false})))
    assert.equal(byLabel(app,'引用资料','select'),undefined)
    assert.equal(btn(app,'保存为新版本'),undefined)
  }finally{
    await act(async()=>root.unmount())
    globalThis.fetch=originalFetch
    delete globalThis.createImageBitmap
  }
})
