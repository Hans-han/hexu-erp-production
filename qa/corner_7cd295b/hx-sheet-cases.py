"""Simulate only the Lark read operation; WSGI and SQLite run in an isolated fixture."""
import sys
from pathlib import Path
sys.dont_write_bytecode = True
repo = Path(sys.argv[1] if len(sys.argv)>1 else '.')
sys.path.insert(0,str(repo.resolve()))
import argparse, json, os, secrets
from unittest.mock import patch
import feishu_sheet_import as sheet
from test_portal import PortalTests
from test_server import Browser
from trade import today

class Feed:
    def request(self,path,data,headers):
        status,body=Browser().call(path,data,bearer=headers['Authorization'].removeprefix('Bearer '))
        if status != 200:
            raise RuntimeError((status,body))
        return body

def main():
    fixture=PortalTests()
    fixture.setUp()
    try:
        date=today().isoformat()
        response=fixture.admin.call('/api/ads/accounts',dict(account_id='TRAIN',client='甲',wallet_id='W1',start_date=date))
        assert response[0]==200,response
        fixture.ids={c['client']:c['id'] for c in fixture.admin.call('/api/staff')[1]['clients']}
        portal=fixture.create('clientAlpha','甲')
        parser=argparse.ArgumentParser()
        sheet.add_arguments(parser.add_subparsers())
        argv=['sheet-import','--range','A1:C2','--kind','spend','--apply',
              '--spreadsheet-token','TestSheet','--sheet-id','Sheet']
        extra=['--revision-id','rev-20261212-001','--revision-reason','恢复核实的原始账单金额']
        supports='--revision-id' in vars(parser)['_actions'][-1].choices['sheet-import'].format_help()
        print('飞书表格入口已支持显式修订:',supports)
        with patch.dict(os.environ,{'ERP_IMPORT_TOKEN':secrets.token_urlsafe(36),'ERP_IMPORT_KINDS':'spend'}):
            for rev,amount in enumerate([12345,13000,12345,12345]):
                params=parser.parse_args(argv+(extra if rev>=2 and supports else []))
                values=[['account_id','date','spend'],['TRAIN',date,amount]]
                with patch.object(sheet,'read_range',return_value=(values,rev)):
                    receipt=sheet.import_range(params,Feed())['receipt']
                current=portal.call('/api/portal')[1]['wallet']['spend']
                print(json.dumps({'飞书表格版本':rev,'输入金额分':amount,'批次':receipt['id'],
                      '重放':receipt['duplicate'],'门户金额分':current,'金额一致':amount==current},ensure_ascii=False))
    finally:
        fixture.doCleanups()

if __name__=='__main__':
    main()
