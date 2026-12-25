import {taxRates} from './taxExportModel.js'

// Prepare an explicit, reversible patch for blank cells in this batch only.
// Product identity includes the approved sales invoice name as well as the SKU.
export function blankPatch(groups,settings,{rate='',unit=''}) {
 const trimmed=unit.trim()
 if(rate&&!taxRates.includes(rate)||trimmed.length>20||/^[=+@]/.test(trimmed))return []
 return groups.flatMap(({key})=>{
   const current=settings[key]||{},changes={}
   if(rate&&!current.rate)changes.rate=rate
   if(trimmed&&!current.unit?.trim())changes.unit=trimmed
   if(!Object.keys(changes).length)return []
   return [{key,changes,original:settings[key]}]
 })
}

export function applyPatch(settings,patch,undo=false){
 const next={...settings}
 for(const {key,changes,original} of patch){
   const entry={...next[key]}
   for(const field of Object.keys(changes)){
     const expected=undo?changes[field]:original?.[field]
     if(entry[field]!==expected)continue
     if(undo&&!Object.hasOwn(original||{},field))delete entry[field]
     else entry[field]=undo?original[field]:changes[field]
   }
   if(!original&&!Object.keys(entry).length)delete next[key]
   else next[key]=entry
 }
 return next
}

export function incomplete(entry){
 return !entry?.unit?.trim()||!taxRates.includes(entry.rate)
}
