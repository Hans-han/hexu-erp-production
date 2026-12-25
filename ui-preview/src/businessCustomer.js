const placeholders=new Set(['none','null','unknown','undefined','na','n/a','未提供','未识别','待核对','客户待核对',
  '无','未知','默认客户','默认','散客','散户','零售客户','个人买家','个人','消费者','匿名','未归属','__unassigned__'])
export const UNKNOWN_CUSTOMER='__unassigned__'
export function customerDisplayName(value){
 const name=typeof value==='string'?value.trim():''
 const folded=name.normalize('NFKC').toLowerCase()
 if(placeholders.has(folded)||!/[\p{L}]/u.test(folded)||/^[a-z]{1,4}[-_ ]?\d{4,}$/.test(folded))return ''
 return name
}
