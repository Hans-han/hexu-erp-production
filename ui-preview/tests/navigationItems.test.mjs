import assert from 'node:assert/strict'
import test from 'node:test'
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
import {transformSync} from 'esbuild'
import {JSDOM} from 'jsdom'
import React,{act} from 'react'
import * as navigation from '../src/navigationItems.js'
import * as access from '../src/moduleAccess.js'
import * as modules from '../src/localModules.js'
import * as deskLabels from '../src/deskLabels.js'
import * as archive from '../src/localArchiveApi.js'
import * as choice from '../src/searchChoice.js'

test('桌面保留五个业务槽、手机四个，次级入口可明确选中且不增加权限',()=>{
  const ids=['home','ads','trade','finance','orders','my_clients','my_products','collection','calibration','staff','sales_follow']
  const menu=ids.map(id=>({id,label:id}))
  const keys=(scope,id,role='admin',limit=5)=>navigation.railItems(scope,id,role,limit).map(item=>item.id)
  assert.deepEqual(keys(menu,'home'),['home','ads','trade','finance','calibration'])
  assert.deepEqual(keys(menu,'staff'),['home','ads','trade','finance','staff'])
  assert.deepEqual(keys(menu,'staff','admin',4),['home','ads','trade','staff'])
  const sales=menu.filter(item=>!['ads','staff','trade','finance','calibration'].includes(item.id))
  assert.deepEqual(keys(sales,'staff','sales'),['home','orders','my_clients','sales_follow','collection'])
  assert.deepEqual(keys(sales,'my_products','sales',4),['home','orders','my_clients','my_products'])
  assert.deepEqual(keys(menu.slice(0,2),'staff','operations'),['home','ads'])
  assert.equal(navigation.mobileLabel(menu[1]),'广告')
})

// Run the actual Finder with only data reads stubbed. No browser or server.
function loadFinder(){
  const source=readFileSync(new URL('../src/LiveApp.jsx',import.meta.url),'utf8')+'\nexport {Finder}'
  const {code}=transformSync(source,{loader:'jsx',format:'cjs'})
  const mod={exports:{}}
  const empty=()=>null
  const mocks={'./navigationItems.js':navigation,'./moduleAccess.js':access,'./localModules.js':modules,
    './deskLabels.js':deskLabels,'./localArchiveApi.js':archive,'./searchChoice.js':choice,
    './ui.jsx':{Modal:({children})=>children,Close:empty},'./liveModel.js':{clients:[],accountList:[]},
    './liveApi.js':{useRead:path=>{assert.equal(path,'');return {}}}}
  const local=createRequire(import.meta.url)
  new Function('module','require',code)(mod,key=>key.startsWith('.')?mocks[key]||{}:local(key))
  return mod.exports.Finder
}

test('更多功能与全局搜索共享目录，角色隔离、隐藏模块、二次点击及栏目切换',async()=>{
  const Finder=loadFinder()
  const dom=new JSDOM('<main></main>',{url:'http://127.0.0.1/',pretendToBeVisual:true})
  const before={window:globalThis.window,document:globalThis.document,location:globalThis.location,IS_REACT_ACT_ENVIRONMENT:globalThis.IS_REACT_ACT_ENVIRONMENT}
  Object.assign(globalThis,{window:dom.window,document:dom.window.document,location:dom.window.location,IS_REACT_ACT_ENVIRONMENT:true})
  dom.window.HTMLElement.prototype.scrollIntoView=()=>{}
  const query=s=>dom.window.document.querySelector(s)
  const {createRoot}=await import('react-dom/client')
  const root=createRoot(query('main'))
  const admin={role:'admin',username:'localadmin',agent_feed:true,localContext:'acceptance',localArchive:'private',
    desk_access:['/api/collection-desk','/api/sales-desk','/api/ad-monitor'],desk_writes:['/api/sales-desk']}
  const sales={...admin,role:'sales',agent_feed:false,modules:['sales','materials','my_clients','crosscheck','my_products','sales_follow','performance','collection']}
  const ad={...admin,role:'operations',modules:['ads'],ad_scoped:true}
  let route,panel
  const render=(source,tools=true)=>{
    const session=access.workspaceSession(source)
    return act(async()=>root.render(React.createElement(Finder,{key:session.role+tools,tools,session,
      stock:{},close:()=>{},showPanel:key=>{panel=key},go:r=>{route=r},adAccess:session.agent_feed,hidden:['dispatch']})))
  }
  const button=name=>[...document.querySelectorAll('button')].find(b=>b.textContent===name)
  const click=name=>act(async()=>{assert.ok(button(name),name);button(name).click()})
  try{
    await render(admin)
    for(const name of ['全部模块','统计','销售与运营','账号管理','飞书日报','订单校对','批量开票','资料空间','素材明细','校准维护'])assert.ok(button(name),name)
    assert.equal(button('自发货管理'),undefined)
    await click('统计')
    assert.equal(panel,'analytics')
    await click('批量开票')
    assert.deepEqual(route,{desk:'sales-desk',initial:'bulk'})
    await render(sales)
    for(const name of ['订单校对','客户跟进','产品管理','资料空间','客户档案','销售业绩'])assert.ok(button(name),name)
    for(const name of ['账号管理','批量开票','校准维护','订单核价','素材明细','统计','销售报价单','复购提醒'])assert.equal(button(name),undefined,name)
    await click('订单校对')
    assert.equal(route.page,'crosscheck')
    await render(ad,false)
    await click('功能')
    assert.ok(query('.hx-catalog'))
    assert.ok(button('投放账户'))
    for(const name of ['客户档案','账号管理','校准维护','订单校对','资料空间','批量开票','素材明细','财务总览'])assert.equal(button(name),undefined,name)
    await click('投放账户')
    assert.deepEqual(route,{page:'ads',view:'accounts'})
  }finally{
    await act(async()=>root.unmount())
    dom.window.close()
    Object.assign(globalThis,before)
  }
})
