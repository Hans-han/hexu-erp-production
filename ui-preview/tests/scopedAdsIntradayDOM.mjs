// Mock same-origin requests. An observation never becomes a closed day.
import {JSDOM} from 'jsdom'
import {readFileSync} from 'node:fs'
import {setTimeout as wait} from 'node:timers/promises'
import assert from 'node:assert/strict'
const asset=ext=>readFileSync(new URL('../../static/compact-ads.'+ext,import.meta.url),'utf8')
const {window:panel}=new JSDOM(asset('html'),{url:'https://example.invalid',runScripts:'outside-only',pretendToBeVisual:true})
const doc=panel.document, el=id=>doc.getElementById(id)
const today='2026-12-27',source='本机千川账户快照'
const intraday={observed_to:today+'T17:08:00+08:00',rows:[{client:'甲',account_id:'123',live_cents:20,goods_cents:15,standard_cents:5,total_cents:40}]}
let refresh,denied=false
panel.setInterval=fn=>{refresh=fn}
panel.fetch=async path=>{
  if(path==='/api/session')return Response.json({authenticated:true,ad_scoped:true,demo:false,csrf:'mock',today})
  if(denied)return Response.json({},{status:403})
  if(path.endsWith(today))return Response.json({day:today,source,report_state:'open_day',rows:[],intraday})
  return Response.json({day:'2026-12-26',source,rows:[{client:'甲',account_id:'123',month_cents:1700,daily_cents:200,reported_days:1}]})
}
try{
  panel.eval(asset('js'))
  await wait(20)
  assert.match(el('ad-summary').textContent,/17\.00/)
  assert.equal(el('today-preview').hidden,false)
  el('today-preview').click()
  await wait(20)
  assert.match(el('ad-summary').textContent,/0\.40.*17:08.*尚未日结/)
  assert.doesNotMatch(doc.body.textContent,/17\.00|月内累计/)
  assert.match(doc.querySelector('tbody').textContent,/0\.05.*0\.20.*0\.15.*0\.40/)
  doc.querySelector('.quick-actions button:nth-child(2)').click()
  await wait(20)
  assert.match(doc.querySelector('thead').textContent,/月内累计/)
  assert.doesNotMatch(doc.body.textContent,/17:08/)
  el('today-preview').click()
  await wait(20)
  denied=true
  refresh()
  await wait(20)
  assert.doesNotMatch(doc.body.textContent,/甲|17:08|0\.40/)
  console.log('通过 · 受限广告今日参考、历史累计切换与失权清空')
}finally{panel.close()}
