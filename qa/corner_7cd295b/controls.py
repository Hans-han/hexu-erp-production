"""Supplementary boundary checks with isolated money amounts in fen."""
import sqlite3
from datetime import date
import json
import ads, trade, prepayments

def check(name, expected, actual):
    print(json.dumps(dict(case=name,expected=expected,actual=actual,passed=actual==expected),ensure_ascii=False))
    assert actual==expected

def rejected(fn,*args):
    try:
        with db:
            fn(db,*args)
    except ValueError:
        return True
    return False

db=sqlite3.connect(':memory:')
db.row_factory=sqlite3.Row
db.execute('PRAGMA foreign_keys=ON')
trade.init(db)
ads.init(db)
for key,client in [('A','甲'),('B','乙')]:
    ads.account(db,dict(account_id=key,client=client,start_date='2024-01-01',wallet_id='W'+key))
ads.add_advance(db,dict(ref='loan',client='甲',account_id='A',date='2024-02-28',due='2024-02-29',amount=101))
db.commit()
payment=dict(advance_ref='loan',ref='r1',amount=1,date='2024-02-29')
check('拒绝垫款发生前回款',True,rejected(ads.repay,dict(payment,date='2024-02-27')))
ads.repay(db,payment)
ads.repay(db,dict(payment,ref='r2',amount=100,date='2024-03-02'))
db.commit()
for day,expected in [('2024-02-29',[100,0]),('2024-03-01',[100,1]),('2024-03-02',[0,0])]:
    row=ads.advances(db,date.fromisoformat(day))['rows'][0]
    check(day+' 剩余分和逾期天数',expected,[row['remaining'],row['overdue']])
check('补录多收一分会使后续超额',True,rejected(ads.repay,dict(payment,ref='r3',date='2024-03-01')))
prepayments.register(db,dict(ref='D',amount=101,client='甲',account_id='A',received_on='2024-02-28'))
db.commit()
alloc=dict(ref='U',deposit_ref='D',target_type='ad_funding',target='A',applied_on='2024-02-29',amount=101)
check('预存禁止跨客户充值',True,rejected(prepayments.apply,dict(alloc,target='B')))
prepayments.apply(db,alloc)
db.commit()
check('相同预存分配重放',True,prepayments.apply(db,alloc)['duplicate'])
check('已分完再退一分',True,rejected(prepayments.adjust,dict(ref='ERR',deposit_ref='D',kind='refund',day='2024-03-01',amount=1,reason='测试',_actor='测试员')))
db.close()
