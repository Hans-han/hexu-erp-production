// Run after npm run build with jsdom 26 in NODE_PATH. All API calls stay in memory.
import assert from 'node:assert/strict'
import {execFileSync} from 'node:child_process'
import {readFileSync} from 'node:fs'
import {createRequire} from 'node:module'
import {setTimeout as wait} from 'node:timers/promises'
import {fileURLToPath} from 'node:url'

const {JSDOM,VirtualConsole}=createRequire(import.meta.url)('jsdom')
const preview=process.argv.includes('--preview')
const manual=process.argv.includes('--manual')
const subscriptions=process.argv.includes('--subscriptions')
// Isolate sessions, including module state and timers.
if(!preview&&!manual&&!subscriptions)for(const mode of ['--preview','--manual','--subscriptions']){
  execFileSync(process.execPath,[fileURLToPath(import.meta.url),mode],{stdio:'inherit'})
}

const errors=[],writes=[]
const company='用户123的组织'
const session={authenticated:true,username:preview?'preview':'fixture-admin',role:'admin',
  unified_admin:true,csrf:'fixture-only',today:'2026-12-21',demo:false,ad_scoped:false,
  agent_feed:false,modules:null,desk_access:['/api/report-delivery'],desk_writes:['/api/report-delivery']}
const web=new URL('../web/',import.meta.url)
const {window:w}=new JSDOM(readFileSync(new URL('index.html',web),'utf8'),{
  url:'https://erp.example.org/#'+(subscriptions?'feishu':'feishu-setup'),pretendToBeVisual:true,
  virtualConsole:new VirtualConsole().on('jsdomError',e=>errors.push(e.message))
})
globalThis.window=w
for(const key of ['document','navigator','location','history','localStorage','sessionStorage',
  'HTMLElement','Element','SVGElement','CustomEvent','Event','MutationObserver','Node',
  'getComputedStyle','requestAnimationFrame','cancelAnimationFrame','HTMLCanvasElement',
  'HTMLInputElement','scrollY','self','CSS','HTMLDialogElement']){
  if(key in w)Object.defineProperty(globalThis,key,{value:w[key],configurable:true})
}
w.isSecureContext=true
w.scrollTo=w.HTMLElement.prototype.scrollIntoView=()=>{}
w.HTMLDialogElement.prototype.showModal=function(){this.open=true}
w.HTMLDialogElement.prototype.close=function(){this.open=false}
w.matchMedia=globalThis.matchMedia=()=>({matches:false,addEventListener(){},removeEventListener(){}})
w.ResizeObserver=globalThis.ResizeObserver=class{observe(){}unobserve(){}disconnect(){}}
w.HTMLCanvasElement.prototype.getContext=()=>null
const asset=src=>new URL('assets/'+src.split('/').pop(),web)
new MutationObserver(changes=>changes.forEach(change=>change.addedNodes.forEach(el=>{
  if(el.tagName==='LINK'&&el.rel==='stylesheet'){
    assert.ok(readFileSync(asset(el.href)).length)
    el.dispatchEvent(new w.Event('load'))
  }
}))).observe(document.head,{childList:true})

let configured=false,round=0,id='',polls=0,releaseStart
const denied='本次飞书授权已被拒绝'
const blocked='尚需审批机器人权限'
function register(body){
  writes.push(body.action)
  assert.equal(preview||configured,false)
  if(manual){
    assert.deepEqual(body,{action:'configure',app_id:'cli_fixture',app_secret:'local-only-fixture',confirm:true})
    configured=true
    return
  }
  if(body.action==='setup_start'){
    assert.deepEqual(body,{action:'setup_start',confirm:true})
    id='r'.repeat(42)+String(++round)
    polls=0
    return {id,stage:'waiting',expires_in:60,interval:1,
      url:'https://open.feishu.cn/page/cli?user_code=QR-FIXTURE-'+round+'&createOnly=true'}
  }
  if(body.action==='setup_cancel'){
    assert.deepEqual(body,{action:'setup_cancel',id})
    return {id,stage:'cancelled'}
  }
  assert.deepEqual(body,{action:'setup_poll',id})
  polls++
  if(round===2)return {id,stage:'failed',message:denied}
  if(polls===1)return {id,stage:'waiting',interval:1,expires_in:59}
  if(polls===2)return {id,stage:'waiting',scanned:true,interval:1,expires_in:58}
  if(polls===3)return {id,stage:'blocked',message:blocked,expires_in:57,interval:1}
  configured=true
  return {id,stage:'complete',checks:{send:false,redirect:null}}
}
let schedule={enabled:true,binding:'personal',revision:3,day:true,week:false,month:true,daily_time:'09:30',
  excel_available:true,excel:false,low_balance:false,receipts:[]}
