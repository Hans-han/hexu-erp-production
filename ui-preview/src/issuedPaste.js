// Match literal identifiers, including leading zeros. Never infer missing invoice values.
export function previewIssued(text,rows){
 const lines=text.replace(/(?:\r?\n)+$/,'').split(/\r?\n/)
 if(!text.trim()||lines.length>50)throw Error('请粘贴 1 至 50 行实票明细')
 const seen=new Set(),groups=new Map()
 return lines.map((line,index)=>{
   const reject=why=>{throw Error('第 '+(index+1)+' 行 · '+why)}
   const cells=line.split('\t').map(v=>v.trim())
   if(cells.length!==8||cells.some(v=>!v))reject('请完整填写八列，不含表头')
   const [order,sku,title,kind,out_no,name,units,yuan]=cells
   const matches=rows.filter(r=>r.source.order_no===order&&r.sku===sku)
   if(!matches.length)reject('本页未找到该订单号和 SKU，请核对筛选条件及页码')
   if(matches.length!==1||matches[0].duplicate_handoff)reject('订单号与 SKU 匹配多行，请单独核对')
   const r=matches[0],inv=r.invoice,line_id=r.source.line_id
   if(!line_id||r.status!=='handoff'||r.hold||r.closed||r.pending||r.has_adjustment||
     !inv?.handoff||inv.issued||inv.review||inv.flags?.length||inv.withdrawn||inv.credits?.length)
     reject('须为已交接、待回录且无异常的申请')
   if(seen.has(line_id))reject('同一商品行不能重复回录')
   seen.add(line_id)
   if(!Number.isSafeInteger(inv.title?.id)||inv.title.id<=0||title!==inv.title.title)reject('抬头与申请不一致')
   if(!['普票','专票'].includes(kind)||kind!==inv.kind)reject('票种与申请不一致')
   if(!/^[A-Za-z0-9][A-Za-z0-9_/-]{0,63}$/.test(out_no)||/^\d+[Ee][+-]?\d+$/.test(out_no))reject('请将销项票号设为文本，保留完整号码')
   const key=out_no.toUpperCase()
   if(key===inv.in_no?.toUpperCase())reject('销项票号与进项票号相同')
   const group=JSON.stringify([r.client,inv.title.id,title,inv.title.tax,kind])
   if(groups.has(key)&&groups.get(key)!==group)reject('相同销项票号的客户、抬头或票种不同')
   groups.set(key,group)
   if(name!==inv.name||name!==(inv.name_map?.outgoing||r.source.goods_name))reject('品名与申请或原单不一致')
   const qty=Number(units)
   if(!/^\d{1,9}$/.test(units)||qty<=0||qty!==inv.out_qty||qty!==r.invoice_qty)reject('数量与申请或售后净件数不一致')
   if(!/^\d{1,12}(?:\.\d{1,2})?$/.test(yuan))reject('请填写以元为单位的金额，最多两位小数')
   const [whole,fraction='']=yuan.split('.')
   const amount=Number(whole)*100+Number(fraction.padEnd(2,'0'))
   if(amount<=0||amount!==inv.amount||amount!==r.net)reject('金额与申请或售后净额不一致')
   return {order,sku,title,client:r.client,entry:{line_id,kind,title_id:inv.title.id,name,qty,amount,out_no}}
 })
}

export function issuedEntries(preview,confirmed){
 if(confirmed!==true||!preview.length||preview.length>50)throw Error('请逐行核对并确认实票明细')
 return preview.map(({entry})=>({...entry,confirmed:true}))
}
