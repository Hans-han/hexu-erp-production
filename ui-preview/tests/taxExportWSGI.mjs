// NODE_PATH with jsdom 26. Exercise the compiled app and a disposable WSGI ledger.
// The blank workbook is synthetic. No network, permanent database or tax service.
// Default exercises manual entry, a missing-code draft, and restoring the code by import.
// --intake exercises free-form input, a conflicting CSV and three completed workbooks.
import assert from 'node:assert/strict'
import {resolveObjectURL} from 'node:buffer'
import {spawn,execFileSync} from 'node:child_process'
import {readFileSync} from 'node:fs'
import {createRequire} from 'node:module'
import {resolve} from 'node:path'
import {createInterface} from 'node:readline'
import {setTimeout as wait} from 'node:timers/promises'
import {fileURLToPath,pathToFileURL} from 'node:url'

const {JSDOM}=createRequire(import.meta.url)('jsdom')
const root=fileURLToPath(new URL('../../',import.meta.url))
const web=resolve(root,'ui-preview/web')
const shared=process.argv.includes('--preview')
const intake=process.argv.includes('--intake')
const batch=process.argv.includes('--batch')
const archive=process.argv.includes('--archive')
if(archive&&!batch)throw Error('Use --batch --archive')
const ledger=spawn('python3',['-B','qa/p0_wsgi.py',batch?'--tax-batch':'--tax',...(shared?['--preview']:[]),...(archive?['--archive-demo']:[])],{cwd:root,stdio:['pipe','pipe','inherit']})
const pending=[],writes=[],downloads=[],receipts=[],errors=[]
const closed=new Promise(resolve=>ledger.once('close',code=>{
 for(const {reject} of pending.splice(0))reject(Error('演练账套意外退出 '+code))
 resolve(code)
}))
createInterface({input:ledger.stdout}).on('line',line=>pending.shift().resolve(JSON.parse(line)))
const ask=data=>new Promise((resolve,reject)=>{
 if(ledger.exitCode!==null||ledger.stdin.destroyed)return reject(Error('演练账套已关闭'))
 pending.push({resolve,reject})
 ledger.stdin.write(JSON.stringify(data)+'\n')
})
const pool=async()=>{
 const response=await ask({path:'/api/sales-desk?view=invoice_pool&start=2000-01-01&end=2099-12-31&status=ready'})
 assert.equal(response.status,200)
 return JSON.parse(response.body)
}
const q=sel=>document.querySelector(sel)
const button=label=>[...document.querySelectorAll('main button')].find(el=>el.textContent.trim()===label)
async function until(fn,what){
 for(let i=0;i<220;i++){
   if(errors.length)throw Error(JSON.stringify(errors))
   const result=fn()
   if(result)return result
   await wait(25)
 }
 throw Error('未出现 '+what+' '+(q('main [role=alert]')?.textContent||''))
}
async function click(label){
 const el=await until(()=>{const b=button(label);return b&&!b.disabled&&b},label)
 el.click()
 await wait(20)
}
const field=label=>[...document.querySelectorAll('main .ip-panel label')].find(el=>el.textContent.trim().startsWith(label))?.querySelector('input,select')
async function fill(label,value,el=field(label)){
 assert.ok(el,label)
 Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el),'value').set.call(el,value)
 el.dispatchEvent(new window.Event(el.tagName==='SELECT'?'change':'input',{bubbles:true}))
 await wait(15)
}
const python=(code,input)=>execFileSync('python3',['-B','-c',code],{cwd:root,input})

