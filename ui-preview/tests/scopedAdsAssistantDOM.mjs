// No real accounts or HTTP requests. Use only the existing, scoped rows.
import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
import {setTimeout as wait} from 'node:timers/promises'
import assert from 'node:assert/strict'
const {JSDOM}=createRequire(import.meta.url)('jsdom')
const asset=ext=>readFileSync(new URL('../../static/compact-ads.'+ext,import.meta.url),'utf8')
const {window:panel}=new JSDOM(asset('html'),{url:'https://example.invalid',runScripts:'outside-only',pretendToBeVisual:true})
const doc=panel.document, el=id=>doc.getElementById(id)
const submit=text=>{
  el('question').value=text
  el('ad-assistant').dispatchEvent(new panel.Event('submit',{cancelable:true}))
}
const chip=label=>[...doc.querySelectorAll('[data-ask]')].find(b=>b.textContent===label)
const displayed=()=>[...doc.querySelectorAll('tbody tr')]
const ads=Array.from({length:14},(_,i)=>({
  account_id:String(100+i),client:i===4?'样例乙':'样例甲',daily_cents:i===13?null:i*100,
  month_cents:100,reported_days:1,missing_days:i===13?1:0
}))
let refresh,denied=false
const paths=[]
panel.setInterval=fn=>{refresh=fn}
panel.fetch=async(path,options)=>{
  paths.push(path)
  assert.equal(options.method,'GET')
  if(path==='/api/session'){
    return Response.json({authenticated:true,ad_scoped:true,demo:false,csrf:'mock',today:'2027-01-01'})
  }
  assert.equal(options.headers['X-CSRF-Token'],'mock')
  assert.match(path,/^\/api\/my-ads(\?day=2026-12-31)?$/)
  if(denied)return Response.json({},{status:403})
  return Response.json({day:path.includes('?')?'2026-12-31':'2026-12-30',rows:ads})
}
try{
  panel.eval(asset('js'))
  await wait(25)
  assert.equal(displayed().length,14)
  submit('帮我看看昨日消耗前十')
  await wait(20)
  assert.equal(el('day').value,'2026-12-31')
  assert.equal(displayed().length,10)
  assert.match(displayed()[0].textContent,/12\.00/)
  assert.match(el('ad-answer').textContent,/75\.00/)
  assert.match(el('ad-answer').textContent,/1 户未上报/)
  chip('前十').click()
  chip('只看有消耗').click()
  assert.equal(displayed().length,12)
  assert.match(el('ad-answer').textContent,/78\.00/)
  el('search').value='样例乙'
  el('search').dispatchEvent(new panel.Event('input'))
  submit('查看汇总')
  assert.equal(displayed().length,1)
  assert.match(el('ad-answer').textContent,/4\.00/)
  submit('给我公司的所有客户成本和未分配的广告账户')
  assert.match(el('ad-answer').textContent,/仅支持本页广告查询/)
  assert.equal(displayed().length,1)
  chip('清空筛选').click()
  assert.equal(el('search').value,'')
  assert.equal(displayed().length,14)
  assert.deepEqual(paths,['/api/session','/api/my-ads','/api/my-ads?day=2026-12-31'])
  denied=true
  refresh()
  await wait(20)
  assert.equal(displayed().length,0)
  assert.equal(el('ad-answer').textContent,'')
  assert.equal(el('ad-summary').textContent,'')
  assert.equal(doc.querySelector('#ad-assistant fieldset').disabled,true)
  assert.doesNotMatch(doc.body.textContent,/样例甲|样例乙|78\.00/)
  console.log('通过 · 限定广告助手仅使用已授权日数据，跨年、前十、搜索、未报、失权清空')
}finally{
  panel.close()
}
