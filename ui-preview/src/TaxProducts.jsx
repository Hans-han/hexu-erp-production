import React,{useState} from 'react'
import {IconArrowDown,IconArrowBackUp,IconLayersIntersect,IconCheck} from '@tabler/icons-react'
import {Button} from './ui.jsx'
import {taxRates} from './taxExportModel.js'
import {incomplete,blankPatch,applyPatch} from './taxFill.js'

function BulkFill({groups,settings,change,cancel}){
 const [rate,setRate]=useState(''),[unit,setUnit]=useState('')
 const patch=blankPatch(groups,settings,{rate,unit})
 const missingRate=groups.filter(({key})=>!settings[key]?.rate).length
 const missingUnit=groups.filter(({key})=>!settings[key]?.unit?.trim()).length
 function apply(){
   if(patch.length)change(patch)
 }
 return <div className="tx-batch" onKeyDown={e=>{
   if(e.key==='Escape'){e.preventDefault();e.stopPropagation();cancel()}
   if(e.key==='Enter'&&e.target.tagName==='INPUT'&&!e.nativeEvent.isComposing){e.preventDefault();apply()}
 }}>
  <div className="tx-batch-desc">仅补空白格，已有值保留</div>
  <div className="row">
   {!!missingRate&&<label>税率
    <select aria-label="批量税率" value={rate} onChange={e=>setRate(e.target.value)}>
     <option value="">不填</option>{taxRates.map(s=><option key={s} value={s}>{s}%</option>)}
    </select>
   </label>}
   {!!missingUnit&&<label>单位<input aria-label="批量单位" placeholder="不填" value={unit} maxLength={20} onChange={e=>setUnit(e.target.value)}/></label>}
  </div>
  <div className="row">
    <Button kind="link" onClick={cancel}>取消</Button>
    <Button kind="primary" disabled={!patch.length} onClick={apply}>{patch.length?'补齐 '+patch.length+' 款':'应用'}</Button>
  </div>
 </div>
}

export function focusBlank(root){
 const blank=Array.from(root.querySelectorAll('.tx-seller input, .tx-fields [required]')).find(el=>!el.value.trim())
 if(blank){
   blank.focus({preventScroll:true})
   blank.scrollIntoView?.({block:'center',inline:'nearest'})
 }
}

export default function TaxProducts({groups,settings,change,disabled,patch,setPatch}){
 const [batch,setBatch]=useState(false)
 const missing=groups.filter(g=>incomplete(settings[g.key])).length
 const multi=groups.length>1
 function update(key,field,value){
   // Do not undo a value the operator has subsequently re-entered.
   if(patch.length)setPatch(patch.map(p=>{
     if(p.key!==key||!(field in p.changes))return p
     const changes={...p.changes}
     delete changes[field]
     return {...p,changes}
   }).filter(p=>Object.keys(p.changes).length))
   change({...settings,[key]:{...settings[key],[field]:value}})
 }
 function fill(patch){
   change(applyPatch(settings,patch))
   setPatch(patch);setBatch(false)
 }
 function undo(){
   change(applyPatch(settings,patch,true))
   setPatch([]);setBatch(false)
 }
 return <div className={'tx-catalog'+(multi?' tx-multi':'')}>
  {multi&&<div className="between tx-catalog-top">
    <div className="row">
     <strong>开票商品</strong>
     {missing?<Button kind="link" className="tx-jump" onClick={e=>focusBlank(e.currentTarget.closest('.tx-catalog'))}>
       {missing} 款待填<IconArrowDown size={14}/>
     </Button>:<span className="tx-ready" role="status"><IconCheck size={15}/>{groups.length} 款税率、单位已填</span>}
    </div>
    <div className="row">
     {!!patch.length&&<Button kind="link" onClick={undo}><IconArrowBackUp size={15}/>撤销批量填写</Button>}
     {!!missing&&<Button kind="soft" aria-expanded={batch&&!disabled} onClick={()=>setBatch(!batch)}><IconLayersIntersect size={16}/>批量填空</Button>}
    </div>
  </div>}
  {batch&&!disabled&&!!missing&&<BulkFill {...{groups,settings}} cancel={()=>setBatch(false)} change={fill}/>}
  {multi&&<div aria-hidden="true" className="tx-colheads"><span>开票品名 / SKU</span><span>税率</span><span>单位</span><span>规格型号（选填）</span></div>}
  {groups.map(({key,sku,name,count},i)=>{
   const fields=settings[key]||{}
   const bind=field=>({value:fields[field]||'',onChange:e=>update(key,field,e.target.value)})
   return <article key={key} aria-label={'商品 '+(i+1)+' '+name}>
    <div className="tx-name"><strong>{name}</strong><small>{sku}{count>1?' · '+count+' 张':''}</small></div>
    <div className="tx-fields">
      <label><span>税率</span><select required {...bind('rate')}><option value="">请选择</option>{taxRates.map(s=><option value={s} key={s}>{s}%</option>)}</select></label>
      <label><span>单位</span><input required {...bind('unit')} maxLength={20} placeholder="如 件"/></label>
      <label><span>规格型号</span><input {...bind('spec')} maxLength={40} placeholder="选填"/></label>
    </div>
   </article>
  })}
 </div>
}
