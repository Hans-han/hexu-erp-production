import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {transform} from 'esbuild'
import React from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
import * as access from '../src/moduleAccess.js'
import {deskLabels} from '../src/deskLabels.js'
import {canCheckStock,canCheckSales} from '../src/stockEvidence.js'

const desks=['/api/sales-desk','/api/collection-desk']
const shared={username:'preview',role:'admin',unified_admin:true,desk_access:desks,desk_writes:desks}
test('统一模式下共享账号与个人管理员可见相同的销售、核销和库存入口',()=>{
  for(const session of [shared,{...shared,username:'staff'}]){
    assert.equal(access.unifiedAdmin(session),true)
    assert.equal(access.restrictedPreview(session),false)
    assert.equal(access.canUseFinance(session),true)
    assert.deepEqual(deskLabels(session),{sales:'销售对账与开票',collection:'应收催收与核销'})
    assert.ok(canCheckStock(session)&&canCheckSales(session))
  }
})
test('需服务端明确返回统一管理员身份，保留原共享限制和模块、读写权限',()=>{
  for(const change of [{unified_admin:undefined},{unified_admin:false},{unified_admin:'true'},
      {role:'viewer'},{role:'customer'},{ai_reader:true},{ad_scoped:true}]){
    const session={...shared,username:'PREVIEW',...change}
    assert.equal(access.unifiedAdmin(session),false)
    assert.equal(access.restrictedPreview(session),true)
    assert.deepEqual(deskLabels(session),{sales:'查销售单与试算',collection:'查看应收池'})
    assert.equal(canCheckStock(session),false)
  }
  const stock=access.workspaceSession({...shared,modules:['trade']})
  assert.equal(access.canUseFinance(stock),false)
  assert.equal(canCheckSales(stock),false)
  assert.equal(canCheckSales({...shared,desk_writes:[]}),false)
})

// Exercise real form copy without a browser, a portal or a live API.
async function component(name,deps={}){
  const src=readFileSync(new URL('../src/'+name+'.jsx',import.meta.url),'utf8')
  const {code}=await transform(src,{format:'cjs',loader:'jsx'})
  const module={exports:{}}
  const plain=({children})=>children
  const imports={react:React,'./moduleAccess.js':access,'./staffAdmin.css':{},
    './ui.jsx':{Tag:plain,Button:plain,Drawer:plain},'./FeishuReports.jsx':{StaffReportCheck:plain},...deps}
  new Function('module','exports','require',code)(module,module.exports,key=>imports[key])
  return module.exports
}
const render=(component,props)=>renderToStaticMarkup(React.createElement(component,props)).replace(/<[^>]+>/g,' ')
test('员工列表区分已生效权限和原岗位，停用、外部客户和广告限定账号例外',async()=>{
  const rows=[
    {name:'preview',role:'viewer',enabled:1,unified_admin:true},
    {name:'sales',role:'operations',enabled:1,unified_admin:true,modules:['sales'],available_modules:['sales']},
    {name:'limited',role:'viewer',enabled:1,ad_scoped:true},
    {name:'offline',role:'viewer',enabled:0},
    {name:'external',role:'customer',enabled:1}
  ].map((r,user_id)=>({...r,user_id}))
  const {default:Admin}=await component('StaffAdmin',{'./liveApi.js':{useRead:()=>({data:{rows}})}})
  const page=render(Admin,{session:shared})
  assert.match(page,/preview\s*管理员\s*已启用/)
  assert.match(page,/sales\s*管理员\s*已启用\s*统一权限 · 原岗位 运营/)
  assert.match(page,/limited\s*限定广告范围/)
  assert.match(page,/offline\s*内部只读\s*已停用/)
  assert.match(page,/external\s*外部客户/)
  assert.doesNotMatch(page,/不能认领、核价|自定义模块|模块权限/)
  assert.match(page,/新建员工/)
  assert.equal(render(Admin,{session:{...shared,ad_scoped:true}}),'')
  assert.equal(render(Admin,{session:{...shared,role:'viewer'}}),'')
})
test('解除广告范围时提示将授予管理员权限，普通模式保持原提示',async()=>{
  const member={name:'ads',user_id:1,role:'viewer',ad_scoped:true}
  const data={users:[{id:1,username:'ads',role:'viewer',restricted:true,grants:[],history:[]}],accounts:[]}
  const {default:Scope}=await component('StaffAdScope',{'./liveApi.js':{useRead:()=>({data})}})
  assert.match(render(Scope,{member,unified:true}),/解除限定，授予全部管理员权限/)
  assert.match(render(Scope,{member}),/解除限定，恢复原岗位全部权限/)
})