async function mount(){
 const home=await ask({path:'/'})
 assert.equal(home.status,200)
 assert.equal(home.body,readFileSync(resolve(web,'index.html'),'utf8'))
 const {window:w}=new JSDOM(home.body,{url:'http://127.0.0.1:10180/#tax-export',pretendToBeVisual:true})
 globalThis.window=w
 for(const k of ['document','navigator','location','history','localStorage','sessionStorage','HTMLElement','Element','SVGElement','CustomEvent','Event','MutationObserver','Node','getComputedStyle','requestAnimationFrame','cancelAnimationFrame','HTMLCanvasElement','HTMLInputElement','scrollY','self','CSS','HTMLDialogElement']){
   if(k in w)Object.defineProperty(globalThis,k,{value:w[k],configurable:true})
 }
 w.scrollTo=w.HTMLElement.prototype.scrollIntoView=()=>{}
 w.confirm=message=>{errors.push(message);return false}
 w.HTMLDialogElement.prototype.showModal=function(){this.open=true}
 w.HTMLDialogElement.prototype.close=function(){this.open=false}
 w.matchMedia=globalThis.matchMedia=()=>({matches:false,addEventListener(){},removeEventListener(){}})
 w.ResizeObserver=globalThis.ResizeObserver=class{observe(){}unobserve(){}disconnect(){}}
 w.HTMLCanvasElement.prototype.getContext=()=>null
 w.HTMLAnchorElement.prototype.click=function(){
   downloads.push({name:this.download,blob:resolveObjectURL(this.href)})
   URL.revokeObjectURL(this.href)
 }
 w.addEventListener('error',e=>errors.push(e.message))
 w.fetch=globalThis.fetch=async(path,opts={})=>{
   const url=new URL(path,w.location)
   assert.equal(url.origin,w.location.origin)
   if(url.pathname.startsWith('/api/ui-preview/assets/'))return new Response(readFileSync(resolve(web,url.pathname.slice(16))))
   const r=await ask({path:url.pathname+url.search,method:opts.method||'GET',body:opts.body||'',headers:opts.headers})
   if(opts.body){
     const {action,mode}=JSON.parse(opts.body)
     writes.push([url.pathname,action,mode])
     if(action==='tax_export'&&r.status===200){
       const {draft,missing_codes}=JSON.parse(r.body)
       receipts.push({draft,missing_codes})
     }
   }
   if(r.status>=400)errors.push([url.pathname,r.status,r.body.slice(0,120)])
   return new Response(r.body,{status:r.status,headers:{'Content-Type':r.type}})
 }
 new MutationObserver(changes=>changes.forEach(change=>change.addedNodes.forEach(el=>{
   if(el.tagName==='LINK'&&el.rel==='stylesheet'){
     assert.ok(readFileSync(resolve(web,'assets',el.href.split('/').pop())).length)
     el.dispatchEvent(new w.Event('load'))
   }
 }))).observe(document.head,{childList:true})
 const script=q('script[type=module]').getAttribute('src').split('/').pop()
 await import(pathToFileURL(resolve(web,'assets',script)))
}

