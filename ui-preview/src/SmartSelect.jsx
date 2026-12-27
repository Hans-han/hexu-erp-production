import React,{lazy,Suspense} from 'react'
const VirtualPicker=lazy(()=>import('./VirtualPicker.jsx'))

// Keep short menus native. Don't load either library on unrelated screens.
export default function SmartSelect({label,value,options,onChange}) {
 if(options.length<=80)return <select aria-label={label} value={value} onChange={e=>onChange(e.target.value)}>
  {options.map(o=><option key={o.value} value={o.value}>{o.label}</option>)}
 </select>
 return <Suspense fallback={<select aria-label={label} disabled><option>加载选项…</option></select>}>
  <VirtualPicker {...{label,value,options,onChange}}/>
 </Suspense>
}
