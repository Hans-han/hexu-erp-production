import {GridScope} from './gridScope.js'
import React,{useMemo,useState} from 'react'
import {getCoreRowModel,getPaginationRowModel,getSortedRowModel,useReactTable} from '@tanstack/react-table'
import {IconArrowsSort,IconArrowUp,IconArrowDown,IconAdjustmentsHorizontal} from '@tabler/icons-react'
import './reportGrid.css'

const textOrder=new Intl.Collator('zh-CN',{numeric:true,sensitivity:'base'})
const initial={pageIndex:0,pageSize:20}
export default function ReportGrid(props){
 const scope=React.useContext(GridScope)
 const signature=JSON.stringify(props.headers)
 const storage=scope?'hexu.table.v1.'+scope+'.'+Array.from(signature).reduce((hash,c)=>Math.imul(hash^c.charCodeAt(0),16777619)>>>0,2166136261):''
 return <Grid key={storage+signature} {...props} storage={storage} signature={signature}/>
}
function Grid({label,headers,rows,mapRow,values,empty,storage,signature,onRow,onViewExport}){
 const [pref]=useState(()=>{
  try{
   const p=storage&&JSON.parse(localStorage.getItem(storage))
   if(p&&Array.isArray(p.sorting)&&p.sorting.every(x=>headers[Number(x.id)]&&typeof x.desc==='boolean')&&
     Object.values(p.columnSizing).every(n=>Number.isFinite(n)&&n>=100&&n<=540)&&p.columnVisibility&&p.columnVisibility[0]!==false)return p
  }catch{}
  return {}
 })
 const [sorting,sort]=useState(pref.sorting||[])
 const [pagination,page]=useState(initial)
 const [columnVisibility,show]=useState(pref.columnVisibility||{})
 const [dense,compact]=useState(!!pref.dense)
 const [panel,toggle]=useState(false)
 const [pinned,freeze]=useState(pref.pinned!==false)
 const [columnSizing,resize]=useState(pref.columnSizing||{})
 React.useEffect(()=>{
  if(!storage)return
  try{localStorage.setItem(storage,JSON.stringify({sorting,columnVisibility,dense,pinned,columnSizing}))}catch{}
 },[storage,sorting,columnVisibility,dense,pinned,columnSizing])
 const columns=useMemo(()=>headers.map((h,i)=>({
  id:String(i),header:h,accessorFn:r=>(values?values(r):r)[i]??undefined,
  sortUndefined:'last',sortDescFirst:i!==0,minSize:100,maxSize:540,size:i?158:208,
  sortingFn:(a,b,k)=>{
   const x=a.getValue(k),y=b.getValue(k)
   return typeof x==='number'&&typeof y==='number'?x-y:textOrder.compare(x,y)
  }
 })),[signature,values])
 const pages=Math.max(1,Math.ceil(rows.length/pagination.pageSize))
 const index=Math.min(pagination.pageIndex,pages-1)
 const table=useReactTable({data:rows,columns,state:{sorting,pagination:{...pagination,pageIndex:index},columnVisibility,columnSizing},
  onSortingChange:update=>{sort(update);page(p=>({...p,pageIndex:0}))},onColumnVisibilityChange:show,
  onColumnSizingChange:resize,columnResizeMode:'onEnd',autoResetPageIndex:false,enableMultiSort:false,
  getCoreRowModel:getCoreRowModel(),getSortedRowModel:getSortedRowModel(),getPaginationRowModel:getPaginationRowModel()})
 if(!rows.length)return <p className="ls-empty">{empty||'未找到匹配记录，请调整筛选条件。'}</p>
 const group=table.getHeaderGroups()[0]
 const jump=n=>page({...pagination,pageIndex:n})
 return <section className={'hx-grid'+(dense?' dense':'')+(pinned?' pinned':'')} aria-label={headers[0]+'明细表'}>
  <div className="hx-grid-tools">
   <small>共 {rows.length} 组{sorting.length?' · '+headers[sorting[0].id]+(sorting[0].desc?'降序':'升序'):''}</small>
   {onViewExport&&<button type="button" onClick={()=>onViewExport({rows:table.getRowModel().rows.map(r=>r.index),columns:group.headers.map(h=>Number(h.id))})}>导出当前页</button>}
   <button type="button" aria-pressed={pinned} onClick={()=>freeze(!pinned)}>冻结首列</button>
   <button type="button" aria-pressed={dense} onClick={()=>compact(!dense)}>紧凑</button>
   <button type="button" aria-expanded={panel} onClick={()=>toggle(!panel)}><IconAdjustmentsHorizontal size={15}/>显示列</button>
   <button type="button" onClick={()=>{resize({});sort([]);show({});page(initial);compact(false);freeze(true)}}>重置表格</button>
  </div>
  {panel&&<div className="hx-col-picker">{table.getAllLeafColumns().slice(1).map(c=><label key={c.id}>
   <input type="checkbox" checked={c.getIsVisible()} onChange={e=>{if(!e.target.checked&&c.getIsSorted())c.clearSorting();c.toggleVisibility(e.target.checked)}}/>{c.columnDef.header}</label>)}</div>}
  <div className="table-wrap" tabIndex={0} aria-label="可横向滚动的明细">
   <table aria-label={label} style={{width:table.getTotalSize(),minWidth:'100%',tableLayout:'fixed'}}>
    <thead><tr>{group.headers.map(h=>{
     const dir=h.column.getIsSorted(),Icon=dir==='asc'?IconArrowUp:dir==='desc'?IconArrowDown:IconArrowsSort
     return <th scope="col" key={h.id} style={{width:h.getSize()}} aria-sort={dir?dir==='asc'?'ascending':'descending':'none'}>
      {h.column.columnDef.header==='操作'?'操作':<button type="button" onClick={h.column.getToggleSortingHandler()}>{h.column.columnDef.header}<Icon size={14}/></button>}
      <span role="separator" aria-orientation="vertical" tabIndex={0} aria-label={'调整列宽 '+h.column.columnDef.header}
       aria-valuenow={h.getSize()} aria-valuemin={100} aria-valuemax={540}
       onKeyDown={e=>{if(['ArrowLeft','ArrowRight'].includes(e.key)){e.preventDefault();resize(old=>({...old,[h.id]:Math.min(540,Math.max(100,h.getSize()+(e.key==='ArrowRight'?16:-16)))}))}}}
       style={{transform:'translateX('+(h.column.getIsResizing()?table.getState().columnSizingInfo.deltaOffset||0:0)+'px)'}}
       onDoubleClick={()=>h.column.resetSize()} onMouseDown={h.getResizeHandler()} onTouchStart={h.getResizeHandler()}/>
     </th>})}</tr></thead>
    <tbody>{table.getRowModel().rows.map(r=>{
     const cells=mapRow?mapRow(r.original):r.original
     return <tr key={r.id}>{group.headers.map(h=><td key={h.id}>{onRow&&h.id==='0'?<button type="button" className="ac-row-link" onClick={()=>onRow(r.index)}>{cells[h.id]||'待核'} ↗</button>:cells[h.id]}</td>)}</tr>
    })}</tbody>
   </table>
  </div>
  <div className="ls-page"><select aria-label="每页组数" value={pagination.pageSize} onChange={e=>page({pageSize:Number(e.target.value),pageIndex:0})}>
   {[20,50,100].map(n=><option key={n} value={n}>每页 {n} 组</option>)}</select>
   <button type="button" disabled={!index} onClick={()=>jump(index-1)}>上一页</button>
   <span>{index+1} / {pages}</span>
   <button type="button" disabled={index+1>=pages} onClick={()=>jump(index+1)}>下一页</button></div>
 </section>
}
