import {ScheduleForm} from './ReportSchedule.jsx'
import React,{useEffect,useRef,useState} from 'react'
import {post} from './liveApi.js'
import {archiveRequest,localArchiveAvailable} from './localArchiveApi.js'
import Grid from './ReportGrid.jsx'
import './brief.css'
const charts=['柱状图','折线图','饼图','热力图']
const colors=['#146855','#d49247','#54ad92','#67749e','#ad7e98','#5b8b76','#c26654','#a4b358','#617883','#72a4bb','#606d42','#b1aca1']
const fmt=v=>v==null?'—':v.toLocaleString('zh-CN',{maximumFractionDigits:2})
function Plot({mode,rows,index,label,onDrill}){
 const click=useRef(onDrill);click.current=onDrill
 const ref=useRef(null),[error,fail]=useState('')
 const cells=rows.slice(0,mode==='饼图'?12:36)
 const max=Math.max(1,...cells.map(r=>Math.abs(r[index]||0)))
 const invalid=mode==='饼图'&&(!cells.some(r=>r[index]>0)||cells.some(r=>r[index]<0))
 useEffect(()=>{
  if(!ref.current||invalid)return
  let plot,cancelled=false
  import('chart.js/auto').then(({default:Chart})=>{
   if(cancelled)return
   const pie=mode==='饼图'
   plot=new Chart(ref.current,{type:pie?'doughnut':mode==='折线图'?'line':'bar',
    data:{labels:cells.map(r=>r[0]),datasets:[{label,data:cells.map(r=>r[index]),backgroundColor:pie?colors:'#479c82',borderColor:pie?'white':'#176b57',borderRadius:4,pointRadius:2}]},
    options:{onClick:(_,hits)=>{if(hits.length)click.current?.(hits[0].index)},responsive:true,maintainAspectRatio:false,animation:false,plugins:{legend:{display:pie,position:'bottom',labels:{boxWidth:9}}},...(!pie?{scales:{y:{beginAtZero:true},x:{ticks:{maxTicksLimit:6,callback:function(v){return String(this.getLabelForValue(v)).slice(0,9)}}}}}:{})}})
  }).catch(()=>fail('图表加载失败，请切换至表格。'))
  return ()=>{cancelled=true;plot?.destroy()}
 },[mode,rows,index,invalid])
 if(invalid)return <p>当前数据无法计算正数占比，请选择柱状图。</p>
 return <><small>{label} · {cells.length<rows.length?'仅展示前 '+cells.length+' 组':'共 '+cells.length+' 组'}{mode==='饼图'?' · 按展示组计算占比':''}</small>
 {mode==='热力图'?<div className="br-heat">{cells.map((r,i)=><button type="button" onClick={()=>onDrill?.(i)} key={i} style={{background:r[index]==null?'#eee':'rgba(33,150,112,'+(.05+.5*Math.abs(r[index])/max)+')'}}>{r[0]}<b>{fmt(r[index])}</b></button>)}</div>:
 <div style={{height:265,position:"relative",minWidth:0}}><canvas role="img" aria-label={label+mode} ref={ref}/>{error}</div>}</>
}
function download({name,content}){
 const bytes=Uint8Array.from(atob(content),c=>c.charCodeAt(0))
 const a=document.createElement('a')
 a.href=URL.createObjectURL(new Blob([bytes],{type:name.endsWith('.pdf')?'application/pdf':'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}))
 a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),30000)
}
// Follow the same response when the board moves between the dock and the main area.
// Object keys expire with the local conversation. No business values are persisted.
const viewForReport=new WeakMap()
export default function Brief({result,session,onDrill}){
 const [setup,setSetup]=useState(!!result.suggestedTime)
 async function pin(){
  work(true);say('')
  try{
   await post('/api/agent/chat',{focus:'pin',ref:result.ref})
   window.dispatchEvent(new Event('hexu:watch'));say('已收藏并固定到工作台')
  }catch(e){say(e.message)}finally{work(false)}
 }
 const c=result.card,group=c.dim!=='明细',invoice=c.title==='开票资料核对稿'
 const canExport=session?.role==='admin'||(session?.role==='sales'&&!invoice&&session.modules?.includes('orders_excel'))
 const [mode,setMode]=useState(()=>viewForReport.get(result)?.mode||c.mode),[busy,work]=useState(false),[msg,say]=useState(''),[wide,zoom]=useState(false)
 const [index,setMetric]=useState(()=>viewForReport.get(result)?.index??(c.metric==='数量'?2:c.metric==='销售金额'?3:1))
 function show(mode){viewForReport.set(result,{mode,index});setMode(mode)}
 function metric(index){viewForReport.set(result,{mode,index});setMetric(index)}
 async function save(pdf,archive,view){
  if(busy)return
  work(true);say('')
  try{
   const data=await post('/api/agent/chat',{brief:pdf?'restore':'excel',ref:result.ref,archive,pdf,...(view?{view,proof:c.proof}:{})})
   const file=pdf?await (await import('./briefPdf.js')).reportPdf(data):data
   if(archive){
    await archiveRequest({action:'save',kind:invoice?'开票资料':'系统生成报表',title:file.name,...(pdf?data.card.archive:data.archive),fromReport:true,file:{name:file.name,content:file.content}})
    say('已保存到本账号资料空间')
   }else {download(file);say('已生成 '+file.name)}
  }catch(e){say(e.message)}finally{work(false)}
 }
 return <section className={'br-card'+(wide?' br-wide':'')} aria-label={c.title}>
  <header><strong>{c.title}</strong><button onClick={()=>zoom(!wide)}>{wide?'收起':'放大'}</button></header>
  <small>{c.source}</small>
  {!invoice&&result.ref&&<><footer><button disabled={busy} onClick={pin}>固定到工作台</button><button disabled={busy} onClick={()=>setSetup(!setup)}>设置定时报告</button></footer>
   {setup&&<ScheduleForm key={result.ref} token={result.ref} time={result.suggestedTime} done={m=>{setSetup(false);say(m)}}/>}
  </>}
  <div className="br-metrics">{c.metrics.map(([k,v])=><div key={k}>{k}<b>{fmt(v)}</b></div>)}</div>
  {c.rows.length>0&&<>
   <div className="br-tabs">{['表格','摘要',...(group?charts:[])].map(m=><button key={m} aria-pressed={mode===m} onClick={()=>show(m)}>{m}</button>)}</div>
   {charts.includes(mode)&&group&&<><select aria-label="图表指标" value={index} onChange={e=>metric(+e.target.value)}>{[1,2,3].map(i=><option key={i} value={i}>{c.columns[i]}</option>)}</select><Plot onDrill={onDrill} mode={mode} rows={c.rows} label={c.columns[index]} index={index}/></>}
   {(charts.includes(mode)&&group&&onDrill)&&<small>点击图形查看该组订单，也可在表格中点首列。</small>}
   {['表格','Excel','报告'].includes(mode)&&<Grid onRow={group?onDrill:null} onViewExport={canExport&&c.proof&&!invoice?v=>save(false,false,v):null} headers={c.columns} rows={c.rows}/>}
   {canExport?<><footer>
    <button disabled={busy} onClick={()=>save(false,false)}>{invoice?'下载开票核对稿':'下载 Excel'} · {c.total} 行</button>
    {!invoice&&<button disabled={busy} onClick={()=>save(true,false)}>经营报告 PDF</button>}
    {localArchiveAvailable(session)&&<button disabled={busy} onClick={()=>save(!invoice&&mode==='报告',true)}>存入资料空间</button>}
   </footer>
   <small>下载 Excel 含查询范围内的全部列，导出当前页保留排序和可见列。{c.total>5000?'单次 Excel 上限 5,000 行，请缩小范围。':''}</small></>:<small>当前账号可查看报表，导出需管理员授权。</small>}
  </>}
  <small>{result.runtime==='deepseek-plan'?'DeepSeek · 本机计算':result.runtime==='restore'?'按当前权限重新查询':'本地规则 · 无模型回执'}</small>
  <div role="status">{busy?'正在准备文件…':msg}</div>
 </section>
}
