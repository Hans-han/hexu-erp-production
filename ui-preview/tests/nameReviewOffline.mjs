import {build} from 'esbuild'
import {chromium} from 'playwright-core'
import assert from 'node:assert/strict'
const bundle=await build({stdin:{resolveDir:process.cwd(),loader:'jsx',contents:`
 import React from 'react'
 import {createRoot} from 'react-dom/client'
 import NameReview from './src/NameReview.jsx'
 createRoot(document.getElementById('root')).render(<NameReview/>)
`},plugins:[{name:'fixture',setup(b){
 b.onResolve({filter:/liveApi\.js$/},()=>({path:'api',namespace:'fake'}))
 b.onLoad({filter:/.*/,namespace:'fake'},()=>({contents:`
 export async function post(path,data){
  const products=[1,2].map(n=>({name:'乳液',owner:'甲',code:'A'+n,sku:'JKY:1:'+n,spec:n===1?'30ml':'90ml'}))
  if(data.action==='names_match')return {products,revision:0,stock_measures:{'JKY:1:1':['30ml'],'JKY:1:2':['90ml']},rows:[{row:2,measures:['30ml'],name:'乳液30毫升',owner:'',sku:'',options:products.map(p=>({sku:p.sku,score:80,reason:'同名多规格'}))}]}
  if(data.action==='names_save'&&data.entries[0].product.sku==='JKY:1:1')return {count:1,revision:1}
  throw Error('未匹配审核结果')
 }`}))
}}],bundle:true,write:false,outdir:'tmp',define:{'process.env.NODE_ENV':'"production"'}})
const browser=await chromium.launch({executablePath:process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH||'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true,args:['--disable-background-networking']})
try{
 for(const width of [390,1100]){
  const page=await browser.newPage({viewport:{width,height:900},offline:true})
  page.setDefaultTimeout(4000)
  await page.setContent('<main id="root"></main>')
  for(const file of bundle.outputFiles)if(file.path.endsWith('.js'))await page.addScriptTag({content:file.text});else await page.addStyleTag({content:file.text})
  await page.locator('summary').first().click()
  await page.getByLabel('供应商或来源').fill('甲')
  await page.locator('input[type=file]').setInputFiles({name:'demo.csv',mimeType:'text/csv',buffer:Buffer.from('品名\n乳液30毫升')})
  await page.locator('.nr-diff').waitFor()
  const check=page.getByRole('checkbox')
  await check.check()
  await page.getByLabel('第2行候选').selectOption('JKY:1:2')
  assert.equal(await check.isChecked(),false)
  assert.equal(await check.isDisabled(),true)
  await page.getByLabel('第2行候选').selectOption('JKY:1:1')
  assert.equal(await check.isChecked(),false)
  await check.check()
  await page.getByText('保存已审核 1 行').click()
  await page.getByText('已保存映射',{exact:true}).waitFor()
  const download=page.waitForEvent('download')
  await page.getByText('导出全部差异 CSV').click()
  assert.equal((await download).suggestedFilename(),'品名差异报告.csv')
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth))
  console.log('品名复核与差异下载通过',width)
  await page.close()
 }
}finally{await browser.close()}