async function download(action){
 const draft=action==='下载草稿'
 const before=downloads.length
 await click('下一步，核对明细')
 const summary=await until(()=>q('table[aria-label="税局开票明细"] tbody'),'开票核对明细')
 for(const value of ['SIM-0003','AA-120','氨基酸洁面乳','专票','13%','3 件','78.00'])assert.ok(summary.textContent.includes(value),value)
 assert.ok(button(action)?.disabled,action+' 需要先确认明细')
 q('.tx-panel .ip-tick input').click()
 await click(action)
 await until(()=>q('.tx-result [role=status]'),'下载后提示')
 assert.match(q('.tx-result').textContent,/请勿上传|请勿提交|不可上传|不可直接导入|不能直接上传|仅供核对|草稿/,'明确说明演练和草稿用途')
 assert.deepEqual(receipts[before],{draft,missing_codes:draft?1:0},'工作簿缺码状态与下载操作一致')
 assert.equal(downloads.length,before+1)
 const {name,blob}=downloads.at(-1)
 assert.match(name,/\.xlsx$/)
 if(draft){
   assert.match(name,/草稿/)
   assert.match(q('.tx-result').textContent,/草稿/)
   assert.equal(button('登记交接'),undefined,'缺码草稿不能登记交接')
 }else assert.doesNotMatch(name,/草稿/)
 assert.ok(blob?.size)
 // Inspect the actual file that would have reached the browser, not just its JSON result.
 const serial=python(`
from decimal import Decimal
from xml.etree import ElementTree as ET
import io, sys, zipfile
with zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read())) as book:
    def values(page):
        doc=ET.fromstring(book.read('xl/worksheets/sheet%d.xml'%page))
        rows=doc.findall('.//{*}row')
        cells=rows[-1].findall('{*}c')
        assert cells[0].get('t')=='inlineStr'
        return {c.get('r').rstrip('0123456789'):''.join(c.itertext()) for c in cells}
    base, detail=values(1), values(2)
    assert base['A']==detail['A'] and base['D']=='是' and base['G'].startswith('TEST')
    assert detail['B']=='氨基酸洁面乳'
    assert detail.get('C','')=='${draft?'':'1000000000000000001'}'
    assert [Decimal(detail[k]) for k in 'FGHI']==[3,26,78,Decimal('.13')]
    text=''.join(book.read(n).decode() for n in book.namelist())
    assert all(x not in text for x in ('SIM-IN-003','本机演练，禁止提交税局','供货额','JKY-','SIM-0003'))
    print(base['A'])
`,Buffer.from(await blob.arrayBuffer())).toString().trim()
 assert.match(serial,/^\d{20}$/)
 // A fresh view after download clears any review-only filters.
 assert.ok(q('table[aria-label="税局开票明细"] tbody').textContent.includes(serial))
 return serial
}

async function pasteMaterial(text){
 const notes=await until(()=>q('textarea[aria-label="零散开票资料"]'),'零散开票资料')
 const section=notes.closest('details')
 if(section&&!section.open)section.querySelector('summary').click()
 await fill('零散开票资料',text,notes)
 await click('整理并填入')
}

async function fillFromNotes(){
 await pasteMaterial('单位：件，税率：13%，税收分类编码：1000000000000000001\nSKU：AA-120，流水号 X42\n销方名称：本机演练销方有限公司')
 for(const [label,value] of Object.entries({'销方名称':'本机演练销方有限公司','税率':'13','单位':'件'})){
   await until(()=>field(label)?.value===value,'整理后自动填入 '+label)
 }
 await click('继续补资料')
 const input=q('input[aria-label="开票资料文件"]')
 const csv='规格型号,发票流水号,税率\n120g,X42,6%'
 Object.defineProperty(input,'files',{value:[new File([csv],'补交.csv')],writable:true})
 input.dispatchEvent(new window.Event('change',{bubbles:true}))
 // Choosing a fresh file arranges it immediately. No extra submit is needed.
 const pick=await until(()=>[...document.querySelectorAll('.tx-panel select')].find(el=>el.textContent.includes('补交.csv')),'补交冲突')
 assert.equal(button('下一步，核对明细').disabled,true)
 assert.match(pick.querySelector('option[value="13"]').textContent,/粘贴/)
 assert.match(pick.querySelector('option[value="6"]').textContent,/补交\.csv/)
 assert.doesNotMatch(pick.textContent,/第\s*\d+\s*次/)
 pick.value='13';pick.dispatchEvent(new window.Event('change',{bubbles:true}))
 await until(()=>!button('下一步，核对明细').disabled,'处理冲突')
 assert.equal(field('税率').value,'13')
 assert.equal(field('规格型号').value,'120g')
 assert.equal(downloads.length,0,'整理资料不会自行下载文件')
}

