import assert from 'node:assert/strict'
import test from 'node:test'
import {readFileSync} from 'node:fs'
import {createRequire} from 'node:module'
import {transformSync} from 'esbuild'
import {rankClients} from '../src/assistantAds.js'

const source=readFileSync(new URL('../src/AssistantAds.jsx',import.meta.url),'utf8')
const code=transformSync(source,{loader:'jsx',format:'cjs'}).code
const mod={exports:{}},req=createRequire(import.meta.url)
new Function('module','require',code)(mod,k=>k==='react'?req(k):{})
const {adExcelQuery}=mod.exports

function group(id,full,now,customer='34'){
 const account={id,name:'测试账户',cost:full,client:{id:customer,name:'测试公司'}}
 const detail={company_id:customer,total_cents:full,standard_cents:2000,promotion_cents:full+2000,
   grant_cents:1000,non_grant_cents:full-1000,standard_grant_cents:100,standard_non_grant_cents:1900}
 const index=new Map([[id,{account_id:id,company_id:customer,[now?'today':'latest']:detail}]])
 return rankClients([account],index,now,{limit:10,cents:null}).ranked[0]
}
const query={day:'2026-12-14',limit:10,cents:null,customer:'',compare:true}
test('客户广告排行与 Python 同一份校验数据，上周按当日归属，替换账户即失效',async()=>{
 const previous=group('12',5000,false)
 const week=new Map([[previous.id,previous]])
 const payload=await adExcelQuery(query,true,1,[group('11',10000,true)],week)
 assert.deepEqual(payload,{...query,batch:'ad_excel',proof:'42ab4874521cf2a2ab3de969673402e7ab8fe7c2b6aa3893974dc9a6b06b44ae'})
 assert.notEqual((await adExcelQuery(query,true,1,[group('13',10000,true)],week)).proof,payload.proof)
 assert.notEqual((await adExcelQuery(query,true,1,[group('11',10000,true)],new Map())).proof,payload.proof)
})
test('前百客户仍只发送筛选条件和摘要，不上传明细',async()=>{
 const ranked=Array.from({length:100},(_,i)=>group(String(i+1),10000,true,String(100+i)))
 const payload=await adExcelQuery({...query,limit:100},true,100,ranked,new Map())
 assert.ok(JSON.stringify(payload).length<4096)
 assert.doesNotMatch(JSON.stringify(payload),/测试公司|测试账户/)
})
