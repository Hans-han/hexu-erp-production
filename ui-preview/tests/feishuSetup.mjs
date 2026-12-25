// Isolated production build smoke test. All requests resolve to fixtures.
import {workspacePage} from './workspacePage.mjs'
import {chromium} from 'playwright-core'
import fs from 'node:fs'
import assert from 'node:assert/strict'
const mac='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
const executablePath=process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH||(fs.existsSync(mac)?mac:undefined)
const browser=await chromium.launch({executablePath,headless:true,args:['--disable-background-networking']})
try{
 for(const role of ['admin','operations','finance','viewer']){
  const page=await browser.newPage({viewport:{width:role==='finance'?1280:390,height:844}})
  page.setDefaultTimeout(4500)
  const errors=[]
  page.on('pageerror',e=>errors.push(e.message))
  const user=role==='viewer'?'preview':'fixture-'+role,admin=role==='admin'
  const setup=admin||role==='viewer'
  let logged=false,configured=!setup
  const access=['/api/report-delivery']
  const session={authenticated:true,username:user,csrf:'fixture',role,today:'2026-12-19',agent_feed:false,
    demo:false,ad_scoped:false,desk_access:access,desk_writes:access,modules:null}
  await page.route('**/*',r=>{
    const req=r.request(),url=new URL(req.url()),path=url.pathname
    if(url.origin!=='https://erp.example.org')return r.abort()
    if(path==='/')return r.fulfill({path:logged?'web/index.html':'../static/compact-login.html'})
    if(path.startsWith('/static/'))return r.fulfill({path:'..'+path})
    if(path.startsWith('/api/ui-preview/assets/'))return r.fulfill({path:'web/'+path.split('/api/ui-preview/')[1]})
    if(path==='/api/login')logged=true
    if(['/api/login','/api/session'].includes(path))return r.fulfill({json:session})
    if(path==='/api/employee/feishu'){
      let active=false
      if(req.method()==='POST'){
       const body=req.postDataJSON()
       if(body.action==='configure'&&admin&&body.confirm===true&&!('company' in body)
          &&body.app_id==='cli_test'&&body.app_secret==='fixture-value')configured=true
       else if(body.action==='start'&&!admin)active=true
       else errors.push('unexpected post')
      }
      return r.fulfill({json:{setup:{managed:admin,personal:true,configured,company:configured?'测试公司':'',bot:true,reports:true,ads:true,site:true},
        eligible:true,enabled:configured,bound:false,stage:active?'waiting':'idle',expires_in:300,
        url:active?url.origin+'/auth/employee/feishu/start?ticket='+'a'.repeat(43):''}})
    }
    return r.fulfill({json:{}})
  })
  await page.goto('https://erp.example.org/#'+(setup?'feishu-setup':'feishu'))
  await page.locator('#username').fill(user)
  await page.locator('#password').fill('local-test-only')
  await page.locator('#submit').click()
  const panel=workspacePage(page,setup?'飞书应用接入':'我的飞书')
  await panel.waitFor()
  assert.equal(await page.getByRole('dialog').count(),0)
  if(admin){
    await panel.getByRole('button',{name:'扫码配置机器人'}).waitFor()
    assert.equal(await panel.locator('[name=company]').count(),0)
    assert.equal(await panel.locator('[name=appSecret]').count(),0)
    await panel.getByRole('button',{name:'已有应用，手动接入'}).click()
    assert.equal(await panel.locator('[name=company]').count(),0)
    await panel.locator('[name=appId]').fill('cli_test')
    await panel.locator('[name=appSecret]').fill('fixture-value')
    assert.equal(await panel.locator('form.fs-connect').evaluate(form=>form.checkValidity()),false)
    await panel.locator('[name=confirm]').check()
    assert.equal(await panel.locator('form.fs-connect').evaluate(form=>form.checkValidity()),true)
    assert(await panel.locator('.drawer-body').evaluate(x=>x.scrollWidth<=x.clientWidth+1))
    await panel.getByText('验证并接入飞书').click()
    await panel.getByText('测试公司 · 已接入').waitFor()
    assert.equal(await panel.locator('[name=appSecret]').count(),0)
  }else if(setup){
    await panel.getByText(/仅 ERP 管理员/).waitFor()
    assert.equal(await panel.locator('input').count(),0)
  }else{
    await panel.getByText('扫码绑定飞书',{exact:true}).click()
    await panel.getByText(/在手机飞书里打开/).waitFor()
    await panel.getByRole('img',{name:'飞书个人绑定二维码'}).waitFor()
  }
  assert.deepEqual(errors,[])
  console.log(role,'OK')
  await page.close()
 }
}finally{await browser.close()}
