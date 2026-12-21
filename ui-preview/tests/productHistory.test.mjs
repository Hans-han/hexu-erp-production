import assert from 'node:assert/strict'
import {createRequire} from 'node:module'
import test from 'node:test'
import {fileURLToPath} from 'node:url'
import {build} from 'esbuild'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'

const bundle=await build({
  entryPoints:[fileURLToPath(new URL('../src/ProductLibrary.jsx',import.meta.url))],
  platform:'node',format:'cjs',bundle:true,write:false,
  external:['react','react-dom'],loader:{'.css':'empty'}
})
const mod={exports:{}}
new Function('module','exports','require',bundle.outputFiles[0].text)(mod,mod.exports,createRequire(import.meta.url))
const {sourceGroups,Sources}=mod.exports
const first={id:1,root_id:1,version:1,kind:'pptx',size:60,digest:'aaaa',title:'物料.pptx',
  created:'2026-12-20T10:24:00',content:'旧规格'}
const next={...first,id:2,version:2,size:61,digest:'bbbb',content:'新规格',actor:'审核员'}
const copy={...first,id:3,root_id:3}
const image={...first,id:4,root_id:4,kind:'image',title:'图片.png',deck_id:1,content:''}
const html=edit=>renderToStaticMarkup(React.createElement(Sources,{edit,sources:[image,next,copy,first]}))

test('同名文件按来源独立分组，按版本显示当前件及原件',()=>{
  const rows=[first,copy,next]
  assert.deepEqual(sourceGroups(rows).map(group=>group.map(r=>r.id)),[[2,1],[3]])
  assert.equal(rows[0],first)
  const out=html(true)
  for(const label of ['新增版本','恢复 V1','对比历史版本','下载 V1 原件','下载 V2 原件','新规格','旧规格',
    '差异项 · 正文、文件内容','审核员','提取自 物料.pptx · V1 · #1'])assert.ok(out.includes(label),label)
})
test('财务只读用户可对比及下载历史资料，不能更新或恢复',()=>{
  const out=html(false)
  assert.doesNotMatch(out,/新增版本|保存资料|恢复 V1/)
  assert.match(out,/对比历史版本/)
  assert.match(out,/下载 V1 原件/)
  assert.match(out,/下载 V2 原件/)
})
