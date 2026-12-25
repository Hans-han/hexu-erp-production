// All monetary checks use integer cents. Only product settings, never customer,
// price or invoice details, are sent with the selected line IDs.
export const taxRates=['13','9','6']
const text=value=>typeof value==='string'&&value.trim()
const positive=value=>Number.isSafeInteger(value)&&value>0
const groupKey=r=>JSON.stringify([r.sku,r.invoice.name])

export function taxSelection(rows){
  const issues=[], groups=new Map(), ids=new Set()
  let total=0
  if(!rows.length||rows.length>50)issues.push('请在待开票中选择本页 1 至 50 行。')
  for(const r of rows){
    const id=r.source?.line_id, bill=r.invoice
    const problem=reason=>issues.push([r.source?.order_no,r.sku,reason].filter(Boolean).join(' · '))
    if(!id||ids.has(id)||r.status!=='ready'||r.closed||r.hold||r.has_adjustment||r.pending||
      !bill||bill.issued||bill.handoff||bill.withdrawn||bill.review||bill.flags?.length||bill.credits?.length){
      problem('请重新选择待开票的有效申请，勿重复勾选。')
      continue
    }
    ids.add(id)
    if(r.tax_verified!==true)problem('进项整票尚未核对。请在订单详情或「对账与开票」核对进项整票。')
    if(!text(bill.title?.title)||['个人','自然人'].includes(bill.title.title.trim())||!['专票','普票'].includes(bill.kind)||!text(bill.name)||
        !/^(?:[A-Z0-9]{15}|[A-Z0-9]{18}|[A-Z0-9]{20})$/.test(bill.title?.tax||'')){
      problem('请核对企业抬头、税号、票种和下游开票品名。')
    }
    if(!positive(bill.out_qty)||!positive(bill.amount)||bill.amount!==r.net||!positive(total+bill.amount)){
      problem('请核对开票数量和含税金额。')
      continue
    }
    total+=bill.amount
    const key=groupKey(r)
    if(!groups.has(key))groups.set(key,{key,sku:r.sku,name:bill.name,count:0})
    groups.get(key).count++
  }
  return {total,groups:[...groups.values()],issues}
}

export function taxEntries(rows,settings){
  return rows.map(r=>{
    const {code='',unit='',rate='',spec=''}=settings[groupKey(r)]||{}
    if(code.trim()&&(!/^\d{19}$/.test(code.trim())||/^(?:0+|9+)$/.test(code.trim())))throw Error(r.sku+' 的来源编码无效，请核对原资料。')
    if(!taxRates.includes(rate)||!unit.trim()||unit.trim().length>20||spec.trim().length>40)
      throw Error('请核对 '+r.sku+' 的适用税率、单位和规格。')
    return {line_id:r.source.line_id,code:code.trim(),unit:unit.trim(),rate,spec:spec.trim()}
  })
}

export function templateIssue(file){
  if(!file||!file.size||file.size>3*1024*1024||!/\.xlsx$/i.test(file.name))return '请选择不超过 3 MB 的 .xlsx 空白模板。'
  if(/^(?:财务待开票明细|实票批量回录模板)/.test(file.name))return '这是 ERP 内部表格。请选择从电子税务局下载的空白模板。'
  return ''
}

const isZip=bytes=>bytes[0]===80&&bytes[1]===75&&bytes[2]===3&&bytes[3]===4
export async function encodeTemplate(file){
  const error=templateIssue(file)
  if(error)throw Error(error)
  const bytes=new Uint8Array(await file.arrayBuffer())
  if(!isZip(bytes))throw Error('无法识别工作簿，请下载最新的 .xlsx 空白模板。')
  let raw=''
  for(let i=0;i<bytes.length;i+=16384)raw+=String.fromCharCode(...bytes.subarray(i,i+16384))
  return btoa(raw)
}

export function checkTaxFile(result,{mode,version,count,total,missingCodes}){
  if(result?.ok!==true||result.mode!==mode||result.version!==version||result.count!==count||result.total_cents!==total)
    throw Error('开票数据已变化，请返回开票池重新核对。')
  if(!Number.isInteger(missingCodes)||missingCodes<0||missingCodes>count||
      result.missing_codes!==missingCodes||result.draft!==(missingCodes>0))
    throw Error('开票表的完整性校验未通过，请返回核对。')
  const {filename,content,serials}=result
  if(!Array.isArray(serials)||serials.length!==count||new Set(serials).size!==count||
      serials.some(value=>typeof value!=='string'||!/^\d{20}$/.test(value)))throw Error('发票流水号不完整或重复，请重新核对。')
  const invalid='开票文件无效，请重新生成。'
  if(typeof filename!=='string'||!/^([^/\\\x00-\x1f]+)\.xlsx$/i.test(filename)||
      typeof content!=='string'||!content||content.length>40*1024*1024)throw Error(invalid)
  let raw
  try{raw=atob(content)}catch{throw Error(invalid)}
  const bytes=new Uint8Array(raw.length)
  for(let i=0;i<bytes.length;i++)bytes[i]=raw.charCodeAt(i)
  if(!isZip(bytes))throw Error(invalid)
  return new Blob([bytes],{type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'})
}
