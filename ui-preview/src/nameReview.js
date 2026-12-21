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
 const lines=[['来源','原表行','原品名','原SKU','原货主','原规格','吉客云品名','货号','规格','货主','吉客云SKU标识','差异','推荐依据','审核状态']]
 for(const {row,product:p,issue,saved,checked} of rows){
   if(!issue)continue
   lines.push([scope,row.row,row.name,row.sku,row.owner,row.spec,p?.name,p?.code,p?.spec,p?.owner,p?.sku,issue,
      row.options.find(x=>x.sku===p?.sku)?.reason||'人工查找',saved?'已保存':checked?'已勾选未保存':'待审核'])
 }
 return '\ufeff'+lines.map(line=>line.map(csvCell).join(',')).join('\r\n')
}

// A change in the selected SKU always cancels any earlier review.
export function changeSelection(previous,patch){
 return 'sku' in patch?{sku:patch.sku,checked:false,saved:false}:{...previous,...patch}
}
