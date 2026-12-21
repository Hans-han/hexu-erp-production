import {canUseFinance,restrictedPreview} from './moduleAccess.js'
// Keep discovery and entry points aligned with server-provided capabilities.
export function deskLabels(session){
  const shared=restrictedPreview(session)
  const finance=canUseFinance(session)
  const write=path=>!shared&&session.desk_writes?.includes('/api/'+path)
  return {
    sales:write('sales-desk')?(finance?'销售对账与开票':'销售对账与售后'):'查销售单与试算',
    collection:write('collection-desk')?(finance?'应收催收与核销':'应收认领与跟进'):'查看应收池'
  }
}
