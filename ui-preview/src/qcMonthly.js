// Paste-only reconciliation of legacy Qianchuan sheets. No source cells are
// persisted. Payer names and brands are distinct dimensions, never account IDs.
function dateKey(value,year){
  const v=value.replace(/\s/g,'').replace(/[年月]/g,'/').replace(/日$/,'')
  const iso=/^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$/.exec(v)
  const us=/^(\d{1,2})\/(\d{1,2})(?:\/(\d{2}|\d{4}))?$/.exec(v)
  if(!iso&&!us)throw Error('日期列格式有误，请使用完整年月日')
  const y=iso?.[1]??us[3]??String(year??'')
  const m=iso?.[2]??us[1],d=iso?.[3]??us[2]
  if(!y)throw Error('日期列缺少年份，请选择对应年份')
  const yyyy=us?.[3]?.length===2?'20'+y:y
  const key=[yyyy,m.padStart(2,'0'),d.padStart(2,'0')].join('-')
  if(!/^20\d{2}$/.test(yyyy)||!Number.isFinite(Date.parse(key))||new Date(key).toISOString().slice(0,10)!==key)
    throw Error('请核对日期及年份')
  return key
}

function cents(cell){
  if(!cell||['-','—','–'].includes(cell))return null
  const v=cell.replace(/^[¥￥]\s*/,'')
  if(!/^-?(?:\d{1,12}|\d{1,3}(?:,\d{3}){1,3})(?:\.\d{1,2})?$/.test(v))
    throw Error('消耗金额须为元，最多两位小数，不能使用公式或非法千分位')
  const [whole,fraction='']=v.replaceAll(',','').replace(/^-/,'').split('.')
  return (Number(whole)*100+Number(fraction.padEnd(2,'0')))*(v.startsWith('-')?-1:1)
}

function plus(n,m){
  if(m===null)return n
  const value=(n??0)+m
  if(!Number.isSafeInteger(value))throw Error('金额合计超限，请拆分核对')
  return value
}

function group(){
  return {total:null,reported:null,missing:0,payers:new Set(),brands:new Set()}
}

function add(g,n,payer,brand){
  if(n===null){g.missing++;return}
  g.total=plus(g.total,n)
  if(n>0){
    if(payer)g.payers.add(payer)
    if(brand)g.brands.add(brand)
  }
}

function result({total,reported,payers,brands,missing}){
  const delta=total===null||reported===null?null:plus(total,-reported)
  return {total,reported,delta,clients:payers.size,brands:brands.size,missing}
}

function summarize({month,cols,rows,summary}){
  const current=group(),daily=cols.map(group),seen=new Set(),issues=[]
  if(!rows.length)throw Error(month+' 缺少回款主体和品牌明细')
  current.reported=summary?.amount??null
  daily.forEach((g,i)=>{g.reported=summary?.values[i]??null})
  for(const {payer,brand,amount,values,line} of rows){
    const pair=JSON.stringify([payer,brand])
    if(seen.has(pair))issues.push('第 '+line+' 行主体与品牌重复，已保留，请核实')
    seen.add(pair)
    if(!payer||!brand)issues.push('第 '+line+' 行缺主体或品牌，缺失名称未计入对应数量')
    let known=null
    values.forEach((n,i)=>{
      add(current,n,payer,brand)
      add(daily[i],n,payer,brand)
      known=plus(known,n)
    })
    if(known!==null&&amount!==null&&amount!==known)issues.push('第 '+line+' 行逐日小计与该行总计不符')
    if(known===null&&amount!==null)issues.push('第 '+line+' 行仅有总计，未分摊至每日')
  }
  const days=cols.map(({day},i)=>({day,...result(daily[i])})).sort((a,b)=>b.day.localeCompare(a.day))
  const output=result(current)
  if(output.missing)issues.push(output.missing+' 格缺报，仅汇总已知消耗')
  if(output.reported===null)issues.push('缺原表月总计')
  else if(output.delta)issues.push('明细小计与原表月总计不符')
  if(days.some(d=>d.reported===null))issues.push('部分日期缺原表合计')
  else if(output.reported!==null){
    const daySum=days.reduce((n,d)=>plus(n,d.reported),0)
    const gap=plus(daySum,-output.reported)
    if(gap)issues.push('原表各日合计之和减原表月总计为 '+(gap/100).toFixed(2)+' 元，请核对总计行的公式范围和数字格式')
  }
  if(rows.every(r=>r.amount!==null)&&output.reported!==null){
    const lineSum=rows.reduce((n,r)=>plus(n,r.amount),0)
    const gap=plus(lineSum,-output.reported)
    if(gap)issues.push('原表各行总计之和减原表月总计为 '+(gap/100).toFixed(2)+' 元')
  }
  for(const d of days)if(d.delta)issues.push(d.day+' 明细小计与原表合计不符')
  return {month,...output,days,issues}
}

