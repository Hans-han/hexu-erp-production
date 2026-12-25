import test from 'node:test'
import assert from 'node:assert/strict'
import {pageFromHash,pageURL,pageOwner,isWorkspacePage} from '../src/workspacePages.js'
import {canVisit,workspaceSession} from '../src/moduleAccess.js'

test('页面地址只保留模块名，搜索条件、订单和账号仅存内存',()=>{
 for(const key of ['staff','helper','feishu','model','settings','feishu-setup','names','contracts','products']){
  const url=pageURL({page:key,q:'样例公司',account:'example',work:{order:1234}})
  assert.equal(pageFromHash(url.slice(1)),key)
  assert.match(url,/^\/#[-a-z]+$/)
  assert.equal(isWorkspacePage(key),key!=='names')
 }
 assert.equal(pageURL({page:'desk',work:{name:'sales-desk',order:123}}),'/')
 assert.equal(pageFromHash('#staff?x=1'),undefined)
 assert.equal(pageFromHash('#toString'),undefined)
 assert.equal(isWorkspacePage('constructor'),false)
})
test('业务子页选中所属的主入口',()=>{
 for(const [name,parent] of [['sales-desk','trade'],['collection-desk','finance'],['ad-monitor','ads']]){
  assert.equal(pageOwner({page:'desk',work:{name}}),parent)
 }
 for(const [page,parent] of Object.entries({products:'trade',contracts:'settings','feishu-setup':'settings',model:'helper',feishu:'feishu',staff:'staff'})){
  assert.equal(pageOwner({page}),parent)
 }
})
test('侧栏和直达链接均按登录后可用模块判断',()=>{
 const available=workspaceSession({role:'operations',modules:['sales','trade','feishu'],agent_feed:true,
   desk_access:['/api/sales-desk','/api/collection-desk','/api/ad-monitor'],can_manage_contracts:true})
 for(const page of ['staff','helper','model','contracts','names'])assert.equal(canVisit(available,{page}),false,page)
 for(const page of ['settings','feishu','products'])assert.equal(canVisit(available,{page}),true,page)
 for(const name of ['ad-monitor','collection-desk','unknown'])assert.equal(canVisit(available,{page:'desk',work:{name}}),false)
 assert.equal(canVisit(available,{page:'desk',work:{name:'sales-desk'}}),true)
 assert.equal(canVisit({...available,role:'admin'},{page:'staff'}),true)
})

test('财务总览、往来和开票池地址互不混用，链接不带账单内容',()=>{
 const url=view=>pageURL({page:'finance',view,client:'保密客户'})
 assert.equal(url('summary'),'/#finance')
 assert.equal(url('funds'),'/#advances')
 assert.equal(url('pay'),'/#payables')
 assert.equal(url('receive'),'/#settlements')
 const desk=(name,initial)=>pageURL({page:'desk',work:{name,initial,stage:'ready',keyword:'保密编号'}})
 assert.equal(desk('sales-desk','pool'),'/#invoice-pool')
 assert.equal(desk('sales-desk','bulk'),'/#tax-export')
 assert.equal(desk('collection-desk','candidates'),'/#receivables')
 assert.equal(desk('collection-desk','unpaid'),'/#unpaid')
})
test('本地资料空间区分管理员与拥有模块的销售',()=>{
 const admin={role:'admin',localArchive:'private',localContext:'acceptance'}
 const archive={page:'archive'}
 assert.equal(canVisit(admin,archive),true)
 for(const role of ['finance','viewer'])assert.equal(canVisit({...admin,role},archive),false)
 assert.equal(canVisit({...admin,role:'sales',modules:['sales','materials']},archive),true)
 assert.equal(canVisit({...admin,role:'sales',modules:['sales']},archive),false)
 assert.equal(canVisit({...admin,role:'sales',modules:['materials'],localArchive:'trial'},archive),false)
 assert.equal(canVisit({...admin,localArchive:null},archive),false)
 assert.equal(canVisit({...admin,localContext:''},archive),false)
})
