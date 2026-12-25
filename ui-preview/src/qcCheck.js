import {cell,decimal} from './adMonitorRows.js'

const amounts=['全域消耗','全域赠款','全域非赠款','标准推广','标准赠款','标准非赠款']
const columns=['日期','账户ID','客户',...amounts,'凭证号']
const fields=['total_cents','grant_cents','non_grant_cents','standard_cents','standard_grant_cents','standard_non_grant_cents']
const csv=rows=>'\uFEFF'+rows.map(r=>r.map(cell).join(',')).join('\r\n')

export function template(day,rows){
  return csv([columns,...rows.filter(r=>r.latest.total_cents!==undefined)
    .map(r=>[day,"'"+r.account_id,r.customer,'','','','','','',''])])
}

// Exact headings only. A relative day, intraday snapshot or bid field is not a daily amount.
const headings=new Map([
  ...columns.map(v=>[v,v]),['统计日期','日期'],['消耗日期','日期'],['广告账户ID','账户ID'],
  ['投放账户ID','账户ID'],['千川账户ID','账户ID'],['广告主ID','账户ID'],['公司名称','客户'],['客户名称','客户'],
  ['全域推广消耗','全域消耗'],['全域推广赠款消耗','全域赠款'],['全域推广非赠款消耗','全域非赠款'],
  ['标准推广消耗','标准推广'],['标准推广赠款消耗','标准赠款'],['标准推广非赠款消耗','标准非赠款']
])
function columnOrder(header){
  const index=new Map()
  header.forEach((raw,i)=>{
    const label=raw.normalize('NFKC').replace(/[\s_—–－·-]/g,'').replace(/id$/i,'ID')
    const bare=label.replace(/\(元\)$/,'')
    const name=headings.get(bare)
    if(!name||bare!==label&&!amounts.includes(name))return
    if(index.has(name))throw Error('表头重复 · '+name+'，请只保留一列')
    index.set(name,i)
  })
  const missing=columns.filter(k=>k!=='全域消耗'&&k!=='标准推广'&&!index.has(k))
  if(missing.length)throw Error('缺少同日列 · '+missing.join('、')+'。昨日、截止时点、竞价和商务列不能替代。')
  return columns.map(k=>index.get(k))
}

function lineFields(line,sep){
  const row=[]
  let i=0
  do{
    let field=''
    if(line[i]==='"'){
      i++
      while(i<line.length){
        if(line[i]==='"'){
          if(line[i+1]!=='"')break
          i++
        }
        field+=line[i++]
      }
      if(line[i++]!=='"'||i<line.length&&line[i]!==sep)throw Error('请核对引号，单元格不能换行')
    }else while(i<line.length&&line[i]!==sep)field+=line[i++]
    row.push(field.trim())
  }while(++i<=line.length)
  return row
}

function cents(v){
  if(v===''||v==='—'||v==='-')return null
  if(!/^(?:0|[1-9]\d{0,10}|[1-9]\d{0,2}(?:,\d{3}){1,3})(?:\.\d{1,2})?$/.test(v))
    throw Error('金额须为非负元，最多两位小数')
  const [whole,fraction='']=v.replaceAll(',','').split('.')
  if(whole.length>11)throw Error('单笔金额过大')
  return Number(whole)*100+Number(fraction.padEnd(2,'0'))
}

