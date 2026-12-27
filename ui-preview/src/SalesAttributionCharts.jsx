import React from 'react'
import {recentCollectedWindow} from './salesTrendWindow.mjs'
import {money} from './ui.jsx'
import './salesAttributionViz.css'

const amount=r=>Number.isSafeInteger(r?.sale_cents)?r.sale_cents:null
const fmt=v=>v==null?'未取得金额':money(v)
const share=n=>(n*100).toLocaleString('zh-CN',{maximumFractionDigits:1})+'%'
function Box({title,children,id}){
 return <section className="ls-viz-card" aria-labelledby={id}><h3 id={id}>{title}</h3>{children}</section>
}

const pending=r=>['未分配','销售待核','负责人待核'].includes(r.owner)
function Pie({rows,total,owner,partial}){
 const base=amount(total)
 if(owner)return <p className="ls-note">当前按销售筛选；清除销售筛选后可查看公司归属占比。</p>
 const unassigned=rows.filter(pending).reduce((sum,r)=>sum+(amount(r)??0),0)
 if(!(base>0)||unassigned<0||unassigned>base||rows.some(r=>amount(r)<0))
  return <p className="ls-note">当前没有适合绘制占比的销售额。</p>
 const ratio=(base-unassigned)/base
 return <>{partial&&<p className="ls-note">分母为已知销售小计，不代表完整占比。</p>}<div className="sav-donut">
  <div className="sav-ring" role="img" aria-label="完成销售归属环图" style={{'--assigned':ratio*100+'%'}}><span aria-hidden="true"><b>{share(ratio)}</b><small>已归属</small></span></div>
  <ul>{[['已归属',base-unassigned,ratio],['待分配',unassigned,1-ratio]].map(([label,value,r])=><li key={label}><i/><span>{label}<small>{fmt(value)}</small></span><b>{share(r)}</b></li>)}</ul>
 </div></>
}
function Ranking({rows,partial}){
 const byBrand=new Map()
 for(const row of rows)for(const b of row.brands||[]){
  const value=amount(b)
  if(value!==null)byBrand.set(b.brand,(byBrand.get(b.brand)??0)+value)
 }
 const ranked=[...byBrand].sort((a,b)=>b[1]-a[1]||a[0].localeCompare(b[0],'zh-CN')).slice(0,5)
 const max=Math.max(1,...ranked.map(r=>Math.abs(r[1])))
 return ranked.length?<>{partial&&<p className="ls-note">按可核金额小计排序，缺口可能改变排名。</p>}<ol className="sav-ranking">{ranked.map(([brand,value])=><li key={brand}>
  <div><span>{brand}</span><b>{fmt(value)}</b></div>
  <span className="sav-track"><i style={{width:(Math.abs(value)/max*100)+'%',background:value<0?'#a35a36':undefined}}/></span>
 </li>)}</ol></>:<p className="ls-note">当前没有可核品牌排名。</p>
}
function Heat({rows,partial}){
 const shown=rows.slice(0,8)
 const totals=new Map()
 for(const r of shown)for(const b of r.brands||[]){
  const value=amount(b)
  if(value!=null)totals.set(b.brand,(totals.get(b.brand)||0)+value)
 }
 const brands=[...totals.keys()].sort((a,b)=>totals.get(b)-totals.get(a)).slice(0,5)
 const index=shown.map(r=>new Map((r.brands||[]).map(b=>[b.brand,b])))
 const values=index.flatMap(m=>brands.map(brand=>amount(m.get(brand))).filter(v=>v!=null))
 const max=Math.max(1,...values.map(Math.abs))
 if(!brands.length)return <p className="ls-note">当前没有可核的销售×品牌数据。</p>
 return <><p className="ls-note">按金额最多展示 8 位销售 × 5 个品牌。色越深金额越高；空格表示未取得匹配金额。{partial?'有金额的格子也可能仅是小计。':''}完整明细在下方。</p>
 <div className="sav-heat"><table aria-label="销售与品牌热力图"><thead><tr><th scope="col">销售</th>{brands.map(brand=><th scope="col" key={brand}>{brand}</th>)}</tr></thead>
 <tbody>{shown.map((r,i)=><tr key={r.owner}><th scope="row">{r.owner}</th>{brands.map(brand=>{
  const row=index[i].get(brand),value=amount(row),missing=row?.sale_missing||0
  const alpha=value==null?0:.06+.72*Math.sqrt(Math.abs(value)/max)
  return <td key={brand} title={r.owner+' / '+brand+' · '+fmt(value)+(missing?' · 缺金额 '+missing+' 行':'')} style={{background:value==null?undefined:value<0?'rgba(167,86,55,'+alpha+')':'rgba(22,116,95,'+alpha+')',color:alpha>.48?'#fff':undefined}}>
   {value==null?'—':money(value)}{missing>0&&<small className="sav-partial-label">缺 {missing} 行</small>}</td>
 })}</tr>)}</tbody></table></div></>
}
const DAY=86400000
const incompleteDay=r=>!!r?.sale_missing||r?.coverage_state==='recorded_unverified'
const stamp=v=>typeof v==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(v)?Date.parse(v):NaN
const iso=ms=>new Date(ms).toISOString().slice(0,10)
export function timeline(days,first,last,explicit=false){
 const index=new Map((days||[]).filter(r=>Number.isFinite(stamp(r.day))).map(r=>[r.day,r]))
 const sorted=[...index.keys()].sort()
 let start=stamp(first??sorted[0]),end=stamp(last??sorted.at(-1))
 if(!Number.isFinite(start)||!Number.isFinite(end)||start>end)return {points:[],weekly:false}
 if(!explicit)start=Math.max(start,end-29*DAY)
 const count=(end-start)/DAY+1,weekly=count>48
 if(count>36600)return {points:[],weekly}
 if(!weekly)return {points:Array.from({length:count},(_,i)=>{
  const day=iso(start+i*DAY)
  const row=index.get(day),value=amount(row)
  return {day,through:day,value,known:Number(value!=null),expected:1,missing:row?.sale_missing||0,partial:value!=null&&incompleteDay(row)}
 }),weekly}
 const buckets=new Map()
 // Weeks start Monday; clipped edges never pull in days outside the chosen window.
 const weekOf=d=>d-((new Date(d).getUTCDay()+6)%7)*DAY
 for(let week=weekOf(start);week<=end;week+=7*DAY){
  const a=Math.max(start,week),b=Math.min(end,week+6*DAY)
  buckets.set(week,{day:iso(a),through:iso(b),value:null,known:0,missing:0,partial:false,expected:(b-a)/DAY+1})
 }
 for(const [day,row] of index){
  const d=stamp(day),value=amount(row)
  if(d<start||d>end)continue
  const bucket=buckets.get(weekOf(d))
  bucket.missing+=row.sale_missing||0
  if(value===null)continue
  bucket.value=(bucket.value??0)+value
  bucket.known++
  bucket.partial||=incompleteDay(row)
 }
 return {points:[...buckets.values()].map(r=>({...r,partial:r.value!=null&&(r.partial||r.known<r.expected)})),weekly}
}
function Trend({days,first,last,explicit,recent}){
 const {points,weekly}=timeline(days,first,last,explicit)
 const values=points.filter(r=>r.value!=null)
 if(!values.length)return <p className="ls-note">没有可核的下单日金额，暂不绘制走势。</p>
 const left=1,right=99,top=7,bottom=93
 const hi=Math.max(0,...values.map(r=>r.value)), lo=Math.min(0,...values.map(r=>r.value))
 const x=i=>points.length===1?50:left+i*(right-left)/(points.length-1)
 const y=v=>bottom-(v-lo)/(hi-lo||1)*(bottom-top)
 let pen=false
 const path=points.map((r,i)=>{
  if(r.value==null||r.partial){pen=false;return ''}
  const cmd=pen?'L':'M';pen=true
  return cmd+x(i)+' '+y(r.value)
 }).join(' ')
 const partial=values.filter(r=>r.partial).length
 const missingRows=points.reduce((n,r)=>n+r.missing,0)
 const compact=new Intl.NumberFormat('zh-CN',{notation:'compact',maximumFractionDigits:1})
 const axis=v=>'¥'+compact.format(v/100)
 const name=weekly?'按周汇总的完成销售折线图':'按下单日的完成销售折线图'
 return <div className="sav-trend">
  <div className="sav-meta"><span>{weekly?'周':'日'}{partial||values.length<points.length?'已知小计最高':'最高'} <b>{money(Math.max(...values.map(r=>r.value)))}</b></span><span>有金额 {values.length} / {points.length} {weekly?'周':'天'}{partial>0&&' · 部分 '+partial+' '+(weekly?'周':'天')}{missingRows>0&&' · 缺金额 '+missingRows+' 行'}</span></div>
  <div className="sav-plot">
   <div className="sav-axis" aria-hidden="true"><span>{axis(hi)}</span><span>{axis((hi+lo)/2)}</span><span>{axis(lo)}</span></div>
   <svg role="img" aria-label={name} viewBox="0 0 100 100" preserveAspectRatio="none">
    <desc>{points[0].day} 至 {points.at(-1).through}，金额单位人民币；空缺未按零计算。</desc>
    {[top,(top+bottom)/2,bottom].map(y=><path key={y} d={`M0 ${y} H100`} className="sav-gridline" vectorEffect="non-scaling-stroke"/>)}
    <path d={path} className="sav-line" vectorEffect="non-scaling-stroke"/>
    {points.map((r,i)=>r.value!=null&&<path key={r.day} d={`M${x(i)} ${y(r.value)} h.001`} className={'sav-point'+(r.partial?' sav-point-partial':'')} vectorEffect="non-scaling-stroke"><title>{r.day+(weekly?' 至 '+r.through+'（'+r.known+'/'+r.expected+' 天）':'')+' · '+money(r.value)+(r.partial?' · 已知小计，覆盖不全':'')+(r.missing?' · 缺金额 '+r.missing+' 行':'')}</title></path>)}
   </svg>
   <div className="sav-dates"><time>{points[0].day}</time><time>{points.at(-1).through}</time></div>
  </div>
  <p className="ls-note">{recent?'默认显示最近连续已采区间（最多 30 天），不改变汇总口径。':!explicit?'暂无已验证的连续采集区间；走势图最多显示最近 30 天。':''}{weekly?'橙点是覆盖不全的已知小计，不连入完整折线；周内缺失不补零。':'橙点是覆盖不全的已知小计，不连入完整折线；无可核明细不补零。'}</p>
 </div>
}
export default function SalesAttributionCharts({data,from,to,owner}){
 const partial=!!data.total?.sale_missing||!!data.undated?.lines||data.coverage_window?.state!=='covered'||!data.coverage_window?.archive
 const recent=!(from||to)?recentCollectedWindow(data.coverage_window?.collected_dates):null
 return <section className="sav-grid" aria-label="销售归因图表">
  <Box id="sa-pie" title="完成销售归属"><Pie rows={data.rows} total={data.total} owner={owner} partial={partial}/></Box>
  <Box id="sa-trend" title="完成销售走势（仅走势窗口）"><Trend days={data.days} first={recent?.first||from||data.first} last={recent?.last||to||data.last} explicit={!!(recent||from||to)} recent={recent}/></Box>
  <Box id="sa-rank" title="品牌销售贡献排行"><Ranking rows={data.rows} partial={partial}/></Box>
  <section className="ls-viz-card sav-heat-card" aria-labelledby="sales-brand-heat-title"><h3 id="sales-brand-heat-title">销售 × 品牌热力图</h3><Heat rows={data.rows} partial={partial}/></section>
 </section>
}
