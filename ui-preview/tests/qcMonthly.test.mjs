import test from 'node:test'
import assert from 'node:assert/strict'
import {readMonthly} from '../src/qcMonthly.js'

const header='\t回款主体\t品牌\t总计\t日均消耗\t消耗差\t12/6/26\t12/5/26'
const one='\t甲公司\t品牌A\t101.00\t50.50\t1.00\t51.00\t50.00'
const sum='\t千川总计\t\t101.00\t50.50\t1.00\t51.00\t50.00'
const text=[header,one,sum].join('\n')

test('粘贴多个整月表，区分主体与品牌，不重复计算总计',()=>{
  const other=text.replaceAll('12/','11/').replace('千川总计','合计')
  const [m,n]=readMonthly('\uFEFF客户千川账户\n\n千川11月消耗\n'+other+'\r\n千川12月消耗\n'+text)
  assert.equal(m.month,'2026-12')
  assert.equal(n.month,'2026-11')
  assert.equal(m.total,10100)
  assert.equal(m.reported,10100)
  assert.equal(m.delta,0)
  assert.deepEqual(n.issues,[])
  assert.deepEqual(m.days[0],{day:'2026-12-06',clients:1,brands:1,missing:0,reported:5100,total:5100,delta:0})
})

test('逐日按正消耗去重，保留同主体同品牌重复行，逐行重算月小计',()=>{
  const [m]=readMonthly([header,one,one,
    '\t甲公司\t品牌B\t1,234.56\t\t\t0\t1,234.56',
    '\t乙公司\t品牌A\t0\t\t\t0\t0',
    '\t千川总计\t\t1,435.56\t\t\t102.00\t1,333.56'].join('\n'))
  assert.equal(m.clients,1)
  assert.equal(m.brands,2)
  assert.equal(m.days[0].brands,1)
  assert.equal(m.days[1].brands,2)
  assert.equal(m.total,143656)
  assert.equal(m.delta,100)
  assert.equal(m.days[1].delta,100)
  assert.match(m.issues.join(' '),/重复/)
  assert.match(m.issues.join(' '),/月总计不符/)
})

test('空白与零分开，丢失尾列与空金额保留缺报',()=>{
  const [m]=readMonthly([header,'\t甲公司\t品牌A\t0\t\t\t0','\t乙公司\t品牌B','\t千川总计\t\t10\t\t\t0\t10'].join('\n'))
  assert.equal(m.missing,3)
  assert.equal(m.total,0)
  assert.equal(m.clients,0)
  assert.equal(m.days[1].missing,2)
  assert.equal(m.days[1].total,null)
  assert.equal(m.days[1].reported,1000)
  assert.equal(m.days[1].delta,null)
  assert.equal(readMonthly([header,'\t甲公司\t品牌A'].join('\n'))[0].total,null)
})

test('完整中文日期、ISO 和手选年份，拒绝无效日期和重复表',()=>{
  const partial=text.replaceAll('/26','')
  assert.throws(()=>readMonthly(partial),/年份/)
  assert.equal(readMonthly(partial,2026)[0].days[0].day,'2026-12-06')
  const mixed=text.replace('12/6/26','2026年12月6日').replace('12/5/26','2026-12-05')
  assert.deepEqual(readMonthly(mixed),readMonthly(text))
  assert.throws(()=>readMonthly(text.replace('12/6/26','12/32/26')),/日期/)
  assert.throws(()=>readMonthly(text.replace('12/6/26','12/5/26')),/同一日期出现多列，2026-12-05/)
  assert.throws(()=>readMonthly(text.replace('12/6/26','11/6/26')),/跨月/)
  assert.throws(()=>readMonthly(text+'\n'+text),/重复粘贴/)
})

test('无前导空列可正常读取，格式错位、公式、额外金额和精度丢失拒绝导入',()=>{
  assert.deepEqual(readMonthly(text.replace(/^\t/gm,'')),readMonthly(text))
  for(const v of ['=3+1','1,34.00','0.009','1e3'])assert.throws(()=>readMonthly(text.replace('51.00',v)),/金额/)
  assert.throws(()=>readMonthly(text+'\t15'),/日期列/)
  assert.throws(()=>readMonthly(text+'\n'+sum),/总计行后/)
  assert.throws(()=>readMonthly(''),/未找到/)
})
