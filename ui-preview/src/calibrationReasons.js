export const calibrationReasons=({row,issue,variance})=>[...new Set([
    ...(row.calibration?.brand_status==='conflict'?['品牌来源冲突']:row.calibration?.brand_status!=='verified'&&!row.brand&&!row.registered?.brand?['缺品牌']:[]),
    ...(row.calibration?.supplier_status==='conflict'?['供货方来源冲突']:!['verified','manual','mapped'].includes(row.calibration?.supplier_status)&&!row.supplier_code?['供货方未核']:[]),
    ...(row.calibration?.cost_status==='unsettled'?['出库未核算']:row.calibration?.cost_status==='conflict'?['出库成本来源冲突']:row.calibration?.cost_status==='missing'?['出库成本待核']:[]),
    ...(row.suggestion?.conflicts||[]),
    ...(row.block&&row.block!=='已核价'?[row.block]:[]),
    ...(!row.registered&&issue?[issue]:[]),
    ...(!row.registered&&variance?['销售金额差异']:[])
  ])]