async function multiple(original){
 assert.equal(original.rows.length,8)
 const only=await until(()=>q('main .ip-single'),'单笔快捷入口')
 only.click()
 await until(()=>q('.tx-panel .tx-seller'),'单笔录入')
 assert.equal(q('.tx-summary h1').textContent,'税局开票表')
 assert.ok(q('.tx-caption').textContent.includes(original.rows[0].invoice.title.title))
 assert.ok(q('.tx-caption').textContent.includes(original.rows[0].source.order_no))
 assert.equal(document.querySelectorAll('.tx-catalog article').length,1)
 assert.equal(writes.length,0)
 assert.ok(q('.rail button[aria-current]'))
 q('.rail button[aria-label="更多功能"]').click()
 const catalog=await until(()=>q('dialog[open] #search-results.hx-catalog'),'打开已授权功能目录')
 assert.equal(catalog.textContent.includes('资料空间'),archive&&!shared)
 catalog.closest('dialog').dispatchEvent(new window.Event('cancel',{cancelable:true}))
 await until(()=>!q('dialog[open]'),'返回税局开票表')
 if(archive&&shared){
  const session=JSON.parse((await ask({path:'/api/session'})).body)
  assert.equal(session.local_archive,undefined)
  const denied=await ask({path:'/api/local-archive',method:'POST',body:JSON.stringify({action:'list'}),
    headers:{'Content-Type':'application/json','X-CSRF-Token':session.csrf}})
  assert.equal(denied.status,403,'共享管理员即使直接调用资料接口也不能读取')
 }
 await click('返回批量开票')
 const all=await until(()=>q('input[aria-label="全选本页可处理申请"]'),'勾选整批')
 all.click()
 await click('导出税局开票表')
 await until(()=>q('.tx-multi'),'多商品表格')
 assert.equal(document.querySelectorAll('.tx-catalog article').length,5)
 for(const label of ['3 家购方','专票 4 张','普票 4 张','¥2,547.00'])assert.ok(q('.tx-summary').textContent.includes(label),label)
 await click('填入演练资料')
 await until(()=>button('下一步，核对明细')?.disabled===false,'自动整理演练资料')
 assert.match(q('.tx-draft').textContent,/8 行缺税收分类编码，目前只能下载草稿/)
 assert.match(q('.tx-ready').textContent,/5 款税率、单位已填/)
 await click('撤销整理')
 assert.equal(field('销方名称').value,'')
 await click('清空输入')
 const paste=new window.Event('paste',{bubbles:true,cancelable:true})
 Object.defineProperty(paste,'clipboardData',{value:{getData:()=> '销方名称：批次模拟公司，SKU：AA-120，税率：6%，单位：支，规格：120g'}})
 q('textarea[aria-label="零散开票资料"]').dispatchEvent(paste)
 assert.ok(paste.defaultPrevented)
 await until(()=>field('销方名称')?.value==='批次模拟公司','粘贴后直接填入')
 const findRow=sku=>[...document.querySelectorAll('.tx-catalog article')].find(a=>a.textContent.includes(sku))
 const aa=findRow('AA-120')
 assert.equal(aa.querySelector('select').value,'6')
 assert.equal(aa.querySelector('input').value,'支')
 assert.equal(button('下一步，核对明细').disabled,true)
 async function apply(){
   await click('批量填空')
   await fill('税率','13',q('select[aria-label="批量税率"]'))
   await fill('单位','件',q('input[aria-label="批量单位"]'))
   await click('补齐 4 款')
   assert.equal(button('下一步，核对明细').disabled,false)
   assert.equal(aa.querySelector('select').value,'6')
   assert.equal(aa.querySelector('input').value,'支')
 }
 await apply()
 await fill('单位','瓶',findRow('BT-500').querySelector('input'))
 await click('撤销批量填写')
 assert.equal(findRow('BT-500').querySelector('input').value,'瓶')
 assert.equal(findRow('BT-500').querySelector('select').value,'')
 await apply()
 await click('下一步，核对明细')
 await until(()=>q('.txr-grid tbody'),'核对整批')
 await fill('搜索开票明细','AA-120',q('input[aria-label="搜索开票明细"]'))
 assert.equal(document.querySelectorAll('.txr-grid tbody tr').length,2)
 assert.match(q('.txr-scope').textContent,/仍将导出全部 8 行/)
 const retain=q('.tx-panel .tx-local input')
 assert.equal(!!retain,archive&&!shared)
 if(retain)assert.ok(retain.checked)
 q('.tx-panel .tx-confirm input').click()
 await click('下载草稿')
 await until(()=>q('.tx-result [role=status]'),'整批草稿')
 assert.equal(document.querySelectorAll('.txr-grid tbody tr').length,8)
 assert.deepEqual(receipts,[{draft:true,missing_codes:8}])
 assert.deepEqual(writes.map(w=>w[1]),['tax_arrange','tax_arrange','tax_export',...(archive&&!shared?['bundle']:[])])
 assert.equal(downloads.length,1)
 python(`
from decimal import Decimal
from xml.etree import ElementTree as ET
import io, sys, zipfile
with zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read())) as book:
    doc=ET.fromstring(book.read('xl/worksheets/sheet2.xml'))
    rows=[{c.get('r').rstrip('0123456789'):''.join(c.itertext()) for c in row.findall('{*}c')} for row in doc.findall('.//{*}row')[-8:]]
    assert len({r['A'] for r in rows})==8
    assert sum(Decimal(r['H']) for r in rows)==2547
    assert sum(Decimal(r['I'])==Decimal('.06') for r in rows)==2
    assert sum(Decimal(r['I'])==Decimal('.13') for r in rows)==6
    assert all(not r.get('C') for r in rows)
`,Buffer.from(await downloads[0].blob.arrayBuffer()))
 assert.deepEqual(await pool(),original)
 assert.deepEqual(errors,[])
 if(archive&&!shared){
  assert.match(q('.tx-local').textContent,/2 份/)
  await click('查看本批资料')
  await until(()=>document.querySelectorAll('.la-item').length===2,'本机资料空间的表格和原文')
  assert.equal(location.hash,'#materials')
  assert.match(q('.la-panel').textContent,/开票粘贴原文/)
  assert.match(q('.la-panel').textContent,/待补码草稿/)
  const session=JSON.parse((await ask({path:'/api/session'})).body)
  async function local(body){
    const r=await ask({path:'/api/local-archive',method:'POST',body:JSON.stringify(body),
     headers:{'Content-Type':'application/json','X-CSRF-Token':session.csrf}})
    assert.equal(r.status,200)
    return JSON.parse(r.body)
  }
  const saved=(await local({action:'list'})).items
  assert.equal(saved.length,2)
  assert.ok(saved[0].batch&&saved[0].batch===saved[1].batch)
  for(const doc of saved) {
    assert.equal(doc.orders.length,8)
    const copy=await local({action:'read',id:doc.id,version:1,purpose:'download'})
    const bytes=Buffer.from(copy.content,'base64')
    if(doc.filename.endsWith('.txt')){
      assert.match(bytes.toString(),/批次模拟公司/)
      assert.doesNotMatch(bytes.toString(),/模拟销方有限公司/,'已撤销的演练资料不可被归档')
    } else {
      assert.deepEqual(bytes,Buffer.from(await downloads[0].blob.arrayBuffer()))
    }
  }
  assert.equal(location.href.includes('SIM-'),false)
  console.log('通过 · 本机原文与开票表同批保存，按批次打开，路由不泄漏订单号')
 }
 console.log('通过 · 单笔直达、8 笔 5 款、粘贴自动整理、只补空值、撤销保留手改、筛选 2 行后导出 8 张草稿、¥2,547.00、无状态变更')
}

