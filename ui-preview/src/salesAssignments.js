// Only the ERP line ID and its full, current source fingerprint disambiguate split order lines.
import {csvCell} from './invoiceRows.js'

const columns=['订单号','货号','下游客户','品牌','销售平台']
const precise=[...columns,'商品行 ID','原单签名']
const orderKey=r=>JSON.stringify([r.order_no,r.web_order_no||'',r.ordered_at])
const pair=(a,b)=>JSON.stringify([a,b])
export const needsAssignment=r=>!r.block&&(!r.client||!r.brand||!r.platform)

export function assignmentCsv(rows){
  return '\ufeff'+[precise,...rows.filter(needsAssignment).map(r=>[
    r.order_no,r.sku,r.client,r.brand,r.platform,r.line_id,(r.suggestion?.signature||r.source_signature)])]
    .map(row=>row.map(csvCell).join(',')).join('\r\n')
}

function parseRow(line,delimiter){
  const fields=[]
  let field='',quoted=false,closed=false
  for(let i=0;i<line.length;i++){
    const c=line[i]
    if(quoted){
      if(c!=='"')field+=c
      else if(line[i+1]==='"'){field+='"';i++}
      else{quoted=false;closed=true}
    }else if(c===delimiter){fields.push(field);field='';closed=false}
    else if(c==='"'&&!field&&!closed)quoted=true
    else if(closed||c==='"')throw Error('引号位置有误，请使用导出的模板。')
    else field+=c
  }
  if(quoted)throw Error('单元格引号未闭合，请移除换行。')
  fields.push(field)
  return fields.map(x=>x.trim())
}

function aliases(value){
  return [...new Set([value,csvCell(value).slice(1,-1).replaceAll('""','"')])]
}

export function proposals(rows,raw){
  if(raw.length>40000||raw.includes('\ufffd'))throw Error('文件过大或编码错误，请使用本页 UTF-8 模板。')
  const lines=raw.replace(/^\ufeff/,'').replace(/\r\n?/g,'\n').split('\n').filter(x=>x.trim())
  const delimiter=lines[0]?.includes('\t')?'\t':','
  const header=lines.length?parseRow(lines[0],delimiter):[]
  const same=names=>names.length===header.length&&names.every((key,i)=>key===header[i])
  const exact=same(precise)
  if(same(columns)||exact)lines.shift()
  if(!lines.length||lines.length>50)throw Error('请导入 1 至 50 行，保留模板表头。')
  if(delimiter===','&&!exact)throw Error('CSV 需保留本页模板表头、商品行 ID 和原单签名。')
  const targets=new Map(), customers=new Map(), brands=new Map()
  for(const row of rows){
    for(const order of aliases(row.order_no))for(const sku of aliases(row.sku)){
      const key=pair(order,sku)
      targets.set(key,targets.has(key)?null:row)
    }
  }
  const result=new Map()
  for(const [index,line] of lines.entries()){
    const fail=msg=>{throw Error('第 '+(index+1)+' 行'+msg)}
    let cells
    try{cells=parseRow(line,delimiter)}catch(e){fail(e.message)}
    if(cells.length!==(exact?7:5)||cells.some(s=>!s||s.length>120||/[\p{C}]/u.test(s)))fail('请按模板填完整每列，单元格最多 120 字。')
    const [order,sku,client,brand,platform,id,signature]=cells
    if([client,brand,platform].some(s=>/^['’]?[=+@\-＝＋＠－]/u.test(s)))fail('归属请填写纯文本，不接受公式。')
    const r=exact?rows.find(r=>r.line_id===id):targets.get(pair(order,sku))
    if(r===null)fail('同单同货号有多行，请使用带商品行 ID 的模板。')
    if(!r||!needsAssignment(r))fail('不在本页待补清单，请检查订单号、货号和前导零。')
    if(exact&&(!aliases(r.order_no).includes(order)||!aliases(r.sku).includes(sku)||
        !(r.suggestion?.signature||r.source_signature)||(r.suggestion?.signature||r.source_signature)!==signature))fail('原单、货号或签名有变，请重新导出模板。')
    if(result.has(r.line_id))fail('重复粘贴同一行。')
    const customerKey=orderKey(r), brandKey=pair(r.sku,r.goods_name)
    const party=pair(client,platform)
    if((r.client&&r.client!==client)||(r.platform&&r.platform!==platform)||
        (customers.has(customerKey)&&customers.get(customerKey)!==party))fail('同一订单的客户或平台不一致。')
    if((r.brand&&r.brand!==brand)||(brands.has(brandKey)&&brands.get(brandKey)!==brand))fail('同一商品的品牌不一致。')
    customers.set(customerKey,party)
    brands.set(brandKey,brand)
    result.set(r.line_id,{client,brand,platform})
  }
  return result
}

export function assignmentConflict(selected){
  const orders=new Map(),goods=new Map()
  for(const {row,body} of selected){
    const order=orderKey(row),sku=pair(row.sku,row.goods_name)
    const party=pair(body.client,body.platform)
    if(orders.has(order)&&orders.get(order)!==party)return '同一订单的客户或平台有冲突，请逐单核对。'
    if(goods.has(sku)&&goods.get(sku)!==body.brand)return '同一商品的品牌有冲突，请逐单核对。'
    orders.set(order,party)
    goods.set(sku,body.brand)
  }
  return ''
}
