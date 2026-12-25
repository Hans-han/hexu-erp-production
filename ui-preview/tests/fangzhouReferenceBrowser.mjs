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
 const {first_cents,quality_cents,scope,state}=await res.json()
 assert.equal(state,'ready')
 assert.equal(scope,'fangzhou_video_library')
 const page=await context.newPage()
 await page.goto(origin+'/api/ui-preview/#brand-spend')
 await page.getByRole('button',{name:'客户清单',exact:true}).click()
 const board=page.getByRole('region',{name:'千川投放看板'})
 const card=(name)=>board.getByRole('button',{name:new RegExp('^'+name+' ')})
 const money=cents=>(cents/100).toLocaleString('en-US',{minimumFractionDigits:2,maximumFractionDigits:2})
 await card('首发素材').getByText(new RegExp(money(first_cents))).waitFor()
 await card('优质素材').getByText(new RegExp(money(quality_cents))).waitFor()
 assert.match(await card('首发素材').innerText(),/口径未对齐，不计入占比/)
 assert.match(await card('优质素材').innerText(),/口径未对齐，不计入占比/)
 console.log('真实本机 Chrome：保留首发、优质两张卡，方舟独立小计正确展示。')
}finally{await browser.close()}
