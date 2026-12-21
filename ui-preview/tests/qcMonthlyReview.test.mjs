import {test} from 'node:test'
import assert from 'node:assert/strict'
import {reviewSheets} from '../src/qcMonthlyReview.js'

const table=(m,n)=>'回款主体\t品牌\t总计\t日均消耗\t消耗差\t'+m+'/2/26\t'+m+'/'+n+'/26\n示例\t品牌\t30\t15\t0\t15\t15\n千川总计\t\t33\t15\t0\t15\t18\n'
test('日期重复时单独隔离受影响的月表，保留其他月份的原表差异',()=>{
 const got=reviewSheets(table(6,2)+table(7,1),'',['六月','七月'])
 assert.equal(got.errors.length,1)
 assert.match(got.errors[0],/六月.*2026-06-02/)
 assert.deepEqual(got.months.map(m=>[m.month,m.delta]),[['2026-07',-300]])
})
test('多张同月表不会重复相加',()=>{
 const got=reviewSheets(table(6,1)+table(7,1)+table(6,1))
 assert.equal(got.errors.length,1)
 assert.deepEqual(got.months.map(m=>m.month),['2026-07'])
})
test('原表总计行的数字也需与分日及逐行合计相符',()=>{
 const result=reviewSheets(table(10,1).replace('33\t15','34\t15')).months[0]
 assert.ok(result.issues.some(x=>x.includes('各日合计之和')&&x.includes('-1.00')))
 assert.ok(result.issues.some(x=>x.includes('各行总计之和')&&x.includes('-4.00')))
})
