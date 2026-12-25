import test from 'node:test'
import assert from 'node:assert/strict'
import {calibrationReasons} from '../src/calibrationReasons.js'
test('prices do not substitute for absent actual cost or an unverified supplier',()=>{
  const why=calibrationReasons({row:{registered:{supply:21,sale:40},calibration:{cost_status:'missing'}},issue:'缺价目'})
  assert.deepEqual(why,['缺品牌','供货方未核','出库成本待核'])
})
test('reports actual-source conflicts and distinguishes awaiting accounting',()=>{
  const why=calibrationReasons({row:{brand:'品牌 A',calibration:{brand_status:'conflict',supplier_status:'conflict',cost_status:'unsettled'},suggestion:{conflicts:['原单冲突']}}})
  assert.deepEqual(why,['品牌来源冲突','供货方来源冲突','出库未核算','原单冲突'])
})
test('verified registered rows disappear from the exception list',()=>{
  assert.deepEqual(calibrationReasons({row:{registered:{brand:'品牌 A'},block:'已核价',calibration:{supplier_status:'verified',cost_status:'verified'}}}),[])
})

test('when the server hides cost the queue does not infer it',()=>{
  assert.deepEqual(calibrationReasons({row:{brand:'Test Brand',calibration:{supplier_status:'verified'}}}),[])
})