w.fetch=globalThis.fetch=async(path,opts={})=>{
  try{
    const url=new URL(path,w.location)
    assert.equal(url.origin,w.location.origin)
    if(url.pathname.startsWith('/api/ui-preview/assets/'))return new Response(readFileSync(asset(url.pathname)))
    if(subscriptions&&url.pathname==='/api/report-delivery'){
      if(opts.method==='POST'){
        assert.equal(opts.headers['X-CSRF-Token'],session.csrf)
        const body=JSON.parse(opts.body)
        assert.deepEqual(body,{binding:'personal',revision:schedule.revision,confirm:true,day:writes.length===0,
          week:false,month:true,daily_time:'09:30',excel:writes.length===0,low_balance:false})
        writes.push(body.excel)
        schedule={...schedule,day:body.day,excel:body.excel,revision:body.revision+1,receipts:body.excel?
          [{kind:'excel',status:'accepted',day:'2026-12-20',message:'文件已受理'}]:[]}
      }
      return Response.json(schedule)
    }
    if(url.pathname==='/api/employee/feishu'){
      if(subscriptions){
        assert.notEqual(opts.method,'POST')
        return Response.json({name:'员工＊',eligible:true,enabled:true,can_send:true,bound:true,stage:'bound',
          setup:{personal:true,managed:true,configured:true,site:true,bot:true,reports:true,ads:true}})
      }
      assert.equal(url.search,'')
      assert.equal(opts.headers['X-CSRF-Token'],session.csrf)
      assert.equal(opts.cache,'no-store')
      const body=opts.method==='POST'?JSON.parse(opts.body):null
      if(body?.action==='setup_start'&&!round)await new Promise(resolve=>{releaseStart=resolve})
      if(body?.action==='setup_check'){
        writes.push(body.action)
        assert.equal(configured,true)
        assert.deepEqual(body,{action:'setup_check'})
        return Response.json({checks:{send:true,redirect:true}})
      }
      const registration=body?register(body):undefined
      const setup=preview?{personal:false}:{personal:true,managed:true,configured,site:configured,
        company:configured?company:'',bot:true,reports:true,ads:true}
      return Response.json({registration,setup,eligible:!preview,enabled:configured,bound:false,stage:'idle'})
    }
    assert.notEqual(opts.method,'POST','Unexpected write to '+url.pathname)
    return Response.json(url.pathname==='/api/session'?session:{})
  }catch(error){errors.push(error.message);throw error}
}

