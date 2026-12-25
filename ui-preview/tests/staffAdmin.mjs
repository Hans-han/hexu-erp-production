// Offline compact UI checks. No production account, remote host or stored passwords.
import assert from 'node:assert/strict'
import {after,before,test} from 'node:test'
import {existsSync} from 'node:fs'
import {build} from 'esbuild'
import {chromium} from 'playwright-core'

let browser,js,css
const host='https://erp.invalid'
const button=(root,name)=>root.getByRole('button',{name,exact:true})
const account=(root,name)=>root.getByRole('article',{name,exact:true})

before(async()=>{
  const b=await build({bundle:true,write:false,format:'iife',outdir:'test-output',
    define:{'process.env.NODE_ENV':'"production"'},
    stdin:{loader:'jsx',resolveDir:process.cwd(),contents:[
      "import React from 'react';import {createRoot} from 'react-dom/client'",
      "import {bindSession} from './src/liveApi.js';import './src/styles.css'",
      "import Staff from './src/StaffAdmin.jsx';import Pool from './src/CollectionDesk.jsx'",
      "bindSession('test-token');const props={session:window.session,close:()=>{}}",
      "createRoot(document.querySelector('main')).render(window.pool?<Pool {...props}/>:<Staff {...props}/>)"
    ].join('\n')}})
  js=b.outputFiles.find(f=>f.path.endsWith('.js')).text
  css=b.outputFiles.find(f=>f.path.endsWith('.css')).text
  const mac='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
  browser=await chromium.launch({executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH||
    (!process.env.CI&&existsSync(mac)?mac:undefined)})
})
after(async()=>browser?.close())

