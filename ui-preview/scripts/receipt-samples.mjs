import {resolve} from 'node:path'

// Check the emitted chunks after dead-code elimination, not just the runtime UI.
const markers=['已抽查单价','出入库明细账抽查','入库成本单价','本机抽查于','单价仅供核对，仍缺核定凭证。','.observations','.movement.','movement:','api_checked_at','已用吉客云 API 复核','platform_resolved','按吉客云渠道核实销售平台']
export function checkReceiptSamples(acceptance){
  return {
    name:'private-receipt-samples',
    apply:'build',
    enforce:'post',
    configResolved(config){
      if(acceptance&&resolve(config.root,config.build.outDir)!==resolve(config.root,'web-acceptance')){
        throw Error('开发验收产物只能输出到 web-acceptance')
      }
    },
    generateBundle(_,bundle){
      const found=new Set()
      for(const chunk of Object.values(bundle)){
        if(chunk.type!=='chunk')continue
        for(const marker of markers){
          if(!chunk.code.includes(marker))continue
          if(!acceptance)throw Error('正式构建混入开发端采购单价抽查 '+chunk.fileName+' '+marker)
          found.add(marker)
        }
      }
      if(acceptance&&!markers.slice(0,4).every(marker=>found.has(marker)))throw Error('开发验收构建缺少采购单价抽查')
    }
  }
}