export function readSheet(text,day){
  if(text.length>2000000)throw Error('请分批处理，每批不超过 2 MB')
  const lines=text.replace(/^\uFEFF/,'').split(/\r\n?|\n/).filter(s=>s.trim())
  if(!lines.length)throw Error('请先粘贴日报或选择 CSV')
  const sep=lines[0].includes('\t')?'\t':','
  const first=lineFields(lines[0],sep)
  const order=/^\d{4}[-/]\d{1,2}[-/]\d{1,2}$/.test(first[0])?null:columnOrder(first)
  if(order)lines.shift()
  if(!lines.length||lines.length>5000)throw Error('每次核对 1 至 5000 行')
  const source=new Map()
  for(const [i,line] of lines.entries()){
    try{
      const input=lineFields(line,sep)
      if(order&&input.length!==first.length)throw Error('列数与表头不一致，请检查空列与分隔符')
      if(!order&&input.length!==columns.length)throw Error('无表头时请按模板填写十列，缺项保留空格')
      const row=order?order.map(index=>index===undefined?'':input[index]):input
      const [date,raw,name]=row
      if(day!==date.replace(/^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$/,(_,y,m,d)=>[y,m.padStart(2,'0'),d.padStart(2,'0')].join('-')))
        throw Error('核对日期必须为 '+day)
      const id=raw.replace(/^'/,'')
      if(!/^[1-9]\d{0,39}$/.test(id))throw Error('账户 ID 须保留完整数字，请将该列设置为文本')
      if(row[9].length>100||/[\u0000-\u001f]/.test(line.replaceAll('\t',''))||row.some(v=>v.includes('\t')))throw Error('凭证号最多 100 字，禁止控制字符')
      const vals=row.slice(3,9).map(cents)
      for(const base of [0,3]){
        const [total,grant,paid]=vals.slice(base,base+3)
        if(total!==null||grant===null||paid===null)continue
        if(grant+paid>=10**13)throw Error('分项合计金额过大')
        vals[base]=grant+paid
      }
      source.set(id,source.has(id)?{duplicate:true}:{name,vals,reference:row[9]})
    }catch(e){throw Error('数据第 '+(i+1)+' 行 · '+e.message)}
  }
  return source
}

function compare(day,id,account,source){
  const current=account?.latest||{}
  const erp=fields.map(k=>current[k]??null)
  const vals=source?.vals||Array(6).fill(null)
  const issues=[]
  if(!account)issues.push('当前范围未找到账户')
  else if(erp[0]==null)issues.push('工作台缺报')
  if(account&&erp[0]!=null){
    if(current.owner_mismatch||!account.customer.trim())issues.push('当日归属待核')
    if(current.roi2_split_issue||current.obsolete)issues.push('工作台分项异常')
    if(current.standard_split_issue)issues.push('工作台标准推广分项异常')
  }
  if(!source)issues.push('源表缺报')
  else if(source.duplicate)issues.push('源表同户重复')
  else{
    if(!source.name||account&&account.customer.trim()!==source.name)issues.push('客户不符或缺失')
    if(!source.reference)issues.push('缺凭证号')
    if(vals.includes(null))issues.push('源表缺金额')
    for(const i of [0,3]){
      if(!vals.slice(i,i+3).includes(null)&&vals[i]!==vals[i+1]+vals[i+2])issues.push((i?'标准':'全域')+'分项不平')
    }
    erp.forEach((v,i)=>{if(v!==null&&vals[i]!==null&&v!==vals[i])issues.push(amounts[i]+'不符')})
  }
  const status=issues.length?'差异':erp.includes(null)?'可补录':'一致'
  const delta=erp[0]!=null&&vals[0]!=null?vals[0]-erp[0]:null
  let payload
  if(status==='可补录'&&account.editable_split){
    const [,grant,non_grant,standard,standard_grant,standard_non_grant]=vals.map(v=>decimal(v))
    payload={action:'check_split',account_id:id,company_id:account.company_id,customer:source.name,
      day,version:account.split_version,reference:source.reference,cost_cents:vals[0],
      grant,non_grant,standard,standard_grant,standard_non_grant}
  }
  return {id,name:account?.customer,sourceName:source?.name,erp,vals,delta,status,issues,payload,reference:source?.reference}
}

export function totals(rows){
  const active=rows.filter(({latest:d})=>d.total_cents>0||
    (!d.standard_split_issue&&Number.isSafeInteger(d.standard_cents)&&d.standard_cents>0))
  const known=rows.filter(r=>Number.isSafeInteger(r.latest.total_cents))
  const matched=active.filter(r=>r.customer.trim()&&!r.latest.owner_mismatch)
  const day=rows.filter(r=>r.latest.total_cents!==undefined)
  return {accounts:day.length,active:active.length,clients:new Set(matched.map(r=>r.company_id)).size,
    unresolved:active.length-matched.length,missing:rows.length-known.length,
    subtotal:known.length?known.reduce((s,r)=>s+r.latest.total_cents,0):null}
}

export function checkRows(day,rows,source){
  const accounts=new Map(rows.map(r=>[r.account_id,r]))
  if(accounts.size!==rows.length)throw Error('工作台账户重复，请重新读取')
  const list=Array.from(new Set([...source.keys(),...accounts.keys()]),
    id=>compare(day,id,accounts.get(id),source.get(id)))
  const comparable=list.filter(r=>r.delta!==null)
  const delta=comparable.reduce((v,r)=>v+BigInt(r.delta),0n)
  if(delta>BigInt(Number.MAX_SAFE_INTEGER)||delta<BigInt(Number.MIN_SAFE_INTEGER))throw Error('汇总过大，请分批核对')
  return {list,delta:comparable.length?Number(delta):null,matched:comparable.length,
    pending:list.filter(r=>r.payload).map(r=>r.payload),issues:list.filter(r=>r.issues.length).length}
}

export function exportDiff(day,list){
  const header=['日期','账户ID','工作台客户','源表客户','状态','差异说明','全域差额（元）',
    ...amounts.flatMap(v=>['工作台'+v,'源表'+v]),'源表凭证号']
  return csv([header,...list.map(r=>[day,"'"+r.id,r.name,r.sourceName,r.status,r.issues.join('、'),
    decimal(r.delta),...r.erp.flatMap((v,i)=>[decimal(v),decimal(r.vals[i])]),r.reference])])
}
