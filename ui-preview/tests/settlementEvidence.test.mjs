import test from 'node:test'
import assert from 'node:assert/strict'
import {settlementPage, settlementURL} from '../src/settlementEvidence.js'

const row={settle_no:'S1',order_nos:['JY01','JY02'],status:'已审核',amount_cents:1234,
  created_at:'2026-02-13 20:42:10',settled_at:null,audited_at:null,document_at:null}
const page={source:'jackyun',view:'settlement',order_no:'JY01',offset:0,limit:25,
  state:'ready',total:1,source_total:1,unlinked_total:0,explicit_total:false,rows:[row],
  sync_error:null,start:'2026-01-05 00:00:00',end:'2026-02-15 22:00:00',next_offset:null}

test('exact sales number query is escaped, never switched silently to a broader request',()=>{
  const url=new URL(settlementURL('JY-1&2+',0),'https://localhost')
  assert.equal(url.searchParams.get('order_no'),'JY-1&2+')
  assert.equal(url.searchParams.get('view'),'settlement')
  assert.equal(url.searchParams.get('source'),'jackyun')
  assert.equal(settlementPage(page,'JY01',0).rows[0].amount_cents,1234)
  assert.throws(()=>settlementURL('  ',0))
  assert.throws(()=>settlementURL('A,B',0))
  assert.throws(()=>settlementURL('A',-1))
  assert.throws(()=>settlementPage(page,'JY02',0))
  assert.throws(()=>settlementPage(page,'JY01',25))
})

test('reject foreign data, duplicate documents, invalid money and stale joins',()=>{
  for (const patch of [{order_nos:['JY010']},{settle_no:''},{status:'凭证已生成'},
                       {amount_cents:1.5},{created_at:'2026-03-14 00:00:00'}]) {
    assert.throws(()=>settlementPage({...page,rows:[{...row,...patch}]},'JY01',0))
  }
  for (const patch of [{sync_error:'bad'},{sync_error:'budget'},{source:'other'},
    {rows:[row,row],source_total:2,total:2},{next_offset:55},{rows:[]},{state:'error'}]) {
    assert.throws(()=>settlementPage({...page,...patch},'JY01',0))
  }
})

test('unknown balances and retained stale snapshots are never fresh zeroes',()=>{
  const archived={...page,state:'stale',sync_error:'budget',rows:[{...row,amount_cents:null}]}
  assert.equal(settlementPage(archived,'JY01',0).rows[0].amount_cents,null)
  const missing={...page,state:'unconfigured',rows:[],total:null,source_total:null,start:null,end:null}
  assert.equal(settlementPage(missing,'JY01',0).total,null)
  const noRows={...page,rows:[],total:0,source_total:0}
  assert.equal(settlementPage(noRows,'JY01',0).explicit_total,false)
})
