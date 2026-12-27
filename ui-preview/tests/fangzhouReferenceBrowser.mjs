import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {chromium} from 'playwright-core'

const {origin,admin}=JSON.parse(readFileSync(0,'utf8'))
assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/)
const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true})
try{
 const context=await browser.newContext({timezoneId:'Asia/Shanghai',locale:'zh-CN'})
 await context.route('**/*',r=>r.request().url().startsWith(origin+'/')?r.continue():r.abort())
 assert.equal((await context.request.post(origin+'/api/login',{data:admin,headers:{Origin:origin}})).status(),200)
 const res=await context.request.get(origin+'/api/local-video-material-evidence?day=2026-12-23')
 assert.equal(res.status(),200)
 const {first_cents,quality_cents,scope,state,promotion_reference}=await res.json()
 assert.equal(state,'ready')
 assert.equal(scope,'fangzhou_video_library')
 const page=await context.newPage()
 await page.goto(origin+'/api/ui-preview/#brand-spend')
 await page.getByRole('button',{name:'客户清单',exact:true}).click()
 await page.getByLabel('业务日期',{exact:true}).fill('2026-12-23')
 const board=page.getByRole('region',{name:'千川投放看板'})
 const card=(name)=>board.getByRole('button',{name:new RegExp('^'+name+' ')})
 const money=cents=>(cents/100).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2})
 for(const [label,amount] of [['首发素材',first_cents],['优质素材',quality_cents]]){
  await card(label).click()
  if(promotion_reference){
   const ref=board.getByRole('region',{name:'同日参考占比'})
   await ref.waitFor()
   assert.ok((await ref.innerText()).includes(money(amount)))
   continue
  }
  const chart=board.locator('.ab-chart')
  await chart.getByText(/口径未对齐，不计入占比/).waitFor()
  assert.ok((await chart.innerText()).includes(money(amount)))
 }
 console.log('首发、优质两张卡片可切换，方舟小计保留独立说明。')
}finally{await browser.close()}
