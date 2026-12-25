"""Run from the repo or pass /path/to/hexu-erp-acceptance. No external requests."""
import json
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

repo = Path(sys.argv[1] if len(sys.argv) > 1 else '.')
sys.path.insert(0, str(repo.resolve()))
sys.dont_write_bytecode = True
import ads
import jobs
import notifications
import trade

def main():
    with sqlite3.connect(':memory:') as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        trade.init(db)
        ads.init(db)
        jobs.init(db)
        ads.account(db,dict(client='甲', account_id='A', start_date='2026-11-01', wallet_id='W'))
        for i in range(31):
            day = (date(2026,11,1) + timedelta(days=i)).isoformat()
            amount = 10000 if i < 30 else 3200
            ads.spend_row(db,dict(account_id='A',date=day,spend=amount,eligible=amount))
        for index, (cutoff,day) in enumerate((('2026-11-30','2026-12-01'),('2026-12-01','2026-12-02')),1):
            observed = day+'T08:31:07+08:00'
            ads.wallet_snapshot(db,dict(wallet_id='W',balance=123456,date=day,observed_at=observed))
            blob,n=jobs.report_data(db,'ads',cutoff,cutoff,day)
            row = next(notifications.sheet_rows(blob))
            message = notifications.render(blob,index,day,cutoff)
            print('\n---',day,'出报 / 消耗截止',cutoff,'---')
            print('预期', '上月累计 3000.00 元、本月尚无完整日' if index==1 else '本月累计 32.00 元', '快照北京时间',observed)
            print('Excel',json.dumps(row,ensure_ascii=False))
            print('飞书预览（未发送）\n'+message)
            print('检查',json.dumps({'快照含时分': '08:31' in message, '跨月上月累计可见': '3000' in message.replace(',','') if index==1 else None, '客户数':n},ensure_ascii=False))

if __name__=='__main__':
    main()
