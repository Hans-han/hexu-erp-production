import React,{useLayoutEffect,useRef,useState} from 'react'
import {IconSearch} from '@tabler/icons-react'
import {Button,money} from './ui.jsx'
import './taxReviewLines.css'

const normalize=value=>String(value??'').normalize('NFKC').trim().toLowerCase()

export default function TaxReviewLines({rows,entries,serials}){
 const [query,search]=useState(''),[view,select]=useState('全部')
 const list=useRef(null),input=useRef(null)
 const count=rows.length
 const missing=entries.filter(e=>!e.code).length
 const mixedCodes=missing>0&&missing<count
 const special=rows.filter(r=>r.invoice.kind==='专票').length
 const options=[['全部',count]]
 if(special>0&&special<count)options.push(['专票',special],['普票',count-special])
 if(mixedCodes)options.push(['待补码',missing])

 // Match on the original row index, so the serial, tax rate and quantity
 // always follow the right invoice. Filters never slice the exported batch.
 const terms=normalize(query).split(/\s+/).filter(Boolean)
 const filtered=terms.length>0||view!=='全部'
 const matches=rows.map(({invoice,source,sku},i)=>({
   invoice,source,sku,entry:entries[i],serial:serials?.[i]
 })).filter(({invoice,source,sku,entry,serial})=>{
   if(view==='待补码'?entry.code:view!=='全部'&&view!==invoice.kind)return false
   if(!terms.length)return true
   const values=[source.order_no,sku,invoice.title.title,invoice.title.tax,invoice.name,entry.spec,serial].map(normalize)
   return terms.every(term=>values.some(v=>v.includes(term)))
 })
 useLayoutEffect(()=>{if(list.current)list.current.scrollTop=0},[query,view,serials])
 function reset(){
   search('');select('全部');input.current?.focus({preventScroll:true})
 }
 return <section className="txr-lines" aria-label="开票明细核对">
   {count>1&&<div className="txr-tools">
    {options.length===1?<strong>开票明细 · {count} 行</strong>:
     <div className="txr-filters" role="group" aria-label="筛选开票明细">
      {options.map(([key,n])=><button key={key} type="button" aria-pressed={key===view} onClick={()=>select(key)}>
        {key} <span>{n}</span>
      </button>)}
     </div>}
    <div className="txr-find">
     <IconSearch size={16} aria-hidden="true"/>
     <input type="search" autoComplete="off" ref={input} value={query}
       aria-label="搜索开票明细" placeholder={serials?'订单号、流水号、购方、SKU':'订单号、购方、品名或 SKU'}
       onChange={e=>search(e.target.value)}/>
    </div>
   </div>}
   <div className="txr-grid" ref={list} tabIndex={matches.length>1?0:undefined} role="region" aria-label={'当前显示 '+matches.length+' 行开票明细'}>
    <table aria-label="税局开票明细">
     <thead><tr>
      <th scope="col">订单号 / SKU</th><th scope="col">购买方 / 税号</th><th scope="col">下游开票品名</th>
      <th scope="col">税率</th><th scope="col">数量</th><th scope="col" className="num">价税合计</th>
     </tr></thead>
     <tbody>{matches.map(({invoice,source,sku,entry,serial})=>
       <tr key={entry.line_id}>
        <td className="txr-order" data-label="订单号 / SKU">{source.order_no}<small>{sku}</small>
         {serial&&<small>流水号 <span className="txr-serial">{serial}</span></small>}</td>
        <td className="txr-buyer" data-label="购买方 / 税号">{invoice.title.title}<small>{invoice.title.tax}</small></td>
        <td className="txr-product" data-label="下游开票品名">{invoice.name}
         <small>{invoice.kind}{entry.spec&&' · '+entry.spec}
          {mixedCodes&&!entry.code&&<span className="txr-missing">待补码</span>}
         </small>
        </td>
        <td data-label="税率">{entry.rate}%</td>
        <td data-label="数量">{invoice.out_qty} {entry.unit}</td>
        <td data-label="价税合计" className="num"><strong>{money(invoice.amount)}</strong></td>
       </tr>)}</tbody>
    </table>
   </div>
   {filtered&&<div className="txr-scope">
    <span role="status">
     {matches.length?'显示 '+matches.length+' / '+count+' 行 · '+money(matches.reduce((n,r)=>n+r.invoice.amount,0)):'未找到匹配明细'}
     <strong>{serials?'文件包含全部':'仍将导出全部'} {count} 行</strong>
    </span>
    <Button kind="link" onClick={reset}>清除筛选</Button>
   </div>}
 </section>
}
