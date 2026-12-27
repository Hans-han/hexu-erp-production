"""Append a closed day from the original JKY merged sales XLSX to an isolated history copy.

Usage: python3 -B -m qa.stage_history_day INPUT.xlsx YYYY-MM-DD EXPECTED_ORDERS NEW_DIRECTORY
No login, remote calls, live cache writes, ledger writes, symlinks or automatic publication.
"""
import argparse
from contextlib import closing
from datetime import date, timedelta
from decimal import InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
from zipfile import BadZipFile

import order_snapshot as snap
from jky_local_catalog import store
from qa import history_day_audit, history_excel, invoice_web_screen, local_wms, month_export, real_finance_evidence, sales_period


NAME='orders-partial.sqlite3'
SIDE_FILES=(*real_finance_evidence.INPUTS,'ads.json','orders-export.sqlite3','orders-export-channels.json','restock-supply.json',
            'restock-supply.csv','restock-web.json','catalog-erp-goods.goods.sku.search.json',
            'catalog-erp-goods.pricelist.get.json','product-times.json')
EXTRA={'货品条码':'barcode','单位':'unit','品牌':'source_brand','网店子订单号':'web_sub_order_no',
       '销售平台':'source_platform','货品类型':'goods_type','网店规格编码':'trade_sku'}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _copy(source,target):
    signature=local_wms._private_file(source)
    with open(source,'rb',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW)) as src, \
         open(target,'xb',opener=lambda p,f:os.open(p,f|os.O_NOFOLLOW,0o600)) as dst:
        require(os.fstat(src.fileno()).st_ino==signature[2],'原文件已切换，停止暂存')
        shutil.copyfileobj(src,dst,1024*1024)
    require(local_wms._private_file(source)==signature and target.stat().st_size==signature[3],
            '原文件已改变，停止暂存')
    return signature


def _supplement(file,part):
    """Keep original optional merchandise labels, never infer a shop ID from a channel name."""
    excluded={item['order_no'] for item in part['issues']}
    fields=tuple(EXTRA)+('客户编号','店铺ID')
    index=0
    for raw in month_export.read(file,optional=fields):
        if raw['订单编号'] in excluded:
            continue
        require(index<len(part['rows']),'销售明细数量已改变')
        row=part['rows'][index]
        require(row['order_no']==raw['订单编号'] and row['sku']==snap._label(raw['货品编号']),
                '销售明细顺序或标识已改变')
        index+=1
        for label,field in EXTRA.items():
            value=snap._single_number(raw[label]) if field=='web_sub_order_no' else snap._label(raw[label])
            if value:
                row[field]=value
        row['customer_code']=snap._label(raw['客户编号'])
        row['channel_id']=snap._single_number(raw['店铺ID'])
    require(index==len(part['rows']) and hashlib.sha256(file.read_bytes()).hexdigest()==part['digest'],
            '工作簿在核对期间变更')


def _append(target,day,part,*,from_api=False):
    with closing(sqlite3.connect(target)) as db,db:
        db.execute('PRAGMA trusted_schema=OFF')
        db.row_factory=sqlite3.Row
        db.execute('BEGIN IMMEDIATE')
        meta,=db.execute('SELECT * FROM snapshot LIMIT 2').fetchall()
        require(meta['format']==snap.FORMAT and
                tuple(r[1] for r in db.execute('PRAGMA table_info(lines)'))==(*snap.COLUMNS,'words'),
                '原库销售单版本不匹配')
        begin,end=sales_period.valid(meta['start'],meta['end'],meta['observed_at'])
        before=snap.history_coverage(db,begin,end)
        require(day==end.date()+timedelta(days=1) and str(end).endswith('23:59:59'),
                '仅可增补原快照之后紧接的下单日')
        now=snap._now()
        require(snap.date_time(part['observed'])<=now,'导出时间晚于当前时间')
        _,until=sales_period.valid(meta['start'],part['end'],str(now))
        require(db.execute('SELECT count(*) FROM lines').fetchone()[0]==meta['size'],'原快照行数异常')
        require(not db.execute('SELECT 1 FROM lines WHERE ordered_at>? LIMIT 1',(meta['end'],)).fetchone(),
                '原快照内有跨期数据')
        rows=part['rows']
        issues=part.get('issues',[])
        ids={r['order_no'] for r in rows}
        excluded={r['order_no'] for r in issues}
        require(part['mode']==1 and ids and len(ids)==part['count'] and not ids.intersection(excluded)
                and all(r['ordered_at'][:10]==str(day) for r in (*rows,*issues))
                and {d['order_no'] for d in part['deliveries']}==ids,
                '增量订单明细、日期或物流表头不一致')
        db.execute('CREATE TEMP TABLE added(order_no TEXT PRIMARY KEY)')
        db.executemany('INSERT INTO added VALUES (?)',((v,) for v in ids|excluded))
        for table in ('lines','import_issues','delivery'):
            require(not db.execute(f'SELECT 1 FROM {table} JOIN added USING(order_no) LIMIT 1').fetchone(),
                    '发现跨日期重复订单，请先核对原单')
        require(meta['size']+len(rows)<=600000,'超出本地历史明细容量')
        crm=[(r['line_id'],r.pop('customer_code'),r.pop('channel_id')) for r in rows]
        db.executemany('INSERT INTO lines VALUES ('+','.join('?' for _ in (*snap.COLUMNS,'words'))+')',snap._values(rows))
        db.executemany("INSERT INTO crm(line_id,code,channel) VALUES(?,?,?)",crm)
        db.executemany("""INSERT INTO delivery(order_no,carrier,tracking_no,stockout_no,shipped_at,picked_at,signed_at,
                       audited_at,company,due_cents,source_audit,source_logistics,source_dispatch,evidence_at)
                       VALUES(:order_no,:carrier,:tracking_no,:stockout_no,:shipped_at,:picked_at,:signed_at,
                       :audited_at,:company,:due_cents,:source_audit,:source_logistics,:source_dispatch,:evidence_at)""",
                       (dict(d,evidence_at=part['observed']) for d in part['deliveries']))
        db.executemany("""INSERT INTO import_issues(order_no,web_order_no,ordered_at,status,sku,goods_name,qty,amount,due)
                       VALUES(:order_no,:web_order_no,:ordered_at,:status,:sku,:goods_name,:qty,:amount,:due)""",issues)
        # imported_days is proof of a workbook, never of an API call.
        if not from_api:
            db.execute('INSERT INTO imported_days(day,observed,digest) VALUES(?,?,?)',
                       (str(day),part['observed'],part['digest']))
        db.execute('UPDATE snapshot SET end=?,observed_at=?,size=size+?',(part['end'],str(now),len(rows)))
        # The merged sales export alone cannot give a positive archive confirmation.
        db.execute('UPDATE coverage SET days=days+1,expected=expected+1,archive=0')
        after=snap.history_coverage(db,begin,until)
        require(after['days']==before['days']+1 and after['since']==before['since'],'采集日清单未通过校验')
        total,orders=db.execute('SELECT count(*),count(DISTINCT order_no) FROM lines').fetchone()
        require(total==meta['size']+len(rows) and orders<=400000,'历史合计未通过校验')
        require(db.execute('PRAGMA quick_check').fetchone()[0]=='ok','暂存数据库校验失败')
        return dict(first=str(begin.date()),through=str(day),days=after['days'],expected_days=after['expected'],
                    previous_lines=meta['size'],total_lines=total,total_orders=orders,archive_verified=False,
                    dual_ids=sum(bool(r.get('web_order_no')) for r in rows),customer_codes=sum(bool(c) for _,c,_ in crm),
                    missing_amounts=sum(r.get('sale_cents') is None for r in rows))


