import test from 'node:test'
import assert from 'node:assert/strict'
import {previewIssued,issuedEntries} from '../src/issuedPaste.js'

const a={source:{order_no:'00001',line_id:'a',goods_name:'精华液'},sku:'001',client:'甲',
  status:'handoff',invoice_qty:2,net:3001,invoice:{handoff:{number:'H1'},title:{id:1,title:'甲公司',tax:'007'},
    kind:'专票',out_qty:2,amount:3001,name:'精华液',in_no:'IN001'}}
const b={...a,source:{...a.source,order_no:'00002',line_id:'b'}}
const cells=['00001','001','甲公司','专票','00003450123456789012','精华液','2','30.01']
const line=(replace={})=>Object.assign([...cells],replace).join('\t')
test('issued paste preserves identifiers, uses cents and requires explicit confirmation',()=>{
 const preview=previewIssued(line({0:'00002'})+'\r\n'+line()+'\r\n',[a,b])
 assert.equal(preview[0].entry.line_id,'b')
 assert.equal(preview[1].entry.confirmed,undefined)
 assert.throws(()=>issuedEntries(preview,false))
 assert.throws(()=>issuedEntries([],true))
 assert.deepEqual(issuedEntries(preview,true)[1],{line_id:'a',kind:'专票',title_id:1,name:'精华液',qty:2,amount:3001,out_no:cells[4],confirmed:true})
})
test('issued paste rejects missing, ambiguous, duplicated and off-page duplicates',()=>{
 for(const rows of [[],[a,a],[{...a,duplicate_handoff:true}]])assert.throws(()=>previewIssued(line(),rows))
 assert.throws(()=>previewIssued(line()+'\n'+line(),[a]))
 for(const value of ['',line()+'\t',line()+'\n\n'+line({0:'00002'}),line({4:''})])assert.throws(()=>previewIssued(value,[a,b]))
})
test('issued paste requires all eight fields to match the actual approved application',()=>{
 for(const replacement of [{0:'1'},{1:'1'},{2:'乙'},{3:'普票'},{4:'in001'},{4:'1.234E+12'},{4:'=123'},{5:'精华'},{6:'3'},{6:'2.0'},{7:'30'},{7:'30.010'},{7:'3e1'}])
   assert.throws(()=>previewIssued(line(replacement),[a]))
 for(const patch of [{status:'ready'},{hold:'暂停'},{closed:true},{net:3000},{pending:1},{invoice_qty:3},{has_adjustment:true}])
   assert.throws(()=>previewIssued(line(),[{...a,...patch}]))
 for(const patch of [{handoff:null},{issued:{}},{review:true},{withdrawn:true},{flags:['异常']},{credits:[{}]}])
   assert.throws(()=>previewIssued(line(),[{...a,invoice:{...a.invoice,...patch}}]))
})
test('issued paste forbids a shared number across customers or titles',()=>{
 const lines=line()+'\n'+line({0:'00002'})
 assert.throws(()=>previewIssued(lines,[a,{...b,client:'乙'}]))
 assert.throws(()=>previewIssued(lines,[a,{...b,invoice:{...b.invoice,title:{...a.invoice.title,id:2}}}]))
})
test('issued paste accepts 50 lines and rejects 51',()=>{
 const rows=Array.from({length:51},(_,i)=>({...a,source:{...a.source,line_id:'abc'+i,order_no:String(i)}}))
 const lines=rows.map(r=>line({0:r.source.order_no}))
 assert.equal(issuedEntries(previewIssued(lines.slice(1).join('\n'),rows),true).length,50)
 assert.throws(()=>previewIssued(lines.join('\n'),rows))
})
test('核对已审销项别名，不要求实票复写原单名称',()=>{
 const mapped={...a,invoice:{...a.invoice,name:'保湿精华液',name_map:{outgoing:'保湿精华液'}}}
 assert.equal(previewIssued(line({5:'保湿精华液'}),[mapped])[0].entry.name,'保湿精华液')
 assert.throws(()=>previewIssued(line(),[mapped]))
})