export function readMonthly(text,year){
  if(typeof text!=='string'||text.length>2000000)throw Error('请分批粘贴，每批最多 200 万字')
  const sheets=new Map()
  let active=null
  const lines=text.replace(/^\uFEFF/,'').split(/\r\n?|\n/)
  for(let i=0;i<lines.length;i++){
    if(!lines[i].trim())continue
    const line=i+1
    try{
      const cells=lines[i].split('\t').map(s=>s.trim().replace(/^"(.*)"$/,'$1').trim())
      const pos=cells.indexOf('回款主体')
      if(pos!==-1&&cells[pos+1]==='品牌'){
        const off=pos+5
        if(cells[pos+2]!=='总计'||!cells[off])throw Error('请保留总计、日均消耗、消耗差及日期列')
        const cols=[]
        for(let j=off;j<cells.length;j++)if(cells[j])cols.push({j,day:dateKey(cells[j],year)})
        const month=cols[0].day.slice(0,7)
        if(cols.some(c=>!c.day.startsWith(month)))throw Error('同一张表含跨月日期，请按月拆分')
        const seenDays=new Set(),duplicateDays=new Set()
        for(const {day} of cols){
          if(seenDays.has(day))duplicateDays.add(day)
          seenDays.add(day)
        }
        if(duplicateDays.size)throw Error('同一日期出现多列，'+[...duplicateDays].join('、')+'，请核实原表日期')
        if(sheets.has(month))throw Error('同一月份重复粘贴，请先合并')
        active={month,cols,rows:[],pos}
        sheets.set(month,active)
        continue
      }
      if(cells.filter(Boolean).length===1&&/^(?:客户千川账户|千川\s*\d{1,2}月消耗)$/.test(cells.find(Boolean)))continue
      if(!active){
        if(cells.filter(Boolean).length>1)throw Error('请从回款主体、品牌所在的表头开始粘贴')
        continue
      }
      const {pos:p,cols}=active
      const payer=cells[p]||'',brand=cells[p+1]||''
      const labels=cells.slice(0,p+2).map(v=>v.replace(/\s/g,''))
      const total=labels.some(s=>/^(?:千川)?(?:合计|总计|汇总)$/.test(s))
      if(labels.some(s=>/^(?:千川)?小计$/.test(s)))continue
      if(!total&&!payer&&!brand)throw Error('缺少回款主体和品牌，请检查是否为汇总行')
      if(active.summary)throw Error('总计行后仍有数据，请检查是否重复汇总或遗漏表头')
      if(cells.some((v,j)=>j>=p+5&&v&&!cols.some(c=>c.j===j)))throw Error('有消耗缺少对应日期列')
      const row={line,payer,brand,amount:cents(cells[p+2]),values:cols.map(c=>cents(cells[c.j]))}
      if(total)active.summary=row
      else active.rows.push(row)
    }catch(e){throw Error('第 '+line+' 行，'+e.message)}
  }
  if(!sheets.size)throw Error('未找到月表，请从回款主体、品牌所在的表头粘贴')
  return Array.from(sheets.values(),summarize).sort((a,b)=>b.month.localeCompare(a.month))
}
