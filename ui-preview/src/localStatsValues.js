export function amountStatus(total,kind){
  if(kind==='cash')return '期间无已登记流水'
  if(kind==='net')return total?.lines?'未核价':'无匹配订单'
  if(kind==='daily')return '日报缺金额'
  return total?.lines?'缺金额':'无匹配订单'
}

export function ratioStatus(r, formula){
  if ([formula.a,formula.b].includes('sale')&&r.missing) return '金额不全'
  if (r[formula.a]==null||r[formula.b]==null) return '数据未齐'
  if (r[formula.b]===0) return '分母为 0'
  return ''
}

// An activity target is an attainment percentage, never a known subtotal.
export function activityGoalIssue(data, metric, complete){
 if(!data?.total)return '未取得指标数据'
 const {total,undated}=data
 if(!complete)return '所选日期采集或归档未核全，已知小计不用于计算达成率'
 if(undated?.lines)return '仍有订单行缺下单日，不能确认活动期间的完整指标'
 if(metric==='sale'&&total.missing>0)return '仍有 '+total.missing+' 行缺金额，不能计算完整达成率'
 if(metric==='net'&&total.priced<total.lines)return '仍有 '+(total.lines-total.priced)+' 行待核价，已知净额小计不用于计算达成率'
 if(!Number.isSafeInteger(total[metric]))return '未取得指标数据'
 return ''
}