async function test(){
 await mount()
 const original=await pool()
 if(batch)return multiple(original)
 assert.equal(original.rows.length,1)
 assert.equal(original.rows[0].status,'ready')
 const select=await until(()=>q('main input[aria-label^="选择 SIM-0003 "]'),'待开票订单 SIM-0003')
 assert.equal(q('dialog[open]'),null)
 const all=q('main input[aria-label="全选本页可处理申请"]')
 assert.ok(all?.closest('.ip-bulk'),'全选放在窄屏可见的操作栏中')
 all.click()
 await until(()=>select.checked&&button('导出税局开票表')?.disabled===false,'全选本页可导出')
 await click('清空')
 assert.ok(!all.checked&&!select.checked&&button('导出税局开票表').disabled)
 select.click()
 await click('导出税局开票表')
 await until(()=>field('销方名称'),'填写商品开票资料')
 assert.equal(field('税率').value,'')
 let draftSerial
 if(intake)await fillFromNotes()
 else{
   await fill('导出格式','template')
   assert.ok(button('下一步，核对明细').disabled)
   await fill('导出格式','general')
   await fill('销方名称','本机演练销方有限公司')
   await fill('税率','13')
   await fill('单位','件')
   await fill('规格型号','120g')
   assert.match(q('.tx-draft').textContent,/1 行缺税收分类编码，目前只能下载草稿/)
   draftSerial=await download('下载草稿')
   assert.deepEqual(await pool(),original,'缺码草稿不推进开票池')
   await click('上一步')
   await pasteMaterial('SKU：AA-120，税收分类编码：1000000000000000001')
   await until(()=>button('下一步，核对明细')?.disabled===false,'补齐编码后回到待核对')
   assert.equal(q('.tx-draft'),null,'补齐有效编码后清除草稿提示')
   assert.equal(field('规格型号').value,'120g')
   assert.equal(field('税率').value,'13')
   assert.equal(field('单位').value,'件')
 }
 await fill('导出格式','reference')
 const referenceSerial=await download('下载参考样表')
 if(!intake)assert.equal(referenceSerial,draftSerial,'补齐编码后沿用草稿流水号')
 assert.equal(button('登记交接'),undefined,'参考文件不能直接登记交接')
 assert.deepEqual(await pool(),original)
 await click('上一步')
 if(intake){
   await fill('导出格式','general')
   assert.equal(field('规格型号').value,'120g')
   assert.equal(await download('下载通用开票表'),referenceSerial,'通用表与参考表使用同一流水号')
   assert.match(downloads[1].name,/通用开票表_待税局校验/)
   assert.deepEqual(await pool(),original,'生成通用表不会改变开票池')
   await click('上一步')
 }
 await fill('导出格式','template')
 assert.equal(field('规格型号').value,'120g')
 assert.equal(field('税率').value,'13')
 const input=q('input[aria-label="税局通用空白模板"]')
 const blank=python('import sys,tax_workbook;sys.stdout.buffer.write(tax_workbook.build([]))')
 Object.defineProperty(input,'files',{value:[new File([blank],'模拟空白模板.xlsx')]})
 input.dispatchEvent(new window.Event('change',{bubbles:true}))
 const serial=await download('下载税局导入表')
 assert.equal(serial,referenceSerial,'同一申请切换模板或重复导出，使用同一发票流水号')
 await click('登记交接')
 const ref=await until(()=>field('本行交接流水号'),'交接流水预填')
 assert.equal(ref.value,serial)
 assert.ok(button('确认登记 1 行交接').disabled)
 const modes=intake?['reference','general','template']:['reference','template']
 const expected=modes.map(mode=>['/api/sales-desk','tax_export',mode])
 const arrange=['/api/sales-desk','tax_arrange',undefined]
 if(intake)expected.unshift(arrange,arrange)
 else expected.unshift(['/api/sales-desk','tax_export','general'],arrange)
 assert.deepEqual(writes,expected)
 assert.equal(downloads.length,3)
 assert.deepEqual(await pool(),original,'导出和打开交接页不能自动交接、开票或推进版本')
 assert.deepEqual(errors,[])
 console.log('通过 · '+(intake?'零散资料自动填入、通用表与两种文件流水一致、':'缺码草稿、补充编码后正常导出、')+'税局两步导出、参考表限制、模拟空模板、含税明细、20 位流水预填、未自动交接或开票')
}
let exit=0
try{await test()}catch(err){console.error(err,errors);exit=1}
finally{globalThis.window?.close();ledger.stdin.end();if(await closed!==0)exit=1}
process.exit(exit)
