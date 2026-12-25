import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {chromium} from 'playwright-core'

const {origin,admin}=JSON.parse(readFileSync(0,'utf8'))
assert.match(origin,/^http:\/\/127\.0\.0\.1:\d+$/)
const browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true})
try{
 const ctx=await browser.newContext({timezoneId:'Asia/Shanghai',locale:'zh-CN'})
 await ctx.route('**/*',r=>r.request().url().startsWith(origin+'/')?r.continue():r.abort())
 assert.equal((await ctx.request.post(origin+'/api/login',{data:admin,headers:{Origin:origin}})).status(),200)
 const page=await ctx.newPage()
 page.setDefaultTimeout(15000)
 await page.goto(origin+'/api/ui-preview/#brand-spend')
 await page.getByRole('button',{name:'客户清单',exact:true}).click()
 await page.getByLabel('筛选广告客户').selectOption({label:'西安巨子生物基因技术股份有限公司'})
 await page.getByRole('button',{name:'客户日耗',exact:true}).first().click()
 await page.locator('.ax-totals').getByText(/28,133\.34/).waitFor()
 await page.locator('.ax-totals').getByText('按每日归属 · 不含素材').waitFor()
 await page.getByRole('button',{name:'试算返点',exact:true}).first().click()
 const report=page.getByRole('region',{name:'返点试算'})
 for (const amount of [/28,133\.34/,/20,295\.91/,/7,837\.43/,/1,507,096\.12/,/2,029,591\.13/]){
   await report.getByText(amount).first().waitFor()
 }
 console.log('通过：真实日报的客户页和返点明细均显示 ¥28,133.34')
}finally{await browser.close()}