def stage(file,day,expected,destination,base=None):
    base=Path(base or sales_period.ROOT).absolute()
    src=base/NAME
    destination=Path(destination).absolute()
    require(not os.path.lexists(destination) and destination.parent.is_dir(),'请选择不存在的新目录，且父目录必须存在')
    require(not destination.resolve().is_relative_to(base.resolve()),'请在原始账套目录之外暂存')
    require(type(expected) is int and expected>0 and day<snap._now().date(),'请选择已结束的下单日和网页显示的总单数')
    require(not any(os.path.lexists(str(src)+suffix) for suffix in ('-wal','-journal')),'原快照存在未处理日志')
    cache=base/'sales-history'
    require(not any(os.path.lexists(cache/(str(day)+suffix)) for suffix in ('-1.json','-web.json')),
            '目标日已有采集分片，请先核对')
    with tempfile.TemporaryDirectory(dir=destination.parent,prefix='.erp-check-') as private:
        folder=Path(private)/'stage'
        folder.mkdir(mode=0o700)
        stats=history_excel.ingest(Path(file),day,day,expected,folder)
        require(stats['days']==1 and stats['orders']+stats['excluded']==expected,'没有覆盖该完整日的订单，未生成快照')
        shard=folder/'sales-history'/(str(day)+'-web.json')
        part=json.loads(shard.read_bytes())
        _supplement(Path(file),part)
        store(shard.parent,shard.name,part)
        stamps={src:_copy(src,folder/NAME)}
        metrics=_append(folder/NAME,day,part)
        for name in set(SIDE_FILES):
            source=base/name
            if os.path.lexists(source):
                stamps[source]=_copy(source,folder/name)
        stats['windows']=history_day_audit.windows(src,folder/NAME,day)
        stats['prior_refund_scope']=history_day_audit.carry_screen(src,folder/NAME,day,part)
        stats.update(metrics,web_refund_recheck=(folder/invoice_web_screen.FILE).exists(),
                     side_files=len(stamps)-1,staged_only=True)
        require(all(local_wms._private_file(path)==stamp for path,stamp in stamps.items()),
                '原始资料在暂存期间已更新，请重试')
        require(not os.path.lexists(destination),'暂存目录已存在')
        folder.rename(destination)
    return stats


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file',type=Path)
    parser.add_argument('day',type=date.fromisoformat)
    parser.add_argument('orders',type=int)
    parser.add_argument('destination',type=Path)
    args=parser.parse_args()
    try:
        print(json.dumps(stage(args.file,args.day,args.orders,args.destination),ensure_ascii=False))
    except ValueError as e:
        parser.exit(1,'暂存失败，仅检查数据和日期。'+str(e)+'\n')
    except (OSError,sqlite3.Error,KeyError,TypeError,BadZipFile,InvalidOperation,OverflowError):
        parser.exit(1,'暂存失败，请检查原始销售单合并货品工作簿、快照版本和目录权限。\n')


if __name__=='__main__':
    main()
