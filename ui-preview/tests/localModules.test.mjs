import assert from 'node:assert/strict'
import test from 'node:test'
import {publishedFeatures, featureKeywords, moduleRoute} from '../src/localModules.js'

test('统计菜单只列销售仪盘表和资金报表，旧名称仍搜得到且路由不重复',()=>{
  const menu=publishedFeatures.filter(f=>f.section==='analytics')
  assert.deepEqual(menu.map(f=>f.id),['fund-report','analysis'])
  assert.equal(menu[1].label,'销售仪盘表')
  assert.match(featureKeywords(menu[1]),/销售分析/)
  for(const [old,name] of [['dashboard','销售看板'],['volume','销售销量统计'],['templates','报表模板'],['indicators','自定义指标'],['festival','节日大屏'],['product-metrics','产品表现']]){
    assert.deepEqual(moduleRoute(old),moduleRoute('analysis'))
    assert.match(featureKeywords(menu[1]),new RegExp(name))
  }
  assert.deepEqual(moduleRoute('fund-board'),moduleRoute('fund-report'))
  assert.deepEqual(moduleRoute('results'),{page:'trade',view:'performance'})
  assert.ok(!publishedFeatures.some(f=>f.id==='results'))
})
