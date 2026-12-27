import React,{useMemo,useRef,useLayoutEffect,useState} from 'react'
import {useVirtualizer} from '@tanstack/react-virtual'
import {useCombobox} from 'downshift'
import './virtualPicker.css'

const height=38
const ignoreScroll=()=>{}
export default function VirtualPicker({label,value,options,onChange}){
 const menu=useRef(null)
 const [query,setQuery]=useState('')
 const selected=options.find(o=>o.value===value)||null
 const indexed=useMemo(()=>options.map(o=>o.label.toLowerCase()),[options])
 const needle=query.trim().toLowerCase()
 const items=useMemo(()=>needle?options.filter((_,i)=>indexed[i].includes(needle)):options,[options,indexed,needle])
 const {getInputProps,getMenuProps,getItemProps,isOpen,openMenu,highlightedIndex}=useCombobox({
  items,selectedItem:selected,itemToString:o=>o?.label||'',scrollIntoView:ignoreScroll,
  onIsOpenChange:({isOpen})=>{if(!isOpen)setQuery('')},
  onSelectedItemChange:({selectedItem:o})=>{if(o&&o.value!==value)onChange(o.value)},
  stateReducer:(state,{type,changes})=>type===useCombobox.stateChangeTypes.InputBlur?
    {...changes,selectedItem:state.selectedItem}:changes
 })
 const virtual=useVirtualizer({count:items.length,getScrollElement:()=>menu.current,
  estimateSize:()=>height,useFlushSync:false,overscan:4,enabled:isOpen,initialRect:{width:260,height:height*6}})
 useLayoutEffect(()=>{
  if(isOpen&&items.length)virtual.scrollToIndex(Math.max(0,highlightedIndex),{align:highlightedIndex<0?'start':'auto'})
 },[virtual,isOpen,highlightedIndex,needle,items.length])
 return <span className="erp-picker">
  <input {...getInputProps({'aria-label':label,'aria-labelledby':undefined,
    value:isOpen?query:selected?.label||'',placeholder:isOpen?'搜索'+label:label,
    title:selected?.label, onFocus:e=>e.target.select(),onChange:e=>setQuery(e.target.value),
    onClick:e=>{e.preventDownshiftDefault=true;openMenu()}})}/>
  <span {...getMenuProps({'aria-label':label,'aria-labelledby':undefined,ref:menu})} hidden={!isOpen}
    className="erp-options" style={{height:Math.min(6,Math.max(items.length,1))*height}}>
   {isOpen&&<span style={{display:'block',position:'relative',height:virtual.getTotalSize()}}>
    {!items.length&&<span role="status">未找到匹配项</span>}
    {virtual.getVirtualItems().map(({index,start})=>{
     const item=items[index]
     return <span key={item.value} {...getItemProps({item,index,onClick:e=>e.preventDefault()})} title={item.label}
       aria-posinset={index+1} aria-setsize={items.length} data-active={index===highlightedIndex}
       style={{top:start,height}}>{item.label}</span>
    })}
   </span>}
  </span>
 </span>
}
