import React,{useEffect,useRef} from 'react';
import {hasStaleReads,subscribeStale} from './readCycle.js'
import {createPortal} from 'react-dom';
import {IconArrowLeft,IconX,IconChevronLeft, IconChevronRight,IconCalendarEvent,IconChevronDown} from '@tabler/icons-react';
import {shift,FIRST_DAY,LAST_DAY} from './model.js';

const moneyFmt=new Intl.NumberFormat('zh-CN',{minimumFractionDigits:2,maximumFractionDigits:2});
export const money = v => Number.isFinite(v)? (v<0?'−':'')+'¥'+moneyFmt.format(Math.abs(v)/100):'—';
export const number = n => Number.isFinite(n)?n.toLocaleString('zh-CN'):'—';
export const shortDate = d => d.slice(5).replace('-','/');
export function Button({kind='plain',className='',...rest}){
  return <button type="button" className={'btn btn-'+kind+' '+className} {...rest}/>
}
export function Tag({tone='gray',children,className=''}){return <span className={'tag tag-'+tone+' '+className}>{children}</span>}
export function Tabs({options,value,onChange,label='切换视图'}) {
 const nav=useRef(null)
 React.useLayoutEffect(()=>{
  const rail=nav.current
  const active=rail?.querySelector('[aria-current="page"]')
  if(!active)return
  const outer=rail.getBoundingClientRect(), inner=active.getBoundingClientRect()
  // Scroll only the horizontal strip. Never jump the page to a tab on load.
  if(inner.left<outer.left)rail.scrollLeft+=inner.left-outer.left-4
  else if(inner.right>outer.right)rail.scrollLeft+=inner.right-outer.right+4
 },[value])
 return <nav ref={nav} className="tabs erp-section-tabs" aria-label={label}>{options.map(([key,name])=><button type="button" key={key} aria-current={key===value?'page':undefined} className={key===value?'active':''} onClick={()=>onChange(key)}>{name}</button>)}</nav>
}
export function Modal({children,onClose,drawer=false,title,className=''}){
 const ref=useRef(null);
 useEffect(()=>{
   const el=ref.current, prev=document.activeElement;
   el.showModal();
   const original=document.body.style.overflow;document.body.style.overflow='hidden';
   (el.querySelector('[data-focus]')||el.querySelector('input[type=search]')||el).focus({preventScroll:true});
   return ()=>{el.close();document.body.style.overflow=original;prev?.focus?.({preventScroll:true})}
 },[]);
 return createPortal(<dialog ref={ref} aria-label={title} onCancel={e=>{e.preventDefault();onClose()}} onClick={e=>{if(e.target===e.currentTarget)onClose()}} className={(drawer?'drawer':'modal')+' '+className}>{children}</dialog>,document.body)
}
export function UpdateStatus(){
 const stale=React.useSyncExternalStore(subscribeStale,hasStaleReads,()=>false)
 return stale?<aside className="live-warn" role="status">部分数据更新延迟，暂时显示上次结果。恢复后会自动更新。</aside>:null
}
// A workspace consumes just its outer shell. Nested forms and confirmations
// keep their own dialog, focus handling and Escape behavior.
export const WorkspaceContext=React.createContext(null)
export function Drawer({title,subtitle,onClose,children,footer,className='',canLeave}) {
 const workspace=React.useContext(WorkspaceContext)
 const guard=workspace?.guard
 React.useLayoutEffect(()=>{
   if(!guard||!canLeave)return
   guard.current=canLeave
   return ()=>{if(guard.current===canLeave)guard.current=null}
 },[guard,canLeave])
 if(workspace)return <WorkspaceContext.Provider value={null}>
   <section data-workspace-page="" aria-label={typeof title==='string'?title:'业务页面'} className={'workspace-page '+className}>
    <header className="workspace-head">
     <Button className="workspace-back" aria-label="返回上一页" onClick={workspace.back}><IconArrowLeft size={18}/></Button>
     <div><h1>{title}</h1>{subtitle&&<p className="sub">{subtitle}</p>}</div>
     {footer&&<div className="workspace-tools row">{footer}</div>}
    </header>
    <div className="panel drawer-body">{children}</div>
   </section>
 </WorkspaceContext.Provider>
 return <Modal drawer onClose={onClose} title={typeof title==='string'?title:'查看详情'} className={className}><section className="drawer-in">
   <div className="drawer-head"><div><h2>{title}</h2>{subtitle&&<div className="sub">{subtitle}</div>}</div><Close onClick={onClose}/></div>
   <div className="drawer-body"><UpdateStatus/>{children}</div>
   {footer&&<div className="drawer-footer">{footer}</div>}
 </section></Modal>
}
export function Close({onClick}){return <button type="button" className="icon-btn" aria-label="关闭" onClick={onClick}><IconX size={19}/></button>}
export function DayPick({day,setDay,label='业务日期',min=FIRST_DAY,max=LAST_DAY}){
 const d=useRef(null);
 function move(n){const next=shift(day,n); if(next<=max&&next>=min)setDay(next)}
 return <div className="date-step"><button aria-label="前一天" onClick={()=>move(-1)} disabled={day<=min}><IconChevronLeft size={15}/></button>
 <label className="date-core"><IconCalendarEvent size={16}/><span>{day}</span><IconChevronDown size={13}/><input ref={d} type="date" aria-label={label} value={day} min={min} max={max} onClick={()=>{try{d.current?.showPicker()}catch{}}} onChange={e=>{const v=e.target.value;if(v&&v<=max&&v>=min)setDay(v)}}/></label>
 <button aria-label="后一天" disabled={day>=max} onClick={()=>move(1)}><IconChevronRight size={15}/></button></div>
}