async function setup(t,{width=375,role='admin',pool=false,conflict=false,unified=false}={}){
  const p=await browser.newPage({viewport:{width,height:720},locale:'zh-CN',serviceWorkers:'block'})
  p.setDefaultTimeout(3000)
  const errors=[],calls=[]
  p.on('pageerror',e=>errors.push(e.message))
  t.after(async()=>{
    const fit=await p.evaluate(()=>[...document.querySelectorAll('.drawer-body,article,fieldset')]
       .every(n=>n.scrollWidth<=n.clientWidth+1))
    await p.close()
    assert.ok(fit,'horizontal overflow')
    assert.deepEqual(errors,[])
  })
  const rows=[{user_id:1,name:'主管',enabled:1,role:'admin'},
    {user_id:2,name:'preview',enabled:1,role:'viewer',reserved:true},
    {user_id:3,name:'wang',display_name:'王一',role:'operations',enabled:1,version:'v1'}]
  if(unified){
    for(const row of rows)row.unified_admin=true
    rows[2].modules=['sales']
  }
  const queue={access:{sales:true,finance:true},today:'2026-12-18',counts:{all:1},tags:[],source:{state:'ready'},
    rows:[{item:'T1',version:'x',bill:'测1',client:'甲',active:true,can_tag:true,principal:9000,balance:9000,
      received:0,owner:null,tags:[],origin:'ERP'}],clients:['甲'],brands:[],groups:[],total:1,assignees:unified?[{...rows[2],id:3,role:'admin'},{...rows[1],id:2,role:'admin'}]:[{...rows[2],id:3}]}
  await p.route('**/*',async route=>{
    const r=route.request(),path=new URL(r.url()).pathname
    if(r.url()===host+'/')return route.fulfill({contentType:'text/html',body:'<!doctype html><meta charset=utf-8><main></main>'})
    if(r.headers()['x-csrf-token']!=='test-token')errors.push('CSRF missing')
    if(!r.url().startsWith(host+'/api/')){errors.push('unexpected host');return route.abort()}
    if(r.method()==='GET')return route.fulfill({json:pool?queue:{rows}})
    const req=r.postDataJSON()
    calls.push({path,req})
    if(conflict)return route.fulfill({status:409,json:{error:'版本已变化'}})
    if(path==='/api/collection-desk'){
      queue.rows[0].owner=req.assignee
      queue.rows[0].version='y'
      return route.fulfill({json:{ok:true,message:'已成功分配'}})
    }
    const row=rows.find(x=>x.name===req.username)
    if(req.operation==='create'){
      rows.push({user_id:4,name:req.username,display_name:req.display_name,role:req.role,enabled:true,version:'v1'})
    }else{
      if(row.version!==req.expected_version)errors.push('stale write')
      row.version+='x'
      for(const k of ['enabled','role','display_name'])if(k in req)row[k]=req[k]
    }
    return route.fulfill({json:{ok:true}})
  })
  await p.goto(host)
  await p.evaluate(({pool,role,unified})=>{
    window.pool=pool
    window.session={username:'主管',role,unified_admin:unified,desk_writes:['/api/collection-desk'],desk_access:['/api/collection-desk']}
  },{pool,role,unified})
  await p.addStyleTag({content:css})
  await p.addScriptTag({content:js})
  return {p,calls}
}
test('管理员可新建员工、分配岗位、重置密码、启停并回查，不能编辑共享账号',async t=>{
  const {p,calls}=await setup(t,{width:320})
  await account(p,'preview').waitFor()
  for(const name of ['主管','preview'])assert.equal(await account(p,name).getByRole('button').count(),0)
  await button(p,'新建员工').click()
  assert.equal(await p.getByLabel('岗位',{exact:true}).inputValue(),'viewer')
  await p.getByLabel('登录名',{exact:true}).fill('sales')
  await p.getByLabel('姓名或显示名').fill('销售甲')
  await p.getByLabel('岗位',{exact:true}).selectOption('operations')
  await p.getByLabel('初始密码').fill('not-a-real-account')
  await p.getByLabel('确认密码').fill('mismatched-value')
  await button(p,'创建账号').click()
  await p.getByRole('alert').waitFor()
  assert.equal(calls.length,0)
  await p.getByLabel('确认密码').fill('not-a-real-account')
  await button(p,'创建账号').click()
  const employee=account(p,'sales')
  await button(employee,'姓名与岗位').click()
  await p.getByLabel('岗位',{exact:true}).selectOption('finance')
  await p.getByLabel('姓名或显示名').fill('财务乙')
  await p.getByRole('checkbox').check()
  await button(p,'保存修改').click()
  await employee.getByText('财务乙').waitFor()
  await button(employee,'重置密码').click()
  await p.getByLabel('新密码').fill('another-test-value')
  await p.getByLabel('确认密码').fill('another-test-value')
  await p.getByRole('checkbox').check()
  await button(p,'确认重置密码').click()
  for(const action of ['停用账号','启用账号']){
    await button(employee,action).click()
    await p.getByRole('checkbox').check()
    await button(p,'确认'+action).click()
  }
  await employee.getByText('已启用').waitFor()
  assert.deepEqual(calls.map(c=>c.path),['/api/staff/credentials','/api/staff','/api/staff/credentials','/api/staff/status','/api/staff/status'])
  assert.equal(calls[0].req.role,'operations')
  assert.equal(calls[1].req.role,'finance')
  assert.equal(calls[2].req.operation,'reset')
  assert.equal(calls[3].req.enabled,false)
  assert.equal(calls[4].req.enabled,true)
  assert.ok(!calls.some(c=>'repeat' in c.req))
})
test('旧版本仅提示返回刷新，无自动重试',async t=>{
  const {p,calls}=await setup(t,{width:1080,conflict:true})
  await button(account(p,'wang'),'停用账号').click()
  await p.getByRole('checkbox').check()
  await button(p,'确认停用账号').click()
  await p.getByRole('alert').waitFor()
  assert.equal(calls.length,1)
  await button(p,'返回列表').click()
  await account(p,'wang').getByText('已启用').waitFor()
})
test('非管理员不显示员工管理',async t=>{
  const {p,calls}=await setup(t,{role:'operations'})
  assert.equal(await p.getByRole('dialog').count(),0)
  assert.equal(calls.length,0)
})
test('应收池选择具体员工，分配后回查',async t=>{
  const {p,calls}=await setup(t,{pool:true})
  await button(p,'分配负责人').click()
  await p.getByLabel('新负责人').selectOption('wang')
  await p.getByLabel('分配原因').fill('轮班')
  await p.getByRole('checkbox').check()
  await button(p,'确认提交').click()
  await p.getByText('wang',{exact:true}).waitFor()
  assert.deepEqual(calls[0].req,{assignee:'wang',note:'轮班',confirmed:true,item:'T1',version:'x',action:'assign'})
})

test('统一管理员模式显示生效人数，避免修改到不兼容的预设岗位',async t=>{
  const {p,calls}=await setup(t,{unified:true})
  await p.getByText('已获管理员权限 3 个 · 共 3 个账号').waitFor()
  await button(account(p,'wang'),'姓名与预设岗位').click()
  await p.getByLabel('岗位',{exact:true}).selectOption('viewer')
  await p.getByText(/预设岗位与已有自定义模块不兼容/).waitFor()
  assert.equal(await button(p,'保存修改').isEnabled(),false)
  await p.getByLabel('岗位',{exact:true}).selectOption('finance')
  assert.equal(await button(p,'保存修改').isEnabled(),true)
  assert.equal(calls.length,0)
})
test('统一权限时应收分配使用实际管理员标签',async t=>{
  const {p}=await setup(t,{pool:true,unified:true})
  await button(p,'分配负责人').click()
  const choice=p.getByLabel('新负责人').locator('option[value="wang"]')
  assert.match(await choice.textContent(),/王一 · wang（管理员）/)
  assert.match(await p.getByLabel('新负责人').locator('option[value="preview"]').textContent(),/preview（管理员 · 共享账号）/)
})
