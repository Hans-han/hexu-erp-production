// Use the local system font for CJK. No external fonts or rendering service.
export async function reportPdf({answer,card:c}){
 const {PDFDocument}=await import('pdf-lib')
 const pdf=await PDFDocument.create()
 const el=document.createElement('canvas')
 el.width=1240;el.height=1754
 const ctx=el.getContext('2d')
 function text(value,x,y,size,width,color='#143b32'){
  ctx.fillStyle=color;ctx.font=size+'px system-ui,sans-serif'
  let str=String(value??'—').replace(/[\r\n]/g,' ')
  while(str.length>1&&ctx.measureText(str).width>width)str=str.slice(0,-2)+'…'
  ctx.fillText(str,x,y)
 }
 const grouped=c.dim!=='明细'
 const indices=grouped?[0,1,2,3,4]:[0,3,6,7,8]
 const xs=[70,403,762,919,1032,1190]
 const pages=Math.max(1,Math.ceil(c.rows.length/23))
 for(let i=0;i<pages;i++){
  ctx.fillStyle='#fff';ctx.fillRect(0,0,1240,1754)
  text('禾序 ERP     /     经营分析                                        '+(i+1)+'  /  '+pages,70,90,26,1110)
  text(c.title,70,171,49,1100)
  text(c.source,70,226,22,1100)
  ctx.fillStyle='#edf6f1';ctx.fillRect(64,266,1110,140)
  c.metrics.forEach(([k,v],n)=>{text(k,86+268*n,309,21,255);text(v?.toLocaleString('zh-CN'),86+268*n,368,33,255)})
  for(let line=0;line<4;line++)text(answer.slice(line*44,line*44+44),70,455+line*31,23,1100)
  const row=(r,y)=>indices.forEach((n,j)=>text(r[n],xs[j],y,21,xs[j+1]-20))
  row(c.columns,612)
  const max=Math.max(1,...c.rows.map(r=>Number(r[grouped?3:8])||0))
  c.rows.slice(i*23,i*23+23).forEach((r,k)=>{
   const y=667+k*43
   ctx.fillStyle='#e5f5ed';ctx.fillRect(68,y-23,1092*Math.max(0,Number(r[grouped?3:8])||0)/max,30)
   row(r,y)
  })
  text('浅色条表示已知销售金额。报告仅展示当前预览，完整明细请另存 Excel。',70,1690,22,1090)
  const image=await pdf.embedJpg(el.toDataURL('image/jpeg',.91))
  pdf.addPage([620,877]).drawImage(image,{x:0,y:0,width:620,height:877})
 }
 return {name:c.title+'经营报告.pdf',content:await pdf.saveAsBase64()}
}
