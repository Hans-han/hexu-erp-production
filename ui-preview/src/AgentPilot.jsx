import {dayGroup,displayTime} from './historyDays.js'
import './employeeAssistant.css'
import './brief.css'
import {navigationIntent,timeRequest,isBusinessReview,adQuery,matchesSelection} from './assistantIntent.js'
import {dailyTimes} from './feishuSchedule.js'
import {beijingToday} from './brandWeeks.js'
import AssistantBoard,{ActionList} from './AssistantBoard.jsx'
import AgentBrand from './AgentBrand.jsx'
import React,{useEffect,useRef,useState} from 'react'
import {Button,Tag} from './ui.jsx'
import {canVisit} from './moduleAccess.js'
import {post} from './liveApi.js'
import AgentResult from './AgentResult.jsx'
import AgentKeyPanel from './AgentKeyPanel.jsx'
import {IconPaperclip,IconSparkles,IconX} from '@tabler/icons-react'

const AgentUsage=React.lazy(()=>import('./AgentUsage.jsx'))

const fileLimit=2*1024*1024
const fileTypes=/\.(xlsx|png|jpe?g)$/i
const imageTypes=new Set(['image/png','image/jpeg'])

async function encodeFile(file){
 const bytes=new Uint8Array(await file.arrayBuffer())
 let binary=''
 for(let i=0;i<bytes.length;i+=0x8000)binary+=String.fromCharCode(...bytes.subarray(i,i+0x8000))
 return btoa(binary)
}

function AttachmentPreview({image}){
 if(!imageTypes.has(image?.mime)||typeof image.base64!=='string'||!image.base64||
   image.base64.length>Math.ceil(fileLimit/3)*4||!/^[A-Za-z0-9+/]+={0,2}$/.test(image.base64)||
   !Number.isInteger(image.width)||!Number.isInteger(image.height)||image.width<=0||image.height<=0)return null
 return <figure className="agent-image-preview">
  <img src={`data:${image.mime};base64,${image.base64}`} alt="上传图片预览" width={image.width} height={image.height} loading="lazy"/>
  <figcaption>{image.width} × {image.height} · 图片预览 · 本机处理</figcaption>
 </figure>
}

function DispatchConfirmation({onDone,disabled}){
 const [step,setStep]=useState('preview')
 const [message,setMessage]=useState('')
 const locked=useRef(false)
 async function run(){
  if(locked.current||disabled)return
  locked.current=true
  setStep('running')
  try{
   const result=await post('/api/local/auto-review',{action:'run'})
   setMessage(result.message);setStep('done')
   onDone(result)
  }catch(e){setMessage(e.message);setStep('preview')}
  finally{locked.current=false}
 }
 return <div className="row">
  {step==='preview'&&<Button kind="soft" disabled={disabled} onClick={()=>{setMessage('');setStep('confirm')}}>重新校对并分配</Button>}
  {step==='confirm'&&<><small>按最新负责人重算近 30 天全部完单。只更新本地任务，不会提交财务。</small><Button disabled={disabled} kind="primary" onClick={run}>确认分配</Button><Button kind="link" onClick={()=>setStep('preview')}>取消</Button></>}
  {step==='running'&&<small role="status">正在核对整单与销售权限…</small>}
  {message&&<small role="status">{message}</small>}
 </div>
}

const examples=['本周演示品牌A每天广告消耗','哪几天没同步？','查订单 DEMO-1001','查库存 DEMO-SKU','查 DEMO-SKU 的成本价']