const page=()=>document.querySelector('main [data-workspace-page]')
const q=selector=>page()?.querySelector(selector)??null
const text=()=>page()?.textContent||''
const qr=()=>q('svg[aria-label="飞书机器人配置二维码"] path')?.getAttribute('d')
async function until(fn,label){
  for(let n=0;n<240;n++){
    assert.deepEqual(errors,[])
    const result=fn()
    if(result)return result
    await wait(25)
  }
  assert.fail('未出现 '+label+'。'+text().slice(0,400))
}
async function click(label){
  const btn=await until(()=>[...page().querySelectorAll('button')]
    .find(b=>!b.disabled&&b.textContent.includes(label)),label)
  btn.click()
}
async function start(){
  const check=await until(()=>q('[name=confirm]'),'确认接入')
  assert.equal(q('[name=company]'),null)
  assert.equal(q('[name=appSecret]'),null)
  assert.equal(check.checked,false)
  assert.equal(check.required,true)
  assert.equal(check.form.checkValidity(),false)
  check.click()
  const submit=await until(()=>q('button[type=submit]:enabled'),'扫码配置按钮')
  submit.click()
  const path=await until(qr,'本地 SVG 二维码')
  assert.ok(path.length>1000)
  for(const s of [document.body.innerHTML,location.href,JSON.stringify(localStorage),JSON.stringify(sessionStorage)]){
    assert.ok(!s.includes('QR-FIXTURE-')&&!s.includes(id))
  }
  return path
}
async function main(){
  await import(asset(document.querySelector('script[type=module]').src))
  if(subscriptions){
    const excel=()=>q('input[aria-describedby="ea-excel-privacy"]')
    await until(excel,'Excel 明细订阅')
    assert.equal(excel().checked,false)
    excel().click()
    await until(()=>text().includes('将同时发送 Excel 明细'),'明细确认提示')
    await click('确认保存个人订阅')
    await until(()=>text().includes('已保存个人订阅')&&text().includes('文件已受理'),'回读订阅和文件回执')
    assert.equal(excel().checked,true)
    await click('停订消耗日报')
    await until(()=>!excel()&&text().includes('将停发 Excel 明细'),'日报联动停订')
    await click('确认保存个人订阅')
    await until(()=>text().includes('日报未订阅')&&text().includes('已保存个人订阅'),'回读停订状态')
    assert.deepEqual(writes,[true,false])
    assert.equal(schedule.month,true)
    console.log('通过 · 本人勾选 Excel、确认保存、文件回执、停订日报并保留月报')
    return
  }
  await until(()=>q('.workspace-head h1')?.textContent==='飞书应用接入','企业接入主界面')
  assert.equal(document.querySelector('dialog[open]'),null)
  if(preview){
    await until(()=>text().includes('个人管理员'),'共享管理员提示')
    assert.equal(q('input, form, svg[aria-label="飞书机器人配置二维码"]'),null)
    assert.deepEqual(writes,[])
    console.log('通过 · 共享 preview 无法配置飞书机器人')
    return
  }
  if(manual){
    await click('已有应用，手动接入')
    const secret=await until(()=>q('[name=appSecret]'),'已有应用凭证')
    assert.equal(q('[name=company]'),null)
    assert.equal(secret.type,'password')
    q('[name=appId]').value='cli_fixture'
    secret.value='local-only-fixture'
    const check=q('[name=confirm]')
    assert.equal(check.form.checkValidity(),false)
    await click('验证并接入飞书')
    assert.deepEqual(writes,[])
    check.click()
    await click('验证并接入飞书')
    await until(()=>text().includes(company+' · 已接入'),'手动接入成功')
    assert.deepEqual(writes,['configure'])
    assert.equal(secret.value,'')
    assert.equal(q('[name=appSecret]'),null)
    assert.equal(q('[name=company]'),null)
    console.log('通过 · 已有应用只提交应用凭证和确认，接入后清空密钥')
    return
  }
  const prompts=[]
  let leave=false
  w.confirm=message=>{prompts.push(message);return leave}
  const atSetup=()=>page()?.getAttribute('aria-label')==='飞书应用接入'
  const settings=async()=>{
    const item=[...document.querySelectorAll('aside.rail button')].find(b=>b.textContent.trim()==='设置')
    assert.ok(item&&!item.disabled)
    item.click()
    await wait(50)
  }
  await until(()=>q('[name=confirm]'),'初次接入表单')
  assert.equal(q('[name=company]'),null)
  await settings()
  await until(()=>page()?.getAttribute('aria-label')==='账号与数据','普通浏览直接离开')
  w.history.back()
  await until(atSetup,'退回接入页面')
  const starting=start()
  await until(()=>releaseStart&&q('button[type=submit]:disabled'),'生成二维码请求处理中')
  await settings()
  assert.ok(atSetup(),'请求未完成时阻止切换')
  assert.deepEqual(prompts,[])
  releaseStart()
  const firstCode=await starting
  await settings()
  assert.equal(prompts.length,1)
  assert.match(prompts[0],/取消本次飞书机器人配置/)
  assert.equal(qr(),firstCode,'取消离开后保留原二维码')
  assert.deepEqual(writes,['setup_start'])
  await click('取消配置')
  await until(()=>!qr()&&q('[name=confirm]'),'取消并返回')
  await wait(1150)
  assert.deepEqual(writes,['setup_start','setup_cancel'])
  await start()
  await until(()=>q('[role=alert]')?.textContent.includes(denied),'拒绝授权后提示重试')
  assert.equal(qr(),undefined)
  await start()
  leave=true
  await settings()
  await until(()=>page()?.getAttribute('aria-label')==='账号与数据'&&writes.at(-1)==='setup_cancel','确认离开后取消二维码')
  assert.equal(prompts.length,2)
  leave=false
  w.history.back()
  await until(atSetup,'确认离开后返回接入页')
  const path=await start()
  await until(()=>polls===1,'首次轮询')
  await wait(100)
  assert.equal(qr(),path)
  await until(()=>polls===2&&!qr(),'扫码完成后隐藏二维码')
  await until(()=>text().includes(blocked),'等待企业审批')
  assert.equal(qr(),undefined)
  await settings()
  assert.equal(prompts.length,3)
  assert.ok(atSetup()&&text().includes(blocked),'待审批时保留接入状态')
  await wait(1150)
  assert.equal(polls,3)
  await click('我已处理，重新检测')
  await until(()=>text().includes(company+' · 已接入'),'接入成功')
  assert.ok([...page().querySelectorAll('code')].some(el=>el.textContent===location.origin+'/#feishu'))
  assert.equal(q('[name=appSecret]'),null)
  const provider=()=>q('.fs-provider [role=status]')?.textContent||''
  assert.match(provider(),/缺少权限.*未核实/)
  await click('检测飞书权限')
  await until(()=>/已核对.*已核对/.test(provider()),'飞书授权及重定向地址复检')
  await click('我的飞书')
  await until(()=>text().includes('扫码绑定飞书'),'独立的员工绑定入口')
  assert.equal(page().getAttribute('aria-label'),'我的飞书')
  assert.equal(document.querySelector('dialog[open]'),null)
  assert.equal(prompts.length,3,'完成后不再询问')
  assert.deepEqual(writes,['setup_start','setup_cancel','setup_start','setup_poll',
    'setup_start','setup_cancel',
    'setup_start','setup_poll','setup_poll','setup_poll','setup_poll','setup_check'])
  console.log('通过 · 管理员扫码配置、切换保护、取消、拒绝重试、待审批复检、员工绑定入口，未发送消息')
}
try{await main();assert.deepEqual(errors,[]);w.close();process.exit(0)}
catch(error){console.error(error);w.close();process.exit(1)}
