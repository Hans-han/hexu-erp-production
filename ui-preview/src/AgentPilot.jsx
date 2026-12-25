import AgentBrand from './AgentBrand.jsx'
import React,{useEffect,useRef,useState} from 'react'
import {Button,Tag} from './ui.jsx'
import {post} from './liveApi.js'
import AgentResult from './AgentResult.jsx'
import AgentKeyPanel from './AgentKeyPanel.jsx'
import {IconPaperclip,IconSparkles,IconX} from '@tabler/icons-react'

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

const examples=['本周演示品牌A每天广告消耗','哪几天没同步？','查订单 DEMO-1001','查库存 DEMO-SKU','查 DEMO-SKU 的成本价']

export default function AgentPilot({session,real=false,scoped=false,role,live=false}){
 const [work,setWork]=useState(null)
 const [question,setQuestion]=useState(''),[turns,setTurns]=useState([]),[error,setError]=useState(''),[busy,setBusy]=useState(false)
 const [file,setFile]=useState(null)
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
 function clear(){request.current?.abort();request.current=null;context.current=null;setTurns([]);setError('');setBusy(false);removeFile()}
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
   if(e.status===403||e.status===401){context.current=null;setTurns([]);removeFile()}
   setError(e.message)
  }finally{if(request.current===ticket){request.current=null;setBusy(false)}}
 }
 async function ask(text){
  if(request.current||!text.trim())return
  if(real&&/开票|核对|检验|按品牌|档案差异|品牌异常|核价转办/.test(text)&&!/成本|利润|毛利|供货价|底价|进价|改价|库存|物流|cost/i.test(text)){
   setWork({text});setQuestion('');return
  }
  const ticket=new AbortController();request.current=ticket
  setBusy(true);setError('')
  try{
   const result=await post('/api/agent/chat',{message:text.trim(),...(context.current?{context:context.current}:{})},{signal:ticket.signal})
   if(ticket.signal.aborted)return
   if(result.context)context.current=result.context
   setTurns(old=>[...old.slice(-7),{text,result}]);setQuestion('')
  }catch(e){
   if(ticket.signal.aborted)return
   if(e.status===403||e.status===401){context.current=null;setTurns([])}
   setError(e.message)
  }finally{if(request.current===ticket){request.current=null;setBusy(false)}}
 }
 const detail='把订单 DEMO-1001 的明细列成表'
 const latest=turns.at(-1)?.result?.card
 const salesOnly=real&&role==='sales'
 const suggestions=salesOnly?['我的订单','把订单状态做成图表','待审核订单','审核中订单']:real?['最近10行销售单明细','画订单审核状态分布图','画千川广告日耗趋势','发货在途物流','查商品库存','最新订单成本']:role==='sales'?[detail,examples[2]]:[...examples.slice(0,scoped?1:5).filter(text=>text!==examples[1]),...(!scoped?[detail]:[]),
  ...(live&&role==='admin'?['用吉客云本地快照列出一笔订单','核验吉客云 CLI 连接','核验千川 MCP 连接']:[])]
 if(real&&work)return <AgentBrand session={session} text={work.text} close={()=>setWork(null)}/>
 return <section className="stack ea-conversation agent-chat" aria-label="Agent 对话试点">
  <div className="agent-top">
   <div className="between"><div className="agent-identity"><span className="agent-sparkle"><IconSparkles size={17} aria-hidden="true"/></span><strong>Agent 对话</strong> <Tag tone="blue">只读</Tag></div>
    {turns.length>0&&<Button kind="link" onClick={clear}>清空对话</Button>}</div>
   <small>{session?.full_suite?'ERP 数据查询 · 按当前账号权限读取，支持品牌筛选和核价转办。':real?'DeepSeek V4.1 Flash · 只读。仅发送受控查询类别，单号、金额和结果留在本机。':live?'真实 DeepSeek API · 测试账套。标明来源的 ERP 快照只在本机处理。':'本机 Harness · 模拟账套。'} {real?'请勿在对话中输入密钥。':'请勿输入真实业务数据或密钥。'}</small>
  </div>
  {real&&<button className="ab-entry" disabled={busy} onClick={()=>setWork({text:''})}>品牌与核价工作台 <span>看差异 · 转办 · 开票 →</span></button>}
  {!session?.full_suite&&live&&role==='admin'&&<AgentKeyPanel/>}
  {!turns.length&&<div className="agent-start">
   <h3>{salesOnly?'查询授权范围内的订单':real?'查询吉客云订单、物流和库存':'在对话里查数、看表、继续追问'}</h3>
   <p>{salesOnly?'可按单号、网店单号或「商品名称」查明细，也可把本人订单状态画成图。只显示已授权订单。':real?'可以直接说想看什么表或什么图，例如「画订单审核状态分布图」。订单明细默认显示前 10 行。':role==='sales'?'查看你负责的订单明细，再按状态筛选或按数量排序。':'可查订单、广告日耗与已授权数据。金额和合计由 ERP 计算。'}</p>
   <div className="row ea-examples">{suggestions.map(text=><Button key={text} kind="soft" disabled={busy} onClick={()=>ask(text)}>{text}</Button>)}</div>
  </div>}
  <div className="agent-thread" aria-live="polite">
   {turns.map(({text,result},index)=><article className="ea-turn stack" key={index}>
    <p className="ea-question">{text}</p><p className="ea-answer">{result.answer}</p>
    {result.image&&<AttachmentPreview image={result.image}/>}
    {result.card&&<AgentResult card={result.card} preferChart={/画.*图|图表|趋势|折线|柱状|柱形|分布图/.test(text)}/>}
    {real&&result.runtime==='harness-real'&&result.model_version==='DeepSeek-V4.1-Flash-1214'&&<small className="agent-file-note">DeepSeek V4.1 Flash · Harness · ERP 本机数据</small>}
   </article>)}
   {busy&&<p role="status" className="agent-working">正在核对权限并读取数据…</p>}
   {error&&<p className="ea-alert" role="alert">{error}</p>}
  </div>
  <div className="agent-compose">
   {latest?.kind==='order-lines'&&<div className="row ea-examples"><Button kind="soft" disabled={busy} onClick={()=>ask('只看待发货，按数量从大到小排')}>只看待发货并按数量排序</Button></div>}
   {latest?.kind==='spend'&&<div className="row ea-examples"><Button kind="soft" disabled={busy} onClick={()=>ask(examples[1])}>{examples[1]}</Button></div>}
   <div className={'agent-compose-glow'+(busy?' is-busy':'')}>
    <form className="ea-entry" onSubmit={e=>{e.preventDefault();file?upload(file):ask(question)}}>
     <input ref={fileInput} type="file" hidden accept=".xlsx,.png,.jpg,.jpeg" aria-label="选择附件文件" onChange={pickFile}/>
     {!session?.full_suite&&!salesOnly&&<Button kind="soft" className="agent-attach" aria-label="添加附件" title="添加 Excel 或图片" disabled={busy} onClick={()=>fileInput.current?.click()}><IconPaperclip size={18} aria-hidden="true"/></Button>}
     <input autoComplete="off" aria-label="Agent 问题" value={question} maxLength={160} onChange={e=>setQuestion(e.target.value)} disabled={!!file} placeholder={file?'附件处理完成后可继续查数':salesOnly?'查本人订单，或让助手画状态图':real?'例如：画千川广告日耗趋势':'输入查询，或接着追问'}/>
     <Button kind="primary" type="submit" disabled={busy||(!file&&!question.trim())}>{busy?'查询中…':file?'处理附件':'查询'}</Button>
    </form>
    {file&&<div className="agent-file-chip"><span>{file.name}</span><Button kind="link" aria-label="移除附件" disabled={busy} onClick={removeFile}><IconX size={15} aria-hidden="true"/></Button></div>}
   </div>
   {!session?.full_suite&&!salesOnly&&<small className="agent-file-note">Excel（.xlsx）、PNG、JPEG · 每次 1 个，最大 2 MiB · 本机预览与汇总，不发给模型。图片可预览，若本机识别可用则补充文字。</small>}
  </div>
 </section>
}
