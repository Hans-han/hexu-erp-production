// Proposals use approved line IDs, not worksheet row numbers. Re-evaluate the
// whole round after any decision so arrival order never picks a winner.
export const names={
  order:'订单号',sku:'SKU',product:'品名',buyer:'购方抬头',tax_id:'购方税号',kind:'票种',
  amount:'含税金额',price:'单价',quantity:'数量',serial:'来源流水号',
  rate:'税率',code:'税收分类编码',spec:'规格型号',unit:'单位',seller:'销方名称'
}
export const labelValues=fields=>Object.entries(fields).filter(([k])=>k!=='code').map(([k,v])=>(names[k]||k)+' '+v).join(' · ')
export const itemKey=row=>JSON.stringify([row.sku,row.invoice.name])
export const prettyValue=(key,v)=>key==='rate'?v+'%':v

// Collapse repeated paste events and worksheet rows into a source list.
// Keep precise row labels for resolving a conflict, never repeat the invoice.
export function sourceSummary(sources){
 const groups=new Map()
 for(const s of sources){
   const key=s.origin||'粘贴内容'
   groups.set(key,(groups.get(key)||0)+1)
 }
 return [...groups].map(([name,count])=>({name,count}))
}
function sourceInfo(raw,pass){
 const match=raw.match(/^粘贴第(\d+)行$/)
 if(match)return {origin:'粘贴内容',source:'粘贴 '+pass+(match[1]==='1'?'':' · 第'+match[1]+'行')}
 return {origin:raw.replace(/\s*·?\s*第\d+行$/,'')||raw,source:raw}
}

// Keep only accepted evidence in this open editor. Files never enter local storage.
export function priorLinks(report){
 return (report?.sources||[]).filter(p=>p.fields.serial).map(({fields})=>
   Object.fromEntries(Object.entries(fields).filter(([key])=>['serial','kind','order','sku','buyer','tax_id','product'].includes(key))))
}

export function arrange(rows,{parts,base,decisions={},previous}){
 const byID=new Map(rows.map(r=>[r.source.line_id,{key:itemKey(r),label:r.sku+' · '+r.invoice.name}]))
 const needs=[],picks=new Map(),sources=[...(previous?.sources||[])]
 const pass=(previous?.pass||0)+1
 if(sources.length+parts.length>500)throw Error('本次开票资料合计超过 500 条，请分批处理。')
 const draft={settings:{...base.settings},seller:base.seller}
 let filled=0,skipped=0
 for(const [i,part] of parts.entries()){
   const {issues,values,choices,fields}=part
   const {source,origin}=sourceInfo(part.source,pass)
   const id='row-'+i,choice=decisions[id]
   if(choice==='skip'){skipped++;continue}
   if(!choices.every(k=>byID.has(k)))throw Error('整理结果与所选商品不符，请返回开票池重新选择。')
   const target=byID.get(choice||choices[0])
   if(issues.length || (choices.length>1&&!choice)){
     needs.push({id,text:issues.length?issues.join(' · '):'对应多种商品，请指定归属',source,fields,
       options:issues.length?[]:choices.map(k=>[k,byID.get(k).label])})
     continue
   }
   sources.push({source,origin,fields,item:target?.key,values})
   for(const [field,value] of Object.entries(values)){
     if(!['code','rate','unit','spec','seller'].includes(field)||!value)throw Error('资料字段无效，请重新整理。')
     const seller=field==='seller'
     if(!seller&&!target)throw Error('缺少商品归属，请重新整理。')
     const key=seller?'':target.key
     const id=JSON.stringify([key,field])
     if(!picks.has(id)){
       const options=new Map()
       const current=(seller?base.seller:base.settings[key]?.[field])?.trim()
       if(current){
         const old=previous?.sources.findLast(p=>(seller||p.item===key)&&p.values[field]===current)
         options.set(current,old?.source||'原有填写')
       }
       picks.set(id,{key,field,options,label:seller?'本批次':target.label})
     }
     const {options}=picks.get(id)
     if(!options.has(value))options.set(value,source)
   }
 }
 for(const [id,{key,field,options,label}] of picks){
   const use=options.size===1?[...options.keys()][0]:decisions[id]
   if(!options.has(use)){
     // Never choose between conflicting classification codes by source order.
     // The draft keeps the code blank until the sources agree.
     if(field==='code'){
       draft.settings[key]={...draft.settings[key],code:''}
       continue
     }
     needs.push({id,text:label+' · '+names[field]+'有多个值',options:[...options].map(([v,s])=>[v,prettyValue(field,v)+' · '+s])})
     continue
   }
   if(field==='seller'){
     if(draft.seller!==use)filled++
     draft.seller=use
   }else{
     if(draft.settings[key]?.[field]!==use)filled++
     draft.settings[key]={...draft.settings[key],[field]:use}
   }
 }
 return {draft,needs,sources,filled,skipped,pass}
}

export function checkSources(files){
 if(files.length>5||files.reduce((n,f)=>n+f.size,0)>3*1024*1024)throw Error('每次最多选择 5 个资料文件，合计不超过 3 MB。')
 if(files.some(f=>!f.size||!/[.](xlsx|csv)$/i.test(f.name)))throw Error('请使用有内容的 .xlsx 或 .csv 资料文件。')
}
export async function readSources(files){
 checkSources(files)
 return Promise.all(files.map(async f=>{
   const bytes=new Uint8Array(await f.arrayBuffer())
   let raw=''
   for(let i=0;i<bytes.length;i+=16384)raw+=String.fromCharCode(...bytes.subarray(i,i+16384))
   return {name:f.name,content:btoa(raw)}
 }))
}
