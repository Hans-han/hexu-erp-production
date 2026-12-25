// Keep input bytes in this open form only until the user confirms the download.
// No upload to the ERP on the cloud, no invoice or handoff state changes.
const distinct=values=>[...new Set(values.filter(Boolean))]
export function collectSources(previous,text,files){
 const additions=[...files]
 if(text.trim()){
   const bytes=new TextEncoder().encode(text)
   let raw=''
   for(let i=0;i<bytes.length;i+=16384)raw+=String.fromCharCode(...bytes.subarray(i,i+16384))
   additions.push({name:'开票粘贴原文.txt',content:btoa(raw)})
 }
 return [...previous,...additions]
}

export function taxBundle(rows,result,sources,seller,batch){
 const orders=distinct(rows.map(r=>r.source.order_no))
 const invoices=distinct(rows.map(r=>r.invoice.in_no))
 const parties=distinct(rows.map(r=>r.invoice.title.title))
 const note=['销方 '+seller,'购方 '+parties.join('、'),'ERP 流水号 '+result.serials.join('、'),
    result.draft?'待补码草稿，请勿向税局提交。':result.mode==='reference'?'核对样表，请勿向税局提交。':'请在税局核对后手动开票。'].join('\n')
 const info={orders,invoices,batch,party:parties.join('、').length<=180?parties.join('、'):parties.length+' 家购方',
   note:note.slice(0,3000)}
 const items=[{...info,kind:'开票表',title:result.filename.replace(/\.xlsx$/i,''),
   file:{name:result.filename,content:result.content}},
   ...sources.map(file=>({...info,kind:'开票资料',title:file.name.slice(0,180),file}))]
 if(items.length>40||items.reduce((n,it)=>n+it.file.content.length,0)>16*1024*1024)
   throw Error('本批原件较多，请分批在资料空间保存。')
 return {action:'bundle',items}
}
