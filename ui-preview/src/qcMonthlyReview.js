import {readMonthly} from './qcMonthly.js'

// Split only on known table headers. One bad month must not hide valid periods.
export function reviewSheets(text, year, names=[]){
 if(typeof text!=='string'||text.length>2000000)throw Error('请分批核对，每批最多 200 万字')
 const chunks=[]
 let chunk
 for(const line of text.split(/\r\n?|\n/)){
  const cells=line.split('\t').map(c=>c.trim().replace(/^"(.*)"$/,'$1'))
  if(cells.some((v,i)=>v==='回款主体'&&cells[i+1]==='品牌')){
    chunk=[]
    chunks.push(chunk)
  }
  if(chunk)chunk.push(line)
  else if(cells.filter(Boolean).length>1)throw Error('请从回款主体与品牌所在的表头开始粘贴')
 }
 if(!chunks.length)throw Error('请保留回款主体、品牌和日期所在的表头')
 if(chunks.length>48)throw Error('一次最多核对 48 张月表')
 const errors=[],all=[],seen=new Set(),conflict=new Set()
 for(const [i,block] of chunks.entries()){
   try{
     const [report]=readMonthly(block.join('\n'),year)
     if(seen.has(report.month))conflict.add(report.month)
     seen.add(report.month)
     all.push(report)
   }catch(e){errors.push((names[i]||'第 '+(i+1)+' 张表')+' · '+e.message)}
 }
 for(const month of conflict)errors.push(month+' 重复上传，本月已全部排除')
 const months=all.filter(m=>!conflict.has(m.month)).sort((a,b)=>b.month.localeCompare(a.month))
 return {months,errors}
}
