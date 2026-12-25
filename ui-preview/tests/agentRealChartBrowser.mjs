// Drives the local acceptance entry point with a disposable ledger and read-only
// existing snapshots. DeepSeek receives only the whitelisted view enum.
import assert from 'node:assert/strict'
import {spawn} from 'node:child_process'
import {once} from 'node:events'
import {chromium} from 'playwright-core'

const starter=String.raw`
import contextlib,os,subprocess,tempfile
from pathlib import Path
from unittest.mock import patch
import server
from qa import local_jky_erp as app
root=Path.cwd()/ "data"/"jky-private"
name=next((n for n in ("orders-month.sqlite3","orders-export.sqlite3","orders-recent.sqlite3") if (root/n).is_file()),"orders.sqlite3")
proxy=os.getenv("HTTPS_PROXY","")
with tempfile.TemporaryDirectory() as tmp, patch.object(app,"ORDER_FILE",name):
    build=Path(tmp)/"web"
    subprocess.run(["npm","run","build","--","--outDir",str(build)],cwd="ui-preview",check=True,
                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    with app.workspace(full=True,separate=True) as password, patch.object(server,"UI_PREVIEW_WEB",build):
        os.environ.update(ERP_LOCAL_DEEPSEEK="1",ERP_LOCAL_MODEL_PROXY=proxy)
        with contextlib.closing(server.connect()) as db,db:
            db.execute("INSERT OR IGNORE INTO erp_settings(key,value) VALUES('local_jky_ledger','acceptance-v1')")
        app.serve(password,False,full=True)
`
const processOfTest=spawn('python3',['-B','-c',starter],{cwd:'..',stdio:['ignore','pipe','inherit']})
let browser,log=''
try{
 const {origin,username,password}=await new Promise((resolve,reject)=>{
  const timer=setTimeout(()=>reject(new Error('临时验收服务启动超时')),30000)
  processOfTest.once('exit',code=>{clearTimeout(timer);reject(new Error('临时验收服务退出 '+code))})
  processOfTest.stdout.on('data',part=>{
   log+=String(part)
   const match=log.match(/(http:\/\/127\.0\.0\.1:\d+\/)#home[\s\S]*?本次账号 ([\w-]+)[\s\S]*?本次临时密码 ([\w-]+)/)
   if(match){clearTimeout(timer);resolve({origin:match[1],username:match[2],password:match[3]})}
  })
 })
 browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'})
 const page=await browser.newPage({viewport:{width:1160,height:880},serviceWorkers:'block'})
 await page.route('**/*',r=>r.request().url().startsWith(origin)?r.continue():r.abort())
 await page.goto(origin)
 await page.locator('#username').fill(username)
 await page.locator('#password').fill(password)
 await page.locator('#submit').click()
 await page.getByRole('button',{name:'业务助手',exact:true}).first().click()
 const chat=page.getByRole('region',{name:'Agent 对话试点'})
 await chat.waitFor()
 const box=chat.getByRole('textbox',{name:'Agent 问题'})
 await box.fill('画订单审核状态分布图')
 const response=page.waitForResponse(r=>r.url().endsWith('/api/agent/chat')&&r.request().method()==='POST')
 await chat.getByRole('button',{name:'查询',exact:true}).click()
 const received=await response
 assert.equal(received.status(),200)
 const {card,runtime,model_version}=await received.json()
 assert.equal(runtime,'harness-real')
 assert.equal(model_version,'DeepSeek-V4.1-Flash-1214')
 assert.equal(card.chart.kind,'bar')
 assert.ok(card.chart.points.length>0&&card.chart.points.every(p=>typeof p.value==='number'))
 assert.match(card.source,/吉客云本地快照/)
 await chat.getByRole('img',{name:card.chart.label+'柱状图'}).waitFor()
 await chat.getByRole('button',{name:'表格',exact:true}).click()
 const table=chat.getByRole('table',{name:card.title})
 await table.waitFor()
 assert.equal(await table.getByRole('row').count(),card.rows.length+1)
 await box.fill('画千川广告日耗趋势')
 const trendResponse=page.waitForResponse(r=>r.url().endsWith('/api/agent/chat')&&r.request().method()==='POST')
 await chat.getByRole('button',{name:'查询',exact:true}).click()
 const trend=await trendResponse
 assert.equal(trend.status(),200)
 const trendCard=(await trend.json()).card
 assert.equal(trendCard.chart.kind,'line')
 assert.match(trendCard.source,/本机千川日报/)
 assert.equal(trendCard.chart.points.length,14)
 const trendResult=chat.getByRole('region',{name:trendCard.title})
 await trendResult.getByRole('img',{name:trendCard.chart.label+'折线图'}).waitFor()
 await trendResult.getByRole('button',{name:'表格',exact:true}).click()
 assert.equal(await trendResult.getByRole('table',{name:trendCard.title}).getByRole('row').count(),15)
 console.log('PASS: 本地验收 → 业务助手 → DeepSeek-V4.1-Flash → 吉客云实际快照柱状图 / 千川 14 日折线图；同卡片可切换表格')
}finally{
 await browser?.close()
 if(processOfTest.exitCode===null){processOfTest.kill();await once(processOfTest,'exit')}
}