export default function AgentPilot({session,previewDesk,navigate,activeRoute,dockVisible=true,docked=false,real=false,scoped=false,role,live=false}){
 const multi=real&&(session.localContext==='acceptance'||session.reportAutomation===true)
 const attachments=multi&&session.localContext!=='acceptance'?false:multi?role==='admin'||session.modules?.includes('materials'):!docked&&!session?.full_suite&&!(real&&role==='sales')
 const [history,showHistory]=useState(null), [search,setSearch]=useState('')
 const [usage,setUsage]=useState(false)
 const [work,setWork]=useState(null)
 const [question,setQuestion]=useState(''),[turns,setTurns]=useState([]),[error,setError]=useState(''),[busy,setBusy]=useState(false)
 const [file,setFile]=useState(null)
 const [panel,selectPanel]=useState(null)
 const [large,isLarge]=useState(()=>window.innerWidth>=1200)
 useEffect(()=>{
  const resized=()=>isLarge(window.innerWidth>=1200)
  window.addEventListener('resize',resized)
  return ()=>window.removeEventListener('resize',resized)
 },[])
 const inline=!docked||!large
 const showBoard=dockVisible&&panel
 const current=panel||turns.at(-1)?.result
 const actor=real&&role==='admin'&&!session.ad_scoped&&session.modules==null
 const advertising=actor&&session.agent_feed&&session.desk_access?.includes('/api/ad-monitor')
 function display(r){
  selectPanel(r);setWork(null)
  if(r&&docked&&large)window.scrollTo({top:0,behavior:'instant'})
 }
 function deliver(text,result){
  setTurns(old=>[...old.slice(-7),{text,result}])
  display(result.card?.kind==='brief'||result.ad||result.owner!=null?result:null)
  setQuestion('');showHistory(null)
 }
 function visit(route,day){
  if(navigate?.(route,day)!==false)display(null)
 }
 useEffect(()=>{if(docked)display(null)},[activeRoute])
 const thread=useRef(null)
 useEffect(()=>{
  if(docked&&thread.current)thread.current.scrollTop=thread.current.lastElementChild?.offsetTop||0
 },[turns,busy,error,docked])
 const context=useRef(null), request=useRef(null),fileInput=useRef(null)
 function removeFile(){setFile(null);if(fileInput.current)fileInput.current.value=''}
 function pickFile(event){
  const selected=event.target.files?.[0]
  if(!selected)return
  if(!fileTypes.test(selected.name)||!selected.size||selected.size>fileLimit){
   removeFile();setError('请选择不超过 2 MiB 的 .xlsx、PNG 或 JPEG 文件。');return
  }
  setFile(selected);setError('')
 }
 useEffect(()=>()=>request.current?.abort(),[])
 function clear(){display(null);request.current?.abort();request.current=null;context.current=null;setTurns([]);setError('');setBusy(false);removeFile()}
 async function upload(selected){
  if(request.current||!selected)return
  const ticket=new AbortController();request.current=ticket
  setBusy(true);setError('')
  try{
   const base64=await encodeFile(selected)
   if(ticket.signal.aborted)return
   const result=await post('/api/agent/file',{filename:selected.name,base64},{signal:ticket.signal})
   if(ticket.signal.aborted)return
   setTurns(old=>[...old.slice(-7),{text:'附件：'+selected.name,result}]);removeFile()
  }catch(e){
   if(ticket.signal.aborted)return
   if(e.status===403||e.status===401){display(null);context.current=null;setTurns([]);removeFile()}
   setError(e.message)
  }finally{if(request.current===ticket){request.current=null;setBusy(false)}}
 }
 const canReview=session&&canVisit(session,{page:'auto-review'})
 function reviewBatch(source,text='校对这批订单'){
  if(!canReview||!matchesSelection(source)){
   setError('请先打开有权限的订单明细表，整单校对只处理当前展示的 1 至 50 行。')
   return
  }
  return recall('reviewBatch',source.ref,{proof:source.card.proof,text})
 }
 async function recall(brief,ref='',options={}){
  if(request.current)return
  const ticket=new AbortController();request.current=ticket;setBusy(true);setError('')
  try{
   const batch=brief==='reviewBatch'
   const payload=batch?{batch:'review',ref,proof:options.proof}:{brief,ref,...options}
   const data=await post('/api/agent/chat',payload,{signal:ticket.signal})
   if(ticket.signal.aborted)return
   if(batch||brief==='restore'||brief==='drill'){
    context.current=null;deliver(batch?options.text:data.question,data)
   }else if(brief==='star'||brief==='delete'){
    if(brief==='delete'&&ref===panel?.ref)display(null)
    if(brief==='delete')setTurns(old=>old.filter(turn=>turn.result.ref!==ref))
    showHistory(old=>old&&({...old,history:old.history.flatMap(h=>h.id!==ref?[h]:brief==='delete'||old.stars?[]:[{...h,star:!h.star}])}))
   }else{
    if(brief==='clear'){display(null);setTurns([]);context.current=null;setSearch('')}
    showHistory({...data,stars:!!options.stars,search:options.search||'',history:options.before?[...history.history,...data.history]:data.history})
   }
  }catch(e){if(!ticket.signal.aborted){if([403,401].includes(e.status)){clear();showHistory(null)}setError(e.message)}}
  finally{if(request.current===ticket){request.current=null;setBusy(false)}}
 }
 async function ask(text){
  if(request.current||!text.trim())return
  const direct=real&&docked&&/^(?:请|帮我|请帮我)?(?:打开|跳转到?|进入|去|查看)?(?:批量核价|核价|批量开票)(?:页面|模块|预览|工作台)?[。！]?$/.test(text.trim())
  let schedule,ad
  const nav=real&&navigate&&!direct&&navigationIntent(text)
  const owner=actor&&session.localContext==='acceptance'&&isBusinessReview(text)&&!nav&&!/成本|毛利|利润|修改|删除|推送|提交|发送|每天/.test(text)
  try{
   schedule=multi&&timeRequest(text)
   if(advertising&&!nav&&!owner&&!schedule)ad=adQuery(text,beijingToday(),current?.ad)
  }catch(e){setError(e.message);return}
  if(ad||owner){
   setError('');context.current=null
   if(owner&&!/今天|今日|昨天|昨日|近7天|近30天/.test(text)&&/月|季度|去年|上周|\d/.test(text)){setError('经营晨报支持今天、昨天、近7天和近30天。');return}
   deliver(text,ad?{ad,answer:ad.exportReady?'请在排行中下载 Excel。导出前会复查账户归属和金额。':ad.day+' · 按客户核对标准与全域推广。标记待核的金额没有算作零。'}:
     {owner:/近30天/.test(text)?30:/近7天/.test(text)?7:/今天|今日/.test(text)?0:1,answer:'已将完单、广告、应收差异和库存待办放在同一张经营晨报里。'})
   return
  }
  const suggestedTime=schedule?.time
  const prev=current?.ref
  const reschedule=schedule&&(!schedule.query||/^(?:把|给我|将)?(?:这份|这个|这张|当前|刚才的)?(?:报表|报告|数据|表格)?(?:发给我|推送给我|提醒我|发送|推送|发我|订阅|给我发)?[。！]?$/.test(schedule.query))
  if(advertising&&schedule&&((current?.ad&&reschedule)||/广告|千川|素材/.test(schedule.query))){
   if(/不要|别|关闭|取消|停用|发给他|群发|所有人/.test(text)){setError('请在飞书日报设置中核对接收人与启停状态。');return}
   if(!dailyTimes.includes(suggestedTime)){setError('广告日报可选每天 09:30 至 23:45，按 15 分钟间隔。');return}
   const proposal=current?.ad&&reschedule?current.ad:adQuery('昨天千川消耗前十',beijingToday())
   context.current=null;setError('')
   deliver(text,{ad:{...proposal,reportTime:suggestedTime,exportReady:false},answer:'已准备每日 '+suggestedTime+' 的标准广告日报设置。当前排行条件不随订阅发送，尚未启用。'})
   return
  }
  if(reschedule){
   if(!prev||current.card?.kind!=='brief'||current.card.invoice){setError('请先打开一份可订阅的订单报表。广告日报请从飞书日报设置。');return}
   deliver(text,{...current,suggestedTime,answer:'已准备每天 '+suggestedTime+' 的订阅。选择接收方式并保存后生效。'})
   return
  }
  if(schedule&&/广告|千川|素材|经营晨报/.test(text)){setError('广告日报请从飞书日报设置，订单报表可在这里订阅。');return}
  if(real&&session?.localContext==='acceptance'&&/这批|这组|这些订单|刚才|当前明细|这张表|上面(?:这|的)/.test(text)&&/校对|匹配率|送审|推给财务|异常订单|自动匹配/.test(text)){
   if(/不想|别|不要|删除|审批|通过审核|改价|核销|回写|提交|执行|直接开票|自动派单|分配|成本|毛利|利润|供货|修改|退款|昨天|今天|按品牌|只看|\d/.test(text)||schedule){
    setError('本批只支持预览校对结果。如要调整范围，请先重新筛选明细。分配和送审需另行确认。');return
   }
   return reviewBatch(current,text)
  }
  if(matchesSelection(current)&&/这批|这些|刚才|当前/.test(text)&&/核价|核对|开票申请|送审/.test(text)&&!/修改|自动|不要|直接开票|删除/.test(text)){
   display(current);setWork({sourceReport:current,text:'核对'});setError('');setQuestion('');return
  }
  const follow=prev&&/这批|这些|上面|刚才|继续|改成|改为|换成|只看|再|按|导出|做成|生成|画|报告|下载|开票资料|开票信息|饼图|柱状图|折线图|热力图|表格|摘要|PDF|Excel/i.test(text)
  const topic=text.normalize('NFKC').replace(/[\s?。,，!、]+/g,'')
  const finance=real&&session?.localContext==='acceptance'&&(
   /自动校对|整单校对|自动匹配|异常分配|异常派单|分配异常|异常订单|我的异常|未分配订单|待分配订单|待复核订单|订单异常|销售派单|匹配率|待处理异常/.test(topic)||
   /财务待审|待审核?(?:的)?(?:工单|开票|发票)|(?:开票|发票)(?:申请)?(?:的)?待审|财务审核|开票预检|财务校对|开票前校对|送审|推给财务|推送到?财务|报价差异|客户报价|客户专属价|价格档案|报价匹配|报价和退款|报价与退款|退款差异|退款初筛|退款校对|退款成功|退款匹配|退款和报价|退款与报价|售后差异/.test(topic)||
   (!/订单|销售单|吉客云/.test(topic)&&/待审核?(?:为什么|为何|怎么|是|为|有|数量)/.test(topic)))
  const brief=multi&&!nav&&!direct&&!finance&&!/核价|转办|档案差异|品牌异常|物流|广告|千川|库存|成本|核对|检验|开票申请/.test(text)&&
    (follow||/订单|销售额|销售金额|经营|品牌|业绩|开票信息|开票资料|开票明细|销量|单量/.test(text))
  if(real&&docked&&/^(?:把)?(?:这批|这组|这些订单|刚才的订单)(?:订单)?(?:去|跳转|批量)?核价$/.test(text.trim())){
   const ids=turns.at(-1)?.result?.pricing_lines
   if(role!=='admin'||!ids?.length){setError(role==='sales'?'请在品牌工作台转管理员核价。':'请先筛选订单明细。');return}
   previewDesk('batch',ids);setQuestion('');return
  }
  if(real&&!brief&&!direct&&!finance&&/这批|这组|这些订单/.test(text)&&/开票/.test(text)){
   setError('当前明细尚未核验开票条件。请按品牌选择可申请行，财务批量开票仅处理已审核申请。');return
  }
  if(real&&!direct&&!finance&&/开票|核价/.test(text)&&/直接开|提交|确认|修改|删除|写入|自动/.test(text)){
   setError('只能打开预览，不能通过对话提交或修改。');return
  }
  if(real&&!nav&&!brief&&!direct&&!finance&&/开票|核对|检验|按品牌|档案差异|品牌异常|核价转办/.test(text)&&!/成本|利润|毛利|供货价|底价|进价|改价|库存|物流|cost/i.test(text)){
   setWork({text});setQuestion('');return
  }
  const ticket=new AbortController();request.current=ticket
  setBusy(true);setError('')
  try{
   if(nav){
    const response=await post('/api/agent/chat',nav==='list'?{nav}:{nav,message:text.trim()},{signal:ticket.signal})
    if(ticket.signal.aborted)return
    context.current=null
    const result={...response,actions:response.actions||[]}
    if(!result.actions.length)result.answer='没有匹配到已授权入口。可以输入「功能目录」查看可用功能。'
    deliver(text,result)
    if(nav==='suggest'&&result.actions.length===1&&/打开|进入|跳转|带我去|切换到/.test(text))visit(result.actions[0].route)
    return
   }
   const result=await post('/api/agent/chat',brief?{brief:'ask',message:schedule?schedule.query.replace('报表','报告'):text.trim(),ref:follow&&!schedule?prev:''}:{message:text.trim(),...(!finance&&context.current?{context:context.current}:{})},{signal:ticket.signal})
   if(ticket.signal.aborted)return
   if(brief&&suggestedTime&&result.card)result.suggestedTime=suggestedTime
   showHistory(null);context.current=result.context||null
   if(direct&&role==='admin'&&['pricing_preview','invoice_preview'].includes(result.preview))
    previewDesk(result.preview==='pricing_preview'?'batch':'bulk')
   deliver(text,result)
  }catch(e){
   if(ticket.signal.aborted)return
   if(e.status===403||e.status===401){display(null);context.current=null;setTurns([])}
   setError(e.message)
  }finally{if(request.current===ticket){request.current=null;setBusy(false)}}
 }
 const detail='把订单 DEMO-1001 的明细列成表'
 const latest=turns.at(-1)?.result?.card
 const salesOnly=real&&role==='sales'
 const suggestions=salesOnly?['订单明细','把订单状态做成图表','待审核订单','审核中订单']:real?[...(session?.localContext==='acceptance'&&role==='admin'?['财务待审核有多少行','客户报价差异','退款差异怎么处理']:[]),'最近10行销售单明细','画订单审核状态分布图','画千川广告日耗趋势','发货在途物流','查商品库存','最新订单成本']:role==='sales'?[detail,examples[2]]:[...examples.slice(0,scoped?1:5).filter(text=>text!==examples[1]),...(!scoped?[detail]:[]),
  ...(live&&role==='admin'?['用吉客云本地快照列出一笔订单','核验吉客云 CLI 连接','核验千川 MCP 连接']:[])]
 if(real&&work&&!work.sourceReport)return <AgentBrand session={session} text={work.text} close={()=>setWork(null)}/>
 const position=turns.findIndex(t=>t.result===panel)
 const previous=turns.slice(0,Math.max(0,position)).reverse().find(t=>t.result.card?.kind==='brief'||t.result.ad||t.result.owner!=null)
 const board=showBoard&&<AssistantBoard key={position+'-'+(panel.ref||JSON.stringify(panel.ad)||panel.owner)+'-'+(panel.suggestedTime||'')}
   result={panel} {...{session,ask,docked,previous,work,setWork,busy}} reviewBatch={canReview?reviewBatch:null} navigate={visit}
   close={()=>work?setWork(null):display(null)} back={()=>display(previous.result)}
   drill={(r,index)=>recall('drill',r.ref,{proof:r.card.proof,index})}/>
 return <section className="stack ea-conversation agent-chat" aria-label="Agent 对话试点">
  {(!docked||!multi)&&<div className="agent-top">
   <div className="between"><div className="agent-identity"><span className="agent-sparkle"><IconSparkles size={17} aria-hidden="true"/></span><strong>{docked?'按账号权限查询':'Agent 对话'}</strong> <Tag tone="info">{real?'提交前确认':'只读'}</Tag></div>
    {turns.length>0&&<Button kind="link" onClick={clear}>{multi?'清屏':'清空对话'}</Button>}</div>
   <small>{session?.localRules?'本地规则查询 · 吉客云历史数据，未调用外部模型。':session?.full_suite?'ERP 数据查询 · 按当前账号权限读取，支持品牌筛选和核价转办。':real?'DeepSeek · 仅传查询类别与展示关键词。订单、金额和附件留在本机。':live?'真实 DeepSeek API · 测试账套。标明来源的 ERP 快照只在本机处理。':'本机 Harness · 模拟账套。'} {real?'请勿在对话中输入密钥。':'请勿输入真实业务数据或密钥。'}</small>
  </div>}
  {multi&&docked&&<small className="ac-runtime">{session.localRules?'本机验收 · 按权限查询，未调用外部模型':'按账号权限查询 · 提交前确认'} · 勿输入密钥</small>}
  {multi&&session.localContext==='acceptance'&&usage&&<React.Suspense fallback={<small>加载用量…</small>}><AgentUsage close={()=>setUsage(false)}/></React.Suspense>}
  {multi&&<div className="br-history">
   <button disabled={busy} onClick={()=>history?showHistory(null):(setSearch(''),recall('list'))}>{history?'收起历史':'历史与收藏'}</button>
   <button disabled={busy} onClick={()=>{clear();setQuestion('');showHistory(null)}}>新对话</button>
   {session.localContext==='acceptance'&&<button disabled={busy} onClick={()=>setUsage(true)}>用量与费用</button>}
   {history&&<>
    <small>仅自己可见 · 打开报表自动更新，固定日期不变</small>
    <form onSubmit={e=>{e.preventDefault();recall('list','',{stars:history.stars,search})}}>
     <input aria-label="搜索历史" placeholder="搜索历史问题" maxLength={160} value={search} onChange={e=>setSearch(e.target.value)}/>
     <button disabled={busy}>搜索</button>
     <button type="button" disabled={busy} aria-pressed={history.stars} onClick={()=>recall('list','',{stars:!history.stars,search})}>{history.stars?'看全部':'只看收藏'}</button>
    </form>
    {!history.history.length&&!history.before&&<small>{history.search?'没有匹配记录':history.stars?'暂无收藏':'暂无记录'}</small>}
    {history.history.map((h,i)=><React.Fragment key={h.id}>
     {(!i||dayGroup(h.created)!==dayGroup(history.history[i-1].created))&&<strong className="br-day">{dayGroup(h.created)}</strong>}
     <div>
     <button aria-label={h.star?'取消收藏':'收藏'} disabled={busy} onClick={()=>recall('star',h.id)}>{h.star?'★':'☆'}</button>
     <button disabled={busy} onClick={()=>recall('restore',h.id)}>{h.text}<small>{displayTime.format(new Date(h.created))}</small></button>
     <button aria-label="删除此条历史" disabled={busy} onClick={()=>window.confirm('删除这条记录及其收藏？已存入资料空间的文件会保留。')&&recall('delete',h.id)}>×</button>
    </div></React.Fragment>)}
    {!!history.before&&<button disabled={busy} onClick={()=>recall('list','',{before:history.before,stars:history.stars,search:history.search})}>加载更早记录</button>}
    {!history.stars&&!history.search&&!!history.history.length&&<button disabled={busy} onClick={()=>window.confirm('删除本账号当前权限范围的全部未收藏记录？收藏和资料空间会保留。')&&recall('clear')}>清除未收藏记录</button>}
   </>}
  </div>}
  {real&&navigate&&<div className="ac-toolbar">
   <button disabled={busy} onClick={()=>ask('功能目录')}>功能目录</button>
   {session&&canVisit(session,{page:'auto-review'})&&<button disabled={busy} onClick={()=>ask(actor?'整单自动匹配率和异常分配情况':'我的异常订单')}>{actor?'自动校对':'我的异常'}</button>}
   {actor&&session.localContext==='acceptance'&&<button disabled={busy} onClick={()=>ask('昨天公司经营得怎么样')}>经营晨报</button>}
   {advertising&&<button disabled={busy} onClick={()=>ask('今天千川消耗前十，首发和优质素材占比')}>广告分析</button>}
   {panel&&inline&&<button onClick={()=>display(null)}>收起报表</button>}
  </div>}
  {real&&(!multi||!turns.length)&&<button className="ab-entry"  disabled={busy} onClick={()=>setWork({text:''})}>品牌与核价工作台 <span>看差异 · 转办 · 开票 →</span></button>}
  {!docked&&!session?.localRules&&!session?.full_suite&&live&&role==='admin'&&<AgentKeyPanel/>}
  {multi&&(!docked||!turns.length||current?.ref)&&<div className="br-tabs">{(current?.ref?['换成柱状图','给我这批订单明细表格','生成经营报告',...(salesOnly?[]:['整理这批开票资料'])]:['已完成订单按品牌销售额做表格','近30天订单数趋势','整理订单摘要']).map(cmd=><button key={cmd} title={cmd} disabled={busy} onClick={()=>ask(cmd)}>{docked?({'已完成订单按品牌销售额做表格':'品牌销售表','近30天订单数趋势':'近30天趋势','整理订单摘要':'订单摘要','给我这批订单明细表格':'订单明细','生成经营报告':'经营报告','整理这批开票资料':'开票资料'}[cmd]||cmd):cmd}</button>)}</div>}
  {real&&docked&&(!multi||!turns.length)&&<div className="row ea-examples">{(salesOnly?['筛选待审核订单','审核中订单']:['筛选待审核订单','打开核价',...(role==='admin'&&session?.localContext==='acceptance'?['开票预检']:[]),'打开批量开票']).map(cmd=><Button key={cmd} kind="soft" disabled={busy} onClick={()=>ask(cmd)}>{cmd}</Button>)}</div>}
  {!turns.length&&!(multi&&docked)&&<div className="agent-start">
   <h3>{salesOnly?'查询授权范围内的订单':real?'查询吉客云订单、物流和库存':'在对话里查数、看表、继续追问'}</h3>
   <p>{salesOnly?'可按单号、网店单号或「商品名称」查明细，也可画状态图。结果按本人或共享订单池的授权范围显示。':real?'可以直接说想看什么表或什么图，例如「画订单审核状态分布图」。订单明细默认显示前 10 行。':role==='sales'?'查看你负责的订单明细，再按状态筛选或按数量排序。':'可查订单、广告日耗与已授权数据。金额和合计由 ERP 计算。'}</p>
   <div className="row ea-examples">{suggestions.map(text=><Button key={text} kind="soft" disabled={busy} onClick={()=>ask(text)}>{text}</Button>)}</div>
  </div>}
  <div className="agent-thread" ref={thread} style={docked?{position:"relative"}:undefined} aria-live="polite">
   {turns.map(({text,result},index)=><article className="ea-turn stack" key={index}>
    <p className="ea-question">{text}</p><p className="ea-answer">{result.answer}</p>
    {previewDesk&&!matchesSelection(result)&&role==='admin'&&result.pricing_lines?.length>0&&<Button kind="soft" disabled={busy} onClick={()=>previewDesk('batch',result.pricing_lines)}>核价这 {result.pricing_lines.length} 行</Button>}
    {previewDesk&&role==='admin'&&result.finance_review&&<Button kind="soft" disabled={busy} onClick={()=>previewDesk('pool')}>查看财务待审核</Button>}
    {result.can_dispatch&&actor&&index===turns.length-1&&<DispatchConfirmation key={text} disabled={busy} onDone={r=>visit({page:'auto-review',filter:r.unassigned?'unassigned':'assigned'})}/>}
    {result.image&&<AttachmentPreview image={result.image}/>}
    {result.actions?.length>0&&<ActionList actions={result.actions} navigate={visit}/>}
    {(result.card?.kind==='brief'||result.ad||result.owner!=null)&&<button className="ac-open" aria-pressed={panel===result} onClick={()=>display(result)}>{panel===result?'当前报表':'查看报表'} · {result.card?.title||(result.ad?'广告分析':'经营晨报')}</button>}
    {inline&&panel===result&&board}
    {result.card&&result.card.kind!=='brief'&&<AgentResult card={result.card} preferChart={/画.*图|图表|趋势|折线|柱状|柱形|分布图/.test(text)}/>}
    {real&&result.runtime==='harness-real'&&result.model_version==='DeepSeek-V4.1-Flash-1214'&&<small className="agent-file-note">DeepSeek V4.1 Flash · Harness · ERP 本机数据</small>}
   </article>)}
   {busy&&<p role="status" className="agent-working">{history?'正在读取本机记录…':real&&!session.localRules&&!session.full_suite?'正在通过 DeepSeek 核对查询类型…':'正在核对权限并读取数据…'}<button type="button" onClick={()=>{request.current?.abort();request.current=null;setBusy(false)}}>取消</button></p>}
   {error&&<p className="ea-alert" role="alert">{error}</p>}
  </div>
  {!inline&&board}
  <div className="agent-compose">
   {panel?.ref&&<small className="ac-chip">追问范围 · {panel.card.title} · {panel.card.metrics[1]?.[1]??'待核'} 行 <button onClick={()=>{clear();setQuestion('')}}>新查询</button></small>}
   {latest?.kind==='order-lines'&&<div className="row ea-examples"><Button kind="soft" disabled={busy} onClick={()=>ask('只看待发货，按数量从大到小排')}>只看待发货并按数量排序</Button></div>}
   {latest?.kind==='spend'&&<div className="row ea-examples"><Button kind="soft" disabled={busy} onClick={()=>ask(examples[1])}>{examples[1]}</Button></div>}
   <div className={'agent-compose-glow'+(busy?' is-busy':'')}>
    <form className="ea-entry" onSubmit={e=>{e.preventDefault();file?upload(file):ask(question)}}>
     <input ref={fileInput} type="file" hidden accept=".xlsx,.png,.jpg,.jpeg" aria-label="选择附件文件" onChange={pickFile}/>
     {attachments&&<Button kind="soft" className="agent-attach" aria-label="添加附件" title="添加 Excel 或图片" disabled={busy} onClick={()=>fileInput.current?.click()}><IconPaperclip size={18} aria-hidden="true"/></Button>}
     <input autoComplete="off" aria-label="Agent 问题" value={question} maxLength={160} onChange={e=>setQuestion(e.target.value)} disabled={!!file||busy} placeholder={file?'附件处理完成后可继续查数':multi?'问订单、画图或生成报告…':salesOnly?'查授权订单，或让助手画状态图':real?'例如：画千川广告日耗趋势':'输入查询，或接着追问'}/>
     <Button kind="primary" type="submit" disabled={busy||(!file&&!question.trim())}>{busy?'查询中…':file?'处理附件':'查询'}</Button>
    </form>
    {file&&<div className="agent-file-chip"><span>{file.name}</span><Button kind="link" aria-label="移除附件" disabled={busy} onClick={removeFile}><IconX size={15} aria-hidden="true"/></Button></div>}
   </div>
   {attachments&&<small className="agent-file-note">{docked?'Excel / PNG / JPEG · 单个 2 MiB 内 · 仅本机处理':'Excel（.xlsx）、PNG、JPEG · 每次 1 个，最大 2 MiB · 本机预览与汇总，不发给模型。图片可预览，若本机识别可用则补充文字。'}</small>}
  </div>
 </section>
}
