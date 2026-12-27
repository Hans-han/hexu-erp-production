"""Two independent Jackyun first pages. No order attribution or invoice evidence."""
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile

import jackyun_api
from qa import jky_budget


FILE='purchase-invoice-probe.json'
FORMAT='jackyun.purchase-invoice-probe.v1'
HEAD='erp.invoice.get'
DETAIL='erp.invoice.goodsGet'
PAGE=50
_SUCCESS={'成功','查询成功','操作成功','调用成功','success'}


def _check(ok):
    if not ok:
        raise ValueError('采购发票抽查未验证')


def _now():
    return datetime.now(jackyun_api.BEIJING).replace(tzinfo=None,microsecond=0)


def _guard(value):
    if type(value) is list:
        for child in value:
            _guard(child)
    elif type(value) is dict:
        for k,v in value.items():
            if k in ('noPrivilegeItem','desensitizationItem','permissionDenied','masked','isMasked',
                     'desensitized','error','errorMsg','errorMessage','errorCode','hasError'):
                _check(not v)
            if k in ('success','isSuccess'):
                _check(v is True)
            _guard(v)
    elif type(value) is str:
        _check(not re.search(r'[*＊]{2,}|[×•●]{2,}|脱敏|无权限|已隐藏|已遮蔽',value))


def _rows(reply):
    _check(type(reply) is dict and reply.get('code') in (200,'200') and type(reply.get('result')) is dict)
    _guard(reply)
    result=reply['result']
    data=result['data']
    # The Jackyun console returns pageInfo:null on an empty invoice query.
    # Treat this specific envelope as a sample only, never as a total count.
    invoice_success=reply.get('subCode')=='0032400001' and reply.get('msg')=='查询成功'
    containers=[reply,result]
    single=False
    if type(data) is dict:
        names=[k for k in ('records','list','rows','data') if k in data]
        if names:
            _check(len(names)==1 and 'invoiceNum' not in data)
            containers.append(data)
            data=data[names[0]]
        else:
            _check('invoiceNum' in data)
            data,single=[data],True
    _check(type(data) is list and len(data)<=PAGE and all(type(row) is dict for row in data))
    totals=set()
    for obj in containers:
        if 'code' in obj:
            _check(obj['code'] in (200,'200'))
        messages=[obj[k] for k in ('msg','message') if obj.get(k) not in (None,'')]
        _check(all(type(msg) is str and msg.strip().rstrip('!！。').casefold() in _SUCCESS
                   for msg in messages))
        sub=obj.get('subCode')
        _check(sub in (None,'',0,'0') or (sub in ('0030000004','0030010042') and messages)
               or (obj is reply and invoice_success))
        pagination=obj.get('pageInfo',{})
        if pagination is None and obj is result and invoice_success and result['data']==[]:
            pagination={}
        _check(type(pagination) is dict)
        for meta in (obj,pagination):
            for key in ('pageNum','pageIndex'):
                _check(str(meta.get(key,0))=='0')
            if 'pageSize' in meta:
                _check(str(meta['pageSize'])==str(PAGE))
            for key in ('total','totalResults','totalCount'):
                if key in meta:
                    count=str(meta[key])
                    _check(re.fullmatch('[0-9]{1,12}',count) and int(count)>=len(data)
                           and (bool(data) or int(count)==0))
                    totals.add(int(count))
    _check(len(totals)<=1 and (not single or totals=={1}))
    return data


def _text(value,*,blank=False):
    _check(type(value) is str and (blank or value) and len(value)<=512 and value.isprintable()
           and value==value.strip() and value.casefold() not in {'-','—','*','＊','null','none','未知'})
    return value


def _amount(value):
    if type(value) is Decimal:
        _check(value.is_finite() and -16<=value.as_tuple().exponent<=19 and value.adjusted()<20)
        return
    _check(type(value) in (str,int,Decimal,float) and re.fullmatch(
        r'-?[0-9]{1,20}(?:\.[0-9]{1,16})?',str(value)))


def _page(reply,method,start,end):
    rows=_rows(reply)
    identities=set()
    for row in rows:
        number=_text(row['invoiceNum'])
        code=_text(row['invoiceCode'],blank=True)
        _check(re.fullmatch('[A-Za-z0-9][A-Za-z0-9_/-]{0,63}',number)
               and re.fullmatch('[A-Za-z0-9_/-]{0,64}',code))
        vendor=_text(row['vendName'])
        _check(not re.search('[*＊…]',vendor))
        raw=row['invoiceDate']
        _check(type(raw) is str)
        if len(raw)==10:
            _check(str(date.fromisoformat(raw))==raw)
        else:
            _check(len(raw)==19 and str(datetime.strptime(raw,'%Y-%m-%d %H:%M:%S'))==raw)
        _check(start[:10]<=raw[:10]<=end[:10])
        key=(number,code,raw[:10],vendor)
        if method==HEAD:
            _check(key not in identities)
            _text(row['statusName'])
            _amount(row['totalTax'])
        else:
            _text(row['goodsName'])
            _text(row['skuName'],blank=True)
            _text(row['unitName'])
            for name in ('sellCount','sellPrice','sellTotal','taxRate','taxFee'):
                _amount(row[name])
        identities.add(key)
    return len(rows),identities


def _destination(root):
    directory=root.lstat()
    _check(stat.S_ISDIR(directory.st_mode) and directory.st_uid==os.geteuid()
           and not directory.st_mode&0o077)
    try:
        out=(root/FILE).lstat()
    except FileNotFoundError:
        previous=None
    else:
        _check(stat.S_ISREG(out.st_mode) and out.st_uid==os.geteuid()
               and out.st_nlink==1 and not out.st_mode&0o077)
        previous=(out.st_dev,out.st_ino,out.st_ctime_ns)
    return directory.st_dev,directory.st_ino,previous


def _publish(root,expected,doc):
    _check(_destination(root)==expected)
    tmp=None
    try:
        with tempfile.NamedTemporaryFile('w',encoding='utf8',dir=root,delete=False) as fp:
            tmp=Path(fp.name)
            os.fchmod(fp.fileno(),0o600)
            json.dump(doc,fp,separators=(',',':'))
            fp.flush()
            os.fsync(fp.fileno())
        _check(_destination(root)==expected)
        os.replace(tmp,root/FILE)
        tmp=None
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def run(root,app):
    """False means no new projection. Even two empty pages prove no absence."""
    try:
        root=Path(root)
        expected=_destination(root)
        midnight=_now().replace(hour=0,minute=0,second=0)
        start=str(midnight-timedelta(days=30))
        end=str(midnight-timedelta(seconds=1))
        def read(method,index):
            params=dict(startInvoiceDate=start,endInvoiceDate=end,pageNum=index,pageSize=PAGE)
            reply=jackyun_api._send_read(method,params,app,20,2_000_000)
            return _page(reply,method,start,end)
        with jackyun_api.local_budget(jky_budget,root):
            headers,head_ids=read(HEAD,'0')
            details,line_ids=read(DETAIL,0)
        doc=dict(format=FORMAT,observed_at=str(_now()),start=start,end=end,
                 provenance=dict(methods=[HEAD,DETAIL],page_size=PAGE,first_page_only=True,
                                 timezone='Asia/Shanghai',formal_evidence=False),
                 headers=headers,details=details,overlap=len(head_ids & line_ids))
        _publish(root,expected,doc)
        return True
    except (OSError,ValueError,TypeError,ArithmeticError,KeyError,RuntimeError,sqlite3.Error):
        return False
