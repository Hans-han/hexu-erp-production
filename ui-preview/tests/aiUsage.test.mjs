import test from 'node:test'
import assert from 'node:assert/strict'
import {build} from 'esbuild'
import {createRequire} from 'node:module'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import {fileURLToPath} from 'node:url'

test('个人用量、未知用量与管理员周额度权限分开显示',async()=>{
 const result=await build({entryPoints:[fileURLToPath(new URL('../src/AIUsage.jsx',import.meta.url))],
    platform:'node',format:'cjs',bundle:true,write:false,external:['react','react-dom'],loader:{'.css':'empty'}})
 const mod={exports:{}}
 new Function('module','exports','require',result.outputFiles[0].text)(mod,mod.exports,createRequire(import.meta.url))
 const member={user_id:1,name:'财务',total:821,calls:2,inputs:730,outputs:91,unknown:1,pending:0,remaining:0,budget:800,revision:1,
   details:[{provider:'deepseek',purpose:'names',calls:2,total:821}]}
 const markup=(admin,extra={})=>renderToStaticMarkup(React.createElement(mod.exports.UsagePanel,
   {report:{admin,me:1,week:'2026-12-21',renew:'2026-12-28',members:[member],...extra}}))
 assert.match(markup(false),/821 Token 已记录/)
 assert.match(markup(false),/品名校对/)
 assert.match(markup(false),/无有效用量回执/)
 assert.doesNotMatch(markup(false),/保存周额度/)
 assert.match(markup(true),/保存周额度/)
 Object.assign(member,{deepseek_tokens:821,deepseek_calls:2,unpriced:1,priced:0,estimate:null})
 const extra={model:'deepseek-flash',prices:{output:null}}
 assert.match(markup(false,extra),/费率未设置/)
 assert.doesNotMatch(markup(false,extra),/¥0/)
 Object.assign(member,{estimate:'0.00315',unpriced:0,priced:1})
 assert.match(markup(false,extra),/¥0\.00315/)
})
