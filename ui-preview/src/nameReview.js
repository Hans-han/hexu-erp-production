import {csvCell} from './invoiceRows.js'

export function compare(row,product){
 if(!product)return '无候选，需人工查找'
 const flags=[]
 if(row.stale)flags.push('历史商品已变化')
 if(row.name!==product.name)flags.push('品名不一致')
 if(row.spec&&row.spec!==product.spec)flags.push('规格文本不同')
 if(row.owner&&row.owner!==product.owner)flags.push('货主不同')
 if(row.sku&&![product.sku,product.code,product.barcode,product.sku.split(':').at(-1)].includes(row.sku))flags.push('SKU 不一致')
 const reason=row.options.find(o=>o.sku===product.sku)?.reason||''
 if(/同名|冲突|待核|多个|差异/.test(reason))flags.push(reason)
 if(row.previous&&row.previous.product.sku!==product.sku)flags.push('更改原映射')
 return flags.join('；')
}

export function differences(rows,scope){
 const lines=[['来源','原表行','原品名','表内库存全称','原SKU','原货主','原规格','吉客云品名','货号','规格','货主','吉客云SKU标识','差异','推荐依据','审核状态']]
 for(const {row,product:p,issue,saved,checked} of rows){
   if(!issue)continue
   lines.push([scope,row.row,row.name,row.stock_name,row.sku,row.owner,row.spec,p?.name,p?.code,p?.spec,p?.owner,p?.sku,issue,
      row.options.find(x=>x.sku===p?.sku)?.reason||'人工查找',saved?'已保存':checked?'已勾选未保存':'待审核'])
 }
 return '\ufeff'+lines.map(line=>line.map(csvCell).join(',')).join('\r\n')
}

// A change in the selected SKU always cancels any earlier review.
export function changeSelection(previous,patch){
 return 'sku' in patch?{sku:patch.sku,checked:false,saved:false}:{...previous,...patch}
}

export const keyOf=r=>JSON.stringify([r.name,r.sku||'',r.owner||'',r.spec||''])

// Only the B-column exact path can be selected in bulk. A manual edit resets approval.
export function measureConflict(row,stock){
 return !!(stock?.length&&row.measures?.some(m=>!stock.includes(m)))
}

export function reviewItem(row,byId,mark={},stockMeasures={}){
 const paired='stock_name' in row
 const selected=mark.sku??(paired?row.exact_sku??row.history_sku:row.options[0]?.sku)
 const product=byId.get(selected)
 const saved=!!mark.saved||!!row.unchanged&&mark.sku==null
 const blocked=measureConflict(row,stockMeasures[selected])
 let issue=paired?row.issue:compare(row,product)
 if(paired&&mark.sku!=null&&product&&!saved){
   issue=row.previous&&row.previous.product.sku!==product.sku?'将替换历史映射，请逐行确认':'已手动选择，请核对货主和规格'
 }
 if(row.inactive)issue='该映射已停用，需逐行确认重新启用。'+(issue||'')
 if(blocked)issue='规格与库存不符，请改选商品或修正原表'
 issue=issue||''
 const bulk=!!(paired&&row.bulk_ok&&product&&product.sku===row.exact_sku&&!issue&&!saved&&mark.sku==null)
 return {row,product,issue,bulk,blocked,checked:!!mark.checked&&!saved&&!!product&&!blocked,saved}
}

export function mappingSuggestions(options,sku){
 if(!sku)return []
 const unique=new Map()
 for(const r of options?.imports||[]){
   if(r.sku===sku)unique.set(JSON.stringify([r.supplier,r.incoming]),r)
 }
 return [...unique.values()]
}
